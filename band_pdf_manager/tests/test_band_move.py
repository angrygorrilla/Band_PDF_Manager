"""Moving a band to another person's Drive: two fake Drives, one for each person, that can't see into each other."""
import hashlib
import itertools
import unittest
from unittest import mock

from google.auth.exceptions import RefreshError

import test_api  # noqa: F401  (first: it makes the app's modules importable)
import band_move
import db
import drive_client
import google_auth
import pdf_endpoint
import test_bands as band_tests
import test_concerts as concert_tests
from test_bands import ALICE, BOB, LIB


class Drive(concert_tests.FakeDriveService):
    """A fake Drive that knows what is in its files."""

    def put(self, name, parent=None, data=None, **tags):
        extra = {"data": data, "md5Checksum": hashlib.md5(data).hexdigest()} if data is not None else {}
        return self.add({"name": name, "parents": [parent] if parent else [], "appProperties": tags, **extra})

    def files_of(self, job_id):
        """{file name: (contents, the folders it is in)} of a score, not in the trash."""
        found = {}
        for i in self.items.values():
            if i["appProperties"].get("bpm_job_id") == job_id and i["appProperties"]["bpm_kind"] in ("score", "part") \
                    and not self.in_trash(i):
                path, at = [], i
                while at["parents"] and at["parents"][0] in self.items:
                    at = self.items[at["parents"][0]]
                    path.insert(0, at["name"])
                assert i["name"] not in found, "a file is there twice"
                found[i["name"]] = (i["data"], "/".join(path))
        return found


class MoveTestCase(band_tests.BandTestCase):
    def setUp(self):
        super().setUp()
        self.add("bob@example.com", "admin")
        self.drives = {ALICE["sub"]: Drive(), BOB["sub"]: Drive()}
        self.old, self.new = self.drives.values()
        self.new.ids = itertools.count(1001)  # ids are never the same in two Drives
        for person, drive in zip((ALICE, BOB), ("alice@gmail.com", "bob@gmail.com")):
            db.upsert_google_account(person["sub"], drive, "x", f"root-{drive}", "s")
        self.fail_after = None  # uploads that work before Drive stops answering

        def set_tags(drive, tags):
            for file_id, changes in tags.items():
                item = drive.items[file_id]
                item["appProperties"] = {k: v for k, v in {**item["appProperties"], **changes}.items() if v is not None}

        def upload(drive, path, name, parent, tags, mime=None):
            if self.fail_after is not None:
                if self.fail_after == 0:
                    raise concert_tests.http_error(500, "backendError")
                self.fail_after -= 1
            with open(path, "rb") as f:
                return drive.put(name, parent, f.read(), **tags)
        for p in (mock.patch.object(google_auth, "get_credentials",
                                    side_effect=lambda sub: sub if db.get_google_account(sub) else None),
                  mock.patch.object(drive_client, "build_service", side_effect=self.drives.get),
                  mock.patch.object(drive_client, "ensure_root_folder", side_effect=lambda creds, root: root),
                  mock.patch.object(drive_client, "set_tags", side_effect=set_tags),
                  mock.patch.object(drive_client, "download",
                                    side_effect=lambda drive, i, out: out.write(drive.items[i]["data"])),
                  mock.patch.object(drive_client, "upload_file", side_effect=upload)):
            p.start()
            self.addCleanup(p.stop)
        self.carol, self.folder = self.score("Carol", self.old)

    def score(self, title, drive, sub=ALICE["sub"], band_id=None):
        job = db.create_job(sub, f"{title}.pdf", band_id=band_id)
        folder = drive.put(title, bpm_job_id=job, bpm_kind="job")
        trumpets = drive.put("Trumpet", folder, bpm_job_id=job, bpm_kind="instrument")
        drive.put(f"{title}.pdf", folder, b"score of " + title.encode(), bpm_job_id=job, bpm_kind="score", bpm_rev="1")
        for part, parent in (("Trumpet 1", trumpets), ("Trumpet 2", trumpets), ("Tuba", folder)):
            drive.put(f"{title} - {part}.pdf", parent, f"{title} {part}".encode(), bpm_job_id=job, bpm_kind="part",
                      bpm_instrument=part)
        db.update_job(job, "done", drive_folder_id=folder, final_split=band_tests.SPLIT)
        return job, folder

    def start(self, who=BOB, band=None):
        return self.call(who, "post", f"/bands/{band or self.band}/move")

    def work(self):
        pdf_endpoint.run_task(*pdf_endpoint.data_queue.get_nowait())

    def moving(self, who=BOB):
        return self.call(who, "get", f"/bands/{self.band}/move")[1]["move"]

    def move(self, who=BOB):
        self.assertEqual(self.start(who)[0], 202)
        self.work()

    EXPECTED = {"Carol.pdf": (b"score of Carol", "Carol"), "Carol - Tuba.pdf": (b"Carol Tuba", "Carol"),
                "Carol - Trumpet 1.pdf": (b"Carol Trumpet 1", "Carol/Trumpet"),
                "Carol - Trumpet 2.pdf": (b"Carol Trumpet 2", "Carol/Trumpet")}


class MoveTests(MoveTestCase):
    def test_everything_is_copied_then_the_band_is_kept_in_the_new_drive(self):
        other = self.call(ALICE, "post", "/bands", {"name": "Other"})[1]["id"]
        others, _ = self.score("March", self.old, band_id=other)
        section = db.create_section(ALICE["sub"], "Tubas", ["Tuba"], ["ann@x.org"])
        review = db.create_job(ALICE["sub"], "New.pdf")
        db.update_job(review, "review")
        before = len(self.old.items)
        self.move()
        self.assertEqual(self.new.files_of(self.carol), self.EXPECTED)
        band = self.call(BOB, "get", f"/bands/{self.band}/move")[1]
        self.assertEqual((band["move"], band["band"]["drive"]), (None, {"yours": True, "email": "bob@example.com"}))

        # the same scores and sections, in the same band, for everyone
        self.assertEqual({j["id"] for j in self.call(LIB, "get", "/jobs", band=self.band)[1]}, {self.carol, review})
        files = self.call(LIB, "get", "/files", band=self.band)[1]
        self.assertEqual([(s["title"], len(s["parts"]), s["score"]["name"]) for s in files], [("Carol", 3, "Carol.pdf")])
        self.assertEqual(self.new.items[db.get_job(self.carol)["drive_folder_id"]]["name"], "Carol")
        self.assertEqual([s["id"] for s in self.call(ALICE, "get", "/sections", band=self.band)[1]], [section])

        # the originals stay, as plain files; the other band is as it was
        self.assertEqual(len(self.old.items), before)
        self.assertEqual(self.old.files_of(self.carol), {})
        self.assertFalse(any(i["trashed"] for i in self.old.items.values()))
        self.assertEqual(len(self.old.files_of(others)), 4)
        self.assertEqual([j["id"] for j in self.call(ALICE, "get", "/jobs", band=other)[1]], [others])
        # the new owner is the one who can't be taken out now, and the one who may delete it
        fixed = {m["email"]: bool(m["fixed"]) for m in self.call(ALICE, "get", f"/bands/{self.band}/members")[1]["members"]}
        self.assertEqual((fixed["bob@example.com"], fixed["lib@example.com"]), (True, False))
        self.assertEqual(self.call(ALICE, "delete", f"/bands/{self.band}")[1]["code"], "not_your_drive")

    def test_concerts_are_made_again_only_when_asked(self):
        part = next(i["id"] for i in self.old.items.values() if i["name"] == "Carol - Tuba.pdf")
        concert = db.create_concert(ALICE["sub"], "Spring", score_ids=[self.carol], status="done", made={"folder_id": "x"},
                                    dropped=[["s1", part], ["s1", "gone"]])
        self.move()
        moved = db.get_concert(concert)
        copy = next(i["id"] for i in self.new.items.values() if i["name"] == "Carol - Tuba.pdf")
        self.assertEqual((moved["auth0_sub"], moved["status"], moved["made"], moved["dropped"], moved["score_ids"]),
                         (BOB["sub"], "draft", {}, [["s1", copy]], [self.carol]))
        self.assertEqual(self.new.emails, [])

    def test_files_that_were_only_added_become_the_apps_own_copies(self):
        job = db.create_job(ALICE["sub"], "Hymn.pdf")
        own = self.old.put("My music")
        self.old.put("2.pdf", own, b"hymn", bpm_job_id=job, bpm_kind="part", bpm_instrument="Tuba", bpm_name="Hymn - Tuba.pdf")
        db.update_job(job, "done", imported=1, drive_folder_id=own)
        self.move()
        self.assertEqual(self.new.files_of(job), {"Hymn - Tuba.pdf": (b"hymn", "Hymn")})
        score = next(s for s in self.call(BOB, "get", "/files", band=self.band)[1] if s["job_id"] == job)
        self.assertEqual((score["title"], score["imported"], score["has_split"]), ("Hymn", False, False))

    def test_moving_it_back_makes_new_copies_and_counts_nothing_twice(self):
        self.move()
        self.move(ALICE)
        self.assertEqual(self.old.files_of(self.carol), self.EXPECTED)
        self.assertEqual(self.new.files_of(self.carol), {})
        self.assertEqual(db.get_band(self.band)["drive_sub"], ALICE["sub"])
        # even if the originals had kept their tags
        self.move()
        for item in self.old.items.values():
            if item["name"] == "Carol - Tuba.pdf":
                item["appProperties"] = {"bpm_job_id": self.carol, "bpm_kind": "part", "bpm_instrument": "Tuba"}
        self.move(ALICE)
        self.assertEqual(self.old.files_of(self.carol), self.EXPECTED)


class StartTests(MoveTestCase):
    def test_who_may_start_it_and_when(self):
        self.assertEqual(self.start(ALICE)[1]["code"], "already_yours")
        self.assertEqual(self.start(LIB)[1]["code"], "forbidden")
        uploading = db.create_job(ALICE["sub"], "New.pdf", status="awaiting_file")
        self.assertEqual(self.start()[1]["code"], "busy")
        db.update_job(uploading, "error")
        db.upsert_google_account(BOB["sub"], "alice@gmail.com", "x", "r", "s")
        self.assertEqual(self.start()[1]["code"], "same_drive")
        db.delete_google_account(BOB["sub"])
        self.assertEqual(self.start()[1]["code"], "drive_not_connected")
        db.upsert_google_account(BOB["sub"], "bob@gmail.com", "x", "r", "s")
        db.delete_google_account(ALICE["sub"])
        self.assertEqual(self.start()[1]["code"], "old_drive_not_connected")
        self.assertIsNone(self.moving())

    def test_nothing_changes_in_the_band_while_it_moves(self):
        self.start()
        self.assertEqual(self.start()[1]["code"], "band_moving")
        self.assertEqual((self.moving()["status"], self.moving(ALICE)["yours"]), ("queued", False))
        for method, path in (("post", "/jobs"), ("delete", f"/scores/{self.carol}"), ("post", "/sections"),
                             ("delete", f"/bands/{self.band}"), ("delete", f"/bands/{self.band}/move")):
            status, body = self.call(ALICE, method, path, band=self.band)
            self.assertEqual((status, body["code"] in ("band_moving", "cannot_cancel")), (409, True), path)
        self.assertEqual(self.call(LIB, "get", "/files", band=self.band)[0], 200)
        self.work()
        self.assertNotEqual(self.call(BOB, "post", "/sections", {}, band=self.band)[1].get("code"), "band_moving")


class TroubleTests(MoveTestCase):
    def failed(self):
        with self.assertLogs(band_move.log, "ERROR"):
            self.work()
        move = self.moving()
        self.assertEqual(move["status"], "error")
        return move["error"]

    def test_a_move_cut_short_changes_nothing_and_carries_on(self):
        self.start()
        self.fail_after = 2
        self.assertIn("carries on", self.failed())
        self.assertEqual(db.get_band(self.band)["drive_sub"], ALICE["sub"])
        self.assertEqual(len(self.call(LIB, "get", "/files", band=self.band)[1][0]["parts"]), 3)
        self.assertEqual(len(self.old.files_of(self.carol)), 4)
        self.fail_after = 2  # exactly what is left
        self.move()
        self.assertEqual(self.new.files_of(self.carol), self.EXPECTED)
        self.assertEqual(sum(i["name"] in ("Carol", "Trumpet") for i in self.new.items.values()), 2)

    def test_what_changed_between_two_tries_is_copied_again(self):
        self.start()
        self.fail_after = 3
        self.failed()
        self.fail_after = None
        for item in list(self.old.items.values()):
            if item["name"] == "Carol - Trumpet 1.pdf":
                item.update(data=b"new", md5Checksum=hashlib.md5(b"new").hexdigest())
            if item["name"] == "Carol - Tuba.pdf":
                item["trashed"] = True
        self.move()
        self.assertEqual({n: data for n, (data, _) in self.new.files_of(self.carol).items()},
                         {"Carol.pdf": b"score of Carol", "Carol - Trumpet 1.pdf": b"new", "Carol - Trumpet 2.pdf": b"Carol Trumpet 2"})

    def test_a_damaged_copy_stops_the_hand_over(self):
        self.start()
        with mock.patch.object(drive_client, "download", side_effect=lambda drive, i, out: out.write(b"half")):
            self.assertIn("did not arrive whole", self.failed())
        self.assertEqual(db.get_band(self.band)["drive_sub"], ALICE["sub"])
        self.move()
        self.assertEqual(self.new.files_of(self.carol), self.EXPECTED)

    def test_a_hand_over_cut_short_can_only_be_finished(self):
        second, _ = self.score("Hymn", self.old)
        self.start()
        hand_over, done = db.hand_over, []

        def once(*args, **kw):
            if done:
                raise RuntimeError("the store went away")
            done.append(args)
            hand_over(*args, **kw)
        with mock.patch.object(db, "hand_over", side_effect=once):
            self.failed()
        self.assertFalse(self.moving()["can_cancel"])
        self.assertEqual(self.call(BOB, "delete", f"/bands/{self.band}/move")[1]["code"], "cannot_cancel")
        self.assertEqual(self.call(ALICE, "post", "/sections", {}, band=self.band)[1]["code"], "band_moving")
        uploads = len(self.new.items)
        self.move()
        self.assertEqual(len(self.new.items), uploads)  # nothing was copied again
        self.assertEqual({s["job_id"] for s in self.call(LIB, "get", "/files", band=self.band)[1]}, {self.carol, second})

    def test_calling_it_off_puts_the_copies_in_the_trash(self):
        self.start()
        self.fail_after = 2
        self.failed()
        self.assertEqual(self.call(LIB, "delete", f"/bands/{self.band}/move")[1]["code"], "forbidden")
        self.assertEqual(self.call(ALICE, "delete", f"/bands/{self.band}/move")[1]["move"], None)
        self.assertEqual(self.new.files_of(self.carol), {})
        self.assertEqual(self.old.files_of(self.carol), self.EXPECTED)
        self.assertEqual(self.call(ALICE, "post", "/sections", {}, band=self.band)[1]["code"], "no_name")

    def test_a_long_move_goes_on_in_another_task(self):
        self.start()
        with mock.patch.object(band_move, "RUN_SECONDS", -1):
            self.work()
        self.assertEqual((self.moving()["status"], self.moving()["done"]), ("queued", 0))
        self.work()
        self.assertEqual(self.new.files_of(self.carol), self.EXPECTED)

    def test_lost_access_and_a_full_drive_are_explained(self):
        self.start()
        with mock.patch.object(drive_client, "list_saved", side_effect=RefreshError("invalid_grant")):
            self.assertIn("alice@example.com's Google Drive access has expired", self.failed())
        db.upsert_google_account(ALICE["sub"], "alice@gmail.com", "x", "r-a", "s")
        self.start()
        with mock.patch.object(drive_client, "upload_file", side_effect=concert_tests.http_error(403, "storageQuotaExceeded")):
            self.assertIn("is full", self.failed())

    def test_someone_who_is_no_longer_an_admin_does_not_get_it(self):
        self.start()
        self.call(ALICE, "patch", f"/bands/{self.band}/members/{db.user_id('bob@example.com')}", {"role": "member"})
        with self.assertLogs(band_move.log, "ERROR"):
            self.work()
        band = db.get_band(self.band)
        self.assertEqual((band["drive_sub"], band["move_status"]), (ALICE["sub"], "error"))

    def test_a_stopped_or_repeated_task(self):
        self.start()
        task = pdf_endpoint.data_queue.get_nowait()
        band_move.fail_stuck()
        self.assertIn("carries on", self.moving()["error"])
        pdf_endpoint.run_task(*task)  # too late: it isn't queued any more
        self.assertEqual(self.new.items, {})
        self.move()
        pdf_endpoint.run_task(pdf_endpoint.MOVE, self.band)
        self.assertEqual(self.new.files_of(self.carol), self.EXPECTED)


if __name__ == "__main__":
    unittest.main()

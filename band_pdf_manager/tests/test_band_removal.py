"""Deleting a band: hidden at once, brought back for a week, then its files in Drive and its records are removed."""
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from google.auth.exceptions import RefreshError

import test_api as api_tests  # first: it makes the app's modules importable
import band_removal
import db
import drive_client
import google_auth
import job_files
import pdf_endpoint
import test_bands as band_tests
import test_concerts as concert_tests
from test_bands import ALICE, BOB, LIB, MEM


class RemovalTestCase(band_tests.BandTestCase):
    def setUp(self):
        super().setUp()
        api_tests.connect_drive()
        self.drive = concert_tests.FakeDriveService()

        def set_tags(_service, tags):
            for file_id, changes in tags.items():
                old = self.drive.items[file_id]["appProperties"]
                self.drive.items[file_id]["appProperties"] = {k: v for k, v in {**old, **changes}.items() if v is not None}
        for p in (mock.patch.object(google_auth, "get_credentials",
                                    side_effect=lambda sub: "creds" if db.get_google_account(sub) else None),
                  mock.patch.object(drive_client, "build_service", return_value=self.drive),
                  mock.patch.object(drive_client, "set_tags", side_effect=set_tags)):
            p.start()
            self.addCleanup(p.stop)

    def score(self, title, band_id=None, sub=ALICE["sub"], **fields):
        """A saved score with a folder, a full score and a part in Drive. Returns (job id, folder id)."""
        job_id = db.create_job(sub, f"{title}.pdf", band_id=band_id)
        tag = {"bpm_job_id": job_id}
        imported = fields.get("imported")
        folder = self.drive.add({"name": title, "appProperties": {} if imported else {**tag, "bpm_kind": "job"}})
        for name, kind in ((f"{title}.pdf", "score"), (f"{title} - Tuba.pdf", "part")):
            self.drive.add({"name": name, "parents": [folder], "appProperties": {**tag, "bpm_kind": kind}})
        db.update_job(job_id, "done", drive_folder_id=folder, **fields)
        return job_id, folder

    def delete(self, who=ALICE, band=None):
        return self.call(who, "delete", f"/bands/{band or self.band}")

    def later(self, **time):
        """Run the hourly cleanup as if this much time had passed."""
        now = datetime.now(timezone.utc) + timedelta(**time)
        with mock.patch.object(band_removal, "datetime", mock.Mock(now=lambda _tz: now)):
            band_removal.remove_deleted()

    def in_trash(self, *ids):
        return [self.drive.in_trash(self.drive.items[i]) for i in ids]


class DeleteTests(RemovalTestCase):
    def test_only_the_person_whose_drive_it_is_may_delete_it(self):
        self.add("bob@example.com", "admin")
        for who, code in ((BOB, "not_your_drive"), (LIB, "forbidden"), (MEM, "forbidden")):
            status, body = self.delete(who)
            self.assertEqual((status, body["code"]), (403, code))
            self.assertEqual(self.call(who, "post", f"/bands/{self.band}/restore")[0], 404)
        self.assertIsNone(db.get_band(self.band)["deleted_at"])

    def test_it_is_hidden_from_everyone_at_once_and_nothing_else_changes(self):
        job, folder = self.score("Carol")
        status, body = self.delete()
        self.assertEqual((status, body["id"], body["can_restore"]), (200, self.band, True))
        week = datetime.fromisoformat(body["removed_after"]) - datetime.fromisoformat(body["deleted_at"])
        self.assertEqual(week, timedelta(days=7))
        for who in (ALICE, LIB, MEM):
            self.assertNotIn(self.band, [b["id"] for b in self.call(who, "get", "/bands")[1]])
            self.assertEqual(self.call(who, "get", "/my-parts", band=self.band)[1]["code"], "not_in_band")
        # without naming a band it would be the first one, which this is
        self.assertEqual(self.call(ALICE, "get", "/jobs")[0], 403)
        self.assertEqual(self.delete()[0], 403)
        self.later(days=6, hours=23)
        self.assertEqual(self.in_trash(folder), [False])
        self.assertIsNotNone(db.get_job(job))

    def test_bringing_it_back_within_the_week(self):
        job, folder = self.score("Carol")
        before = self.people()
        self.delete()
        self.assertEqual([b["name"] for b in self.call(ALICE, "get", "/bands/deleted")[1]], ["My band"])
        self.assertEqual(self.call(BOB, "get", "/bands/deleted")[1], [])
        status, band = self.call(ALICE, "post", f"/bands/{self.band}/restore")
        self.assertEqual((status, band["id"], band["role"]), (200, self.band, "admin"))
        self.assertEqual(self.people(), before)
        self.assertEqual([j["id"] for j in self.call(ALICE, "get", "/jobs")[1]], [job])
        self.assertEqual(self.call(ALICE, "get", "/bands/deleted")[1], [])
        self.later(days=8)
        self.assertEqual(self.in_trash(folder), [False])
        self.assertEqual(self.call(ALICE, "post", f"/bands/{self.band}/restore")[0], 404)

    def test_a_new_band_meanwhile_does_not_take_in_the_old_scores(self):
        self.score("Carol")
        self.delete()
        new = self.call(ALICE, "post", "/bands", {"name": "Next"})[1]["id"]
        self.assertNotEqual(new, self.band)
        self.assertEqual(self.call(ALICE, "get", "/jobs", band=new)[1], [])
        kept, folder = self.score("Hymn", new)
        self.later(days=8)
        self.assertEqual(self.in_trash(folder), [False])
        self.assertEqual([b["id"] for b in self.call(ALICE, "get", "/bands")[1]], [new])
        self.assertEqual([j["id"] for j in self.call(ALICE, "get", "/jobs", band=new)[1]], [kept])


class RemoveTests(RemovalTestCase):
    def setUp(self):
        super().setUp()
        self.job, self.folder = self.score("Carol")
        self.added, self.own_folder = self.score("Hymn", imported=1)
        self.other = self.call(ALICE, "post", "/bands", {"name": "Other"})[1]["id"]
        self.other_job, self.other_folder = self.score("March", self.other)

    def assertGone(self):
        self.assertIsNone(db.get_band(self.band))
        self.assertEqual([j["id"] for j in db.list_jobs(ALICE["sub"])], [self.other_job])
        self.assertEqual(db.list_band_members(self.band), [])

    def test_a_week_later_only_what_the_app_made_for_this_band_goes(self):
        section = db.create_section(ALICE["sub"], "Tubas", ["Tuba"], ["ann@x.org"])
        other_section = db.create_section(ALICE["sub"], "Tubas", ["Tuba"], [], band_id=self.other)
        concert = db.create_concert(ALICE["sub"], "Spring", score_ids=[self.job])
        tags = {"bpm_concert_id": concert}
        outer = self.drive.add({"name": "Spring", "appProperties": {**tags, "bpm_kind": "concert"}})
        shared = self.drive.add({"name": "Tubas Spring", "parents": [outer], "appProperties": {**tags, "bpm_kind": "concert_section"}})
        self.drive.items[shared]["permissions"].append({"id": "p1", "emailAddress": "ann@x.org", "role": "reader"})
        review = db.create_job(ALICE["sub"], "New.pdf")
        db.update_job(review, "review")
        os.makedirs(job_files.job_dir(review))
        loose = self.drive.add({"name": "holiday.jpg"})
        self.delete()
        self.later(days=7, minutes=1)

        self.assertEqual(self.in_trash(self.folder, outer, shared), [True] * 3)
        self.assertEqual(self.drive.readers("Tubas Spring") if self.drive.named("Tubas Spring") else
                         [p["role"] for p in self.drive.items[shared]["permissions"]], ["owner"])
        # the user's own files stay where they were, without the app's tags
        self.assertEqual(self.in_trash(self.own_folder, loose, self.other_folder), [False] * 3)
        own = [i for i in self.drive.items.values() if self.own_folder in i["parents"]]
        self.assertEqual([(i["trashed"], i["appProperties"]) for i in own], [(False, {})] * 2)
        self.assertGone()
        self.assertIsNone(db.get_section(section))
        self.assertIsNotNone(db.get_section(other_section))
        self.assertIsNone(db.get_concert(concert))
        self.assertFalse(os.path.exists(job_files.job_dir(review)))
        # people only this band let in are out of the app; the others aren't
        self.assertIsNone(db.get_user(db.user_id("mem@example.com")))
        self.assertIsNotNone(db.get_user(db.user_id("alice@example.com")))
        self.later(days=9)  # nothing left to do

    def test_the_hourly_cleanup_does_it(self):
        self.delete()
        with mock.patch.object(band_removal, "KEPT_FOR", timedelta(0)):
            pdf_endpoint.clean_up_work()
        self.assertEqual(self.in_trash(self.folder), [True])
        self.assertGone()

    def test_it_waits_for_drive_to_be_connected(self):
        self.delete()
        db.delete_google_account(ALICE["sub"])
        self.later(days=8)
        self.assertEqual(self.in_trash(self.folder), [False])
        self.assertTrue(self.call(ALICE, "get", "/bands/deleted")[1][0]["can_restore"])
        api_tests.connect_drive()
        self.later(days=30)
        self.assertEqual(self.in_trash(self.folder), [True])
        self.assertGone()

    def test_access_taken_away_is_noted(self):
        self.delete()
        with mock.patch.object(drive_client, "list_job_folders", side_effect=RefreshError("invalid_grant: revoked")):
            self.later(days=8)
        self.assertIsNone(db.get_google_account(ALICE["sub"]))
        self.assertIsNotNone(db.get_job(self.job))

    def test_a_removal_cut_short_carries_on_and_cannot_be_undone(self):
        self.score("Second")
        self.delete()
        trash, done = drive_client.trash, []

        def once(service, file_id):
            if done:
                raise concert_tests.http_error(500, "backendError")
            done.append(file_id)
            trash(service, file_id)
        with mock.patch.object(drive_client, "trash", side_effect=once), self.assertLogs(band_removal.log, "ERROR"):
            self.later(days=8)
        self.assertEqual(len(done), 1)
        self.assertFalse(self.call(ALICE, "get", "/bands/deleted")[1][0]["can_restore"])
        self.assertEqual(self.call(ALICE, "post", f"/bands/{self.band}/restore")[1]["code"], "too_late")
        self.later(days=8)
        self.assertGone()
        self.assertEqual(self.in_trash(self.folder, self.other_folder), [True, False])

    def test_one_band_that_fails_does_not_hold_up_another(self):
        db.create_band("Bob's", BOB["sub"], BOB["email"])
        bobs = db.first_band_id(BOB["sub"])
        db.mark_band_deleted(bobs)
        db.upsert_google_account(BOB["sub"], "bob@gmail.com", "x", "root", "s")
        self.delete()
        with mock.patch.object(google_auth, "get_credentials",
                               side_effect=lambda sub: "creds" if sub == ALICE["sub"] else 1 / 0), \
                self.assertLogs(band_removal.log, "ERROR"):
            self.later(days=8)
        self.assertGone()
        self.assertIsNotNone(db.get_band(bobs))

    def test_a_score_still_being_worked_on_is_waited_for(self):
        busy = db.create_job(ALICE["sub"], "Busy.pdf")
        self.delete()
        self.later(days=8)
        self.assertEqual(self.in_trash(self.folder), [False])
        db.update_job(busy, "error")
        self.later(days=8)
        self.assertGone()


if __name__ == "__main__":
    unittest.main()

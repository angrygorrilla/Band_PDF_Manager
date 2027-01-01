"""Opening a saved score again and changing its split, and removing a score."""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fitz  # noqa: E402
from google.auth.exceptions import RefreshError  # noqa: E402

import db  # noqa: E402
import drive_client  # noqa: E402
import job_files  # noqa: E402
import pdf_endpoint  # noqa: E402
import test_api as api_tests  # noqa: E402  (as modules, so their tests are not collected twice)
import test_concerts as concert_tests  # noqa: E402
from test_api import SCORE_TEXT, page_ids, seg  # noqa: E402


class DriveWithContents(concert_tests.FakeDriveService):
    """The fake Drive of the concert tests, keeping what is in each file too."""

    def __init__(self):
        super().__init__()
        self.data, self.fail_upload = {}, None

    def _list(self, q, **kw):
        if " or " in q:
            return super()._list(q, **kw)
        tags = concert_tests.re.findall(r"key='(\w+)' and value='(\w+)'", q)
        return concert_tests.Call(lambda: {"files": [dict(i) for i in self.items.values() if not self.in_trash(i)
                                                     and all(i["appProperties"].get(k) == v for k, v in tags)]})

    @staticmethod
    def contents(media):
        return media.getbytes(0, media.size())

    def _create(self, body, media_body=None, **kw):
        data = media_body and self.contents(media_body)

        def run():
            if body["name"] == self.fail_upload:
                raise concert_tests.http_error(500, "backendError")
            file_id = super(DriveWithContents, self)._create(body, **kw).execute()["id"]
            self.data[file_id] = data
            return {"id": file_id}
        return concert_tests.Call(run)

    def _update(self, fileId, body, media_body=None, **kw):
        data = media_body and self.contents(media_body)

        def run():
            tags = {**self.items[fileId]["appProperties"], **body.get("appProperties", {})}  # Drive adds to the tags
            super(DriveWithContents, self)._update(fileId, {**body, "appProperties": tags}, **kw).execute()
            if data:
                self.data[fileId] = data
            return {"id": fileId}
        return concert_tests.Call(run)

    def of_score(self, job_id):
        """{file name: (id, its pages, the folder it is in)} of a score's files not in the trash."""
        return {i["name"]: (i["id"], page_ids(self.data[i["id"]]), self.items[i["parents"][0]]["name"])
                for i in self.items.values() if i["appProperties"].get("bpm_kind") in ("score", "part")
                and i["appProperties"]["bpm_job_id"] == job_id and not self.in_trash(i)}


class ReopenTestCase(concert_tests.ConcertTestCase):
    SPLIT = [seg("Unlabelled pages", 1, 1, True), seg("Flute", 2, 2), seg("Trumpet", 3, 4), seg("Tuba", 5, 6)]

    def setUp(self):
        super().setUp()
        self.drive = DriveWithContents()
        self.scans = 0
        for p in [mock.patch.object(drive_client, "build_service", return_value=self.drive),
                  mock.patch.object(drive_client, "download",
                                    side_effect=lambda service, file_id, out: out.write(self.drive.data[file_id])),
                  mock.patch.object(pdf_endpoint, "read_pages", side_effect=self.scan)]:
            p.start()
            self.addCleanup(p.stop)
        self.drive.items["root-id"] = {"id": "root-id", "name": "Band PDF Manager", "trashed": False, "parents": [],
                                       "appProperties": {}, "permissions": []}
        self.job_id = self.saved("Carol.pdf", self.SPLIT)

    def scan(self, pdf_path, pages_dir):
        self.scans += 1
        os.makedirs(pages_dir, exist_ok=True)
        return SCORE_TEXT

    def saved(self, filename, segments, **body):
        job_id = db.create_job("google-oauth2|alice", filename)
        os.makedirs(job_files.job_dir(job_id))
        api_tests.make_pdf(os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME), 6)
        pdf_endpoint.run_task(pdf_endpoint.READ, job_id)
        self.save(job_id, segments, **body)
        self.assertEqual(db.get_job(job_id)["status"], "done")
        self.scans = 0
        return job_id

    def save(self, job_id, segments, **body):
        self.call("put", f"/jobs/{job_id}/split", {"segments": segments, **body})
        self.work()
        return db.get_job(job_id)

    def reopen(self):
        job = self.call("post", f"/jobs/{self.job_id}/reopen", {}, 202)
        self.assertEqual((job["status"], job["replaces"]), ("queued", self.job_id))
        self.work()
        return job["id"]

    def proposal(self, job_id):
        return self.call("get", f"/jobs/{job_id}/split")


class ReopenTests(ReopenTestCase):
    def test_it_starts_from_the_saved_split_and_changes_nothing_yet(self):
        writes = list(self.drive.writes)
        new_id = self.reopen()
        body = self.proposal(new_id)
        self.assertEqual(body["proposed_split"]["source"], "saved")
        self.assertEqual([(s["name"], s["first"], s["skip"]) for s in body["proposed_split"]["segments"]],
                         [("Unlabelled pages", 1, True), ("Flute", 2, False), ("Trumpet", 3, False), ("Tuba", 5, False)])
        self.assertEqual(body["ocr_text_per_page"][1], ["Tuba"])  # what the first scan read is still there
        self.assertEqual((self.scans, self.drive.writes), (0, writes))
        self.assertEqual([s["job_id"] for s in self.call("get", "/files")], [self.job_id])

    def test_saving_replaces_only_what_changed(self):
        before = self.drive.of_score(self.job_id)
        new_id = self.reopen()
        job = self.save(new_id, [seg("Flute", 1, 2), seg("Trumpet", 3, 3), seg("Trumpet 2", 4, 4), seg("Tuba", 5, 6)])
        self.assertEqual((job["status"], job["error"]), ("done", None))
        after = self.drive.of_score(self.job_id)
        self.assertEqual({name: rest for name, (_, *rest) in after.items()}, {
            "Carol.pdf": [[0, 1, 2, 3, 4, 5], "Carol"], "Carol - Flute.pdf": [[0, 1], "Flutes"],
            "Carol - Trumpet 1.pdf": [[2], "Trumpets"], "Carol - Trumpet 2.pdf": [[3], "Trumpets"],
            "Carol - Tuba.pdf": [[4, 5], "Low Brass"]})
        self.assertEqual({n for n in after if after[n][0] == before.get(n, [None])[0]}, {"Carol.pdf", "Carol - Tuba.pdf"})
        self.assertEqual(self.drive.of_score(new_id), {})
        with fitz.open(stream=self.drive.data[after["Carol.pdf"][0]], filetype="pdf") as doc:
            self.assertEqual([t[1:] for t in doc.get_toc()], [["Flute", 1], ["Trumpet 1", 3], ["Trumpet 2", 4], ["Tuba", 5]])
        # one score in the list, and the next change starts from this one, with its section folder used again
        [score] = self.call("get", "/files")
        self.assertEqual((score["job_id"], len(score["parts"])), (self.job_id, 4))
        self.assertEqual(db.get_job(self.job_id)["parts_count"], 4)
        again = self.reopen()
        self.assertEqual(len(self.proposal(again)["proposed_split"]["segments"]), 4)
        self.save(again, [seg("Flute", 1, 2), seg("Trumpet 1", 3, 3), seg("Trumpet 3", 4, 4), seg("Tuba", 5, 6)])
        self.assertEqual(sum(w == ("create", "Trumpets") for w in self.drive.writes), 1)

    def test_saving_with_no_changes_keeps_every_file(self):
        before = self.drive.of_score(self.job_id)
        self.save(self.reopen(), self.SPLIT)
        self.assertEqual(self.drive.of_score(self.job_id), before)

    def test_a_part_moved_to_another_folder_and_one_deleted_in_drive_are_made(self):
        tuba = self.drive.of_score(self.job_id)["Carol - Tuba.pdf"][0]
        self.drive.items[tuba]["trashed"] = True
        self.save(self.reopen(), [*self.SPLIT[:1], {**self.SPLIT[1], "folder": "Woodwinds"}, *self.SPLIT[2:]])
        after = self.drive.of_score(self.job_id)
        self.assertEqual(after["Carol - Flute.pdf"][2], "Woodwinds")
        self.assertIn("Carol - Tuba.pdf", after)

    def test_flattening_is_remembered(self):
        split = [seg("Flute", 1, 2), seg("Trumpet 1", 3, 3), seg("Trumpet 2", 4, 4), seg("Tuba", 5, 6)]
        self.save(self.reopen(), split)
        before = self.drive.of_score(self.job_id)
        new_id = self.reopen()
        self.assertFalse(self.proposal(new_id)["proposed_split"]["flat"])
        self.save(new_id, split, flat=True)
        after = self.drive.of_score(self.job_id)
        self.assertEqual({folder for _, _, folder in after.values()}, {"Carol"})
        self.assertEqual({n for n in after if after[n] == before[n]}, {"Carol.pdf"})
        # opened again it is still flat, even if its pages are scanned again
        new_id = self.reopen()
        self.assertTrue(self.proposal(new_id)["proposed_split"]["flat"])
        self.call("post", f"/jobs/{new_id}/scan", {})
        self.work()
        self.assertTrue(self.proposal(new_id)["proposed_split"]["flat"])

    def saved_before_sections(self, flat=False):
        """Put the score back to how it was saved before there were section folders."""
        split = [seg("Flute", 1, 2), seg("Trumpet 1", 3, 3), seg("Trumpet 2", 4, 4), seg("Tuba", 5, 6)]
        with mock.patch.object(pdf_endpoint, "uses_sections", return_value=False):
            self.save(self.reopen(), split, flat=flat)
        final = db.get_job(self.job_id)["final_split"]
        db.update_job(self.job_id, "done", final_split={k: v for k, v in final.items() if k != "sections"})
        return split, self.drive.of_score(self.job_id)

    def test_a_score_saved_before_sections_keeps_its_instrument_folders(self):
        split, before = self.saved_before_sections()
        self.assertEqual({folder for _, _, folder in before.values()}, {"Carol", "Trumpet"})
        new_id = self.reopen()
        self.assertFalse(self.proposal(new_id)["proposed_split"]["sections"])
        self.save(new_id, split)
        self.assertEqual(self.drive.of_score(self.job_id), before)  # no file moved, so no link changed

    def test_a_flat_score_saved_before_sections_gets_them_when_it_is_no_longer_flat(self):
        split, before = self.saved_before_sections(flat=True)
        self.assertEqual({folder for _, _, folder in before.values()}, {"Carol"})
        new_id = self.reopen()
        proposed = self.proposal(new_id)["proposed_split"]
        self.assertEqual((proposed["flat"], proposed["sections"]), (True, True))
        self.save(new_id, split)
        self.assertEqual({folder for _, _, folder in self.drive.of_score(self.job_id).values()},
                         {"Carol", "Flutes", "Trumpets", "Low Brass"})

    def test_renaming_a_saved_score_keeps_its_files(self):
        before = self.drive.of_score(self.job_id)
        job = self.save(self.reopen(), [seg("Flute", 1, 2), *self.SPLIT[2:]], title="Silent Night")
        self.assertEqual((job["status"], job["error"]), ("done", None))
        after = self.drive.of_score(self.job_id)
        self.assertEqual({name: folder for name, (_, _, folder) in after.items()}, {
            "Silent Night.pdf": "Silent Night", "Silent Night - Flute.pdf": "Flutes",
            "Silent Night - Trumpet.pdf": "Trumpets", "Silent Night - Tuba.pdf": "Low Brass"})
        for part in (".pdf", " - Trumpet.pdf", " - Tuba.pdf"):
            self.assertEqual(after[f"Silent Night{part}"][0], before[f"Carol{part}"][0])
        [score] = self.call("get", "/files")
        self.assertEqual((score["title"], len(score["parts"])), ("Silent Night", 3))
        self.assertEqual(self.proposal(self.reopen())["job"]["title"], "Silent Night")

    def test_files_that_could_not_be_renamed_are_named(self):
        new_id, tuba, rename = self.reopen(), self.drive.of_score(self.job_id)["Carol - Tuba.pdf"][0], drive_client.rename

        def stuck(service, file_id, name):
            if file_id == tuba:
                raise concert_tests.http_error(500, "backendError")
            rename(service, file_id, name)
        with mock.patch.object(drive_client, "rename", side_effect=stuck):
            job = self.save(new_id, self.SPLIT, title="Silent Night")
        self.assertIn("Your changes are saved", job["error"])
        self.assertIn("Carol - Tuba.pdf", job["error"])
        self.assertIn("Silent Night - Flute.pdf", self.drive.of_score(self.job_id))

    def test_a_failed_save_leaves_the_score_as_it_was(self):
        before = self.drive.of_score(self.job_id)
        new_id = self.reopen()
        self.drive.fail_upload = "Carol - Oboe.pdf"
        job = self.save(new_id, [seg("Flute", 1, 2), seg("Oboe", 3, 4), seg("Tuba", 5, 6)])
        self.assertEqual(job["status"], "error")
        self.assertEqual(self.drive.of_score(self.job_id), before)
        self.assertEqual(db.get_job(self.job_id)["final_split"]["segments"][1]["first"], 2)

    def test_old_files_that_stay_behind_are_named(self):
        flute = self.drive.of_score(self.job_id)["Carol - Flute.pdf"][0]
        new_id, trash = self.reopen(), drive_client.trash

        def stuck(service, file_id):
            if file_id == flute:
                raise concert_tests.http_error(500, "backendError")
            trash(service, file_id)
        with mock.patch.object(drive_client, "trash", side_effect=stuck):
            job = self.save(new_id, [seg("Flute", 1, 2), *self.SPLIT[2:]])
        self.assertIn("Your changes are saved", job["error"])
        self.assertIn("Carol - Flute.pdf", job["error"])

    def test_opening_it_twice_gives_the_same_job_and_cancelling_changes_nothing(self):
        before = self.drive.of_score(self.job_id)
        new_id = self.reopen()
        self.assertEqual(self.call("post", f"/jobs/{self.job_id}/reopen", {})["id"], new_id)
        self.call("delete", f"/jobs/{new_id}")
        self.assertEqual(self.drive.of_score(self.job_id), before)
        self.assertEqual(len(self.call("get", "/files")), 1)
        self.assertNotEqual(self.reopen(), new_id)

    def test_it_can_be_scanned_again(self):
        new_id = self.reopen()
        self.call("post", f"/jobs/{new_id}/scan", {})
        self.work()
        self.assertEqual((self.scans, self.proposal(new_id)["proposed_split"]["source"]), (1, "scan"))
        self.assertEqual(self.save(new_id, self.SPLIT)["status"], "done")

    def test_a_score_whose_pdf_changed_in_drive_is_read_afresh(self):
        path = os.path.join(tempfile.mkdtemp(), "longer.pdf")
        api_tests.make_pdf(path, 8)
        with open(path, "rb") as f:
            self.drive.data[self.drive.of_score(self.job_id)["Carol.pdf"][0]] = f.read()
        self.assertEqual(self.proposal(self.reopen())["proposed_split"]["source"], "scan")

    def test_a_score_gone_from_drive(self):
        self.drive.items[self.drive.of_score(self.job_id)["Carol.pdf"][0]]["trashed"] = True
        job = db.get_job(self.reopen())
        self.assertEqual(job["status"], "error")
        self.assertIn("no longer in your Google Drive", job["error"])

    def test_access_lost_while_opening(self):
        with mock.patch.object(drive_client, "list_job_files", side_effect=RefreshError("invalid_grant: revoked")):
            job = db.get_job(self.reopen())
        self.assertIn("Connect Drive again", job["error"])

    def test_only_the_owners_saved_scores_can_be_opened(self):
        bob = {"sub": "google-oauth2|bob", "email": "bob@example.com"}
        self.call("post", f"/jobs/{self.job_id}/reopen", {}, 404, **bob)
        self.call("delete", f"/scores/{self.job_id}", status=404, **bob)
        self.call("post", f"/jobs/{self.reopen()}/reopen", {}, 404)  # it is not saved yet
        self.assertEqual(self.client.post(f"/jobs/{self.job_id}/reopen").status_code, 401)
        self.assertEqual(self.client.delete(f"/scores/{self.job_id}").status_code, 401)
        db.delete_google_account("google-oauth2|alice")
        self.call("post", f"/jobs/{self.job_id}/reopen", {}, 409)


class ReopenedConcertTests(ReopenTestCase):
    def test_the_next_update_swaps_the_replaced_copies(self):
        self.section(emails="")
        concert_id = self.concert(self.job_id)
        self.sync(concert_id)
        self.save(self.reopen(), [*self.SPLIT[:2], seg("Trumpet 1", 3, 3), seg("Trumpet 2", 4, 4), self.SPLIT[3]])
        plan = self.plan(concert_id)
        self.assertEqual(plan["missing"], [])  # replaced, not lost: nothing to ask
        [trumpets] = plan["sections"]
        self.assertEqual((trumpets["to_remove"], trumpets["to_copy"]),
                         (["Carol - Trumpet.pdf"], ["Carol - Trumpet 1.pdf", "Carol - Trumpet 2.pdf"]))
        self.sync(concert_id)
        self.assertEqual(self.drive.tree()["Trumpets Christmas 2026"], ["Carol - Trumpet 1.pdf", "Carol - Trumpet 2.pdf"])

    def test_parts_that_did_not_change_are_not_copied_again(self):
        self.section(emails="")
        concert_id = self.concert(self.job_id)
        self.sync(concert_id)
        self.save(self.reopen(), [seg("Flute", 1, 2), *self.SPLIT[2:]])
        self.assertEqual(self.left_to_do(concert_id), [])

    def test_the_next_update_renames_the_copies_of_a_renamed_score(self):
        self.section(emails="")
        concert_id = self.concert(self.job_id)
        self.sync(concert_id)
        [copy] = [i["id"] for i in self.drive.items.values() if i["appProperties"].get("bpm_kind") == "concert_part"]
        self.save(self.reopen(), self.SPLIT, title="Silent Night")
        plan = self.plan(concert_id)
        self.assertEqual((plan["scores"][0]["title"], plan["sections"][0]["to_rename"]),
                         ("Silent Night", ["Silent Night - Trumpet.pdf"]))
        self.assertEqual(self.left_to_do(concert_id), [])  # nothing to copy or remove
        self.sync(concert_id)
        self.assertEqual(self.drive.tree()["Trumpets Christmas 2026"], ["Silent Night - Trumpet.pdf"])
        self.assertEqual(self.drive.items[copy]["name"], "Silent Night - Trumpet.pdf")
        self.assertEqual(self.plan(concert_id)["sections"][0]["to_rename"], [])

    def test_removing_a_score_leaves_its_copies(self):
        self.section(emails="")
        concert_id = self.concert(self.job_id)
        self.sync(concert_id)
        self.save(self.reopen(), self.SPLIT)
        self.call("delete", f"/scores/{self.job_id}")
        self.assertEqual(self.call("get", "/files"), [])
        plan = self.plan(concert_id)
        self.assertEqual((plan["scores"][0]["in_drive"], self.left_to_do(concert_id)), (False, []))
        self.drive.items[db.get_job(self.job_id)["drive_folder_id"]]["trashed"] = False  # restored in Drive
        self.assertEqual(len(self.call("get", "/files")), 1)


class FlatScoreTests(ReopenTestCase):
    """Parts are told apart by their tags in Drive, never by the folder they are in, so a flat score needs no more."""
    SPLIT = [seg("Flute", 1, 1), seg("Trumpet 1", 2, 2), seg("Trumpet 2", 3, 3), seg("Horn in F", 4, 4),
             seg("Horn in E♭", 5, 5), seg("Tuba", 6, 6)]

    def setUp(self):
        super().setUp()
        self.flat_id = self.saved("Carol.pdf", self.SPLIT, flat=True)

    def test_your_scores_and_concerts_see_the_same_parts_flat_or_in_folders(self):
        folders = [{f for _, _, f in self.drive.of_score(j).values()} for j in (self.job_id, self.flat_id)]
        self.assertEqual(folders, [{"Carol", "Flutes", "Trumpets", "Horns", "Low Brass"}, {"Carol"}])

        listed = {s["job_id"]: [(p["name"], p["instrument"]) for p in s["parts"]] for s in self.call("get", "/files")}
        self.assertEqual(len(listed[self.flat_id]), 6)
        self.assertEqual(listed[self.flat_id], listed[self.job_id])

        # a section, someone who plays only Trumpet 2, and one with two keys of an instrument
        self.call("post", "/sections", {"name": "Trumpets", "instruments": ["Trumpet"], "emails": ["ann@x.org", "bob@x.org"],
                                        "players": {"bob@x.org": ["Trumpet 2"]}}, 201)
        self.section("Horns", ["Horn"], "")
        copies = [[(s["name"], s["to_copy"]) for s in self.plan(self.concert(j, name=n))["sections"]]
                  for j, n in ((self.job_id, "In folders"), (self.flat_id, "Flat"))]
        self.assertEqual(sorted(copies[1]), [
            ("Horns", ["Carol - Horn in E♭.pdf", "Carol - Horn in F.pdf"]), ("Trumpet 2", ["Carol - Trumpet 2.pdf"]),
            ("Trumpets", ["Carol - Trumpet 1.pdf", "Carol - Trumpet 2.pdf"])])
        self.assertEqual(copies[0], copies[1])


if __name__ == "__main__":
    unittest.main()

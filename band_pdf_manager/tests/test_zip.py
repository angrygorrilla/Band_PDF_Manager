"""Uploading a zipped folder of a score's parts: reading it, checking it, and saving the files to Drive."""
import io
import os
import sys
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db  # noqa: E402
import drive_client  # noqa: E402
import job_files  # noqa: E402
import pdf_endpoint  # noqa: E402
import test_concerts as concert_tests  # noqa: E402  (as modules, so their tests are not collected twice)
import test_reopen as reopen_tests  # noqa: E402
import zip_scores  # noqa: E402
from test_api import bearer  # noqa: E402

PDF = b"%PDF-1.4 "


def make_zip(files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


SLEIGH = {"Sleigh Ride/": b"", "Sleigh Ride/Trumpets/2.pdf": PDF + b"t2", "Sleigh Ride/Trumpets/1.pdf": PDF + b"t1",
          "Sleigh Ride/Tuba/tuba.pdf": PDF + b"tuba", "Sleigh Ride/score.pdf": PDF + b"all",
          "Sleigh Ride/notes.txt": b"hello", "__MACOSX/Sleigh Ride/._score.pdf": b"x", "Sleigh Ride/.DS_Store": b"x"}


class ZipTestCase(concert_tests.ConcertTestCase):
    def setUp(self):
        super().setUp()
        self.drive = reopen_tests.DriveWithContents()
        self.drive.contents = lambda media: media.getbytes(0, media.size())
        p = mock.patch.object(drive_client, "build_service", return_value=self.drive)
        p.start()
        self.addCleanup(p.stop)

    def upload(self, files, name="Sleigh Ride-20261227T064012Z-1-001.zip"):
        """Upload a zip (files, or its bytes) and read it; returns the job's id."""
        started = self.call("post", "/jobs", {"filename": name, "size": 10}, 201)
        self.assertEqual(started["upload"]["headers"], {"Content-Type": "application/zip"})
        job_id = started["job"]["id"]
        self.client.put(f"/jobs/{job_id}/file", data=files if isinstance(files, bytes) else make_zip(files), headers=bearer())
        self.call("post", f"/jobs/{job_id}/uploaded", None, 202)
        self.work()
        return job_id

    def scan(self, *args):
        return self.call("get", f"/jobs/{self.upload(*args)}/zip")["scan"]

    def error(self, *args):
        job = db.get_job(self.upload(*args))
        self.assertEqual(job["status"], "error")
        self.assertFalse(os.path.exists(job_files.job_dir(job["id"])))
        return job["error"]

    def save(self, job_id, status=200, title="Sleigh Ride", **files):
        return self.call("put", f"/jobs/{job_id}/zip", {"title": title, "files": [
            {"id": i, "part": n.replace("_", " "), "score": n == "Full_score"} for n, i in files.items()]}, status)


class ReadTests(ZipTestCase):
    def test_what_is_in_a_zipped_folder(self):
        got = self.scan(SLEIGH)
        self.assertEqual([(f["folder"], f["name"], (f["suggestions"] or {}).get("both"), f["problem"]) for f in got["files"]], [
            ("Sleigh Ride", "notes.txt", None, "Not a PDF"), ("Sleigh Ride", "score.pdf", "Full score", None),
            ("Trumpets", "1.pdf", "Trumpet 1", None), ("Trumpets", "2.pdf", "Trumpet 2", None), ("Tuba", "tuba.pdf", "Tuba", None)])
        self.assertEqual((got["title"], got["use"]), ("Sleigh Ride", {"names": True, "folders": True}))

    def test_titles(self):
        for name, files, title in (
                ("x.zip", ["Carol - Flute.pdf", "Carol - Oboe.pdf"], "Carol"),
                ("Carol_of_Bells-20261227T064012Z-3-001.zip", ["Flute.pdf", "Oboe.pdf"], "Carol of Bells"),
                ("x.zip", ["Music/Carol/Trumpets/1.pdf", "Music/Carol/Trumpets/2.pdf"], "Carol"),
                ("Carol.zip", ["Trumpets/1.pdf", "Flutes/2.pdf"], "Carol")):
            self.assertEqual(self.scan({n: PDF for n in files}, name)["title"], title, files)

    def test_names_from_a_mac(self):
        data = make_zip({"Noel/Fl\u00fbte.pdf": PDF})
        # clear the flag that says the name is UTF-8, in both places it is kept
        for mark, at in ((b"PK\x03\x04", 7), (b"PK\x01\x02", 9)):
            i = data.index(mark) + at
            data = data[:i] + b"\x00" + data[i + 1:]
        self.assertEqual(self.scan(data)["files"][0]["name"], "Fl\u00fbte.pdf")

    def test_files_that_are_no_use(self):
        with mock.patch.object(pdf_endpoint, "MAX_UPLOAD_BYTES", 5000):
            got = self.scan({"a.pdf": b"not one", "b.pdf": PDF, "c.pdf": PDF + b"x" * 6000})
        self.assertEqual([f["problem"] for f in got["files"]], ["Not a PDF", None, "Larger than 0 MB"])

    def test_zips_that_cannot_be_read(self):
        self.assertIn("Could not open this zip", self.error(b"PK\x03\x04 broken"))
        self.assertIn("no PDFs", self.error({"a.txt": b"x"}))
        self.assertIn("more than 200", self.error({f"{i}.pdf": PDF for i in range(201)}))
        locked = bytearray(make_zip({"a.pdf": PDF}))
        locked[locked.index(b"PK\x01\x02") + 8] |= 1
        self.assertIn("password", self.error(bytes(locked)))

    def test_a_file_that_is_not_a_zip(self):
        job_id = self.call("post", "/jobs", {"filename": "a.zip"}, 201)["job"]["id"]
        self.client.put(f"/jobs/{job_id}/file", data=PDF, headers=bearer())
        self.assertEqual(self.call("post", f"/jobs/{job_id}/uploaded", None, 400)["code"], "bad_file_type")


class SaveTests(ZipTestCase):
    def ids(self, job_id):
        files = self.call("get", f"/jobs/{job_id}/zip")["scan"]["files"]
        return {f["name"]: f["id"] for f in files}

    def test_the_files_go_to_drive_and_concerts(self):
        job_id = self.upload(SLEIGH)
        i = self.ids(job_id)
        self.save(job_id, title="Sleigh Ride!", Trumpet_1=i["1.pdf"], Trumpet_2=i["2.pdf"], Tuba=i["tuba.pdf"], Full_score=i["score.pdf"])
        self.work()
        [score] = self.call("get", "/files")
        self.assertEqual((score["title"], score["has_split"], score["imported"]), ("Sleigh Ride!", False, False))
        made = {f["name"]: f for f in self.drive.items.values()}
        self.assertEqual({n: self.drive.data[f["id"]] for n, f in made.items() if self.drive.data.get(f["id"])}, {
            "Sleigh Ride!.pdf": PDF + b"all", "Sleigh Ride! - Trumpet 1.pdf": PDF + b"t1",
            "Sleigh Ride! - Trumpet 2.pdf": PDF + b"t2", "Sleigh Ride! - Tuba.pdf": PDF + b"tuba"})
        self.assertEqual(made["Sleigh Ride! - Trumpet 1.pdf"]["parents"], [made["Trumpets"]["id"]])
        self.assertEqual(db.get_job(job_id)["parts_count"], 3)
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))
        self.call("post", f"/jobs/{job_id}/reopen", None, 409)
        self.section()
        concert = self.concert(job_id)
        self.sync(concert)
        self.assertEqual(self.drive.tree()["Trumpets Christmas 2026"], ["Sleigh Ride! - Trumpet 1.pdf", "Sleigh Ride! - Trumpet 2.pdf"])
        # these copies are the app's own, so removing the score takes them away
        self.call("delete", f"/scores/{job_id}")
        self.assertTrue(made["Sleigh Ride!"]["trashed"])

    def test_no_full_score_needed(self):
        job_id = self.upload({"Tuba.pdf": PDF})
        self.save(job_id, Tuba=self.ids(job_id)["Tuba.pdf"])
        self.work()
        [score] = self.call("get", "/files")
        self.assertIsNone(score["score"])
        self.assertEqual([p["instrument"] for p in score["parts"]], ["Tuba"])

    def test_checks(self):
        job_id = self.upload(SLEIGH)
        i = self.ids(job_id)
        self.save(job_id, 400, Tuba="99")
        self.save(job_id, 400, Tuba=i["notes.txt"])
        self.save(job_id, 400, title="", Tuba=i["tuba.pdf"])
        self.call("get", f"/jobs/{job_id}/split", None, 409)
        self.call("put", f"/jobs/{job_id}/split", {"segments": []}, 409)
        self.call("get", f"/jobs/{job_id}/zip", None, 404, sub="google-oauth2|bob")
        self.assertEqual(self.call("delete", f"/jobs/{job_id}")["status"], "cancelled")
        self.save(job_id, 409, Tuba=i["tuba.pdf"])

    def test_damaged_or_oversized_files_fail_the_job(self):
        data = make_zip({"Tuba.pdf": PDF + os.urandom(200000)})
        at = data.index(b"Tuba.pdf") + 150000
        job_id = self.upload(data[:at] + bytes([data[at] ^ 255]) + data[at + 1:])
        self.save(job_id, Tuba=self.ids(job_id)["Tuba.pdf"])
        self.work()
        self.assertIn("damaged", db.get_job(job_id)["error"])
        with self.assertRaises(zip_scores.ZipError):
            path = os.path.join(self.tmp, "x.zip")
            with open(path, "wb") as f:
                f.write(make_zip({"Tuba.pdf": PDF}))
            list(zip_scores.extract(path, [{"id": "0", "part": "Tuba"}], os.path.join(self.tmp, "out"), 3))


if __name__ == "__main__":
    unittest.main()

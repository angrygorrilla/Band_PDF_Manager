"""Bookmarks: written on what is saved to Drive, and read from an upload in place of OCR."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fitz  # noqa: E402

import bookmarks  # noqa: E402
import db  # noqa: E402
import job_files  # noqa: E402
import pdf_endpoint  # noqa: E402
import splits  # noqa: E402
import test_api as api_tests  # noqa: E402  (as a module, so its tests are not collected twice)
from test_api import bearer, make_pdf, page_ids, seg  # noqa: E402


class BookmarkFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.pdf, self.out = os.path.join(self.dir, "score.pdf"), os.path.join(self.dir, "out.pdf")

    def score(self, pages, toc=(), **save):
        make_pdf(self.pdf, pages)
        with fitz.open(self.pdf) as doc:
            doc.set_toc([list(t) for t in toc])
            data = doc.tobytes(**save)
        with open(self.pdf, "wb") as f:
            f.write(data)
        return self.pdf

    def write(self, segments, source=None):
        bookmarks.write(source or self.pdf, self.out, segments, splits.segment_names(segments))
        with fitz.open(self.out) as doc:
            return [tuple(t) for t in doc.get_toc(simple=True)]

    def split(self, path=None):
        found = bookmarks.read(path or self.pdf)
        return found and [(s["name"], s["first"], s["last"], s["skip"]) for s in found["segments"]]

    def test_a_saved_score_gives_its_split_back(self):
        self.score(7)
        segments = [seg("Unlabelled pages", 1, 1, True), seg("Trumpet", 2, 3), seg("Trumpet 2", 4, 4),
                    seg("Kazoo Choir", 5, 5), seg("", 6, 6, True), seg("Trumpet 2", 7, 7)]
        self.assertEqual(self.write(segments), [
            (1, "Unlabelled pages (not saved)", 1), (1, "Trumpet 1", 2), (1, "Trumpet 2", 4), (1, "Kazoo Choir", 5),
            (1, "(not saved)", 6), (1, "Trumpet 2", 7)])
        self.assertEqual(self.split(self.out), [
            ("Unlabelled pages", 1, 1, True), ("Trumpet 1", 2, 3, False), ("Trumpet 2", 4, 4, False),
            ("Kazoo Choir", 5, 5, False), ("", 6, 6, True), ("Trumpet 2", 7, 7, False)])
        with open(self.out, "rb") as f:
            self.assertEqual(page_ids(f.read()), list(range(7)))

    def test_the_scores_own_bookmarks_are_kept_once(self):
        self.score(3, [(1, "I. March", 1), (2, "Trio", 2), (1, "II. Waltz", 3)])
        ours = [(1, "Flute", 1), (1, "Tuba", 2)]
        theirs = [(1, "Original bookmarks", 1), (2, "I. March", 1), (3, "Trio", 2), (2, "II. Waltz", 3)]
        self.assertEqual(self.write([seg("Flute", 1, 1), seg("Tuba", 2, 3)]), ours + theirs)
        again = os.path.join(self.dir, "again.pdf")
        shutil.copy(self.out, again)
        self.assertEqual(self.split(again), [("Flute", 1, 1, False), ("Tuba", 2, 3, False)])
        self.assertEqual(self.write([seg("Flute", 1, 2), seg("Tuba", 3, 3)], again), [(1, "Flute", 1), (1, "Tuba", 3)] + theirs)

    def test_a_protected_score_can_be_bookmarked(self):
        self.score(2, encryption=fitz.PDF_ENCRYPT_AES_256, owner_pw="secret", permissions=int(fitz.PDF_PERM_PRINT))
        self.assertEqual(self.write([seg("Flute", 1, 1), seg("Tuba", 2, 2)]), [(1, "Flute", 1), (1, "Tuba", 2)])

    def test_a_publishers_bookmarks_are_read_when_all_name_parts(self):
        self.score(9, [(1, "Hands of Mercy", 1), (2, "Full Score", 2), (2, "1st Bb Clarinet", 4), (2, "2nd Bb Clarinet", 5),
                       (2, "Euphonium T.C.", 6), (2, "Euphonium B.C.", 8)])
        self.assertEqual(self.split(), [
            ("Unlabelled pages", 1, 1, True), ("Conductor", 2, 3, False), ("Clarinet 1", 4, 4, False),
            ("Clarinet 2", 5, 5, False), ("Euphonium T.C.", 6, 7, False), ("Euphonium B.C.", 8, 9, False)])

    def test_other_bookmarks_are_not_taken_for_parts(self):
        for toc in ([], [(1, "Flute", 1)], [(1, "I. March", 1), (1, "II. Waltz", 2)],
                    [(1, "Flute", 1), (1, "Letter A", 2)], [(1, "Trumpet Voluntary", 1), (1, "Clarinet Polka", 2)],
                    [(1, "Flute", 1), (1, "Oboe", 1)], [(1, "Flute", 3), (1, "Oboe", 2)]):
            with self.subTest(toc=toc):
                self.score(3, toc)
                self.assertIsNone(self.split())

    def test_our_bookmarks_are_not_trusted_once_pages_have_changed(self):
        self.score(4)
        self.write([seg("Flute", 1, 2), seg("Tuba", 3, 4)])
        with fitz.open(self.out) as doc:
            doc.delete_page(0)
            doc.save(self.pdf)
        self.assertIsNone(self.split())

    def test_a_file_that_cannot_be_read_has_none(self):
        with open(self.pdf, "wb") as f:
            f.write(b"not a pdf")
        with self.assertLogs("bookmarks", "ERROR"):
            self.assertIsNone(self.split())


class BookmarkJobTests(api_tests.WorkerTestCase):
    def bookmarked_job(self):
        job_id = self.make_job()
        path = os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME)
        with fitz.open(path) as doc:
            doc.set_toc([[1, "Flute", 1], [1, "Trumpet 1", 3], [1, "Trumpet 2", 5]])
            doc.saveIncr()
        return job_id

    def get_split(self, job_id):
        return self.client.get(f"/jobs/{job_id}/split", headers=bearer()).get_json()

    def test_saved_files_are_bookmarked(self):
        job_id = self.make_job()
        self.read(job_id)
        self.assertEqual(self.save(job_id, [seg("Tuba", 1, 2), seg("Horn", 3, 5), seg("Tuba", 6, 6)]).status_code, 200)
        tocs = {name: [t[1:] for t in fitz.open(stream=data, filetype="pdf").get_toc()] for name, _, _, data in self.drive.files}
        self.assertEqual(tocs, {"Hands of Mercy.pdf": [["Tuba", 1], ["Horn", 3], ["Tuba", 6]],
                                "Hands of Mercy - Tuba.pdf": [["Tuba", 1]], "Hands of Mercy - Horn.pdf": [["Horn", 1]]})

    def test_a_score_that_cannot_be_bookmarked_is_still_saved(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(bookmarks, "write", side_effect=RuntimeError("odd file")):
            self.save(job_id, [seg("Tuba", 1, 6)])
        self.assertEqual(db.get_job(job_id)["status"], "done")
        self.assertEqual(page_ids(self.drive.files[0][3]), list(range(6)))

    def test_a_bookmarked_score_is_not_scanned(self):
        job_id = self.bookmarked_job()
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=AssertionError("should not scan")):
            self.assertEqual(self.read(job_id)["status"], "review")
        split = self.get_split(job_id)["proposed_split"]
        self.assertEqual(split["source"], "bookmarks")
        self.assertEqual(split["segments"], [seg("Flute", 1, 2), seg("Trumpet 1", 3, 4), seg("Trumpet 2", 5, 6)])
        self.assertEqual(self.client.get(f"/jobs/{job_id}/pages/6.png", headers=bearer()).status_code, 200)

    def test_the_librarian_can_have_it_scanned_after_all(self):
        job_id = self.bookmarked_job()
        self.read(job_id)
        scan = f"/jobs/{job_id}/scan"
        self.assertEqual(self.client.post(scan, headers=bearer(sub="google-oauth2|bob", email="bob@example.com")).status_code, 404)
        self.assertEqual(self.client.post(scan, headers=bearer()).get_json()["status"], "queued")
        self.assertEqual(self.client.post(scan, headers=bearer()).status_code, 409)
        with mock.patch.object(pdf_endpoint, "read_pages", return_value=api_tests.SCORE_TEXT):
            pdf_endpoint.run_task(*pdf_endpoint.data_queue.get_nowait())
        split = self.get_split(job_id)["proposed_split"]
        self.assertEqual((split["source"], split["segments"][1]["name"]), ("scan", "Tuba"))
        self.assertEqual(self.client.post(scan, headers=bearer()).status_code, 409)  # it has been scanned

    def test_scan_needs_login(self):
        self.assertEqual(self.client.post("/jobs/x/scan").status_code, 401)


if __name__ == "__main__":
    unittest.main()

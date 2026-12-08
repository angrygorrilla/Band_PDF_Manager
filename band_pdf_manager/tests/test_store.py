"""db's store choice, and the stores' own rules (run by both test runs: SQLite, and the Firestore emulator)."""
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import db  # noqa: E402
from fresh_store import use_fresh_store  # noqa: E402


class StoreTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        use_fresh_store(self, os.path.join(tmp, "test.sqlite3"))

    def test_the_chosen_store_is_used(self):
        if os.environ.get("BPM_STORE") == "firestore":
            import db_firestore
            self.assertEqual(db.STORE, "firestore")
            self.assertIs(db.update_job, db_firestore.update_job)
            job_id = db.create_job("auth0|alice", "Score.pdf")
            self.assertTrue(db_firestore.client().collection("jobs").document(job_id).get().exists)
        else:
            self.assertEqual(db.STORE, "sqlite")
            self.assertEqual(db.update_job.__module__, "db")

    def test_jobs_round_trip(self):
        job_id = db.create_job("auth0|alice", "Score.pdf")
        split = {"page_count": 2, "segments": [{"start": 1, "name": "Tuba", "pages": [[1, 2]]}]}
        self.assertTrue(db.update_job(job_id, "review", page_count=2, proposed_split=split))
        job = db.get_job(job_id)
        self.assertEqual((job["id"], job["status"], job["filename"], job["page_count"]),
                         (job_id, "review", "Score.pdf", 2))
        self.assertEqual(job["proposed_split"], split)
        self.assertIsNone(job["final_split"])
        self.assertIsNone(db.get_job("no-such-job"))
        self.assertFalse(db.update_job("no-such-job", "done"))

    def test_list_jobs_newest_first_and_only_the_users(self):
        first = db.create_job("auth0|alice", "One.pdf")
        second = db.create_job("auth0|alice", "Two.pdf")
        db.create_job("auth0|bob", "Bob.pdf")
        self.assertEqual([j["id"] for j in db.list_jobs("auth0|alice")], [second, first])
        self.assertEqual(len(db.list_jobs("auth0|alice", limit=1)), 1)

    def test_from_status_changes_once(self):
        job_id = db.create_job("auth0|alice", "Score.pdf")
        db.update_job(job_id, "review")
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            db.update_job(job_id, "splitting", from_status="review"))) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), [False, False, False, True])

    def test_queries_for_the_cleanup(self):
        reading = db.create_job("auth0|alice", "A.pdf")
        review = db.create_job("auth0|alice", "B.pdf")
        done = db.create_job("auth0|alice", "C.pdf")
        db.update_job(reading, "reading")
        db.update_job(review, "review")
        db.update_job(done, "done")
        self.assertEqual(db.job_ids_with_status("review", *db.UNFINISHED_STATUSES), {reading, review})
        self.assertEqual(db.review_jobs_older_than("9999"), [review])
        self.assertEqual(db.review_jobs_older_than("2000"), [])
        self.assertEqual(db.fail_unfinished_jobs("restarted"), 1)
        self.assertEqual((db.get_job(reading)["status"], db.get_job(reading)["error"]), ("error", "restarted"))

    def test_google_accounts(self):
        self.assertIsNone(db.get_google_account("auth0|alice"))
        db.upsert_google_account("auth0|alice", "a@example.com", "enc", None, "drive.file")
        db.set_root_folder_id("auth0|alice", "root")
        db.set_root_folder_id("auth0|nobody", "root")  # no account: nothing happens
        account = db.get_google_account("auth0|alice")
        self.assertEqual((account["auth0_sub"], account["google_email"], account["root_folder_id"]),
                         ("auth0|alice", "a@example.com", "root"))
        db.delete_google_account("auth0|alice")
        self.assertIsNone(db.get_google_account("auth0|alice"))

    def test_vision_pages(self):
        self.assertEqual(db.vision_pages_used("2026-12"), 0)
        self.assertEqual(db.reserve_vision_pages("2026-12", 600, 1000), 600)
        self.assertIsNone(db.reserve_vision_pages("2026-12", 401, 1000))
        db.release_vision_pages("2026-12", 700)
        self.assertEqual(db.vision_pages_used("2026-12"), 0)


if __name__ == "__main__":
    unittest.main()

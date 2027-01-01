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
            job_id = db.create_job("google-oauth2|alice", "Score.pdf")
            self.assertTrue(db_firestore.client().collection("jobs").document(job_id).get().exists)
        else:
            self.assertEqual(db.STORE, "sqlite")
            self.assertEqual(db.update_job.__module__, "db")

    def test_jobs_round_trip(self):
        job_id = db.create_job("google-oauth2|alice", "Score.pdf")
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
        first = db.create_job("google-oauth2|alice", "One.pdf")
        second = db.create_job("google-oauth2|alice", "Two.pdf")
        db.create_job("google-oauth2|bob", "Bob.pdf")
        self.assertEqual([j["id"] for j in db.list_jobs("google-oauth2|alice")], [second, first])
        self.assertEqual(len(db.list_jobs("google-oauth2|alice", limit=1)), 1)

    def test_from_status_changes_once(self):
        job_id = db.create_job("google-oauth2|alice", "Score.pdf")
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
        reading = db.create_job("google-oauth2|alice", "A.pdf")
        review = db.create_job("google-oauth2|alice", "B.pdf")
        done = db.create_job("google-oauth2|alice", "C.pdf")
        db.update_job(reading, "reading")
        db.update_job(review, "review")
        db.update_job(done, "done")
        self.assertEqual(db.job_ids_with_status("review", *db.UNFINISHED_STATUSES), {reading, review})
        self.assertEqual(db.review_jobs_older_than("9999"), [review])
        self.assertEqual(db.review_jobs_older_than("2000"), [])
        self.assertEqual(db.fail_unfinished_jobs("restarted"), 1)
        self.assertEqual((db.get_job(reading)["status"], db.get_job(reading)["error"]), ("error", "restarted"))

    def test_google_accounts(self):
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))
        db.upsert_google_account("google-oauth2|alice", "a@example.com", "enc", None, "drive.file")
        db.set_root_folder_id("google-oauth2|alice", "root")
        db.set_root_folder_id("google-oauth2|nobody", "root")  # no account: nothing happens
        account = db.get_google_account("google-oauth2|alice")
        self.assertEqual((account["auth0_sub"], account["google_email"], account["root_folder_id"]),
                         ("google-oauth2|alice", "a@example.com", "root"))
        db.delete_google_account("google-oauth2|alice")
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))

    def test_vision_pages(self):
        self.assertEqual(db.vision_pages_used("2026-12"), 0)
        self.assertEqual(db.reserve_vision_pages("2026-12", 600, 1000), 600)
        self.assertIsNone(db.reserve_vision_pages("2026-12", 401, 1000))
        db.release_vision_pages("2026-12", 700)
        self.assertEqual(db.vision_pages_used("2026-12"), 0)

    def test_bug_reports(self):
        def create(report_id, about):
            db.create_bug_report(report_id, auth0_sub="google-oauth2|alice", email="a@example.com", about=about,
                                 reported_at="2026-12-24T06:00:00+00:00", browser=None, screen="Home", job_id=None,
                                 actions=[{"at": "2026-12-24T05:59:00+00:00", "label": "Refresh"}],
                                 window_size="390 × 844", screenshot_type=None)
        create("r1", "First")
        create("r2", "Second")
        self.assertEqual([r["id"] for r in db.list_bug_reports()], ["r2", "r1"])
        self.assertEqual(len(db.list_bug_reports(limit=1)), 1)
        report = db.get_bug_report("r1")
        self.assertEqual((report["about"], report["status"], report["priority"], report["notes"]),
                         ("First", "new", None, ""))
        self.assertEqual(report["actions"][0]["label"], "Refresh")

        self.assertTrue(db.update_bug_report("r1", status="accepted", priority="high"))
        self.assertEqual((db.get_bug_report("r1")["status"], db.get_bug_report("r1")["priority"]), ("accepted", "high"))
        self.assertEqual(db.get_bug_report("r2")["status"], "new")
        self.assertFalse(db.update_bug_report("no-such-report", status="fixed"))
        with self.assertRaises(ValueError):
            db.update_bug_report("r1", about="Something else")

        db.delete_bug_report("r1")
        self.assertIsNone(db.get_bug_report("r1"))

    def test_users_and_roles(self):
        db.set_up_access({"Boss@example.com"}, {"alice@example.com", "boss@example.com"})
        db.set_up_access({"eve@example.com"}, {"eve@example.com"})  # there is an admin: nothing changes
        self.assertEqual([(u["email"], u["role"], u["added_by"]) for u in db.list_users()],
                         [("alice@example.com", "user", None), ("boss@example.com", "admin", None)])
        self.assertEqual([(r["name"], r["permissions"]) for r in db.list_roles()],
                         [("admin", ["manage_users", "triage_reports", "use_app"]), ("member", ["use_bands"]),
                          ("user", ["use_app"])])
        self.assertEqual(db.get_access(db.user_id("BOSS@example.com")),
                         {"role": "admin", "permissions": ["manage_users", "triage_reports", "use_app"]})
        self.assertIsNone(db.get_access(db.user_id("eve@example.com")))

        eve = db.add_user("Eve@example.com", "user", "boss@example.com")
        self.assertEqual(db.get_user(eve["id"]), eve)
        self.assertEqual((eve["email"], eve["added_by"]), ("eve@example.com", "boss@example.com"))
        self.assertIsNone(db.add_user("eve@example.com", "admin", "boss@example.com"))
        self.assertTrue(db.set_user_role(eve["id"], "admin"))
        self.assertEqual(db.get_access(eve["id"])["role"], "admin")
        self.assertFalse(db.set_user_role("no-such-user", "admin"))
        db.delete_user(eve["id"])
        self.assertIsNone(db.get_user(eve["id"]))


if __name__ == "__main__":
    unittest.main()

"""Bug reports: sending one, and triaging them (reports.py, report_files.py)."""
import io
import json
import os
import unittest
from unittest import mock

from test_api import ApiTestCase, bearer

import job_files
import pdf_endpoint
import report_files

PNG = b"\x89PNG\r\n\x1a\n" + b"picture"
ADMIN = {"sub": "google-oauth2|boss", "email": "Boss@example.com"}


class ReportsTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"BPM_ADMIN_EMAILS": "other@example.com, boss@example.com"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def send(self, screenshot=None, **report):
        data = {"report": json.dumps({"about": "The save button does nothing", **report})}
        if screenshot is not None:
            data["screenshot"] = (io.BytesIO(screenshot), "screenshot.png")
        return self.client.post("/reports", data=data, headers={**bearer(), "User-Agent": "TestBrowser/1"},
                                content_type="multipart/form-data")

    def listed(self):
        return self.client.get("/reports", headers=bearer(**ADMIN)).get_json()


class SendTests(ReportsTestCase):
    def test_a_report_lands_in_the_triage_table(self):
        resp = self.send(PNG, reported_at="2026-12-24T01:23:00-05:00", screen="Check the parts", job_id="job1",
                         window_size="390 × 844",
                         actions=[{"at": "2026-12-24T06:22:00Z", "label": "Save 5 parts to Google Drive"}])
        self.assertEqual(resp.status_code, 201)
        [report] = self.listed()
        self.assertEqual(report["id"], resp.get_json()["id"])
        self.assertEqual((report["about"], report["email"], report["status"], report["priority"]),
                         ("The save button does nothing", "alice@example.com", "new", None))
        self.assertEqual(report["reported_at"], "2026-12-24T06:23:00+00:00")
        self.assertEqual(report["actions"],
                         [{"at": "2026-12-24T06:22:00+00:00", "label": "Save 5 parts to Google Drive"}])
        self.assertEqual((report["screen"], report["job_id"], report["browser"], report["window_size"]),
                         ("Check the parts", "job1", "TestBrowser/1", "390 × 844"))
        self.assertTrue(report["has_screenshot"])
        self.assertNotIn("auth0_sub", report)
        image = self.client.get(f"/reports/{report['id']}/screenshot", headers=bearer(**ADMIN))
        self.assertEqual((image.data, image.mimetype), (PNG, "image/png"))
        self.assertEqual(image.headers["X-Content-Type-Options"], "nosniff")

    def test_only_the_text_is_needed(self):
        self.assertEqual(self.send(reported_at="yesterday", actions="none").status_code, 201)
        [report] = self.listed()
        self.assertFalse(report["has_screenshot"])
        self.assertEqual(report["actions"], [])
        self.assertTrue(report["reported_at"])
        resp = self.client.get(f"/reports/{report['id']}/screenshot", headers=bearer(**ADMIN))
        self.assertEqual(resp.status_code, 404)

    def test_bad_reports_are_refused(self):
        self.assertEqual(self.send(about="  ").get_json()["code"], "no_about")
        self.assertEqual(self.send(about="x" * 4001).get_json()["code"], "about_too_long")
        self.assertEqual(self.send(b"<svg onload=alert(1)>").get_json()["code"], "bad_screenshot")
        self.assertEqual(self.send(PNG + b"x" * 5 * 1024 * 1024).status_code, 413)
        for form in ({}, {"report": "not json"}, {"report": "[]"}):
            resp = self.client.post("/reports", data=form, headers=bearer(), content_type="multipart/form-data")
            self.assertEqual(resp.get_json()["code"], "bad_report")
        self.assertEqual(self.listed(), [])

    def test_actions_are_cleaned_and_the_newest_kept(self):
        at = "2026-12-24T06:22:00Z"
        self.send(actions=[{"at": at, "label": str(i)} for i in range(60)]
                  + ["x", {"at": at}, {"at": "never", "label": "y"}, {"at": at, "label": "z" * 500}])
        actions = self.listed()[0]["actions"]
        self.assertEqual(len(actions), 50)
        self.assertEqual(actions[-2]["label"], "59")
        self.assertEqual(actions[-1]["label"], "z" * 200)

    def test_the_report_is_kept_when_its_screenshot_cannot_be(self):
        with mock.patch.object(report_files, "save", side_effect=OSError("disk full")), \
                self.assertLogs("reports", "ERROR"):
            resp = self.send(PNG)
        self.assertEqual((resp.status_code, resp.get_json()["has_screenshot"]), (201, False))
        self.assertFalse(self.listed()[0]["has_screenshot"])

    def test_the_job_cleanup_leaves_screenshots_alone(self):
        report_id = self.send(PNG).get_json()["id"]
        pdf_endpoint.clean_up_work()
        self.assertEqual(report_files.read(report_id), PNG)


class TriageTests(ReportsTestCase):
    def setUp(self):
        super().setUp()
        self.report_id = self.send(PNG).get_json()["id"]
        self.url = f"/reports/{self.report_id}"

    def triage(self, body, url=None):
        return self.client.patch(url or self.url, json=body, headers=bearer(**ADMIN))

    def test_only_admins_get_in(self):
        for method, url in [("get", "/reports"), ("get", self.url + "/screenshot"), ("patch", self.url),
                            ("delete", self.url)]:
            self.assertEqual(getattr(self.client, method)(url).status_code, 401, url)
            self.assertEqual(getattr(self.client, method)(url, headers=bearer()).status_code, 403, url)
        self.assertEqual(self.client.post("/reports").status_code, 401)
        self.assertEqual(len(self.listed()), 1)

    def test_nobody_is_an_admin_by_default(self):
        for value in ("", " , "):
            with mock.patch.dict(os.environ, {"BPM_ADMIN_EMAILS": value}):
                self.assertEqual(self.client.get("/reports", headers=bearer(**ADMIN)).status_code, 403)

    def test_me_says_who_is_an_admin(self):
        self.assertTrue(self.client.get("/me", headers=bearer(**ADMIN)).get_json()["admin"])
        self.assertFalse(self.client.get("/me", headers=bearer()).get_json()["admin"])

    def test_status_priority_and_notes(self):
        report = self.triage({"status": "in_progress", "priority": "high", "notes": "Same as #12"}).get_json()
        self.assertEqual((report["status"], report["priority"], report["notes"]),
                         ("in_progress", "high", "Same as #12"))
        self.assertEqual(self.triage({"priority": None}).get_json()["priority"], None)
        self.assertEqual(self.listed()[0]["status"], "in_progress")

    def test_bad_changes_are_refused(self):
        for body in ({}, [], {"status": "done"}, {"priority": "urgent"}, {"notes": 3}, {"about": "Never mind"},
                     {"status": ["new"]}):
            self.assertEqual(self.triage(body).status_code, 400, body)
        self.assertEqual(self.triage({"status": "fixed"}, "/reports/nope").status_code, 404)

    def test_deleting_a_report_deletes_its_screenshot(self):
        self.assertEqual(self.client.delete(self.url, headers=bearer(**ADMIN)).status_code, 200)
        self.assertEqual(self.listed(), [])
        self.assertIsNone(report_files.read(self.report_id))
        self.assertEqual(self.client.delete(self.url, headers=bearer(**ADMIN)).status_code, 404)


class CloudStorageTests(unittest.TestCase):
    def test_screenshots_go_beside_the_job_files_not_under_work(self):
        bucket = mock.MagicMock()
        with mock.patch.dict(os.environ, {"BPM_FILES": "gcs"}), \
                mock.patch.dict(job_files._current, {"gcs": job_files.CloudStorageFiles(bucket)}):
            report_files.save("r1", PNG, "image/png")
            bucket.blob.assert_called_with("reports/r1")
            bucket.blob().upload_from_string.assert_called_once_with(PNG, content_type="image/png")
            bucket.blob().download_as_bytes.return_value = PNG
            self.assertEqual(report_files.read("r1"), PNG)
            report_files.delete("r1")
            bucket.blob().delete.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

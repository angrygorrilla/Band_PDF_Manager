"""The logs alerts are made from: failed jobs, and errors in people's browsers (telemetry.py, client_errors.py)."""
import io
import json
import logging
import os
import unittest
from unittest import mock

from test_api import ApiTestCase, WorkerTestCase, bearer, connect_drive

import client_errors
import pdf_endpoint
import telemetry


def events(logs, name):
    return [r.event_fields for r in logs.records if getattr(r, "event_fields", {}).get("event") == name]


class FormatTest(unittest.TestCase):
    def logged(self, on_cloud_run, act):
        """What act(logger) writes, as lines."""
        out = io.StringIO()
        handler = logging.StreamHandler(out)
        root = mock.Mock(handlers=[handler])
        with mock.patch.dict(os.environ, {"K_SERVICE": "api"} if on_cloud_run else {}), \
                mock.patch.object(telemetry.logging, "basicConfig"), \
                mock.patch.object(telemetry.logging, "getLogger", return_value=root):
            if not on_cloud_run:
                os.environ.pop("K_SERVICE", None)
            telemetry.set_up_logging()
        log = logging.Logger("test")
        log.addHandler(handler)
        act(log)
        return out.getvalue().splitlines()

    def fail(self, log):
        try:
            raise pdf_endpoint.JobError("Could not\nread") from ValueError("inside")
        except pdf_endpoint.JobError as e:
            telemetry.job_failed(log, "j1", "read", str(e), error=e)

    def test_cloud_run_gets_one_line_of_json(self):
        [line] = self.logged(True, self.fail)
        entry = json.loads(line)
        message = entry.pop("message")
        self.assertEqual(entry, {"event": "job_failed", "job": "j1", "step": "read", "reason": "Could not\nread",
                                 "error": "ValueError", "severity": "ERROR", "logger": "test"})
        self.assertTrue(message.startswith("job j1 failed during read: Could not"))
        self.assertIn("Traceback", message)

    def test_ordinary_lines_are_json_too(self):
        [line] = self.logged(True, lambda log: log.info("job %s done", "j1"))
        self.assertEqual(json.loads(line), {"severity": "INFO", "message": "job j1 done", "logger": "test"})

    def test_anywhere_else_lines_are_plain(self):
        [line] = self.logged(False, lambda log: telemetry.job_failed(log, "j1", "upload", "Too big"))
        self.assertTrue(line.endswith("ERROR test: job j1 failed during upload: Too big"), line)


class FailedJobTest(WorkerTestCase):
    def test_reading_and_saving(self):
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=RuntimeError("secret detail")), \
                self.assertLogs(pdf_endpoint.log, "ERROR") as logs:
            job = self.read(job_id)
        self.assertEqual(events(logs, "job_failed"), [
            {"event": "job_failed", "job": job_id, "step": "read", "reason": job["error"], "error": "RuntimeError"}])

    def test_a_job_that_got_stuck(self):
        job_id = self.make_job()
        for status, step in (("reading", "read"), ("uploading", "save")):
            pdf_endpoint.db.update_job(job_id, status)
            with mock.patch.object(pdf_endpoint.db, "jobs_older_than",
                                   side_effect=lambda s, _: [job_id] if s == status else []), \
                    self.assertLogs(pdf_endpoint.log, "ERROR") as logs:
                pdf_endpoint.clean_up_work()
            [failed] = events(logs, "job_failed")
            self.assertEqual((failed["job"], failed["step"]), (job_id, step))


class UploadFailedTest(ApiTestCase):
    def test_a_file_that_is_not_a_pdf(self):
        connect_drive()
        started = self.client.post("/jobs", json={"filename": "a.pdf", "size": 5}, headers=bearer()).get_json()
        job_id = started["job"]["id"]
        self.client.put(f"/jobs/{job_id}/file", data=b"hello", headers=bearer())
        with self.assertLogs(pdf_endpoint.log, "WARNING") as logs:
            self.assertEqual(self.client.post(f"/jobs/{job_id}/uploaded", headers=bearer()).status_code, 400)
        self.assertEqual(events(logs, "job_failed"), [
            {"event": "job_failed", "job": job_id, "step": "upload", "reason": "This file is not a PDF."}])


class BrowserErrorTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        client_errors._sent.clear()

    def send(self, body, headers=None):
        return self.client.post("/client-errors", json=body, headers=headers or {**bearer(), "User-Agent": "Test/1"})

    def logged(self, body):
        with self.assertLogs(client_errors.log, "WARNING") as logs:
            self.assertEqual(self.send(body).status_code, 204)
        self.assertEqual(len(logs.records), 1)
        [fields] = events(logs, "browser_error")
        return fields, logs.records[0].getMessage()

    def test_an_error_is_logged_without_who_sent_it(self):
        fields, message = self.logged({"kind": "error", "message": "x is undefined",
                                       "source": "https://site.example/assets/index-aB_1.js?v=2:1:234"})
        self.assertEqual(fields, {"event": "browser_error", "kind": "error", "reason": "x is undefined",
                                  "source": "index-aB_1.js:1:234", "browser": "Test/1"})
        self.assertIn("x is undefined", message)
        self.assertNotIn("alice", message)

    def test_a_failed_call_keeps_only_the_shape_of_its_path(self):
        fields, _ = self.logged({"kind": "api", "method": "PUT", "status": 502, "code": "bad",
                                 "path": "/jobs/3f2a9c/split?token=abc#x"})
        self.assertEqual((fields["method"], fields["path"], fields["status"], fields["code"]),
                         ("PUT", "/jobs/*/split", 502, "bad"))
        self.assertEqual(self.logged({"kind": "api", "path": "/users/bob@example.com"})[0]["path"], "/users/*")

    def test_secrets_and_forged_lines_are_cleaned_away(self):
        token = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjM0In0.c2lnbmF0dXJl"
        fields, message = self.logged({"kind": "error", "message": (
            f"no bob@example.com\r\n2027-01-01 ERROR fake: \x1b[31m\u2028{token} at https://x.example/a?sig=1 /b?key=2")})
        self.assertEqual(fields["reason"], "no [email] 2027-01-01 ERROR fake: [31m [removed] at [url] /b[query]")
        self.assertEqual(len(message.splitlines()), 1)

    def test_odd_values_are_left_out_and_long_ones_cut(self):
        fields, _ = self.logged({"kind": "api", "message": "no " * 400, "method": "EVIL", "status": "500",
                                 "code": "a b\n", "source": ["x"], "path": "https://x.example/", "extra": "y"})
        self.assertEqual(set(fields), {"event", "kind", "reason", "browser"})
        self.assertLessEqual(len(fields["reason"]), client_errors.MAX_MESSAGE)

    def test_bad_reports_are_refused_and_not_logged(self):
        with self.assertNoLogs(client_errors.log, "WARNING"):
            self.assertEqual(self.send({"kind": "other"}).status_code, 400)
            self.assertEqual(self.send(["error"]).status_code, 400)
            self.assertEqual(self.send({"kind": "error", "message": "x" * 9000}).status_code, 413)
            self.assertEqual(self.client.post("/client-errors", json={"kind": "error"}).status_code, 401)

    def test_each_person_can_send_only_so_many_an_hour(self):
        bob = bearer(sub="google-oauth2|bob", email="bob@example.com")
        with mock.patch.object(client_errors, "MAX_PER_HOUR", 2), \
                mock.patch.object(client_errors.time, "monotonic", return_value=100) as clock:
            statuses = [self.send({"kind": "error"}).status_code for _ in range(3)]
            self.assertEqual(statuses, [204, 204, 429])
            self.assertEqual(self.send({"kind": "error"}, bob).status_code, 204)
            clock.return_value = 100 + 3600
            self.assertEqual(self.send({"kind": "error"}).status_code, 204)


if __name__ == "__main__":
    unittest.main()

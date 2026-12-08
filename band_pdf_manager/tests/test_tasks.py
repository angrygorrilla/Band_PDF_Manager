"""Tasks through Cloud Tasks, repeated tasks, the stuck-job sweep and the cleanup route (plan step G4)."""
import base64
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_api as api_tests  # noqa: E402  (as a module, so its tests are not collected twice)

import db  # noqa: E402
import job_files  # noqa: E402
import pdf_endpoint  # noqa: E402
import task_queue  # noqa: E402

CLOUD = {"BPM_QUEUE": "cloudtasks", "BPM_TASKS_QUEUE": "projects/p/locations/us-east1/queues/bpm-tasks",
         "BPM_SERVICE_URL": "https://api-abc.a.run.app", "BPM_TASKS_INVOKER": "tasks@p.iam.gserviceaccount.com"}


def cloud_settings(test):
    patcher = mock.patch.dict(os.environ, CLOUD)
    patcher.start()
    test.addCleanup(patcher.stop)


class TaskQueueTest(unittest.TestCase):
    def setUp(self):
        cloud_settings(self)

    def test_memory_by_default(self):
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(task_queue.mode(), "memory")

    def test_unknown_mode(self):
        with mock.patch.dict(os.environ, {"BPM_QUEUE": "redis"}), self.assertRaises(ValueError):
            task_queue.mode()

    def test_task_calls_this_service_back_with_a_token(self):
        task = task_queue.task_body("read", "job1")["task"]
        request = task["httpRequest"]
        self.assertEqual(task["dispatchDeadline"], "1800s")
        self.assertEqual((request["httpMethod"], request["url"]), ("POST", "https://api-abc.a.run.app/tasks/read"))
        self.assertEqual(json.loads(base64.b64decode(request["body"])), {"job_id": "job1"})
        self.assertEqual(request["oidcToken"], {"serviceAccountEmail": "tasks@p.iam.gserviceaccount.com",
                                                "audience": "https://api-abc.a.run.app"})

    def test_create_posts_to_the_queue(self):
        post = mock.Mock(return_value=mock.Mock(status_code=200))
        with mock.patch.object(task_queue, "session", return_value=mock.Mock(post=post)):
            task_queue.create("save", "job1")
        url = post.call_args.args[0]
        self.assertEqual(url, "https://cloudtasks.googleapis.com/v2/projects/p/locations/us-east1/queues/bpm-tasks/tasks")

    def test_create_failure_raises(self):
        post = mock.Mock(return_value=mock.Mock(status_code=403, text="denied"))
        with mock.patch.object(task_queue, "session", return_value=mock.Mock(post=post)), \
                self.assertRaisesRegex(task_queue.TaskError, "HTTP 403"):
            task_queue.create("read", "job1")

    def test_missing_setting(self):
        with mock.patch.dict(os.environ, {"BPM_SERVICE_URL": ""}), self.assertRaisesRegex(task_queue.TaskError,
                                                                                       "BPM_SERVICE_URL"):
            task_queue.task_body("read", "job1")


class CallerTest(unittest.TestCase):
    def setUp(self):
        cloud_settings(self)
        self.verify = mock.patch("google.oauth2.id_token.verify_oauth2_token").start()
        self.addCleanup(mock.patch.stopall)

    def test_the_invoker_is_allowed(self):
        self.verify.return_value = {"email": CLOUD["BPM_TASKS_INVOKER"], "email_verified": True}
        self.assertTrue(task_queue.caller_allowed("Bearer token"))
        self.assertEqual(self.verify.call_args.kwargs["audience"], "https://api-abc.a.run.app")

    def test_others_are_not(self):
        self.verify.return_value = {"email": "someone@example.com", "email_verified": True}
        self.assertFalse(task_queue.caller_allowed("Bearer token"))
        self.verify.return_value = {"email": CLOUD["BPM_TASKS_INVOKER"], "email_verified": False}
        self.assertFalse(task_queue.caller_allowed("Bearer token"))
        self.verify.side_effect = ValueError("bad signature")
        self.assertFalse(task_queue.caller_allowed("Bearer token"))
        self.assertFalse(task_queue.caller_allowed(None))
        self.assertFalse(task_queue.caller_allowed("Basic abc"))

    def test_nobody_when_not_set_up(self):
        self.verify.return_value = {"email": CLOUD["BPM_TASKS_INVOKER"], "email_verified": True}
        with mock.patch.dict(os.environ, {"BPM_TASKS_INVOKER": ""}):
            self.assertFalse(task_queue.caller_allowed("Bearer token"))


class CloudTasksFlowTest(api_tests.WorkerTestCase):
    """The worker as Cloud Tasks drives it."""

    def setUp(self):
        super().setUp()
        cloud_settings(self)
        self.created = []
        for patcher in [mock.patch.object(task_queue, "create", side_effect=lambda *t: self.created.append(t)),
                        mock.patch.object(task_queue, "caller_allowed",
                                          side_effect=lambda header: header == "Bearer google-oidc")]:
            patcher.start()
            self.addCleanup(patcher.stop)

    def call_task(self, kind, job_id, token="google-oidc"):
        return self.client.post(f"/tasks/{kind}", json={"job_id": job_id}, headers={"Authorization": f"Bearer {token}"})

    def test_upload_review_and_save_through_cloud_tasks(self):
        job_id = self.client.post("/jobs", json={"filename": "Hands of Mercy.pdf", "size": 10},
                                  headers=api_tests.bearer()).get_json()["job"]["id"]
        os.makedirs(job_files.job_dir(job_id))
        api_tests.make_pdf(os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME), 6)
        self.client.post(f"/jobs/{job_id}/uploaded", headers=api_tests.bearer())
        self.assertEqual(self.created, [("read", job_id)])
        self.assertTrue(pdf_endpoint.data_queue.empty())

        self.assertEqual(self.call_task("read", job_id).status_code, 200)
        self.assertEqual(db.get_job(job_id)["status"], "review")

        segments = [api_tests.seg("Tuba", 1, 6)]
        self.client.put(f"/jobs/{job_id}/split", json={"segments": segments}, headers=api_tests.bearer())
        self.assertEqual(self.created[-1], ("save", job_id))
        self.assertEqual(self.call_task("save", job_id).status_code, 200)
        self.assertEqual(db.get_job(job_id)["status"], "done")

    def test_a_repeated_read_does_nothing(self):
        job_id = self.make_job()
        self.call_task("read", job_id)
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=AssertionError("read twice")):
            self.assertEqual(self.call_task("read", job_id).status_code, 200)
        self.assertEqual(db.get_job(job_id)["status"], "review")
        self.assertTrue(os.path.exists(job_files.job_dir(job_id)))

    def test_a_repeated_save_does_nothing_and_keeps_the_files_of_the_one_running(self):
        job_id = self.make_job()
        self.call_task("read", job_id)
        self.client.put(f"/jobs/{job_id}/split", json={"segments": [api_tests.seg("Tuba", 1, 6)]},
                        headers=api_tests.bearer())
        db.update_job(job_id, "uploading", from_status="splitting")  # the first run has claimed it
        self.assertEqual(self.call_task("save", job_id).status_code, 200)
        self.assertEqual(self.drive.files, [])
        self.assertTrue(os.path.exists(job_files.job_dir(job_id)))

    def test_only_cloud_tasks_may_call(self):
        job_id = self.make_job()
        self.assertEqual(self.call_task("read", job_id, token="someone-else").status_code, 403)
        self.assertEqual(self.client.post(f"/tasks/read", json={"job_id": job_id},
                                          headers=api_tests.bearer()).status_code, 403)  # an Auth0 login is not enough
        self.assertEqual(db.get_job(job_id)["status"], "queued")

    def test_bad_tasks(self):
        self.assertEqual(self.call_task("delete-everything", "job1").status_code, 400)
        self.assertEqual(self.client.post("/tasks/read", json={}, headers={"Authorization": "Bearer google-oidc"})
                         .status_code, 400)

    def test_a_vanished_job_is_fine(self):
        self.assertEqual(self.call_task("read", "no-such-job").status_code, 200)

    def test_cleanup_route(self):
        with mock.patch.object(pdf_endpoint, "clean_up_work") as clean:
            self.assertEqual(self.client.post("/internal/cleanup", headers={"Authorization": "Bearer nope"})
                             .status_code, 403)
            clean.assert_not_called()
            self.assertEqual(self.client.post("/internal/cleanup",
                                              headers={"Authorization": "Bearer google-oidc"}).status_code, 200)
            clean.assert_called_once()

    def test_no_threads_or_restart_recovery_on_cloud_run(self):
        with mock.patch.object(pdf_endpoint, "_started", False), \
                mock.patch.object(pdf_endpoint, "recover_jobs") as recover, \
                mock.patch.object(pdf_endpoint, "start_worker") as worker, \
                mock.patch.object(pdf_endpoint, "start_cleanup") as cleanup:
            pdf_endpoint.start_background()
        recover.assert_not_called()
        worker.assert_not_called()
        cleanup.assert_not_called()


class StuckJobTest(api_tests.WorkerTestCase):
    def test_jobs_stuck_for_an_hour_fail(self):
        stuck, busy = self.make_job(), self.make_job()
        for job_id in (stuck, busy):
            db.update_job(job_id, "reading", from_status="queued")
        later = datetime.now(timezone.utc) + timedelta(minutes=30)
        with mock.patch.object(db, "_now", return_value=later.isoformat()):
            db.update_job(busy, "reading")  # still being read 30 minutes later
        with mock.patch.object(pdf_endpoint, "datetime", wraps=datetime) as fake_dt:
            fake_dt.now.return_value = datetime.now(timezone.utc) + timedelta(hours=1, minutes=1)
            pdf_endpoint.clean_up_work()
        self.assertEqual((db.get_job(stuck)["status"], db.get_job(stuck)["error"]),
                         ("error", pdf_endpoint.STUCK_MESSAGE))
        self.assertFalse(os.path.exists(job_files.job_dir(stuck)))
        self.assertEqual(db.get_job(busy)["status"], "reading")
        self.assertTrue(os.path.exists(job_files.job_dir(busy)))

    def test_review_is_not_stuck(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(pdf_endpoint, "datetime", wraps=datetime) as fake_dt:
            fake_dt.now.return_value = datetime.now(timezone.utc) + timedelta(days=2)
            pdf_endpoint.clean_up_work()
        self.assertEqual(db.get_job(job_id)["status"], "review")


if __name__ == "__main__":
    unittest.main()

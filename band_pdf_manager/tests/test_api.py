"""API tests for the Flask backend. Run from band_pdf_manager/:  python -m unittest discover -s tests -p "test_*.py"

The Google login is faked with a locally generated RSA key, and Google calls are mocked, so no network is needed.
"""
import io
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
os.environ.setdefault("TOKEN_ENC_KEY", Fernet.generate_key().decode())

import jwt  # noqa: E402
from PyPDF2 import PdfReader, PdfWriter  # noqa: E402

import auth  # noqa: E402
import db  # noqa: E402
from fresh_store import sqlite_only, use_fresh_store  # noqa: E402
import google_auth  # noqa: E402
import job_files  # noqa: E402
import pdf_endpoint  # noqa: E402

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwksClient:
    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=PRIVATE_KEY.public_key())


#a Firebase ID token for a Google login. sub is the ID the app stores for them; the token itself holds only the
#number Google knows them by, as Firebase's do
def make_token(sub="google-oauth2|alice", email="alice@example.com", **overrides):
    now = int(time.time())
    claims = {
        "sub": "firebase-uid",
        "email": email,
        "email_verified": True,
        "firebase": {"identities": {"google.com": [sub.removeprefix("google-oauth2|")], "email": [email]},
                     "sign_in_provider": "google.com"},
        "aud": auth.FIREBASE_PROJECT,
        "iss": auth.ISSUER,
        "iat": now,
        "auth_time": now,
        "exp": now + 600,
    }
    claims.update(overrides)
    return jwt.encode(claims, PRIVATE_KEY, algorithm="RS256", headers={"kid": "test"})


def bearer(**kw):
    return {"Authorization": f"Bearer {make_token(**kw)}"}


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        patches = [
            mock.patch.object(auth, "jwks_client", FakeJwksClient()),
            mock.patch.dict(os.environ, {"BPM_ALLOWED_EMAILS": "*"}),
            mock.patch.object(job_files, "WORK_DIR", os.path.join(self.tmp, "work")),
            mock.patch.object(pdf_endpoint, "data_queue", pdf_endpoint.Queue()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        use_fresh_store(self, os.path.join(self.tmp, "test.sqlite3"))
        self.client = pdf_endpoint.app.test_client()


class AuthTests(ApiTestCase):
    def test_missing_token_is_401(self):
        for method, url in [("get", "/jobs"), ("get", "/files"), ("get", "/google/status"), ("post", "/")]:
            resp = getattr(self.client, method)(url)
            self.assertEqual(resp.status_code, 401, url)
            self.assertEqual(resp.get_json()["code"], "authorization_header_missing")

    def test_expired_token_is_401(self):
        resp = self.client.get("/jobs", headers=bearer(exp=int(time.time()) - 60))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["code"], "token_expired")

    def test_wrong_audience_is_401(self):
        resp = self.client.get("/jobs", headers=bearer(aud="another-project"))
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (401, "invalid_audience"))

    def test_another_projects_login_is_401(self):
        resp = self.client.get("/jobs", headers=bearer(iss="https://securetoken.google.com/another-project"))
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (401, "invalid_issuer"))

    def test_a_token_signed_by_someone_else_is_401(self):
        other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode(jwt.decode(make_token(), options={"verify_signature": False}), other, algorithm="RS256")
        self.assertEqual(self.client.get("/jobs", headers={"Authorization": f"Bearer {token}"}).status_code, 401)

    def test_a_token_missing_a_date_is_401(self):
        self.assertEqual(self.client.get("/jobs", headers=bearer(iat=None)).status_code, 401)

    def test_only_a_verified_google_login_is_accepted(self):
        password = {"identities": {"email": ["alice@example.com"]}, "sign_in_provider": "password"}
        # a password added to an account that also has Google: the password is what was used this time
        linked = {"identities": {"google.com": ["alice"]}, "sign_in_provider": "password"}
        for wrong in ({"email": None}, {"email_verified": False}, {"firebase": password}, {"firebase": linked},
                      {"firebase": None}, {"firebase": {"sign_in_provider": "google.com"}}):
            resp = self.client.get("/jobs", headers=bearer(**wrong))
            self.assertEqual((resp.status_code, resp.get_json()["code"]), (401, "not_google"), wrong)

    def test_people_keep_the_id_auth0_gave_them(self):
        job_id = db.create_job("google-oauth2|10876", "Saved before the switch.pdf")
        jobs = self.client.get("/jobs", headers=bearer(
            sub="uid", firebase={"identities": {"google.com": ["10876"]}, "sign_in_provider": "google.com"})).get_json()
        self.assertEqual([j["id"] for j in jobs], [job_id])

    def status(self, email, allowed=None, admins=None):
        lists = {"BPM_ALLOWED_EMAILS": allowed, "BPM_ADMIN_EMAILS": admins}
        with mock.patch.dict(os.environ, {k: v for k, v in lists.items() if v is not None}):
            for name in (k for k, v in lists.items() if v is None):
                os.environ.pop(name, None)
            resp = self.client.get("/jobs", headers=bearer(email=email))
        if resp.status_code == 403:
            self.assertEqual(resp.get_json()["code"], "not_invited")
            self.assertIn(email, resp.get_json()["description"])
        return resp.status_code

    def test_only_people_on_the_list_get_in(self):
        allowed = "Alice@example.com, bob@example.com"
        self.assertEqual(self.status("alice@Example.com", allowed), 200)
        self.assertEqual(self.status("bob@example.com", allowed), 200)
        self.assertEqual(self.status("eve@example.com", allowed), 403)
        self.assertEqual(self.status("example.com", allowed), 403)
        self.assertEqual(self.status("eve@example.com", "*"), 200)

    def test_admins_get_in_without_being_on_the_list(self):
        self.assertEqual(self.status("boss@example.com", "alice@example.com", "boss@example.com"), 200)

    def test_nobody_gets_in_without_a_list(self):
        self.assertEqual(self.status("alice@example.com"), 403)
        self.assertEqual(self.status("alice@example.com", ""), 403)

    def test_cors_preflight_from_frontend(self):
        resp = self.client.options("/", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "http://localhost:5173")

    def test_cors_rejects_other_origins(self):
        resp = self.client.get("/jobs", headers={"Origin": "http://evil.example", **bearer()})
        self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))


def connect_drive(sub="google-oauth2|alice", root="root-id"):
    db.upsert_google_account(sub, "alice@gmail.com", google_auth.encrypt_token("refresh-123"), root,
                             " ".join(google_auth.SCOPES))


class UploadTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        connect_drive()

    def upload(self, data, **kw):
        return self.client.post("/", data=data, headers=bearer(**kw), content_type="multipart/form-data")

    def test_no_file_is_400(self):
        resp = self.upload({})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["code"], "no_file")

    def test_non_pdf_is_400(self):
        resp = self.upload({"file": (io.BytesIO(b"hi"), "notes.txt")})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["code"], "bad_file_type")

    def test_upload_without_drive_is_409(self):
        resp = self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "a.pdf")}, sub="google-oauth2|bob", email="b@x.com")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["code"], "drive_not_connected")
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_pdf_creates_a_queued_job(self):
        resp = self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "My Score.pdf")})
        self.assertEqual(resp.status_code, 202)
        body = resp.get_json()
        self.assertEqual((body["filename"], body["status"]), ("My Score.pdf", "queued"))
        kind, job_id = pdf_endpoint.data_queue.get_nowait()
        self.assertEqual((kind, job_id), (pdf_endpoint.READ, body["id"]))
        self.assertEqual(db.get_job(job_id)["auth0_sub"], "google-oauth2|alice")
        with open(os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4")

    def test_folder_path_in_filename_is_dropped(self):
        self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "scores/2026/Low Brass.pdf")})
        self.assertEqual(db.get_job(pdf_endpoint.data_queue.get_nowait()[1])["filename"], "Low Brass.pdf")

    def test_same_filename_from_two_users_does_not_collide(self):
        connect_drive("google-oauth2|bob")
        self.upload({"file": (io.BytesIO(b"%PDF-a"), "score.pdf")})
        self.upload({"file": (io.BytesIO(b"%PDF-b"), "score.pdf")}, sub="google-oauth2|bob", email="bob@example.com")
        _, a = pdf_endpoint.data_queue.get_nowait()
        _, b = pdf_endpoint.data_queue.get_nowait()
        self.assertNotEqual(job_files.job_dir(a), job_files.job_dir(b))


class DirectUploadTests(ApiTestCase):
    """POST /jobs, then the PDF (to the API here; to Cloud Storage in DirectUploadToCloudStorageTests), then
    POST /jobs/<id>/uploaded (plan step G3)."""

    def setUp(self):
        super().setUp()
        connect_drive()

    def start(self, filename="My Score.pdf", size=1000, **kw):
        return self.client.post("/jobs", json={"filename": filename, "size": size}, headers=bearer(**kw))

    def send(self, job_id, data, **kw):
        return self.client.put(f"/jobs/{job_id}/file", data=data, headers={**bearer(**kw),
                                                                          "Content-Type": "application/pdf"})

    def uploaded(self, job_id, **kw):
        return self.client.post(f"/jobs/{job_id}/uploaded", headers=bearer(**kw))

    def test_start_makes_a_job_waiting_for_its_file(self):
        resp = self.start()
        self.assertEqual(resp.status_code, 201)
        body = resp.get_json()
        job_id = body["job"]["id"]
        self.assertEqual((body["job"]["filename"], body["job"]["status"]), ("My Score.pdf", "awaiting_file"))
        self.assertEqual(body["upload"], {"url": f"/jobs/{job_id}/file", "method": "PUT", "api": True,
                                          "headers": {"Content-Type": "application/pdf"}})
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_full_upload_queues_the_read(self):
        job_id = self.start().get_json()["job"]["id"]
        self.assertEqual(self.send(job_id, b"%PDF-1.4 score").status_code, 200)
        resp = self.uploaded(job_id)
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.get_json()["status"], "queued")
        self.assertEqual(pdf_endpoint.data_queue.get_nowait(), (pdf_endpoint.READ, job_id))
        with open(os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4 score")

    def test_uploaded_twice_queues_once(self):
        job_id = self.start().get_json()["job"]["id"]
        self.send(job_id, b"%PDF-1.4")
        self.uploaded(job_id)
        resp = self.uploaded(job_id)
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (409, "not_awaiting_file"))
        self.assertEqual(pdf_endpoint.data_queue.qsize(), 1)

    def test_start_checks_name_size_and_drive(self):
        self.assertEqual(self.start(filename="").get_json()["code"], "no_file")
        self.assertEqual(self.start(filename="notes.txt").get_json()["code"], "bad_file_type")
        resp = self.start(size=pdf_endpoint.MAX_UPLOAD_BYTES + 1)
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (413, "file_too_large"))
        resp = self.start(sub="google-oauth2|bob", email="b@x.com")
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (409, "drive_not_connected"))
        self.assertEqual(db.list_jobs("google-oauth2|alice"), [])

    def test_folder_path_in_filename_is_dropped(self):
        self.assertEqual(self.start(filename="scores/Low Brass.pdf").get_json()["job"]["filename"], "Low Brass.pdf")

    def test_uploaded_before_the_file_arrives_is_400_and_keeps_waiting(self):
        job_id = self.start().get_json()["job"]["id"]
        resp = self.uploaded(job_id)
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (400, "no_file"))
        self.assertEqual(db.get_job(job_id)["status"], "awaiting_file")

    def test_not_a_pdf_fails_the_job(self):
        job_id = self.start().get_json()["job"]["id"]
        self.send(job_id, b"PK\x03\x04 a zip")
        resp = self.uploaded(job_id)
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (400, "bad_file_type"))
        self.assertEqual((db.get_job(job_id)["status"], db.get_job(job_id)["error"]), ("error", "This file is not a PDF."))
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_too_big_once_arrived_fails_the_job(self):
        job_id = self.start(size=10).get_json()["job"]["id"]
        self.send(job_id, b"%PDF-" + b"x" * 100)
        with mock.patch.object(pdf_endpoint, "MAX_UPLOAD_BYTES", 50):
            resp = self.uploaded(job_id)
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (413, "file_too_large"))
        self.assertEqual(db.get_job(job_id)["status"], "error")

    def test_other_users_cannot_send_or_finish(self):
        connect_drive("google-oauth2|bob")
        job_id = self.start().get_json()["job"]["id"]
        self.assertEqual(self.send(job_id, b"%PDF-", sub="google-oauth2|bob", email="b@x.com").status_code, 404)
        self.assertEqual(self.uploaded(job_id, sub="google-oauth2|bob", email="b@x.com").status_code, 404)

    def test_file_can_only_be_sent_while_waiting(self):
        job_id = self.start().get_json()["job"]["id"]
        self.send(job_id, b"%PDF-1.4")
        self.uploaded(job_id)
        resp = self.send(job_id, b"%PDF-1.4 again")
        self.assertEqual((resp.status_code, resp.get_json()["code"]), (409, "not_awaiting_file"))

    def test_browser_may_put_a_pdf_to_the_api(self):
        resp = self.client.options("/jobs/x/file", headers={
            "Origin": "http://localhost:5173", "Access-Control-Request-Method": "PUT",
            "Access-Control-Request-Headers": "authorization,content-type"})
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "http://localhost:5173")
        self.assertIn("PUT", resp.headers.get("Access-Control-Allow-Methods", ""))

    def test_needs_auth(self):
        self.assertEqual(self.client.post("/jobs", json={"filename": "a.pdf"}).status_code, 401)
        self.assertEqual(self.client.put("/jobs/x/file", data=b"%PDF").status_code, 401)
        self.assertEqual(self.client.post("/jobs/x/uploaded").status_code, 401)

    def test_cleanup_fails_uploads_that_never_arrive(self):
        stale = self.start().get_json()["job"]["id"]
        self.send(stale, b"%PDF-half")
        fresh = self.start().get_json()["job"]["id"]
        later = datetime.now(timezone.utc) + timedelta(minutes=30)
        with mock.patch.object(db, "_now", return_value=later.isoformat()):
            db.update_job(fresh, "awaiting_file")
        with mock.patch.object(pdf_endpoint, "datetime", wraps=datetime) as fake_dt:
            fake_dt.now.return_value = datetime.now(timezone.utc) + timedelta(hours=1, minutes=1)
            pdf_endpoint.clean_up_work()
        self.assertEqual((db.get_job(stale)["status"], db.get_job(stale)["error"]),
                         ("error", pdf_endpoint.NEVER_ARRIVED_MESSAGE))
        self.assertFalse(os.path.exists(job_files.job_dir(stale)))
        self.assertEqual(db.get_job(fresh)["status"], "awaiting_file")

    def test_cleanup_keeps_the_file_of_an_upload_in_progress(self):
        job_id = self.start().get_json()["job"]["id"]
        self.send(job_id, b"%PDF-1.4")
        pdf_endpoint.clean_up_work()
        self.assertTrue(os.path.exists(job_files.job_dir(job_id)))


class DirectUploadToCloudStorageTests(DirectUploadTests):
    """The same, with job files in a (fake) Cloud Storage bucket: the browser gets a signed URL."""

    def setUp(self):
        super().setUp()
        from test_job_files import FakeBucket
        self.bucket = FakeBucket()
        patcher = mock.patch.dict(job_files._current, {"gcs": job_files.CloudStorageFiles(self.bucket)})
        patcher.start()
        self.addCleanup(patcher.stop)
        env = mock.patch.dict(os.environ, {"BPM_FILES": "gcs"})
        env.start()
        self.addCleanup(env.stop)

    def put_to_bucket(self, job_id, data):
        self.bucket.objects[f"work/{job_id}/score.pdf"] = (data, "application/pdf")

    def test_start_makes_a_job_waiting_for_its_file(self):
        body = self.start().get_json()
        job_id = body["job"]["id"]
        self.assertEqual(body["upload"], {"url": f"https://storage.example/work/{job_id}/score.pdf?signed",
                                          "method": "PUT", "api": False,
                                          "headers": {"Content-Type": "application/pdf"}})

    def test_full_upload_queues_the_read(self):
        job_id = self.start().get_json()["job"]["id"]
        self.put_to_bucket(job_id, b"%PDF-1.4 score")
        self.assertEqual(self.uploaded(job_id).status_code, 202)
        self.assertEqual(pdf_endpoint.data_queue.get_nowait(), (pdf_endpoint.READ, job_id))

    def test_not_a_pdf_fails_the_job(self):
        job_id = self.start().get_json()["job"]["id"]
        self.put_to_bucket(job_id, b"PK zip")
        self.assertEqual(self.uploaded(job_id).get_json()["code"], "bad_file_type")
        self.assertEqual(self.bucket.objects, {})

    def test_cleanup_fails_uploads_that_never_arrive(self):
        job_id = self.start().get_json()["job"]["id"]
        self.put_to_bucket(job_id, b"%PDF-half")
        with mock.patch.object(pdf_endpoint, "datetime", wraps=datetime) as fake_dt:
            fake_dt.now.return_value = datetime.now(timezone.utc) + timedelta(hours=1, minutes=1)
            pdf_endpoint.clean_up_work()
        self.assertEqual(db.get_job(job_id)["status"], "error")
        self.assertEqual(self.bucket.objects, {})

    def test_cleanup_keeps_the_file_of_an_upload_in_progress(self):
        job_id = self.start().get_json()["job"]["id"]
        self.put_to_bucket(job_id, b"%PDF-1.4")
        pdf_endpoint.clean_up_work()
        self.assertIn(f"work/{job_id}/score.pdf", self.bucket.objects)

    def test_read_and_save_with_the_files_in_the_bucket(self):
        """The worker reads from and writes page images to the bucket, and empties it once saved."""
        job_id = self.start().get_json()["job"]["id"]
        path = os.path.join(self.tmp, "score.pdf")
        make_pdf(path, 3)
        with open(path, "rb") as f:
            self.put_to_bucket(job_id, f.read())
        self.uploaded(job_id)
        pdf_endpoint.data_queue.get_nowait()

        def fake_read(pdf_path, pages_dir):
            self.assertTrue(os.path.isfile(pdf_path))
            os.makedirs(pages_dir)
            for n in (1, 2, 3):
                with open(os.path.join(pages_dir, f"{n}.png"), "wb") as f:
                    f.write(b"png %d" % n)
            return [["Tuba"], [], []]

        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=fake_read):
            pdf_endpoint.run_task(pdf_endpoint.READ, job_id)
        self.assertEqual(db.get_job(job_id)["status"], "review")
        resp = self.client.get(f"/jobs/{job_id}/pages/2.png", headers=bearer())
        self.assertEqual((resp.status_code, resp.data), (200, b"png 2"))

        drive = FakeDrive()
        with mock.patch.object(pdf_endpoint.google_auth, "get_credentials", return_value="creds"), \
                mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", return_value="root-id"), \
                mock.patch.object(pdf_endpoint.drive_client, "build_service", return_value="service"), \
                mock.patch.object(pdf_endpoint.drive_client, "create_folder", side_effect=drive.create_folder), \
                mock.patch.object(pdf_endpoint.drive_client, "upload_file", side_effect=drive.upload_file):
            split = self.client.get(f"/jobs/{job_id}/split", headers=bearer()).get_json()["proposed_split"]
            self.assertEqual(self.client.put(f"/jobs/{job_id}/split", json=split, headers=bearer()).status_code, 200)
            pdf_endpoint.run_task(*pdf_endpoint.data_queue.get_nowait())
        self.assertEqual(db.get_job(job_id)["status"], "done")
        self.assertEqual(len(drive.files), 2)  # the score and its one part
        self.assertEqual(self.bucket.objects, {})


class FakeDrive:
    """Records what the worker sends to Drive instead of calling Google."""

    def __init__(self):
        self.folders, self.files = [], []

    def create_folder(self, service, name, parent_id, app_props):
        self.folders.append((name, parent_id, app_props))
        # the first folder is the job's; instrument folders made inside it get ids of their own
        return "job-folder-id" if len(self.folders) == 1 else f"folder-{name}"

    def upload_file(self, service, local_path, name, parent_id, app_props, mime="application/pdf"):
        with open(local_path, "rb") as f:
            self.files.append((name, parent_id, app_props, f.read()))
        return f"file-{len(self.files)}"


def make_pdf(path, n_pages):
    """Write a PDF whose page i (0-based) is (100 + i) points wide, so pages can be told apart."""
    writer = PdfWriter()
    for i in range(n_pages):
        writer.add_blank_page(width=100 + i, height=100)
    with open(path, "wb") as f:
        writer.write(f)


def page_ids(data):
    """The 0-based pages of the original score that a part PDF holds."""
    return [int(p.mediabox.width) - 100 for p in PdfReader(io.BytesIO(data)).pages]


# OCR text for a 6-page score: a cover page, Tuba (2 pages), French Horn (2 pages, named "Horn"), Tuba again
SCORE_TEXT = [["Hands of Mercy"], ["Tuba", "Allegro"], ["Tuba - 2"], ["French Horn in F"], [], ["Tuba"]]


class WorkerTestCase(ApiTestCase):
    """The worker with OCR and Google Drive faked; PDFs are real so splitting can be checked."""

    def setUp(self):
        super().setUp()
        connect_drive()
        self.drive = FakeDrive()
        self.page_text = SCORE_TEXT
        patches = [
            mock.patch.object(pdf_endpoint.google_auth, "get_credentials", return_value="creds"),
            mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", return_value="root-id"),
            mock.patch.object(pdf_endpoint.drive_client, "build_service", return_value="service"),
            mock.patch.object(pdf_endpoint.drive_client, "create_folder", side_effect=self.drive.create_folder),
            mock.patch.object(pdf_endpoint.drive_client, "upload_file", side_effect=self.drive.upload_file),
            mock.patch.object(pdf_endpoint, "read_pages", side_effect=self.fake_read_pages),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def fake_read_pages(self, pdf_path, pages_dir):
        os.makedirs(pages_dir)
        for n in range(1, len(self.page_text) + 1):
            with open(os.path.join(pages_dir, f"{n}.png"), "wb") as f:
                f.write(b"\x89PNG page %d" % n)
        return self.page_text

    def make_job(self, filename="Hands of Mercy.pdf", sub="google-oauth2|alice", pages=6):
        job_id = db.create_job(sub, filename)
        os.makedirs(job_files.job_dir(job_id))
        make_pdf(os.path.join(job_files.job_dir(job_id), pdf_endpoint.SCORE_NAME), pages)
        return job_id

    def read(self, job_id):
        pdf_endpoint.run_task(pdf_endpoint.READ, job_id)
        return db.get_job(job_id)

    def save(self, job_id, segments, body=None, **kw):
        """PUT the split, with anything else in body, then run the save task the endpoint queued."""
        resp = self.client.put(f"/jobs/{job_id}/split", json={"segments": segments, **(body or {})}, headers=bearer(**kw))
        if resp.status_code == 200:
            self.assertEqual(pdf_endpoint.data_queue.get_nowait(), (pdf_endpoint.SAVE, job_id))
            pdf_endpoint.run_task(pdf_endpoint.SAVE, job_id)
        return resp

    def uploaded_parts(self):
        return [(name, props["bpm_instrument"], page_ids(data))
                for name, _, props, data in self.drive.files if props["bpm_kind"] == "part"]


def seg(name, first, last, skip=False):
    return {"name": name, "first": first, "last": last, "skip": skip}


class ReadTaskTests(WorkerTestCase):
    def test_read_stops_at_review_with_a_proposal(self):
        job_id = self.make_job()
        job = self.read(job_id)
        self.assertEqual((job["status"], job["page_count"]), ("review", 6))
        self.assertEqual(job["proposed_split"]["segments"], [
            seg("Unlabelled pages", 1, 1, True), seg("Tuba", 2, 3), seg("Horn", 4, 5), seg("Tuba", 6, 6),
        ])
        self.assertEqual(self.drive.files, [])
        # the score and page images are kept for the review screen
        job_dir = job_files.job_dir(job_id)
        self.assertTrue(os.path.isfile(os.path.join(job_dir, pdf_endpoint.SCORE_NAME)))
        self.assertTrue(os.path.isfile(os.path.join(job_dir, pdf_endpoint.PAGES_DIR, "6.png")))

    def test_read_failure_sets_error_and_cleans_up(self):
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=RuntimeError("bad pdf")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            job = self.read(job_id)
        self.assertEqual(job["status"], "error")
        self.assertIn("Could not read", job["error"])
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))

    def test_ocr_service_failure_says_so(self):
        import ocr_vision
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=ocr_vision.VisionError("HTTP 503")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            job = self.read(job_id)
        self.assertEqual(job["status"], "error")
        self.assertEqual(job["error"], ocr_vision.VisionError.user_message)

    def test_empty_pdf_is_an_error(self):
        self.page_text = []
        with self.assertLogs(pdf_endpoint.log, "ERROR"):
            job = self.read(self.make_job())
        self.assertEqual(job["status"], "error")
        self.assertIn("No pages", job["error"])

    def test_vanished_job_is_skipped(self):
        with self.assertLogs(pdf_endpoint.log, "WARNING"):
            pdf_endpoint.run_task(pdf_endpoint.READ, "no-such-job")


class SaveTaskTests(WorkerTestCase):
    def test_proposed_split_saved_unchanged(self):
        job_id = self.make_job()
        proposal = self.read(job_id)["proposed_split"]["segments"]
        resp = self.save(job_id, proposal)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "splitting")

        job = db.get_job(job_id)
        self.assertEqual((job["status"], job["drive_folder_id"], job["parts_count"]), ("done", "job-folder-id", 2))
        self.assertIsNotNone(job["reviewed_at"])
        self.assertEqual(self.drive.folders,
                         [("Hands of Mercy", "root-id", {"bpm_kind": "job", "bpm_job_id": job_id})])
        name, parent, props, data = self.drive.files[0]
        self.assertEqual((name, parent, props["bpm_kind"]), ("Hands of Mercy.pdf", "job-folder-id", "score"))
        self.assertEqual(page_ids(data), [0, 1, 2, 3, 4, 5])
        # tuba's pages that aren't next to each other become one file; the skipped cover page is in no part
        self.assertEqual(self.uploaded_parts(), [
            ("Hands of Mercy - Tuba.pdf", "Tuba", [1, 2, 5]),
            ("Hands of Mercy - Horn.pdf", "Horn", [3, 4]),
        ])
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))

    def test_hand_edited_split_produces_exactly_those_files(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.save(job_id, [
            seg("  Conductor's   note ", 1, 1),
            seg("Trumpet 1", 2, 2), seg("Trumpet 2", 3, 3),
            seg("french horn", 4, 4), seg("Horn (cue)", 5, 5, skip=True), seg("TRUMPET 1", 6, 6),
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.uploaded_parts(), [
            ("Hands of Mercy - Conductor's note.pdf", "Conductor's note", [0]),
            ("Hands of Mercy - Trumpet 1.pdf", "Trumpet 1", [1, 5]),
            ("Hands of Mercy - Trumpet 2.pdf", "Trumpet 2", [2]),
            ("Hands of Mercy - french horn.pdf", "french horn", [3]),
        ])
        self.assertEqual(db.get_job(job_id)["parts_count"], 4)
        self.assertEqual(db.get_job(job_id)["final_split"]["segments"][0]["name"], "Conductor's note")
        # Trumpet 1 and 2 share a folder; parts of an instrument with one part stay in the score's folder
        self.assertEqual(self.drive.folders[1:], [
            ("Trumpet", "job-folder-id", {"bpm_kind": "instrument", "bpm_job_id": job_id})])
        parents = {name: parent for name, parent, props, _ in self.drive.files if props["bpm_kind"] == "part"}
        self.assertEqual(parents, {
            "Hands of Mercy - Conductor's note.pdf": "job-folder-id",
            "Hands of Mercy - Trumpet 1.pdf": "folder-Trumpet",
            "Hands of Mercy - Trumpet 2.pdf": "folder-Trumpet",
            "Hands of Mercy - french horn.pdf": "job-folder-id",
        })

    def test_parts_go_in_the_folders_the_librarian_chose(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.save(job_id, [
            dict(seg("Flute", 1, 2), folder="Woodwinds"), dict(seg("Oboe", 3, 3), folder="woodwinds"),
            seg("Trumpet 1", 4, 4), dict(seg("Trumpet 2", 5, 5), folder="Brass"), seg("Tuba", 6, 6),
        ])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(db.get_job(job_id)["final_split"]["segments"][1]["folder"], "woodwinds")
        # one folder per name, matched ignoring case; Trumpet 1 still goes in its instrument's folder
        self.assertEqual([name for name, _, _ in self.drive.folders[1:]], ["Woodwinds", "Trumpet", "Brass"])
        parents = {name: parent for name, parent, props, _ in self.drive.files if props["bpm_kind"] == "part"}
        self.assertEqual(parents, {
            "Hands of Mercy - Flute.pdf": "folder-Woodwinds",
            "Hands of Mercy - Oboe.pdf": "folder-Woodwinds",
            "Hands of Mercy - Trumpet 1.pdf": "folder-Trumpet",
            "Hands of Mercy - Trumpet 2.pdf": "folder-Brass",
            "Hands of Mercy - Tuba.pdf": "job-folder-id",
        })

    def test_a_flat_split_puts_every_file_in_the_scores_folder(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.save(job_id, [dict(seg("Flute", 1, 2), folder="Woodwinds"), seg("Trumpet", 3, 4), seg("Trumpet 2", 5, 6)],
                         {"flat": True})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([name for name, _, _ in self.drive.folders], ["Hands of Mercy"])
        self.assertEqual({parent for _, parent, _, _ in self.drive.files}, {"job-folder-id"})
        # numbered and tagged as they would be in folders
        self.assertEqual([(name, part) for name, part, _ in self.uploaded_parts()], [
            ("Hands of Mercy - Flute.pdf", "Flute"), ("Hands of Mercy - Trumpet 1.pdf", "Trumpet 1"),
            ("Hands of Mercy - Trumpet 2.pdf", "Trumpet 2")])

    def test_a_new_title_names_the_folder_and_every_file(self):
        job_id = self.make_job("scan0042.pdf")
        self.read(job_id)
        resp = self.save(job_id, [seg("Tuba", 1, 6)], {"title": " Sing,  Sing! No. 2 "})
        self.assertEqual(resp.get_json()["title"], "Sing, Sing! No. 2")
        self.assertEqual([name for name, _, _ in self.drive.folders], ["Sing, Sing! No. 2"])
        self.assertEqual([name for name, *_ in self.drive.files], ["Sing, Sing! No. 2.pdf", "Sing, Sing! No. 2 - Tuba.pdf"])

    def test_every_part_of_an_instrument_with_several_is_numbered(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.save(job_id, [seg("Clarinet 2", 1, 2), seg("Clarinet", 3, 4), seg("clarinet 3", 5, 5),
                                  seg("Tuba", 6, 6)])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.uploaded_parts(), [
            ("Hands of Mercy - Clarinet 2.pdf", "Clarinet 2", [0, 1]),
            ("Hands of Mercy - Clarinet 1.pdf", "Clarinet 1", [2, 3]),
            ("Hands of Mercy - clarinet 3.pdf", "clarinet 3", [4]),
            ("Hands of Mercy - Tuba.pdf", "Tuba", [5]),
        ])
        self.assertEqual([name for name, _, _ in self.drive.folders], ["Hands of Mercy", "Clarinet"])

    def test_new_root_folder_id_is_saved(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", return_value="new-root"):
            self.save(job_id, [seg("Tuba", 1, 6)])
        self.assertEqual(db.get_google_account("google-oauth2|alice")["root_folder_id"], "new-root")

    def test_split_failure_sets_error_and_cleans_up(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(pdf_endpoint, "split_pdf", side_effect=RuntimeError("bad pdf")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            self.save(job_id, [seg("Tuba", 1, 6)])
        job = db.get_job(job_id)
        self.assertEqual(job["status"], "error")
        self.assertIn("Could not split", job["error"])
        self.assertEqual(self.drive.files, [])
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))

    def test_drive_failure_sets_error(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(pdf_endpoint.drive_client, "upload_file", side_effect=OSError("network down")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            self.save(job_id, [seg("Tuba", 1, 6)])
        job = db.get_job(job_id)
        self.assertEqual(job["status"], "error")
        self.assertIn("Google Drive", job["error"])
        self.assertNotIn("network down", job["error"])
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))

    def test_revoked_drive_access_disconnects_account(self):
        job_id = self.make_job()
        self.read(job_id)
        revoked = pdf_endpoint.RefreshError("invalid_grant: Token has been expired or revoked.")
        with mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", side_effect=revoked), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            self.save(job_id, [seg("Tuba", 1, 6)])
        self.assertIn("Connect Drive again", db.get_job(job_id)["error"])
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))

    def test_drive_disconnected_before_save_sets_error(self):
        job_id = self.make_job()
        self.read(job_id)
        with mock.patch.object(pdf_endpoint.google_auth, "get_credentials", return_value=None), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            self.save(job_id, [seg("Tuba", 1, 6)])
        self.assertIn("not connected", db.get_job(job_id)["error"])

    def test_worker_keeps_running_after_a_failure(self):
        calls = []

        def flaky_read(pdf_path, pages_dir):
            calls.append(pdf_path)
            if len(calls) == 1:
                raise RuntimeError("bad pdf")
            return self.fake_read_pages(pdf_path, pages_dir)

        first, second = self.make_job(), self.make_job()
        with mock.patch.object(pdf_endpoint, "read_pages", side_effect=flaky_read), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.data_queue.put((pdf_endpoint.READ, first))
            pdf_endpoint.data_queue.put((pdf_endpoint.READ, second))
            pdf_endpoint.start_worker()
            pdf_endpoint.data_queue.join()
        self.assertEqual([db.get_job(first)["status"], db.get_job(second)["status"]], ["error", "review"])


class ReviewEndpointTests(WorkerTestCase):
    def test_review_endpoints_need_auth(self):
        job_id = self.make_job()
        for method, url in [("get", f"/jobs/{job_id}/split"), ("put", f"/jobs/{job_id}/split"),
                            ("get", f"/jobs/{job_id}/pages/1.png"), ("delete", f"/jobs/{job_id}")]:
            self.assertEqual(getattr(self.client, method)(url).status_code, 401, (method, url))

    def test_get_split_returns_proposal_and_ocr_text(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.client.get(f"/jobs/{job_id}/split", headers=bearer())
        self.assertEqual(resp.status_code, 200)
        body = resp.get_json()
        self.assertEqual(body["page_count"], 6)
        self.assertEqual(body["proposed_split"]["page_count"], 6)
        self.assertEqual(body["proposed_split"]["segments"][1], seg("Tuba", 2, 3))
        self.assertEqual(body["ocr_text_per_page"],
                         [[], ["Tuba"], ["Tuba - 2"], ["French Horn in F"], [], ["Tuba"]])
        self.assertEqual(body["job"]["status"], "review")
        self.assertEqual(body["job"]["title"], "Hands of Mercy")
        self.assertIsNotNone(body["job"]["expires_at"])

    def test_get_split_before_review_is_409(self):
        job_id = self.make_job()
        resp = self.client.get(f"/jobs/{job_id}/split", headers=bearer())
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["status"], "queued")

    def test_other_users_job_is_404(self):
        job_id = self.make_job()
        self.read(job_id)
        bob = {"sub": "google-oauth2|bob", "email": "bob@example.com"}
        self.assertEqual(self.client.get(f"/jobs/{job_id}/split", headers=bearer(**bob)).status_code, 404)
        self.assertEqual(self.client.get(f"/jobs/{job_id}/pages/1.png", headers=bearer(**bob)).status_code, 404)
        self.assertEqual(self.save(job_id, [seg("Tuba", 1, 6)], **bob).status_code, 404)
        self.assertEqual(self.client.delete(f"/jobs/{job_id}", headers=bearer(**bob)).status_code, 404)
        self.assertEqual(db.get_job(job_id)["status"], "review")
        self.assertEqual(self.client.get("/jobs/missing/split", headers=bearer()).status_code, 404)

    def test_page_images(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.client.get(f"/jobs/{job_id}/pages/2.png", headers=bearer())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, "image/png")
        self.assertEqual(resp.data, b"\x89PNG page 2")
        self.assertIn("private", resp.headers["Cache-Control"])
        resp.close()
        for page in ["0", "7", "-1"]:
            self.assertEqual(self.client.get(f"/jobs/{job_id}/pages/{page}.png", headers=bearer()).status_code,
                             404, page)

    def test_page_images_only_while_in_review(self):
        job_id = self.make_job()
        self.assertEqual(self.client.get(f"/jobs/{job_id}/pages/1.png", headers=bearer()).status_code, 409)

    def test_invalid_split_is_400_with_problems(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.save(job_id, [seg("Tuba", 1, 2), seg("", 4, 6)])
        self.assertEqual(resp.status_code, 400)
        body = resp.get_json()
        self.assertEqual(body["code"], "invalid_split")
        self.assertEqual([p["segment"] for p in body["problems"]], [1, 1])
        self.assertEqual(db.get_job(job_id)["status"], "review")
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_a_title_that_cannot_be_used_is_400(self):
        job_id = self.make_job()
        self.read(job_id)
        for title in ("  ", "x" * 121, 7):
            resp = self.save(job_id, [seg("Tuba", 1, 6)], {"title": title})
            self.assertEqual((resp.status_code, resp.get_json()["problems"][0]["segment"]), (400, None))
        job = db.get_job(job_id)
        self.assertEqual((job["status"], job["filename"]), ("review", "Hands of Mercy.pdf"))

    def test_missing_body_is_400(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.client.put(f"/jobs/{job_id}/split", data="nope", headers=bearer())
        self.assertEqual(resp.status_code, 400)

    def test_saving_twice_is_409(self):
        job_id = self.make_job()
        self.read(job_id)
        first = self.client.put(f"/jobs/{job_id}/split", json={"segments": [seg("Tuba", 1, 6)]}, headers=bearer())
        second = self.client.put(f"/jobs/{job_id}/split", json={"segments": [seg("Tuba", 1, 6)]}, headers=bearer())
        self.assertEqual((first.status_code, second.status_code), (200, 409))
        self.assertEqual(pdf_endpoint.data_queue.qsize(), 1)

    def test_cancel(self):
        job_id = self.make_job()
        self.read(job_id)
        resp = self.client.delete(f"/jobs/{job_id}", headers=bearer())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json()["status"], "cancelled")
        self.assertFalse(os.path.exists(job_files.job_dir(job_id)))
        self.assertEqual(self.client.get(f"/jobs/{job_id}/split", headers=bearer()).status_code, 409)
        self.assertEqual(self.client.delete(f"/jobs/{job_id}", headers=bearer()).status_code, 409)

    def test_cannot_cancel_a_job_being_read(self):
        job_id = self.make_job()
        self.assertEqual(self.client.delete(f"/jobs/{job_id}", headers=bearer()).status_code, 409)
        self.assertEqual(db.get_job(job_id)["status"], "queued")


class RestartAndCleanupTests(WorkerTestCase):
    def test_restart_fails_running_jobs_but_keeps_review(self):
        queued, waiting, done = self.make_job(), self.make_job(), self.make_job()
        self.read(waiting)
        self.read(done)
        self.save(done, [seg("Tuba", 1, 6)])
        os.makedirs(os.path.join(job_files.WORK_DIR, "leftover"))
        with self.assertLogs(pdf_endpoint.log, "WARNING"):
            pdf_endpoint.recover_jobs()

        self.assertEqual(db.get_job(queued)["status"], "error")
        self.assertIn("restarted", db.get_job(queued)["error"])
        self.assertEqual(db.get_job(done)["status"], "done")
        self.assertEqual(db.get_job(waiting)["status"], "review")
        self.assertEqual(os.listdir(job_files.WORK_DIR), [waiting])
        # and the review can still be finished after the restart
        page = self.client.get(f"/jobs/{waiting}/pages/1.png", headers=bearer())
        self.assertEqual(page.status_code, 200)
        page.close()
        self.assertEqual(self.save(waiting, [seg("Tuba", 1, 6)]).status_code, 200)
        self.assertEqual(db.get_job(waiting)["status"], "done")

    def test_old_reviews_expire(self):
        old, recent = self.make_job(), self.make_job()
        self.read(old)
        self.read(recent)
        later = datetime.now(timezone.utc) + timedelta(days=10)
        with mock.patch.object(db, "_now", return_value=later.isoformat()):
            db.update_job(recent, "review")  # still waiting, but only for 4 days by the time of cleanup
        with mock.patch.object(pdf_endpoint, "datetime", wraps=datetime) as fake_dt:
            fake_dt.now.return_value = datetime.now(timezone.utc) + timedelta(days=14, minutes=1)
            pdf_endpoint.clean_up_work()
        self.assertEqual(db.get_job(old)["status"], "expired")
        self.assertIn("14 days", db.get_job(old)["error"])
        self.assertFalse(os.path.exists(job_files.job_dir(old)))
        self.assertEqual(db.get_job(recent)["status"], "review")
        self.assertTrue(os.path.exists(job_files.job_dir(recent)))

    def test_hourly_cleanup_keeps_running_jobs(self):
        reading = self.make_job()
        db.update_job(reading, "reading")
        os.makedirs(os.path.join(job_files.WORK_DIR, "orphan"))
        pdf_endpoint.clean_up_work()
        self.assertEqual(sorted(os.listdir(job_files.WORK_DIR)), [reading])

    def test_cleanup_keeps_a_folder_made_while_it_runs(self):
        os.makedirs(os.path.join(job_files.WORK_DIR, "orphan"))
        real = db.job_ids_with_status
        new_jobs = []

        def upload_arrives(*statuses):
            # an upload creates its job and folder while cleanup is asking which jobs need folders
            new_jobs.append(self.make_job())
            return real(*statuses)

        with mock.patch.object(db, "job_ids_with_status", side_effect=upload_arrives):
            pdf_endpoint.clean_up_work()
        self.assertEqual(os.listdir(job_files.WORK_DIR), new_jobs)

    def test_cleanup_with_no_work_folder(self):
        pdf_endpoint.clean_up_work()
        self.assertFalse(os.path.exists(job_files.WORK_DIR))

    def test_start_cleanup_runs_on_a_timer(self):
        ran = threading.Event()
        stop = threading.Event()
        with mock.patch.object(pdf_endpoint, "clean_up_work", side_effect=ran.set):
            thread = pdf_endpoint.start_cleanup(interval_seconds=0.01, stop=stop)
            self.assertTrue(ran.wait(2))
            stop.set()
            # the thread must be gone before the real clean_up_work is back
            thread.join(2)
            self.assertFalse(thread.is_alive())

    @unittest.skipIf(sqlite_only, "tests SQLite itself")
    def test_old_database_gets_new_columns(self):
        import sqlite3
        old_db = os.path.join(self.tmp, "old.sqlite3")
        patch = mock.patch.object(db, "DB_PATH", old_db)
        patch.start()
        self.addCleanup(patch.stop)
        conn = sqlite3.connect(old_db)
        conn.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, auth0_sub TEXT NOT NULL, filename TEXT NOT NULL, "
                     "status TEXT NOT NULL, drive_folder_id TEXT, parts_count INTEGER, error TEXT, "
                     "created_at TEXT NOT NULL, updated_at TEXT NOT NULL)")
        conn.execute("INSERT INTO jobs VALUES ('old', 'google-oauth2|alice', 'Old.pdf', 'done', 'f', 2, NULL, 't', 't')")
        conn.commit()
        conn.close()
        job = db.get_job("old")
        self.assertEqual((job["status"], job["page_count"], job["proposed_split"]), ("done", None, None))
        self.assertEqual(self.client.get("/jobs", headers=bearer()).get_json()[0]["id"], "old")


class JobsEndpointTests(ApiTestCase):
    def test_jobs_need_auth(self):
        for url in ["/jobs", "/jobs/abc"]:
            self.assertEqual(self.client.get(url).status_code, 401, url)

    def test_list_and_get_only_own_jobs(self):
        mine = db.create_job("google-oauth2|alice", "Mine.pdf")
        theirs = db.create_job("google-oauth2|bob", "Theirs.pdf")
        db.update_job(mine, "done", drive_folder_id="folder-1", parts_count=4)

        listed = self.client.get("/jobs", headers=bearer()).get_json()
        self.assertEqual([j["id"] for j in listed], [mine])
        self.assertEqual(listed[0]["drive_folder_url"], "https://drive.google.com/drive/folders/folder-1")
        self.assertEqual(listed[0]["parts_count"], 4)

        self.assertEqual(self.client.get(f"/jobs/{mine}", headers=bearer()).status_code, 200)
        self.assertEqual(self.client.get(f"/jobs/{theirs}", headers=bearer()).status_code, 404)
        self.assertEqual(self.client.get("/jobs/missing", headers=bearer()).status_code, 404)

    def test_newest_job_first(self):
        first = db.create_job("google-oauth2|alice", "First.pdf")
        second = db.create_job("google-oauth2|alice", "Second.pdf")
        listed = self.client.get("/jobs", headers=bearer()).get_json()
        self.assertEqual([j["id"] for j in listed], [second, first])


def drive_file(file_id, name, job_id, kind, instrument=None):
    props = {"bpm_kind": kind, "bpm_job_id": job_id}
    if instrument is not None:
        props["bpm_instrument"] = instrument
    return {"id": file_id, "name": name, "webViewLink": f"https://drive/{file_id}", "appProperties": props}


class FilesEndpointTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        connect_drive()
        self.drive_files = []
        patches = [
            mock.patch.object(pdf_endpoint.google_auth, "get_credentials",
                              side_effect=lambda sub: "creds" if db.get_google_account(sub) else None),
            mock.patch.object(pdf_endpoint.drive_client, "build_service", return_value="service"),
            mock.patch.object(pdf_endpoint.drive_client, "list_job_files", side_effect=lambda s: self.drive_files),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def done_job(self, filename, sub="google-oauth2|alice"):
        job_id = db.create_job(sub, filename)
        db.update_job(job_id, "done", drive_folder_id=f"folder-{job_id}", parts_count=2)
        return job_id

    def get_files(self, **kw):
        return self.client.get("/files", headers=bearer(**kw))

    def test_files_need_auth(self):
        self.assertEqual(self.client.get("/files").status_code, 401)

    def test_drive_not_connected_is_409(self):
        resp = self.get_files(sub="google-oauth2|bob", email="b@x.com")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["code"], "drive_not_connected")

    def test_groups_files_by_score(self):
        older = self.done_job("Older Song.pdf")
        newer = self.done_job("Hands of Mercy.pdf")
        self.drive_files = [
            drive_file("t", "Hands of Mercy - Tuba.pdf", newer, "part", "tuba"),
            drive_file("s", "Hands of Mercy.pdf", newer, "score"),
            drive_file("e", "Hands of Mercy - Euphonium.pdf", newer, "part", "euphonium"),
            drive_file("o", "Older Song - Flute.pdf", older, "part", "flute"),
        ]
        body = self.get_files().get_json()
        self.assertEqual([s["title"] for s in body], ["Hands of Mercy", "Older Song"])
        first = body[0]
        self.assertEqual(first["folder_url"], f"https://drive.google.com/drive/folders/folder-{newer}")
        self.assertEqual(first["score"], {"id": "s", "name": "Hands of Mercy.pdf",
                                          "url": "https://drive/s", "instrument": None})
        self.assertEqual([p["name"] for p in first["parts"]],
                         ["Hands of Mercy - Euphonium.pdf", "Hands of Mercy - Tuba.pdf"])
        self.assertEqual(first["parts"][1]["instrument"], "tuba")

    def test_deleted_files_and_folders_drop_out(self):
        kept = self.done_job("Kept.pdf")
        self.done_job("Folder Deleted.pdf")
        self.drive_files = [drive_file("k", "Kept - Tuba.pdf", kept, "part", "tuba")]
        body = self.get_files().get_json()
        self.assertEqual([s["title"] for s in body], ["Kept"])
        self.assertIsNone(body[0]["score"])

    def test_unfinished_and_other_users_jobs_are_left_out(self):
        running = db.create_job("google-oauth2|alice", "Running.pdf")
        theirs = self.done_job("Theirs.pdf", sub="google-oauth2|bob")
        self.drive_files = [drive_file("r", "Running - Tuba.pdf", running, "part"),
                            drive_file("x", "Theirs - Tuba.pdf", theirs, "part")]
        self.assertEqual(self.get_files().get_json(), [])

    def test_revoked_access_disconnects_and_is_409(self):
        revoked = pdf_endpoint.RefreshError("invalid_grant: Token has been expired or revoked.")
        with mock.patch.object(pdf_endpoint.drive_client, "list_job_files", side_effect=revoked):
            resp = self.get_files()
        self.assertEqual(resp.status_code, 409)
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))

    def test_other_drive_errors_are_502(self):
        with mock.patch.object(pdf_endpoint.drive_client, "list_job_files", side_effect=OSError("down")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            resp = self.get_files()
        self.assertEqual(resp.status_code, 502)
        self.assertIsNotNone(db.get_google_account("google-oauth2|alice"))


class DriveClientTests(unittest.TestCase):
    def test_list_job_files_follows_pages(self):
        import drive_client
        service = mock.MagicMock()
        service.files.return_value.list.return_value.execute.side_effect = [
            {"files": [{"id": "1"}], "nextPageToken": "p2"},
            {"files": [{"id": "2"}]},
        ]
        self.assertEqual([f["id"] for f in drive_client.list_job_files(service)], ["1", "2"])
        calls = service.files.return_value.list.call_args_list
        self.assertEqual([c.kwargs["pageToken"] for c in calls], [None, "p2"])
        self.assertIn("trashed=false", calls[0].kwargs["q"])

    def test_upload_and_folder_calls(self):
        import drive_client
        service = mock.MagicMock()
        service.files.return_value.create.return_value.execute.return_value = {"id": "new-id"}
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(b"%PDF")
        self.addCleanup(os.remove, f.name)

        self.assertEqual(drive_client.create_folder(service, "Song", "root", {"bpm_kind": "job"}), "new-id")
        body = service.files.return_value.create.call_args.kwargs["body"]
        self.assertEqual((body["parents"], body["mimeType"]), (["root"], drive_client.FOLDER_MIME))

        self.assertEqual(drive_client.upload_file(service, f.name, "Song - Tuba.pdf", "folder", {}), "new-id")
        call = service.files.return_value.create.call_args.kwargs
        self.assertEqual((call["body"]["name"], call["body"]["parents"]), ("Song - Tuba.pdf", ["folder"]))
        self.assertEqual(call["media_body"].mimetype(), "application/pdf")
        service.files.return_value.create.return_value.execute.assert_called_with(num_retries=drive_client.RETRIES)
        self.assertTrue(call["media_body"].stream().closed)



class FakeFlow:
    """Stands in for google_auth_oauthlib Flow."""
    scopes = google_auth.SCOPES
    refresh_token = "refresh-123"
    fail = False

    @classmethod
    def from_client_config(cls, config, scopes, redirect_uri):
        assert redirect_uri == "postmessage"
        return cls()

    def fetch_token(self, code):
        if FakeFlow.fail:
            raise ValueError("invalid_grant")
        self.oauth2session = SimpleNamespace(token={"scope": FakeFlow.scopes})
        self.credentials = SimpleNamespace(refresh_token=FakeFlow.refresh_token, id_token="idtok")


class GoogleConnectTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        secrets = os.path.join(self.tmp, "web_client.json")
        with open(secrets, "w") as f:
            f.write('{"web": {"client_id": "cid", "client_secret": "csecret", '
                    '"token_uri": "https://oauth2.googleapis.com/token"}}')
        FakeFlow.scopes, FakeFlow.refresh_token, FakeFlow.fail = google_auth.SCOPES, "refresh-123", False
        patches = [
            mock.patch.object(google_auth, "CLIENT_SECRETS_PATH", secrets),
            mock.patch.object(google_auth, "Flow", FakeFlow),
            mock.patch.object(google_auth.id_token, "verify_oauth2_token", return_value={"email": "alice@gmail.com"}),
            mock.patch.object(google_auth.drive_client, "ensure_root_folder", return_value="root-folder-id"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def connect(self, code="abc", **kw):
        return self.client.post("/google/connect", json={"code": code}, headers=bearer(**kw))

    def test_status_starts_disconnected(self):
        resp = self.client.get("/google/status", headers=bearer())
        self.assertEqual(resp.get_json(), {"connected": False, "google_email": None})

    def test_connect_stores_encrypted_token(self):
        resp = self.connect()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.get_json(), {"connected": True, "google_email": "alice@gmail.com"})

        row = db.get_google_account("google-oauth2|alice")
        self.assertEqual(row["root_folder_id"], "root-folder-id")
        self.assertNotIn("refresh-123", row["refresh_token_enc"])
        self.assertEqual(google_auth.decrypt_token(row["refresh_token_enc"]), "refresh-123")

        status = self.client.get("/google/status", headers=bearer()).get_json()
        self.assertEqual(status, {"connected": True, "google_email": "alice@gmail.com"})
        other = self.client.get("/google/status", headers=bearer(sub="google-oauth2|bob", email="b@x.com")).get_json()
        self.assertFalse(other["connected"])

    def test_get_credentials_for_background_work(self):
        self.connect()
        creds = google_auth.get_credentials("google-oauth2|alice")
        self.assertEqual(creds.refresh_token, "refresh-123")
        self.assertEqual(creds.client_id, "cid")
        self.assertIsNone(google_auth.get_credentials("google-oauth2|nobody"))

    def test_reconnect_without_refresh_token_keeps_old_one(self):
        self.connect()
        FakeFlow.refresh_token = None
        self.assertEqual(self.connect().status_code, 200)
        row = db.get_google_account("google-oauth2|alice")
        self.assertEqual(google_auth.decrypt_token(row["refresh_token_enc"]), "refresh-123")

    def test_first_connect_without_refresh_token_is_409(self):
        FakeFlow.refresh_token = None
        resp = self.connect()
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["code"], "no_refresh_token")

    def test_drive_scope_unticked_is_400(self):
        FakeFlow.scopes = ["openid", "https://www.googleapis.com/auth/userinfo.email"]
        resp = self.connect()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["code"], "drive_scope_missing")
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))

    def test_bad_code_is_400(self):
        FakeFlow.fail = True
        with self.assertLogs(google_auth.log, "ERROR"):
            resp = self.connect()
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.get_json()["code"], "exchange_failed")

    def test_missing_code_is_400(self):
        resp = self.client.post("/google/connect", json={}, headers=bearer())
        self.assertEqual(resp.status_code, 400)

    def test_desktop_client_is_rejected_with_clear_error(self):
        with open(google_auth.CLIENT_SECRETS_PATH, "w") as f:
            f.write('{"installed": {"client_id": "x"}}')
        with self.assertLogs(google_auth.log, "ERROR"):
            resp = self.connect()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.get_json()["code"], "google_not_configured")
        self.assertIn("Web application", resp.get_json()["description"])

    def test_disconnect_revokes_and_deletes(self):
        self.connect()
        with mock.patch.object(google_auth.requests, "post", return_value=SimpleNamespace(status_code=200)) as post:
            resp = self.client.post("/google/disconnect", headers=bearer())
        self.assertEqual(resp.get_json(), {"connected": False, "google_email": None})
        post.assert_called_once()
        self.assertEqual(post.call_args.kwargs["data"], {"token": "refresh-123"})
        self.assertIsNone(db.get_google_account("google-oauth2|alice"))



if __name__ == "__main__":
    unittest.main()

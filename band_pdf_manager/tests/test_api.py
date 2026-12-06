"""API tests for the Flask backend. Run from band_pdf_manager/:  python -m unittest discover -s tests -p "test_*.py"

Auth0 is faked with a locally generated RSA key, and Google calls are mocked, so no network is needed.
"""
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import rsa

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
os.environ.setdefault("TOKEN_ENC_KEY", Fernet.generate_key().decode())

import jwt  # noqa: E402

import auth  # noqa: E402
import db  # noqa: E402
import google_auth  # noqa: E402
import pdf_endpoint  # noqa: E402
import zip_file  # noqa: E402

PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwksClient:
    def get_signing_key_from_jwt(self, token):
        return SimpleNamespace(key=PRIVATE_KEY.public_key())


def make_token(sub="auth0|alice", email="alice@example.com", **overrides):
    claims = {
        "sub": sub,
        auth.EMAIL_KEY: email,
        "aud": auth.API_AUDIENCE,
        "iss": f"https://{auth.AUTH0_DOMAIN}/",
        "exp": int(time.time()) + 600,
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
            mock.patch.object(db, "DB_PATH", os.path.join(self.tmp, "test.sqlite3")),
            mock.patch.object(pdf_endpoint, "HOSTED_DIR", os.path.join(self.tmp, "hosted")),
            mock.patch.object(pdf_endpoint, "WORK_DIR", os.path.join(self.tmp, "work")),
            mock.patch.object(pdf_endpoint, "data_queue", pdf_endpoint.Queue()),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.client = pdf_endpoint.app.test_client()


class AuthTests(ApiTestCase):
    def test_missing_token_is_401(self):
        for method, url in [("get", "/auth_get_list"), ("get", "/google/status"), ("post", "/")]:
            resp = getattr(self.client, method)(url)
            self.assertEqual(resp.status_code, 401, url)
            self.assertEqual(resp.get_json()["code"], "authorization_header_missing")

    def test_expired_token_is_401(self):
        resp = self.client.get("/auth_get_list", headers=bearer(exp=int(time.time()) - 10))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["code"], "token_expired")

    def test_wrong_audience_is_401(self):
        resp = self.client.get("/auth_get_list", headers=bearer(aud="https://someone-else/"))
        self.assertEqual(resp.status_code, 401)

    def test_missing_email_claim_is_401(self):
        resp = self.client.get("/auth_get_list", headers=bearer(email=None))
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.get_json()["code"], "missing_claims")

    def test_cors_preflight_from_frontend(self):
        resp = self.client.options("/", headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        })
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "http://localhost:5173")

    def test_cors_rejects_other_origins(self):
        resp = self.client.get("/auth_get_list", headers={"Origin": "http://evil.example", **bearer()})
        self.assertIsNone(resp.headers.get("Access-Control-Allow-Origin"))


def connect_drive(sub="auth0|alice", root="root-id"):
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
        resp = self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "a.pdf")}, sub="auth0|bob", email="b@x.com")
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.get_json()["code"], "drive_not_connected")
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_pdf_creates_a_queued_job(self):
        resp = self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "My Score.pdf")})
        self.assertEqual(resp.status_code, 202)
        body = resp.get_json()
        self.assertEqual((body["filename"], body["status"]), ("My Score.pdf", "queued"))
        job_id = pdf_endpoint.data_queue.get_nowait()
        self.assertEqual(job_id, body["id"])
        self.assertEqual(db.get_job(job_id)["auth0_sub"], "auth0|alice")
        with open(os.path.join(pdf_endpoint.job_dir_for(job_id), pdf_endpoint.SCORE_NAME), "rb") as f:
            self.assertEqual(f.read(), b"%PDF-1.4")

    def test_folder_path_in_filename_is_dropped(self):
        self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "scores/2026/Low Brass.pdf")})
        self.assertEqual(db.get_job(pdf_endpoint.data_queue.get_nowait())["filename"], "Low Brass.pdf")

    def test_same_filename_from_two_users_does_not_collide(self):
        connect_drive("auth0|bob")
        self.upload({"file": (io.BytesIO(b"%PDF-a"), "score.pdf")})
        self.upload({"file": (io.BytesIO(b"%PDF-b"), "score.pdf")}, sub="auth0|bob", email="bob@example.com")
        a = pdf_endpoint.data_queue.get_nowait()
        b = pdf_endpoint.data_queue.get_nowait()
        self.assertNotEqual(pdf_endpoint.job_dir_for(a), pdf_endpoint.job_dir_for(b))


class FakeDrive:
    """Records what the worker sends to Drive instead of calling Google."""

    def __init__(self):
        self.folders, self.files = [], []

    def create_folder(self, service, name, parent_id, app_props):
        self.folders.append((name, parent_id, app_props))
        return "job-folder-id"

    def upload_file(self, service, local_path, name, parent_id, app_props, mime="application/pdf"):
        with open(local_path, "rb") as f:
            self.files.append((name, parent_id, app_props, f.read()))
        return f"file-{len(self.files)}"


class WorkerTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        connect_drive()
        self.drive = FakeDrive()
        patches = [
            mock.patch.object(pdf_endpoint.google_auth, "get_credentials", return_value="creds"),
            mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", return_value="root-id"),
            mock.patch.object(pdf_endpoint.drive_client, "build_service", return_value="service"),
            mock.patch.object(pdf_endpoint.drive_client, "create_folder", side_effect=self.drive.create_folder),
            mock.patch.object(pdf_endpoint.drive_client, "upload_file", side_effect=self.drive.upload_file),
            mock.patch.object(pdf_endpoint, "split_parts", side_effect=self.fake_split),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def fake_split(pdf_path, parts_dir):
        os.makedirs(parts_dir)
        parts = []
        for instrument in ["tuba", "french horn", ""]:
            path = os.path.join(parts_dir, f"score_{instrument}.pdf")
            with open(path, "wb") as f:
                f.write(instrument.encode())
            parts.append((instrument, path))
        return parts

    def make_job(self, filename="Hands of Mercy.pdf"):
        job_id = db.create_job("auth0|alice", filename)
        os.makedirs(pdf_endpoint.job_dir_for(job_id))
        with open(os.path.join(pdf_endpoint.job_dir_for(job_id), pdf_endpoint.SCORE_NAME), "wb") as f:
            f.write(b"%PDF-score")
        return job_id

    def test_happy_path_uploads_score_and_parts(self):
        job_id = self.make_job()
        pdf_endpoint.run_job(job_id)

        job = db.get_job(job_id)
        self.assertEqual((job["status"], job["drive_folder_id"], job["parts_count"]), ("done", "job-folder-id", 3))
        self.assertEqual(self.drive.folders,
                         [("Hands of Mercy", "root-id", {"bpm_kind": "job", "bpm_job_id": job_id})])
        names = [(name, props["bpm_kind"], data) for name, _, props, data in self.drive.files]
        self.assertEqual(names, [
            ("Hands of Mercy.pdf", "score", b"%PDF-score"),
            ("Hands of Mercy - Tuba.pdf", "part", b"tuba"),
            ("Hands of Mercy - French Horn.pdf", "part", b"french horn"),
            ("Hands of Mercy - Unlabelled pages.pdf", "part", b""),
        ])
        self.assertTrue(all(parent == "job-folder-id" for _, parent, _, _ in self.drive.files))
        self.assertFalse(os.path.exists(pdf_endpoint.job_dir_for(job_id)))

    def test_new_root_folder_id_is_saved(self):
        with mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", return_value="new-root"):
            pdf_endpoint.run_job(self.make_job())
        self.assertEqual(db.get_google_account("auth0|alice")["root_folder_id"], "new-root")

    def test_split_failure_sets_error_and_cleans_up(self):
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint, "split_parts", side_effect=RuntimeError("bad pdf")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.run_job(job_id)
        job = db.get_job(job_id)
        self.assertEqual(job["status"], "error")
        self.assertIn("Could not split", job["error"])
        self.assertEqual(self.drive.files, [])
        self.assertFalse(os.path.exists(pdf_endpoint.job_dir_for(job_id)))

    def test_drive_failure_sets_error(self):
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint.drive_client, "upload_file", side_effect=OSError("network down")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.run_job(job_id)
        job = db.get_job(job_id)
        self.assertEqual(job["status"], "error")
        self.assertIn("Google Drive", job["error"])
        self.assertNotIn("network down", job["error"])

    def test_revoked_drive_access_disconnects_account(self):
        job_id = self.make_job()
        revoked = pdf_endpoint.RefreshError("invalid_grant: Token has been expired or revoked.")
        with mock.patch.object(pdf_endpoint.drive_client, "ensure_root_folder", side_effect=revoked), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.run_job(job_id)
        self.assertIn("Connect Drive again", db.get_job(job_id)["error"])
        self.assertIsNone(db.get_google_account("auth0|alice"))

    def test_drive_disconnected_after_upload_sets_error(self):
        job_id = self.make_job()
        with mock.patch.object(pdf_endpoint.google_auth, "get_credentials", return_value=None), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.run_job(job_id)
        self.assertIn("not connected", db.get_job(job_id)["error"])

    def test_worker_keeps_running_after_a_failure(self):
        calls = []

        def flaky_split(pdf_path, parts_dir):
            calls.append(pdf_path)
            if len(calls) == 1:
                raise RuntimeError("bad pdf")
            return self.fake_split(pdf_path, parts_dir)

        first, second = self.make_job(), self.make_job()
        with mock.patch.object(pdf_endpoint, "split_parts", side_effect=flaky_split), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.data_queue.put(first)
            pdf_endpoint.data_queue.put(second)
            pdf_endpoint.start_worker()
            pdf_endpoint.data_queue.join()
        self.assertEqual([db.get_job(first)["status"], db.get_job(second)["status"]], ["error", "done"])

    def test_restart_fails_unfinished_jobs(self):
        queued, done = self.make_job(), self.make_job()
        pdf_endpoint.run_job(done)
        with self.assertLogs(pdf_endpoint.log, "WARNING"):
            pdf_endpoint.recover_jobs()
        self.assertEqual(db.get_job(queued)["status"], "error")
        self.assertIn("restarted", db.get_job(queued)["error"])
        self.assertEqual(db.get_job(done)["status"], "done")
        self.assertFalse(os.path.exists(pdf_endpoint.WORK_DIR))


class JobsEndpointTests(ApiTestCase):
    def test_jobs_need_auth(self):
        for url in ["/jobs", "/jobs/abc"]:
            self.assertEqual(self.client.get(url).status_code, 401, url)

    def test_list_and_get_only_own_jobs(self):
        mine = db.create_job("auth0|alice", "Mine.pdf")
        theirs = db.create_job("auth0|bob", "Theirs.pdf")
        db.update_job(mine, "done", drive_folder_id="folder-1", parts_count=4)

        listed = self.client.get("/jobs", headers=bearer()).get_json()
        self.assertEqual([j["id"] for j in listed], [mine])
        self.assertEqual(listed[0]["drive_folder_url"], "https://drive.google.com/drive/folders/folder-1")
        self.assertEqual(listed[0]["parts_count"], 4)

        self.assertEqual(self.client.get(f"/jobs/{mine}", headers=bearer()).status_code, 200)
        self.assertEqual(self.client.get(f"/jobs/{theirs}", headers=bearer()).status_code, 404)
        self.assertEqual(self.client.get("/jobs/missing", headers=bearer()).status_code, 404)

    def test_newest_job_first(self):
        first = db.create_job("auth0|alice", "First.pdf")
        second = db.create_job("auth0|alice", "Second.pdf")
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

    def done_job(self, filename, sub="auth0|alice"):
        job_id = db.create_job(sub, filename)
        db.update_job(job_id, "done", drive_folder_id=f"folder-{job_id}", parts_count=2)
        return job_id

    def get_files(self, **kw):
        return self.client.get("/files", headers=bearer(**kw))

    def test_files_need_auth(self):
        self.assertEqual(self.client.get("/files").status_code, 401)

    def test_drive_not_connected_is_409(self):
        resp = self.get_files(sub="auth0|bob", email="b@x.com")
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
        running = db.create_job("auth0|alice", "Running.pdf")
        theirs = self.done_job("Theirs.pdf", sub="auth0|bob")
        self.drive_files = [drive_file("r", "Running - Tuba.pdf", running, "part"),
                            drive_file("x", "Theirs - Tuba.pdf", theirs, "part")]
        self.assertEqual(self.get_files().get_json(), [])

    def test_revoked_access_disconnects_and_is_409(self):
        revoked = pdf_endpoint.RefreshError("invalid_grant: Token has been expired or revoked.")
        with mock.patch.object(pdf_endpoint.drive_client, "list_job_files", side_effect=revoked):
            resp = self.get_files()
        self.assertEqual(resp.status_code, 409)
        self.assertIsNone(db.get_google_account("auth0|alice"))

    def test_other_drive_errors_are_502(self):
        with mock.patch.object(pdf_endpoint.drive_client, "list_job_files", side_effect=OSError("down")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            resp = self.get_files()
        self.assertEqual(resp.status_code, 502)
        self.assertIsNotNone(db.get_google_account("auth0|alice"))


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


class ListAndDownloadTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        for user, name in [("alice@example.com", "alice_song.zip"), ("bob@example.com", "bob_song.zip")]:
            d = os.path.join(pdf_endpoint.HOSTED_DIR, pdf_endpoint.user_directory(user))
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"zip")

    def test_list_only_shows_own_files(self):
        resp = self.client.get("/auth_get_list", headers=bearer())
        self.assertEqual(resp.get_json(), ["alice_song.zip"])

    def test_list_empty_for_new_user(self):
        resp = self.client.get("/auth_get_list", headers=bearer(sub="auth0|new", email="new@example.com"))
        self.assertEqual(resp.get_json(), [])

    def test_download_own_file(self):
        resp = self.client.get("/pdf/alice_song.zip", headers=bearer())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data, b"zip")
        resp.close()

    def test_cannot_download_other_users_file(self):
        resp = self.client.get("/pdf/bob_song.zip", headers=bearer())
        self.assertEqual(resp.status_code, 404)

    def test_path_traversal_is_blocked(self):
        resp = self.client.get("/pdf/..%2Fbob_example_com%2Fbob_song.zip", headers=bearer())
        self.assertEqual(resp.status_code, 404)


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

        row = db.get_google_account("auth0|alice")
        self.assertEqual(row["root_folder_id"], "root-folder-id")
        self.assertNotIn("refresh-123", row["refresh_token_enc"])
        self.assertEqual(google_auth.decrypt_token(row["refresh_token_enc"]), "refresh-123")

        status = self.client.get("/google/status", headers=bearer()).get_json()
        self.assertEqual(status, {"connected": True, "google_email": "alice@gmail.com"})
        other = self.client.get("/google/status", headers=bearer(sub="auth0|bob", email="b@x.com")).get_json()
        self.assertFalse(other["connected"])

    def test_get_credentials_for_background_work(self):
        self.connect()
        creds = google_auth.get_credentials("auth0|alice")
        self.assertEqual(creds.refresh_token, "refresh-123")
        self.assertEqual(creds.client_id, "cid")
        self.assertIsNone(google_auth.get_credentials("auth0|nobody"))

    def test_reconnect_without_refresh_token_keeps_old_one(self):
        self.connect()
        FakeFlow.refresh_token = None
        self.assertEqual(self.connect().status_code, 200)
        row = db.get_google_account("auth0|alice")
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
        self.assertIsNone(db.get_google_account("auth0|alice"))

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
        self.assertIsNone(db.get_google_account("auth0|alice"))


class ZipTests(unittest.TestCase):
    def test_zip_paths_are_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "parts")
            os.makedirs(src)
            with open(os.path.join(src, "score_tuba.pdf"), "wb") as f:
                f.write(b"x")
            dest = os.path.join(tmp, "out.zip")
            zip_file.zipdir(src, dest)
            with zipfile.ZipFile(dest) as z:
                self.assertEqual(z.namelist(), ["score_tuba.pdf"])


if __name__ == "__main__":
    unittest.main()

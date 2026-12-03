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


class UploadTests(ApiTestCase):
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

    def test_pdf_is_queued(self):
        resp = self.upload({"file": (io.BytesIO(b"%PDF-1.4"), "My Score.pdf")})
        self.assertEqual(resp.status_code, 202)
        self.assertEqual(resp.get_json()["filename"], "My_Score.zip")
        pdf_path, job_dir, user = pdf_endpoint.data_queue.get_nowait()
        self.assertEqual(user, "alice@example.com")
        self.assertTrue(os.path.isfile(pdf_path))
        self.assertTrue(job_dir.startswith(pdf_endpoint.WORK_DIR))

    def test_same_filename_from_two_users_does_not_collide(self):
        self.upload({"file": (io.BytesIO(b"%PDF-a"), "score.pdf")})
        self.upload({"file": (io.BytesIO(b"%PDF-b"), "score.pdf")}, sub="auth0|bob", email="bob@example.com")
        a = pdf_endpoint.data_queue.get_nowait()
        b = pdf_endpoint.data_queue.get_nowait()
        self.assertNotEqual(a[0], b[0])


class WorkerTests(ApiTestCase):
    def make_job(self):
        os.makedirs(pdf_endpoint.WORK_DIR, exist_ok=True)
        job_dir = tempfile.mkdtemp(dir=pdf_endpoint.WORK_DIR)
        return (os.path.join(job_dir, "score.pdf"), job_dir, "alice@example.com")

    def test_failed_job_does_not_raise_and_cleans_up(self):
        job = self.make_job()
        with mock.patch.object(pdf_endpoint, "process_pdf", side_effect=RuntimeError("bad pdf")), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.run_job(job)
        self.assertFalse(os.path.exists(job[1]))

    def test_worker_keeps_running_after_a_failure(self):
        calls = []

        def fake_process(pdf_path, job_dir, user):
            calls.append(pdf_path)
            if len(calls) == 1:
                raise RuntimeError("bad pdf")

        with mock.patch.object(pdf_endpoint, "process_pdf", side_effect=fake_process), \
                self.assertLogs(pdf_endpoint.log, "ERROR"):
            pdf_endpoint.data_queue.put(self.make_job())
            pdf_endpoint.data_queue.put(self.make_job())
            pdf_endpoint.start_worker()
            pdf_endpoint.data_queue.join()
        self.assertEqual(len(calls), 2)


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

"""Settings for running the API in a container (plan step G1)."""
import importlib
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import google_auth  # noqa: E402
import pdf_endpoint  # noqa: E402


class TokenKeyTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.path = os.path.join(self.dir, "token_enc.key")
        patcher = mock.patch.object(google_auth, "TOKEN_KEY_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_named_key_must_exist(self):
        with mock.patch.dict(os.environ, {"TOKEN_KEY_PATH": self.path}):
            os.environ.pop("TOKEN_ENC_KEY", None)
            with self.assertRaisesRegex(google_auth.GoogleConfigError, "key is missing"):
                google_auth.encrypt_token("refresh-token")
        self.assertFalse(os.path.exists(self.path))

    def test_development_makes_a_key(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("TOKEN_KEY_PATH", None)
            os.environ.pop("TOKEN_ENC_KEY", None)
            token = google_auth.encrypt_token("refresh-token")
            self.assertEqual(google_auth.decrypt_token(token), "refresh-token")
        self.assertTrue(os.path.exists(self.path))


class StartBackgroundTest(unittest.TestCase):
    def test_starts_once(self):
        with mock.patch.object(pdf_endpoint, "_started", False), \
                mock.patch.object(pdf_endpoint, "recover_jobs") as recover, \
                mock.patch.object(pdf_endpoint, "start_worker") as worker, \
                mock.patch.object(pdf_endpoint, "start_cleanup") as cleanup:
            pdf_endpoint.start_background()
            pdf_endpoint.start_background()
        self.assertEqual((recover.call_count, worker.call_count, cleanup.call_count), (1, 1, 1))

    def test_wsgi_serves_the_app_and_starts_the_worker(self):
        sys.modules.pop("wsgi", None)
        with mock.patch.object(pdf_endpoint, "start_background") as start:
            wsgi = importlib.import_module("wsgi")
        start.assert_called_once()
        self.assertIs(wsgi.app, pdf_endpoint.app)

    def test_wsgi_does_not_read_the_development_settings(self):
        sys.modules.pop("wsgi", None)
        with mock.patch.dict(os.environ, clear=True), mock.patch.object(pdf_endpoint, "start_background"):
            importlib.import_module("wsgi")
            self.assertNotIn("BPM_VISION_MODE", os.environ)


if __name__ == "__main__":
    unittest.main()

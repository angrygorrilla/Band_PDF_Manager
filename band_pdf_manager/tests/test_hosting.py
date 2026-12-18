"""Settings for running the API in a container (plan step G1)."""
import importlib
import os
import re
import shutil
import subprocess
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


REPO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")


def docker_includes(path, rules):
    """Whether Docker sends `path` (relative to the repository, with /) into the build, by .dockerignore's
    rules: the last rule that matches the path, or a folder it is in, decides; a rule starting with ! lets it
    in. * and ? stay within one folder, ** crosses folders, as in Docker."""
    def pattern(rule):
        rule = rule.strip("/")
        out = ""
        i = 0
        while i < len(rule):
            if rule.startswith("**", i):
                out += ".*"
                i += 2
            elif rule[i] == "*":
                out += "[^/]*"
                i += 1
            elif rule[i] == "?":
                out += "[^/]"
                i += 1
            else:
                out += re.escape(rule[i])
                i += 1
        return re.compile(out + "$")

    parts = path.split("/")
    candidates = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
    included = True
    for rule in rules:
        keep = rule.startswith("!")
        if pattern(rule.lstrip("!")).match(path) or any(pattern(rule.lstrip("!")).match(c) for c in candidates):
            included = keep
    return included


class ImageContentsTest(unittest.TestCase):
    """The API's image gets only what .dockerignore lets in. A file the API needs but .dockerignore leaves
    out works in every test here and fails only once deployed (instruments.json did: the API would not start)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, ".dockerignore"), encoding="utf-8") as f:
            cls.rules = [line.strip() for line in f if line.strip() and not line.startswith("#")]

    def test_every_file_kept_in_git_in_the_api_folder_gets_in(self):
        try:
            listed = subprocess.run(["git", "ls-files", "band_pdf_manager/src/endpoints"], cwd=REPO,
                                    capture_output=True, text=True, check=True).stdout.split()
        except (OSError, subprocess.CalledProcessError):
            self.skipTest("git is not available")
        files = [f for f in listed if f.count("/") == 3]  # in the folder itself, not in one below it
        self.assertIn("band_pdf_manager/src/endpoints/instruments.json", files)
        left_out = [f for f in files if not docker_includes(f, self.rules)]
        self.assertEqual(left_out, [], "add these to .dockerignore, or the deployed API won't have them")

    def test_secrets_and_local_data_stay_out(self):
        for path in ["band_pdf_manager/src/endpoints/secrets/google_web_client.json",
                     "band_pdf_manager/src/endpoints/secrets/token_enc.key",
                     "band_pdf_manager/src/endpoints/data/band_pdf_manager.sqlite3",
                     "band_pdf_manager/src/endpoints/work/job1/score.pdf",
                     "band_pdf_manager/.env.local",
                     "band_pdf_manager/src/endpoints/__pycache__/splits.cpython-314.pyc"]:
            self.assertFalse(docker_includes(path, self.rules), path)

    def test_what_the_api_needs_gets_in(self):
        for path in ["requirements.txt", "band_pdf_manager/src/endpoints/wsgi.py",
                     "band_pdf_manager/src/endpoints/instruments.json",
                     "band_pdf_manager/vision_recordings/ThreeStarPolka.json"]:
            self.assertTrue(docker_includes(path, self.rules), path)

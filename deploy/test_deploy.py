"""Checks the commands deploy.py would run, without running any (plan step G5).

Run from the repository root: .venv\\Scripts\\python -m unittest discover -s deploy
"""
import contextlib
import io
import os
import sys
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import deploy  # noqa: E402


def plan(*argv):
    with contextlib.redirect_stdout(io.StringIO()):
        runner = deploy.main([*argv, "--dry-run", "--tag", "abc123"])
    return runner.commands


def find(commands, *words):
    return [c for c in commands if all(w in c for w in words)]


def flag(command, name):
    return next(a.split("=", 1)[1] for a in command if a.startswith(name + "="))


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.commands = plan("setup", "--project", "p1")

    def test_everything_is_in_the_project(self):
        for command in self.commands:
            if command[0] == "gcloud" and command[1] != "projects":
                self.assertIn("p1", command[command.index("--project") + 1:], command)

    def test_service_accounts_and_roles(self):
        self.assertEqual(len(find(self.commands, "service-accounts", "create")), 2)
        api = "serviceAccount:bpm-api@p1.iam.gserviceaccount.com"
        roles = {c[c.index("--role") + 1] for c in self.commands if api in c}
        self.assertTrue({"roles/datastore.user", "roles/cloudtasks.enqueuer", "roles/storage.objectAdmin",
                         "roles/iam.serviceAccountTokenCreator", "roles/iam.serviceAccountUser",
                         "roles/secretmanager.secretAccessor"} <= roles)
        token_creator = find(self.commands, "roles/iam.serviceAccountTokenCreator")[0]
        self.assertIn("bpm-api@p1.iam.gserviceaccount.com", token_creator[:5])  # on itself, to sign upload URLs

    def test_bucket_and_indexes(self):
        self.assertTrue(find(self.commands, "buckets", "create", "gs://p1-jobs", "--public-access-prevention"))
        self.assertEqual(len(find(self.commands, "indexes", "composite", "create")), 2)

    def test_secrets_are_never_on_the_command_line(self):
        creates = find(self.commands, "secrets", "create")
        self.assertEqual({c[3] for c in creates}, {"bpm-google-client", "bpm-token-key"})
        for c in creates:
            self.assertIn("--data-file=-", c)

    def test_queue_tries_twice(self):
        queue = find(self.commands, "tasks", "queues", "create")[0]
        self.assertIn("--max-attempts=2", queue)


class DeployTest(unittest.TestCase):
    def setUp(self):
        self.commands = plan("deploy", "--project", "p1")

    def test_image_is_built_and_pushed(self):
        image = "us-east1-docker.pkg.dev/p1/bpm/api:abc123"
        self.assertEqual(find(self.commands, "docker", "build")[0][3], image)
        self.assertTrue(find(self.commands, "docker", "push", image))

    def test_cloud_run_settings(self):
        run = find(self.commands, "run", "deploy")[0]
        self.assertEqual(flag(run, "--service-account"), "bpm-api@p1.iam.gserviceaccount.com")
        self.assertEqual(flag(run, "--timeout"), "1800")
        self.assertEqual(flag(run, "--max-instances"), "2")
        self.assertTrue(flag(run, "--env-vars-file").endswith(".json"))
        self.assertFalse(any("|" in a or "^" in a for a in run), "cmd.exe would split these")
        env = deploy.Config("p1").env_vars()
        self.assertEqual(env["BPM_STORE"], "firestore")
        self.assertEqual(env["BPM_FILES"], "gcs")
        self.assertEqual(env["BPM_BUCKET"], "p1-jobs")
        self.assertEqual(env["BPM_QUEUE"], "cloudtasks")
        self.assertEqual(env["BPM_TASKS_QUEUE"], "projects/p1/locations/us-east1/queues/bpm-tasks")
        self.assertEqual(env["BPM_TASKS_INVOKER"], "bpm-tasks@p1.iam.gserviceaccount.com")
        self.assertEqual(env["BPM_VISION_MODE"], "live")
        self.assertEqual(env["FRONTEND_ORIGINS"], "https://p1.web.app,https://p1.firebaseapp.com")
        secrets = flag(run, "--set-secrets")
        self.assertIn(env["TOKEN_KEY_PATH"] + "=bpm-token-key:latest", secrets)
        self.assertIn(env["GOOGLE_CLIENT_SECRETS"] + "=bpm-google-client:latest", secrets)
        self.assertIn(env["BPM_ALLOWED_USERS_FILE"] + "=bpm-allowed-users:latest", secrets)
        # Cloud Run mounts each secret in its own folder
        folders = [os.path.dirname(env[k]) for k in ("TOKEN_KEY_PATH", "GOOGLE_CLIENT_SECRETS", "BPM_ALLOWED_USERS_FILE")]
        self.assertEqual(len(set(folders)), 3)

    def test_service_url_and_schedule_follow_the_deploy(self):
        order = [" ".join(c[:4]) for c in self.commands]
        self.assertLess(order.index("gcloud run deploy api"), order.index("gcloud run services update"))
        update = find(self.commands, "run", "services", "update")[0]
        self.assertTrue(flag(update, "--update-env-vars").startswith("BPM_SERVICE_URL=https://"))
        job = find(self.commands, "scheduler", "jobs", "create")[0]
        self.assertEqual(flag(job, "--schedule"), "0 * * * *")
        self.assertTrue(flag(job, "--uri").endswith("/internal/cleanup"))
        self.assertEqual(flag(job, "--oidc-service-account-email"), "bpm-tasks@p1.iam.gserviceaccount.com")

    def test_frontend_last(self):
        self.assertEqual(self.commands[-1][:4], ["npx", "--yes", "firebase-tools", "deploy"])
        self.assertIn(["npm", "--prefix", "band_pdf_manager", "run", "build"], self.commands)

    def test_site_only(self):
        commands = plan("site", "--project", "p1")
        self.assertFalse(find(commands, "docker"))
        self.assertFalse(find(commands, "run", "deploy"))
        self.assertEqual(commands[-1][:4], ["npx", "--yes", "firebase-tools", "deploy"])

    def test_test_mode_uses_recordings(self):
        self.assertEqual(deploy.Config("p1", test_mode=True).env_vars()["BPM_VISION_MODE"], "recorded")
        self.assertEqual(deploy.Config("p1").env_vars("https://x")["BPM_SERVICE_URL"], "https://x")

    def test_no_shell_characters_anywhere(self):
        for command in self.commands + plan("setup", "--project", "p1"):
            if command[0] == "gcloud":
                self.assertFalse(any(ch in a for a in command for ch in "|^&<>"), command)


class FakeCloud(deploy.Runner):
    """Records commands like a dry run, but with an allow list secret that may already hold some addresses."""

    def __init__(self, allow_list=None):
        super().__init__(dry_run=False, gcloud="gcloud")
        self.allow_list, self.saved = allow_list, None

    def run(self, args, stdin=None, cwd=None, env=None, capture=False):
        self.commands.append(args)
        if stdin is not None:
            self.saved = stdin.decode()
        if "access" in args:
            return self.allow_list
        return ""

    def exists(self, args):
        return "bpm-allowed-users" in args and self.allow_list is not None


class AllowTest(unittest.TestCase):
    def allow(self, cloud, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out, \
                unittest.mock.patch.object(deploy, "Runner", lambda dry_run: cloud):
            deploy.main(["allow", "--project", "p1", *argv])
        return out.getvalue()

    def test_the_first_address_makes_the_secret_for_the_api_only(self):
        cloud = FakeCloud()
        self.allow(cloud, "--add", "Alice@example.com")
        create = find(cloud.commands, "secrets", "create", "bpm-allowed-users")[0]
        self.assertIn("--data-file=-", create)  # the addresses never go on the command line
        grant = find(cloud.commands, "add-iam-policy-binding", "bpm-allowed-users")[0]
        self.assertIn("serviceAccount:bpm-api@p1.iam.gserviceaccount.com", grant)
        self.assertIn("roles/secretmanager.secretAccessor", grant)
        self.assertEqual([l for l in cloud.saved.splitlines() if not l.startswith("#")], ["Alice@example.com"])
        self.assertFalse(any("Alice@example.com" in a for c in cloud.commands for a in c))

    def test_adding_and_removing_keeps_the_rest(self):
        cloud = FakeCloud("# who may use it\nalice@example.com\nbob@example.com\n")
        self.allow(cloud, "--add", "carol@example.com", "ALICE@example.com", "--remove", "Bob@Example.com")
        self.assertTrue(find(cloud.commands, "secrets", "versions", "add", "bpm-allowed-users"))
        self.assertFalse(find(cloud.commands, "secrets", "create"))
        self.assertEqual([l for l in cloud.saved.splitlines() if not l.startswith("#")],
                         ["alice@example.com", "carol@example.com"])

    def test_showing_the_list_changes_nothing(self):
        cloud = FakeCloud("# who may use it\nalice@example.com\n")
        self.assertEqual(self.allow(cloud).strip(), "alice@example.com")
        self.assertIsNone(cloud.saved)
        self.assertIn("No allow list yet", self.allow(FakeCloud()))

    def test_not_an_address(self):
        with self.assertRaises(SystemExit):
            self.allow(FakeCloud(), "--add", "alice")

    def test_deploy_stops_without_a_list(self):
        cloud = FakeCloud()
        with self.assertRaises(SystemExit) as stopped, \
                unittest.mock.patch.object(deploy, "Runner", lambda dry_run: cloud):
            deploy.main(["deploy", "--project", "p1"])
        self.assertIn("allow --add", str(stopped.exception))
        self.assertFalse(find(cloud.commands, "docker"))


if __name__ == "__main__":
    unittest.main()

"""Checks the commands deploy.py would run, without running any (plan step G5).

Run from the repository root: .venv\\Scripts\\python -m unittest discover -s deploy
"""
import contextlib
import io
import os
import sys
import unittest
from unittest import mock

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


class PickerKeyTest(unittest.TestCase):
    def test_the_key_works_only_from_our_sites_and_only_for_the_picker(self):
        create = find(plan("picker-key", "--project", "p1"), "api-keys", "create")[0]
        self.assertEqual(flag(create, "--api-target"), "service=picker.googleapis.com")
        sites = flag(create, "--allowed-referrers").split(",")
        self.assertIn("https://p1.web.app/*", sites)
        self.assertIn("https://docs.google.com/*", sites)  # the picker's own frame

    def build_env(self, has_key):
        runner = mock.Mock()
        runner.exists.return_value = has_key
        runner.run.side_effect = lambda args, **_: "the-key" if "get-key-string" in args else ""
        with contextlib.redirect_stdout(io.StringIO()) as printed:
            deploy.site(deploy.Config("p1"), runner, "https://api")
        build = next(c for c in runner.run.call_args_list if c.args[0][0] == "npm")
        return build.kwargs["env"], printed.getvalue()

    def test_the_site_is_built_with_the_key_if_there_is_one(self):
        env, printed = self.build_env(True)
        self.assertEqual(env["VITE_GOOGLE_API_KEY"], "the-key")
        self.assertEqual(env["VITE_FIREBASE_PROJECT"], "p1")
        self.assertNotIn("the-key", printed)
        with mock.patch.dict(os.environ):
            os.environ.pop("VITE_GOOGLE_API_KEY", None)
            env, printed = self.build_env(False)
        self.assertNotIn("VITE_GOOGLE_API_KEY", env)
        self.assertIn("picker-key", printed)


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
        # Cloud Run mounts each secret in its own folder
        self.assertNotEqual(os.path.dirname(env["TOKEN_KEY_PATH"]), os.path.dirname(env["GOOGLE_CLIENT_SECRETS"]))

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

    def test_the_admins_come_from_the_environment(self):
        with mock.patch.dict(os.environ, {"BPM_ADMIN_EMAILS": "a@example.com"}):
            self.assertEqual(deploy.Config("p1").env_vars()["BPM_ADMIN_EMAILS"], "a@example.com")
        with mock.patch.dict(os.environ):
            os.environ.pop("BPM_ADMIN_EMAILS", None)
            self.assertEqual(deploy.Config("p1").env_vars()["BPM_ADMIN_EMAILS"], "")

    def test_who_may_log_in_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"BPM_ALLOWED_EMAILS": "a@example.com,b@example.com"}):
            self.assertEqual(deploy.Config("p1").env_vars()["BPM_ALLOWED_EMAILS"], "a@example.com,b@example.com")

    def test_nothing_is_deployed_if_nobody_could_log_in(self):
        for missing in ("VITE_FIREBASE_API_KEY", "BPM_ALLOWED_EMAILS"):
            runner = mock.Mock(dry_run=False)
            settings = {"VITE_FIREBASE_API_KEY": "key", "BPM_ALLOWED_EMAILS": "a@example.com", missing: " "}
            with mock.patch.dict(os.environ, settings), self.assertRaises(SystemExit) as stopped:
                deploy.deploy(deploy.Config("p1"), runner, "abc123")
            self.assertIn(missing, str(stopped.exception))
            runner.run.assert_not_called()

    def test_no_shell_characters_anywhere(self):
        for command in self.commands + plan("setup", "--project", "p1") + plan("setup-ci", "--project", "p1"):
            if command[0] == "gcloud":
                self.assertFalse(any(ch in a for a in command for ch in "|^&<>"), command)


class SetupCiTest(unittest.TestCase):
    def setUp(self):
        self.commands = plan("setup-ci", "--project", "p1")

    def test_deployer_can_do_what_deploy_does(self):
        self.assertTrue(find(self.commands, "service-accounts", "create", "bpm-deployer"))
        deployer = "serviceAccount:bpm-deployer@p1.iam.gserviceaccount.com"
        project_roles = {c[c.index("--role") + 1] for c in find(self.commands, "projects", "add-iam-policy-binding")
                         if deployer in c}
        self.assertEqual(project_roles, set(deploy.DEPLOYER_ROLES))
        acts_as = {c[4] for c in find(self.commands, "service-accounts", "add-iam-policy-binding",
                                      "roles/iam.serviceAccountUser") if deployer in c}
        self.assertEqual(acts_as, {"bpm-api@p1.iam.gserviceaccount.com", "bpm-tasks@p1.iam.gserviceaccount.com"})

    def test_only_this_repository_main_branch_is_trusted(self):
        trust = deploy.provider_trust(deploy.Config("p1"))
        self.assertEqual(trust["--attribute-condition"],
                         "assertion.repository == 'angrygorrilla/Band_PDF_Manager' && "
                         "assertion.ref == 'refs/heads/main'")
        provider = find(self.commands, "providers", "create-oidc")[0]
        self.assertEqual(flag(provider, "--issuer-uri"), "https://token.actions.githubusercontent.com")
        self.assertTrue(flag(provider, "--flags-file").endswith(".json"))
        link = find(self.commands, "roles/iam.workloadIdentityUser")[0]
        self.assertEqual(link[4], "bpm-deployer@p1.iam.gserviceaccount.com")
        self.assertTrue(link[link.index("--member") + 1].startswith("principalSet://iam.googleapis.com/projects/"))
        self.assertTrue(link[link.index("--member") + 1].endswith(
            "/workloadIdentityPools/github/attribute.repository/angrygorrilla/Band_PDF_Manager"))

    def test_nothing_is_deployed(self):
        self.assertFalse(find(self.commands, "run", "deploy"))
        self.assertFalse(find(self.commands, "docker"))


if __name__ == "__main__":
    unittest.main()

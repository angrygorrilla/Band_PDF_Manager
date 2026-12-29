"""Who may use the app: the users and roles tables, starting them off, and the admins' API (auth.py, users.py)."""
import os
import unittest
from unittest import mock

from test_api import ApiTestCase, bearer

import auth
import db

BOSS = {"sub": "google-oauth2|boss", "email": "Boss@example.com"}


class UsersTestCase(ApiTestCase):
    ALLOWED, ADMINS = "Alice@example.com, bob@example.com", "boss@example.com"

    def setUp(self):
        super().setUp()
        self.restart(self.ALLOWED, self.ADMINS)

    def restart(self, allowed, admins):
        """As a new process would start, with these two lists in its settings."""
        for patcher in (mock.patch.dict(os.environ, {"BPM_ALLOWED_EMAILS": allowed, "BPM_ADMIN_EMAILS": admins}),
                        mock.patch.object(auth, "_access_ready", False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def call(self, method, path, body=None, **who):
        resp = getattr(self.client, method)(path, json=body, headers=bearer(**(who or BOSS)))
        return resp.status_code, resp.get_json()

    def status(self, email):
        return self.call("get", "/jobs", email=email)[0]

    def roles(self):
        return {u["email"]: u["role"] for u in self.call("get", "/users")[1]["users"]}


class StartingOffTests(UsersTestCase):
    def test_the_lists_in_the_settings_become_the_first_users(self):
        self.assertEqual(self.status("alice@Example.com"), 200)
        code, body = self.call("get", "/jobs", email="eve@example.com")
        self.assertEqual((code, body["code"]), (403, "not_invited"))
        self.assertIn("eve@example.com", body["description"])
        self.assertEqual(self.status("example.com"), 403)
        self.assertEqual(self.roles(),
                         {"alice@example.com": "user", "bob@example.com": "user", "boss@example.com": "admin"})

    def test_afterwards_the_table_is_what_counts(self):
        bob = db.user_id("bob@example.com")
        self.assertEqual(self.call("delete", f"/users/{bob}")[0], 200)
        self.restart("alice@example.com, bob@example.com, eve@example.com", "boss@example.com, eve@example.com")
        self.assertEqual(self.status("bob@example.com"), 403)
        self.assertEqual(self.status("eve@example.com"), 403)
        self.restart("", "")
        self.assertEqual(self.status("alice@example.com"), 200)

    def test_an_admin_is_restored_if_none_is_left(self):
        self.assertEqual(self.status("alice@example.com"), 200)
        db.delete_user(db.user_id("boss@example.com"))
        db.delete_user(db.user_id("bob@example.com"))
        self.restart(self.ALLOWED, "alice@example.com")
        self.assertEqual(self.call("get", "/me", email="alice@example.com")[1]["role"], "admin")
        self.assertEqual(self.status("bob@example.com"), 403)  # but nobody else comes back

    def test_nobody_gets_in_without_a_list(self):
        self.restart("", "")
        self.assertEqual(self.status("alice@example.com"), 403)

    def test_a_star_lets_in_any_google_account_as_a_user(self):
        self.restart("*", "boss@example.com")
        self.assertEqual(self.call("get", "/me", email="eve@example.com")[1],
                         {"email": "eve@example.com", "role": "user", "permissions": ["use_app"]})
        self.assertEqual(self.roles(), {"boss@example.com": "admin"})


class PermissionTests(UsersTestCase):
    def test_me_says_what_the_caller_may_do(self):
        self.assertEqual(self.call("get", "/me")[1], {
            "email": "Boss@example.com", "role": "admin",
            "permissions": ["manage_users", "triage_reports", "use_app"]})
        self.assertEqual(self.call("get", "/me", email="alice@example.com")[1]["permissions"], ["use_app"])

    def test_only_admins_manage_users(self):
        bob = db.user_id("bob@example.com")
        for method, path, body in (("get", "/users", None), ("post", "/users", {"email": "e@example.com", "role": "admin"}),
                                   ("patch", f"/users/{bob}", {"role": "admin"}), ("delete", f"/users/{bob}", None)):
            code, answer = self.call(method, path, body, email="alice@example.com")
            self.assertEqual((code, answer["code"]), (403, "forbidden"), path)
            self.assertEqual(getattr(self.client, method)(path, json=body).status_code, 401)
        self.assertEqual(self.roles()["bob@example.com"], "user")


class ManagingTests(UsersTestCase):
    def test_someone_added_can_log_in(self):
        self.assertEqual(self.status("new@example.com"), 403)
        code, user = self.call("post", "/users", {"email": " New@Example.com ", "role": "user"})
        self.assertEqual((code, user["email"], user["role"], user["added_by"], user["is_you"]),
                         (201, "new@example.com", "user", "Boss@example.com", False))
        self.assertEqual(self.status("new@example.com"), 200)

    def test_bad_additions_are_refused(self):
        for body, wanted in (({"email": "nope", "role": "user"}, (400, "bad_email")),
                             ({"email": "a@example.com, b@example.com", "role": "user"}, (400, "bad_email")),
                             ({"role": "user"}, (400, "bad_email")), ([], (400, "bad_email")),
                             ({"email": "a@example.com", "role": "owner"}, (400, "bad_role")),
                             ({"email": "a@example.com"}, (400, "bad_role")),
                             ({"email": "ALICE@example.com", "role": "admin"}, (409, "already_added"))):
            code, answer = self.call("post", "/users", body)
            self.assertEqual((code, answer["code"]), wanted, body)
        self.assertEqual(self.roles()["alice@example.com"], "user")

    def test_a_role_counts_from_the_next_request(self):
        alice = db.user_id("alice@example.com")
        self.assertEqual(self.call("get", "/reports", email="alice@example.com")[0], 403)
        code, user = self.call("patch", f"/users/{alice}", {"role": "admin"})
        self.assertEqual((code, user["role"]), (200, "admin"))
        self.assertEqual(self.call("get", "/reports", email="alice@example.com")[0], 200)
        self.assertEqual(self.call("patch", f"/users/{alice}", {"role": "owner"})[1]["code"], "bad_role")
        self.assertEqual(self.call("delete", f"/users/{alice}")[0], 200)
        self.assertEqual(self.status("alice@example.com"), 403)
        self.assertEqual(self.call("delete", f"/users/{alice}")[0], 404)
        self.assertEqual(self.call("patch", f"/users/{alice}", {"role": "user"})[0], 404)

    def test_admins_cannot_lock_themselves_out(self):
        me = next(u for u in self.call("get", "/users")[1]["users"] if u["is_you"])
        for answer in (self.call("patch", f"/users/{me['id']}", {"role": "user"}), self.call("delete", f"/users/{me['id']}")):
            self.assertEqual((answer[0], answer[1]["code"]), (409, "own_account"))
        self.assertEqual(self.roles()["boss@example.com"], "admin")


if __name__ == "__main__":
    unittest.main()

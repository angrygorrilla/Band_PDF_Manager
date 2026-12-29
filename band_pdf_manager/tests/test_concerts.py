"""Sections and concerts: the plan, the worker, what happens when Drive was changed by hand, and the API."""
import itertools
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from googleapiclient.errors import HttpError  # noqa: E402

import test_api as api_tests  # noqa: E402  (as a module, so its tests are not collected twice)
from test_api import bearer  # noqa: E402

import concerts  # noqa: E402
import db  # noqa: E402
import drive_client  # noqa: E402
import google_auth  # noqa: E402
import pdf_endpoint  # noqa: E402


def http_error(status, reason):
    body = '{"error": {"code": %d, "message": "no", "errors": [{"reason": "%s"}]}}' % (status, reason)
    resp = SimpleNamespace(status=status, reason="no", get=lambda *_: "application/json")
    return HttpError(resp, body.encode())


class Call:
    def __init__(self, run):
        self.run = run

    def execute(self, num_retries=0):
        return self.run()


class FakeDriveService:
    """Enough of Drive v3 for drive_client: files in folders, trash, copies and permissions, kept in memory."""

    def __init__(self):
        self.items, self.ids = {}, itertools.count(1)
        self.emails = []  # (address, folder name, message) of every notification Google would send
        self.writes = []
        self.refuse_share, self.refuse_copy = {}, {}

    def files(self):
        return SimpleNamespace(list=self._list, create=self._create, copy=self._copy, update=self._update, get=self._get)

    def permissions(self):
        return SimpleNamespace(create=self._share, delete=self._unshare)

    def in_trash(self, item):
        return item["trashed"] or any(p in self.items and self.in_trash(self.items[p]) for p in item["parents"])

    def add(self, body):
        file_id = f"d{next(self.ids)}"
        self.items[file_id] = {"id": file_id, "trashed": False, "webViewLink": f"https://drive/{file_id}",
                               "permissions": [{"id": "owner", "emailAddress": "alice@gmail.com", "role": "owner"}],
                               "parents": [], "appProperties": {}, **body}
        return file_id

    def _list(self, q, **_):
        tags = re.findall(r"key='(\w+)' and value='(\w+)'", q)
        return Call(lambda: {"files": [dict(i) for i in self.items.values() if not self.in_trash(i)
                                       and any(i["appProperties"].get(k) == v for k, v in tags)]})

    def _get(self, fileId, **_):
        return Call(lambda: {"id": fileId, "trashed": self.in_trash(self.items[fileId])})

    def _create(self, body, **_):
        def run():
            self.writes.append(("create", body["name"]))
            return {"id": self.add(body)}
        return Call(run)

    def _copy(self, fileId, body, **_):
        def run():
            if body["name"] in self.refuse_copy:
                raise http_error(403, self.refuse_copy[body["name"]])
            self.writes.append(("copy", body["name"]))
            return {"id": self.add(body)}
        return Call(run)

    def _update(self, fileId, body, **_):
        def run():
            self.writes.append(("update", self.items[fileId]["name"], body))
            self.items[fileId].update(body)
            return {"id": fileId}
        return Call(run)

    def _share(self, fileId, body, sendNotificationEmail, emailMessage=None, **_):
        def run():
            email = body["emailAddress"]
            if email in self.refuse_share:
                raise http_error(400, self.refuse_share[email])
            item = self.items[fileId]
            pid = f"p-{email}"
            item["permissions"] = [*item["permissions"], {"id": pid, "emailAddress": email, "role": body["role"]}]
            self.writes.append(("share", item["name"], email))
            if sendNotificationEmail:
                self.emails.append((email, item["name"], emailMessage))
            return {"id": pid}
        return Call(run)

    def _unshare(self, fileId, permissionId):
        def run():
            item = self.items[fileId]
            item["permissions"] = [p for p in item["permissions"] if p["id"] != permissionId]
            self.writes.append(("unshare", item["name"], permissionId))
        return Call(run)

    # for the tests

    def named(self, name):
        found = [i for i in self.items.values() if i["name"] == name and not self.in_trash(i)
                 and i["appProperties"].get("bpm_kind") not in ("score", "part")]
        return found[0] if len(found) == 1 else None

    def tree(self):
        """{folder name: [names in it]} of everything made for concerts, not in the trash."""
        return {f["name"]: sorted(i["name"] for i in self.items.values() if f["id"] in i["parents"] and not self.in_trash(i))
                for f in self.items.values() if f["appProperties"].get("bpm_kind") in ("concert", "concert_section")
                and not self.in_trash(f)}

    def readers(self, name):
        return sorted(p["emailAddress"] for p in self.named(name)["permissions"] if p["role"] == "reader")


class ConcertTestCase(api_tests.ApiTestCase):
    def setUp(self):
        super().setUp()
        api_tests.connect_drive()
        self.drive = FakeDriveService()
        for p in [mock.patch.object(google_auth, "get_credentials",
                                    side_effect=lambda sub: "creds" if db.get_google_account(sub) else None),
                  mock.patch.object(drive_client, "ensure_root_folder", return_value="root-id"),
                  mock.patch.object(drive_client, "build_service", return_value=self.drive)]:
            p.start()
            self.addCleanup(p.stop)
        self.sleigh = self.score("Sleigh Ride", "Trumpet 1", "Trumpet 2", "Horn in E♭", "Flute")
        self.carol = self.score("Carol", "Trumpet", "Tuba")

    def score(self, title, *parts, sub="google-oauth2|alice"):
        job_id = db.create_job(sub, f"{title}.pdf")
        db.update_job(job_id, "done", drive_folder_id=f"folder-{title}")
        self.drive.add({"name": f"{title}.pdf", "appProperties": {"bpm_kind": "score", "bpm_job_id": job_id}})
        for part in parts:
            self.drive.add({"name": f"{title} - {part}.pdf", "appProperties": {
                "bpm_kind": "part", "bpm_job_id": job_id, "bpm_instrument": part}})
        return job_id

    def call(self, method, path, body=None, status=200, **kw):
        resp = getattr(self.client, method)(path, json=body, headers=bearer(**kw))
        self.assertEqual(resp.status_code, status, resp.get_json())
        return resp.get_json()

    def section(self, name="Trumpets", instruments=("Trumpet",), emails="ann@x.org, bob@x.org"):
        return self.call("post", "/sections", {"name": name, "instruments": list(instruments), "emails": emails}, 201)["id"]

    def concert(self, *scores, name="Christmas 2026"):
        return self.call("post", "/concerts", {"name": name, "score_ids": list(scores)}, 201)["id"]

    def work(self):
        """Run what the API queued."""
        pdf_endpoint.run_task(*pdf_endpoint.data_queue.get_nowait())

    def sync(self, concert_id, **body):
        self.assertTrue(self.call("post", f"/concerts/{concert_id}/sync", body, 202)["busy"])
        self.work()
        concert = db.get_concert(concert_id)
        self.assertEqual((concert["status"], concert["error"]), ("done", None))
        return concert

    def plan(self, concert_id):
        return self.call("get", f"/concerts/{concert_id}")["plan"]

    def left_to_do(self, concert_id):
        plan = self.plan(concert_id)
        return [x for s in plan["sections"] for x in s["to_copy"] + s["to_remove"] + s["to_unshare"]
                + [p["email"] for p in s["people"] if not p["has_access"] and not s["empty"]]] + plan["remove_folders"]


class SyncTests(ConcertTestCase):
    def test_parts_are_copied_to_a_folder_per_section_and_shared(self):
        self.section()
        self.section("Low Brass", ["Tuba"], "")
        concert_id = self.concert(self.sleigh, self.carol)
        plan = self.plan(concert_id)
        self.assertEqual(plan["unassigned"], ["Flute", "Horn"])
        self.assertEqual(self.drive.writes, [])  # looking changes nothing
        self.sync(concert_id, notify=True, message=" See you there ")
        self.assertEqual(self.drive.tree(), {
            "Christmas 2026": ["Low Brass Christmas 2026", "Trumpets Christmas 2026"],
            "Trumpets Christmas 2026": ["Carol - Trumpet.pdf", "Sleigh Ride - Trumpet 1.pdf", "Sleigh Ride - Trumpet 2.pdf"],
            "Low Brass Christmas 2026": ["Carol - Tuba.pdf"]})
        self.assertEqual(self.drive.named("Christmas 2026")["parents"], ["root-id"])
        self.assertEqual(self.drive.readers("Trumpets Christmas 2026"), ["ann@x.org", "bob@x.org"])
        self.assertEqual(self.drive.readers("Christmas 2026"), [])
        self.assertEqual(self.drive.emails, [(e, "Trumpets Christmas 2026", "See you there")
                                             for e in ("ann@x.org", "bob@x.org")])
        # the copies are not mistaken for the score's own parts
        scores = {s["title"]: len(s["parts"]) for s in self.call("get", "/files")}
        self.assertEqual(scores, {"Sleigh Ride": 4, "Carol": 2})

    def test_updating_again_does_nothing_new(self):
        self.section()
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id, notify=True)
        self.assertEqual(self.left_to_do(concert_id), [])
        self.drive.writes.clear()
        self.sync(concert_id, notify=True)
        self.assertEqual(self.drive.writes, [])
        self.assertEqual(len(self.drive.emails), 2)

    def test_without_notify_nobody_is_emailed(self):
        self.section()
        self.sync(self.concert(self.sleigh))
        self.assertEqual(self.drive.emails, [])
        self.assertEqual(len(self.drive.readers("Trumpets Christmas 2026")), 2)

    def test_changes_to_scores_people_and_names_follow(self):
        section_id = self.section()
        concert_id = self.concert(self.sleigh, self.carol)
        self.sync(concert_id)
        self.call("put", f"/concerts/{concert_id}", {"score_ids": [self.carol], "name": "Winter"})
        self.call("put", f"/sections/{section_id}", {"name": "Trumpets", "instruments": ["Trumpet"],
                                                     "emails": ["bob@x.org", "cat@x.org"]})
        self.assertTrue(self.plan(concert_id)["rename"])
        self.sync(concert_id, notify=True)
        self.assertEqual(self.drive.tree(), {"Winter": ["Trumpets Winter"], "Trumpets Winter": ["Carol - Trumpet.pdf"]})
        self.assertEqual(self.drive.readers("Trumpets Winter"), ["bob@x.org", "cat@x.org"])
        self.assertEqual([e for e, *_ in self.drive.emails], ["cat@x.org"])  # only the new person

    def test_a_section_deleted_or_switched_off_loses_its_folder(self):
        trumpets, brass = self.section(), self.section("Low Brass", ["Tuba"], "tia@x.org")
        concert_id = self.concert(self.sleigh, self.carol)
        self.sync(concert_id)
        folder = self.drive.named("Trumpets Christmas 2026")
        self.call("delete", f"/sections/{trumpets}")
        self.call("put", f"/concerts/{concert_id}", {"skip_sections": [brass]})
        self.assertEqual(sorted(self.plan(concert_id)["remove_folders"]), ["Low Brass", "Trumpets Christmas 2026"])
        self.sync(concert_id)
        self.assertEqual(self.drive.tree(), {"Christmas 2026": []})
        self.assertEqual([p["role"] for p in folder["permissions"]], ["owner"])  # access ends, not just the trash

    def test_names_for_one_instrument_and_the_full_score(self):
        self.section("Horns", ["French Horn"], "")
        self.section("Conductor", ["full score"], "")
        self.sync(self.concert(self.sleigh))
        tree = self.drive.tree()
        self.assertEqual(tree["Horns Christmas 2026"], ["Sleigh Ride - Horn in E♭.pdf"])
        self.assertEqual(tree["Conductor Christmas 2026"], ["Sleigh Ride.pdf"])

    def test_one_bad_address_or_file_does_not_stop_the_rest(self):
        self.section()
        self.drive.refuse_share = {"ann@x.org": "invalidSharingRequest"}
        self.drive.refuse_copy = {"Sleigh Ride - Trumpet 1.pdf": "cannotCopyFile"}
        concert_id = self.concert(self.sleigh)
        concert = self.sync(concert_id)
        self.assertEqual(len(concert["problems"]), 2)
        self.assertIn("ann@x.org", concert["problems"][1])
        self.assertIn("Google account", concert["problems"][1])
        self.assertEqual(self.drive.readers("Trumpets Christmas 2026"), ["bob@x.org"])
        self.assertEqual(sorted(self.left_to_do(concert_id)), ["Sleigh Ride - Trumpet 1.pdf", "ann@x.org"])

    def test_a_full_drive_stops_the_update_and_keeps_the_record(self):
        self.section()
        self.drive.refuse_copy = {"Sleigh Ride - Trumpet 2.pdf": "storageQuotaExceeded"}
        concert_id = self.concert(self.sleigh)
        self.call("post", f"/concerts/{concert_id}/sync", {}, 202)
        self.work()
        concert = db.get_concert(concert_id)
        self.assertEqual(concert["status"], "error")
        self.assertIn("full", concert["error"])
        self.drive.refuse_copy = {}
        self.drive.writes.clear()
        self.sync(concert_id)
        self.assertEqual([w[1] for w in self.drive.writes if w[0] in ("copy", "create")], ["Sleigh Ride - Trumpet 2.pdf"])

    def test_a_run_cut_short_is_taken_up_from_drive(self):
        self.section()
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        db.update_concert(concert_id, db.IDLE_CONCERT, made={}, status="error")  # as if nothing had been recorded
        self.drive.writes.clear()
        self.sync(concert_id)
        self.assertEqual(self.drive.writes, [])

    def test_people_the_librarian_added_by_hand_are_left_alone(self):
        section_id = self.section(emails="ann@x.org")
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        self.drive.named("Trumpets Christmas 2026")["permissions"].append(
            {"id": "hand", "emailAddress": "Dan@x.org", "role": "writer"})
        self.call("put", f"/sections/{section_id}", {"name": "Trumpets", "instruments": ["Trumpet"], "emails": "dan@x.org"})
        self.sync(concert_id)
        self.assertEqual([p["id"] for p in self.drive.named("Trumpets Christmas 2026")["permissions"]], ["owner", "hand"])

    def test_a_copy_stays_when_only_its_original_is_deleted(self):
        self.section()
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        for item in self.drive.items.values():
            if item["appProperties"].get("bpm_kind") in ("score", "part") and item["appProperties"]["bpm_job_id"] == self.sleigh:
                item["trashed"] = True
        plan = self.plan(concert_id)
        self.assertEqual((plan["scores"][0]["in_drive"], plan["missing"]), (False, []))
        self.assertEqual(self.left_to_do(concert_id), [])


class PlayerPartTests(ConcertTestCase):
    """People who get only the part they play."""

    def trumpets(self, players, emails="ann@x.org, bob@x.org, cat@x.org", status=201, **extra):
        return self.call("post", "/sections", {"name": "Trumpets", "instruments": ["Trumpet"], "emails": emails,
                                               "players": players, **extra}, status)

    def test_a_player_gets_a_folder_with_only_their_part(self):
        section = self.trumpets({"ann@x.org": ["trumpet 1"], "bob@x.org": ["Trumpet 2"]})
        self.assertEqual(section["players"], {"ann@x.org": ["Trumpet 1"], "bob@x.org": ["Trumpet 2"]})
        concert_id = self.concert(self.sleigh, self.carol)
        self.sync(concert_id, notify=True)
        tree = self.drive.tree()
        # Carol has one trumpet part, so everyone plays it
        self.assertEqual(tree["Trumpet 1 Christmas 2026"], ["Carol - Trumpet.pdf", "Sleigh Ride - Trumpet 1.pdf"])
        self.assertEqual(tree["Trumpet 2 Christmas 2026"], ["Carol - Trumpet.pdf", "Sleigh Ride - Trumpet 2.pdf"])
        self.assertEqual(len(tree["Trumpets Christmas 2026"]), 3)
        self.assertEqual(self.drive.readers("Trumpets Christmas 2026"), ["cat@x.org"])
        self.assertEqual(self.drive.readers("Trumpet 1 Christmas 2026"), ["ann@x.org"])
        self.assertEqual(len(self.drive.emails), 3)
        self.assertEqual(self.left_to_do(concert_id), [])

    def test_changing_a_player_moves_their_access(self):
        section = self.trumpets({})
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        body = {k: section[k] for k in ("name", "instruments", "emails")}
        self.call("put", f"/sections/{section['id']}", {**body, "players": {"ann@x.org": ["Trumpet 1"]}})
        self.sync(concert_id)
        self.assertEqual(self.drive.readers("Trumpets Christmas 2026"), ["bob@x.org", "cat@x.org"])
        self.assertEqual(self.drive.readers("Trumpet 1 Christmas 2026"), ["ann@x.org"])
        self.call("put", f"/sections/{section['id']}", {**body, "players": {"ann@x.org": ["Trumpet 2"]}})
        old = self.drive.named("Trumpet 1 Christmas 2026")
        self.sync(concert_id)
        self.assertIsNone(self.drive.named("Trumpet 1 Christmas 2026"))
        self.assertEqual([p["role"] for p in old["permissions"]], ["owner"])
        self.assertEqual(self.drive.readers("Trumpet 2 Christmas 2026"), ["ann@x.org"])

    def test_the_librarian_is_told_when_a_score_lacks_the_part(self):
        self.trumpets({"ann@x.org": ["Trumpet 3"]})
        chair = self.plan(self.concert(self.sleigh, self.carol))["sections"][1]
        self.assertEqual((chair["name"], chair["no_part"], chair["to_copy"]), ("Trumpet 3", ["Sleigh Ride"], ["Carol - Trumpet.pdf"]))

    def test_a_chair_deleted_in_drive_can_be_dropped_and_its_section_switched_off(self):
        section = self.trumpets({"ann@x.org": ["Trumpet 1"]})
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        self.drive.named("Trumpet 1 Christmas 2026")["trashed"] = True
        [missing] = self.plan(concert_id)["missing"]
        self.call("post", f"/concerts/{concert_id}/resolve", {"choices": {missing["key"]: "drop"}})
        self.assertEqual(self.call("get", "/concerts")[0]["skip_sections"], [section["chairs"][0]["id"]])
        self.assertEqual(self.left_to_do(concert_id), [])
        self.call("put", f"/concerts/{concert_id}", {"skip_sections": [section["id"]]})
        self.assertEqual(self.plan(concert_id)["sections"], [])  # its chairs go with it

    def test_a_run_cut_short_and_a_restored_concert_keep_chairs(self):
        self.trumpets({"ann@x.org": ["Trumpet 1"]})
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        self.call("delete", f"/concerts/{concert_id}?drive=keep")
        self.call("post", f"/concert-folders/{concert_id}", {}, 201)
        self.assertEqual(self.left_to_do(concert_id), [])
        self.drive.writes.clear()
        self.sync(concert_id)
        self.assertEqual(self.drive.writes, [])

    def test_players_are_checked(self):
        self.assertEqual(self.trumpets({"ann@x.org": ["Tuba"]}, status=400)["code"], "bad_part")
        self.assertEqual(self.trumpets({"ann@x.org": [f"Trumpet {n}" for n in range(1, 12)]}, status=400)["code"], "too_many_parts")
        section = self.trumpets({"gone@x.org": ["Trumpet 1"], "ANN@x.org": ["trumpet 1", "Trumpet 1", " "], "bob@x.org": []})
        self.assertEqual(section["players"], {"ann@x.org": ["Trumpet 1"]})

    def test_which_part_is_whose(self):
        for chair, part, expected in [
            ("Trumpet 1", "Trumpet 1", True), ("Trumpet 1", "Trumpet 2", False), ("Trumpet 1", "Trumpet", True),
            ("Trumpet", "Trumpet 2", True), ("Trombone 2", "Trombone 1 & 2", True), ("Trombone 3", "Trombone 1 & 2", False),
            ("Clarinet Solo", "Clarinet solo", True), ("Clarinet Solo", "Clarinet 1", False),
            ("Trumpet 1", "Trumpet 11", False), ("Euphonium T.C.", "Euphonium B.C.", False),
            ("Euphonium T.C.", "Euphonium", True), ("Horn in F 1", "Horn 1", True), ("Horn in F 1", "Horn in E♭ 1", False)]:
            self.assertEqual(concerts.plays(chair, part), expected, (chair, part))
        self.assertEqual([concerts.tidy_part(p) for p in ("trumpet 2", "french horn in f 1", "euphonium t.c.", "FULL score", "Kazoo 1")],
                         ["Trumpet 2", "Horn in F 1", "Euphonium T.C.", "Full score", "Kazoo 1"])

    def test_a_section_made_before_players_existed(self):
        import sqlite3
        if db.STORE != "sqlite":
            self.skipTest("SQLite only")
        self.section()
        conn = sqlite3.connect(db.DB_PATH)
        conn.execute("ALTER TABLE sections DROP COLUMN players")
        conn.commit()
        conn.close()
        self.assertEqual(self.call("get", "/sections")[0]["players"], {})


class MissingInDriveTests(ConcertTestCase):
    def setUp(self):
        super().setUp()
        self.section()
        self.section("Low Brass", ["Tuba"], "tia@x.org")
        self.concert_id = self.concert(self.sleigh, self.carol)
        self.sync(self.concert_id)

    def lose(self, *names):
        for name in names:
            self.drive.named(name)["trashed"] = True

    def resolve(self, choice, status=200):
        missing = self.plan(self.concert_id)["missing"]
        return self.call("post", f"/concerts/{self.concert_id}/resolve", {"choices": {m["key"]: choice for m in missing}},
                         status)

    def test_nothing_is_updated_until_the_librarian_answers(self):
        self.lose("Trumpets Christmas 2026")
        self.assertEqual([(m["kind"], m["name"]) for m in self.plan(self.concert_id)["missing"]],
                         [("section", "Trumpets Christmas 2026")])
        body = self.call("post", f"/concerts/{self.concert_id}/sync", {}, 409)
        self.assertEqual(body["code"], "missing_in_drive")
        body = self.call("post", f"/concerts/{self.concert_id}/resolve", {"choices": {}}, 400)
        self.assertEqual(body["code"], "choices_needed")
        self.assertTrue(pdf_endpoint.data_queue.empty())

    def test_every_missing_section_is_asked_about(self):
        self.lose("Trumpets Christmas 2026", "Low Brass Christmas 2026")
        self.assertEqual(len(self.plan(self.concert_id)["missing"]), 2)

    def test_recreate_a_section(self):
        before = self.drive.tree()
        self.lose("Trumpets Christmas 2026")
        self.resolve("recreate")
        self.sync(self.concert_id)
        self.assertEqual(self.drive.tree(), before)
        self.assertEqual(self.drive.readers("Trumpets Christmas 2026"), ["ann@x.org", "bob@x.org"])

    def test_drop_a_section(self):
        self.lose("Trumpets Christmas 2026")
        self.resolve("drop")
        self.sync(self.concert_id)
        self.assertEqual(self.drive.tree()["Christmas 2026"], ["Low Brass Christmas 2026"])
        self.assertEqual(len(self.call("get", "/sections")), 2)  # the section itself is kept, for other concerts

    def test_drop_then_put_back_a_file(self):
        self.lose("Carol - Trumpet.pdf")
        self.assertEqual([m["kind"] for m in self.plan(self.concert_id)["missing"]], ["file"])
        self.assertEqual(self.resolve("drop")["dropped_count"], 1)
        self.assertEqual(self.left_to_do(self.concert_id), [])
        self.call("put", f"/concerts/{self.concert_id}", {"put_back": True})
        self.assertEqual(self.left_to_do(self.concert_id), ["Carol - Trumpet.pdf"])

    def test_recreate_the_whole_concert(self):
        before = self.drive.tree()
        self.lose("Christmas 2026")
        self.assertEqual([m["kind"] for m in self.plan(self.concert_id)["missing"]], ["concert"])  # one question
        self.resolve("recreate")
        self.sync(self.concert_id)
        self.assertEqual(self.drive.tree(), before)

    def test_drop_the_whole_concert(self):
        self.lose("Christmas 2026")
        self.assertEqual(self.resolve("drop"), {"deleted": True})
        self.assertIsNone(db.get_concert(self.concert_id))


class CleanUpTests(ConcertTestCase):
    def setUp(self):
        super().setUp()
        self.section()
        self.concert_id = self.concert(self.sleigh)
        self.sync(self.concert_id)
        self.folder = self.drive.named("Trumpets Christmas 2026")

    def test_clean_trashes_the_folders_and_keeps_the_concert(self):
        self.call("post", f"/concerts/{self.concert_id}/clean", {}, 202)
        self.work()
        self.assertEqual(self.drive.tree(), {})
        self.assertEqual([p["role"] for p in self.folder["permissions"]], ["owner"])
        concert = db.get_concert(self.concert_id)
        self.assertEqual((concert["status"], concert["made"], concert["score_ids"]), ("draft", {}, [self.sleigh]))
        self.assertEqual(len(self.call("get", "/files")), 2)  # the scores are untouched

    def test_delete_with_its_folders(self):
        self.call("delete", f"/concerts/{self.concert_id}?drive=trash", status=202)
        self.work()
        self.assertIsNone(db.get_concert(self.concert_id))
        self.assertEqual(self.drive.tree(), {})
        self.assertEqual([p["role"] for p in self.folder["permissions"]], ["owner"])

    def test_delete_needs_a_choice(self):
        self.assertEqual(self.call("delete", f"/concerts/{self.concert_id}", status=400)["code"], "choice_needed")

    def test_delete_keeping_drive_then_bring_it_back(self):
        self.call("delete", f"/concerts/{self.concert_id}?drive=keep")
        self.assertEqual(len(self.drive.tree()), 2)
        [found] = self.call("get", "/concert-folders")
        self.assertEqual((found["id"], found["name"]), (self.concert_id, "Christmas 2026"))
        back = self.call("post", f"/concert-folders/{self.concert_id}", {}, 201)
        self.assertEqual((back["name"], back["score_ids"]), ("Christmas 2026", [self.sleigh]))
        self.assertEqual(self.left_to_do(self.concert_id), [])
        self.assertEqual(set(db.get_concert(self.concert_id)["made"]["sections"].popitem()[1]["shared"]),
                         {"ann@x.org", "bob@x.org"})
        self.assertEqual(self.call("get", "/concert-folders"), [])

    def test_trash_a_leftover(self):
        self.call("delete", f"/concerts/{self.concert_id}?drive=keep")
        self.call("post", f"/concert-folders/{self.concert_id}", {"trash": True}, 202)
        self.work()
        self.assertEqual(self.drive.tree(), {})
        self.assertEqual(self.call("get", "/concerts"), [])

    def test_a_concert_that_exists_is_not_a_leftover(self):
        self.assertEqual(self.call("get", "/concert-folders"), [])
        self.call("post", f"/concert-folders/{self.concert_id}", {"trash": True}, 404)

    def test_a_concert_never_put_in_drive_is_deleted_at_once(self):
        concert_id = self.concert(name="Spring")
        self.assertEqual(self.call("delete", f"/concerts/{concert_id}?drive=trash"), {"deleted": True})


class ConcertApiTests(ConcertTestCase):
    def test_needs_login(self):
        for method, url in [("get", "/sections"), ("post", "/sections"), ("put", "/sections/x"), ("delete", "/sections/x"),
                            ("get", "/concerts"), ("post", "/concerts"), ("get", "/concerts/x"), ("put", "/concerts/x"),
                            ("delete", "/concerts/x"), ("post", "/concerts/x/sync"), ("post", "/concerts/x/resolve"),
                            ("post", "/concerts/x/clean"), ("get", "/concert-folders"), ("post", "/concert-folders/x")]:
            self.assertEqual(getattr(self.client, method)(url).status_code, 401, url)

    def test_other_users_cannot_see_or_change_anything(self):
        section_id, concert_id = self.section(), self.concert(self.sleigh)
        bob = {"sub": "google-oauth2|bob", "email": "bob@example.com"}
        api_tests.connect_drive("google-oauth2|bob")
        self.assertEqual(self.call("get", "/sections", **bob), [])
        self.assertEqual(self.call("get", "/concerts", **bob), [])
        for method, path in [("put", f"/sections/{section_id}"), ("delete", f"/sections/{section_id}"),
                             ("get", f"/concerts/{concert_id}"), ("put", f"/concerts/{concert_id}"),
                             ("post", f"/concerts/{concert_id}/sync"), ("post", f"/concerts/{concert_id}/resolve"),
                             ("post", f"/concerts/{concert_id}/clean"), ("delete", f"/concerts/{concert_id}?drive=trash"),
                             ("post", f"/concert-folders/{concert_id}")]:
            self.call(method, path, {}, 404, **bob)
        body = self.call("post", "/concerts", {"name": "Mine", "score_ids": [self.sleigh]}, 400, **bob)
        self.assertEqual(body["code"], "bad_scores")

    def test_names_are_needed_and_used_once(self):
        self.section()
        self.concert()
        self.assertEqual(self.call("post", "/concerts", {"name": "  "}, 400)["code"], "no_name")
        self.assertEqual(self.call("post", "/concerts", {"name": "christmas  2026"}, 409)["code"], "name_taken")
        body = {"name": "TRUMPETS", "instruments": ["Trumpet"], "emails": ""}
        self.assertEqual(self.call("post", "/sections", body, 409)["code"], "name_taken")
        self.assertEqual(self.call("post", "/sections", {**body, "name": "Cornets", "instruments": []}, 400)["code"],
                         "no_instruments")

    def test_emails_are_read_from_pasted_text(self):
        self.assertEqual(concerts.parse_emails("Ann Lee <Ann@X.org>, bob@x.org; ann@x.org\ncat@x.co.uk dan@x.org"),
                         (["ann@x.org", "bob@x.org", "cat@x.co.uk", "dan@x.org"], []))
        self.assertEqual(concerts.parse_emails("ann@x, nope, a@b.c'; "), (["a@b.c'"], ["ann@x", "nope"]))
        body = {"name": "Trumpets", "instruments": ["Trumpet"], "emails": "ann@x.org, bob"}
        self.assertEqual(self.call("post", "/sections", body, 400)["emails"], ["bob"])

    def test_a_busy_concert_cannot_be_changed(self):
        self.section()
        concert_id = self.concert(self.sleigh)
        self.call("post", f"/concerts/{concert_id}/sync", {}, 202)
        for method, path, body in [("put", "", {"name": "X"}), ("post", "/sync", {}), ("post", "/clean", {}),
                                   ("post", "/resolve", {}), ("delete", "?drive=keep", None)]:
            self.assertEqual(self.call(method, f"/concerts/{concert_id}{path}", body, 409)["code"], "busy")
        self.assertIsNone(self.plan(concert_id))

    def test_without_drive(self):
        concert_id = self.concert(self.sleigh)
        db.delete_google_account("google-oauth2|alice")
        self.assertEqual(len(self.call("get", "/concerts")), 1)
        for method, path in [("get", ""), ("post", "/sync"), ("post", "/clean")]:
            self.assertEqual(self.call(method, f"/concerts/{concert_id}{path}", {} if method == "post" else None, 409)["code"],
                             "drive_not_connected")

    def test_a_task_that_cannot_be_queued(self):
        concert_id = self.concert(self.sleigh)
        with mock.patch.object(concerts, "enqueue", side_effect=RuntimeError("no queue")):
            self.call("post", f"/concerts/{concert_id}/sync", {}, 502)
        self.assertEqual(db.get_concert(concert_id)["status"], "error")

    def test_a_repeated_task_does_nothing(self):
        self.section()
        concert_id = self.concert(self.sleigh)
        self.sync(concert_id)
        self.drive.writes.clear()
        pdf_endpoint.run_task(pdf_endpoint.CONCERT, concert_id)
        pdf_endpoint.run_task(pdf_endpoint.CONCERT, "gone")
        self.assertEqual(self.drive.writes, [])

    def test_work_cut_short_fails_after_a_restart_or_an_hour(self):
        concert_id = self.concert(self.sleigh)
        db.update_concert(concert_id, ("draft",), status="working")
        pdf_endpoint.clean_up_work()
        self.assertEqual(db.get_concert(concert_id)["status"], "working")
        concerts.fail_stuck("9999")
        self.assertEqual(db.get_concert(concert_id)["error"], concerts.STOPPED_MESSAGE)
        db.update_concert(concert_id, ("error",), status="queued")
        pdf_endpoint.recover_jobs()
        self.assertEqual(db.get_concert(concert_id)["status"], "error")


class ConcertStoreTests(ConcertTestCase):
    """Run by both stores, SQLite and Firestore."""

    def test_round_trip_and_from_statuses(self):
        concert_id = db.create_concert("google-oauth2|alice", "Spring", score_ids=["a"])
        made = {"folder_id": "f", "sections": {"s": {"files": {}, "shared": {"a@x.org": "p"}}}}
        self.assertFalse(db.update_concert(concert_id, ("working",), made=made))
        self.assertTrue(db.update_concert(concert_id, ("draft",), made=made, dropped=[["s", "x"]], status="queued"))
        concert = db.get_concert(concert_id)
        self.assertEqual((concert["made"], concert["dropped"], concert["score_ids"]), (made, [["s", "x"]], ["a"]))
        self.assertEqual([c for c, _ in db.busy_concerts()], [concert_id])
        self.assertFalse(db.delete_concert(concert_id, db.IDLE_CONCERT))
        self.assertTrue(db.delete_concert(concert_id, db.BUSY_CONCERT))
        self.assertIsNone(db.get_concert(concert_id))

    def test_bringing_back_never_replaces_a_concert(self):
        concert_id = db.create_concert("google-oauth2|alice", "Spring")
        with self.assertRaises(Exception):
            db.create_concert("google-oauth2|bob", "Mine", concert_id=concert_id)
        self.assertEqual(db.get_concert(concert_id)["name"], "Spring")
        with self.assertRaises(ValueError):
            db.update_concert(concert_id, ("draft",), auth0_sub="google-oauth2|bob")


if __name__ == "__main__":
    unittest.main()

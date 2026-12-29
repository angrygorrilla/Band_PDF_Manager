"""Adding a score that is already in the user's Drive: reading names and folders, tagging, concerts, removing."""
import os
import re
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from google.auth.exceptions import RefreshError  # noqa: E402

import db  # noqa: E402
import drive_client  # noqa: E402
import file_names  # noqa: E402
import google_auth  # noqa: E402
import test_concerts as concert_tests  # noqa: E402  (as modules, so their tests are not collected twice)
import test_reopen as reopen_tests  # noqa: E402
from test_api import bearer  # noqa: E402

PDF, FOLDER = drive_client.PDF_MIME, drive_client.FOLDER_MIME


def read(*files):
    """The suggestions for files given as names, or as (folder, name)."""
    return file_names.suggest([{"folder": f[0], "name": f[1]} if isinstance(f, tuple) else {"folder": None, "name": f}
                               for f in files])


def parts(result, way):
    return [s[way] for s in result["suggestions"]]


class FileNameTests(unittest.TestCase):
    def test_file_names_that_say_the_part(self):
        found = read("Sleigh Ride - Trumpet 1.pdf", "Sleigh Ride - 2nd Bb Trumpet.pdf", "Sleigh Ride - Horn in F 3 & 4.pdf",
                     "Sleigh Ride - Full Score.pdf")
        self.assertEqual(parts(found, "names"), ["Trumpet 1", "Trumpet 2", "Horn 3 & 4", "Full score"])
        self.assertEqual((found["title"], found["use"]), ("Sleigh Ride", {"names": True, "folders": False}))

    def test_short_names(self):
        found = read("01_fl1.pdf", "03_Bb_cl_1.pdf", "04 b.cl.pdf", "05_asax1.pdf", "06 Bari Sax.pdf", "07_tpt2.pdf",
                     "08 F Hn 1.pdf", "09 tbn 3.pdf", "10_euph tc.pdf", "11_euph bc.pdf", "00 Score.pdf")
        self.assertEqual(parts(found, "names"), [
            "Flute 1", "Clarinet 1", "Bass Clarinet", "Alto Saxophone 1", "Baritone Saxophone", "Trumpet 2", "Horn 1",
            "Trombone 3", "Euphonium T.C.", "Euphonium B.C.", "Full score"])

    def test_an_instrument_in_the_title_is_not_the_part(self):
        self.assertEqual(parts(read("Trumpet Voluntary - Flute 1.pdf", "Trumpet Voluntary - Tuba.pdf"), "names"),
                         ["Flute 1", "Tuba"])
        self.assertEqual(parts(read("Clarinet Polka Clarinet 1.pdf", "Clarinet Polka Clarinet 2.pdf"), "names"),
                         ["Clarinet 1", "Clarinet 2"])
        self.assertEqual(parts(read("Jingle Bells - Flute.pdf", "Jingle Bells - program notes.pdf"), "names"), ["Flute", ""])

    def test_folders_that_say_the_instrument(self):
        found = read(("Trumpets", "1.pdf"), ("Trumpets", "2.pdf"), ("Tuba", "tuba part.pdf"), ("Score", "all.pdf"))
        self.assertEqual(found["use"], {"names": True, "folders": True})
        self.assertEqual(parts(found, "both"), ["Trumpet 1", "Trumpet 2", "Tuba", "Full score"])
        self.assertEqual(parts(found, "names"), ["", "", "Tuba", ""])

    def test_files_named_alike_are_told_apart_by_folder(self):
        found = read(("Trumpet 1", "Sleigh Ride.pdf"), ("Trumpet 2", "Sleigh Ride.pdf"), ("Oboe", "Sleigh Ride.pdf"))
        self.assertEqual(parts(found, "both"), ["Trumpet 1", "Trumpet 2", "Oboe"])
        self.assertEqual((found["title"], found["use"]), ("Sleigh Ride", {"names": False, "folders": True}))

    def test_scan_numbers_are_not_part_numbers(self):
        found = read(("Trumpets", "scan0011.pdf"), ("Trumpets", "scan0012.pdf"), ("Trumpets", "scan0013.pdf"))
        self.assertEqual(parts(found, "both"), ["Trumpet 1", "Trumpet 2", "Trumpet 3"])

    def test_files_that_read_alike_are_counted(self):
        self.assertEqual(parts(read("11 Trumpet.pdf", "9 Trumpet.pdf", "12 Tuba.pdf"), "names"), ["Trumpet 2", "Trumpet 1", "Tuba"])

    def test_titles(self):
        self.assertEqual(read("Clarinet Polka Clarinet 1.pdf", "Clarinet Polka Clarinet 2.pdf")["title"], "Clarinet Polka")
        self.assertEqual(read("Concerto for Trumpet - Flute.pdf", "Concerto for Trumpet - Tuba.pdf")["title"], "Concerto for Trumpet")
        self.assertEqual(read("Trumpet - 1.pdf", "Trumpet - 2.pdf")["title"], "")
        self.assertEqual(read(("Carol", "Trumpet 1.pdf"), ("Carol", "Trumpet 2.pdf"))["title"], "Carol")
        self.assertEqual(read("Jingle_Bells_-_Flute.pdf", "Jingle_Bells_-_Oboe.pdf")["title"], "Jingle Bells")

    def test_names_that_say_nothing(self):
        self.assertEqual(parts(read("program notes.pdf"), "both"), [""])
        self.assertEqual(file_names.suggest([])["suggestions"], [])


class DriveWithPicks(reopen_tests.DriveWithContents):
    """The fake Drive, with files the app did not make: it sees only those in `picked`."""

    def __init__(self):
        super().__init__()
        self.picked, self.fail_tag = set(), None

    def visible(self, i):
        return i in self.picked or not self.items[i].get("own")

    def put(self, name, parent=None, mime=PDF, can_edit=True, pick=True):
        i = self.add({"name": name, "mimeType": mime, "parents": [parent] if parent else [], "own": True,
                      "capabilities": {"canEdit": can_edit}})
        if pick:
            self.picked.add(i)
        return i

    def new_batch_http_request(self, callback):
        calls = []

        def execute():
            for request, key in calls:
                try:
                    callback(key, request.execute(), None)
                except Exception as e:
                    callback(key, None, e)
        return SimpleNamespace(add=lambda request, request_id: calls.append((request, request_id)), execute=execute)

    def _list(self, q, **kw):
        inside = re.search(r"'(\w+)' in parents", q)
        if inside:
            return concert_tests.Call(lambda: {"files": [
                dict(i) for i in self.items.values()
                if inside.group(1) in i["parents"] and self.visible(i["id"]) and not self.in_trash(i)]})
        return super()._list(q, **kw)

    def _get(self, fileId, **_):
        def run():
            if fileId not in self.items or not self.visible(fileId):
                raise concert_tests.http_error(404, "notFound")
            return {**self.items[fileId], "trashed": self.in_trash(self.items[fileId])}
        return concert_tests.Call(run)

    def _update(self, fileId, body, **kw):
        def run():
            if fileId == self.fail_tag and any((body.get("appProperties") or {}).values()):
                raise concert_tests.http_error(403, "forbidden")
            super(DriveWithPicks, self)._update(fileId, body, **kw).execute()
            tags = self.items[fileId]["appProperties"]
            self.items[fileId]["appProperties"] = {k: v for k, v in tags.items() if v is not None}
            return {"id": fileId}
        return concert_tests.Call(run)


class ImportTestCase(concert_tests.ConcertTestCase):
    def setUp(self):
        super().setUp()
        self.drive = DriveWithPicks()
        p = mock.patch.object(drive_client, "build_service", return_value=self.drive)
        p.start()
        self.addCleanup(p.stop)

    def post(self, url, body=None, **who):
        return self.client.post(url, json=body, headers=bearer(**who))

    def scan(self, *ids, names=None):
        return self.post("/import/scan", {"ids": list(ids), "folder_names": names or {}})

    def add_score(self, title="Sleigh Ride", **files):
        """files: part name (spaces as _) = id"""
        return self.post("/import", {"title": title, "files": [
            {"id": i, "part": n.replace("_", " "), "score": n == "Full_score"} for n, i in files.items()]})

    def scores(self):
        return self.client.get("/files", headers=bearer()).get_json()


class ScanTests(ImportTestCase):
    def test_files_in_a_folder(self):
        folder = self.drive.put("Sleigh Ride", mime=FOLDER, pick=False)
        ids = [self.drive.put(n, folder) for n in ("Sleigh Ride - Trumpet 10.pdf", "Sleigh Ride - Trumpet 2.pdf", "notes.txt")]
        self.drive.items[ids[2]]["mimeType"] = "text/plain"
        got = self.scan(*ids).get_json()
        self.assertEqual([(f["name"], f["problem"], f["folder"], f["folder_id"]) for f in got["files"]], [
            ("notes.txt", "Not a PDF", None, folder), ("Sleigh Ride - Trumpet 2.pdf", None, None, folder),
            ("Sleigh Ride - Trumpet 10.pdf", None, None, folder)])
        self.assertEqual(got["title"], "Sleigh Ride")
        self.assertEqual(got["files"][1]["suggestions"]["names"], "Trumpet 2")

    def test_folder_names_come_from_chosen_folders_or_the_librarian(self):
        score = self.drive.put("Humoreske", mime=FOLDER)
        trumpets = self.drive.put("Trumpets", score, mime=FOLDER)
        flutes = self.drive.put("Flutes", score, mime=FOLDER, pick=False)
        t, f = self.drive.put("1.pdf", trumpets), self.drive.put("x.pdf", flutes)
        got = self.scan(score, trumpets, t, f).get_json()
        self.assertEqual({x["name"]: x["suggestions"]["both"] for x in got["files"]}, {"1.pdf": "Trumpet 1", "x.pdf": ""})
        got = self.scan(score, trumpets, t, f, names={flutes: " Flutes "}).get_json()
        self.assertEqual({x["name"]: x["suggestions"]["both"] for x in got["files"]}, {"1.pdf": "Trumpet 1", "x.pdf": "Flute"})

    def test_title_from_the_folder_holding_the_instrument_folders(self):
        score = self.drive.put("Humoreske", mime=FOLDER)
        ids = [self.drive.put(n, self.drive.put(folder, score, mime=FOLDER)) for folder, n in
               (("Trumpets", "1.pdf"), ("Flutes", "a.pdf"))]
        got = self.scan(score, *(self.drive.items[i]["parents"][0] for i in ids), *ids).get_json()
        self.assertEqual((got["title"], got["empty_folders"]), ("Humoreske", []))

    def test_title_when_some_files_are_beside_the_instrument_folders(self):
        score = self.drive.put("Humoreske", mime=FOLDER)
        trumpets, hidden = (self.drive.put(n, score, mime=FOLDER, pick=n == "Trumpets") for n in ("Trumpets", "Tuba"))
        ids = [self.drive.put("all parts.pdf", score), self.drive.put("1.pdf", trumpets), self.drive.put("x.pdf", hidden)]
        self.assertEqual(self.scan(score, trumpets, *ids).get_json()["title"], "Humoreske")
        self.assertEqual(self.scan(score, trumpets, *ids[1:]).get_json()["title"], "Humoreske")

    def test_a_folder_we_cannot_see_into(self):
        folder = self.drive.put("Sleigh Ride", mime=FOLDER)
        self.drive.put("Trumpet.pdf", folder, pick=False)
        got = self.scan(folder).get_json()
        self.assertEqual((got["files"], got["empty_folders"]), ([], ["Sleigh Ride"]))

    def test_a_folder_we_can_see_into_is_opened(self):
        folder = self.drive.put("Sleigh Ride", mime=FOLDER)
        self.drive.put("1.pdf", self.drive.put("Trumpets", folder, mime=FOLDER))
        got = self.scan(folder).get_json()
        self.assertEqual([(f["name"], f["folder"]) for f in got["files"]], [("1.pdf", "Trumpets")])

    def test_files_that_cannot_be_added(self):
        saved = self.score("Carol", "Flute")
        flute = next(i for i, f in self.drive.items.items() if f["appProperties"].get("bpm_job_id") == saved)
        self.drive.items[flute].update(mimeType=PDF, capabilities={"canEdit": True})
        shared = self.drive.put("Tuba.pdf", can_edit=False)
        copy = self.drive.put("Oboe.pdf")
        self.drive.items[copy]["appProperties"] = {"bpm_kind": "concert_part"}
        other = self.drive.put("Horn.pdf")  # from a test copy of the app, whose scores this one doesn't have
        self.drive.items[other]["appProperties"] = {"bpm_kind": "part", "bpm_job_id": "gone"}
        got = {f["id"]: f["problem"] for f in self.scan(flute, shared, copy, other).get_json()["files"]}
        self.assertEqual(got[flute], "Already in the app")
        self.assertIn("can’t edit", got[shared])
        self.assertEqual((got[copy], got[other]), ("A copy made for a concert", None))

    def test_bad_requests_and_drive_not_connected(self):
        for body in ({}, {"ids": []}, {"ids": "x"}, {"ids": [1]}, {"ids": ["x"], "folder_names": ["x"]}):
            self.assertEqual(self.post("/import/scan", body).status_code, 400)
        self.assertEqual(self.scan(*map(str, range(201))).status_code, 400)
        self.assertEqual(self.scan("missing").get_json()["not_found"], 1)
        self.assertEqual(self.post("/import/scan", {"ids": ["x"]}, sub="google-oauth2|bob").status_code, 409)

    def test_picker_token(self):
        creds = mock.Mock(token="short-lived")
        with mock.patch.object(google_auth, "get_credentials", return_value=creds):
            got = self.post("/google/picker-token")
            self.assertEqual((got.get_json(), got.headers["Cache-Control"]), ({"access_token": "short-lived"}, "no-store"))
            creds.refresh.side_effect = RefreshError("invalid_grant")
            self.assertEqual(self.post("/google/picker-token").status_code, 409)
        self.assertEqual(self.client.post("/google/picker-token").status_code, 401)


class AddTests(ImportTestCase):
    def test_added_in_place_and_listed(self):
        folder = self.drive.put("Sleigh Ride", mime=FOLDER, pick=False)
        ids = [self.drive.put(n, folder) for n in ("2.pdf", "all.pdf")]
        got = self.add_score(Trumpet_2=ids[0], Full_score=ids[1])
        self.assertEqual(got.status_code, 201)
        [score] = self.scores()
        self.assertEqual((score["title"], score["imported"], score["job_id"]), ("Sleigh Ride", True, got.get_json()["job_id"]))
        self.assertEqual((score["score"]["id"], [(p["id"], p["name"], p["instrument"]) for p in score["parts"]]),
                         (ids[1], [(ids[0], "2.pdf", "Trumpet 2")]))
        self.assertTrue(score["folder_url"].endswith(folder))
        self.assertEqual([self.drive.items[i]["parents"] for i in ids], [[folder], [folder]])
        self.assertEqual(self.drive.items[ids[0]]["appProperties"]["bpm_name"], "Sleigh Ride - Trumpet 2.pdf")
        self.assertEqual(self.add_score(Trumpet_2=ids[0]).status_code, 409)  # not twice

    def test_concert_copies_are_named_for_the_part(self):
        job = self.add_score(Trumpet_2=self.drive.put("2.pdf")).get_json()["job_id"]
        self.section()
        concert = self.concert(job, name="Christmas")
        self.sync(concert)
        self.assertEqual(self.drive.tree()["Trumpets Christmas"], ["Sleigh Ride - Trumpet 2.pdf"])

    def test_removing_leaves_the_files_alone(self):
        folder = self.drive.put("Sleigh Ride", mime=FOLDER)
        i = self.drive.put("2.pdf", folder)
        job = self.add_score(Trumpet_2=i).get_json()["job_id"]
        self.assertEqual(self.post(f"/jobs/{job}/reopen").status_code, 409)
        self.assertEqual(self.client.delete(f"/scores/{job}", headers=bearer(sub="google-oauth2|bob")).status_code, 404)
        self.assertEqual(self.client.delete(f"/scores/{job}", headers=bearer()).status_code, 200)
        self.assertEqual((self.scores(), self.drive.items[i]["appProperties"]), ([], {}))
        self.assertFalse(self.drive.items[i]["trashed"] or self.drive.items[folder]["trashed"])
        self.assertEqual(self.add_score(Trumpet_2=i).status_code, 201)  # and it can come back

    def test_removing_one_with_no_folder_of_its_own(self):
        job = self.add_score(Trumpet=self.drive.put("a.pdf", "f1"), Flute=self.drive.put("b.pdf", "f2")).get_json()["job_id"]
        self.assertIsNone(self.scores()[0]["folder_url"])
        self.assertEqual(self.client.delete(f"/scores/{job}", headers=bearer()).status_code, 200)

    def test_a_failure_part_way_leaves_no_tags(self):
        ids = [self.drive.put(n) for n in ("1.pdf", "2.pdf")]
        self.drive.fail_tag = ids[1]
        self.assertEqual(self.add_score(Trumpet_1=ids[0], Trumpet_2=ids[1]).status_code, 502)
        self.assertEqual([self.drive.items[i]["appProperties"] for i in ids], [{}, {}])
        self.assertEqual((self.scores(), db.list_jobs("google-oauth2|alice")[0]["status"]), ([], "error"))

    def test_checks(self):
        i, k = self.drive.put("1.pdf"), self.drive.put("2.pdf")
        for body in ({"title": "x", "files": []}, {"title": " ", "files": [{"id": i, "part": "Tuba"}]}, {"title": "x"},
                     {"title": "x", "files": [{"id": i, "part": " "}]}, {"title": "x", "files": [{"part": "Tuba"}]},
                     {"title": "x", "files": [{"id": i, "part": "Tuba"}] * 2}, {"title": "x" * 121, "files": [{"id": i, "part": "Tuba"}]},
                     {"title": "x", "files": [{"id": i, "score": True}, {"id": k, "score": True}]}):
            self.assertEqual(self.post("/import", body).status_code, 400, body)
        self.assertEqual(self.add_score(Tuba=self.drive.put("3.pdf", pick=False)).status_code, 409)
        self.assertEqual(self.add_score(Tuba=self.drive.put("4.pdf", can_edit=False)).status_code, 409)

    def test_tags_fit_googles_limit(self):
        i = self.drive.put("1.pdf")
        self.assertEqual(self.post("/import", {"title": "é" * 120, "files": [{"id": i, "part": "Horn in E♭ " + "x" * 60}]}).status_code, 201)
        tags = self.drive.items[i]["appProperties"]
        self.assertTrue(all(len(k.encode()) + len(v.encode()) <= 124 for k, v in tags.items()))
        self.assertTrue(tags["bpm_name"].endswith("x.pdf"))


if __name__ == "__main__":
    unittest.main()

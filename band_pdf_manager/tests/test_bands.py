"""Bands: who is in them, what each role may do, band lists (CSV), and that one band never sees another's records."""
import io
import os
import unittest
from unittest import mock

import httplib2
from test_api import ApiTestCase, bearer, connect_drive

import band_csv
import bands
import db
import drive_client
import google_auth
import my_parts
import pdf_endpoint

ALICE = {"sub": "google-oauth2|alice", "email": "alice@example.com"}  # makes the band, so it is in her Drive
LIB = {"sub": "google-oauth2|lib", "email": "lib@example.com"}
MEM = {"sub": "google-oauth2|mem", "email": "mem@example.com"}
BOB = {"sub": "google-oauth2|bob", "email": "bob@example.com"}  # may use the app, and isn't in the band
SPLIT = {"page_count": 1, "segments": []}


def pdf(file_id, job_id, kind, **more):
    return {"id": file_id, "name": f"{file_id}.pdf", "webViewLink": f"https://drive/{file_id}",
            "mimeType": "application/pdf", "appProperties": {"bpm_job_id": job_id, "bpm_kind": kind, **more}}


class BandTestCase(ApiTestCase):
    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.dict(os.environ, {"BPM_ALLOWED_EMAILS": "alice@example.com, bob@example.com",
                                                     "BPM_ADMIN_EMAILS": "boss@example.com"}),
                        mock.patch.object(drive_client, "build_service", return_value="drive")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.band = self.call(ALICE, "get", "/bands")[1][0]["id"]
        for who, role in ((LIB, "librarian"), (MEM, "member")):
            self.assertEqual(self.add(who["email"], role)[0], 201)

    def call(self, who, method, path, body=None, band=None, **kw):
        headers = {**bearer(**who), **({"X-Band": band} if band else {})}
        if body is not None:
            kw["json"] = body
        resp = getattr(self.client, method)(path, headers=headers, **kw)
        return resp.status_code, resp.get_json()

    def add(self, email, role="member", who=ALICE, **more):
        return self.call(who, "post", f"/bands/{self.band}/members", {"email": email, "role": role, **more})

    def people(self):
        return {m["email"]: m for m in self.call(ALICE, "get", f"/bands/{self.band}/members")[1]["members"]}

    def saved_score(self, sub="google-oauth2|alice", band_id=None, name="Carol.pdf"):
        job_id = db.create_job(sub, name, band_id=band_id)
        db.update_job(job_id, "done", drive_folder_id="folder", final_split=SPLIT)
        return job_id


class BandsTests(BandTestCase):
    def test_everyone_with_their_own_scores_starts_with_a_band(self):
        code, found = self.call(ALICE, "get", "/bands")
        self.assertEqual(code, 200)
        self.assertEqual([(b["id"], b["name"], b["role"], b["drive"]) for b in found], [
            (db.first_band_id(ALICE["sub"]), "My band", "admin", {"yours": True, "email": "alice@example.com"})])

    def test_what_was_saved_before_there_were_bands_is_in_the_first(self):
        old = self.saved_score()
        section = db.create_section(ALICE["sub"], "Trumpets", ["Trumpet"], [])
        concert = db.create_concert(ALICE["sub"], "Spring", score_ids=[old])
        new = self.call(ALICE, "post", "/bands", {"name": "Town band"})[1]
        for band_id, expected in ((self.band, [[old], [section], [concert]]), (new["id"], [[], [], []])):
            self.assertEqual([[r["id"] for r in self.call(ALICE, "get", path, band=band_id)[1]]
                              for path in ("/jobs", "/sections", "/concerts")], expected)

    def test_a_first_new_band_does_not_take_in_older_scores(self):
        old = self.saved_score("google-oauth2|bob")
        new = self.call(BOB, "post", "/bands", {"name": "Jazz"})[1]
        self.assertEqual(self.call(BOB, "get", "/jobs", band=new["id"])[1], [])
        self.assertEqual([j["id"] for j in self.call(BOB, "get", "/jobs")[1]], [old])

    def test_someone_invited_gets_no_band_of_their_own_unless_they_have_scores(self):
        self.add("bob@example.com")
        self.assertEqual([b["id"] for b in self.call(BOB, "get", "/bands")[1]], [self.band])
        self.saved_score("google-oauth2|bob")
        self.assertEqual({b["id"] for b in self.call(BOB, "get", "/bands")[1]},
                         {self.band, db.first_band_id("google-oauth2|bob")})

    def test_bands_need_a_name_and_have_a_limit(self):
        self.assertEqual(self.call(ALICE, "post", "/bands", {"name": " "})[1]["code"], "no_name")
        with mock.patch.object(bands, "MAX_BANDS", 2):
            self.assertEqual(self.call(ALICE, "post", "/bands", {"name": "Two"})[0], 201)
            self.assertEqual(self.call(ALICE, "post", "/bands", {"name": "Three"})[1]["code"], "too_many_bands")

    def test_only_its_admins_rename_it(self):
        path = f"/bands/{self.band}"
        self.assertEqual(self.call(ALICE, "patch", path, {"name": "Town band"})[1]["name"], "Town band")
        for who in (LIB, MEM, BOB):
            self.assertEqual(self.call(who, "patch", path, {"name": "Mine"})[0], 403)
        self.assertEqual(db.get_band(self.band)["name"], "Town band")


class RoleTests(BandTestCase):
    def test_what_each_role_may_reach(self):
        job = self.saved_score()
        reading = db.create_job(ALICE["sub"], "New.pdf")
        concert = db.create_concert(ALICE["sub"], "Spring")
        section = db.create_section(ALICE["sub"], "Trumpets", ["Trumpet"], [])
        scores = [("get", "/files"), ("get", "/jobs"), ("post", "/jobs"), ("get", f"/jobs/{reading}"), ("get", f"/jobs/{reading}/split"),
                  ("put", f"/jobs/{reading}/split"), ("get", f"/jobs/{reading}/pages/1.png"), ("post", f"/jobs/{job}/reopen"),
                  ("delete", f"/jobs/{reading}"), ("post", f"/jobs/{reading}/scan"), ("get", f"/jobs/{reading}/zip"),
                  ("put", f"/jobs/{reading}/zip"), ("put", f"/jobs/{reading}/file"), ("post", f"/jobs/{reading}/uploaded"),
                  ("delete", f"/scores/{job}"), ("post", "/"), ("post", "/import/scan"), ("post", "/import"),
                  ("post", "/google/picker-token")]
        concerts = [("get", "/sections"), ("post", "/sections"), ("put", f"/sections/{section}"),
                    ("delete", f"/sections/{section}"), ("get", "/concerts"), ("post", "/concerts"),
                    ("get", f"/concerts/{concert}"), ("put", f"/concerts/{concert}"), ("post", f"/concerts/{concert}/sync"),
                    ("post", f"/concerts/{concert}/resolve"), ("post", f"/concerts/{concert}/clean"),
                    ("delete", f"/concerts/{concert}"), ("get", "/concert-folders"), ("post", f"/concert-folders/{concert}")]
        members = [("get", f"/bands/{self.band}/members"), ("post", f"/bands/{self.band}/members"),
                   ("patch", f"/bands/{self.band}/members/x"), ("delete", f"/bands/{self.band}/members/x"),
                   ("post", f"/bands/{self.band}/members/csv"), ("patch", f"/bands/{self.band}")]
        # every route there is must be in one of these lists, or known to be for anyone logged in
        listed = {path.split("?")[0] for _, path in scores + concerts + members}
        self.assertEqual(len(listed), len({self.rule(p) for p in listed}))
        others = {"/me", "/bands", "/my-parts", "/scores/<job_id>/files/<file_id>", "/users", "/users/<id>", "/google/status",
                  "/google/connect", "/google/disconnect", "/reports", "/tasks/<kind>", "/internal/cleanup"}
        every = {str(r).replace("string:", "").replace("int:", "") for r in pdf_endpoint.app.url_map.iter_rules()
                 if r.endpoint != "static" and not str(r).startswith("/reports")}
        self.assertEqual(every - {self.rule(p) for p in listed} - others, set())

        def refused(who, calls):
            codes = [(self.call(who, method, path, band=self.band)[1] or {}).get("code") for method, path in calls]
            self.assertEqual(codes, ["forbidden"] * len(calls))
        refused(MEM, scores + concerts + members)
        refused(LIB, concerts + members)
        with mock.patch.object(drive_client, "list_job_files", return_value=[]):
            self.assertEqual(self.call(MEM, "get", "/jobs", band=self.band)[0], 403)
            self.assertEqual(self.call(LIB, "get", "/jobs", band=self.band)[0], 200)
            self.assertEqual(self.call(ALICE, "get", "/concerts", band=self.band)[0], 200)

    def rule(self, path):
        for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            try:
                found = pdf_endpoint.app.url_map.bind("x").match(path, method=method, return_rule=True)[0]
                return str(found).replace("string:", "").replace("int:", "")
            except Exception:
                continue
        raise AssertionError(path)

    def test_people_outside_the_band_reach_nothing(self):
        job = self.saved_score()
        for band_id in (self.band, "no-such-band"):
            for path in ("/jobs", "/files", "/my-parts", "/concerts", f"/jobs/{job}", f"/bands/{band_id}/members"):
                code, body = self.call(BOB, "get", path, band=band_id)
                self.assertEqual((code, body["code"]), (403, "not_in_band"), path)
        # nor by asking for it as part of their own band
        own = self.call(BOB, "get", "/bands")[1][0]["id"]
        self.assertEqual(self.call(BOB, "get", f"/jobs/{job}", band=own)[0], 404)
        self.assertEqual(self.call(BOB, "post", "/concerts", {"name": "X", "score_ids": [job]}, band=own)[1]["code"], "bad_scores")

    def test_two_bands_in_one_drive_stay_apart(self):
        other = self.call(ALICE, "post", "/bands", {"name": "Jazz"})[1]["id"]
        job = self.saved_score(band_id=other)
        concert = db.create_concert(ALICE["sub"], "Gig", band_id=other)
        for path in (f"/jobs/{job}", f"/concerts/{concert}"):
            self.assertEqual(self.call(ALICE, "get", path, band=self.band)[0], 404)
        self.assertEqual(self.call(LIB, "get", f"/jobs/{job}", band=self.band)[0], 404)
        self.assertEqual(self.call(LIB, "get", f"/jobs/{job}", band=other)[1]["code"], "not_in_band")
        self.assertEqual(self.call(ALICE, "get", f"/jobs/{job}", band=other)[0], 200)

    def test_a_librarians_upload_goes_to_the_bands_drive(self):
        body = {"filename": "March.pdf", "size": 10}
        code, answer = self.call(LIB, "post", "/jobs", body, band=self.band)
        self.assertEqual((code, answer["code"]), (409, "drive_not_connected"))
        self.assertIn("alice@example.com", answer["description"])
        connect_drive()
        code, answer = self.call(LIB, "post", "/jobs", body, band=self.band)
        self.assertEqual(code, 201)
        job = db.get_job(answer["job"]["id"])
        self.assertEqual((job["auth0_sub"], job["band_id"]), (ALICE["sub"], self.band))

    def test_only_the_drives_owner_adds_files_already_in_it(self):
        connect_drive()
        for path in ("/import/scan", "/import", "/google/picker-token"):
            self.assertEqual(self.call(LIB, "post", path, {}, band=self.band)[1]["code"], "not_your_drive")

    def test_a_role_change_counts_at_once(self):
        lib = db.user_id(LIB["email"])
        self.assertEqual(self.call(ALICE, "patch", f"/bands/{self.band}/members/{lib}", {"role": "member"})[0], 200)
        self.assertEqual(self.call(LIB, "get", "/jobs", band=self.band)[0], 403)


class ScoreFileTests(BandTestCase):
    def setUp(self):
        super().setUp()
        connect_drive()
        self.job = self.saved_score()
        self.files = [pdf("full", self.job, "score"), pdf("tuba", self.job, "part", bpm_instrument="Tuba"),
                      pdf("other", "another-job", "score"), pdf("copy", self.job, "concert_part"),
                      {**pdf("page", self.job, "score"), "mimeType": "text/html"}]
        for name, value in (("list_job_files", lambda service: self.files[:2]),
                            ("get_files", lambda service, ids: [f for f in self.files if f["id"] in ids]),
                            ("read_pieces", lambda service, file_id: iter([b"%PDF-", file_id.encode()]))):
            patcher = mock.patch.object(drive_client, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.credentials = mock.patch.object(google_auth, "get_credentials").start()
        self.addCleanup(mock.patch.stopall)

    def listed(self, who):
        return self.call(who, "get", "/files", band=self.band)[1][0]

    def open(self, who, file_id):
        resp = self.client.get(f"/scores/{self.job}/files/{file_id}", headers={**bearer(**who), "X-Band": self.band})
        return resp.status_code, resp.data if resp.status_code == 200 else None

    def test_a_member_opens_only_the_parts_they_play(self):
        self.assertEqual(self.call(MEM, "get", "/files", band=self.band)[0], 403)
        self.assertEqual([self.open(MEM, f)[0] for f in ("full", "tuba")], [404, 404])
        code, answer = self.call(MEM, "put", "/my-parts", {"parts": ["Tuba"]}, band=self.band)
        self.assertEqual((code, [p["id"] for p in answer["parts"]]), (200, ["tuba"]))
        self.assertEqual(self.open(MEM, "tuba"), (200, b"%PDF-tuba"))
        self.assertEqual(self.open(MEM, "full")[0], 404)
        self.assertEqual(self.open(LIB, "full"), (200, b"%PDF-full"))
        self.assertEqual(self.open(LIB, "tuba"), (200, b"%PDF-tuba"))
        self.assertEqual({c.args[0] for c in self.credentials.call_args_list}, {ALICE["sub"]})  # always the band's Drive

    def test_links_into_drive_are_only_for_its_owner(self):
        mine, theirs = self.listed(ALICE), self.listed(LIB)
        self.assertEqual((mine["score"]["url"], bool(mine["folder_url"])), ("https://drive/full", True))
        self.assertEqual((theirs["score"]["url"], theirs["folder_url"], theirs["parts"][0]["url"]), (None, None, None))

    def test_only_this_scores_own_pdfs_open(self):
        for file_id in ("other", "copy", "page", "missing"):
            self.assertEqual(self.open(ALICE, file_id)[0], 404, file_id)
        self.assertEqual(self.open(BOB, "full")[0], 403)

    def test_a_drive_that_does_not_answer_is_reported(self):
        def broken(service, file_id):
            raise OSError("no")
            yield
        with mock.patch.object(drive_client, "read_pieces", broken):
            self.assertEqual(self.open(LIB, "full")[0], 502)


class MyPartsTests(BandTestCase):
    """What each player gets from two scores that name their parts differently."""

    def setUp(self):
        super().setUp()
        self.march, self.carol = self.saved_score(name="March.pdf"), self.saved_score(name="Carol.pdf")
        self.files = [pdf(f"{job}-{part}", job, "part", bpm_instrument=part) for job, parts in (
            (self.march, ("Trumpet 1", "Trumpet 2", "Trumpet 3", "Trombone 1 & 2", "Baritone", "Percussion 1", "Snare Drum")),
            (self.carol, ("Trumpet", "Trombone 1", "Trombone 2", "Euphonium", "Percussion"))) for part in parts]
        for target, name, value in ((drive_client, "list_job_files", lambda service: self.files),
                                    (google_auth, "get_credentials", lambda sub: "creds")):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def mine(self, *parts, who=MEM):
        code, answer = self.call(who, "put", "/my-parts", {"parts": list(parts)}, band=self.band)
        self.assertEqual(code, 200, answer)
        return sorted((p["title"], p["part"]) for p in answer["parts"])

    def test_it_starts_by_asking_from_all_the_parts(self):
        answer = self.call(MEM, "get", "/my-parts", band=self.band)[1]
        self.assertEqual((answer["mine"], answer["parts"], answer["without"]), ([], [], 2))
        # not "Trumpet", "Percussion" or "Trombone 1 & 2", which would each be several of the others
        self.assertEqual(answer["options"], ["Baritone", "Euphonium", "Percussion 1", "Snare Drum", "Trombone 1",
                                             "Trombone 2", "Trumpet 1", "Trumpet 2", "Trumpet 3"])

    def test_each_player_gets_theirs_however_the_score_names_it(self):
        self.assertEqual(self.mine("Trumpet 2"), [("Carol", "Trumpet"), ("March", "Trumpet 2")])
        self.assertEqual(self.mine("Trombone 2"), [("Carol", "Trombone 2"), ("March", "Trombone 1 & 2")])
        self.assertEqual(self.mine("Baritone", "Euphonium"), [("Carol", "Euphonium"), ("March", "Baritone")])
        self.assertEqual(self.mine("Snare Drum"), [("March", "Snare Drum")])
        self.assertEqual(self.call(MEM, "get", "/my-parts", band=self.band)[1]["without"], 1)
        self.assertEqual(self.mine(), [])

    def test_the_choice_is_each_persons_own_and_outlasts_a_role_change(self):
        self.mine("Trumpet 1")
        self.mine("Snare Drum", who=LIB)
        mem = db.user_id(MEM["email"])
        self.call(ALICE, "patch", f"/bands/{self.band}/members/{mem}", {"role": "librarian", "name": "Mo"})
        self.assertEqual({e: m["parts"] for e, m in self.people().items()},
                         {"alice@example.com": [], "lib@example.com": ["Snare Drum"], "mem@example.com": ["Trumpet 1"]})

    def test_it_asks_again_when_a_part_turns_out_to_be_several(self):
        every, self.files = self.files, [f for f in self.files if f["appProperties"]["bpm_job_id"] == self.carol]
        self.mine("Trumpet", "Euphonium")
        self.assertEqual(self.call(MEM, "get", "/my-parts", band=self.band)[1]["unclear"], [])
        self.files = every
        self.assertEqual(self.call(MEM, "get", "/my-parts", band=self.band)[1]["unclear"], ["Trumpet"])

    def test_a_part_that_has_gone_can_stay_but_not_be_made_up(self):
        self.mine("Snare Drum")
        self.files = [f for f in self.files if "Snare" not in f["id"]]
        self.assertEqual(self.mine("Snare Drum", "Baritone"), [("March", "Baritone")])
        for parts, code in ((["Full score"], "bad_part"), (["Trumpet"], "bad_part"), ("Tuba", "bad_request"),
                            ([1], "bad_request"), ([str(i) for i in range(31)], "too_many_parts")):
            self.assertEqual(self.call(MEM, "put", "/my-parts", {"parts": parts}, band=self.band)[1]["code"], code)

    def test_keys_and_clefs_are_told_apart(self):
        names = ("Horn in F 1", "Horn in E♭ 1", "Horn 1", "Baritone T.C.", "Baritone B.C.", "Baritone")
        files = [pdf(n, "j", "part", bpm_instrument=n) for n in names]
        options = my_parts.choices(files)
        self.assertEqual(len(options), 4, options)
        horn = next(o for o in options if "F" in o and "Horn" in o)
        self.assertEqual([n for n in names if my_parts.is_mine(n, [horn])], ["Horn in F 1", "Horn 1"])


class PiecesTests(unittest.TestCase):
    def test_a_file_is_read_a_piece_at_a_time(self):
        content, asked = b"%PDF" * 1000, []

        class Request:
            uri, headers, http = "https://drive", {}, None
        service = mock.Mock()
        service.files().get_media.return_value = Request()

        def answer(http, _retries, _what, _sleep, _rand, _uri, _method, headers=None):
            start, end = map(int, headers["range"].removeprefix("bytes=").split("-"))
            asked.append(start)
            piece = content[start:end + 1]
            return httplib2.Response({"status": 206, "content-range": f"bytes {start}-{start + len(piece) - 1}/{len(content)}",
                                      "content-length": str(len(piece))}), piece
        with mock.patch("googleapiclient.http._retry_request", answer):
            pieces = list(drive_client.read_pieces(service, "f", size=1500))
        self.assertEqual((b"".join(pieces), asked), (content, [0, 1500, 3000]))


class MemberTests(BandTestCase):
    def test_someone_new_to_the_app_gets_in_with_only_their_bands(self):
        self.assertEqual(self.call(MEM, "get", "/me")[1]["permissions"], ["use_bands"])
        self.assertEqual([(b["name"], b["role"], b["drive"]["yours"]) for b in self.call(MEM, "get", "/bands")[1]],
                         [("My band", "member", False)])
        self.assertEqual(self.call(MEM, "post", "/bands", {"name": "Mine"})[0], 403)
        self.assertEqual(self.call(MEM, "get", "/jobs")[1]["code"], "no_band")
        mem = db.user_id(MEM["email"])
        self.assertEqual(self.call(ALICE, "delete", f"/bands/{self.band}/members/{mem}")[0], 200)
        self.assertEqual(self.call(MEM, "get", "/me")[1]["code"], "not_invited")

    def test_leaving_one_of_two_bands_keeps_them_in_the_app(self):
        other = self.call(ALICE, "post", "/bands", {"name": "Jazz"})[1]["id"]
        self.call(ALICE, "post", f"/bands/{other}/members", {"email": "mem@example.com", "role": "member"})
        self.call(ALICE, "delete", f"/bands/{self.band}/members/{db.user_id(MEM['email'])}")
        self.assertEqual([b["id"] for b in self.call(MEM, "get", "/bands")[1]], [other])

    def test_adding_or_removing_never_changes_what_someone_may_do_in_the_app(self):
        self.assertEqual(self.add("Bob@Example.com", "librarian", name="  Bob  B ")[0], 201)
        self.assertEqual(self.people()["bob@example.com"]["name"], "Bob B")
        self.assertEqual(self.call(BOB, "get", "/me")[1]["role"], "user")
        self.call(ALICE, "delete", f"/bands/{self.band}/members/{db.user_id('bob@example.com')}")
        self.assertEqual(self.call(BOB, "get", "/me")[1]["role"], "user")

    def test_bad_members_are_refused(self):
        for email, role, code in (("nope", "member", "bad_email"), ("a@b.co", "boss", "bad_role"),
                                  ("LIB@example.com", "member", "already_added")):
            self.assertEqual(self.add(email, role)[1]["code"], code)
        with mock.patch.object(bands, "MAX_MEMBERS", 3):
            self.assertEqual(self.add("new@example.com")[1]["code"], "too_many_members")
        self.assertEqual(self.call(ALICE, "patch", f"/bands/{self.band}/members/none", {"role": "member"})[0], 404)

    def test_the_drives_owner_and_yourself_are_fixed(self):
        self.add("bob@example.com", "admin")
        alice, bob = (db.user_id(e) for e in ("alice@example.com", "bob@example.com"))
        for who, target in ((BOB, alice), (BOB, bob), (ALICE, alice)):
            path = f"/bands/{self.band}/members/{target}"
            self.assertEqual(self.call(who, "patch", path, {"role": "member"})[1]["code"], "fixed_role")
            self.assertEqual(self.call(who, "delete", path)[1]["code"], "fixed_role")
            self.assertEqual(self.call(who, "patch", path, {"name": "New name"})[0], 200)  # a name is fine

    def test_someone_removed_from_the_app_leaves_others_bands_but_keeps_their_own(self):
        boss = {"sub": "google-oauth2|boss", "email": "boss@example.com"}
        self.add("bob@example.com")
        self.saved_score("google-oauth2|bob")
        self.call(BOB, "get", "/bands")
        self.assertEqual(self.call(boss, "delete", f"/users/{db.user_id('bob@example.com')}")[0], 200)
        self.assertNotIn("bob@example.com", self.people())
        self.call(boss, "post", "/users", {"email": "bob@example.com", "role": "user"})
        self.assertEqual([b["id"] for b in self.call(BOB, "get", "/bands")[1]], [db.first_band_id("google-oauth2|bob")])


class BandListTests(BandTestCase):
    def upload(self, text, save=False, who=ALICE):
        data = {"file": (io.BytesIO(text if isinstance(text, bytes) else text.encode()), "band.csv")}
        if save:
            data["save"] = "yes"
        return self.call(who, "post", f"/bands/{self.band}/members/csv", data=data, content_type="multipart/form-data")

    LIST = ("Name,Email,Role,Instrument\n"
            "Ann Lee,Ann@example.com,,Flute\n"
            "Lib,lib@example.com,Admin,\n"
            ",mem@example.com,,Tuba\n"
            "Cy,not-an-address,,\n"
            "Ann again,ann@example.com,,\n"
            "Di,di@example.com,Conductor,\n"
            "Alice,alice@example.com,member,\n"
            "\n"
            "Ed,ed@example.com,Librarians,\n")

    def test_it_says_what_it_would_do_then_does_it(self):
        code, seen = self.upload(self.LIST)
        self.assertEqual((code, seen["saved"], seen["ignored"]), (200, False, ["Instrument"]))
        self.assertEqual([(r["line"], r["action"], r["email"], r["role"]) for r in seen["rows"]], [
            (2, "add", "ann@example.com", "member"), (3, "change", "lib@example.com", "admin"),
            (4, "same", "mem@example.com", "member"), (5, "skip", "not-an-address", "member"),
            (6, "skip", "ann@example.com", "member"), (7, "skip", "di@example.com", "member"),
            (8, "change", "alice@example.com", "admin"), (10, "add", "ed@example.com", "librarian")])
        notes = {r["line"]: r["note"] for r in seen["rows"]}
        self.assertEqual(notes[6], "Also on line 2.")
        self.assertIn("“Conductor” is not a role", notes[7])
        self.assertIn("Google Drive", notes[8])  # she gets her name, and stays admin
        self.assertEqual(set(self.people()), {"alice@example.com", "lib@example.com", "mem@example.com"})

        self.assertTrue(self.upload(self.LIST, save=True)[1]["saved"])
        self.assertEqual({e: (m["name"], m["role"]) for e, m in self.people().items()}, {
            "alice@example.com": ("Alice", "admin"), "ann@example.com": ("Ann Lee", "member"),
            "ed@example.com": ("Ed", "librarian"), "lib@example.com": ("Lib", "admin"), "mem@example.com": ("", "member")})
        self.assertEqual(self.call({"sub": "google-oauth2|ann", "email": "ann@example.com"}, "get", "/bands")[1][0]["role"], "member")
        again = self.upload(self.LIST)[1]["rows"]
        self.assertEqual({r["action"] for r in again}, {"same", "skip"})

    def test_only_admins_upload_one(self):
        for who in (LIB, MEM, BOB):
            self.assertEqual(self.upload(self.LIST, save=True, who=who)[0], 403)

    def test_files_that_cannot_be_used(self):
        for data, words in (("", "empty"), ("ann@example.com\nbob@example.com\n", "must name the columns"),
                            (b"PK\x03\x04rest", "Excel workbook"), ("Name,Phone\nAnn,1\n", "must be Email")):
            code, body = self.upload(data)
            self.assertEqual((code, body["code"]), (400, "bad_csv"), data)
            self.assertIn(words, body["description"])
        self.assertEqual(self.upload("Email\n" + "a@b.co\n" * 501)[1]["code"], "bad_csv")
        self.assertEqual(self.upload("Email\n" + " " * band_csv.MAX_BYTES)[0], 413)
        self.assertEqual(self.call(ALICE, "post", f"/bands/{self.band}/members/csv")[1]["code"], "no_file")
        with mock.patch.object(bands, "MAX_MEMBERS", 4):
            self.assertEqual(self.upload(self.LIST, save=True)[1]["code"], "too_many_members")
        self.assertEqual(len(self.people()), 3)

    def test_a_long_list_is_saved_whole(self):
        self.upload("Email\n" + "".join(f"p{i}@example.com\n" for i in range(450)), save=True)
        self.assertEqual(len(self.people()), 453)


class ReadingTests(unittest.TestCase):
    def rows(self, data):
        return [(r["email"], r["name"]) for r in band_csv.read(data)["rows"]]

    def test_the_ways_spreadsheets_save_it(self):
        text = "First name,Last name,E-mail address\nZoë,O'Hara,zoe@example.com\n"
        for data in (text.encode(), text.encode("utf-8-sig"), text.encode("cp1252"), text.encode("utf-16"),
                     text.replace(",", ";").encode(), text.replace(",", "\t").encode("utf-16"),
                     text.replace("\n", "\r\n").encode(), text.replace("\n", "\r").encode()):
            self.assertEqual(self.rows(data), [("zoe@example.com", "Zoë O'Hara")], data[:20])

    def test_quotes_and_short_rows(self):
        self.assertEqual(self.rows(b'Email,Name\na@b.co,"Lee, Ann"\nc@d.co\n'), [("a@b.co", "Lee, Ann"), ("c@d.co", None)])

    def test_a_google_contacts_export(self):
        self.assertEqual(self.rows(b"First Name,Last Name,E-mail 1 - Label,E-mail 1 - Value\nAnn,Lee,Home,a@b.co\n"),
                         [("a@b.co", "Ann Lee")])


if __name__ == "__main__":
    unittest.main()

"""Concerts: copy the parts of chosen scores into a folder per section, and share each folder with its players.

    Band PDF Manager/
      Christmas 2026/                     one folder per concert
        Trumpets Christmas 2026/          one per section, shared with the section's email addresses
          Humoreske - Trumpet 1.pdf       copies: the score's own folder is never shared or changed
        Trumpet 2 Christmas 2026/         a chair: shared with the players who get only that part

A section can say which parts some of its people play. Each such part is a "chair", handled everywhere below as
one more small section (with_chairs): it has its own folder, holding only the files for that part.

What the librarian chose (sections, concerts, the scores in them) is kept in the database, and so is a record
of what was made in Drive: a concert's `made`,

    {"folder_id", "name", "sections": {<section id>: {
        "folder_id", "name",
        "files": {<Drive id of the original>: {"id", "name", "job", "instrument", "part"}},
        "shared": {<email>: <permission id>}}}}

Everything made is also tagged in Drive (appProperties bpm_concert_id, bpm_section_id, bpm_source_id), so the
two can be compared:
- in the record but not in Drive: someone deleted it there. The librarian is asked whether to make it again
  or drop it (find_missing, resolve), and nothing is updated until they answer.
- in Drive but not in the record: an update was cut short, or the concert was deleted here and kept in Drive.
  It is taken into the record (adopt) rather than made twice.

make_plan compares what is wanted with what exists. The same plan is shown to the librarian and carried out by
the worker, so an update only does what is left to do and can be run again at any time.
"""
import hashlib
import logging
import re

from flask import Blueprint, g, jsonify, request
from googleapiclient.errors import HttpError

import db
import drive_client
import google_auth
import part_names
import splits
from auth import (MANAGE_CONCERTS, connect_drive_message, drive_is_yours, in_band, requires_band)

log = logging.getLogger(__name__)
concerts_bp = Blueprint("concerts", __name__)

FULL_SCORE = "Full score"  # listed among a section's instruments, it gives the section the full score
MAXEMAILS = 200
MAX_PARTS = 10  # that one person plays in a section
MAX_MESSAGE = 2000
SAVE_EVERY = 5  # steps between saving progress

STOPPED_MESSAGE = "Something stopped this before it finished. Try again: it carries on from where it got to."
NO_DRIVE_MESSAGE = "Connect Google Drive first."
EMAIL = re.compile(r"[^\s@<>,;:\"()\[\]]+@[^\s@<>,;:\"()\[\].]+(?:\.[^\s@<>,;:\"()\[\].]+)+")


#queue the worker's task for a concert; set by pdf_endpoint, which owns the queue
def enqueue(concert_id):
    raise NotImplementedError


class ConcertError(Exception):
    """A failure with a message that is safe and useful to show the user."""


# ---- what is wanted ------------------------------------------------------------------------------------------

#the instrument a part or section name stands for, spelled the app's way: "French Horn 2" -> "Horn"
def canonical_instrument(name):
    if splits.name_key(name) == splits.name_key(FULL_SCORE):
        return FULL_SCORE
    base = splits.folder_instrument(name)
    known = part_names.instrument_named(base)
    return known.name if known else base


def file_instrument(f):
    props = f.get("appProperties", {})
    if props.get("bpm_kind") == "score":
        return FULL_SCORE
    return canonical_instrument(props.get("bpm_instrument") or f["name"])


#the part a file is, as its name gives it: "Trumpet 2"
def file_part(f):
    props = f.get("appProperties", {})
    return FULL_SCORE if props.get("bpm_kind") == "score" else props.get("bpm_instrument") or f["name"]


#a part name spelled the app's way: "trumpet 2" -> "Trumpet 2", "Eb horn" -> "Horn in E♭"
def tidy_part(name):
    instrument = part_names.instrument_named(canonical_instrument(name))
    if instrument is None:
        return FULL_SCORE if canonical_instrument(name) == FULL_SCORE else name
    read = part_names.parse_name(name)
    number = read["number"] and read["number"].capitalize()
    return part_names.part_name(instrument, read["key"], read["clef"], number, bool(read["key"]), bool(read["clef"]))


#whether a file is for someone who plays `chair`, both parts of one instrument. Whatever only one of them names
#does not tell them apart: "Trumpet 2" plays from "Trumpet" in a score with a single trumpet part, and "Trombone 1"
#from "Trombone 1 & 2"
def plays(chair, part):
    a, b = part_names.parse_name(chair), part_names.parse_name(part)
    for field in ("key", "clef"):
        if a[field] and b[field] and a[field] != b[field]:
            return False
    if not a["number"] or not b["number"]:
        return True
    return a["number"].lower() == b["number"].lower() or bool(
        set(re.findall(r"\d+", a["number"])) & set(re.findall(r"\d+", b["number"])))


#each section, less the people who get only their own part, followed by its chairs: a section for each part named
def with_chairs(sections):
    result = []
    for s in sections:
        chairs = {}
        for email in s["emails"]:
            for part in s["players"].get(email, []):
                chairs.setdefault(splits.name_key(part), (part, []))[1].append(email)
        result.append({**s, "emails": [e for e in s["emails"] if not s["players"].get(e)], "part": None, "parent": None})
        # the id follows from the part's name, so a chair keeps its folder as people come and go
        result += [{"id": f"{s['id']}-{hashlib.sha1(key.encode()).hexdigest()[:8]}", "name": part, "part": part,
                    "parent": s["id"], "instruments": [canonical_instrument(part)], "emails": emails}
                   for key, (part, emails) in sorted(chairs.items())]
    return result


def list_sections_with_chairs(auth0_sub, band_id):
    return with_chairs(db.list_sections(auth0_sub, band_id))


#{job id: [its files in Drive]}, the full score first and then the parts by name
def sources_by_job(service):
    by_job = {}
    for f in drive_client.list_job_files(service):
        by_job.setdefault(f.get("appProperties", {}).get("bpm_job_id"), []).append(f)
    for files in by_job.values():
        files.sort(key=lambda f: (f["appProperties"].get("bpm_kind") != "score", (f["appProperties"].get("bpm_name") or f["name"]).lower()))
    return by_job


def section_folder_name(section_name, concert_name):
    return f"{section_name} {concert_name}"


# ---- the record of what was made, and Drive --------------------------------------------------------------------

#take what Drive holds for the concert into the record, where the record has nothing or something now gone
def adopt(made, tree):
    present = {f["id"] for f in tree}
    made.setdefault("sections", {})

    def section(section_id):
        return made["sections"].setdefault(section_id, {"folder_id": None, "name": None, "files": {}, "shared": {}})

    for f in tree:
        props = f.get("appProperties", {})
        kind, section_id = props.get("bpm_kind"), props.get("bpm_section_id")
        if kind == "concert" and made.get("folder_id") not in present:
            made.update(folder_id=f["id"], name=f["name"])
        elif kind == "concert_section" and section_id and section(section_id)["folder_id"] not in present:
            # people it was shared with by hand are not ours to remove, so `shared` starts empty
            section(section_id).update(folder_id=f["id"], name=f["name"], shared={})
        elif kind == "concert_part" and section_id and props.get("bpm_source_id"):
            files = section(section_id)["files"]
            if files.get(props["bpm_source_id"], {}).get("id") not in present:
                files[props["bpm_source_id"]] = {"id": f["id"], "name": f["name"], "job": props.get("bpm_job_id"),
                                                 "instrument": props.get("bpm_instrument"),
                                                 "part": props.get("bpm_part")}
    return made


#who can open a section's folder, as far as we shared it: {email: permission id}
def still_shared(folder, item):
    permissions = {p["id"] for p in item.get("permissions", [])}
    return {email: pid for email, pid in folder["shared"].items() if pid in permissions}


#whether a copy's original was replaced when its score was opened again and changed (reopen.py), rather than lost
def was_replaced(sources, source_id, record):
    files = sources.get(record["job"], [])
    return (any(f["appProperties"].get("bpm_rev") for f in files)
            and source_id not in {f["id"] for f in files})


def wants_file(concert, section, source_id, record):
    return (record["job"] in concert["score_ids"]
            and splits.name_key(record["instrument"] or "") in {splits.name_key(i) for i in section["instruments"]}
            and (not section["part"] or not record.get("part") or plays(section["part"], record["part"]))
            and [section["id"], source_id] not in concert["dropped"])


#what an update would do. sections come from with_chairs. Changes concert["made"] only to match Drive (see adopt); saves nothing.
def make_plan(concert, sections, sources, tree, owner_email=None):
    made = adopt(concert["made"], tree)
    items = {f["id"]: f for f in tree}
    active = [s for s in sections if not {s["id"], s["parent"]} & set(concert["skip_sections"])]
    active_ids = {s["id"] for s in active}
    missing = []

    concert_gone = bool(made.get("folder_id")) and made["folder_id"] not in items
    if concert_gone:
        # everything was inside it, so one question covers the lot
        missing.append({"key": made["folder_id"], "kind": "concert", "name": made["name"]})

    plans, used = [], set()
    for section in active:
        folder = made["sections"].get(section["id"]) or {"folder_id": None, "name": None, "files": {}, "shared": {}}
        folder_gone = bool(folder["folder_id"]) and folder["folder_id"] not in items
        exists = bool(folder["folder_id"]) and not folder_gone
        wanted, no_part = {}, []
        instruments = {splits.name_key(i) for i in section["instruments"]}
        for job_id in concert["score_ids"]:
            named = matched = False  # the score has the instrument; it has this chair's part
            for f in sources.get(job_id, []):
                instrument, part = file_instrument(f), file_part(f)
                if splits.name_key(instrument) in instruments:
                    named = True
                    used.add(splits.name_key(instrument))
                    if section["part"] and not plays(section["part"], part):
                        continue
                    matched = True
                    if [section["id"], f["id"]] not in concert["dropped"]:
                        wanted[f["id"]] = {"name": f["appProperties"].get("bpm_name") or f["name"], "job": job_id, "instrument": instrument, "part": part}
            if named and not matched:
                no_part.append(job_id)
        # a copy whose original has gone from Drive stays while its score is in the concert
        keep = {source_id: r for source_id, r in folder["files"].items()
                if wants_file(concert, section, source_id, r) and not was_replaced(sources, source_id, r)}
        remove = [{"source": source_id, **r} for source_id, r in folder["files"].items() if source_id not in keep]
        if folder_gone and not concert_gone and (wanted or keep):
            missing.append({"key": folder["folder_id"], "kind": "section", "name": folder["name"]})
        elif exists and not concert_gone:
            missing += [{"key": r["id"], "kind": "file", "name": r["name"], "section": section["name"]}
                        for r in keep.values() if r["id"] not in items]
        present = {source_id: r for source_id, r in keep.items() if exists and r["id"] in items}

        item = items[folder["folder_id"]] if exists else {}
        shared = still_shared(folder, item)
        # someone the librarian added by hand in Drive needs nothing from us
        can_open = {*shared, (owner_email or "").lower(),
                    *((p.get("emailAddress") or "").lower() for p in item.get("permissions", []))}
        people = [{"email": email, "has_access": email in can_open} for email in section["emails"]]
        plans.append({
            "section": section, "folder": folder,
            "exists": exists, "rename": exists and folder["name"] != section_folder_name(section["name"], concert["name"]),
            "empty": not wanted and not present,
            "no_part": no_part,
            "present": present,
            "copy": [{"source": source_id, **f} for source_id, f in wanted.items() if source_id not in present],
            # copies made before the piece was renamed
            "rename_files": [{"source": source_id, "id": r["id"], "name": wanted[source_id]["name"]}
                             for source_id, r in present.items()
                             if source_id in wanted and r["name"] != wanted[source_id]["name"]],
            "remove": [r for r in remove if exists and r["id"] in items],
            "people": people,
            "unshare": {e: pid for e, pid in shared.items() if e not in section["emails"]},
        })

    # folders of sections that were deleted, switched off for this concert, or have nothing left in them
    names = {s["id"]: s["name"] for s in sections}
    emptied = {p["section"]["id"] for p in plans if p["exists"] and p["empty"]}
    remove_folders = [{"id": sid, "name": names.get(sid) or f["name"], "folder_id": f["folder_id"]}
                      for sid, f in made["sections"].items()
                      if (sid not in active_ids or sid in emptied) and f["folder_id"] in items]
    unassigned = sorted({file_instrument(f) for job_id in concert["score_ids"] for f in sources.get(job_id, [])
                         if splits.name_key(file_instrument(f)) not in used} - {FULL_SCORE})
    return {"missing": missing, "sections": plans, "remove_folders": remove_folders, "unassigned": unassigned,
            "folder_exists": made.get("folder_id") in items, "items": items,
            "rename": made.get("folder_id") in items and made["name"] != concert["name"]}


#forget what the librarian was asked about: it is made again by the next update, or left out of the concert
def resolve_missing(concert, missing, choices):
    made, skip, dropped = concert["made"], concert["skip_sections"], concert["dropped"]
    for item in missing:
        choice = choices[item["key"]]
        if item["kind"] == "concert":
            made.clear()
            continue
        for section_id, folder in list(made["sections"].items()):
            if item["kind"] == "section" and folder["folder_id"] == item["key"]:
                del made["sections"][section_id]
                if choice == "drop":
                    skip.append(section_id)
            elif item["kind"] == "file":
                for source_id, record in list(folder["files"].items()):
                    if record["id"] == item["key"]:
                        del folder["files"][source_id]
                        if choice == "drop":
                            dropped.append([section_id, source_id])


# ---- the worker ------------------------------------------------------------------------------------------------

#the user's Drive service, or None if Drive is not connected
def drive_service(auth0_sub):
    creds = google_auth.get_credentials(auth0_sub)
    return drive_client.build_service(creds) if creds is not None else None


class Update:
    """One run of the worker on a concert: it does the steps, counts them, and saves the record as it goes."""

    def __init__(self, concert, service):
        self.concert, self.service = concert, service
        self.made = concert["made"]
        self.done, self.total, self.problems = 0, 0, []

    def save(self):
        db.update_concert(self.concert["id"], ("working",), made=self.made, progress_done=self.done,
                          progress_total=self.total)

    def step(self):
        self.done += 1
        if self.done % SAVE_EVERY == 0:
            self.save()

    #run one step that may fail on its own; a problem is noted for the librarian and the rest carries on
    def attempt(self, description, action, *args):
        try:
            return action(self.service, *args)
        except HttpError as e:
            reasons = drive_client.error_reasons(e)
            if "storageQuotaExceeded" in reasons:
                raise ConcertError("Your Google Drive is full. Free some space, then update again.") from e
            # not the description or the error: they can hold a player's address
            log.warning("concert %s: %s refused: HTTP %s %s", self.concert["id"], action.__name__, e.resp.status,
                        sorted(filter(None, reasons)))
            self.problems.append(f"{description}{share_hint(reasons)}")
            return None
        finally:
            self.step()

    #take away everyone's access, then move a folder to the trash. (People can still open a shared folder
    #while it is in the trash, so trashing alone would not do.)
    def trash_folder(self, folder_id, permissions):
        for p in permissions:
            if p.get("role") != "owner":
                try:
                    drive_client.unshare(self.service, folder_id, p["id"])
                except HttpError as e:
                    # eg. access that comes from a folder the librarian shared by hand
                    log.warning("concert %s: could not unshare folder %s: %s", self.concert["id"], folder_id, e)
        drive_client.trash(self.service, folder_id)
        self.step()

    #every folder the app made for the concert
    def trash_everything(self):
        tree = drive_client.list_concert_files(self.service, self.concert["id"])
        folders = [f for f in tree if f["appProperties"].get("bpm_kind") in ("concert", "concert_section")]
        folders.sort(key=lambda f: f["appProperties"]["bpm_kind"] == "concert")  # the outer one last
        self.total = len(folders)
        for f in folders:
            self.trash_folder(f["id"], f.get("permissions", []))

    def sync(self, notify, message):
        concert, service = self.concert, self.service
        account = db.get_google_account(concert["auth0_sub"])
        plan = make_plan(concert, list_sections_with_chairs(concert["auth0_sub"], db.band_of(concert)), sources_by_job(service),
                         drive_client.list_concert_files(service, concert["id"]), account["google_email"])
        if plan["missing"]:
            raise ConcertError("Something was deleted in Google Drive. Choose what to do about it, then update again.")
        plans = [p for p in plan["sections"] if not p["empty"]]
        self.total = len(plan["remove_folders"]) + sum(
            1 + len(p["copy"]) + len(p["remove"]) + len(p["rename_files"]) + len(p["unshare"])
            + sum(not x["has_access"] for x in p["people"]) for p in plans)
        self.save()

        for f in plan["remove_folders"]:
            self.trash_folder(f["folder_id"], plan["items"][f["folder_id"]].get("permissions", []))
        for section_id in [s for s in self.made["sections"] if s not in {p["section"]["id"] for p in plans}]:
            del self.made["sections"][section_id]

        tags = {"bpm_concert_id": concert["id"]}
        if plans or plan["folder_exists"]:
            if not plan["folder_exists"]:
                creds = google_auth.get_credentials(concert["auth0_sub"])
                root_id = drive_client.ensure_root_folder(creds, account["root_folder_id"])
                if root_id != account["root_folder_id"]:
                    db.set_root_folder_id(concert["auth0_sub"], root_id)
                self.made["folder_id"] = drive_client.create_folder(
                    service, concert["name"], root_id, {**tags, "bpm_kind": "concert"})
            elif plan["rename"]:
                drive_client.rename(service, self.made["folder_id"], concert["name"])
            self.made["name"] = concert["name"]
            self.save()
        for p in plans:
            self.sync_section(p, tags, notify, message)

    def sync_section(self, p, tags, notify, message):
        service, section = self.service, p["section"]
        tags = {**tags, "bpm_section_id": section["id"]}
        name = section_folder_name(section["name"], self.concert["name"])
        folder = self.made["sections"].setdefault(section["id"], p["folder"])
        if not p["exists"]:
            folder.update(folder_id=drive_client.create_folder(
                service, name, self.made["folder_id"], {**tags, "bpm_kind": "concert_section"}), shared={}, files={})
        elif p["rename"]:
            drive_client.rename(service, folder["folder_id"], name)
        folder["name"] = name
        self.step()

        folder["files"] = {source_id: r for source_id, r in folder["files"].items()
                           if source_id in p["present"] or source_id in {x["source"] for x in p["remove"]}}
        for r in p["remove"]:
            drive_client.trash(service, r["id"])
            del folder["files"][r["source"]]
            self.step()
        for f in p["rename_files"]:
            drive_client.rename(service, f["id"], f["name"])
            folder["files"][f["source"]]["name"] = f["name"]
            self.step()
        for f in p["copy"]:
            copy_id = self.attempt(
                f"Could not copy “{f['name']}” for {section['name']}.", drive_client.copy_file, f["source"],
                f["name"], folder["folder_id"],
                {**tags, "bpm_kind": "concert_part", "bpm_source_id": f["source"], "bpm_job_id": f["job"],
                 "bpm_instrument": f["instrument"], "bpm_part": f["part"]})
            if copy_id:
                folder["files"][f["source"]] = {"id": copy_id, "name": f["name"], "job": f["job"],
                                                "instrument": f["instrument"], "part": f["part"]}

        # people last, so the music is there when Google's email arrives
        for email, permission_id in p["unshare"].items():
            drive_client.unshare(service, folder["folder_id"], permission_id)
            folder["shared"].pop(email, None)
            self.step()
        for person in p["people"]:
            if not person["has_access"]:
                permission_id = self.attempt(
                    f"Could not share {section['name']} with {person['email']}.", drive_client.share,
                    folder["folder_id"], person["email"], notify, message)
                if permission_id:
                    folder["shared"][person["email"]] = permission_id
                    self.save()  # each time: access we have no record of could not be taken away later
        self.save()


#why Google would not share with an address, where we can say something useful
def share_hint(reasons):
    if "invalidSharingRequest" in reasons:
        return " Check the address. One without a Google account can only be added with an email."
    if "sharingRateLimitExceeded" in reasons:
        return " Google limits how many people you can share with in a day. Update again tomorrow."
    return ""


#run the task stored on a concert; never raises, so it can't stop the worker
def run_task(concert_id):
    # only the first run of a repeated task claims the concert
    if not db.update_concert(concert_id, ("queued",), status="working", progress_done=0, progress_total=None):
        log.info("concert %s: task skipped", concert_id)
        return
    concert = db.get_concert(concert_id)
    task = concert["task"] or {}
    update = None
    try:
        service = drive_service(concert["auth0_sub"])
        if service is None:
            raise ConcertError(NO_DRIVE_MESSAGE)
        update = Update(concert, service)
        if task.get("action") == "sync":
            update.sync(task.get("notify", False), task.get("message"))
            db.update_concert(concert_id, ("working",), status="done", task=None, made=update.made, error=None,
                              problems=update.problems, synced_at=db._now())
        else:
            update.trash_everything()
            if task.get("action") == "delete":
                db.delete_concert(concert_id, ("working",))
            else:
                db.update_concert(concert_id, ("working",), status="draft", task=None, made={}, error=None,
                                  problems=[], synced_at=None)
        log.info("concert %s: %s finished, %d steps", concert_id, task.get("action"), update.done)
    except Exception as e:
        log.exception("concert %s failed", concert_id)
        if isinstance(e, ConcertError):
            message = str(e)
        elif google_auth.disconnect_if_revoked(e, concert["auth0_sub"]):
            message = google_auth.DRIVE_REVOKED_MESSAGE
        else:
            message = "Google Drive did not answer as expected. Try again: it carries on from where it got to."
        try:
            db.update_concert(concert_id, ("working",), status="error", task=None, error=message,
                              problems=update.problems if update else [], made=concert["made"])
        except Exception:
            log.exception("could not record the failure of concert %s", concert_id)


#concerts whose work was cut short: all of them after a restart, or those not touched since `cutoff`
def fail_stuck(cutoff=None):
    for concert_id, updated_at in db.busy_concerts():
        if cutoff is None or updated_at < cutoff:
            if db.update_concert(concert_id, db.BUSY_CONCERT, status="error", task=None, error=STOPPED_MESSAGE):
                log.warning("concert %s was stuck and has failed", concert_id)


# ---- the API ---------------------------------------------------------------------------------------------------

def _error(code, description, status, **extra):
    return jsonify({"code": code, "description": description, **extra}), status


def _busy():
    return _error("busy", "This concert is being updated in Drive. Wait for it to finish.", 409)


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


#run f(service) for the caller; returns (result, None), or (None, a response saying why Drive can't be used)
def _with_drive(f):
    try:
        service = drive_service(g.owner)
        if service is None:
            return None, _error("drive_not_connected", connect_drive_message(), 409)
        return f(service), None
    except Exception as e:
        if google_auth.disconnect_if_revoked(e, g.owner):
            return None, _error("drive_not_connected", connect_drive_message(google_auth.DRIVE_REVOKED_MESSAGE), 409)
        log.exception("reading Drive for concerts failed")
        return None, _error("drive_error", "Could not read Google Drive. Try again.", 502)


#a link to a folder in the band's Drive, for the person whose Drive it is: it wouldn't open for anyone else
def _folder_url(folder_id):
    return drive_client.folder_url(folder_id) if folder_id and drive_is_yours() else None


#the addresses in a list or in pasted text ("Ann <ann@x.org>, bob@x.org"), and what could not be read as one
def parse_emails(value):
    if isinstance(value, list):
        value = "\n".join(str(v) for v in value)
    found, bad = [], []
    for chunk in re.split(r"[,;\n\r]+", value if isinstance(value, str) else ""):
        named = re.search(r"<([^<>]*)>\s*$", chunk)
        for word in [named.group(1).strip()] if named else chunk.split():
            if len(word) <= 254 and EMAIL.fullmatch(word):
                found.append(word.lower())
            else:
                bad.append(word)
    return list(dict.fromkeys(found)), bad


def _name_problem(name, others, own_id, what):
    if not name:
        return _error("no_name", f"Give the {what} a name.", 400)
    if any(o["id"] != own_id and splits.name_key(o["name"]) == splits.name_key(name) for o in others):
        return _error("name_taken", f"You already have a {what} called “{name}”.", 409)
    return None


def section_json(section):
    return {**{k: section[k] for k in ("id", "name", "instruments", "emails", "players")},
            "chairs": [{k: c[k] for k in ("id", "name", "emails")} for c in with_chairs([section])[1:]]}


@concerts_bp.route("/sections", methods=["GET"])
@requires_band(MANAGE_CONCERTS)
def list_sections():
    return jsonify([section_json(s) for s in db.list_sections(g.owner, g.band["id"])])


#the fields of a section from the request, or a response saying what is wrong with them
def _section_fields(own_id=None):
    body = _body()
    name = splits.clean_name(body.get("name"))
    problem = _name_problem(name, db.list_sections(g.owner, g.band["id"]), own_id, "section")
    if problem:
        return None, problem
    instruments = body.get("instruments")
    if not isinstance(instruments, list):
        instruments = []
    names = [canonical_instrument(splits.clean_name(i)) for i in instruments if splits.clean_name(i)]
    instruments = list({splits.name_key(i): i for i in names}.values())
    if not instruments:
        return None, _error("no_instruments", "Choose at least one instrument for this section.", 400)
    emails, bad = parse_emails(body.get("emails"))
    if bad:
        return None, _error("bad_emails", f"Not an email address: {', '.join(bad[:5])}", 400, emails=bad)
    if len(emails) > MAXEMAILS:
        return None, _error("too_many_emails", f"A section can have up to {MAXEMAILS} addresses.", 400)
    players, problem = _players(body.get("players"), emails, instruments, name)
    if problem:
        return None, problem
    return {"name": name, "instruments": instruments, "emails": emails, "players": players}, None


#who gets only their own part: {email: [part, ...]} for addresses in the section, or a response saying what is wrong
def _players(value, emails, instruments, section_name):
    players = {}
    allowed = {splits.name_key(i) for i in instruments}
    for email, parts in value.items() if isinstance(value, dict) else ():
        email = email.strip().lower()
        if email not in emails or not isinstance(parts, list):
            continue  # someone taken out of the list
        named = {splits.name_key(p): p for p in (tidy_part(splits.clean_name(p)) for p in parts if splits.clean_name(p))}
        for part in named.values():
            if splits.name_key(canonical_instrument(part)) not in allowed:
                return None, _error("bad_part", f"“{part}” for {email} is not one of the parts {section_name} gets.", 400)
        if len(named) > MAX_PARTS:
            return None, _error("too_many_parts", f"{email} can have up to {MAX_PARTS} parts.", 400)
        if named:
            players[email] = list(named.values())
    return players, None


@concerts_bp.route("/sections", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def create_section():
    fields, problem = _section_fields()
    if problem:
        return problem
    return jsonify(section_json(db.get_section(db.create_section(g.owner, band_id=g.band["id"], **fields)))), 201


@concerts_bp.route("/sections/<string:section_id>", methods=["PUT"])
@requires_band(MANAGE_CONCERTS)
def update_section(section_id):
    if in_band(db.get_section(section_id)) is None:
        return _error("not_found", "Section not found", 404)
    fields, problem = _section_fields(section_id)
    if problem:
        return problem
    db.update_section(section_id, **fields)
    return jsonify(section_json(db.get_section(section_id)))


#its folders stay in Drive, still shared, until each concert is updated
@concerts_bp.route("/sections/<string:section_id>", methods=["DELETE"])
@requires_band(MANAGE_CONCERTS)
def delete_section(section_id):
    if in_band(db.get_section(section_id)) is None:
        return _error("not_found", "Section not found", 404)
    db.delete_section(section_id)
    return jsonify({"deleted": True})


def concert_json(concert):
    folder_id = concert["made"].get("folder_id")
    return {
        **{k: concert[k] for k in ("id", "name", "status", "score_ids", "skip_sections", "problems", "error",
                                   "progress_done", "progress_total", "synced_at", "created_at")},
        "busy": concert["status"] in db.BUSY_CONCERT,
        "action": (concert["task"] or {}).get("action"),
        "dropped_count": len(concert["dropped"]),
        "in_drive": bool(folder_id),
        "folder_url": _folder_url(folder_id),
    }


def plan_json(plan, concert, sources):
    titles = {}
    for job_id in concert["score_ids"]:
        job = db.get_job(job_id)
        titles[job_id] = re.sub(r"\.(pdf|zip)$", "", job["filename"], flags=re.IGNORECASE) if job else "Unknown score"
    return {
        "missing": plan["missing"],
        "unassigned": plan["unassigned"],
        "rename": plan["rename"] or any(p["rename"] and not p["empty"] for p in plan["sections"]),
        "remove_folders": [f["name"] for f in plan["remove_folders"]],
        # a score whose files have gone from Drive cannot be copied any more
        "scores": [{"job_id": j, "title": titles[j], "in_drive": bool(sources.get(j))} for j in concert["score_ids"]],
        "sections": [{
            "id": p["section"]["id"], "name": p["section"]["name"], "empty": p["empty"],
            "in_drive": p["exists"],
            "folder_url": _folder_url(p["folder"]["folder_id"]) if p["exists"] else None,
            "copied": [r["name"] for r in p["present"].values()],
            "to_copy": [f["name"] for f in p["copy"]],
            "to_remove": [r["name"] for r in p["remove"]],
            "to_rename": [f["name"] for f in p["rename_files"]],
            "people": p["people"],
            # scores that have the instrument, but not this player's part of it
            "no_part": [titles[j] for j in p["no_part"]],
            "to_unshare": sorted(p["unshare"]),
        } for p in plan["sections"]],
    }


#the plan for a concert as Drive is now: (plan, sources), or a response saying why Drive can't be read
def _read_plan(concert):
    def read(service):
        sources = sources_by_job(service)
        plan = make_plan(concert, list_sections_with_chairs(g.owner, g.band["id"]), sources,
                         drive_client.list_concert_files(service, concert["id"]),
                         (db.get_google_account(g.owner) or {}).get("google_email"))
        return plan, sources
    return _with_drive(read)


@concerts_bp.route("/concerts", methods=["GET"])
@requires_band(MANAGE_CONCERTS)
def list_concerts():
    return jsonify([concert_json(c) for c in db.list_concerts(g.owner, g.band["id"])])


#the caller's scores among these job ids, without repeats; None if any is not a saved score of theirs
def _checked_scores(ids):
    if not isinstance(ids, list) or not all(isinstance(i, str) and i for i in ids):
        return None
    ids = list(dict.fromkeys(ids))
    for job_id in ids:
        job = in_band(db.get_job(job_id))
        if job is None or job["status"] != "done":
            return None
    return ids


def _bad_scores():
    return _error("bad_scores", "One of these scores is not saved in this band.", 400)


@concerts_bp.route("/concerts", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def create_concert():
    body = _body()
    name = splits.clean_name(body.get("name"))
    problem = _name_problem(name, db.list_concerts(g.owner, g.band["id"]), None, "concert")
    if problem:
        return problem
    score_ids = _checked_scores(body.get("score_ids", []))
    if score_ids is None:
        return _bad_scores()
    return jsonify(concert_json(db.get_concert(db.create_concert(g.owner, name, band_id=g.band["id"], score_ids=score_ids)))), 201


def _concert_not_found():
    return _error("not_found", "Concert not found", 404)


#a concert, and (unless it is being worked on) how it compares with Drive
@concerts_bp.route("/concerts/<string:concert_id>", methods=["GET"])
@requires_band(MANAGE_CONCERTS)
def get_concert(concert_id):
    concert = in_band(db.get_concert(concert_id))
    if concert is None:
        return _concert_not_found()
    if concert["status"] in db.BUSY_CONCERT:
        return jsonify({**concert_json(concert), "plan": None})
    result, problem = _read_plan(concert)
    if problem:
        return problem
    return jsonify({**concert_json(concert), "plan": plan_json(result[0], concert, result[1])})


#change any of: name, score_ids, skip_sections; put_back: true forgets which files were left out
@concerts_bp.route("/concerts/<string:concert_id>", methods=["PUT"])
@requires_band(MANAGE_CONCERTS)
def update_concert(concert_id):
    concert = in_band(db.get_concert(concert_id))
    if concert is None:
        return _concert_not_found()
    body, fields = _body(), {}
    if "name" in body:
        fields["name"] = splits.clean_name(body["name"])
        problem = _name_problem(fields["name"], db.list_concerts(g.owner, g.band["id"]), concert_id, "concert")
        if problem:
            return problem
    if "score_ids" in body:
        fields["score_ids"] = _checked_scores(body["score_ids"])
        if fields["score_ids"] is None:
            return _bad_scores()
    if "skip_sections" in body:
        skip = body["skip_sections"]
        if not isinstance(skip, list) or not all(isinstance(s, str) for s in skip):
            return _error("bad_sections", "skip_sections must be a list of section ids.", 400)
        fields["skip_sections"] = list(dict.fromkeys(skip))
    if body.get("put_back") is True:
        fields["dropped"] = []
    if not db.update_concert(concert_id, db.IDLE_CONCERT, **fields):
        return _busy()
    return jsonify(concert_json(db.get_concert(concert_id)))


#queue the worker for a concert that is not already busy
def _start(concert_id, task):
    if not db.update_concert(concert_id, db.IDLE_CONCERT, status="queued", task=task, error=None, problems=[],
                             progress_done=None, progress_total=None):
        return _busy()
    try:
        enqueue(concert_id)
    except Exception:
        log.exception("could not queue concert %s", concert_id)
        db.update_concert(concert_id, ("queued",), status="error", task=None, error="Could not start. Try again.")
        return _error("not_started", "Could not start. Try again.", 502)
    return jsonify(concert_json(db.get_concert(concert_id))), 202


#bring Drive up to date in the background. Body: {"notify": email new people a link, "message": to go with it}
@concerts_bp.route("/concerts/<string:concert_id>/sync", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def sync_concert(concert_id):
    concert = in_band(db.get_concert(concert_id))
    if concert is None:
        return _concert_not_found()
    if concert["status"] in db.BUSY_CONCERT:
        return _busy()
    result, problem = _read_plan(concert)
    if problem:
        return problem
    if result[0]["missing"]:
        return _error("missing_in_drive", "Something was deleted in Google Drive. Choose what to do about it first.",
                      409, missing=result[0]["missing"])
    body = _body()
    message = body.get("message") if isinstance(body.get("message"), str) else ""
    return _start(concert_id, {"action": "sync", "notify": body.get("notify") is True,
                               "message": message.strip()[:MAX_MESSAGE]})


#answer what to do about things deleted in Drive. Body: {"choices": {key: "recreate" or "drop"}}, a choice for
#everything the plan lists as missing. Dropping the concert's own folder deletes the concert here
@concerts_bp.route("/concerts/<string:concert_id>/resolve", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def resolve_concert(concert_id):
    concert = in_band(db.get_concert(concert_id))
    if concert is None:
        return _concert_not_found()
    if concert["status"] in db.BUSY_CONCERT:
        return _busy()
    result, problem = _read_plan(concert)
    if problem:
        return problem
    missing, choices = result[0]["missing"], _body().get("choices")
    if not isinstance(choices, dict) or any(choices.get(m["key"]) not in ("recreate", "drop") for m in missing):
        return _error("choices_needed", "Choose what to do about everything that is missing.", 400, missing=missing)
    if any(m["kind"] == "concert" and choices[m["key"]] == "drop" for m in missing):
        if not db.delete_concert(concert_id, db.IDLE_CONCERT):
            return _busy()
        return jsonify({"deleted": True})
    resolve_missing(concert, missing, choices)
    if not db.update_concert(concert_id, db.IDLE_CONCERT, made=concert["made"], dropped=concert["dropped"],
                             skip_sections=concert["skip_sections"]):
        return _busy()
    return jsonify(concert_json(db.get_concert(concert_id)))


#move the concert's folders in Drive to the trash and end the players' access, but keep the concert here
@concerts_bp.route("/concerts/<string:concert_id>/clean", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def clean_concert(concert_id):
    if in_band(db.get_concert(concert_id)) is None:
        return _concert_not_found()
    if db.get_google_account(g.owner) is None:
        return _error("drive_not_connected", connect_drive_message(), 409)
    return _start(concert_id, {"action": "clean"})


#delete the concert. ?drive=trash also moves its folders in Drive to the trash; ?drive=keep leaves them, shared
@concerts_bp.route("/concerts/<string:concert_id>", methods=["DELETE"])
@requires_band(MANAGE_CONCERTS)
def delete_concert(concert_id):
    concert = in_band(db.get_concert(concert_id))
    if concert is None:
        return _concert_not_found()
    drive = request.args.get("drive")
    if drive not in ("trash", "keep"):
        return _error("choice_needed", "Say whether to keep or trash the folders in Drive.", 400)
    if drive == "trash" and concert["made"].get("folder_id"):
        if db.get_google_account(g.owner) is None:
            return _error("drive_not_connected", connect_drive_message(), 409)
        return _start(concert_id, {"action": "delete"})
    if not db.delete_concert(concert_id, db.IDLE_CONCERT):
        return _busy()
    return jsonify({"deleted": True})


#concert folders in Drive that no concert here goes with, eg. one that was deleted here and kept in Drive
@concerts_bp.route("/concert-folders", methods=["GET"])
@requires_band(MANAGE_CONCERTS)
def list_leftovers():
    folders, problem = _with_drive(drive_client.list_concert_folders)
    if problem:
        return problem
    return jsonify([{"id": f["appProperties"]["bpm_concert_id"], "name": f["name"], "url": f.get("webViewLink")}
                    for f in folders if f["appProperties"].get("bpm_concert_id")
                    and db.get_concert(f["appProperties"]["bpm_concert_id"]) is None])


#bring back a concert from its folder in Drive. Body: {"trash": true} brings it back only to delete it with its
#folders, which the worker then does as for any concert
@concerts_bp.route("/concert-folders/<string:concert_id>", methods=["POST"])
@requires_band(MANAGE_CONCERTS)
def restore_concert(concert_id):
    if not re.fullmatch(r"[0-9a-f]{32}", concert_id) or db.get_concert(concert_id) is not None:
        return _concert_not_found()
    tree, problem = _with_drive(lambda service: drive_client.list_concert_files(service, concert_id))
    if problem:
        return problem
    folder = next((f for f in tree if f["appProperties"].get("bpm_kind") == "concert"), None)
    if folder is None:
        return _concert_not_found()
    made = adopt({}, tree)
    trash = _body().get("trash") is True
    name = splits.clean_name(folder["name"]) or "Concert"
    if not trash:
        taken = {splits.name_key(c["name"]) for c in db.list_concerts(g.owner, g.band["id"])}
        name = next(n for n in (name, *(f"{name} ({i})" for i in range(2, 1000))) if splits.name_key(n) not in taken)
        # who the app shared each folder with is not tagged in Drive: match the sections' own lists
        permissions = {f["id"]: f.get("permissions", []) for f in tree}
        emails = {s["id"]: set(s["emails"]) for s in list_sections_with_chairs(g.owner, g.band["id"])}
        for section_id, section in made["sections"].items():
            section["shared"] = {p["emailAddress"].lower(): p["id"] for p in permissions.get(section["folder_id"], [])
                                 if (p.get("emailAddress") or "").lower() in emails.get(section_id, ())
                                 and p.get("role") != "owner"}
    jobs = dict.fromkeys(r["job"] for s in made["sections"].values() for r in s["files"].values())
    db.create_concert(g.owner, name, concert_id=concert_id, band_id=g.band["id"], made=made, status="done",
                      score_ids=[j for j in jobs if j and in_band(db.get_job(j)) is not None])
    if trash:
        return _start(concert_id, {"action": "delete"})
    return jsonify(concert_json(db.get_concert(concert_id))), 201

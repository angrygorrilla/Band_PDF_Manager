"""Moving a band to another person's Google Drive, for when the person whose Drive it is in leaves.

An admin of the band who has connected a Drive of their own starts it, so nobody is given a band's files without
asking. The files are copied; the originals stay with the person who had them.

The app may open a file only through the connection that made it (the drive.file scope), so Drive can't copy from one
person to the other: each file is downloaded with the old connection and uploaded with the new one.

1. Copy every score's folder. A copy is tagged with the move's id and its original's, so a run that is cut short, or
   tried again, carries on with what is missing. Nothing that people see has changed yet.
2. Check that every file has a copy with the same contents.
3. Hand over the records (scores, sections, concerts), and last the band itself. Once this has begun it can only be
   finished, not called off.
4. Take the app's tags off the originals: they are plain files from then on.

Scores and concerts can't be changed while a move runs (auth.band_frozen), or nothing would be sure to be copied.
Concert folders are not copied: they are shared with people, so they are made and shared again only when somebody
presses "Update Drive". Files that had only been added from the old owner's Drive (import_scores.py) become a folder of
the app's own copies, like a score that came as a zipped folder.

The band keeps its move while there is one: move_status is queued, working or error, and move holds the rest.
"""
import logging
import os
import tempfile
import time

from google.auth.exceptions import RefreshError
from googleapiclient.errors import HttpError

import db
import drive_client
import google_auth

log = logging.getLogger(__name__)

# Cloud Tasks waits 30 minutes for a task; a longer move is taken up by another one
RUN_SECONDS = 20 * 60
ALL = 100_000  # jobs in one band
TAGS = ("bpm_job_id", "bpm_kind", "bpm_instrument", "bpm_name", "bpm_rev", "bpm_move_id", "bpm_source_id")
STOPPED_MESSAGE = "Something stopped the move before it finished. Try again: it carries on from where it got to."


#queue the worker's task for a band; set by pdf_endpoint, which owns the queue
def enqueue(band_id):
    raise NotImplementedError


class MoveError(Exception):
    """A failure with a message that is safe and useful to show the user."""


class Stopped(Exception):
    """Another run has taken over, or the move was given up on."""


#why a move can't run while the band is being worked on, or None
def busy_reason(sub, band_id):
    if any(j["status"] in ("awaiting_file", *db.UNFINISHED_STATUSES) for j in db.list_jobs(sub, ALL, band_id)):
        return "A score is being uploaded, read or saved. Wait for it to finish, then try again."
    if any(c["status"] in db.BUSY_CONCERT for c in db.list_concerts(sub, band_id)):
        return "A concert is being updated in Drive. Wait for it to finish, then try again."
    return None


#whether two people have connected the same Drive
def same_drive(a, b):
    return any(a[k] and a[k] == b[k] for k in ("google_email", "root_folder_id"))


#a person's Drive, and what the app has saved there for scores; MoveError if it can't be used
def _open(sub, whose):
    creds = google_auth.get_credentials(sub)
    if creds is None:
        raise MoveError(f"{whose} Google Drive isn't connected. Connect it, then try again.")
    service = drive_client.build_service(creds)
    try:
        return creds, service, drive_client.list_saved(service)
    except RefreshError as e:
        if google_auth.disconnect_if_revoked(e, sub):
            raise MoveError(f"{whose} Google Drive access has expired or was removed. Connect it again, then try again.") from e
        raise


def _tag(f, name):
    return f.get("appProperties", {}).get(name)


def _kind(files, *kinds):
    return [f for f in files if _tag(f, "bpm_kind") in kinds]


class Move:
    def __init__(self, band):
        self.band_id, self.move = band["id"], band["move"]
        self.old_sub, self.old_email = band["drive_sub"], band["drive_email"]
        self.new_sub, self.new_email = self.move["to_sub"], self.move["to_email"]
        self.stop_at = time.monotonic() + RUN_SECONDS

    def save(self, status="working", **changes):
        self.move = {**self.move, **changes}
        if not db.update_band_move(self.band_id, ("working",), status, self.move):
            raise Stopped()

    #do as much as there is time for; returns whether it is finished
    def run(self):
        _, old, in_old = _open(self.old_sub, f"{self.old_email}'s")
        creds, new, in_new = _open(self.new_sub, "Your")
        if reason := busy_reason(self.old_sub, self.band_id):
            raise MoveError(reason)
        # after a hand-over that was cut short some are the new owner's already
        jobs = {j["id"]: j for sub in (self.old_sub, self.new_sub) for j in db.list_jobs(sub, ALL, self.band_id)}
        originals = [f for f in in_old if _tag(f, "bpm_job_id") in jobs]
        self.forget_earlier(new, in_new, jobs, {f["id"] for f in originals})
        if not self.copy(creds, old, new, jobs, originals, in_new):
            return False
        copies, folders = self.check(new, originals)
        self.hand_over(copies, folders)
        try:
            # every tag, so the originals aren't counted as the band's if it is moved back one day
            drive_client.set_tags(old, {f["id"]: dict.fromkeys(TAGS) for f in originals})
        except Exception:
            log.exception("band %s moved, but the originals kept their tags", self.band_id)
        return True

    #files of this band's scores left in the new Drive by an earlier move away from it are no longer the app's
    def forget_earlier(self, service, files, jobs, originals):
        old = [f["id"] for f in files if _tag(f, "bpm_job_id") in jobs and _tag(f, "bpm_move_id") != self.move["id"]
               and f["id"] not in originals]
        drive_client.set_tags(service, {i: dict.fromkeys(TAGS) for i in old})

    def mine(self, files):
        return [f for f in files if _tag(f, "bpm_move_id") == self.move["id"]]

    def copy(self, creds, old, new, jobs, originals, in_new):
        mine = self.mine(in_new)
        sources = {f["id"]: f for f in _kind(originals, "score", "part")}
        # what was copied before: whole, and still like its original. Anything else is made again, or not wanted
        have = {}
        for f in _kind(mine, "score", "part"):
            source = sources.get(_tag(f, "bpm_source_id"))
            if source and source["id"] not in have and f.get("md5Checksum") == source.get("md5Checksum"):
                have[source["id"]] = f
            else:
                drive_client.trash(new, f["id"])
        self.save(done=len(have), total=len(sources))

        # the folder of each score, and in it those for instruments. One that holds copies comes before an empty one,
        # which is left when Drive makes a folder but its answer is lost
        used = {p for f in have.values() for p in f.get("parents", [])}
        made = sorted(_kind(mine, "job", "instrument"), key=lambda f: f["id"] not in used)
        folders = {}
        for f in made:
            key = _tag(f, "bpm_job_id") if _tag(f, "bpm_kind") == "job" else _tag(f, "bpm_source_id")
            folders.setdefault(key, f["id"])
        instruments = {f["id"]: f for f in _kind(originals, "instrument")}
        root_id = None
        for source in sorted(sources.values(), key=lambda f: (_tag(f, "bpm_job_id"), f["name"])):
            if source["id"] in have:
                continue
            if time.monotonic() > self.stop_at:
                return False
            job_id = _tag(source, "bpm_job_id")
            tags = {"bpm_job_id": job_id, "bpm_move_id": self.move["id"]}
            if job_id not in folders:
                root_id = root_id or self.root(creds)
                folders[job_id] = drive_client.create_folder(new, os.path.splitext(jobs[job_id]["filename"])[0], root_id,
                                                             {**tags, "bpm_kind": "job"})
            parent = folders[job_id]
            inside = next((instruments[p] for p in source.get("parents", []) if p in instruments), None)
            if inside:
                if inside["id"] not in folders:
                    folders[inside["id"]] = drive_client.create_folder(
                        new, inside["name"], parent, {**tags, "bpm_kind": "instrument", "bpm_source_id": inside["id"]})
                parent = folders[inside["id"]]
            self.copy_file(old, new, source, parent)
            self.save(done=self.move["done"] + 1)
        return True

    def root(self, creds):
        account = db.get_google_account(self.new_sub)
        root_id = drive_client.ensure_root_folder(creds, account["root_folder_id"])
        if root_id != account["root_folder_id"]:
            db.set_root_folder_id(self.new_sub, root_id)
        return root_id

    def copy_file(self, old, new, source, parent):
        tags = {k: v for k, v in source["appProperties"].items() if k in TAGS}
        handle, path = tempfile.mkstemp(suffix=".pdf")
        try:
            with os.fdopen(handle, "wb") as out:
                drive_client.download(old, source["id"], out)
            drive_client.upload_file(new, path, tags.get("bpm_name") or source["name"], parent,
                                     {**tags, "bpm_move_id": self.move["id"], "bpm_source_id": source["id"]})
        finally:
            os.remove(path)

    #every file must have a copy with the same contents. Returns {original: copy} and {job id: its folder}
    def check(self, new, originals):
        mine = self.mine(drive_client.list_saved(new))
        copies = {_tag(f, "bpm_source_id"): f for f in _kind(mine, "score", "part")}
        for f in _kind(originals, "score", "part"):
            if f["id"] not in copies or copies[f["id"]].get("md5Checksum") != f.get("md5Checksum"):
                raise MoveError(f"“{f['name']}” did not arrive whole. Try again: only what is missing is copied.")
        used = {p for f in copies.values() for p in f.get("parents", [])}
        folders = {}
        for f in sorted(_kind(mine, "job"), key=lambda f: f["id"] not in used):
            folders.setdefault(_tag(f, "bpm_job_id"), f["id"])
        return {source: f["id"] for source, f in copies.items()}, folders

    def hand_over(self, copies, folders):
        band, member = db.get_band(self.band_id), db.get_band_member(self.band_id, db.user_id(self.new_email))
        if not self.move.get("switching"):
            if band["deleted_at"] or not member or member["role"] != db.BAND_ADMIN:
                raise MoveError("You aren't an admin of this band any more, so it was not moved.")
            if reason := busy_reason(self.old_sub, self.band_id):
                raise MoveError(reason)
        self.save(switching=True)
        for job in db.list_jobs(self.old_sub, ALL, self.band_id):
            changes = {"drive_folder_id": folders.get(job["id"])}
            if job.get("imported"):
                # its copies are the app's own now, but there is still no split to change: as for a zipped folder
                changes.update(imported=None, filename=os.path.splitext(job["filename"])[0] + ".zip")
            db.hand_over("jobs", job["id"], self.new_sub, self.band_id, **changes)
        for section in db.list_sections(self.old_sub, self.band_id):
            db.hand_over("sections", section["id"], self.new_sub, self.band_id)
        for concert in db.list_concerts(self.old_sub, self.band_id):
            dropped = [[section_id, copies[source]] for section_id, source in concert["dropped"] if source in copies]
            db.hand_over("concerts", concert["id"], self.new_sub, self.band_id, status="draft", made={}, dropped=dropped,
                         task=None, problems=[], error=None, synced_at=None)
        db.finish_band_move(self.band_id, self.new_sub, self.new_email)


#run the worker's task for a band; never raises, so it can't stop the worker
def run_task(band_id):
    band = db.get_band(band_id)
    # only the first run of a repeated task claims the move
    if band is None or not band["move"] or not db.update_band_move(band_id, ("queued",), "working", band["move"]):
        log.info("band %s: move task skipped", band_id)
        return
    move = Move(band)
    try:
        if move.run():
            log.info("band %s moved, %d files", band_id, move.move["total"])
        else:
            move.save("queued")
            enqueue(band_id)
            log.info("band %s: %d of %d files copied so far", band_id, move.move["done"], move.move["total"])
    except Stopped:
        log.warning("band %s: this run of the move was given up on", band_id)
    except Exception as e:
        log.exception("moving band %s failed", band_id)
        if isinstance(e, MoveError):
            message = str(e)
        elif isinstance(e, HttpError) and "storageQuotaExceeded" in drive_client.error_reasons(e):
            message = "Your Google Drive is full. Free some space, then try again."
        else:
            message = "Google Drive did not answer as expected. Try again: it carries on from where it got to."
        try:
            db.update_band_move(band_id, db.BUSY_MOVE, "error", {**move.move, "error": message})
        except Exception:
            log.exception("could not record the failure of moving band %s", band_id)


#moves whose work was cut short: all of them after a restart, or those not touched since `cutoff`
def fail_stuck(cutoff=None):
    for band in db.busy_band_moves():
        if cutoff is None or band["move"]["updated_at"] < cutoff:
            if db.update_band_move(band["id"], db.BUSY_MOVE, "error", {**band["move"], "error": STOPPED_MESSAGE}):
                log.warning("moving band %s was stuck and has failed", band["id"])


#what was copied so far for a move that is called off goes to the trash of the Drive it went to
def trash_copies(move):
    creds = google_auth.get_credentials(move["to_sub"])
    if creds is None:
        return
    service = drive_client.build_service(creds)
    for f in _kind(drive_client.list_saved(service), "job"):
        if _tag(f, "bpm_move_id") == move["id"]:
            drive_client.trash(service, f["id"])

"""Adding a score that is already in the user's Google Drive, without the app having made it.

The librarian chooses the score's files in Google's file picker. The app asks only for the drive.file permission,
so it can open just what was chosen: a chosen folder tells us its name, but not what is in it.

- scan reads the chosen files' names and folders, and suggests which part each one is (file_names.py)
- add makes a finished job for the score and tags the files (appProperties) as the app tags its own, so the list
  of scores and concerts find them. The files are not moved, renamed or copied, and removing the score from the
  app only takes the tags off again.
"""
import logging

from flask import Blueprint, g, jsonify, request
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.errors import HttpError

import db
import drive_client
import file_names
import google_auth
import splits
from auth import MANAGE_SCORES, drive_is_yours, requires_band

log = logging.getLogger(__name__)
import_bp = Blueprint("import_scores", __name__)

MAX_FILES = 200
TITLE_MAX = 120
TAG_BYTES = 124  # Google's limit on a tag's name and value together
TAGS = ("bpm_job_id", "bpm_kind", "bpm_instrument", "bpm_name")

NOT_PDF = "Not a PDF"
MANAGED = "Already in the app"
MADE_FOR_CONCERT = "A copy made for a concert"
READ_ONLY = "You can’t edit this file, so the app can’t keep track of it. Make a copy in your own Drive"


def _error(code, description, status=400):
    return jsonify({"code": code, "description": description}), status


def _not_your_drive():
    """The error for someone whose own Drive isn't the band's, or None. Google's picker shows them only their own
    files, which the app couldn't open as the person whose Drive it uses."""
    if drive_is_yours():
        return None
    return _error("not_your_drive", f"Only {g.band['drive_email']} can add files that are in Drive already, because this "
                                    "band's scores are in their Drive. You can upload the score instead.", 409)


def _drive_error(e):
    if google_auth.disconnect_if_revoked(e, g.auth0_sub):
        return _error("drive_not_connected", google_auth.DRIVE_REVOKED_MESSAGE, 409)
    log.exception("reading or tagging chosen Drive files failed")
    return _error("drive_error", "Could not use your Google Drive. Try again.", 502)


def _ids(value):
    """The list of Drive ids sent by the browser, each once; None if it is not one."""
    if not isinstance(value, list) or not all(isinstance(i, str) and i for i in value):
        return None
    return list(dict.fromkeys(value))


def _problem(f):
    """Why a file can't be added, or None."""
    props = f.get("appProperties", {})
    kind = props.get("bpm_kind") or ""
    if f["mimeType"] != drive_client.PDF_MIME:
        return NOT_PDF
    if kind.startswith("concert"):
        return MADE_FOR_CONCERT
    # tags left by another copy of the app (a test one, say), whose scores this one doesn't have, don't count
    if kind and db.get_job(props.get("bpm_job_id") or "-") is not None:
        return MANAGED
    if not f.get("capabilities", {}).get("canEdit"):
        return READ_ONLY
    return None


#a key for Google's file picker, which runs in the browser: it lasts an hour and opens only what drive.file does
@import_bp.route("/google/picker-token", methods=["POST"])
@requires_band(MANAGE_SCORES)
def picker_token():
    if problem := _not_your_drive():
        return problem
    creds = google_auth.get_credentials(g.auth0_sub)
    if creds is None:
        return _error("drive_not_connected", "Connect Google Drive first.", 409)
    try:
        creds.refresh(GoogleRequest())
    except RefreshError as e:
        return _drive_error(e)
    response = jsonify({"access_token": creds.token})
    response.headers["Cache-Control"] = "no-store"
    return response


#the PDFs among the chosen files, and any in the chosen folders that Google lets us see; the folders by id
def _collect(service, ids):
    chosen = drive_client.get_files(service, ids)
    folders = {f["id"]: f for f in chosen if f["mimeType"] == drive_client.FOLDER_MIME}
    files = {f["id"]: f for f in chosen if f["id"] not in folders}
    looked, waiting = set(), list(folders)
    while waiting and len(files) <= MAX_FILES:
        folder_id = waiting.pop()
        if folder_id in looked:
            continue
        looked.add(folder_id)
        for f in drive_client.list_folder(service, folder_id):
            if f["mimeType"] == drive_client.FOLDER_MIME:
                folders[f["id"]] = f
                waiting.append(f["id"])
            else:
                files[f["id"]] = f
    # folders that were not chosen: we can name one only if the app was given it some other time
    unknown = {f["parents"][0] for f in files.values() if f.get("parents")} - set(folders)
    folders.update({f["id"]: f for f in drive_client.get_files(service, sorted(unknown))})
    return list(files.values()), folders


#the folder all of the files are in, directly or one folder down (Trumpets, Flutes...); None if there isn't one
def _score_folder(files, folders):
    inside = {f["parents"][0] for f in files if f.get("parents")}
    if len(inside) == 1:
        return inside.pop()
    above = {i: folders[i]["parents"][0] for i in inside if folders.get(i, {}).get("parents")}
    # some of the files may be in the score's folder itself, beside the instruments' folders
    for folder in inside:
        if all(above.get(i, folder) == folder for i in inside if i != folder) and folder in above.values():
            return folder
    return above.popitem()[1] if len(set(above.values())) == 1 else None


#read what was chosen, and suggest which part each file is
#ids: what was chosen; folder_names: {id: name} the librarian typed for folders Google wouldn't name for us
@import_bp.route("/import/scan", methods=["POST"])
@requires_band(MANAGE_SCORES)
def scan():
    if problem := _not_your_drive():
        return problem
    body = request.get_json(silent=True) or {}
    ids, typed = _ids(body.get("ids")), body.get("folder_names") or {}
    if not ids or not isinstance(typed, dict):
        return _error("bad_request", "Choose the score’s files first.")
    if len(ids) > MAX_FILES:
        return _error("too_many_files", f"That is more than {MAX_FILES} files. Add one score at a time.")
    creds = google_auth.get_credentials(g.auth0_sub)
    if creds is None:
        return _error("drive_not_connected", "Connect Google Drive first.", 409)
    try:
        files, folders = _collect(drive_client.build_service(creds), ids)
    except (HttpError, RefreshError) as e:
        return _drive_error(e)
    if len(files) > MAX_FILES:
        return _error("too_many_files", f"That is more than {MAX_FILES} files. Add one score at a time.")

    problems = {f["id"]: _problem(f) for f in files}
    names = {i: f["name"] for i, f in folders.items()}
    names.update({i: " ".join(n.split()) for i, n in typed.items() if isinstance(n, str) and i not in names})

    def parent(f):
        return (f.get("parents") or [None])[0]
    files.sort(key=lambda f: (file_names.natural(names.get(parent(f)) or ""), file_names.natural(f["name"])))
    usable = [f for f in files if not problems[f["id"]]]
    read = file_names.suggest([{"name": f["name"], "folder": names.get(parent(f)) or None} for f in usable])
    suggestions = dict(zip((f["id"] for f in usable), read["suggestions"]))
    title = read["title"] or names.get(_score_folder(usable, folders)) or ""
    holding = {parent(f) for f in files} | {parent(f) for f in folders.values()}
    return jsonify({
        "title": title[:TITLE_MAX],
        "use": read["use"],
        "files": [{"id": f["id"], "name": f["name"], "url": f.get("webViewLink"), "problem": problems[f["id"]],
                   "folder_id": parent(f), "folder": names.get(parent(f)) or None,
                   "suggestions": suggestions.get(f["id"])} for f in files],
        # chosen folders with nothing in them that we may see
        "empty_folders": [f["name"] for i, f in folders.items() if i in ids and i not in holding],
        "not_found": len([i for i in ids if i not in folders and i not in {f["id"] for f in files}]),
    })


def _fit(value, tag):
    """As much of value as Google lets a tag hold."""
    return value.encode()[:TAG_BYTES - len(tag)].decode(errors="ignore").strip()


def _tags(job_id, title, part, is_score):
    # concerts' copies are given this name: the file's own may be just "2.pdf"
    ending = " - " + part + ".pdf" if not is_score else ".pdf"
    short = title.encode()[:max(0, TAG_BYTES - len("bpm_name") - len(ending.encode()))].decode(errors="ignore").strip()
    return {"bpm_job_id": job_id, "bpm_kind": "score" if is_score else "part",
            "bpm_instrument": None if is_score else _fit(part, "bpm_instrument"),
            "bpm_name": _fit(short + ending, "bpm_name")}


#what the librarian decided about a score's files, sent as {"title", "files": [{"id", "part", "score"}]}, score being
#true for the full score, which needs no part. Returns (title, {id: (part, is the full score)}, None), or an error
#response in place of the None
def read_choices(body):
    body = body if isinstance(body, dict) else {}
    title = " ".join(body["title"].split()) if isinstance(body.get("title"), str) else ""
    wanted = body.get("files")

    def refuse(*problem):
        return None, None, _error(*problem)
    if not isinstance(wanted, list) or not wanted or not all(
            isinstance(f, dict) and isinstance(f.get("id"), str) and f["id"] for f in wanted):
        return refuse("bad_request", "Choose at least one file.")
    if len(wanted) > MAX_FILES:
        return refuse("too_many_files", f"That is more than {MAX_FILES} files. Add one score at a time.")
    if not title or len(title) > TITLE_MAX:
        return refuse("bad_title", f"Give the score a title of up to {TITLE_MAX} characters.")
    parts = {f["id"]: (splits.clean_name(f.get("part")), f.get("score") is True) for f in wanted}
    if len(parts) != len(wanted):
        return refuse("bad_request", "A file is listed twice.")
    if sum(is_score for _, is_score in parts.values()) > 1:
        return refuse("two_scores", "Only one file can be the full score.")
    if any(not name and not is_score for name, is_score in parts.values()):
        return refuse("no_part", "Say which part each file is, or untick it.")
    return title, parts, None


#add the score (the body is as read_choices says)
@import_bp.route("/import", methods=["POST"])
@requires_band(MANAGE_SCORES)
def add():
    if problem := _not_your_drive():
        return problem
    title, parts, problem = read_choices(request.get_json(silent=True))
    if problem:
        return problem
    creds = google_auth.get_credentials(g.auth0_sub)
    if creds is None:
        return _error("drive_not_connected", "Connect Google Drive first.", 409)

    service = drive_client.build_service(creds)
    try:
        files = drive_client.get_files(service, list(parts))
        gone = len(parts) - len(files)
        if gone:
            return _error("not_found", f"{gone} of the files can’t be opened any more. Choose the files again.", 409)
        for f in files:
            problem = _problem(f)
            if problem:
                return _error("cannot_add", f"“{f['name']}” can’t be added: {problem[0].lower()}{problem[1:]}.", 409)
        above = {f["parents"][0] for f in files if f.get("parents")}
        folder_id = _score_folder(files, {f["id"]: f for f in drive_client.get_files(service, sorted(above))})
    except (HttpError, RefreshError) as e:
        return _drive_error(e)

    job_id = db.create_job(g.auth0_sub, f"{title}.pdf", status="awaiting_file", band_id=g.band["id"])
    try:
        drive_client.set_tags(service, {i: _tags(job_id, title, *part) for i, part in parts.items()})
    except Exception as e:
        try:
            untag(service, list(parts))
        except Exception:
            log.exception("could not take the tags of unfinished import %s off again", job_id)
        db.update_job(job_id, "error", error="The score could not be added.")
        return _drive_error(e)
    db.update_job(job_id, "done", imported=1, drive_folder_id=folder_id,
                  parts_count=sum(not is_score for _, is_score in parts.values()))
    return jsonify({"job_id": job_id, "title": title}), 201


def untag(service, file_ids):
    drive_client.set_tags(service, {i: dict.fromkeys(TAGS) for i in file_ids})


#stop managing a score that was added: its files stay as they were before
def forget(service, job_id):
    untag(service, [f["id"] for f in drive_client.list_job_files(service) if f["appProperties"].get("bpm_job_id") == job_id])

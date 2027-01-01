"""Flask API: upload a full score, let the librarian check how it splits into parts, then put the parts in their Google Drive."""
import io
import itertools
import logging
import os
import re
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from queue import Queue

from flask import Flask, Response, g, jsonify, request, send_file
from flask_cors import CORS
from google.auth.exceptions import RefreshError
from werkzeug.exceptions import RequestEntityTooLarge

import band_move
import band_removal
import bands
import concerts
import db
import drive_client
import google_auth
import import_scores
import job_files
import my_parts
import splits
import task_queue
import telemetry
import zip_scores
from auth import (BAND_HEADER, MANAGE_SCORES, VIEW_OWN_PARTS, VIEW_PARTS, connect_drive_message, drive_is_yours, in_band,
                  register_auth_error_handler, requires_band)
from client_errors import client_errors_bp
from google_auth import google_bp
from reports import reports_bp
from users import users_bp

telemetry.set_up_logging()
log = logging.getLogger(__name__)

# a job's score and page images are kept (job_files.py: on this machine, or in Cloud Storage) while it
# waits for review, and deleted once it is saved or has failed
SCORE_NAME = job_files.SCORE_NAME
PAGES_DIR = job_files.PAGES_DIR

# the worker's kinds of task: two for a score, and one for a concert
READ = "read"  # OCR the score and propose a split, then wait for the librarian
SAVE = "save"  # split the score as the librarian approved and upload it to Drive
SCAN = {"scan": True}  # in place of a proposed split: read the pages, whatever bookmarks the score has
CONCERT = "concert"  # bring a concert's folders in Drive up to date (concerts.py); its id is the concert's
MOVE = "move"  # copy a band's files to another Drive (band_move.py); its id is the band's

# a job still being worked on after this was stopped part way (a lost task, or a stopped server): it fails
STUCK_AFTER = timedelta(hours=1)
STUCK_MESSAGE = "Something stopped this job before it finished. Upload the PDF again."

REVIEW_EXPIRY = timedelta(days=14)
EXPIRED_MESSAGE = "Nobody checked the parts within 14 days, so this upload was removed. Upload the PDF again."

# the browser sends a score straight to storage (plan step G3); one that never arrives is failed after this
UPLOAD_WAIT = timedelta(hours=1)
NEVER_ARRIVED_MESSAGE = "The PDF never finished uploading. Upload it again."
MAX_UPLOAD_MB = int(os.environ.get("BPM_MAX_UPLOAD_MB", "100"))
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024

ALLOWED_EXTENSIONS = {"pdf"}
FRONTEND_ORIGINS = os.environ.get(
    "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
# flask_cors answers OPTIONS pre-flights and adds the CORS headers to every response.
CORS(app, origins=FRONTEND_ORIGINS, allow_headers=["Authorization", "Content-Type", BAND_HEADER])
register_auth_error_handler(app)
app.register_blueprint(google_bp)
app.register_blueprint(reports_bp)
app.register_blueprint(client_errors_bp)
app.register_blueprint(users_bp)
app.register_blueprint(bands.bands_bp)
app.register_blueprint(import_scores.import_bp)

#setup queue for simple multithreading - could eventually be switched to celery
#items are (READ, SAVE, CONCERT or MOVE, id)
data_queue = Queue()
cleanup_stop = threading.Event()


@app.errorhandler(RequestEntityTooLarge)
def handle_too_large(_ex):
    return too_large()


def too_large():
    return jsonify({"code": "file_too_large", "description": f"Upload is larger than {MAX_UPLOAD_MB} MB"}), 413


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


#the name the user's file had, without any folder path some browsers include
def display_filename(filename):
    return re.split(r"[\\/]", filename)[-1].strip()


def score_title(filename):
    return os.path.splitext(filename)[0].strip() or "Score"


#Drive name for one part, eg. "Hands of Mercy - Tuba.pdf"; name is the part name the librarian approved
def part_name(title, name):
    return f"{title} - {name}.pdf"


class JobError(Exception):
    """A failure with a message that is safe and useful to show the user."""


#OCR the score and save a small image of each page; returns the text found on each page
def read_pages(pdf_path, pages_dir):
    import pdf_page_titles  # imported lazily: loading easyocr/torch is slow
    return pdf_page_titles.read_pages(pdf_path, pages_dir)


def propose_split(page_texts, pdf_path):
    import pdf_page_titles
    return pdf_page_titles.propose_split(page_texts, pdf_path)


#the split the score's bookmarks give, with the page images saved for the librarian; None if it has none
def read_bookmarks(pdf_path, pages_dir):
    import bookmarks
    import pdf_page_titles
    proposal = bookmarks.read(pdf_path)
    if proposal:
        pdf_page_titles.save_page_images(pdf_path, pages_dir)
    return proposal


#a copy of the score with a bookmark for each part, or the score itself if it can't be given any
def bookmark_score(pdf_path, out_path, segments):
    import bookmarks
    try:
        bookmarks.write(pdf_path, out_path, segments, splits.segment_names(segments))
        return out_path
    except Exception:
        log.exception("could not bookmark the score; saving it as it was uploaded")
        return pdf_path


#write one pdf per file of the approved split; returns [(name, path), ...]
def split_pdf(pdf_path, files, parts_dir):
    import pdf_page_titles
    # files on disk are numbered, so names typed by the librarian never reach the file system
    paths = pdf_page_titles.pdf_splitter([pages for _, pages in files], [str(i + 1) for i in range(len(files))],
                                         pdf_path, parts_dir, titles=[name for name, _ in files])
    return [(name, path) for (name, _), path in zip(files, paths)]


#pdf_path is None for a score that came without one (zip_scores.py); parts may be made as they are asked for
#put the original score and its parts in a new folder under the user's "Band PDF Manager" folder;
#a part goes in a folder there if folders says so (splits.drive_folders: the folder the librarian chose,
#or its section's, "Trumpets" for Trumpet 1 and 2; none if the split is flat)
def upload_to_drive(job, pdf_path, parts, folders):
    creds = google_auth.get_credentials(job["auth0_sub"])
    if creds is None:
        raise JobError("Google Drive is not connected. Connect it and upload again.")
    account = db.get_google_account(job["auth0_sub"])
    try:
        root_id = drive_client.ensure_root_folder(creds, account["root_folder_id"])
        if root_id != account["root_folder_id"]:
            db.set_root_folder_id(job["auth0_sub"], root_id)

        service = drive_client.build_service(creds)
        title = score_title(job["filename"])
        folder_id = drive_client.create_folder(
            service, title, root_id, {"bpm_kind": "job", "bpm_job_id": job["id"]})
        if pdf_path:
            drive_client.upload_file(service, pdf_path, f"{title}.pdf", folder_id,
                                     {"bpm_kind": "score", "bpm_job_id": job["id"]})
        folder_ids = {}
        for (name, path), folder in zip(parts, folders):
            parent_id = folder_id
            if folder:
                if folder not in folder_ids:
                    folder_ids[folder] = drive_client.create_folder(
                        service, folder, folder_id, {"bpm_kind": "instrument", "bpm_job_id": job["id"]})
                parent_id = folder_ids[folder]
            drive_client.upload_file(service, path, part_name(title, name), parent_id,
                                     {"bpm_kind": "part", "bpm_job_id": job["id"], "bpm_instrument": name})
        return folder_id
    except RefreshError as e:
        if google_auth.disconnect_if_revoked(e, job["auth0_sub"]):
            raise JobError(google_auth.DRIVE_REVOKED_MESSAGE + " Then upload it again.")
        raise


#the user's Drive, for changing a score saved there
def drive_service_for(job):
    creds = google_auth.get_credentials(job["auth0_sub"])
    if creds is None:
        raise JobError("Google Drive is not connected. Connect it and try again.")
    return drive_client.build_service(creds)


#run f(), turning what can go wrong while changing a saved score into messages for the librarian
def changing_score(job, f):
    import reopen
    try:
        return f()
    except reopen.ReopenError as e:
        raise JobError(str(e)) from e
    except RefreshError as e:
        if google_auth.disconnect_if_revoked(e, job["auth0_sub"]):
            raise JobError(google_auth.DRIVE_REVOKED_MESSAGE + " Then try again.") from e
        raise


#a score opened again: get the full score back from Drive into the job's files
def fetch_saved_score(job):
    import reopen
    service = drive_service_for(job)
    score, _ = reopen.score_files(service, job["replaces"])
    with tempfile.TemporaryFile() as pdf:
        drive_client.download(service, score["id"], pdf)
        pdf.seek(0)
        job_files.current().save_score(job["id"], pdf)


#the split a reopened score was saved with, with its page images; None if it isn't one or the split doesn't fit
def read_saved_split(job, pdf_path, pages_dir):
    if not job.get("replaces"):
        return None
    import pdf_page_titles
    import reopen
    proposal = reopen.saved_split(db.get_job(job["replaces"]), pdf_path)
    if proposal:
        pdf_page_titles.save_page_images(pdf_path, pages_dir)
    return proposal


#put a reopened score's new split in Drive in place of the old one; returns the score's folder
def replace_in_drive(job, score_path, parts, folders):
    import reopen
    saved = db.get_job(job["replaces"])
    title = score_title(job["filename"])
    reopen.replace_files(drive_service_for(job), saved, job, parts, folders, score_path,
                         lambda name: part_name(title, name), title if title != score_title(saved["filename"]) else None)
    return saved["drive_folder_id"]


#step 1: propose a split for the librarian to check, from the score's bookmarks if it has them (unless the
#librarian asked for a scan, see scan_pages), else by reading its pages with OCR. A saved score that was opened
#again (reopen.py) starts from the split it was saved with.
#returns False, doing nothing, if the job is not queued: a repeated task (Cloud Tasks may run one twice)
def read_job(job):
    if not db.update_job(job["id"], "reading", from_status="queued"):
        return False
    if zip_scores.is_zip(job["filename"]):
        return read_zip(job)
    if job.get("replaces") and job["proposed_split"] != SCAN:
        try:
            changing_score(job, lambda: fetch_saved_score(job))
        except JobError:
            raise
        except Exception as e:
            raise JobError("Could not get this score from Google Drive. Try again later.") from e
    try:
        with job_files.current().workspace(job["id"]) as work:
            pdf_path, pages_dir = os.path.join(work, SCORE_NAME), os.path.join(work, PAGES_DIR)
            proposal = None
            if job["proposed_split"] != SCAN:
                proposal = read_saved_split(job, pdf_path, pages_dir) or read_bookmarks(pdf_path, pages_dir)
            if proposal is None:
                proposal = propose_split(read_pages(pdf_path, pages_dir), pdf_path)
    except Exception as e:
        # an OCR service that failed (eg. Cloud Vision) says so, rather than blaming the PDF
        message = getattr(e, "user_message", None) or "Could not read this PDF. Check that it is a valid, unencrypted PDF."
        raise JobError(message) from e
    if not proposal["page_count"]:
        raise JobError("No pages were found in this PDF.")
    db.update_job(job["id"], "review", page_count=proposal["page_count"], proposed_split=proposal)
    log.info("job %s read: %d pages, waiting for review", job["id"], proposal["page_count"])


#step 1 for a zipped folder of parts: list what is in it, with the part each file looks like
def read_zip(job):
    try:
        with job_files.current().workspace(job["id"]) as work:
            proposal = zip_scores.read(os.path.join(work, SCORE_NAME), job["filename"], MAX_UPLOAD_BYTES)
    except zip_scores.ZipError as e:
        raise JobError(str(e)) from e
    db.update_job(job["id"], "review", proposed_split=proposal)
    log.info("job %s read: a zip of %d files, waiting for review", job["id"], len(proposal["files"]))


#step 2 for a zipped folder: upload the files the librarian chose
def save_zip(job):
    files = job["final_split"]["files"]
    parts = [f for f in files if not f["score"]]
    with job_files.current().workspace(job["id"]) as work:
        zip_path = os.path.join(work, SCORE_NAME)

        def taken_out(which, folder):
            return zip_scores.extract(zip_path, which, os.path.join(work, folder), MAX_UPLOAD_BYTES)
        try:
            # the full score stays on disk while `full` waits to be asked for another, which it never is
            full = taken_out([f for f in files if f["score"]], "full")
            _, score_path = next(full, (None, None))
            folder_id = upload_to_drive(job, score_path, taken_out(parts, "parts"), zip_scores.folders(parts))
        except zip_scores.ZipError as e:
            raise JobError(str(e)) from e
        except JobError:
            raise
        except Exception as e:
            raise JobError("Could not upload the parts to Google Drive. Try again later.") from e
    db.update_job(job["id"], "done", drive_folder_id=folder_id)
    log.info("job %s done: %d parts from a zip -> folder %s", job["id"], len(parts), folder_id)


#step 2: split the score the way the librarian approved and upload the parts.
#returns False, doing nothing, if another run has already claimed it (splitting -> uploading)
def save_job(job):
    if not db.update_job(job["id"], "uploading", from_status="splitting"):
        return False
    if zip_scores.is_zip(job["filename"]):
        return save_zip(job)
    segments = job["final_split"]["segments"]
    files = splits.split_to_files(segments)
    folders = splits.split_folders(job["final_split"])
    with job_files.current().workspace(job["id"]) as work:
        pdf_path = os.path.join(work, SCORE_NAME)
        try:
            parts = split_pdf(pdf_path, files, os.path.join(work, "parts"))
        except Exception as e:
            raise JobError("Could not split this PDF. Upload it again.") from e

        db.update_job(job["id"], "uploading", parts_count=len(parts))
        try:
            score_path = bookmark_score(pdf_path, os.path.join(work, "bookmarked.pdf"), segments)
            if job.get("replaces"):
                folder_id = changing_score(job, lambda: replace_in_drive(job, score_path, parts, folders))
            else:
                folder_id = upload_to_drive(job, score_path, parts, folders)
        except JobError:
            raise
        except Exception as e:
            raise JobError("Could not upload the parts to Google Drive. Try again later.") from e

    db.update_job(job["id"], "done", drive_folder_id=folder_id)
    log.info("job %s done: %d parts -> folder %s", job["id"], len(parts), folder_id)


TASKS = {READ: read_job, SAVE: save_job}


#run one task; never raises, so one bad pdf can't stop the worker
#the job folder is kept while the job waits for review, and deleted once it is saved or has failed
def run_task(kind, job_id):
    if kind == CONCERT:
        concerts.run_task(job_id)
        return
    if kind == MOVE:
        band_move.run_task(job_id)
        return
    job = db.get_job(job_id)
    if job is None:
        log.warning("job %s vanished before it ran", job_id)
        return
    keep_folder = False
    try:
        if TASKS[kind](job) is False:
            log.info("job %s: %s task skipped, the job is %s", job_id, kind, job["status"])
            keep_folder = True  # another run has the job, or it is finished: its files are not ours to delete
        else:
            keep_folder = kind == READ
    except Exception as e:
        message = str(e) if isinstance(e, JobError) else "Something went wrong while processing this PDF."
        telemetry.job_failed(log, job_id, kind, message, error=e)
        try:
            db.update_job(job_id, "error", error=message)
        except Exception:
            log.exception("could not record the failure of job %s", job_id)
    finally:
        if not keep_folder:
            try:
                job_files.current().delete(job_id)
            except Exception:
                log.exception("could not delete the files of job %s", job_id)


#hand a task to the worker: the in-memory queue, or Cloud Tasks (task_queue.py)
def enqueue(kind, job_id):
    if task_queue.mode() == "cloudtasks":
        task_queue.create(kind, job_id)
    else:
        data_queue.put((kind, job_id))


app.register_blueprint(concerts.concerts_bp)
concerts.enqueue = lambda concert_id: enqueue(CONCERT, concert_id)
band_move.enqueue = lambda band_id: enqueue(MOVE, band_id)


#simple queue for now; each item is (kind, job_id)
def process_queue():
    while True:
        kind, job_id = data_queue.get()
        try:
            run_task(kind, job_id)
        finally:
            data_queue.task_done()


def start_worker():
    threading.Thread(target=process_queue, daemon=True).start()


def utc_now():
    return datetime.now(timezone.utc).isoformat()


#review jobs nobody checked in time are expired, and files no job needs any more are deleted
def clean_up_work():
    files = job_files.current()
    cutoff = (datetime.now(timezone.utc) - REVIEW_EXPIRY).isoformat()
    expired = 0
    for job_id in db.review_jobs_older_than(cutoff):
        if db.update_job(job_id, "expired", from_status="review", error=EXPIRED_MESSAGE):
            files.delete(job_id)
            expired += 1
    if expired:
        log.info("expired %d job(s) that were not checked within %d days", expired, REVIEW_EXPIRY.days)

    stuck_cutoff = (datetime.now(timezone.utc) - STUCK_AFTER).isoformat()
    for status in db.UNFINISHED_STATUSES:
        for job_id in db.jobs_older_than(status, stuck_cutoff):
            if db.update_job(job_id, "error", from_status=status, error=STUCK_MESSAGE):
                files.delete(job_id)
                telemetry.job_failed(log, job_id, SAVE if status in ("splitting", "uploading") else READ,
                                     f"It was stuck in {status}")

    upload_cutoff = (datetime.now(timezone.utc) - UPLOAD_WAIT).isoformat()
    for job_id in db.jobs_older_than("awaiting_file", upload_cutoff):
        if db.update_job(job_id, "error", from_status="awaiting_file", error=NEVER_ARRIVED_MESSAGE):
            files.delete(job_id)
            telemetry.job_failed(log, job_id, "upload", NEVER_ARRIVED_MESSAGE, logging.WARNING)

    concerts.fail_stuck(stuck_cutoff)
    band_move.fail_stuck(stuck_cutoff)
    band_removal.remove_deleted()

    # list the files before asking which jobs need them: an upload creates its job before its files,
    # so files saved after the listing are never deleted by mistake
    with_files = files.job_ids()
    needed = db.job_ids_with_status("review", "awaiting_file", *db.UNFINISHED_STATUSES)
    for job_id in with_files:
        if job_id not in needed:
            log.info("deleting the leftover files of job %s", job_id)
            files.delete(job_id)


#run clean_up_work every hour in the background until `stop` (by default cleanup_stop) is set
def start_cleanup(interval_seconds=3600, stop=None):
    stop = stop or cleanup_stop

    def loop():
        while not stop.wait(interval_seconds):
            try:
                clean_up_work()
            except Exception:
                log.exception("cleaning up old jobs failed")
    thread = threading.Thread(target=loop, daemon=True)
    thread.start()
    return thread


#the queue lives in memory, so jobs that were waiting when the server stopped are lost
#jobs waiting for review need nothing from the worker, so they keep their folder and survive
def recover_jobs():
    failed = db.fail_unfinished_jobs("The server restarted before this job finished. Upload the PDF again.")
    if failed:
        log.warning("marked %d unfinished job(s) as failed after restart", failed)
    concerts.fail_stuck()
    band_move.fail_stuck()
    clean_up_work()


def expires_at(job):
    if job["status"] != "review":
        return None
    return (datetime.fromisoformat(job["updated_at"]) + REVIEW_EXPIRY).isoformat()


def job_json(job):
    folder = job["drive_folder_id"]
    return {
        "id": job["id"],
        "filename": job["filename"],
        "title": score_title(job["filename"]),
        "status": job["status"],
        "parts_count": job["parts_count"],
        "page_count": job["page_count"],
        "error": job["error"],
        "drive_folder_url": drive_client.folder_url(folder) if folder and drive_is_yours() else None,
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
        "reviewed_at": job["reviewed_at"],
        "expires_at": expires_at(job),
        "kind": "zip" if zip_scores.is_zip(job["filename"]) else "score",
        "replaces": job.get("replaces"),  # the saved score this changes, if it was opened again
    }


def not_found():
    return jsonify({"code": "not_found", "description": "Job not found"}), 404


#the band's job, or None; another band's job looks the same as a missing one
def own_job(job_id):
    return in_band(db.get_job(job_id))


def drive_not_connected(yours="Connect Google Drive first."):
    return jsonify({"code": "drive_not_connected", "description": connect_drive_message(yours)}), 409


def not_in_review(job):
    return jsonify({"code": "not_in_review", "status": job["status"],
                    "description": "This upload is not waiting to be checked."}), 409


@app.route("/jobs", methods=["GET"])
@requires_band(MANAGE_SCORES)
def list_jobs():
    return jsonify([job_json(j) for j in db.list_jobs(g.owner, band_id=g.band["id"])])


def drive_file_json(f):
    # a link into the Drive opens only for the person whose it is. The app fetches the file for anyone else (get_score_file)
    return {"id": f["id"], "name": f["name"], "url": f.get("webViewLink") if drive_is_yours() else None,
            "instrument": f.get("appProperties", {}).get("bpm_instrument")}


#run f(service) for the band's Drive; returns (result, None), or (None, a response saying why it can't be read)
def with_band_drive(f):
    creds = google_auth.get_credentials(g.owner)
    if creds is None:
        return None, drive_not_connected("Connect Google Drive to see your parts")
    try:
        return f(drive_client.build_service(creds)), None
    except Exception as e:
        if google_auth.disconnect_if_revoked(e, g.owner):
            return None, drive_not_connected(google_auth.DRIVE_REVOKED_MESSAGE)
        log.exception("reading the band's Drive failed")
        return None, (jsonify({"code": "drive_error", "description": "Could not read Google Drive. Try again."}), 502)


#[(job, its full score or None, its parts by name)] for the band's finished scores whose files are still in Drive,
#newest first
def saved_scores(files):
    by_job = {}
    for f in files:
        by_job.setdefault(f.get("appProperties", {}).get("bpm_job_id"), []).append(f)
    found = []
    for job in db.list_jobs(g.owner, 500, g.band["id"]):
        of_job = by_job.get(job["id"])
        if job["status"] != "done" or not of_job:
            continue  # unfinished, or its folder was deleted from Drive
        score = next((f for f in of_job if f["appProperties"].get("bpm_kind") == "score"), None)
        found.append((job, score, sorted((f for f in of_job if f["appProperties"].get("bpm_kind") == "part"),
                                         key=lambda f: f["name"].lower())))
    return found


#every score of the band, with the files still in Drive
@app.route("/files", methods=["GET"])
@requires_band(VIEW_PARTS)
def list_files():
    files, problem = with_band_drive(drive_client.list_job_files)
    if problem:
        return problem
    scores = []
    for job, score, parts in saved_scores(files):
        copies = splits.copy_counts((job["final_split"] or {}).get("segments", []))
        scores.append({
            "job_id": job["id"],
            "title": score_title(job["filename"]),
            "created_at": job["created_at"],
            "folder_url": drive_client.folder_url(job["drive_folder_id"]) if job["drive_folder_id"] and drive_is_yours() else None,
            "has_split": not job.get("imported") and not zip_scores.is_zip(job["filename"]),  # one that can be changed
            "imported": bool(job.get("imported")),  # its files were in Drive already: they are the user's own
            "score": drive_file_json(score) if score else None,
            "parts": [{**drive_file_json(f), "copies": copies.get(f["appProperties"].get("bpm_instrument"), 1)}
                      for f in parts],
        })
    return jsonify(scores)


def my_parts_json(ticked, scores):
    """What GET and PUT /my-parts answer."""
    files = [f for _, _, parts in scores for f in parts]
    who = my_parts.for_person(files, g.member["plays"], ticked, VIEW_PARTS in g.band_permissions)
    found = [{"id": f["id"], "job_id": job["id"], "title": score_title(job["filename"]), "part": concerts.file_part(f)}
             for job, _, parts in scores for f in parts
             if not who["ask"] and may_open_part(f) and my_parts.is_mine(concerts.file_part(f), who["mine"])]
    return {**who, "said": g.member["plays"], "parts": found, "scores": len(scores),
            # how many scores have nothing for them, so that one they expected isn't missed without a word
            "without": len(scores) - len({f["job_id"] for f in found})}


#whether the caller may open this part: any, or only what the band's admins say they play
def may_open_part(f):
    return VIEW_PARTS in g.band_permissions or my_parts.is_mine(concerts.file_part(f), g.member["plays"])


#the caller's part of every score, and the parts to tick from if what they play means several
@app.route("/my-parts", methods=["GET"])
@requires_band(VIEW_OWN_PARTS)
def get_my_parts():
    files, problem = with_band_drive(drive_client.list_job_files)
    return problem or jsonify(my_parts_json(g.member["ticked"], saved_scores(files)))


#say which of those parts are the caller's. Body: {"parts": [name, ...]}, from the options GET gives
@app.route("/my-parts", methods=["PUT"])
@requires_band(VIEW_OWN_PARTS)
def tick_my_parts():
    body = request.get_json(silent=True)
    chosen = body.get("parts") if isinstance(body, dict) else None
    if not isinstance(chosen, list) or not all(isinstance(p, str) for p in chosen):
        return jsonify({"code": "bad_request", "description": "Say which parts are yours."}), 400
    chosen = list(dict.fromkeys(chosen))
    if len(chosen) > my_parts.MAX_PARTS:
        return jsonify({"code": "too_many_parts", "description": f"You can choose up to {my_parts.MAX_PARTS} parts."}), 400
    files, problem = with_band_drive(drive_client.list_job_files)
    if problem:
        return problem
    scores = saved_scores(files)
    # one they have already stays, even if the last score with it has gone
    if not {*my_parts_json([], scores)["options"], *g.member["ticked"]}.issuperset(chosen):
        return jsonify({"code": "bad_part", "description": "One of these isn't one of your parts any more. "
                                                           "Reload the page and choose again."}), 400
    db.set_ticked_parts(g.band["id"], g.member["user_id"], chosen)
    return jsonify(my_parts_json(chosen, scores))


#the full score or a part, as a PDF, fetched from the band's Drive for someone who can't open it there. Those who may
#not see every part get only what the band's admins say they play
@app.route("/scores/<string:job_id>/files/<string:file_id>", methods=["GET"])
@requires_band(VIEW_OWN_PARTS)
def get_score_file(job_id, file_id):
    job = own_job(job_id)
    if job is None or job["status"] != "done":
        return not_found()
    # the app can open other files in this Drive, so the file must be tagged as one of this score's
    def open_file(service):
        file = next(iter(drive_client.get_files(service, [file_id])), None)
        tags = (file or {}).get("appProperties", {})
        if tags.get("bpm_job_id") != job_id or tags.get("bpm_kind") not in ("score", "part") \
                or file.get("mimeType") != drive_client.PDF_MIME:
            return None
        if VIEW_PARTS not in g.band_permissions and not (tags["bpm_kind"] == "part" and may_open_part(file)):
            return None  # as if it weren't there
        pieces = drive_client.read_pieces(service, file_id)
        # the first one now, so that a failure to open it can still be reported
        return itertools.chain([next(pieces, b"")], pieces)
    pieces, problem = with_band_drive(open_file)
    if problem:
        return problem
    if pieces is None:
        return not_found()
    # in pieces: Cloud Run refuses a reply of over 32 MiB sent whole
    response = Response(pieces, mimetype="application/pdf")
    response.headers["Cache-Control"] = "private, no-store"
    return response


@app.route("/jobs/<string:job_id>", methods=["GET"])
@requires_band(MANAGE_SCORES)
def get_job(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    return jsonify(job_json(job))


#whether the parts go in a folder per section, unless the librarian wants them flat. A score saved with a folder per
#instrument, before there were sections, keeps that layout when it is opened again: otherwise its files would all move
def uses_sections(job):
    saved = db.get_job(job["replaces"]) if job.get("replaces") else None
    final = (saved and saved["final_split"]) or {}
    return not final or bool(final.get("sections") or final.get("flat"))


#the split OCR proposed, for the librarian to check
@app.route("/jobs/<string:job_id>/split", methods=["GET"])
@requires_band(MANAGE_SCORES)
def get_split(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review" or zip_scores.is_zip(job["filename"]):
        return not_in_review(job)
    proposal = job["proposed_split"]
    saved = db.get_job(job["replaces"]) if job.get("replaces") else None  # a score opened again keeps its layout
    return jsonify({
        "job": job_json(job),
        "page_count": job["page_count"],
        "proposed_split": {"page_count": proposal["page_count"], "segments": proposal["segments"],
                           "source": proposal.get("source", "scan"), "listed": proposal.get("listed"),
                           "flat": bool(saved and (saved["final_split"] or {}).get("flat")),
                           "sections": uses_sections(job)},
        "ocr_text_per_page": proposal["ocr_text_per_page"],
        "conductor_pages": proposal.get("conductor_pages", []),
    })


#open a saved score again to change its split (see reopen.py). Opening one that is already open gives the same job
@app.route("/jobs/<string:job_id>/reopen", methods=["POST"])
@requires_band(MANAGE_SCORES)
def reopen_job(job_id):
    saved = own_job(job_id)
    if saved is None or saved["status"] != "done" or saved.get("replaces"):
        return not_found()
    if saved.get("imported") or zip_scores.is_zip(saved["filename"]):
        return jsonify({"code": "imported", "description": "This score's parts were added as they are, so there is no split "
                                                           "to change. Remove it and add it again to correct its parts."}), 409
    if db.get_google_account(g.owner) is None:
        return drive_not_connected()
    open_already = next((j for j in db.list_jobs(g.owner, 500, g.band["id"]) if j.get("replaces") == job_id
                         and j["status"] in ("review", *db.UNFINISHED_STATUSES)), None)
    if open_already:
        return jsonify(job_json(open_already))
    new_id = db.create_job(g.owner, saved["filename"], status="awaiting_file", band_id=g.band["id"])
    db.update_job(new_id, "queued", replaces=job_id)
    enqueue(READ, new_id)
    return jsonify(job_json(db.get_job(new_id))), 202


#remove a saved score: its folder in Drive, and everything in it, goes to the trash. One that was added from Drive
#(import_scores.py) is only forgotten, since its files are the user's own. The list of scores follows
#Drive (see list_files), so taking the folder out of the trash brings the score back
@app.route("/scores/<string:job_id>", methods=["DELETE"])
@requires_band(MANAGE_SCORES)
def remove_score(job_id):
    job = own_job(job_id)
    if job is None or job["status"] != "done" or not (job["drive_folder_id"] or job.get("imported")):
        return not_found()
    creds = google_auth.get_credentials(g.owner)
    if creds is None:
        return drive_not_connected()
    try:
        service = drive_client.build_service(creds)
        if job.get("imported"):
            import_scores.forget(service, job_id)
        else:
            drive_client.trash(service, job["drive_folder_id"])
    except Exception as e:
        if google_auth.disconnect_if_revoked(e, g.owner):
            return drive_not_connected(google_auth.DRIVE_REVOKED_MESSAGE)
        log.exception("could not remove score %s", job_id)
        return jsonify({"code": "drive_error", "description": "Could not change your Google Drive. Try again."}), 502
    return jsonify({"removed": True})


#the split came from the score's bookmarks (or, for a score opened again, its last save) and they are no use: read the pages with OCR after all
@app.route("/jobs/<string:job_id>/scan", methods=["POST"])
@requires_band(MANAGE_SCORES)
def scan_pages(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review" or job["proposed_split"].get("source") not in ("bookmarks", "saved"):
        return not_in_review(job)
    if not db.update_job(job_id, "queued", from_status="review", proposed_split=SCAN):
        return not_in_review(db.get_job(job_id))
    enqueue(READ, job_id)
    return jsonify(job_json(db.get_job(job_id)))


#one page of the score as a PNG, numbered from 1
@app.route("/jobs/<string:job_id>/pages/<int:page>.png", methods=["GET"])
@requires_band(MANAGE_SCORES)
def get_page_image(job_id, page):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review":
        return not_in_review(job)
    image = job_files.current().read_page(job_id, page) if 1 <= page <= (job["page_count"] or 0) else None
    if image is None:
        return jsonify({"code": "not_found", "description": "Page not found"}), 404
    response = send_file(io.BytesIO(image), mimetype="image/png", max_age=3600)
    response.cache_control.public = False
    response.cache_control.private = True
    return response


#save the librarian's split; the score is then split and uploaded in the background.
#Body: {"segments": ..., "flat": true to use no folders, "title": the piece's new name, if it was given one}
@app.route("/jobs/<string:job_id>/split", methods=["PUT"])
@requires_band(MANAGE_SCORES)
def save_split(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review" or zip_scores.is_zip(job["filename"]):
        return not_in_review(job)
    body = request.get_json(silent=True)
    segments, problems = splits.validate_split(body, job["page_count"])
    renamed = {}
    if isinstance(body, dict) and body.get("title") is not None:
        title = splits.clean_title(body["title"])
        # the title takes the place of the uploaded file's name
        renamed = {"filename": f"{title}.pdf"}
        if title is None:
            problems.append({"segment": None,
                             "message": f"Give the piece a name of up to {splits.TITLE_MAX} characters."})
    if problems:
        return jsonify({"code": "invalid_split", "description": "The split has problems. Fix them and save again.",
                        "problems": problems}), 400
    final = {"page_count": job["page_count"], "segments": segments, "flat": body.get("flat") is True,
             "sections": uses_sections(job)}
    # only the first save wins if the same job is saved twice at once
    if not db.update_job(job_id, "splitting", from_status="review", final_split=final, reviewed_at=utc_now(),
                         parts_count=len(splits.split_to_files(segments)), **renamed):
        return not_in_review(db.get_job(job_id))
    enqueue(SAVE, job_id)
    return jsonify(job_json(db.get_job(job_id)))


#the files in a zipped folder, for the librarian to check
@app.route("/jobs/<string:job_id>/zip", methods=["GET"])
@requires_band(MANAGE_SCORES)
def get_zip(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review" or not zip_scores.is_zip(job["filename"]):
        return not_in_review(job)
    return jsonify({"job": job_json(job), "scan": job["proposed_split"]})


#save the files the librarian chose from a zipped folder (the body is as import_scores.read_choices says)
@app.route("/jobs/<string:job_id>/zip", methods=["PUT"])
@requires_band(MANAGE_SCORES)
def save_zip_choices(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "review" or not zip_scores.is_zip(job["filename"]):
        return not_in_review(job)
    title, parts, problem = import_scores.read_choices(request.get_json(silent=True))
    if problem:
        return problem
    if zip_scores.unknown_files(job["proposed_split"], parts):
        return jsonify({"code": "bad_request", "description": "One of these files is not in the zip."}), 400
    final = {"source": "zip", "files": [{"id": i, "part": part, "score": is_score}
                                        for i, (part, is_score) in parts.items()]}
    # the title the librarian gave takes the place of the zip's name
    if not db.update_job(job_id, "splitting", from_status="review", final_split=final, reviewed_at=utc_now(),
                         filename=f"{title}.zip", parts_count=sum(not is_score for _, is_score in parts.values())):
        return not_in_review(db.get_job(job_id))
    enqueue(SAVE, job_id)
    return jsonify(job_json(db.get_job(job_id)))


#cancel an upload that is waiting to be checked
@app.route("/jobs/<string:job_id>", methods=["DELETE"])
@requires_band(MANAGE_SCORES)
def cancel_job(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if not db.update_job(job_id, "cancelled", from_status="review"):
        return not_in_review(db.get_job(job_id))
    job_files.current().delete(job_id)
    return jsonify(job_json(db.get_job(job_id)))


#why a new upload with this name can't start, as a response; None if it can
def new_upload_problem(filename, zips=False):
    if filename == '':
        return jsonify({"code": "no_file", "description": "No file selected"}), 400
    if not allowed_file(filename) and not (zips and zip_scores.is_zip(filename)):
        return jsonify({"code": "bad_file_type", "description": "Choose a PDF, or a .zip of a score's parts" if zips
                        else "Only PDF files are supported"}), 400
    if db.get_google_account(g.owner) is None:
        return drive_not_connected("Connect Google Drive before uploading")
    return None


#start an upload (plan step G3): make the job, and say where the browser sends the PDF. With Cloud Storage
#that is a signed URL to the bucket; otherwise the API itself (PUT /jobs/<id>/file). Then the browser
#calls POST /jobs/<id>/uploaded. Body: {"filename": ..., "size": bytes}
@app.route("/jobs", methods=["POST"])
@requires_band(MANAGE_SCORES)
def start_upload():
    body = request.get_json(silent=True) or {}
    filename = display_filename(str(body.get("filename") or ""))
    problem = new_upload_problem(filename, zips=True)
    if problem:
        return problem
    size = body.get("size")
    if isinstance(size, int) and size > MAX_UPLOAD_BYTES:
        return too_large()
    job_id = db.create_job(g.owner, filename, status="awaiting_file", band_id=g.band["id"])
    content_type = "application/zip" if zip_scores.is_zip(filename) else "application/pdf"
    target = job_files.current().upload_target(job_id, content_type)
    if target is None:
        target = {"url": f"/jobs/{job_id}/file", "method": "PUT", "headers": {"Content-Type": content_type},
                  "api": True}
    return jsonify({"job": job_json(db.get_job(job_id)), "upload": {"api": False, **target}}), 201


def not_awaiting_file(job):
    return jsonify({"code": "not_awaiting_file", "status": job["status"],
                    "description": "This upload is not waiting for its PDF."}), 409


#the PDF of an upload, sent to the API (when job files are not in Cloud Storage)
@app.route("/jobs/<string:job_id>/file", methods=["PUT"])
@requires_band(MANAGE_SCORES)
def receive_file(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "awaiting_file":
        return not_awaiting_file(job)
    job_files.current().save_score(job_id, request)
    return jsonify(job_json(job))


#the browser has sent the PDF: check it arrived, is a PDF and is not too big, then read it in the background
@app.route("/jobs/<string:job_id>/uploaded", methods=["POST"])
@requires_band(MANAGE_SCORES)
def file_uploaded(job_id):
    job = own_job(job_id)
    if job is None:
        return not_found()
    if job["status"] != "awaiting_file":
        return not_awaiting_file(job)
    files = job_files.current()
    size = files.score_size(job_id)
    if size is None:
        return jsonify({"code": "no_file", "description": "The PDF has not arrived. Upload it again."}), 400
    if size > MAX_UPLOAD_BYTES:
        problem = too_large()
    elif zip_scores.is_zip(job["filename"]):
        problem = None if files.score_head(job_id, 2) == b"PK" else (
            jsonify({"code": "bad_file_type", "description": "This file is not a zip file."}), 400)
    elif files.score_head(job_id, 5) != b"%PDF-":
        problem = jsonify({"code": "bad_file_type", "description": "This file is not a PDF."}), 400
    else:
        problem = None
    if problem:
        reason = problem[0].get_json()["description"]
        db.update_job(job_id, "error", from_status="awaiting_file", error=reason)
        telemetry.job_failed(log, job_id, "upload", reason, logging.WARNING)
        files.delete(job_id)
        return problem
    if not db.update_job(job_id, "queued", from_status="awaiting_file", band_id=g.band["id"]):
        return not_awaiting_file(db.get_job(job_id))
    enqueue(READ, job_id)
    return jsonify(job_json(db.get_job(job_id))), 202


#upload the pdf for an entire song in one request; it is split and put in the user's Drive in the background.
#Kept for small files and older clients: Cloud Run refuses requests over 32 MiB, so the app uses POST /jobs
@app.route('/', methods=['POST'])
@requires_band(MANAGE_SCORES)
def upload_file():
    file = request.files.get('file')
    if file is None:
        return jsonify({"code": "no_file", "description": "Request must include a 'file' field"}), 400
    filename = display_filename(file.filename or "")
    problem = new_upload_problem(filename)
    if problem:
        return problem

    job_id = db.create_job(g.owner, filename, band_id=g.band["id"])
    job_files.current().save_score(job_id, file)
    enqueue(READ, job_id)
    return jsonify(job_json(db.get_job(job_id))), 202


#Cloud Tasks runs a task by calling this (plan step G4). The reply is 200 once the task has run, even if
#the job failed (run_task records that), so Cloud Tasks only retries a task whose run was cut short
@app.route("/tasks/<string:kind>", methods=["POST"])
def run_cloud_task(kind):
    if not task_queue.caller_allowed(request.headers.get("Authorization")):
        return jsonify({"code": "forbidden", "description": "Only Cloud Tasks may run tasks"}), 403
    job_id = (request.get_json(silent=True) or {}).get("job_id")
    if kind not in (*TASKS, CONCERT, MOVE) or not isinstance(job_id, str):
        return jsonify({"code": "bad_task", "description": "Unknown task"}), 400
    run_task(kind, job_id)
    return jsonify({"kind": kind, "job_id": job_id})


#Cloud Scheduler calls this hourly in place of the cleanup thread
@app.route("/internal/cleanup", methods=["POST"])
def run_cleanup():
    if not task_queue.caller_allowed(request.headers.get("Authorization")):
        return jsonify({"code": "forbidden", "description": "Only Cloud Scheduler may run the cleanup"}), 403
    clean_up_work()
    return jsonify({"done": True})


_started = False


#start the background work: fail jobs a restart interrupted, then the worker thread and the hourly cleanup.
#the queue lives in this process, so the app must run as one process (gunicorn --workers 1, see wsgi.py)
def start_background():
    global _started
    if _started:
        return
    _started = True
    if task_queue.mode() == "cloudtasks":
        # Cloud Tasks and Cloud Scheduler do this work, and other instances may be mid-task: a new
        # instance must not fail their jobs as a restart would
        log.info("tasks run through Cloud Tasks; no worker thread or cleanup timer in this process")
        return
    recover_jobs()
    start_worker()
    start_cleanup()


if __name__ == '__main__':
    import dev_config
    for name, value in dev_config.load().items():
        log.warning('development setting from config/development.env: %s=%s', name, value)
    start_background()
    app.run(host='127.0.0.1', port=5002)

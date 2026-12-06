"""Flask API: upload a full score, split it per instrument, and put the parts in the user's Google Drive."""
import logging
import os
import re
import shutil
import threading
from queue import Queue

from flask import Flask, g, jsonify, request, send_from_directory
from flask_cors import CORS
from google.auth.exceptions import RefreshError
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

import db
import drive_client
import google_auth
from auth import register_auth_error_handler, requires_auth
from google_auth import google_bp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

# All paths are relative to this file, so the server works from any cwd.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOSTED_DIR = os.path.join(BASE_DIR, "hosted_files")  # old local zips; replaced by Drive (phase 4 removes)
WORK_DIR = os.path.join(BASE_DIR, "work")  # per-job scratch folders, removed after each job
SCORE_NAME = "score.pdf"  # local name of the uploaded pdf inside its job folder

ALLOWED_EXTENSIONS = {"pdf"}
FRONTEND_ORIGINS = os.environ.get(
    "FRONTEND_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100 MB per upload
# flask_cors answers OPTIONS pre-flights and adds the CORS headers to every response.
CORS(app, origins=FRONTEND_ORIGINS, allow_headers=["Authorization", "Content-Type"])
register_auth_error_handler(app)
app.register_blueprint(google_bp)

#setup queue for simple multithreading - could eventually be switched to celery
data_queue = Queue()


@app.errorhandler(RequestEntityTooLarge)
def handle_too_large(_ex):
    return jsonify({"code": "file_too_large", "description": "Upload is larger than 100 MB"}), 413


#use a user's email address to construct a folder to store files in (old local zips only)
def user_directory(user_email):
    return secure_filename(user_email).replace('.', '_')


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


#the name the user's file had, without any folder path some browsers include
def display_filename(filename):
    return re.split(r"[\\/]", filename)[-1].strip()


def score_title(filename):
    return os.path.splitext(filename)[0].strip() or "Score"


#Drive name for one part, eg. "Hands of Mercy - Tuba.pdf"
def part_name(title, instrument):
    return f"{title} - {instrument.title() if instrument else 'Unlabelled pages'}.pdf"


def job_dir_for(job_id):
    return os.path.join(WORK_DIR, job_id)


class JobError(Exception):
    """A failure with a message that is safe and useful to show the user."""


DRIVE_REVOKED_MESSAGE = "Google Drive access has expired or was removed. Connect Drive again."


#Google refuses the refresh token when the user revoked access, or (in Testing mode) after 7 days;
#forget the account so the app asks them to connect again. Returns True if that happened.
def disconnect_if_revoked(error, auth0_sub):
    if isinstance(error, RefreshError) and "invalid_grant" in str(error):
        db.delete_google_account(auth0_sub)
        return True
    return False


def split_parts(pdf_path, parts_dir):
    import pdf_page_titles  # imported lazily: loading easyocr/torch is slow
    return pdf_page_titles.split_score(pdf_path, parts_dir)


#put the original score and its parts in a new folder under the user's "Band PDF Manager" folder
def upload_to_drive(job, pdf_path, parts):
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
        drive_client.upload_file(service, pdf_path, f"{title}.pdf", folder_id,
                                 {"bpm_kind": "score", "bpm_job_id": job["id"]})
        for instrument, path in parts:
            drive_client.upload_file(service, path, part_name(title, instrument), folder_id,
                                     {"bpm_kind": "part", "bpm_job_id": job["id"], "bpm_instrument": instrument})
        return folder_id
    except RefreshError as e:
        if disconnect_if_revoked(e, job["auth0_sub"]):
            raise JobError(DRIVE_REVOKED_MESSAGE + " Then upload the PDF again.")
        raise


#split one uploaded score and upload the results, updating the job's status as it goes
def process_job(job_id):
    job = db.get_job(job_id)
    if job is None:
        log.warning("job %s vanished before it ran", job_id)
        return
    job_dir = job_dir_for(job_id)
    pdf_path = os.path.join(job_dir, SCORE_NAME)

    db.update_job(job_id, "processing")
    try:
        parts = split_parts(pdf_path, os.path.join(job_dir, "parts"))
    except Exception as e:
        raise JobError("Could not split this PDF. Check that it is a valid, unencrypted PDF.") from e
    if not parts:
        raise JobError("No pages were found in this PDF.")

    db.update_job(job_id, "uploading", parts_count=len(parts))
    try:
        folder_id = upload_to_drive(job, pdf_path, parts)
    except JobError:
        raise
    except Exception as e:
        raise JobError("Could not upload the parts to Google Drive. Try again later.") from e

    db.update_job(job_id, "done", drive_folder_id=folder_id)
    log.info("job %s done: %d parts -> folder %s", job_id, len(parts), folder_id)


#run one job; never raises, so one bad pdf can't stop the worker
def run_job(job_id):
    try:
        process_job(job_id)
    except Exception as e:
        log.exception("job %s failed", job_id)
        message = str(e) if isinstance(e, JobError) else "Something went wrong while processing this PDF."
        try:
            db.update_job(job_id, "error", error=message)
        except Exception:
            log.exception("could not record the failure of job %s", job_id)
    finally:
        shutil.rmtree(job_dir_for(job_id), ignore_errors=True)


#simple queue for now
def process_queue():
    while True:
        job = data_queue.get()
        run_job(job)
        data_queue.task_done()


def start_worker():
    threading.Thread(target=process_queue, daemon=True).start()


#the queue lives in memory, so jobs that were waiting when the server stopped are lost
def recover_jobs():
    failed = db.fail_unfinished_jobs("The server restarted before this job finished. Upload the PDF again.")
    if failed:
        log.warning("marked %d unfinished job(s) as failed after restart", failed)
    shutil.rmtree(WORK_DIR, ignore_errors=True)


def job_json(job):
    folder = job["drive_folder_id"]
    return {
        "id": job["id"],
        "filename": job["filename"],
        "status": job["status"],
        "parts_count": job["parts_count"],
        "error": job["error"],
        "drive_folder_url": drive_client.folder_url(folder) if folder else None,
        "created_at": job["created_at"],
        "updated_at": job["updated_at"],
    }


@app.route("/jobs", methods=["GET"])
@requires_auth
def list_jobs():
    return jsonify([job_json(j) for j in db.list_jobs(g.auth0_sub)])


def drive_file_json(f):
    return {"id": f["id"], "name": f["name"], "url": f.get("webViewLink"),
            "instrument": f.get("appProperties", {}).get("bpm_instrument")}


#the user's finished scores, newest first, each with the files still in their Drive
@app.route("/files", methods=["GET"])
@requires_auth
def list_files():
    creds = google_auth.get_credentials(g.auth0_sub)
    if creds is None:
        return jsonify({"code": "drive_not_connected", "description": "Connect Google Drive to see your parts"}), 409
    try:
        files = drive_client.list_job_files(drive_client.build_service(creds))
    except Exception as e:
        if disconnect_if_revoked(e, g.auth0_sub):
            return jsonify({"code": "drive_not_connected", "description": DRIVE_REVOKED_MESSAGE}), 409
        log.exception("listing Drive files failed")
        return jsonify({"code": "drive_error", "description": "Could not read your Google Drive. Try again."}), 502

    by_job = {}
    for f in files:
        by_job.setdefault(f.get("appProperties", {}).get("bpm_job_id"), []).append(f)

    scores = []
    for job in db.list_jobs(g.auth0_sub, limit=500):
        job_files = by_job.get(job["id"])
        if job["status"] != "done" or not job_files:
            continue  # unfinished, or its folder was deleted from Drive
        score = next((f for f in job_files if f["appProperties"].get("bpm_kind") == "score"), None)
        parts = sorted((f for f in job_files if f["appProperties"].get("bpm_kind") == "part"),
                       key=lambda f: f["name"].lower())
        scores.append({
            "job_id": job["id"],
            "title": score_title(job["filename"]),
            "created_at": job["created_at"],
            "folder_url": drive_client.folder_url(job["drive_folder_id"]),
            "score": drive_file_json(score) if score else None,
            "parts": [drive_file_json(f) for f in parts],
        })
    return jsonify(scores)


@app.route("/jobs/<string:job_id>", methods=["GET"])
@requires_auth
def get_job(job_id):
    job = db.get_job(job_id)
    # another user's job looks the same as a missing one
    if job is None or job["auth0_sub"] != g.auth0_sub:
        return jsonify({"code": "not_found", "description": "Job not found"}), 404
    return jsonify(job_json(job))


#serve a completed zip file
@app.route("/pdf/<string:filename>", methods=['GET'])
@requires_auth
def return_pdf(filename):
    user_dir = os.path.join(HOSTED_DIR, user_directory(g.current_user))
    filename = secure_filename(filename)
    if not os.path.isfile(os.path.join(user_dir, filename)):
        return jsonify({"code": "not_found", "description": f"File '{filename}' not found."}), 404
    return send_from_directory(user_dir, filename, as_attachment=True)


@app.route('/auth_get_list', methods=['GET'])
@requires_auth
def auth_get_list():
    user_dir = os.path.join(HOSTED_DIR, user_directory(g.current_user))
    files = []
    if os.path.isdir(user_dir):
        files = sorted(f for f in os.listdir(user_dir) if os.path.isfile(os.path.join(user_dir, f)))
    return jsonify(files)


#upload the pdf for an entire song; it is split and put in the user's Drive in the background
@app.route('/', methods=['POST'])
@requires_auth
def upload_file():
    file = request.files.get('file')
    if file is None:
        return jsonify({"code": "no_file", "description": "Request must include a 'file' field"}), 400
    filename = display_filename(file.filename or "")
    if filename == '':
        return jsonify({"code": "no_file", "description": "No file selected"}), 400
    if not allowed_file(filename):
        return jsonify({"code": "bad_file_type", "description": "Only PDF files are supported"}), 400
    if db.get_google_account(g.auth0_sub) is None:
        return jsonify({"code": "drive_not_connected",
                        "description": "Connect Google Drive before uploading"}), 409

    job_id = db.create_job(g.auth0_sub, filename)
    job_dir = job_dir_for(job_id)
    os.makedirs(job_dir, exist_ok=True)
    file.save(os.path.join(job_dir, SCORE_NAME))
    data_queue.put(job_id)
    return jsonify(job_json(db.get_job(job_id))), 202


if __name__ == '__main__':
    recover_jobs()
    start_worker()
    app.run(host='127.0.0.1', port=5002)

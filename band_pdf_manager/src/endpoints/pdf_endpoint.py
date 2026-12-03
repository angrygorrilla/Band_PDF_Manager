"""Flask API: upload a full score, split it per instrument, list and download the results."""
import logging
import os
import shutil
import tempfile
import threading
from queue import Queue

from flask import Flask, g, jsonify, request, send_from_directory
from flask_cors import CORS
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

import zip_file
from auth import register_auth_error_handler, requires_auth
from google_auth import google_bp

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger(__name__)

# All paths are relative to this file, so the server works from any cwd.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOSTED_DIR = os.path.join(BASE_DIR, "hosted_files")  # finished zips, one folder per user
WORK_DIR = os.path.join(BASE_DIR, "work")  # per-job scratch folders, removed after each job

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


#use a user's email address to construct a folder to store files in
def user_directory(user_email):
    return secure_filename(user_email).replace('.', '_')


def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


#do processing work on a pdf: split it into per-instrument pdfs and zip them into the user's folder
def process_pdf(pdf_path, job_dir, user):
    import pdf_page_titles  # imported lazily: loading easyocr/torch is slow

    parts_dir = os.path.join(job_dir, "parts")
    pdf_page_titles.end_to_end_pdf(pdf_path, parts_dir)
    user_dir = os.path.join(HOSTED_DIR, user_directory(user))
    os.makedirs(user_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(pdf_path))[0]
    final_path = os.path.join(user_dir, stem + ".zip")
    zip_file.zipdir(parts_dir, final_path)
    log.info("finished %s -> %s", pdf_path, final_path)


#run one job; never raises, so one bad pdf can't stop the worker
def run_job(job):
    pdf_path, job_dir, user = job
    try:
        process_pdf(pdf_path, job_dir, user)
    except Exception:
        log.exception("processing failed for %s", pdf_path)
    finally:
        shutil.rmtree(job_dir, ignore_errors=True)


#simple queue for now
def process_queue():
    while True:
        job = data_queue.get()
        run_job(job)
        data_queue.task_done()


def start_worker():
    threading.Thread(target=process_queue, daemon=True).start()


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


#upload the pdf for an entire song; it is split and zipped in the background
@app.route('/', methods=['POST'])
@requires_auth
def upload_file():
    file = request.files.get('file')
    if file is None:
        return jsonify({"code": "no_file", "description": "Request must include a 'file' field"}), 400
    if file.filename == '':
        return jsonify({"code": "no_file", "description": "No file selected"}), 400
    if not allowed_file(file.filename):
        return jsonify({"code": "bad_file_type", "description": "Only PDF files are supported"}), 400

    filename = secure_filename(file.filename)
    os.makedirs(WORK_DIR, exist_ok=True)
    job_dir = tempfile.mkdtemp(dir=WORK_DIR)
    pdf_path = os.path.join(job_dir, filename)
    file.save(pdf_path)
    data_queue.put((pdf_path, job_dir, g.current_user))

    zip_name = os.path.splitext(filename)[0] + ".zip"
    return jsonify({"message": "PDF queued for processing", "filename": zip_name}), 202


if __name__ == '__main__':
    start_worker()
    app.run(host='127.0.0.1', port=5002)

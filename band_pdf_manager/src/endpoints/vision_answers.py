"""Google Cloud Vision's answers, kept so that a page is sent to it only once (BPM_VISION_MODE=cached, see
ocr_vision.py). The test site uses this; the live app keeps no answers.

They are kept beside the job files (BPM_FILES, see job_files.py), one small JSON file a page, named after the
SHA-256 of the page's image:
- "local": BPM_VISION_ANSWERS, a folder on this machine
- "gcs": objects vision/<name>.json in the bucket. Its lifecycle rule covers only work/, so these stay.
"""
import json
import logging
import os

import job_files
import part_names

FOLDER = os.environ.get("BPM_VISION_ANSWERS", os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "data", "vision_answers"))
PREFIX = "vision/"

log = logging.getLogger(__name__)


def _blob(key):
    return job_files.current().bucket.blob(f"{PREFIX}{key}.json")


def _path(key):
    return os.path.join(FOLDER, f"{key}.json")


def _read(key):
    """The saved JSON text, or None."""
    if job_files.kind() == "gcs":
        from google.api_core.exceptions import NotFound
        try:
            return _blob(key).download_as_bytes()
        except NotFound:
            return None
    if not os.path.isfile(_path(key)):
        return None
    with open(_path(key), encoding="utf-8") as f:
        return f.read()


def load(key):
    """The page's lines (part_names.OcrLine), as Vision gave them the first time, or None if it was never sent."""
    data = _read(key)
    if data is None:
        return None
    return [part_names.OcrLine(text, tuple(box) if box else None) for text, box in json.loads(data)["lines"]]


def save(key, lines):
    """Keeps a page's lines. A failure only logs: the score has been read, and the page would just be sent again."""
    data = json.dumps({"lines": [[str(line), line.box] for line in lines]}, ensure_ascii=False)
    try:
        if job_files.kind() == "gcs":
            _blob(key).upload_from_string(data, content_type="application/json")
        else:
            os.makedirs(FOLDER, exist_ok=True)
            with open(_path(key), "w", encoding="utf-8") as f:
                f.write(data)
    except Exception:
        log.warning("Vision answer not saved", exc_info=True)

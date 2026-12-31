"""Read the text on score pages with Google Cloud Vision: the app's OCR.

Vision is the default (BPM_OCR=vision, see pdf_page_titles.read_pages); EasyOCR stays in pdf_page_titles.py
as an alternate route (BPM_OCR=easyocr). Chosen in plan step G0 of GCP_SERVERLESS_PLAN.md.

Credentials come from Application Default Credentials: on Cloud Run, the service's account; on a
development machine, `gcloud auth application-default login` with a quota project set
(`gcloud auth application-default set-quota-project <project>`), or GOOGLE_APPLICATION_CREDENTIALS.

Recorded mode, for development and testing: with BPM_VISION_MODE=recorded, Vision's answers come from
answers recorded earlier for the test scores (band_pdf_manager/vision_recordings/), so nothing is sent to
Google and none of the monthly quota is used. Unset, or "live", calls the real API: that is the default,
and what the live app uses. The local dev server turns recorded mode on from config/development.env.

Cached mode, for the test site: with BPM_VISION_MODE=cached, a page is sent to Google only the first time it is
seen. The answers are the recordings, then those saved from earlier (vision_answers.py). Only pages really sent
count towards the monthly limit.
"""
import base64
import glob
import hashlib
import json
import os
import struct

import fitz

import part_names
import vision_answers

ENDPOINT = os.environ.get("BPM_VISION_ENDPOINT", "https://vision.googleapis.com/v1/images:annotate")
SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]  # Vision, and Monitoring for the usage metric
ZOOM = 2  # a letter page becomes about 1224 x 1584 pixels: plenty for headers, small to send
BATCH = 4  # pages per request (Vision takes up to 16); keeps each request a few MB
TIMEOUT = 120  # seconds per request


class VisionError(Exception):
    """Vision could not read a page. user_message is safe to show the librarian."""

    user_message = "Google Cloud Vision could not read the pages. Try again later."


VISION_MODES = ("live", "recorded", "cached")
RECORDINGS_DIR = os.environ.get("BPM_VISION_RECORDINGS", os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "vision_recordings")))


def vision_mode():
    """"live" (the default: the real API), "recorded" (answers recorded for the test scores) or "cached" (the
    real API, but only once for each page)."""
    mode = os.environ.get("BPM_VISION_MODE", "live").strip().lower()
    if mode not in VISION_MODES:
        raise ValueError(f"BPM_VISION_MODE must be one of {', '.join(VISION_MODES)}, not {mode!r}")
    return mode


def recorded():
    return vision_mode() == "recorded"


class RecordingMissing(VisionError):
    user_message = ("Test mode: Google Cloud Vision answers are recorded only for the test scores, and this "
                    "score is not one of them. To read it for real, set BPM_VISION_MODE=live.")


def image_key(image):
    """What a recorded answer is filed under: the SHA-256 of the page image sent to Vision."""
    return hashlib.sha256(image).hexdigest()


class _Response:
    def __init__(self, status_code, body):
        self.status_code, self._body = status_code, body
        self.text = json.dumps(body)

    def json(self):
        return self._body


class RecordedSession:
    """Answers Vision requests from recordings (vision_recordings/*.json), the way the API would."""

    def __init__(self, folder):
        self.answers = {}
        for path in sorted(glob.glob(os.path.join(folder, "*.json"))):
            with open(path, encoding="utf-8") as f:
                for page in json.load(f)["pages"]:
                    self.answers[page["image_sha256"]] = (page["text"], page.get("boxes"))

    def response(self, image):
        """The API's response for one image, or None if it was not recorded."""
        key = image_key(image)
        if key not in self.answers:
            return None
        text, boxes = self.answers[key]
        if not text:
            return {}
        return {"textAnnotations": [{"description": text}] + _recorded_words(text, boxes, image_size(image))}

    def post(self, url, json=None, timeout=None):
        images = [base64.b64decode(request["image"]["content"]) for request in json["requests"]]
        responses = [self.response(image) for image in images]
        if None in responses:
            missing = image_key(images[responses.index(None)])
            raise RecordingMissing(f"no recorded Vision answer for page image {missing[:12]}")
        return _Response(200, {"responses": responses})


def _recorded_words(text, boxes, size):
    """Word annotations for a recorded page whose lines have boxes: one "word" per line, which lines_from
    matches back to its line. A recording made before boxes were kept has none, and its lines get no box."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not boxes or not size or len(boxes) != len(lines) or None in boxes:
        return []
    width, height = size
    return [{"description": line, "boundingPoly": {"vertices": [
        {"x": round(left * width), "y": round(top * height)}, {"x": round(right * width), "y": round(bottom * height)}]}}
        for line, (left, top, right, bottom) in zip(lines, boxes)]


_recorded_sessions = {}


def recorded_session():
    folder = RECORDINGS_DIR
    if folder not in _recorded_sessions:
        _recorded_sessions[folder] = RecordedSession(folder)
    return _recorded_sessions[folder]


_session = None


def session():
    """An authorised HTTP session, made once. Retries brief failures and rate limits."""
    global _session
    if _session is None:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        credentials, _ = google.auth.default(scopes=SCOPES)
        project = os.environ.get("BPM_VISION_PROJECT")
        if project and hasattr(credentials, "with_quota_project"):
            credentials = credentials.with_quota_project(project)
        _session = AuthorizedSession(credentials)
        retry = Retry(total=3, backoff_factor=2, status_forcelist=[429, 500, 502, 503, 504],
                      allowed_methods=["POST"])
        _session.mount("https://", HTTPAdapter(max_retries=retry))
    return _session


def page_image(page):
    """One page as a greyscale PNG, the way it is sent to Vision."""
    pixmap = page.get_pixmap(matrix=fitz.Matrix(ZOOM, ZOOM), colorspace=fitz.csGRAY)
    return pixmap.tobytes("png")


def image_size(png):
    """(width, height) of a PNG, from its header."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", png[16:24])


def lines_from(response, size=None):
    """The lines of text Vision found in one image, in reading order, like EasyOCR's list of strings.

    Each line is a part_names.OcrLine, which is a str. When the image's size (width, height) is given, each
    line also knows where it is on the page (box), from the positions of its words: part names are printed at
    the top left, so where a line is helps tell a part's name from other text (see part_names.line_weight)."""
    if "error" in response:
        raise VisionError(response["error"].get("message", "Vision could not read a page."))
    annotations = response.get("textAnnotations") or []
    if not annotations:
        return []
    # the first annotation is all the text on the image; the rest are single words
    lines = [line.strip() for line in annotations[0].get("description", "").split("\n") if line.strip()]
    boxes = _line_boxes(lines, annotations[1:], size) if size else [None] * len(lines)
    return [part_names.OcrLine(line, box) for line, box in zip(lines, boxes)]


def _line_boxes(lines, words, size):
    """The box round each line's words, as fractions of the page, or None where they can't be matched.

    Vision lists the words in the same order as the full text, so the words are matched to the lines by their
    letters. If they stop lining up, the rest of the lines get no box."""
    width, height = size
    boxes = []
    index = 0
    for line in lines:
        wanted = "".join(line.split())
        got, points = "", []
        while index < len(words) and len(got) < len(wanted):
            word = words[index]
            got += "".join(word.get("description", "").split())
            points += word.get("boundingPoly", {}).get("vertices", [])
            index += 1
        if got != wanted or not points or not width or not height:
            return boxes + [None] * (len(lines) - len(boxes))
        xs = [p.get("x", 0) for p in points]
        ys = [p.get("y", 0) for p in points]
        boxes.append((min(xs) / width, min(ys) / height, max(xs) / width, max(ys) / height))
    return boxes


def annotate(images):
    """Text lines for each image (PNG bytes), one request for all of them."""
    body = {"requests": [{
        "image": {"content": base64.b64encode(image).decode("ascii")},
        "features": [{"type": "TEXT_DETECTION"}],
        "imageContext": {"languageHints": ["en"]},
    } for image in images]}
    import google.auth.exceptions
    import requests

    try:
        http = recorded_session() if recorded() else session()
        resp = http.post(ENDPOINT, json=body, timeout=TIMEOUT)
    except (google.auth.exceptions.GoogleAuthError, requests.RequestException) as e:
        raise VisionError(f"Could not reach Vision: {e}") from e
    if resp.status_code != 200:
        raise VisionError(f"Vision returned HTTP {resp.status_code}: {resp.text[:300]}")
    responses = resp.json().get("responses", [])
    if len(responses) != len(images):
        raise VisionError(f"Vision answered for {len(responses)} of {len(images)} pages.")
    return [lines_from(r, image_size(image)) for r, image in zip(responses, images)]


#Monthly limit. Google Cloud Vision can only be limited per minute, so the app keeps its own count of the
#pages it sends each month (db.vision_usage) and refuses a score that would go past MONTHLY_PAGES.
#Months are UTC calendar months (Google bills by Pacific time, so they differ by a few hours).
MONTHLY_PAGES = int(os.environ.get("BPM_VISION_MONTHLY_PAGES", "1000"))


class VisionLimitError(VisionError):
    pass


def this_month():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m")


def read_pdf_pages(doc, count):
    """Text lines for each of the first `count` pages of an open PDF, a few pages per request."""
    mode = vision_mode()
    if mode == "recorded":
        return [lines for start in range(0, count, BATCH)
                for lines in annotate([page_image(doc.load_page(i)) for i in range(start, min(start + BATCH, count))])]
    if mode == "cached":
        return _read_new_pages(doc, count)
    return _send_pages(doc, range(count), f"{count} pages")


def _read_new_pages(doc, count):
    """Cached mode: sends only the pages that have no answer yet, and saves theirs."""
    texts = [_known_answer(page_image(doc.load_page(i))) for i in range(count)]
    new = [i for i, lines in enumerate(texts) if lines is None]
    if new:
        for i, lines in zip(new, _send_pages(doc, new, f"{len(new)} new pages", save=True)):
            texts[i] = lines
    return texts


def _known_answer(image):
    response = recorded_session().response(image)
    return vision_answers.load(image_key(image)) if response is None else lines_from(response, image_size(image))


def _send_pages(doc, pages, what, save=False):
    """Text lines for these pages (numbered from 0), from the API. what says how many there are, for the error.

    They are counted against this month's limit before any is sent."""
    import db

    month, count = this_month(), len(pages)
    total = db.reserve_vision_pages(month, count, MONTHLY_PAGES)
    if total is None:
        used = db.vision_pages_used(month)
        error = VisionLimitError(f"monthly Vision limit: {used} of {MONTHLY_PAGES} pages used, score has {what}")
        error.user_message = (f"This score has {what}, but only {max(0, MONTHLY_PAGES - used)} of this "
                              f"month's {MONTHLY_PAGES} pages for reading scores are left. It can be read next month, "
                              "or once the limit is raised.")
        raise error
    texts = []
    try:
        for start in range(0, count, BATCH):
            images = [page_image(doc.load_page(i)) for i in pages[start:start + BATCH]]
            answers = annotate(images)
            texts.extend(answers)
            if save:  # after each request, so a score that fails half way sends only the rest next time
                for image, lines in zip(images, answers):
                    vision_answers.save(image_key(image), lines)
    finally:
        if len(texts) < count:  # pages never read are not counted
            db.release_vision_pages(month, count - len(texts))
            total -= count - len(texts)
        usage_metric.report(total)
    return texts


class _UsageMetric:
    """Reports this month's Vision page count to Cloud Monitoring, where alert policies email at 50% and 75%
    of the limit (set up by tools/setup_vision_alerts.py). A failure here only logs: it never stops a read."""

    TYPE = "custom.googleapis.com/band_pdf_manager/vision_pages_this_month"

    def project(self):
        project = os.environ.get("BPM_GCP_PROJECT") or os.environ.get("BPM_VISION_PROJECT")
        if not project:
            credentials = session().credentials
            project = getattr(credentials, "quota_project_id", None)
        return project

    def report(self, pages):
        import logging
        from datetime import datetime, timezone
        try:
            project = self.project()
            if not project:
                return
            now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            body = {"timeSeries": [{
                "metric": {"type": self.TYPE, "labels": {"limit": str(MONTHLY_PAGES)}},
                "resource": {"type": "global", "labels": {"project_id": project}},
                "points": [{"interval": {"endTime": now}, "value": {"int64Value": str(pages)}}],
            }]}
            resp = session().post(f"https://monitoring.googleapis.com/v3/projects/{project}/timeSeries",
                                  json=body, timeout=30)
            if resp.status_code != 200:
                logging.getLogger(__name__).warning("Vision usage not reported (HTTP %s): %s",
                                                    resp.status_code, resp.text[:300])
        except Exception:
            logging.getLogger(__name__).warning("Vision usage not reported", exc_info=True)


usage_metric = _UsageMetric()

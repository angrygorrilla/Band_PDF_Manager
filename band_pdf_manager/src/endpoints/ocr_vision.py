"""Read the text on score pages with Google Cloud Vision: the app's OCR.

Vision is the default (BPM_OCR=vision, see pdf_page_titles.read_pages); EasyOCR stays in pdf_page_titles.py
as an alternate route (BPM_OCR=easyocr). Chosen in plan step G0 of GCP_SERVERLESS_PLAN.md.

Credentials come from Application Default Credentials: on Cloud Run, the service's account; on a
development machine, `gcloud auth application-default login` with a quota project set
(`gcloud auth application-default set-quota-project <project>`), or GOOGLE_APPLICATION_CREDENTIALS.
"""
import base64
import os

import fitz

ENDPOINT = os.environ.get("BPM_VISION_ENDPOINT", "https://vision.googleapis.com/v1/images:annotate")
SCOPES = ["https://www.googleapis.com/auth/cloud-vision"]
ZOOM = 2  # a letter page becomes about 1224 x 1584 pixels: plenty for headers, small to send
BATCH = 4  # pages per request (Vision takes up to 16); keeps each request a few MB
TIMEOUT = 120  # seconds per request


class VisionError(Exception):
    """Vision could not read a page. user_message is safe to show the librarian."""

    user_message = "Google Cloud Vision could not read the pages. Try again later."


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


def lines_from(response):
    """The lines of text Vision found in one image, in reading order, like EasyOCR's list of strings."""
    if "error" in response:
        raise VisionError(response["error"].get("message", "Vision could not read a page."))
    annotations = response.get("textAnnotations") or []
    if not annotations:
        return []
    # the first annotation is all the text on the image; the rest are single words
    return [line.strip() for line in annotations[0].get("description", "").split("\n") if line.strip()]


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
        resp = session().post(ENDPOINT, json=body, timeout=TIMEOUT)
    except (google.auth.exceptions.GoogleAuthError, requests.RequestException) as e:
        raise VisionError(f"Could not reach Vision: {e}") from e
    if resp.status_code != 200:
        raise VisionError(f"Vision returned HTTP {resp.status_code}: {resp.text[:300]}")
    responses = resp.json().get("responses", [])
    if len(responses) != len(images):
        raise VisionError(f"Vision answered for {len(responses)} of {len(images)} pages.")
    return [lines_from(r) for r in responses]


def read_pdf_pages(doc, count):
    """Text lines for each of the first `count` pages of an open PDF, a few pages per request."""
    texts = []
    for start in range(0, count, BATCH):
        images = [page_image(doc.load_page(i)) for i in range(start, min(start + BATCH, count))]
        texts.extend(annotate(images))
    return texts

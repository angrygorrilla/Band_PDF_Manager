"""Where a job's files are kept while it is worked on: the uploaded score, and the page images the
librarian checks the split against.

BPM_FILES picks where (plan step G2 in GCP_SERVERLESS_PLAN.md):
- "local" (the default): folders on this machine, BPM_WORK_DIR/<job>/score.pdf and .../pages/<n>.png
- "gcs": a Cloud Storage bucket (BPM_BUCKET), objects work/<job>/score.pdf and work/<job>/pages/<n>.png.
  Cloud Run's disk does not last, so the hosted app keeps them there.

The browser sends a score straight to where it is kept (plan step G3): upload_target(job_id) says where.
With Cloud Storage that is a signed URL to the bucket, so a big scan never passes through Cloud Run
(which refuses requests over 32 MiB); locally there is none, and the browser sends it to the API.

The worker reads and splits a score inside workspace(job_id): a folder holding score.pdf, where page
images are written to pages/. Locally that is the job's own folder; with Cloud Storage it is a temporary
copy, and the page images written there are uploaded when the work succeeds.
"""
import glob
import os
import shutil
import tempfile
from contextlib import contextmanager
from datetime import timedelta

SCORE_NAME = "score.pdf"
PAGES_DIR = "pages"
WORK_DIR = os.environ.get("BPM_WORK_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "work"))
KINDS = ("local", "gcs")


def job_dir(job_id):
    """A job's folder on this machine (local files only)."""
    return os.path.join(WORK_DIR, job_id)


def _stream(upload):
    """The readable file in an upload (werkzeug's FileStorage keeps it in .stream)."""
    return getattr(upload, "stream", upload)


UPLOAD_MINUTES = 15  # how long a signed upload URL works
CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"  # what the IAM signing API needs


class LocalFiles:
    def upload_target(self, job_id, content_type="application/pdf"):
        """None: the browser sends the score to the API (PUT /jobs/<id>/file)."""
        return None

    def _score(self, job_id):
        return os.path.join(job_dir(job_id), SCORE_NAME)

    def score_size(self, job_id):
        """The uploaded score's size in bytes, or None if it has not arrived."""
        return os.path.getsize(self._score(job_id)) if os.path.isfile(self._score(job_id)) else None

    def score_head(self, job_id, count):
        with open(self._score(job_id), "rb") as f:
            return f.read(count)

    def save_score(self, job_id, upload):
        os.makedirs(job_dir(job_id), exist_ok=True)
        with open(os.path.join(job_dir(job_id), SCORE_NAME), "wb") as f:
            shutil.copyfileobj(_stream(upload), f)

    @contextmanager
    def workspace(self, job_id):
        yield job_dir(job_id)

    def read_page(self, job_id, page):
        """The PNG of one page (numbered from 1), or None."""
        path = os.path.join(job_dir(job_id), PAGES_DIR, f"{page}.png")
        if not os.path.isfile(path):
            return None
        with open(path, "rb") as f:
            return f.read()

    def delete(self, job_id):
        shutil.rmtree(job_dir(job_id), ignore_errors=True)

    def job_ids(self):
        """Every job that has files."""
        return os.listdir(WORK_DIR) if os.path.isdir(WORK_DIR) else []


class CloudStorageFiles:
    PREFIX = "work/"

    def __init__(self, bucket=None):
        self._bucket = bucket  # a google.cloud.storage Bucket, or a test's stand-in for one
        self._signer = None  # credentials for signing upload URLs (see _signing)

    @property
    def bucket(self):
        if self._bucket is None:
            from google.cloud import storage

            name = os.environ.get("BPM_BUCKET")
            if not name:
                raise ValueError("BPM_FILES=gcs needs BPM_BUCKET, the Cloud Storage bucket for job files")
            project = os.environ.get("BPM_GCP_PROJECT") or None
            self._bucket = storage.Client(project=project).bucket(name)
        return self._bucket

    def _name(self, job_id, *parts):
        return self.PREFIX + "/".join((job_id, *parts))

    def upload_target(self, job_id, content_type="application/pdf"):
        """A signed URL the browser PUTs the score (or a zip of its parts, see zip_scores.py) to, valid for UPLOAD_MINUTES."""
        url = self.bucket.blob(self._name(job_id, SCORE_NAME)).generate_signed_url(
            version="v4", method="PUT", content_type=content_type,
            expiration=timedelta(minutes=UPLOAD_MINUTES), **self._signing())
        return {"url": url, "method": "PUT", "headers": {"Content-Type": content_type}}

    def _signing(self):
        """On Cloud Run the credentials hold no private key, so the URL is signed through the IAM API with
        the service account's access token (the account needs roles/iam.serviceAccountTokenCreator on itself).

        The storage client's own token is scoped to Cloud Storage only, and the IAM API refuses it
        ("insufficient authentication scopes"), so signing uses separate credentials scoped to cloud-platform."""
        credentials = getattr(getattr(self.bucket, "client", None), "_credentials", None)
        if credentials is None or hasattr(credentials, "sign_bytes"):
            return {}
        from google.auth.transport.requests import Request

        if self._signer is None:
            import google.auth

            self._signer, _ = google.auth.default(scopes=[CLOUD_PLATFORM_SCOPE])
        if not self._signer.valid:
            self._signer.refresh(Request())
        return {"service_account_email": self._signer.service_account_email, "access_token": self._signer.token}

    def score_size(self, job_id):
        blob = self.bucket.get_blob(self._name(job_id, SCORE_NAME))
        return blob.size if blob is not None else None

    def score_head(self, job_id, count):
        return self.bucket.blob(self._name(job_id, SCORE_NAME)).download_as_bytes(start=0, end=count - 1)

    def save_score(self, job_id, upload):
        self.bucket.blob(self._name(job_id, SCORE_NAME)).upload_from_file(
            _stream(upload), content_type="application/pdf")

    @contextmanager
    def workspace(self, job_id):
        folder = tempfile.mkdtemp(prefix=f"bpm-{job_id}-")
        try:
            self.bucket.blob(self._name(job_id, SCORE_NAME)).download_to_filename(
                os.path.join(folder, SCORE_NAME))
            yield folder
            for path in sorted(glob.glob(os.path.join(folder, PAGES_DIR, "*.png"))):
                self.bucket.blob(self._name(job_id, PAGES_DIR, os.path.basename(path))).upload_from_filename(
                    path, content_type="image/png")
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def read_page(self, job_id, page):
        from google.api_core.exceptions import NotFound

        try:
            return self.bucket.blob(self._name(job_id, PAGES_DIR, f"{page}.png")).download_as_bytes()
        except NotFound:
            return None

    def delete(self, job_id):
        from google.api_core.exceptions import NotFound

        for blob in list(self.bucket.list_blobs(prefix=self._name(job_id, ""))):
            try:
                blob.delete()
            except NotFound:  # deleted meanwhile, eg. by the bucket's lifecycle rule
                pass

    def job_ids(self):
        listing = self.bucket.list_blobs(prefix=self.PREFIX, delimiter="/")
        list(listing)  # the folder-like prefixes are known once the listing has been read
        return [prefix[len(self.PREFIX):].rstrip("/") for prefix in listing.prefixes]


_current = {}


def kind():
    value = os.environ.get("BPM_FILES", "local").strip().lower()
    if value not in KINDS:
        raise ValueError(f"BPM_FILES must be one of {', '.join(KINDS)}, not {value!r}")
    return value


def current():
    """The job files for this process, as BPM_FILES says."""
    which = kind()
    if which not in _current:
        _current[which] = LocalFiles() if which == "local" else CloudStorageFiles()
    return _current[which]

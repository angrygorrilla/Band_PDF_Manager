"""Where a job's files are kept while it is worked on: the uploaded score, and the page images the
librarian checks the split against.

BPM_FILES picks where (plan step G2 in GCP_SERVERLESS_PLAN.md):
- "local" (the default): folders on this machine, BPM_WORK_DIR/<job>/score.pdf and .../pages/<n>.png
- "gcs": a Cloud Storage bucket (BPM_BUCKET), objects work/<job>/score.pdf and work/<job>/pages/<n>.png.
  Cloud Run's disk does not last, so the hosted app keeps them there.

The worker reads and splits a score inside workspace(job_id): a folder holding score.pdf, where page
images are written to pages/. Locally that is the job's own folder; with Cloud Storage it is a temporary
copy, and the page images written there are uploaded when the work succeeds.
"""
import glob
import os
import shutil
import tempfile
from contextlib import contextmanager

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


class LocalFiles:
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

"""Where the screenshots sent with bug reports are kept, beside the job files (BPM_FILES, see job_files.py):
- "local": a folder next to the SQLite database, report_screenshots/<report>
- "gcs": the job files' bucket, objects reports/<report>. The bucket's lifecycle rule deletes only work/, and
  the job cleanup looks only there, so a screenshot stays until its report is deleted.
"""
import os

import db
import job_files


def _path(report_id):
    return os.path.join(os.path.dirname(db.DB_PATH), "report_screenshots", report_id)


def _blob(report_id):
    return job_files.current().bucket.blob(f"reports/{report_id}")


def save(report_id, data, content_type):
    if job_files.kind() == "gcs":
        _blob(report_id).upload_from_string(data, content_type=content_type)
        return
    os.makedirs(os.path.dirname(_path(report_id)), exist_ok=True)
    with open(_path(report_id), "wb") as f:
        f.write(data)


def read(report_id):
    """The screenshot's bytes, or None."""
    if job_files.kind() == "gcs":
        from google.api_core.exceptions import NotFound

        try:
            return _blob(report_id).download_as_bytes()
        except NotFound:
            return None
    if not os.path.isfile(_path(report_id)):
        return None
    with open(_path(report_id), "rb") as f:
        return f.read()


def delete(report_id):
    if job_files.kind() == "gcs":
        from google.api_core.exceptions import NotFound

        try:
            _blob(report_id).delete()
        except NotFound:
            pass
    elif os.path.isfile(_path(report_id)):
        os.remove(_path(report_id))

"""Deleting a band. It is hidden at once, and its scores are queued: a week later the hourly cleanup removes them.

Until then the person whose Drive the band is kept in, who is the only one who may delete it, can bring it back just
as it was. Once the removal has begun they can't.

What goes, for that band only, is found by the tags the app puts on what it makes:
- each score's folder, with everything in it, and each concert's folders (after ending the players' access): to
  the trash, where Google keeps them for about 30 more days
- files that were in the Drive already and only added (import_scores.py) stay where they are: they are only forgotten
- then the app's own records: scores, sections, concerts, members, and last the band

A record is deleted only after its files have been dealt with. So if Drive is disconnected, or fails part way,
the next cleanup carries on from there, for as long as it takes.
"""
import logging
from datetime import datetime, timedelta, timezone

import concerts
import db
import drive_client
import google_auth
import import_scores
import job_files

log = logging.getLogger(__name__)

KEPT_FOR = timedelta(days=7)


#when the scores of a deleted band are removed, as ISO text
def removed_after(band):
    return (datetime.fromisoformat(band["deleted_at"]) + KEPT_FOR).isoformat()


#remove what is left of every band deleted over a week ago. Never raises: one that fails is tried again in an hour
def remove_deleted():
    cutoff = (datetime.now(timezone.utc) - KEPT_FOR).isoformat()
    for band in db.list_deleted_bands():
        if band["deleted_at"] >= cutoff:
            continue
        try:
            _remove(band, cutoff)
        except Exception as e:
            if google_auth.disconnect_if_revoked(e, band["drive_sub"]):
                log.warning("band %s: its Drive is not connected any more, so its scores are still there", band["id"])
            else:
                log.exception("could not remove the deleted band %s; trying again at the next cleanup", band["id"])


def _jobs(band):
    return db.list_jobs(band["drive_sub"], 500, band["id"])


def _remove(band, cutoff):
    owner, band_id = band["drive_sub"], band["id"]
    creds = google_auth.get_credentials(owner)
    if creds is None:
        log.info("band %s: waiting for its Drive to be connected, to remove its scores", band_id)
        return
    if any(j["status"] in db.UNFINISHED_STATUSES for j in _jobs(band)) \
            or any(c["status"] in db.BUSY_CONCERT for c in db.list_concerts(owner, band_id)):
        return  # still being worked on
    # from here on it can't be brought back. False if it was brought back just now
    if not db.start_band_removal(band_id, cutoff):
        return
    service = drive_client.build_service(creds)

    for concert in db.list_concerts(owner, band_id):
        concerts.Update(concert, service).trash_everything()
        db.delete_concert(concert["id"], db.IDLE_CONCERT)

    folders, files = {}, {}
    for f in drive_client.list_job_folders(service):
        folders.setdefault(f["appProperties"].get("bpm_job_id"), []).append(f["id"])
    for f in drive_client.list_job_files(service):
        files.setdefault(f["appProperties"].get("bpm_job_id"), []).append(f["id"])
    removed = 0
    while jobs := _jobs(band):
        for job in jobs:
            if job.get("imported"):
                import_scores.untag(service, files.get(job["id"], []))
            else:
                for folder_id in folders.get(job["id"], []):
                    drive_client.trash(service, folder_id)
            job_files.current().delete(job["id"])
            db.delete_job(job["id"])
            removed += 1

    for section in db.list_sections(owner, band_id):
        db.delete_section(section["id"])
    db.delete_band(band_id)
    log.info("band %s removed, with %d scores and uploads", band_id, removed)

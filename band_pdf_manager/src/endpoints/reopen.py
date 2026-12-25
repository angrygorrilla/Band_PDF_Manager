"""Opening a saved score again, to fix how it was split.

Reopening makes a second job that `replaces` the saved one. It goes through review like an upload, starting from
the split that was saved, so until the librarian saves it the score, its files and its concerts are as they were.
Saving puts the changes into the score's own folder and record:

- a part with the same name, pages and folder keeps its file, and so its link;
- the others are uploaded as new files, and the files they replace are then moved to the trash;
- the full score keeps its file, with new bookmarks. Its bpm_rev tag counts these saves: it tells concerts.py
  that a part gone from the score was replaced, not lost.
"""
import logging

import bookmarks
import db
import drive_client
import splits

log = logging.getLogger(__name__)

GONE_MESSAGE = "This score is no longer in your Google Drive, so it can't be changed."


class ReopenError(Exception):
    """A failure with a message that is safe and useful to show the user."""


#the files of one saved score that are in Drive: (the full score, [the parts])
def score_files(service, job_id):
    files = [f for f in drive_client.list_job_files(service) if f["appProperties"].get("bpm_job_id") == job_id]
    score = next((f for f in files if f["appProperties"].get("bpm_kind") == "score"), None)
    if score is None:
        raise ReopenError(GONE_MESSAGE)
    return score, [f for f in files if f["appProperties"].get("bpm_kind") == "part"]


#the split `saved` (a job) was saved with, as a proposal for review; None if it doesn't fit the pdf
def saved_split(saved, pdf_path):
    final, scan = saved["final_split"], saved["proposed_split"] or {}
    if not final or bookmarks.page_count(pdf_path) != final["page_count"]:
        return None  # saved before splits were kept, or the pdf was changed in Drive
    count = final["page_count"]
    text = scan.get("ocr_text_per_page") or []
    return {
        "page_count": count,
        "segments": [{**seg, "name": name}
                     for seg, name in zip(final["segments"], splits.segment_names(final["segments"]))],
        "ocr_text_per_page": text if len(text) == count else [[] for _ in range(count)],
        "source": "saved",
    }


#{part name key: (its pages, its folder's name key)} of a split
def _layout(segments):
    return {splits.name_key(name): (pages, folder and splits.name_key(folder))
            for (name, pages), folder in zip(splits.split_to_files(segments), splits.drive_folders(segments))}


#put the split of `job` in place of the one `saved` has. parts are [(name, path)] for the new split, folders the
#folder each goes in, and score_path the bookmarked full score; file_name(part name) is what a part's file is called
def replace_files(service, saved, job, parts, folders, score_path, file_name):
    score, old = score_files(service, saved["id"])
    before = _layout(saved["final_split"]["segments"]) if saved["final_split"] else {}
    after = _layout(job["final_split"]["segments"])
    in_drive = {splits.name_key(f["appProperties"].get("bpm_instrument") or "") for f in old}
    unchanged = {key for key, layout in after.items() if before.get(key) == layout and key in in_drive}

    folder_ids = {splits.name_key(f["name"]): f["id"] for f in drive_client.list_instrument_folders(service, saved["id"])}
    tags = {"bpm_job_id": saved["id"]}
    added = []
    try:
        for (name, path), folder in zip(parts, folders):
            if splits.name_key(name) in unchanged:
                continue
            parent_id = saved["drive_folder_id"]
            if folder:
                key = splits.name_key(folder)
                if key not in folder_ids:
                    folder_ids[key] = drive_client.create_folder(
                        service, folder, parent_id, {**tags, "bpm_kind": "instrument"})
                parent_id = folder_ids[key]
            added.append(drive_client.upload_file(service, path, file_name(name), parent_id,
                                                  {**tags, "bpm_kind": "part", "bpm_instrument": name}))
        rev = int(score["appProperties"].get("bpm_rev") or 0) + 1
        drive_client.replace_file(service, score["id"], score_path, {"bpm_rev": str(rev)})
    except Exception:
        # the score is as it was: take back the new parts, so there are not two of each
        for file_id in added:
            try:
                drive_client.trash(service, file_id)
            except Exception:
                log.exception("job %s: could not take back file %s", job["id"], file_id)
        raise

    # the record first: from here on the new files are the score's
    db.update_job(saved["id"], "done", from_status="done", final_split=job["final_split"],
                  page_count=job["page_count"], parts_count=len(parts))
    left = []
    for f in old:
        if splits.name_key(f["appProperties"].get("bpm_instrument") or "") not in unchanged:
            try:
                drive_client.trash(service, f["id"])
            except Exception:
                log.exception("job %s: could not trash replaced file %s", job["id"], f["id"])
                left.append(f["name"])
    if left:
        raise ReopenError("Your changes are saved, but these old files could not be moved to the trash. "
                          f"Delete them in Google Drive: {', '.join(left)}")
    log.info("job %s: score %s changed, %d parts new, %d kept", job["id"], saved["id"], len(added), len(unchanged))

"""Opening a saved score again, to fix how it was split.

Reopening makes a second job that `replaces` the saved one. It goes through review like an upload, starting from
the split that was saved, so until the librarian saves it the score, its files and its concerts are as they were.
Saving puts the changes into the score's own folder and record:

- a part with the same name, pages and folder keeps its file, and so its link;
- the others are uploaded as new files, and the files they replace are then moved to the trash;
- the full score keeps its file, with new bookmarks. Its bpm_rev tag counts these saves: it tells concerts.py
  that a part gone from the score was replaced, not lost;
- if the piece was given another name, its folder and the files it keeps are renamed.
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
        "listed": scan.get("listed"),
        "conductor_pages": scan.get("conductor_pages", []) if len(text) == count else [],
    }


#{part name key: (its pages, its folder's name key)} of a split
def _layout(split):
    segments = split["segments"]
    return {splits.name_key(name): (pages, folder and splits.name_key(folder))
            for (name, pages), folder in zip(splits.split_to_files(segments),
                                             splits.drive_folders(segments, split.get("flat", False)))}


#put the split of `job` in place of the one `saved` has. parts are [(name, path)] for the new split, folders the
#folder each goes in, and score_path the bookmarked full score; file_name(part name) is what a part's file is called.
#title is the piece's new name, or None if it keeps the one it has
def replace_files(service, saved, job, parts, folders, score_path, file_name, title=None):
    score, old = score_files(service, saved["id"])
    before = _layout(saved["final_split"]) if saved["final_split"] else {}
    after = _layout(job["final_split"])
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
                  page_count=job["page_count"], parts_count=len(parts), filename=job["filename"])
    left, misnamed = [], []

    def rename(file_id, old_name, name):
        try:
            drive_client.rename(service, file_id, name)
        except Exception:
            log.exception("job %s: could not rename %s", job["id"], file_id)
            misnamed.append(old_name)
    if title:
        rename(saved["drive_folder_id"], "the score's folder", title)
        rename(score["id"], score["name"], f"{title}.pdf")
    for f in old:
        part = f["appProperties"].get("bpm_instrument") or ""
        if splits.name_key(part) in unchanged:
            if title:
                rename(f["id"], f["name"], file_name(part))
        else:
            try:
                drive_client.trash(service, f["id"])
            except Exception:
                log.exception("job %s: could not trash replaced file %s", job["id"], f["id"])
                left.append(f["name"])
    problems = []
    if left:
        problems.append("these old files could not be moved to the trash. "
                        f"Delete them in Google Drive: {', '.join(left)}")
    if misnamed:
        problems.append(f"these could not be renamed. Rename them in Google Drive: {', '.join(misnamed)}")
    if problems:
        raise ReopenError(f"Your changes are saved, but {'. Also, '.join(problems)}")
    log.info("job %s: score %s changed, %d parts new, %d kept", job["id"], saved["id"], len(added), len(unchanged))

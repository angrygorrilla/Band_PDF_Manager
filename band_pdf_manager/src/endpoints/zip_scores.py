"""Adding a score that is already split, from a zipped folder of its parts.

It goes the way any upload does (pdf_endpoint.py): the browser sends the .zip where a score's PDF would go, the
worker reads it, the librarian checks which part each file is, and the worker saves the files to Drive. What is
read is a list of files in place of a split:

    proposed_split  {"source": "zip", "title", "use", "files": [{"id", "name", "folder", "problem", "suggestions"...}]}
    final_split     {"source": "zip", "files": [{"id", "part", "score"}]}

An id is the file's place in the zip. Names in a zip can be anything, so they are only ever shown, never used as
paths. Files are taken out one at a time, since Cloud Run's disk is its memory.
"""
import os
import re
import unicodedata
import zipfile
import zlib

import file_names
import splits

MAX_FILES = 200
MAX_ENTRIES = 5000
NOT_PDF = "Not a PDF"
LOCKED = "Protected with a password"
DAMAGED = "Can’t be read"
CHUNK = 1024 * 1024
# Drive names a downloaded folder "Sleigh Ride-20261227T064012Z-1-001.zip"
_DRIVE_STAMP = re.compile(r"-\d{8}T\d{6}Z(?:-\d+)*$")
_READ_ERRORS = (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError, ValueError, zlib.error)


class ZipError(Exception):
    """A problem with the zip, with a message for the librarian."""


def is_zip(filename):
    return filename.lower().endswith(".zip")


def _path(info):
    """The folders and name of an entry. Macs write names in UTF-8 without saying so."""
    name = info.filename
    if not info.flag_bits & 0x800:
        try:
            name = name.encode("cp437").decode("utf-8")
        except UnicodeError:
            pass
    return [p for p in re.split(r"[\\/]", unicodedata.normalize("NFC", name)) if p not in ("", ".")]


def _hidden(path):
    """What macOS and Windows add to a zip without being asked."""
    return "__MACOSX" in path or path[-1].startswith("._") or path[-1].lower() in (".ds_store", "thumbs.db", "desktop.ini")


def _problem(archive, info, name, max_bytes):
    if info.flag_bits & 0x1:
        return LOCKED
    if not name.lower().endswith(".pdf"):
        return NOT_PDF
    if info.file_size > max_bytes:
        return f"Larger than {max_bytes // (1024 * 1024)} MB"
    try:
        with archive.open(info) as f:
            return None if b"%PDF-" in f.read(1024) else NOT_PDF
    except _READ_ERRORS:
        return DAMAGED


def _title(read, paths, filename):
    """From the file names, or the folder holding everything, or the zip's own name."""
    if read["title"]:
        return read["title"]
    shared = []
    for level in zip(*(p[:-1] for p in paths)):
        if len(set(level)) > 1:
            break
        shared.append(level[0])
    # the innermost that isn't an instrument: "Music/Sleigh Ride/Trumpets"
    for folder in reversed(shared):
        if file_names.read_part(folder) is None:
            return folder
    return _DRIVE_STAMP.sub("", os.path.splitext(filename)[0]).replace("_", " ").strip()


def read(path, filename, max_bytes):
    """What is in the zip, for the librarian to check."""
    try:
        archive = zipfile.ZipFile(path)
    except _READ_ERRORS as e:
        raise ZipError("Could not open this zip file. Zip the folder again, and upload it.") from e
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise ZipError(f"That is more than {MAX_FILES} files. Zip one score at a time.")
        entries = []
        for i, info in enumerate(infos):
            entry_path = _path(info)
            if entry_path and not info.is_dir() and not _hidden(entry_path):
                entries.append((i, info, entry_path))
        if len(entries) > MAX_FILES:
            raise ZipError(f"That is more than {MAX_FILES} files. Zip one score at a time.")
        entries.sort(key=lambda e: [file_names.natural(p) for p in (*e[2][:-1], "", e[2][-1])])
        files = [{"id": str(i), "name": p[-1], "folder": p[-2] if len(p) > 1 else None,
                  "folder_id": "/".join(p[:-1]) or None, "url": None, "suggestions": None,
                  "problem": _problem(archive, info, p[-1], max_bytes)} for i, info, p in entries]
    usable = [f for f in files if not f["problem"]]
    if not usable:
        if any(f["problem"] == LOCKED for f in files):
            raise ZipError("This zip file is protected with a password. Zip the folder again without one.")
        why = next((f["problem"] for f in files if f["name"].lower().endswith(".pdf")), None)
        raise ZipError(f"The PDFs in this zip file can’t be used: {why[0].lower()}{why[1:]}." if why
                       else "There are no PDFs in this zip file.")
    found = file_names.suggest([{"name": f["name"], "folder": f["folder"]} for f in usable])
    for f, suggestion in zip(usable, found["suggestions"]):
        f["suggestions"] = suggestion
    paths = [p for _, _, p in entries if p[-1].lower().endswith(".pdf")]
    return {"source": "zip", "title": _title(found, paths, filename)[:120], "use": found["use"], "files": files,
            "empty_folders": []}


def unknown_files(proposal, ids):
    """Whether any id is not one of the files that can be added."""
    return bool(set(ids) - {f["id"] for f in proposal["files"] if not f["problem"]})


def folders(files):
    """The Drive folder for each file, as for a score the app split: instruments with several parts get one."""
    return splits.instrument_folders([f["part"] for f in files])


def extract(path, files, out_dir, max_bytes):
    """Take files out of the zip one at a time, yielding (part, path on disk); each is deleted when the next is asked for."""
    os.makedirs(out_dir, exist_ok=True)
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            for f in files:
                out_path = os.path.join(out_dir, f"{int(f['id'])}.pdf")
                size = 0
                with archive.open(infos[int(f["id"])]) as source, open(out_path, "wb") as out:
                    while chunk := source.read(CHUNK):
                        size += len(chunk)
                        if size > max_bytes:  # whatever size the zip claims it is
                            raise ZipError("A file in this zip is too large.")
                        out.write(chunk)
                yield f["part"], out_path
                os.remove(out_path)
    except (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error) as e:
        raise ZipError("A file in this zip is damaged. Zip the folder again, and upload it.") from e

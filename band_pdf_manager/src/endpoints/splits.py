"""Checking and using a split the librarian has approved.

A split is {"page_count": n, "segments": [{"name", "first", "last", "skip", "folder"}, ...]}.
folder is the Drive folder the librarian chose for the part, or None for the usual one (see drive_folders).
"copy": True marks another copy of the part with that name: its pages are not saved again, only counted.
A split saved with "flat": True has no folders: every file goes straight in the score's folder. One with "sections": True
has a folder for each section of the band. One with neither was saved before there were section folders (see drive_folders).
Segments cover pages 1..n once each, in order. Pages are numbered from 1 here and in the API;
split_to_files turns them into the 0-based indexes the PDF splitter uses.
"""
import math
import re
import unicodedata

import part_names

NAME_MAX = 80
TITLE_MAX = 120  # of a piece, which names its folder and every file in it
# letters, digits, spaces, - ( ) & , . ' # and the flat and sharp signs (as in "Horn in E♭") are kept;
# everything else (including _ and accents that are not joined to their letter) is removed.
# splitModel.js in the browser follows the same rules.
_NOT_ALLOWED = re.compile(r"[^\w \-()&,.'#♭♯]|_")


def clean_name(name):
    """Tidy a part name typed by the librarian: collapse whitespace, drop odd characters, cap the length."""
    if not isinstance(name, str):
        return ""
    name = _NOT_ALLOWED.sub("", " ".join(unicodedata.normalize("NFC", name).split()))
    return " ".join(name.split())[:NAME_MAX].strip()


def clean_title(title):
    """The name typed for a piece, with its whitespace tidied, or None if it can't be used.

    Unlike a part's name it may have any characters ("What's Up?"), as the name of an uploaded file may."""
    title = " ".join(title.split()) if isinstance(title, str) else ""
    return title if 0 < len(title) <= TITLE_MAX else None


def name_key(name):
    """Parts whose names match ignoring case (and spaces at the ends) become one file. A flat or sharp sign
    matches b or #: "Horn in E♭" and "Horn in Eb" are one part.

    lower(), not casefold(), so the browser's preview (toLowerCase) joins the same names."""
    return clean_name(name).lower().replace("♭", "b").replace("♯", "#")


def _is_page_number(value):
    return isinstance(value, int) and not isinstance(value, bool)


def validate_split(data, page_count):
    """Check a split sent by the browser.

    Returns (segments, problems). segments is the cleaned split, or None if there are problems.
    Each problem is {"segment": index or None, "message": text for the librarian}.
    """
    if not isinstance(data, dict) or not isinstance(data.get("segments"), list):
        return None, [{"segment": None, "message": "The request must include a list of segments."}]
    raw = data["segments"]
    if not raw:
        return None, [{"segment": None, "message": "The split has no parts."}]

    problems = []
    segments = []
    expected_first = 1
    for index, seg in enumerate(raw):
        def problem(message, index=index):
            problems.append({"segment": index, "message": message})

        if not isinstance(seg, dict):
            problem("This part is not in the expected format.")
            continue
        first, last = seg.get("first"), seg.get("last")
        if not (_is_page_number(first) and _is_page_number(last)):
            problem("This part needs a first and last page number.")
            continue
        skip = seg.get("skip", False)
        if not isinstance(skip, bool):
            problem("'skip' must be true or false.")
            continue
        name = clean_name(seg.get("name", ""))
        folder = seg.get("folder")
        if folder is not None and not isinstance(folder, str):
            problem("'folder' must be a folder name, or null for the usual folder.")
            continue
        folder = clean_name(folder) or None
        copy = seg.get("copy", False)
        if not isinstance(copy, bool):
            problem("'copy' must be true or false.")
            continue

        if first != expected_first:
            if first > expected_first:
                problem(f"Pages {expected_first}–{first - 1} are not in any part." if first - 1 > expected_first
                        else f"Page {expected_first} is not in any part.")
            else:
                problem(f"This part starts at page {first}, which is already in the part before it.")
        if last < first:
            problem("This part must cover at least one page.")
        elif last > page_count:
            problem(f"This part ends at page {last}, but the score has {page_count} pages.")
        if not skip and not name:
            problem("Give this part a name, or choose not to save its pages.")
        segments.append({"name": name, "first": first, "last": last, "skip": skip, "folder": folder,
                         **({"copy": True} if copy and not skip else {})})
        expected_first = max(expected_first, last + 1)

    if not problems and expected_first <= page_count:
        problems.append({"segment": len(raw) - 1,
                         "message": f"The last part must end at page {page_count}, the last page of the score."})
    if not problems and all(seg["skip"] for seg in segments):
        problems.append({"segment": None, "message": "Choose at least one part to save."})
    return (None, problems) if problems else (settle_copies(segments), [])


def settle_copies(segments):
    """Every part needs one copy that is saved: where all the segments with a name are copies, the first is the part.

    So a part is never lost by renaming the one it was a copy of. splitModel.js does the same."""
    settled = {name_key(seg["name"]) for seg in segments if not seg["skip"] and not seg.get("copy")}
    result = []
    for seg in segments:
        if seg.get("copy") and not seg["skip"] and name_key(seg["name"]) not in settled:
            settled.add(name_key(seg["name"]))
            seg = {key: value for key, value in seg.items() if key != "copy"}
        result.append(seg)
    return result


def copy_counts(segments):
    """{name of a file split_to_files makes: how many copies of it the score has}, for those with more than one.

    A file saved from two places has two segments in each copy."""
    saved, copies = {}, {}
    for seg, name in zip(segments, segment_names(segments)):
        if not seg["skip"]:
            which = copies if seg.get("copy") else saved
            which[name] = which.get(name, 0) + 1
    return {name: 1 + math.ceil(count / saved[name]) for name, count in copies.items()}


# a part number at the end of a name: "Trumpet 2", "Horn 3 & 4", "Clarinet Solo"
_NUMBERED = re.compile(r"^(.*?\S)\s+([0-9]{1,2}(?:\s*&\s*[0-9]{1,2})?|[Ss]olo)$")


def instrument_of(name):
    """The name without its part number, and the numbers it uses: ("Trumpet", [2]) for "Trumpet 2",
    ("Horn in F", [3, 4]) for "Horn in F 3 & 4", ("Clarinet", []) for "Clarinet Solo"; (name, None) when the
    name has no part number. Parts with the same name without a number are numbered together."""
    match = _NUMBERED.match(name)
    if not match:
        return name, None
    return match.group(1), [int(n) for n in re.findall(r"[0-9]+", match.group(2))]


def number_parts(names):
    """When an instrument has more than one part, every part gets a number.

    names are distinct file names. ["Trumpet", "Trumpet 2"] becomes ["Trumpet 1", "Trumpet 2"]:
    the part without a number gets the lowest number no other part of that instrument has.
    Parts in another key or clef are numbered on their own: "Horn in E♭" beside "Horn in F 1" keeps its name.
    Instruments are matched ignoring case, as file names are. splitModel.js does the same.
    """
    numbers = {}
    for name in names:
        base, used = instrument_of(name)
        numbers.setdefault(name_key(base), []).append(used)
    numbered = []
    for name in names:
        base, used = instrument_of(name)
        parts = numbers[name_key(base)]
        if used is None and len(parts) > 1:
            taken = {n for numbers_used in parts if numbers_used for n in numbers_used}
            name = f"{base} {next(n for n in range(1, len(parts) + len(taken) + 1) if n not in taken)}"
        numbered.append(name)
    return numbered


def folder_instrument(name):
    """The instrument a part belongs to, for its Drive folder: the name without part number, key or clef.

    "Horn in E♭ 2" -> "Horn", "Euphonium T.C." -> "Euphonium", "Trombone 1 & 2" -> "Trombone"."""
    return part_names.parse_name(name)["instrument"]


def instrument_folders(names):
    """The Drive folder each file goes in: the instrument's name when it has more than one part, else None.

    ["Trumpet 1", "Trumpet 2", "Flute"] -> ["Trumpet", "Trumpet", None]; parts in different keys or clefs
    go in their instrument's folder too: ["Horn in F", "Horn in E♭"] -> ["Horn", "Horn"]. The folder takes
    the first spelling of the instrument's name. splitModel.js does the same.
    """
    bases = [folder_instrument(name) for name in names]
    counts, spelling = {}, {}
    for base in bases:
        counts[name_key(base)] = counts.get(name_key(base), 0) + 1
        spelling.setdefault(name_key(base), base)
    return [spelling[name_key(base)] if counts[name_key(base)] > 1 else None for base in bases]


def section_folders(names):
    """The Drive folder each file goes in: the section of the band that plays it, as instruments.json says.

    ["Trumpet 1", "Cornet", "Tuba"] -> ["Trumpets", "Trumpets", "Low Brass"]. A part that isn't an instrument the
    app knows ("Conductor", "Kazoo") has no section: it goes where instrument_folders says. splitModel.js does the same.
    """
    instruments = [part_names.instrument_named(folder_instrument(name)) for name in names]
    return [instrument.section if instrument else folder
            for instrument, folder in zip(instruments, instrument_folders(names))]


def split_to_files(segments):
    """Turn an approved split into [(name, [0-based page indexes]), ...], one entry per file to save.

    Skipped segments and extra copies are dropped. Segments with the same name are joined into one file, pages in order.
    Files are in the order their name first appears; the first spelling of a name is used.
    When an instrument has several parts, all of them are numbered (see number_parts).
    """
    files = {}
    for seg in segments:
        if seg["skip"] or seg.get("copy"):
            continue
        name = clean_name(seg["name"])
        entry = files.setdefault(name_key(name), (name, []))
        entry[1].extend(range(seg["first"] - 1, seg["last"]))
    names = number_parts([name for name, _ in files.values()])
    return [(name, sorted(pages)) for name, (_, pages) in zip(names, files.values())]


def segment_names(segments):
    """The name each segment's pages are saved under, numbered as split_to_files does; a skipped one keeps its own.
    A copy has the name of its part."""
    keys = _file_keys(segments)
    saved = dict(zip(keys, (name for name, _ in split_to_files(segments))))
    return [seg["name"] if seg["skip"] else saved[name_key(seg["name"])] for seg in segments]


def _file_keys(segments):
    """The name_key of each file of split_to_files, in its order."""
    return list(dict.fromkeys(name_key(seg["name"]) for seg in segments if not seg["skip"] and not seg.get("copy")))


def drive_folders(segments, flat=False, sections=False):
    """The Drive folder each file of split_to_files(segments) goes in, or None for none.

    With flat, that is None for all of them, whatever folders were chosen.
    A folder the librarian chose for a part wins; a file made of several parts takes the first one chosen.
    Otherwise the file goes in its section's folder (see section_folders), or without sections, as scores were saved
    before, in its instrument's (see instrument_folders). Chosen folders whose names
    match ignoring case are one folder, with the first spelling, and another folder of the same name
    is that folder too. splitModel.js does the same.
    """
    if flat:
        return [None] * len(split_to_files(segments))
    chosen = {}
    for seg in segments:
        if seg["skip"] or seg.get("copy"):
            continue
        key = name_key(seg["name"])
        if seg.get("folder") and key not in chosen:
            chosen[key] = clean_name(seg["folder"])
    names = [name for name, _ in split_to_files(segments)]
    keys = _file_keys(segments)
    usual = section_folders(names) if sections else instrument_folders(names)
    folders = [chosen.get(key) or auto for key, auto in zip(keys, usual)]
    spelling = {}
    for folder in folders:
        if folder:
            spelling.setdefault(name_key(folder), folder)
    return [spelling[name_key(folder)] if folder else None for folder in folders]


def split_folders(split):
    """drive_folders for a saved split, in the layout it was saved with."""
    return drive_folders(split["segments"], split.get("flat", False), split.get("sections", False))

"""Checking and using a split the librarian has approved.

A split is {"page_count": n, "segments": [{"name", "first", "last", "skip"}, ...]}.
Segments cover pages 1..n once each, in order. Pages are numbered from 1 here and in the API;
split_to_files turns them into the 0-based indexes the PDF splitter uses.
"""
import re
import unicodedata

NAME_MAX = 80
# letters, digits, spaces and - ( ) & , . ' # are kept; everything else (including _ and accents that
# are not joined to their letter) is removed. splitModel.js in the browser follows the same rules.
_NOT_ALLOWED = re.compile(r"[^\w \-()&,.'#]|_")


def clean_name(name):
    """Tidy a part name typed by the librarian: collapse whitespace, drop odd characters, cap the length."""
    if not isinstance(name, str):
        return ""
    name = _NOT_ALLOWED.sub("", " ".join(unicodedata.normalize("NFC", name).split()))
    return " ".join(name.split())[:NAME_MAX].strip()


def name_key(name):
    """Parts whose names match ignoring case (and spaces at the ends) become one file.

    lower(), not casefold(), so the browser's preview (toLowerCase) joins the same names."""
    return clean_name(name).lower()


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
        segments.append({"name": name, "first": first, "last": last, "skip": skip})
        expected_first = max(expected_first, last + 1)

    if not problems and expected_first <= page_count:
        problems.append({"segment": len(raw) - 1,
                         "message": f"The last part must end at page {page_count}, the last page of the score."})
    if not problems and all(seg["skip"] for seg in segments):
        problems.append({"segment": None, "message": "Choose at least one part to save."})
    return (None, problems) if problems else (segments, [])


def split_to_files(segments):
    """Turn an approved split into [(name, [0-based page indexes]), ...], one entry per file to save.

    Skipped segments are dropped. Segments with the same name are joined into one file, pages in order.
    Files are in the order their name first appears; the first spelling of a name is used.
    """
    files = {}
    for seg in segments:
        if seg["skip"]:
            continue
        name = clean_name(seg["name"])
        entry = files.setdefault(name.lower(), (name, []))
        entry[1].extend(range(seg["first"] - 1, seg["last"]))
    return [(name, sorted(pages)) for name, pages in files.values()]

"""Bookmarks (the outline a PDF reader shows beside the pages) that say where each part of a score starts.

- write: the full score saved to Drive gets a bookmark for every part, so it can be found in any PDF reader.
- read: a score uploaded with bookmarks for its parts is split from them, with no OCR. That is every score this
  app has saved, and those from publishers who bookmark their parts.

A score this app marked says so in its keywords (MARK), and its bookmarks are taken as they are. Anyone else's are
used only if every one of them names an instrument: bookmarks may just as well be movements, or rehearsal marks.
"""
import logging
import re
import shutil

import fitz

import part_names

log = logging.getLogger(__name__)

MARK = "band-pdf-manager-parts"
NOT_SAVED = "(not saved)"       # ends the bookmark of pages the librarian chose not to save
COPY = re.compile(r"\s*\(copy \d+\)$")  # ends the bookmark of another copy of a part: "Flute 1 (copy 2)"
ORIGINAL = "Original bookmarks"  # the score's own bookmarks are kept, under this one
SCORE_TITLES = ("score", "full score", "conductor", "conductor score", "condensed score")


def page_count(pdf_path):
    with fitz.open(pdf_path) as doc:
        return len(doc)


def write(pdf_path, out_path, segments, names):
    """Copy the score to out_path with a bookmark for each segment, called names[i]. The pages are not touched."""
    shutil.copyfile(pdf_path, out_path)
    with fitz.open(out_path) as doc:
        own = doc.get_toc(simple=True)
        if MARK in (doc.metadata.get("keywords") or ""):
            # saved by this app before: keep what was under ORIGINAL, and replace our bookmarks
            start = next((i for i, (level, title, _) in enumerate(own) if level == 1 and title == ORIGINAL), len(own))
            own = [[level - 1, title, page] for level, title, page in own[start + 1:]]
        else:
            keywords = doc.metadata.get("keywords")
            doc.set_metadata({k: v for k, v in doc.metadata.items() if k not in ("format", "encryption")}
                             | {"keywords": f"{keywords}, {MARK}" if keywords else MARK})
        toc, copies = [], {}
        for seg, name in zip(segments, names):
            if seg["skip"]:
                title = f"{name} {NOT_SAVED}".strip()
            elif seg.get("copy"):
                copies[name] = copies.get(name, 1) + 1
                title = f"{name} (copy {copies[name]})"
            else:
                title = name
            toc.append([1, title, seg["first"]])
        if own:
            toc += [[1, ORIGINAL, 1]] + [[level + 1, title, page] for level, title, page in own]
        doc.set_toc(toc)
        if doc.can_save_incrementally():
            doc.saveIncr()  # adds to the end of the file, leaving the rest as it was uploaded
        else:
            doc.save(out_path + ".tmp", encryption=fitz.PDF_ENCRYPT_KEEP)
            shutil.move(out_path + ".tmp", out_path)


def read(pdf_path):
    """The split a score's bookmarks give, as pdf_page_titles.propose_split returns one with "source": "bookmarks",
    or None if it has none that name its parts."""
    try:
        with fitz.open(pdf_path) as doc:
            toc, count = doc.get_toc(simple=True), len(doc)
            ours = MARK in (doc.metadata.get("keywords") or "")
        if ours:
            segments = _ours(toc, count)
        else:
            # the parts may all be under one bookmark for the piece
            levels = sorted({level for level, _, _ in toc})
            found = (_theirs([(title, page) for lv, title, page in toc if lv == level], count) for level in levels)
            segments = next((s for s in found if s), None)
    except Exception:
        log.exception("could not read the bookmarks; reading the pages instead")
        return None
    if not segments:
        return None
    return {"page_count": count, "segments": segments, "ocr_text_per_page": [[] for _ in range(count)],
            "source": "bookmarks"}


def _in_order(starts, count):
    return (bool(starts) and starts[0] >= 1 and starts[-1] <= count
            and all(a < b for a, b in zip(starts, starts[1:])))


def _ours(toc, count):
    entries = []
    for level, title, page in toc:
        if level == 1 and title == ORIGINAL:
            break
        if level == 1:
            entries.append((title, page))
    starts = [page for _, page in entries]
    # pages may have been added or taken out since
    if not _in_order(starts, count) or starts[0] != 1:
        return None
    return [{"name": COPY.sub("", title.removesuffix(NOT_SAVED).strip()), "first": first, "last": after - 1,
             "skip": title.endswith(NOT_SAVED), **({"copy": True} if COPY.search(title) else {})}
            for (title, first), after in zip(entries, starts[1:] + [count + 1])]


def _theirs(entries, count):
    import pdf_page_titles
    starts = [page for _, page in entries]
    if len(entries) < 2 or not _in_order(starts, count):
        return None
    texts = []
    for title, _ in entries:
        if " ".join(title.lower().split()) in SCORE_TITLES:
            texts.append([pdf_page_titles.CONDUCTOR_NAME])
            continue
        # the title must be a part's name ("1st Bb Clarinet"), not just hold one ("Trumpet Tune")
        if len([m for m in part_names.Page([title]).mentions if m.heading]) != 1:
            return None
        texts.append([title])
    # name the parts as if each bookmark were a page, then put the pages back
    after = starts[1:] + [count + 1]
    segments = [{**s, "first": starts[s["first"] - 1], "last": after[s["last"] - 1] - 1}
                for s in pdf_page_titles.propose_split(texts)["segments"]]
    if starts[0] > 1:
        segments.insert(0, {"name": pdf_page_titles.UNLABELLED_NAME, "first": 1, "last": starts[0] - 1, "skip": True})
    return segments

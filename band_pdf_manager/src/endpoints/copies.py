"""Finding the extra copies of a part in a score.

Publishers often put several copies of a part in one PDF, one for each player: Flute 1 four times, then Flute 2
four times. One copy of each is saved, and the rest are counted.

What decides is the picture of the page. Text alone can't: a trombone part in bass clef and the same part in
treble clef have the same title, name and page numbers, and nearly the same words. So:

- a page that looks like the first page of its part starts another copy;
- a copy is left out only if each of its pages looks like a page that is saved (or is blank), so no music is lost.

Scans of two copies are never quite the same. A page that looks nearly the same is taken for a copy only when
something else says there are copies:

- the list of parts publishers print near the start ("4 - Flute 1") gives a number the part's pages divide into
  (listed_copies). Such a list is never enough by itself: it says what was printed, and the PDF may hold one of each;
- the part's page numbers start again: 1/3, 2/3, 3/3, 1/3... (numbers_start_again).
"""
import re

import fitz
import numpy as np
from PIL import Image, ImageFilter

import part_names
import splits

# ---- comparing the pictures of two pages ----------------------------------------------------------------------

WIDTH = 480       # pages are compared at this width, in pixels
TILES = (8, 6)    # in this many pieces, down and across: each may move a little, as pages do on a scanner
REACH = 14        # how far a piece may move, in pixels, once the whole pages are lined up
COARSE = 4        # the pages are lined up at a quarter of the size
MARGIN = 40       # how far a whole page may move, in pixels
INK = 12          # a piece that varies less than this has nothing on it

# (how alike the middle one of the pieces is, and the one a tenth of the way from the worst). The same page scanned
# twice gives 0.88 or more; two versions of one part 0.65 or less. Parts with other notes may agree for most
# of the page, so the worst pieces count too
SAME = (0.85, 0.5)
NEARLY = (0.75, 0.3)
FEW = 4           # look at every fourth piece first, and go no further if they are
DIFFERENT = 0.6   # less alike than this
LONG_BLOCK = 12   # a page is looked for among this many of the pages before it, so a long full score isn't slow


class Pictures:
    """The pages of an open PDF (numbered from 0), for comparing. Each is drawn, and each pair compared, once."""

    def __init__(self, doc):
        self.doc = doc
        self.forget()

    def forget(self):
        """Free the pages drawn so far: a score can have hundreds."""
        self.pages, self.pairs = {}, {}

    def page(self, index):
        if index not in self.pages:
            page = self.doc.load_page(index)
            zoom = WIDTH / page.rect.width
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), colorspace=fitz.csGRAY)
            image = Image.frombytes("L", (pix.width, pix.height), pix.samples).filter(ImageFilter.GaussianBlur(1))
            self.pages[index] = 255 - np.asarray(image, dtype=np.float32)  # ink is high
        return self.pages[index]

    def blank(self, index):
        return not any(True for _ in _tiles(self.page(index)))

    def alike(self, a, b):
        """How alike two pages are, to compare with SAME and NEARLY."""
        key = (min(a, b), max(a, b))
        if key not in self.pairs:
            self.pairs[key] = _alike(self.page(key[0]), self.page(key[1]))
        return self.pairs[key]


def _tiles(page):
    """(top, left, piece) for each piece of a page that has something on it."""
    height, width = page.shape[0] // TILES[0], page.shape[1] // TILES[1]
    for row in range(TILES[0]):
        for column in range(TILES[1]):
            top, left = row * height, column * width
            piece = page[top:top + height, left:left + width]
            if piece.std() >= INK:
                yield top, left, piece


def _alike(a, b):
    b = _lined_up(a, b)
    pieces, scores = list(_tiles(a)), []
    for start in range(FEW):  # a few pieces from all over the page are enough to tell most pages apart
        scores += [_best_match(piece, b[max(0, top - REACH):top + piece.shape[0] + REACH,
                                        max(0, left - REACH):left + piece.shape[1] + REACH])
                   for top, left, piece in pieces[start::FEW]]
        if sorted(scores)[len(scores) // 2:][:1] < [DIFFERENT]:
            break
    scores.sort()
    return (scores[len(scores) // 2], scores[len(scores) // 10]) if scores else (0.0, 0.0)


def _lined_up(a, b):
    """b, moved to lie over a as well as it can, and cut or filled to a's size."""
    small_a, small_b = a[::COARSE, ::COARSE], b[::COARSE, ::COARSE]
    shape = [x + y for x, y in zip(small_a.shape, small_b.shape)]
    fit = np.fft.irfft2(np.fft.rfft2(small_a - small_a.mean(), shape)
                        * np.conj(np.fft.rfft2(small_b - small_b.mean(), shape)), shape)
    most = MARGIN // COARSE
    near = {(y, x): fit[y, x] for y in range(-most, most + 1) for x in range(-most, most + 1)}
    down, right = (COARSE * d for d in max(near, key=near.get))
    out = np.zeros_like(a)
    height = min(a.shape[0] - max(0, down), b.shape[0] - max(0, -down))
    width = min(a.shape[1] - max(0, right), b.shape[1] - max(0, -right))
    if height > 0 and width > 0:
        top, left = max(0, down), max(0, right)
        out[top:top + height, left:left + width] = b[top - down:top - down + height, left - right:left - right + width]
    return out


def _best_match(piece, area):
    """The best correlation (1 is the same) of a piece with any place in an area."""
    height, width = piece.shape
    piece = piece - piece.mean()
    fit = np.fft.irfft2(np.fft.rfft2(area) * np.conj(np.fft.rfft2(piece, area.shape)), area.shape)
    fit = fit[:area.shape[0] - height + 1, :area.shape[1] - width + 1]

    def sums(values):  # of each place in the area the piece can go
        total = np.pad(values.astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return total[height:, width:] - total[:-height, width:] - total[height:, :-width] + total[:-height, :-width]
    spread = np.maximum(sums(area * area) - sums(area) ** 2 / piece.size, 1e-3)
    return float((fit / np.sqrt(spread * (piece ** 2).sum())).max())


# ---- the publisher's list of parts ----------------------------------------------------------------------------

LIST_PAGES = 10    # the list is on one of the first pages
LIST_PARTS = 4     # a page counting fewer parts than this is not the list
_KEY = r"(?:[a-g](?:\s?-?\s?(?:flat|sharp)|\s?[b♭#♯>+,'’])?\s+)?"
_ORDINAL = r"(?:(?:[1-4il]\s?(?:st|nd|rd|th|d)\.?|first|second|third|fourth|solo)\s+)?"
# a number just before a part's name: "4 - Flute 1", "3 1st Bb Trumpet", "2 ea. Oboe"
_COUNT_BEFORE = re.compile(rf"(?<![\w$.,/])(\d{{1,2}})\s*(?:[-–—.:)x×]|ea\.?|each)?\s*(?={_ORDINAL}{_KEY}$)")
# one at the end of the line: "1st Bb Trumpet ..... 3", "Oboe (2)", "Flute 1 x4"
_COUNT_AFTER = re.compile(r"^(.*?[^\s.…_\-–—:=(x×])[\s.…_\-–—:=(x×]+(\d{1,2})\)?\s*$")
_LIST_HEADING = re.compile(r"instrumentation|(?<![a-z])(?:set|parts|quantity|qty)(?![a-z])")


def listed_copies(page_texts):
    """The list of how many copies of each part the publisher printed: {"page": its number, "parts": [{"instrument",
    "key", "clef", "number", "count"}]}, or None if no page near the start has one."""
    for index, lines in enumerate(page_texts[:LIST_PAGES]):
        rows = _rows(lines)
        parts = _counted_before(rows)
        if len(parts) < LIST_PARTS and _LIST_HEADING.search("\n".join(rows)):
            parts = _counted_after(rows)
        # the same part twice means these are not counts: "1 Flute", "2 Flute"
        which = [(p["instrument"], p["key"], p["clef"], p["number"]) for p in parts]
        if len(parts) >= LIST_PARTS and len(set(which)) == len(which):
            return {"page": index + 1, "parts": parts}
    return None


def _rows(lines):
    """The lines of a page, those side by side joined: OCR may read a column of numbers apart from the names."""
    if not lines or any(getattr(line, "box", None) is None for line in lines):
        return [str(line).lower() for line in lines]
    rows = []
    for line in sorted(lines, key=lambda line: line.box[1] + line.box[3]):
        middle = (line.box[1] + line.box[3]) / 2
        if rows and rows[-1][0].box[1] < middle < rows[-1][0].box[3]:
            rows[-1].append(line)
        else:
            rows.append([line])
    return [" ".join(sorted(row, key=lambda line: line.box[0])).lower() for row in rows]


def _part(text, count):
    page = part_names.Page([text])
    if not page.mentions or not 0 < count:
        return None
    instrument = page.mentions[0].instrument
    return {"instrument": instrument.id, **page.read(instrument), "count": count}


def _counted_before(rows):
    found = []
    for row in rows:
        starts, after = [], 0
        for mention in part_names.Page([row]).mentions:
            counts = list(_COUNT_BEFORE.finditer(row[:mention.start], after))
            if counts:
                starts.append(counts[-1])
            after = mention.end
        ends = [m.start() for m in starts[1:]] + [len(row)]
        found += [_part(row[m.end():end], int(m.group(1))) for m, end in zip(starts, ends)]
    return [p for p in found if p]


def _counted_after(rows):
    named = [row for row in rows if any(m.heading for m in part_names.Page([row]).mentions)]
    counted = [_COUNT_AFTER.match(row) for row in named]
    # "Trumpet 1" beside "Oboe" is a list of parts with no counts
    if sum(bool(m) for m in counted) < 0.9 * len(named):
        return []
    return [p for p in (_part(m.group(1), int(m.group(2))) for m in counted if m) if p]


def listed_count(listed, instrument, key, clef, number):
    """How many copies of a part the list gives, or None."""
    for p in listed["parts"] if listed else ():
        if (p["instrument"] == instrument.id and p["number"] == number
                and part_names.effective_key(instrument, p["key"]) == part_names.effective_key(instrument, key)
                and part_names.effective_clef(instrument, p["clef"]) == part_names.effective_clef(instrument, clef)):
            return p["count"]
    return None


# ---- page numbers ---------------------------------------------------------------------------------------------

# "1/3", "Page 2 of 3", "p. 2", and "Flute 1 - 2" or "Sleigh Ride - 2" at the end of a line
_PAGE_OF = re.compile(r"^(?:.*\s)?(?:p(?:age|g)?\.?\s*)?(\d{1,2})\s*(?:/|of)\s*(\d{1,2})$")
_PAGE = re.compile(r"(?<![a-z])p(?:age|g)?\.?\s*(\d{1,2})\.?$|[a-z)][^\n]*\s[-–—]\s?(\d{1,2})$")


def page_number(lines):
    """The number printed at the top or bottom of a part's page, or None."""
    boxes = any(getattr(line, "box", None) for line in lines)
    edge = [str(line).lower().strip() for i, line in enumerate(lines) if part_names.line_weight(line, i) > part_names.BODY
            and (boxes or i < part_names.HEADER_LINES or i >= len(lines) - part_names.HEADER_LINES)]
    for line in edge:
        match = _PAGE_OF.match(line)
        if match and 1 <= int(match.group(1)) <= int(match.group(2)):
            return int(match.group(1))
    for line in edge:
        match = _PAGE.search(line)
        if match:
            return int(match.group(1) or match.group(2))
    return None


def numbers_start_again(numbers):
    """Whether a part's page numbers count up from 1 more than once: 1, 2, 3, 1, 2, 3. The first page of a part
    often has none: None, 2, None, 2."""
    numbers = [n or (1 if after == 2 else None) for n, after in zip(numbers, [*numbers[1:], None])]
    return (None not in numbers and numbers[:1] == [1] and 1 in numbers[1:]
            and all(b in (1, a + 1) for a, b in zip(numbers, numbers[1:])))


# ---- the copies -----------------------------------------------------------------------------------------------

def mark(segments, counts, page_texts, pictures):
    """Give every copy in a proposed split a segment of its own, marked "copy": True.

    counts is {part name: how many copies the publisher's list gives}. Segments with one name are one part."""
    parts = {}
    for seg in segments:
        if not seg["skip"]:
            parts.setdefault(splits.name_key(seg["name"]), []).append(seg)
    cuts = {}  # id of a segment: [(first, last, is a copy)] it is cut into
    for mine in parts.values():
        cuts.update(_cut(mine, counts.get(mine[0]["name"]) or 1, page_texts, pictures))
        pictures.forget()
    return [{**seg, "first": first, "last": last, **({"copy": True} if copy else {})} for seg in segments
            for first, last, copy in cuts.get(id(seg), [(seg["first"], seg["last"], False)])]


def _cut(segments, count, page_texts, pictures):
    pages = [p for seg in segments for p in range(seg["first"], seg["last"] + 1)]
    if len(pages) < 2:
        return {}
    expected = (count > 1 and len(pages) % count == 0
                or numbers_start_again([page_number(page_texts[p - 1]) for p in pages]))
    enough = NEARLY if expected else SAME

    def same(a, b):
        return all(got >= wanted for got, wanted in zip(pictures.alike(a - 1, b - 1), enough))

    blocks, firsts = [], []  # blocks are (segment, its pages); firsts are the first pages of blocks that differ
    for seg in segments:
        for page in range(seg["first"], seg["last"] + 1):
            starts = any(same(first, page) for first in firsts)
            if not starts and page > seg["first"]:
                current = blocks[-1][1]
                again = next((i for i, p in enumerate(current[:LONG_BLOCK]) if i and same(p, page)), None)
                if again is None:
                    current.append(page)
                    continue
                # a page repeated inside a block: parts of the same name, each with its own copies (A, A, B, B)
                blocks[-1:] = [(seg, current[:again]), (seg, current[again:])]
                firsts.append(current[again])
            elif not starts:
                firsts.append(page)
            blocks.append((seg, [page]))

    # the longest is saved, so that a copy with a page missing is not the one kept
    saved, extra = [], set()  # pages saved; first pages of the blocks that are copies
    for _, pages in sorted(blocks, key=lambda block: -len(block[1])):
        printed = [p for p in pages if not pictures.blank(p - 1)]
        if saved and printed and all(any(same(q, p) for q in saved) for p in printed):
            extra.add(pages[0])
        else:
            saved += printed
    if not extra:
        return {}
    cuts = {}
    for seg, pages in blocks:
        cuts.setdefault(id(seg), []).append((pages[0], pages[-1], pages[0] in extra))
    return cuts

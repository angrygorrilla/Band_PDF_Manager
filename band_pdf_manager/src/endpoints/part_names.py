"""Recognising instrument parts in the text OCR read on a score page, and naming them.

The instruments come from instruments.json, which the browser (src/partNames.js) reads too, so both sides
name parts the same way. A part's name is built from:

    <instrument> [in <key>] [<clef>] [<part number>]      eg. "Horn in E♭ 2", "Euphonium T.C.", "Bass Clarinet"

The instrument is a family ("Clarinet") or a type in a family ("Bass Clarinet"): each is its own instrument.
The key and the clef tell apart parts of one instrument, which share its Drive folder. They are shown only
where they do that (see qualified_names): a score whose horn parts are all in F has "Horn 1", "Horn 2"; one
that also has a horn part in E♭ has "Horn in F 1", "Horn in F 2" and "Horn in E♭".

Where the text is on the page counts: part names are printed at the top, usually top left. A line OCR gives
with a position (OcrLine.box, from Google Cloud Vision) is weighted by where it is; a line with no position is
weighted by its place in the reading order, which runs from the top of the page down.
"""
import json
import os
import re

CATALOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "instruments.json")
with open(CATALOG_PATH, encoding="utf-8") as _f:
    CATALOG = json.load(_f)

KEYS = CATALOG["keys"]
TREBLE_CLEF = CATALOG["clefs"]["treble"]
BASS_CLEF_NAME = CATALOG["clefs"]["bass"]
DEFAULT_CLEF = CATALOG["clefs"]["default"]
WEAK_WORDS = set(CATALOG["weak"])


class Instrument:
    def __init__(self, name, family, key, clefs, phrases, section=None):
        self.name, self.family, self.key, self.clefs, self.phrases = name, family, key, clefs, phrases
        self.section = section  # of the band: "Low Brass" for Tuba
        self.id = name.lower()

    def __repr__(self):
        return f"Instrument({self.name!r})"


def _instruments():
    found = []
    for family in CATALOG["families"]:
        words = family["words"]
        clefs = bool(family.get("clefs"))
        found.append(Instrument(family["name"], family["name"], family.get("key"), clefs, list(words),
                                family["section"]))
        for kind in family.get("types", []):
            phrases = [f"{t} {w}" for t in kind.get("words", []) for w in words] + kind.get("aliases", [])
            found.append(Instrument(kind["name"], family["name"], kind.get("key"), clefs, phrases,
                                    kind.get("section", family["section"])))
    return found


INSTRUMENTS = _instruments()
BY_ID = {instrument.id: instrument for instrument in INSTRUMENTS}


def instrument_named(name):
    """The instrument whose name this is ("bass clarinet" -> Bass Clarinet, "French Horn" -> Horn), or None."""
    name = " ".join((name or "").lower().split())
    if name in BY_ID:
        return BY_ID[name]
    named = [instrument for instrument, pattern in _PATTERNS if pattern.fullmatch(name)]
    return named[0] if named else None


def _phrase_pattern(phrase):
    # words may be split by spaces, a hyphen or a line break ("Alto" / "Saxophone" on two lines);
    # the last word may be singular or plural: "Horns", "Basses", and "Cymbal" for "Cymbals"
    words = phrase.lower().replace("-", " ").split()
    last = words[-1]
    stem = last[:-1] if last.endswith("s") and not last.endswith("ss") else last
    body = r"[\s\-]+".join([re.escape(w) for w in words[:-1]] + [re.escape(stem) + r"(?:e?s)?"])
    return r"(?<![a-z])" + body + r"(?![a-z])"


_PATTERNS = [(instrument, re.compile(_phrase_pattern(phrase)))
             for instrument in INSTRUMENTS for phrase in instrument.phrases]


# ---- keys -------------------------------------------------------------------------------------------------

_ACCIDENTAL = r"(?:\s?-?\s?(?:flat|sharp)|\s?(?:b|♭|#|♯))"
# a key as written in text: "Bb", "B♭", "B flat", "E-flat", "F#", "F"
KEY_TEXT = rf"[a-g]{_ACCIDENTAL}?(?![a-z0-9])"
# just before an instrument's name OCR often misreads the flat sign: "B> Trumpet", "B+ Trumpet", "B, Tenor",
# "E> Alto", "D'Piccolo"
_KEY_BEFORE = re.compile(rf"(?<![a-z0-9'’])(?P<key>[a-g](?:{_ACCIDENTAL}(?![a-z0-9])|[>+,'’])?)[ \t]*$")


def key_from_text(text, default=None):
    """"E♭" for "Eb", "e flat", "E>"... None if it is not a known key.

    A bare letter is the natural key, unless it is the letter of `default`, the instrument's usual key: OCR
    often loses the flat, so "B Cornet" is a B♭ cornet."""
    text = text.strip().lower()
    if not text or text[0] not in "abcdefg":
        return None
    letter, rest = text[0].upper(), text[1:].strip(" -")
    if rest in ("b", "♭", "flat", ">", "+", ",", "'", "’"):
        key = letter + "♭"
    elif rest in ("#", "♯", "sharp"):
        key = letter + "♯"
    elif rest == "":
        key = default if default and default[0] == letter else letter
    else:
        return None
    return key if key in KEYS else None


# ---- part numbers -----------------------------------------------------------------------------------------

# a part number written straight after the instrument's name and any key: "Trumpet in Bb 2", "Horn 3",
# "Horn2", "Trombone II"; a shared part: "Horn in F 3 & 4". In "Trumpet 1 - 2" the 2 after the dash is a page
# number, so only the number before it counts. "optional" or "opt." may come before the number.
_AFTER = re.compile(
    rf"[ \t]*(?:[(\[]?[ \t]*in[ \t]+(?P<key>{KEY_TEXT})[ \t]*[)\]]?[ \t]*)?"
    rf"(?:[(\[]?[ \t]*(?:[tb]\.[ \t]?c\b\.?|tc|bc|treble(?:[ \t]+clef)?|bass[ \t]+clef)[ \t]*[)\]]?[ \t]*)?"
    rf"(?:[(\[]?[ \t]*opt(?:ional)?\.?[ \t]*[)\]]?[ \t]*)?"
    rf"(?:(?P<a>\d{{1,2}}|iv|i{{1,3}})\b(?:[ \t]*(?:&|and)[ \t]*(?P<b>\d{{1,2}})\b)?)?")
_ROMAN = {"i": "1", "ii": "2", "iii": "3", "iv": "4"}

# a part number written before the instrument's name, as older band music does: "1st Bb Clarinet",
# "3d Trombone", "Second Cornet", "Solo Bb Clarinet", "Solo or 1st Clarinet"; a shared part: "1st & 2d
# Trombones", or "2d & 3d" on the line above "Bb Cornets". OCR often reads the 1 of "1st" as an I or an l
_ORD = r"(?:[1-4il]\s?(?:st|nd|rd|th|d)\.?|first|second|third|fourth)"
_BEFORE = re.compile(
    rf"(?<![a-z0-9])(?:(?P<solo>solo(?:\s+or\s*1\w*)?)|(?P<a>{_ORD})(?:\s*(?:&|and|/)\s*(?P<b>{_ORD}))?)"
    rf"\s+(?:(?P<key>[a-g](?:{_ACCIDENTAL}(?![a-z0-9])|[>+,'’])?)[ \t]*)?$")
_ORDINAL_WORDS = {"first": "1", "second": "2", "third": "3", "fourth": "4"}

# the bass clef looks like "9:" and is often read as a 9 after the name ("Trombone 9:"), so a 9 there is
# taken for the clef, unless the score already has 8 numbered parts of that instrument before this page
BASS_CLEF_DIGIT = "9"
PARTS_BEFORE_A_NINTH = 8


def _ordinal(text):
    text = text.strip(". ")
    if text in _ORDINAL_WORDS:
        return _ORDINAL_WORDS[text]
    return "1" if text[0] in "il" else text[0]


def _shared(first, second):
    return f"{first} & {second}" if second and second != first else first


# ---- clefs ------------------------------------------------------------------------------------------------

# looked for in the rest of the line after an instrument's name: "Euphonium (T.C.)", "EUPHONIUM TC"
_TREBLE = re.compile(r"(?<![a-z])(?:t\.\s?c\b\.?|tc|treble(?:\s+clef)?)(?![a-z])")
_BASS = re.compile(r"(?<![a-z])(?:b\.\s?c\b\.?|bc|bass\s+clef)(?![a-z])")
# the treble clef sign straight after the name is often read as "&": "BARITONE &"
_TREBLE_SIGN = re.compile(r"^[ \t.]*&[ \t]*$")
# "bass clef" and "treble clef" do not name instruments
_CLEF_WORDS = re.compile(r"(?<![a-z])(?:bass|treble)\s+clef(?![a-z])")


# ---- where the text is ------------------------------------------------------------------------------------

class OcrLine(str):
    """A line of OCR text that may know where it is: box is (left, top, right, bottom) as fractions of the page
    (0 to 1, from the top left), or None. It is a str, so it is used like any other line."""

    def __new__(cls, text, box=None):
        line = super().__new__(cls, text)
        line.box = tuple(box) if box else None
        return line


# A part's name is printed at the top of its first page, most often top left; the footer may repeat it
# ("Trumpet 1 - 2"); in between are cues ("2d Cl. or Alto Sax.") that name other instruments.
TOP_LEFT, TOP, FOOTER, BODY = 3, 2, 1, 0
TOP_EDGE = 0.2      # the top fifth of the page is the header
FOOTER_EDGE = 0.9   # the bottom tenth is the footer
LEFT_EDGE = 0.5
# a line holding no more than this many letters besides an instrument's name, part number, key and clef is
# a heading: the part's name
HEADING_LETTERS = 2
# with no positions: the first lines in reading order are the header; later ones may be footer or cues
HEADER_LINES = 5


def line_weight(line, index):
    """How much a line counts when deciding a page's instrument."""
    box = getattr(line, "box", None)
    if box:
        left, top, right, bottom = box
        middle = (top + bottom) / 2
        if middle < TOP_EDGE:
            return TOP_LEFT if left < LEFT_EDGE else TOP
        return FOOTER if middle > FOOTER_EDGE else BODY
    return TOP if index < HEADER_LINES else FOOTER


# ---- finding instruments on a page ------------------------------------------------------------------------

class Mention:
    """One place an instrument is named on a page."""

    def __init__(self, instrument, start, end, line, weight, aside, weak, heading):
        self.instrument, self.start, self.end, self.line, self.weight = instrument, start, end, line, weight
        # an alternative or a note beside another name: "or Bb Bass", "(Trombones)", "(Conductor)"
        self.aside = aside
        # a word that is often a cue rather than a part's name: "Altos", "Bass"
        self.weak = weak
        # the line is just the part's name: "2d Bb CLARINET", "Horn in F 3 & 4", not "Small Orch. & Piano .75"
        self.heading = heading

    def __repr__(self):
        return f"Mention({self.instrument.name!r}, line={self.line}, weight={self.weight})"


class Page:
    """The text of one page, as one lower-case string with a line break between lines, and the instruments
    named in it."""

    def __init__(self, lines):
        self.lines = [str(line) for line in lines]
        self.weights = [line_weight(line, i) for i, line in enumerate(lines)]
        self.text = "\n".join(line.lower() for line in self.lines)
        self.line_starts = []
        position = 0
        for line in self.lines:
            self.line_starts.append(position)
            position += len(line) + 1
        self.mentions = self._find_mentions()

    def line_of(self, position):
        line = 0
        while line + 1 < len(self.line_starts) and self.line_starts[line + 1] <= position:
            line += 1
        return line

    def line_end(self, position):
        end = self.text.find("\n", position)
        return len(self.text) if end < 0 else end

    def line_start(self, position):
        return self.text.rfind("\n", 0, position) + 1

    def _find_mentions(self):
        searched = _CLEF_WORDS.sub(lambda m: " " * len(m.group()), self.text)
        matches = [(m.start(), m.end(), instrument)
                   for instrument, pattern in _PATTERNS for m in pattern.finditer(searched)]
        # when names overlap ("bass clarinet" holds "clarinet") only the longest is kept
        kept = [(s, e, i) for s, e, i in matches
                if not any(s2 <= s and e <= e2 and (e2 - s2) > (e - s) for s2, e2, _ in matches)]
        kept = sorted(set(kept), key=lambda m: (m[0], -m[1]))
        mentions = []
        for start, end, instrument in kept:
            if mentions and start < mentions[-1].end:  # same words, two instruments: the first listed wins
                continue
            line = self.line_of(start)
            line_text = self.text[self.line_start(start):start]
            after = self.text[end:self.line_end(end)]
            aside = bool(re.search(r"(?<![a-z])or\s+(?:\S+\s+)?$", line_text)
                         or re.search(r"[(\[][^()\[\]]*$", line_text)
                         or re.match(r"^[^()\[\]]*[)\]]", after))
            word = self.text[start:end]
            weak = word in WEAK_WORDS or re.sub(r"e?s$", "", word) in WEAK_WORDS
            mentions.append(Mention(instrument, start, end, line, self.weights[line], aside, weak,
                                    self._is_heading(start, end)))
        # an aside only counts when nothing else is named on its line or the line above
        return [m for m in mentions if not m.aside or not any(
            o is not m and not o.aside and m.line - 1 <= o.line <= m.line for o in mentions)]

    def _is_heading(self, start, end):
        line_start, line_end = self.line_start(start), self.line_end(end)
        before = self.text[line_start:start]
        number = _BEFORE.search(before)
        if number:
            before = before[:number.start()]
        else:
            key = _KEY_BEFORE.search(before)
            before = before[:key.start()] if key else before
        rest = self.text[end:line_end]
        rest = rest[_AFTER.match(rest).end():]
        rest = _TREBLE.sub("", _BASS.sub("", rest))
        return len(re.sub(r"[^a-z]", "", before + rest)) <= HEADING_LETTERS

    def instruments(self):
        """The instruments the page names, those with the most weight first, each once."""
        order = sorted(self.mentions, key=lambda m: (-m.weight, m.start))
        return list(dict.fromkeys(m.instrument for m in order))

    def top_instruments(self):
        """The instruments named where the page's part name would be: those with the page's highest weight.
        Cues in the body of a page (weight BODY) never count."""
        best = max((m.weight for m in self.mentions), default=BODY)
        if best == BODY:
            return [], BODY
        tier = [m for m in self.mentions if m.weight == best]
        # names said in passing give way to a part's name: an alternative ("or Alto Sax."), a cue word
        # ("Altos"), and text with more than the name in it ("Small Orch. & Piano")
        for keep in (lambda m: not m.aside, lambda m: not m.weak, lambda m: m.heading):
            if any(keep(m) for m in tier):
                tier = [m for m in tier if keep(m)]
        return list(dict.fromkeys(m.instrument for m in tier)), best

    def context_lines(self):
        """The lines that name an instrument, and a line of part numbers above one ("2d & 3d" / "Bb Cornets")."""
        lines = set()
        for m in self.mentions:
            before = _BEFORE.search(self.text, 0, m.start)
            first = self.line_of(before.start()) if before else m.line
            lines.update(range(first, self.line_of(m.end - 1) + 1))
        return sorted(lines)

    def read(self, instrument, parts_before=0):
        """What the page says about a part of `instrument`: {"key", "clef", "number"}, each None if not given.

        key is as written ("E♭"); clef is T.C. or B.C., only for instruments with treble and bass clef parts;
        number is text: "2", "1 & 2" or "Solo". parts_before is how many numbered parts of this instrument the
        score has before this page (a 9 after the name is the bass clef until 8 parts have gone by)."""
        not_numbers = ("0",) if parts_before >= PARTS_BEFORE_A_NINTH else ("0", BASS_CLEF_DIGIT)
        found = {"key": None, "clef": None, "number": None}
        mine = sorted((m for m in self.mentions if m.instrument is instrument and m.weight > BODY),
                      key=lambda m: (-m.weight, m.start))
        for m in mine:
            for field, value in _read_mention(self, m, not_numbers).items():
                if found[field] is None and value is not None:
                    found[field] = value
        if not instrument.clefs:
            found["clef"] = None
        if instrument.key is None:
            found["key"] = None
        return found


def _read_mention(page, mention, not_numbers):
    text, instrument = page.text, mention.instrument
    key = number = clef = None
    before = _BEFORE.search(text, 0, mention.start)
    if before:
        number = "Solo" if before.group("solo") else _shared(
            _ordinal(before.group("a")), before.group("b") and _ordinal(before.group("b")))
        if before.group("key"):
            key = key_from_text(before.group("key"), instrument.key)
    if key is None:
        prefix = _KEY_BEFORE.search(text, page.line_start(mention.start), mention.start)
        if prefix:
            key = key_from_text(prefix.group("key"), instrument.key)
    rest = text[mention.end:page.line_end(mention.end)]
    after = _AFTER.match(rest)
    if after.group("key"):
        key = key_from_text(after.group("key"), instrument.key)
    if after.group("a"):
        value = _ROMAN.get(after.group("a")) or str(int(after.group("a")))
        if value == BASS_CLEF_DIGIT and value in not_numbers:
            clef = BASS_CLEF_NAME
        if number is None and value not in not_numbers:
            second = after.group("b") and str(int(after.group("b")))
            number = _shared(value, second if second not in not_numbers else None)
    next_line = text[page.line_end(mention.end) + 1:].split("\n", 1)[0]
    if _TREBLE.search(rest) or (_TREBLE_SIGN.match(rest) and not re.match(r"\s*or\b", next_line)):
        clef = TREBLE_CLEF
    elif _BASS.search(rest):
        clef = BASS_CLEF_NAME
    return {"key": key, "clef": clef, "number": number}


# ---- names ------------------------------------------------------------------------------------------------

def effective_key(instrument, key):
    return None if instrument.key is None else (key or instrument.key)


def effective_clef(instrument, clef):
    return (clef or DEFAULT_CLEF) if instrument.clefs else None


def part_name(instrument, key=None, clef=None, number=None, show_key=False, show_clef=False):
    """"Horn in E♭ 2": the instrument, then the key and clef if shown, then the part number."""
    name = instrument.name
    if show_key and effective_key(instrument, key):
        name += f" in {effective_key(instrument, key)}"
    if show_clef and effective_clef(instrument, clef):
        name += f" {effective_clef(instrument, clef)}"
    return f"{name} {number}" if number else name


def qualified_names(parts):
    """Names for parts given as (instrument, key, clef, number): the key and the clef are named only where
    the score has parts of the same instrument in different keys, or in both clefs."""
    keys, clefs = {}, {}
    for instrument, key, clef, _ in parts:
        keys.setdefault(instrument.id, set()).add(effective_key(instrument, key))
        clefs.setdefault(instrument.id, set()).add(effective_clef(instrument, clef))
    return [part_name(instrument, key, clef, number,
                      show_key=len(keys[instrument.id]) > 1, show_clef=len(clefs[instrument.id]) > 1)
            for instrument, key, clef, number in parts]


# a part name as the app writes it, or as a librarian types it: "Horn in E♭ 2", "Euphonium T.C.",
# "Trombone 1 & 2", "Clarinet Solo", "Eb Clarinet"
_NAME = re.compile(
    r"^(?:(?P<lead>[a-g](?:\s?-?\s?(?:flat|sharp)|b|♭|#|♯))\s+)?(?P<instrument>.*?\S)"
    rf"(?:\s+in\s+(?P<key>{KEY_TEXT}))?"
    r"(?:\s+\(?(?P<clef>[tb]\.\s?c\.?)\)?)?"
    r"(?:\s+(?P<number>[0-9]{1,2}(?:\s*&\s*[0-9]{1,2})?|solo))?$", re.IGNORECASE)


def parse_name(name):
    """{"instrument", "key", "clef", "number"} of a part name; the instrument is what is left of the name
    without its key, clef and part number, so parts of one instrument share it."""
    match = _NAME.match(" ".join(name.split()))
    if not match:
        return {"instrument": name, "key": None, "clef": None, "number": None}
    key = match.group("key") or match.group("lead")
    clef = match.group("clef")
    return {
        "instrument": match.group("instrument"),
        "key": key_from_text(key) if key else None,
        "clef": (TREBLE_CLEF if clef[0] in "tT" else BASS_CLEF_NAME) if clef else None,
        "number": match.group("number"),
    }

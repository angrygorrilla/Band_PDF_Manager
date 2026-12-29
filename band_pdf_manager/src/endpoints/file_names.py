"""Working out which part each file of an existing score is, from its name and from the folder it is in.

Bands file their parts in two ways, and in a mix of both:
- the file name says the part:   Sleigh Ride/Sleigh Ride - Trumpet 2.pdf, or 07_tpt2.pdf
- the folder says the instrument: Sleigh Ride/Trumpets/2.pdf
suggest() reads the files each way, so the librarian can be shown both and choose.
"""
import re
import unicodedata

import part_names

FULL_SCORE = "Full score"

# short names people give files; the names printed on parts (instruments.json) are longer
_SHORT = {
    "piccolo": "picc?", "flute": "fl|flt", "oboe": "ob", "english horn": r"eng?\.? ?ho?r?n|e\.? ?h",
    "bassoon": "bss?n|bn", "bass clarinet": r"b(?:a?ss?)?\.? ?cl(?:ar)?", "alto clarinet": r"a(?:lto)?\.? ?cl(?:ar)?",
    "clarinet": "cl|clar|clt", "soprano saxophone": r"s(?:op)?\.? ?sa?x", "alto saxophone": r"a(?:lto)?\.? ?sa?x|as",
    "tenor saxophone": r"t(?:en|enor)?\.? ?sa?x|ts", "baritone saxophone": r"b(?:ari?|aritone)?\.? ?sa?x|bs",
    "trumpet": "tpt|trpt|trp|tp", "cornet": "cnt|crt", "flugelhorn": "flug|flgl|flghn", "horn": "h(?:r|o)?n|f ?hn",
    "bass trombone": r"b(?:a?ss?)?\.? ?(?:tbn|trb|trom)", "trombone": "tbn|trb|trom|tmb|tb", "euphonium": "euph?",
    "tuba": "tba|tub", "percussion": "perc", "timpani": "timp", "glockenspiel": "glock", "xylophone": "xylo?",
    "vibraphone": "vibe?s?", "mallets": "mall?t?s?", "snare drum": r"s\.? ?d", "bass drum": r"b\.? ?d",
    "violin": "vln?", "viola": "vla", "cello": "vcl?", "double bass": r"d\.? ?b|string bass",
}
_SHORT = [(re.compile(rf"(?<![a-z])(?:{short})s?\.?(?=[\s\d]|$)"), name)
          for name, short in sorted(_SHORT.items(), key=lambda item: -len(item[0]))]
_SCORE = re.compile(r"\b(?:(?:full|complete|condensed|short|conductor'?s?|director'?s?) )?score|conductor|director")
# a number that only puts the files in order: "07 - Flute", "07_flute"
_ORDER = re.compile(r"^\s*\d{1,3}\s*[.\-_)\s]\s*(?=[^\d\s])(?!(?:st|nd|rd|th)\b)")
_NUMBER = re.compile(r"(?<![\d])(\d{1,2})(?:st|nd|rd|th)?(?:\s*(?:&|and|-)\s*(\d{1,2})(?:st|nd|rd|th)?)?(?!\d)")

_NUMBER_WORDS = re.compile(r"\b(?:part|no|solo|first|second|third|fourth|i{1,3}|iv)\b")


def stem(name):
    return re.sub(r"\.pdf$", "", unicodedata.normalize("NFC", name or ""), flags=re.IGNORECASE).strip()


def natural(text):
    """For sorting: "part 10" after "part 2"."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text.lower())]


def _words(name):
    return re.findall(r"[^\s_\-–—]+|[\-–—]+|_+", stem(name))


def _shared_words(names):
    """How many words all the names start with, and end with."""
    words = [_words(n) for n in names]
    if len(words) < 2:
        return 0, 0
    shortest = min(len(w) for w in words)

    def same(index):
        return len({w[index].lower() for w in words}) == 1
    start = next((i for i in range(shortest) if not same(i)), shortest)
    end = next((i for i in range(shortest - start) if not same(-1 - i)), shortest - start)
    return start, end


def _lines(text):
    """The name in pieces, so that "Trumpet Voluntary - Flute 1" has a piece that is just the part."""
    text = _ORDER.sub("", text)
    return [" ".join(piece.replace("_", " ").split()) for piece in re.split(r"\s[\-–—]+\s|[\-–—]{2,}|__+|[,;\[\](){}]", text)
            if piece.strip(" _-–—")]


def _long(line):
    """The line with short instrument names written out: "Bb Cl 2" -> "bb clarinet 2"."""
    line = re.sub(r"(?<=[a-z])(?=\d)", " ", line.lower())
    for pattern, name in _SHORT:
        line = pattern.sub(f"{name} ", line)
    return " ".join(line.split())


def read_part(text):
    """What a file or folder name says: FULL_SCORE, or (instrument, key, clef, number), or None if it names none."""
    lines = _lines(text)
    # words as printed first: short names could be found inside a title
    for page in (part_names.Page([line.replace("_", " ") for line in lines]), part_names.Page([_long(x) for x in lines])):
        instruments, _ = page.top_instruments()
        if instruments:
            instrument = instruments[-1]  # a title comes before the part more often than after it
            read = page.read(instrument, parts_before=part_names.PARTS_BEFORE_A_NINTH)
            number = read["number"]
            if number is None:
                # "Trumpet - 2"
                alone = [x for x in lines if re.fullmatch(r"(?:part )?\d{1,2}", x.lower())]
                number = str(int(re.sub(r"\D", "", alone[-1]))) if alone else None
            return instrument, read["key"], read["clef"], number
    if any(_SCORE.fullmatch(" ".join(line.lower().split())) for line in lines) \
            or _SCORE.search(" ".join(lines).lower()[-20:]):
        return FULL_SCORE
    return None


def _read_all(names):
    start, end = _shared_words(names)
    found = []
    for name in names:
        words = _words(name)
        own = " ".join(words[start:len(words) - end])
        read = own and read_part(own)
        # what all the names share is the title, unless only a number is left without it ("Clarinet 1", "Clarinet 2"):
        # "Jingle Bells - program notes" is not a part for bells
        if not read and len(re.sub(r"[^a-z]", "", _NUMBER_WORDS.sub("", own.lower()))) <= 2:
            read = read_part(stem(name))
        found.append(read or None)
    return _count_same(found, names), start, end


def _number_in(name, start, end):
    words = _words(name)
    match = _NUMBER.search(" ".join(words[start:len(words) - end]) or stem(name))
    if not match:
        return None
    first, second = str(int(match.group(1))), match.group(2) and str(int(match.group(2)))
    return f"{first} & {second}" if second else first


def _count_same(found, names):
    """Files that read alike, with no number of their own ("01 Trumpet", "02 Trumpet"), are numbered in order."""
    same = {}
    for i, read in enumerate(found):
        if isinstance(read, tuple) and read[3] is None:
            same.setdefault(read, []).append(i)
    for read, files in same.items():
        if len(files) > 1:
            for n, i in enumerate(sorted(files, key=lambda i: natural(names[i])), 1):
                found[i] = (*read[:3], str(n))
    return found


def _named(found):
    """Names for what was read: the key and clef are shown only where they tell two parts apart."""
    parts = [f for f in found if isinstance(f, tuple)]
    names = iter(part_names.qualified_names(parts))
    return [next(names) if isinstance(f, tuple) else (f or "") for f in found]


def suggest(files):
    """files: [{"name", "folder"}], folder being the name of the folder it is in, or None if not known.

    Returns {"suggestions": [{"names", "folders", "both"}] in the same order, each a part name or "",
             "use": {"names": bool, "folders": bool}, "title": str}."""
    names = [f["name"] for f in files]
    by_name, start, end = _read_all(names)
    folders = {f["folder"]: read_part(f["folder"]) for f in files if f["folder"]}
    by_folder = [folders.get(f["folder"]) for f in files]

    # going by the folder alone, several files in one are numbered in the order of their names
    counted = list(by_folder)
    for folder, read in folders.items():
        inside = sorted((i for i, f in enumerate(files) if f["folder"] == folder), key=lambda i: natural(names[i]))
        if isinstance(read, tuple) and read[3] is None and len(inside) > 1:
            for n, i in enumerate(inside, 1):
                counted[i] = (*read[:3], str(n))

    # both: the name's word first; where it names no instrument, the folder's, with the number in the name.
    # That number must tell the files apart, and be a part's, not "scan 0001"
    both = [own or folder for own, folder in zip(by_name, counted)]
    for folder in folders:
        inside = [i for i, f in enumerate(files) if f["folder"] == folder and by_name[i] is None]
        numbers = [_number_in(names[i], start, end) for i in inside]
        if len(set(numbers)) == len(numbers):
            for i, number in zip(inside, numbers):
                if isinstance(both[i], tuple) and number:
                    both[i] = (*both[i][:3], number)

    unread = [i for i, own in enumerate(by_name) if own is None]
    use_folders = any(by_folder[i] for i in unread)
    use_names = any(by_name) or not use_folders or any(_number_in(names[i], start, end) for i in unread)
    return {
        "suggestions": [{"names": n, "folders": f, "both": b}
                        for n, f, b in zip(_named(by_name), _named(counted), _named(both))],
        "use": {"names": use_names, "folders": use_folders},
        "title": _title(names, folders, start),
    }


def _title(names, folders, start):
    """The words all the files start with, less an instrument that is the part's; or the one folder they are in."""
    words = _words(names[0])[:start] if len(names) > 1 else []
    ended = bool(words) and not re.search(r"[^\W_]", words[-1])  # by a dash: "Concerto for Trumpet - "
    words = [w for w in words if re.search(r"[^\W_]", w) or w.strip("_")]
    while words and not re.search(r"[^\W_]", words[-1]):
        words.pop()
    while words and not ended and read_part(words[-1]) is not None:  # "Sleigh Ride Trumpet" 1, 2, 3
        words.pop()
        while words and not re.search(r"[^\W_]", words[-1]):
            words.pop()
    title = " ".join(words)
    only_a_part = part_names.instrument_named(title) is not None
    if re.search(r"[^\W\d_]", title) and not only_a_part:
        return title
    if len(folders) == 1:
        [(folder, read)] = folders.items()
        if read is None:
            return folder
    return ""

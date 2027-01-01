"""My parts: what someone in a band plays, and those parts of every score, to open, print and download.

The band's admins say what each person plays (band_members.plays): an instrument ("Trumpet"), or one part of it
("Trumpet 2"). That is all a member may open. Where it means several parts, as Trumpet does with a Trumpet 1, 2 and
3, the person ticks which are theirs (band_members.ticked), which only decides what they are shown. Librarians and
admins may open any part, so they tick from all of them.

A name fits every score's way of writing it, as a concert's chairs do (concerts.plays): "Trumpet 2" also gets
"Trumpet" from a score with one trumpet part.
"""
import re

import part_names
import splits
from concerts import canonical_instrument, file_part, plays, tidy_part

MAX_PARTS = 30  # that one person can play

# instruments whose name stands for several others, when the band says someone plays it
_MALLETS = ("Glockenspiel", "Xylophone", "Marimba", "Vibraphone", "Chimes", "Bells", "Mallets")
GROUPS = {
    "percussion": (*_MALLETS, "Percussion", "Snare Drum", "Bass Drum", "Tenor Drums", "Timpani", "Cymbals", "Triangle",
                   "Tambourine", "Wood Block", "Conga", "Bongo Drums"),
    "mallets": _MALLETS,
    "saxophone": tuple(i.name for i in part_names.INSTRUMENTS if i.family == "Saxophone"),
}
_GROUP_KEYS = {group: {splits.name_key(n) for n in names} for group, names in GROUPS.items()}
_DRUMMING = re.compile(r"\b(percussion|drums?|drum (set|kit))\b", re.IGNORECASE)  # names the app has no instrument for


def _instrument(part):
    return splits.name_key(canonical_instrument(part))


def _in_group(part, group):
    """Whether any of what a part is for is in the group: "Bass Drum & Cymbals" is percussion."""
    names = [canonical_instrument(n) for n in [part, *re.split(r"\s*(?:&|/|,|\band\b)\s*", part)] if n]
    return any(splits.name_key(n) in _GROUP_KEYS[group] for n in names) or (
        group == "percussion" and bool(_DRUMMING.search(part)))


def is_mine(part, mine):
    """Whether this part of a score is for someone who plays what `mine` names."""
    for m in mine:
        if _instrument(m) == _instrument(part):
            if plays(m, part):
                return True
        elif splits.name_key(m) in GROUPS and _in_group(part, splits.name_key(m)):
            return True
    return False


def known(name):
    """Whether the app knows the instrument, so that it can find its parts whatever a score calls them."""
    return part_names.instrument_named(canonical_instrument(name)) is not None or bool(_DRUMMING.search(name))


def in_section(said, instruments):
    """Which of a concert section's instruments someone plays, by what the admins say: None if they play none of them,
    [] if they get all its parts, or else the parts that are theirs, for concerts' chairs."""
    parts, covered = {}, set()
    for name in said:
        for instrument in instruments:
            if not is_mine(instrument, [name]):
                continue
            # "Percussion" means each of the section's drums, while "Trumpet 2" is only that part of Trumpet
            part = name if _instrument(name) == splits.name_key(instrument) else instrument
            parts[splits.name_key(part)] = part
            if splits.name_key(part) == splits.name_key(instrument):
                covered.add(splits.name_key(instrument))
    if not parts:
        return None
    if covered >= {splits.name_key(i) for i in instruments}:
        return []
    return [p for key, p in parts.items() if key in covered or _instrument(p) not in covered]


def _typed(name):
    """A part as people write it, the app's way: "2nd Clarinet" -> "Clarinet 2", "Baritone TC" -> "Baritone T.C."."""
    name = re.sub(r"^(\d{1,2})(?:st|nd|rd|th)\s+(.+)$", r"\2 \1", name, flags=re.IGNORECASE)
    name = re.sub(r"\(?\b(?:(t)reble|(b)ass)\s+clef\)?", lambda m: f"{(m[1] or m[2]).upper()}.C.", name, flags=re.IGNORECASE)
    name = re.sub(r"\b([tb])\.?\s?c\b\.?", lambda m: f"{m[1].upper()}.C.", name, flags=re.IGNORECASE)
    name = re.sub(r"^([A-G]) (?=[A-Za-z]{2})(.+?)( \d+)?$", r"\2 in \1\3", name)
    return tidy_part(name)


def read_plays(value):
    """What someone plays, from a list or from text like "Baritone/Euphonium" or "Trumpet 1, 2"."""
    if isinstance(value, list):
        value = ",".join(v for v in value if isinstance(v, str))
    found = {}
    # an & before a number is in a part's name ("Trombone 1 & 2"); any other is between two
    for piece in re.split(r"[,;/+\n]|&(?!\s*\d)|\band\b", value if isinstance(value, str) else ""):
        name = splits.clean_name(piece)
        if not name:
            continue
        if re.fullmatch(r"\d{1,2}(st|nd|rd|th)?", name, re.IGNORECASE) and found:
            name = f"{canonical_instrument(list(found.values())[-1])} {re.match(r'[0-9]+', name)[0]}"
        name = _typed(name)
        found[splits.name_key(name)] = name
    return list(found.values())


def _says_more(part, than):
    """Whether `part` names all that `than` does, and something else too: "Trumpet 2" than "Trumpet"."""
    a, b = part_names.parse_name(part), part_names.parse_name(than)
    fields = ("key", "clef", "number")
    return (_instrument(part) == _instrument(than) and all(a[f] == b[f] for f in fields if b[f])
            and any(a[f] and not b[f] for f in fields))


def choices(files):
    """The parts to choose from: every part of these files, each once.

    A name that could mean several of the others is left out, since choosing it would get them all: "Trumpet" where
    there is a Trumpet 1, and "Trombone 1 & 2" where there is a Trombone 1 and a Trombone 2."""
    names = {}
    for f in files:
        if f["appProperties"].get("bpm_kind") == "part":
            part = tidy_part(splits.clean_name(file_part(f)) or file_part(f))
            names.setdefault(splits.name_key(part), part)
    names = list(names.values())

    def both_apart(name):
        read = part_names.parse_name(name)
        numbers = re.findall(r"\d+", read["number"] or "")
        alone = {part_names.parse_name(n)["number"] for n in names
                 if _instrument(n) == _instrument(name)
                 and all(part_names.parse_name(n)[f] == read[f] for f in ("key", "clef"))}
        return len(numbers) > 1 and set(numbers) <= alone
    return sorted(n for n in names if not any(_says_more(other, n) for other in names) and not both_apart(n))


def for_person(files, said, ticked, any_part):
    """What to show someone. said: what the admins say they play; ticked: what they ticked; any_part: whether they may
    have any part, or only what the admins said. Returns
    - options: the parts to tick from, or [] if there is no choice to make
    - mine: what they play
    - ask: whether they have to tick before anything is shown, and unclear: what they had that now means several parts
    """
    every = choices(files)
    theirs = [o for o in every if is_mine(o, said)]
    options = every if any_part else theirs if len(theirs) > 1 else []
    # a tick counts only while the admins' word covers it
    valid = [t for t in ticked if any_part or is_mine(t, said)]
    unclear = [t for t in valid if t not in every and any(_says_more(o, t) for o in every)]
    if valid and options:
        return {"options": options, "mine": valid, "ask": bool(unclear), "unclear": unclear}
    return {"options": options, "mine": said, "ask": len(theirs) > 1 or (any_part and not said), "unclear": []}

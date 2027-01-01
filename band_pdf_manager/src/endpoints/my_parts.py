"""My parts: what someone in a band plays, and those parts of every score, to open, print and download.

Each person says which parts they play, from all the parts the band's scores have. It is kept with their place in the
band (band_members.parts). A member may open only those parts; librarians and admins may open any, and use this to
get their own. A choice fits every score's way of naming it, as a concert's chairs do (concerts.plays): "Trumpet 2"
also gets "Trumpet" from a score with one trumpet part.
"""
import re

import part_names
import splits
from concerts import canonical_instrument, file_part, plays, tidy_part

MAX_PARTS = 30  # that one person can play


def _instrument(part):
    return splits.name_key(canonical_instrument(part))


def is_mine(part, mine):
    """Whether this part of a score is for someone who plays the parts in `mine`."""
    return any(_instrument(m) == _instrument(part) and plays(m, part) for m in mine)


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


def unclear(mine, options):
    """What someone chose that has since turned out to be several parts: "Trumpet", once a score has a Trumpet 1."""
    return [m for m in mine if m not in options and any(_says_more(o, m) for o in options)]

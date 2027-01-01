"""Reads a band list: a CSV file with a row for each person, as saved from Excel, Google Sheets or Google Contacts.

Its first row names the columns. Only the email address is needed; a name, a role and what they play are used if they are
there, and any other column is passed over (and named, so nobody thinks it was saved).
"""
import csv
import io
import re

import my_parts
from concerts import EMAIL

MAX_BYTES = 1024 * 1024
MAX_ROWS = 500
MAX_NAME = 80

# what each column may be called, in lower case with only its letters and digits
COLUMNS = {
    "email": {"email", "emails", "mail", "emailaddress", "googleaccount", "googleaccountemail", "googleemail",
              "email1value"},
    "name": {"name", "fullname", "member", "membername", "player", "playername"},
    "first": {"first", "firstname", "givenname"},
    "last": {"last", "lastname", "surname", "familyname"},
    "role": {"role", "bandrole"},
    "instrument": {"instrument", "instruments", "plays"},
    "part": {"part", "parts", "chair", "partname"},
}
ROLES = {"member": {"member", "user", "player", "musician"}, "librarian": {"librarian"},
         "admin": {"admin", "administrator"}}


class BandListError(Exception):
    """Why the file as a whole can't be read, in words for the person who chose it."""


def _key(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")  # Excel's "Unicode text"
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # Excel's plain CSV, on Windows


def _rows(data):
    if data.startswith((b"PK", b"\xd0\xcf\x11\xe0")):
        raise BandListError("This is an Excel workbook. In Excel, use File > Save As and choose CSV.")
    text = _text(data)
    first = next((line for line in text.splitlines() if line.strip()), "")
    # Excel writes semicolons where a comma is the decimal point
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        return [(reader.line_num, [cell.strip() for cell in row]) for row in reader if any(c.strip() for c in row)]
    except csv.Error as e:
        raise BandListError("This file can't be read as a CSV file.") from e


def _role(text):
    """(role, None), (None, None) if the row doesn't give one, or (None, what is wrong)."""
    key = _key(text)
    if not text:
        return None, None
    for role, names in ROLES.items():
        if key in names or key.removesuffix("s") in names:
            return role, None
    return None, f"“{text[:40]}” is not a role. Use member, librarian or admin."


def _plays(instrument, part):
    """What they play. The part says it best ("Trumpet 2"), but may be only a number, or a clef, to go with the
    instrument."""
    if re.fullmatch(r"\d{1,2}(st|nd|rd|th)?|solo|[tb]\.?\s?c\.?", part, re.IGNORECASE) and instrument:
        part = f"{instrument} {re.sub(r'(?<=[0-9])(st|nd|rd|th)$', '', part, flags=re.IGNORECASE)}"
    return my_parts.read_plays(part or instrument)


def read(data):
    """{"rows": [{"line", "email", "name", "role", "plays", "problem"}], "ignored": [column, ...]}

    name and role are None, and plays is [], where the file doesn't give one. Raises BandListError."""
    rows = _rows(data)
    if not rows:
        raise BandListError("This file is empty.")
    _, header = rows[0]
    columns, ignored = {}, []
    for i, title in enumerate(header):
        what = next((w for w, names in COLUMNS.items() if _key(title) in names), None)
        if what and what not in columns:
            columns[what] = i
        elif title:
            ignored.append(title[:40])
    if "email" not in columns:
        raise BandListError("The first row must name the columns, and one of them must be Email.")
    if len(rows) - 1 > MAX_ROWS:
        raise BandListError(f"A band list can have up to {MAX_ROWS} people. This one has {len(rows) - 1}.")

    people, lines = [], {}
    for line, row in rows[1:]:
        def cell(what):
            i = columns.get(what)
            return row[i] if i is not None and i < len(row) else ""
        email = cell("email").lower()
        name = " ".join((cell("name") or f"{cell('first')} {cell('last')}").split())[:MAX_NAME]
        role, problem = _role(cell("role"))
        plays = _plays(cell("instrument"), cell("part"))
        if not email:
            problem = "No email address."
        elif len(email) > 254 or not EMAIL.fullmatch(email):
            problem = "Not an email address."
        elif email in lines:
            problem = f"Also on line {lines[email]}."
        elif len(plays) > my_parts.MAX_PARTS:
            problem = f"More than {my_parts.MAX_PARTS} parts."
        else:
            lines[email] = line
        people.append({"line": line, "email": email[:254], "name": name or None, "role": role, "plays": plays,
                       "problem": problem})
    return {"rows": people, "ignored": ignored}

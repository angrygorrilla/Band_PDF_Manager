"""Small SQLite store for server-side state (who may use the app, linked Google accounts and processing jobs)."""
import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("BPM_DB_PATH", os.path.join(BASE_DIR, "data", "band_pdf_manager.sqlite3"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS google_accounts (
    auth0_sub         TEXT PRIMARY KEY,
    google_email      TEXT,
    refresh_token_enc TEXT NOT NULL,
    root_folder_id    TEXT,
    scopes            TEXT NOT NULL,
    connected_at      TEXT NOT NULL
);

-- one row per uploaded score; status goes
--   (awaiting_file ->) queued -> reading -> review -> splitting -> uploading -> done
-- awaiting_file: the job was made and the browser is sending the PDF straight to storage (plan step G3)
-- review can also end in cancelled (by the librarian) or expired (not checked in time); any step can end in error
CREATE TABLE IF NOT EXISTS jobs (
    id              TEXT PRIMARY KEY,
    auth0_sub       TEXT NOT NULL,
    filename        TEXT NOT NULL,
    status          TEXT NOT NULL,
    drive_folder_id TEXT,
    parts_count     INTEGER,
    error           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    page_count      INTEGER,
    proposed_split  TEXT,
    final_split     TEXT,
    reviewed_at     TEXT,
    replaces        TEXT, -- the saved job this one changes, if it was opened again (see reopen.py)
    imported        INTEGER, -- 1 if its files were in Drive already and only tagged (see import_scores.py)
    band_id         TEXT -- see band_of
);
CREATE INDEX IF NOT EXISTS jobs_by_user ON jobs (auth0_sub, created_at);

-- pages sent to Google Cloud Vision each month ("2026-12"), for the monthly limit in ocr_vision.py
CREATE TABLE IF NOT EXISTS vision_usage (
    month TEXT PRIMARY KEY,
    pages INTEGER NOT NULL
);

-- problems users reported, for triage (reports.py); actions is JSON: the buttons they pressed before it.
-- The screenshot is a file (report_files.py); screenshot_type is its MIME type, or null if there is none
CREATE TABLE IF NOT EXISTS bug_reports (
    id              TEXT PRIMARY KEY,
    auth0_sub       TEXT NOT NULL,
    email           TEXT NOT NULL,
    about           TEXT NOT NULL,
    reported_at     TEXT NOT NULL,
    actions         TEXT NOT NULL,
    screen          TEXT,
    job_id          TEXT,
    browser         TEXT,
    window_size     TEXT,
    screenshot_type TEXT,
    status          TEXT NOT NULL,
    priority        TEXT,
    notes           TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS bug_reports_by_time ON bug_reports (created_at);

-- who may use the app, and what they may do. A person has one role, and a role has permissions (the names are
-- in auth.py). auth.py checks these on every request, and admins change them on the Users page (users.py)
CREATE TABLE IF NOT EXISTS roles (
    name        TEXT PRIMARY KEY,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS role_permissions (
    role       TEXT NOT NULL REFERENCES roles (name),
    permission TEXT NOT NULL,
    PRIMARY KEY (role, permission)
);
CREATE TABLE IF NOT EXISTS users (
    id       TEXT PRIMARY KEY, -- user_id(email)
    email    TEXT NOT NULL UNIQUE, -- of their Google account, in lower case
    role     TEXT NOT NULL REFERENCES roles (name),
    added_by TEXT, -- an admin's email, or null if set_up_access added them
    added_at TEXT NOT NULL
);

-- a band: its scores, sections and concerts carry its id, and are kept in one person's Google Drive
CREATE TABLE IF NOT EXISTS bands (
    id          TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    drive_sub   TEXT NOT NULL, -- whose Drive: the auth0_sub of the person who made the band...
    drive_email TEXT NOT NULL, -- ...and the address they log in with
    created_at  TEXT NOT NULL,
    deleted_at  TEXT, -- when it was deleted: nobody can open it from then on (band_removal.py)
    move_status TEXT, -- queued, working or error while the band is being moved to another Drive (band_move.py)
    move        TEXT, -- JSON: {id, to_sub, to_email, done, total, error, switching, updated_at}
    removal_started_at TEXT -- when the cleanup began to remove its scores: too late to bring it back
);

-- what the members of a band may do in it, as roles and role_permissions are for the app as a whole
CREATE TABLE IF NOT EXISTS band_roles (
    name        TEXT PRIMARY KEY,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS band_role_permissions (
    role       TEXT NOT NULL REFERENCES band_roles (name),
    permission TEXT NOT NULL,
    PRIMARY KEY (role, permission)
);
CREATE TABLE IF NOT EXISTS band_members (
    band_id  TEXT NOT NULL REFERENCES bands (id),
    user_id  TEXT NOT NULL REFERENCES users (id),
    email    TEXT NOT NULL, -- of that user
    name     TEXT NOT NULL, -- may be empty
    role     TEXT NOT NULL REFERENCES band_roles (name),
    added_by TEXT NOT NULL, -- an email
    added_at TEXT NOT NULL,
    plays    TEXT NOT NULL DEFAULT '[]', -- JSON: what the band's admins say they play: ["Trumpet"] (my_parts.py)
    ticked   TEXT NOT NULL DEFAULT '[]', -- JSON: which parts of that are theirs, which they say: ["Trumpet 2"]
    PRIMARY KEY (band_id, user_id)
);
CREATE INDEX IF NOT EXISTS band_members_by_user ON band_members (user_id);
"""

JOB_STATUSES = ("awaiting_file", "queued", "reading", "review", "splitting", "uploading", "done", "error", "cancelled", "expired")
# jobs the worker is (or should be) busy with; "processing" is the old name for reading + splitting
UNFINISHED_STATUSES = ("queued", "reading", "processing", "splitting", "uploading")
JSON_FIELDS = ("proposed_split", "final_split")
JOB_FIELDS = {"drive_folder_id", "parts_count", "error", "page_count", "proposed_split", "final_split", "replaces",
              "reviewed_at", "imported", "band_id"}
REPORT_STATUSES = ("new", "accepted", "in_progress", "fixed", "wont_fix")
REPORT_PRIORITIES = ("high", "medium", "low")  # or None, until someone has decided
# what the user's report says, and what triage may change afterwards
REPORT_FIELDS = ("auth0_sub", "email", "about", "reported_at", "actions", "screen", "job_id", "browser",
                 "window_size", "screenshot_type")
REPORT_TRIAGE_FIELDS = {"status", "priority", "notes"}
# the roles every store starts with: name -> (description, permissions). Only a missing role is added, so a
# release that adds a permission must also add it to the roles already stored
ADMIN_ROLE, USER_ROLE, MEMBER_ROLE = "admin", "user", "member"
DEFAULT_ROLES = {
    ADMIN_ROLE: ("Everything a user can do, plus bug reports and this page",
                 ("use_app", "triage_reports", "manage_users")),
    USER_ROLE: ("Use the app: upload scores, split them and make concerts", ("use_app",)),
    # given to people a band's admin adds who weren't in the app already
    MEMBER_ROLE: ("Only what their bands let them do. Band admins add these people", ("use_bands",)),
}
# the same for the roles within a band. The permissions are in auth.py
BAND_ADMIN, BAND_LIBRARIAN, BAND_MEMBER = "admin", "librarian", "member"
DEFAULT_BAND_ROLES = {
    BAND_ADMIN: ("Everything a librarian can do, plus concerts, sections and the band's members",
                 ("view_own_parts", "view_parts", "manage_scores", "manage_concerts", "manage_members")),
    BAND_LIBRARIAN: ("Add, change and remove scores, and open every part",
                     ("view_own_parts", "view_parts", "manage_scores")),
    BAND_MEMBER: ("See, print and download only the parts an admin says they play", ("view_own_parts",)),
}
# columns added after the first release; added to older databases when they are opened
ADDED_JOB_COLUMNS = {"page_count": "INTEGER", "proposed_split": "TEXT", "final_split": "TEXT",
                     "reviewed_at": "TEXT", "replaces": "TEXT", "imported": "INTEGER", "band_id": "TEXT"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    _add_missing_columns(conn)
    return conn


def _add_missing_columns(conn):
    for table, columns in (("jobs", ADDED_JOB_COLUMNS), ("sections", ADDED_SECTION_COLUMNS),
                           ("concerts", ADDED_CONCERT_COLUMNS), ("bands", ADDED_BAND_COLUMNS)):
        have = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
        for column, kind in columns.items():
            if column not in have:
                try:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
                except sqlite3.OperationalError as e:
                    # another connection added it between our check and now
                    if "duplicate column" not in str(e):
                        raise
    conn.commit()


def _job(row):
    if row is None:
        return None
    job = dict(row)
    for field in JSON_FIELDS:
        if job.get(field) is not None:
            job[field] = json.loads(job[field])
    return job


def _job_values(fields):
    unknown = set(fields) - JOB_FIELDS - {"filename"}  # which every job has from the start
    if unknown:
        raise ValueError(f"unknown job fields {sorted(unknown)}")
    return {k: json.dumps(v) if k in JSON_FIELDS and v is not None else v for k, v in fields.items()}


def get_google_account(auth0_sub):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM google_accounts WHERE auth0_sub = ?", (auth0_sub,)).fetchone()
        return dict(row) if row else None


def upsert_google_account(auth0_sub, google_email, refresh_token_enc, root_folder_id, scopes):
    with closing(_connect()) as conn, conn:
        conn.execute(
            """INSERT INTO google_accounts
                   (auth0_sub, google_email, refresh_token_enc, root_folder_id, scopes, connected_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(auth0_sub) DO UPDATE SET
                   google_email = excluded.google_email,
                   refresh_token_enc = excluded.refresh_token_enc,
                   root_folder_id = excluded.root_folder_id,
                   scopes = excluded.scopes,
                   connected_at = excluded.connected_at""",
            (auth0_sub, google_email, refresh_token_enc, root_folder_id, scopes, _now()),
        )


def set_root_folder_id(auth0_sub, root_folder_id):
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE google_accounts SET root_folder_id = ? WHERE auth0_sub = ?",
                     (root_folder_id, auth0_sub))


def delete_google_account(auth0_sub):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM google_accounts WHERE auth0_sub = ?", (auth0_sub,))


# ---- which band a record is in ----
# A job, section or concert has an auth0_sub, whose Drive it is in, and a band_id. Those made before there were
# bands have no band_id: they are in the first band of the person whose Drive it is, whose id follows from theirs.

def first_band_id(auth0_sub):
    return hashlib.sha256(f"first band of {auth0_sub}".encode()).hexdigest()[:32]


def band_of(record):
    return record.get("band_id") or first_band_id(record["auth0_sub"])


#SQL and its parameters for "in this band", or for any band if band_id is None
def _in_band(auth0_sub, band_id):
    if band_id is None:
        return "", ()
    return " AND COALESCE(band_id, ?) = ?", (first_band_id(auth0_sub), band_id)


def create_job(auth0_sub, filename, status="queued", band_id=None):
    if status not in ("queued", "awaiting_file"):
        raise ValueError(f"a job cannot start as {status!r}")
    job_id = uuid.uuid4().hex
    now = _now()
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO jobs (id, auth0_sub, filename, status, created_at, updated_at, band_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (job_id, auth0_sub, filename, status, now, now, band_id),
        )
    return job_id


def get_job(job_id):
    with closing(_connect()) as conn:
        return _job(conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone())


#the newest jobs in this person's Drive; with band_id, only that band's
def list_jobs(auth0_sub, limit=50, band_id=None):
    in_band, params = _in_band(auth0_sub, band_id)
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT * FROM jobs WHERE auth0_sub = ?{in_band} ORDER BY created_at DESC LIMIT ?",
            (auth0_sub, *params, limit),
        ).fetchall()
        return [_job(r) for r in rows]


#change a job's status and any of the JOB_FIELDS (proposed_split and final_split are stored as JSON)
#with from_status, only change it if the job is still in that status; returns True if it changed
def update_job(job_id, status, from_status=None, **fields):
    if status not in JOB_STATUSES:
        raise ValueError(f"unknown job status {status!r}")
    values = _job_values(fields)
    sets = ", ".join(["status = ?", "updated_at = ?"] + [f"{k} = ?" for k in values])
    where, params = "id = ?", [job_id]
    if from_status is not None:
        where += " AND status = ?"
        params.append(from_status)
    with closing(_connect()) as conn, conn:
        cur = conn.execute(f"UPDATE jobs SET {sets} WHERE {where}",
                           (status, _now(), *values.values(), *params))
        return cur.rowcount == 1


#forget a job altogether
def delete_job(job_id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))


#ids of every job in one of the given statuses, for all users
def job_ids_with_status(*statuses):
    placeholders = ", ".join("?" for _ in statuses)
    with closing(_connect()) as conn:
        rows = conn.execute(f"SELECT id FROM jobs WHERE status IN ({placeholders})", statuses).fetchall()
        return {r["id"] for r in rows}


#ids of jobs that have been in the given status since before the given ISO time
def jobs_older_than(status, cutoff):
    with closing(_connect()) as conn:
        rows = conn.execute("SELECT id FROM jobs WHERE status = ? AND updated_at < ?", (status, cutoff)).fetchall()
        return [r["id"] for r in rows]


def review_jobs_older_than(cutoff):
    return jobs_older_than("review", cutoff)


#jobs left unfinished by a server stop will never be picked up again, so mark them failed
def fail_unfinished_jobs(message):
    placeholders = ", ".join("?" for _ in UNFINISHED_STATUSES)
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            f"UPDATE jobs SET status = 'error', error = ?, updated_at = ? WHERE status IN ({placeholders})",
            (message, _now(), *UNFINISHED_STATUSES),
        )
        return cur.rowcount


# ---- sections and concerts (concerts.py) ----

SCHEMA += """
-- a section of the band ("Trumpets"): the instruments it plays and who gets its music (both JSON lists), and
-- the parts of those who get only their own (JSON: {email: ["Trumpet 1", ...]})
CREATE TABLE IF NOT EXISTS sections (
    id          TEXT PRIMARY KEY,
    auth0_sub   TEXT NOT NULL,
    name        TEXT NOT NULL,
    instruments TEXT NOT NULL,
    emails      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    players     TEXT NOT NULL DEFAULT '{}',
    band_id     TEXT -- see band_of
);
CREATE INDEX IF NOT EXISTS sections_by_user ON sections (auth0_sub);

-- a concert: the scores in it, and what the app last made for it in Drive; status goes
--   draft -> queued -> working -> done or error, and round again each time Drive is updated
CREATE TABLE IF NOT EXISTS concerts (
    id             TEXT PRIMARY KEY,
    auth0_sub      TEXT NOT NULL,
    name           TEXT NOT NULL,
    status         TEXT NOT NULL,
    score_ids      TEXT NOT NULL, -- JSON: job ids, in the order they were added
    skip_sections  TEXT NOT NULL, -- JSON: ids of the sections this concert is not for
    dropped        TEXT NOT NULL, -- JSON: [section id, Drive id of the part] left out on purpose
    made           TEXT NOT NULL, -- JSON: the folders, copies and permissions in Drive (see concerts.py)
    task           TEXT,          -- JSON: what the worker is to do
    problems       TEXT NOT NULL, -- JSON: what did not work in the last update
    error          TEXT,
    progress_done  INTEGER,
    progress_total INTEGER,
    synced_at      TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    band_id        TEXT           -- see band_of
);
CREATE INDEX IF NOT EXISTS concerts_by_user ON concerts (auth0_sub);
"""

# concerts the worker is (or should be) busy with; they cannot be changed until it has finished
BUSY_CONCERT = ("queued", "working")
IDLE_CONCERT = ("draft", "done", "error")
CONCERT_JSON = ("score_ids", "skip_sections", "dropped", "made", "task", "problems")
SECTION_JSON = ("instruments", "emails", "players")
# columns added to these tables after they were first made
ADDED_SECTION_COLUMNS = {"players": "TEXT NOT NULL DEFAULT '{}'", "band_id": "TEXT"}
ADDED_CONCERT_COLUMNS = {"band_id": "TEXT"}
ADDED_BAND_COLUMNS = {"deleted_at": "TEXT", "removal_started_at": "TEXT", "move_status": "TEXT", "move": "TEXT"}
NEW_CONCERT = {"status": "draft", "score_ids": [], "skip_sections": [], "dropped": [], "made": {}, "task": None,
               "problems": [], "error": None, "progress_done": None, "progress_total": None, "synced_at": None}
CONCERT_FIELDS = {"name", *NEW_CONCERT}
SECTION_FIELDS = {"name", "instruments", "emails", "players"}


def _to_store(fields, allowed, json_fields):
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unknown fields {sorted(unknown)}")
    return {k: json.dumps(v) if k in json_fields and v is not None else v for k, v in fields.items()}


def _from_store(row, json_fields):
    if row is None:
        return None
    return {k: json.loads(v) if k in json_fields and v is not None else v for k, v in dict(row).items()}


#the stored values of a new section or concert, without its id
def _new_section(auth0_sub, name, instruments, emails, players=None, band_id=None):
    now = _now()
    return {"auth0_sub": auth0_sub, "band_id": band_id, "created_at": now, "updated_at": now, **_to_store(
        {"name": name, "instruments": instruments, "emails": emails, "players": players or {}},
        SECTION_FIELDS, SECTION_JSON)}


def _new_concert(auth0_sub, name, fields, band_id=None):
    now = _now()
    return {"auth0_sub": auth0_sub, "band_id": band_id, "created_at": now, "updated_at": now,
            **_to_store({**NEW_CONCERT, "name": name, **fields}, CONCERT_FIELDS, CONCERT_JSON)}


def _by_name(rows):
    return sorted(rows, key=lambda r: r["name"].lower())


def _insert(table, values):
    with closing(_connect()) as conn, conn:
        conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
                     tuple(values.values()))


def create_section(auth0_sub, name, instruments, emails, players=None, band_id=None):
    section_id = uuid.uuid4().hex
    _insert("sections", {"id": section_id, **_new_section(auth0_sub, name, instruments, emails, players, band_id)})
    return section_id


def get_section(section_id):
    with closing(_connect()) as conn:
        return _from_store(conn.execute("SELECT * FROM sections WHERE id = ?", (section_id,)).fetchone(), SECTION_JSON)


def list_sections(auth0_sub, band_id=None):
    in_band, params = _in_band(auth0_sub, band_id)
    with closing(_connect()) as conn:
        rows = conn.execute(f"SELECT * FROM sections WHERE auth0_sub = ?{in_band}", (auth0_sub, *params)).fetchall()
        return _by_name([_from_store(r, SECTION_JSON) for r in rows])


def update_section(section_id, **fields):
    values = {**_to_store(fields, SECTION_FIELDS, SECTION_JSON), "updated_at": _now()}
    with closing(_connect()) as conn, conn:
        conn.execute(f"UPDATE sections SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                     (*values.values(), section_id))


def delete_section(section_id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM sections WHERE id = ?", (section_id,))


#concert_id is given only to bring back a concert found in Drive; it raises if that concert already exists
def create_concert(auth0_sub, name, concert_id=None, band_id=None, **fields):
    concert_id = concert_id or uuid.uuid4().hex
    _insert("concerts", {"id": concert_id, **_new_concert(auth0_sub, name, fields, band_id)})
    return concert_id


def get_concert(concert_id):
    with closing(_connect()) as conn:
        return _from_store(conn.execute("SELECT * FROM concerts WHERE id = ?", (concert_id,)).fetchone(), CONCERT_JSON)


#newest first
def list_concerts(auth0_sub, band_id=None):
    in_band, params = _in_band(auth0_sub, band_id)
    with closing(_connect()) as conn:
        rows = conn.execute(f"SELECT * FROM concerts WHERE auth0_sub = ?{in_band} ORDER BY created_at DESC",
                            (auth0_sub, *params)).fetchall()
        return [_from_store(r, CONCERT_JSON) for r in rows]


#change a concert if its status is one of from_statuses; returns True if it changed
def update_concert(concert_id, from_statuses, **fields):
    values = {**_to_store(fields, CONCERT_FIELDS, CONCERT_JSON), "updated_at": _now()}
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            f"UPDATE concerts SET {', '.join(f'{k} = ?' for k in values)} "
            f"WHERE id = ? AND status IN ({', '.join('?' for _ in from_statuses)})",
            (*values.values(), concert_id, *from_statuses))
        return cur.rowcount == 1


#delete a concert if its status is one of from_statuses; returns True if it was deleted
def delete_concert(concert_id, from_statuses):
    with closing(_connect()) as conn, conn:
        cur = conn.execute(f"DELETE FROM concerts WHERE id = ? AND status IN ({', '.join('?' for _ in from_statuses)})",
                           (concert_id, *from_statuses))
        return cur.rowcount == 1


#[(id, updated_at)] of every user's concerts the worker is (or should be) busy with
def busy_concerts():
    with closing(_connect()) as conn:
        rows = conn.execute(f"SELECT id, updated_at FROM concerts WHERE status IN ({', '.join('?' for _ in BUSY_CONCERT)})",
                            BUSY_CONCERT).fetchall()
        return [(r["id"], r["updated_at"]) for r in rows]


CONCERT_FUNCTIONS = ("create_section", "get_section", "list_sections", "update_section", "delete_section",
                     "create_concert", "get_concert", "list_concerts", "update_concert", "delete_concert",
                     "busy_concerts")


def vision_pages_used(month):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT pages FROM vision_usage WHERE month = ?", (month,)).fetchone()
        return row["pages"] if row else 0


def reserve_vision_pages(month, pages, limit):
    """Count `pages` against the month's Vision limit, all or nothing.

    Returns the month's new total, or None (and counts nothing) if it would go past `limit`.
    One transaction, so two scores read at once can't both squeeze under the limit."""
    with closing(_connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            row = conn.execute("SELECT pages FROM vision_usage WHERE month = ?", (month,)).fetchone()
            total = (row["pages"] if row else 0) + pages
            if total > limit:
                conn.rollback()
                return None
            conn.execute("INSERT INTO vision_usage (month, pages) VALUES (?, ?) "
                         "ON CONFLICT(month) DO UPDATE SET pages = excluded.pages", (month, total))
            conn.commit()
            return total
        except BaseException:
            conn.rollback()
            raise


def release_vision_pages(month, pages):
    """Give back pages reserved but never sent (Vision failed part way through a score)."""
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE vision_usage SET pages = MAX(0, pages - ?) WHERE month = ?", (pages, month))


def _report(row):
    return {**row, "actions": json.loads(row["actions"])} if row else None


def _new_report(fields):
    """Every column of a new report but its id."""
    if set(fields) != set(REPORT_FIELDS):
        raise ValueError(f"a report needs exactly {sorted(REPORT_FIELDS)}")
    now = _now()
    return {**fields, "actions": json.dumps(fields["actions"]), "status": "new", "priority": None, "notes": "",
            "created_at": now, "updated_at": now}


def _report_changes(changes):
    unknown = set(changes) - REPORT_TRIAGE_FIELDS
    if unknown:
        raise ValueError(f"triage cannot change {sorted(unknown)}")
    return {**changes, "updated_at": _now()}


def create_bug_report(report_id, **fields):
    values = {"id": report_id, **_new_report(fields)}
    with closing(_connect()) as conn, conn:
        conn.execute(f"INSERT INTO bug_reports ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)})",
                     tuple(values.values()))


def get_bug_report(report_id):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM bug_reports WHERE id = ?", (report_id,)).fetchone()
        return _report(dict(row)) if row else None


#every user's reports, newest first
def list_bug_reports(limit=500):
    with closing(_connect()) as conn:
        rows = conn.execute("SELECT * FROM bug_reports ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_report(dict(r)) for r in rows]


#change any of REPORT_TRIAGE_FIELDS; returns False if there is no such report
def update_bug_report(report_id, **changes):
    values = _report_changes(changes)
    with closing(_connect()) as conn, conn:
        cur = conn.execute(f"UPDATE bug_reports SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?",
                           (*values.values(), report_id))
        return cur.rowcount == 1


def delete_bug_report(report_id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM bug_reports WHERE id = ?", (report_id,))


def user_id(email):
    """The key of a person's row. Made from their address, so addresses stay out of URLs and logs."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:32]


def _new_user(email, role, added_by):
    return {"id": user_id(email), "email": email.strip().lower(), "role": role, "added_by": added_by,
            "added_at": _now()}


_INSERT_USER = """INSERT INTO users (id, email, role, added_by, added_at)
                  VALUES (:id, :email, :role, :added_by, :added_at)"""


def set_up_access(admin_emails, user_emails):
    """Make sure the default roles exist and somebody is an admin. Changes nothing once that is so.

    With no admin, everyone in admin_emails becomes one. With nobody at all, user_emails are added as users."""
    with closing(_connect()) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            for roles, role_permissions, defaults in (("roles", "role_permissions", DEFAULT_ROLES),
                                                      ("band_roles", "band_role_permissions", DEFAULT_BAND_ROLES)):
                have = {row["name"] for row in conn.execute(f"SELECT name FROM {roles}")}
                for name, (description, permissions) in defaults.items():
                    if name not in have:
                        conn.execute(f"INSERT INTO {roles} (name, description) VALUES (?, ?)", (name, description))
                        conn.executemany(f"INSERT INTO {role_permissions} (role, permission) VALUES (?, ?)",
                                         [(name, p) for p in permissions])
            nobody = conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is None
            if conn.execute("SELECT 1 FROM users WHERE role = ? LIMIT 1", (ADMIN_ROLE,)).fetchone() is None:
                conn.executemany(_INSERT_USER + " ON CONFLICT(id) DO UPDATE SET role = excluded.role",
                                 [_new_user(e, ADMIN_ROLE, None) for e in admin_emails])
            if nobody:
                conn.executemany(_INSERT_USER + " ON CONFLICT(id) DO NOTHING",
                                 [_new_user(e, USER_ROLE, None) for e in user_emails])
            conn.commit()
        except BaseException:
            conn.rollback()
            raise


def _list_roles(table, permissions_table):
    with closing(_connect()) as conn:
        roles = [{**dict(r), "permissions": []} for r in conn.execute(f"SELECT * FROM {table} ORDER BY name")]
        by_name = {r["name"]: r for r in roles}
        for row in conn.execute(f"SELECT * FROM {permissions_table} ORDER BY permission"):
            if row["role"] in by_name:
                by_name[row["role"]]["permissions"].append(row["permission"])
        return roles


def list_roles():
    return _list_roles("roles", "role_permissions")


#{"role", "permissions"} of someone who has been added, or None
def get_access(id):
    with closing(_connect()) as conn:
        rows = conn.execute("""SELECT users.role, role_permissions.permission FROM users
                               LEFT JOIN role_permissions ON role_permissions.role = users.role
                               WHERE users.id = ? ORDER BY role_permissions.permission""", (id,)).fetchall()
        if not rows:
            return None
        return {"role": rows[0]["role"], "permissions": [r["permission"] for r in rows if r["permission"]]}


def get_user(id):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (id,)).fetchone()
        return dict(row) if row else None


def list_users():
    with closing(_connect()) as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY email")]


#returns the new user, or None if that address has been added already
def add_user(email, role, added_by):
    user = _new_user(email, role, added_by)
    with closing(_connect()) as conn, conn:
        cur = conn.execute(_INSERT_USER + " ON CONFLICT(id) DO NOTHING", user)
        return user if cur.rowcount == 1 else None


#returns False if there is no such user
def set_user_role(id, role):
    with closing(_connect()) as conn, conn:
        return conn.execute("UPDATE users SET role = ? WHERE id = ?", (role, id)).rowcount == 1


#they leave their bands too, except those kept in their own Drive, which are theirs again if they come back
def delete_user(id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM users WHERE id = ?", (id,))
        own = [r["id"] for r in conn.execute(
            "SELECT bands.id, drive_email FROM bands JOIN band_members ON band_id = bands.id WHERE user_id = ?",
            (id,)).fetchall() if user_id(r["drive_email"]) == id]
        conn.execute(f"DELETE FROM band_members WHERE user_id = ? AND band_id NOT IN ({', '.join('?' for _ in own)})",
                     (id, *own))


# ---- bands and who is in them (bands.py) ----

MEMBER_JSON = ("plays", "ticked")


def _new_band(name, drive_sub, drive_email):
    return {"name": name, "drive_sub": drive_sub, "drive_email": drive_email.strip().lower(), "created_at": _now()}


#plays is a list here; SQLite keeps it as JSON
def _new_member(band_id, email, name, role, added_by, plays=()):
    return {"band_id": band_id, "user_id": user_id(email), "email": email.strip().lower(), "name": name, "role": role,
            "plays": list(plays), "ticked": [], "added_by": added_by, "added_at": _now()}


def _insert_row(conn, table, values, on_conflict=""):
    values = {k: json.dumps(v) if isinstance(v, list) else v for k, v in values.items()}
    return conn.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({', '.join('?' for _ in values)}) "
                        f"{on_conflict}", tuple(values.values())).rowcount == 1


#make a band, kept in this person's Drive, with them as its admin. Their first one takes in what they had before
#there were bands (see band_of). Returns its id; a first band made twice at once is made once
def create_band(name, drive_sub, drive_email):
    band = _new_band(name, drive_sub, drive_email)
    with closing(_connect()) as conn, conn:
        for band_id in (first_band_id(drive_sub), uuid.uuid4().hex):
            if _insert_row(conn, "bands", {"id": band_id, **band}, "ON CONFLICT(id) DO NOTHING"):
                _insert_row(conn, "band_members", _new_member(band_id, drive_email, "", BAND_ADMIN, drive_email))
                return band_id


BAND_JSON = ("move",)


def get_band(band_id):
    with closing(_connect()) as conn:
        return _from_store(conn.execute("SELECT * FROM bands WHERE id = ?", (band_id,)).fetchone(), BAND_JSON)


def rename_band(band_id, name):
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE bands SET name = ? WHERE id = ?", (name, band_id))


def list_band_roles():
    return _list_roles("band_roles", "band_role_permissions")


#the bands someone is in, as {**band, "role"}, by name
def list_bands(user_id):
    with closing(_connect()) as conn:
        return _by_name([_from_store(r, BAND_JSON) for r in conn.execute(
            "SELECT bands.*, role FROM bands JOIN band_members ON band_id = bands.id "
            "WHERE user_id = ? AND deleted_at IS NULL", (user_id,))])


# ---- deleting a band (band_removal.py) ----

#hide a band; returns False if it was deleted already
def mark_band_deleted(band_id):
    with closing(_connect()) as conn, conn:
        return conn.execute("UPDATE bands SET deleted_at = ? WHERE id = ? AND deleted_at IS NULL",
                            (_now(), band_id)).rowcount == 1


#bring a deleted band back; returns False if its scores are being removed already, or it wasn't deleted
def restore_band(band_id):
    with closing(_connect()) as conn, conn:
        return conn.execute("UPDATE bands SET deleted_at = NULL WHERE id = ? AND deleted_at IS NOT NULL "
                            "AND removal_started_at IS NULL", (band_id,)).rowcount == 1


#say that its scores are being removed, if it was deleted before the ISO time `cutoff`; returns whether it was
def start_band_removal(band_id, cutoff):
    with closing(_connect()) as conn, conn:
        return conn.execute("UPDATE bands SET removal_started_at = COALESCE(removal_started_at, ?) "
                            "WHERE id = ? AND deleted_at < ?", (_now(), band_id, cutoff)).rowcount == 1


#the deleted bands that are not gone yet: everyone's, or those in this person's Drive
def list_deleted_bands(drive_sub=None):
    with closing(_connect()) as conn:
        return _by_name([_from_store(r, BAND_JSON) for r in conn.execute(
            "SELECT * FROM bands WHERE deleted_at IS NOT NULL AND (? IS NULL OR drive_sub = ?)", (drive_sub, drive_sub))])


# ---- moving a band to another Drive (band_move.py) ----

BUSY_MOVE = ("queued", "working")


#set a band's move and its status if the status is one of from_statuses (None: it isn't being moved); move None
#ends it. Returns whether it was
def update_band_move(band_id, from_statuses, status, move):
    move = move and json.dumps({**move, "updated_at": _now()})
    with closing(_connect()) as conn, conn:
        return conn.execute(f"UPDATE bands SET move_status = ?, move = ? WHERE id = ? AND COALESCE(move_status, '') IN "
                            f"({', '.join('?' for _ in from_statuses)})",
                            (status, move, band_id, *(s or "" for s in from_statuses))).rowcount == 1


#the bands the worker is (or should be) moving
def busy_band_moves():
    with closing(_connect()) as conn:
        return [_from_store(r, BAND_JSON) for r in conn.execute(
            f"SELECT * FROM bands WHERE move_status IN ({', '.join('?' for _ in BUSY_MOVE)})", BUSY_MOVE)]


#from now on the band is kept in this person's Drive, and isn't being moved
def finish_band_move(band_id, drive_sub, drive_email):
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE bands SET drive_sub = ?, drive_email = ?, move_status = NULL, move = NULL WHERE id = ?",
                     (drive_sub, drive_email.strip().lower(), band_id))


HANDED_OVER = {"jobs": JOB_FIELDS | {"filename"}, "sections": SECTION_FIELDS, "concerts": CONCERT_FIELDS}
HANDED_OVER_JSON = {"jobs": JSON_FIELDS, "sections": SECTION_JSON, "concerts": CONCERT_JSON}


def _handed_over(table, auth0_sub, band_id, fields):
    return {"auth0_sub": auth0_sub, "band_id": band_id, **_to_store(fields, HANDED_OVER[table], HANDED_OVER_JSON[table])}


#store a job, section or concert under another person, in a band they have, changing any of its fields too
def hand_over(table, id, auth0_sub, band_id, **fields):
    values = _handed_over(table, auth0_sub, band_id, fields)
    with closing(_connect()) as conn, conn:
        conn.execute(f"UPDATE {table} SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", (*values.values(), id))


#forget a band and who was in it. Its members leave the app if only this band let them in
def delete_band(band_id):
    for member in list_band_members(band_id):
        delete_band_member(band_id, member["user_id"])
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM bands WHERE id = ?", (band_id,))


#whether anything is stored that was saved in this person's Drive
def has_records(auth0_sub):
    with closing(_connect()) as conn:
        return any(conn.execute(f"SELECT 1 FROM {table} WHERE auth0_sub = ? LIMIT 1", (auth0_sub,)).fetchone()
                   for table in ("jobs", "sections", "concerts"))


def get_band_member(band_id, user_id):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM band_members WHERE band_id = ? AND user_id = ?", (band_id, user_id)).fetchone()
        return _from_store(row, MEMBER_JSON)


def list_band_members(band_id):
    with closing(_connect()) as conn:
        rows = conn.execute("SELECT * FROM band_members WHERE band_id = ? ORDER BY email", (band_id,))
        return [_from_store(r, MEMBER_JSON) for r in rows]


def set_ticked_parts(band_id, user_id, parts):
    with closing(_connect()) as conn, conn:
        conn.execute("UPDATE band_members SET ticked = ? WHERE band_id = ? AND user_id = ?",
                     (json.dumps(parts), band_id, user_id))


#add people to a band, or change the name, role and plays of those in it: [{"email", "name", "role", "plays"}]. Anyone new to the
#app gets in with MEMBER_ROLE; what others may do outside the band stays as it is
def save_band_members(band_id, people, added_by):
    with closing(_connect()) as conn, conn:
        for p in people:
            conn.execute(_INSERT_USER + " ON CONFLICT(id) DO NOTHING", _new_user(p["email"], MEMBER_ROLE, added_by))
            _insert_row(conn, "band_members", _new_member(band_id, p["email"], p["name"], p["role"], added_by, p["plays"]),
                        "ON CONFLICT(band_id, user_id) DO UPDATE SET name = excluded.name, role = excluded.role, "
                        "plays = excluded.plays")


#take someone out of a band, and out of the app if only a band let them in and this was their last
def delete_band_member(band_id, user_id):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM band_members WHERE band_id = ? AND user_id = ?", (band_id, user_id))
        conn.execute("DELETE FROM users WHERE id = ? AND role = ? AND NOT EXISTS "
                     "(SELECT 1 FROM band_members WHERE user_id = ?)", (user_id, MEMBER_ROLE, user_id))


BAND_FUNCTIONS = ("create_band", "get_band", "rename_band", "list_band_roles", "list_bands", "has_records",
                  "get_band_member", "list_band_members", "save_band_members", "set_ticked_parts",
                  "delete_band_member", "mark_band_deleted", "restore_band", "start_band_removal", "list_deleted_bands",
                  "delete_band", "update_band_move", "busy_band_moves", "finish_band_move", "hand_over")


# Which store: "sqlite" (the default; this file) or "firestore" (db_firestore.py, for the hosted app).
# With firestore, the public functions above are replaced by db_firestore's, so callers never change.
STORES = ("sqlite", "firestore")
PUBLIC_FUNCTIONS = ("get_google_account", "upsert_google_account", "set_root_folder_id", "delete_google_account",
                    "create_job", "get_job", "list_jobs", "update_job", "delete_job", "job_ids_with_status",
                    "jobs_older_than", "review_jobs_older_than", "fail_unfinished_jobs", "vision_pages_used", "reserve_vision_pages",
                    "release_vision_pages", "create_bug_report", "get_bug_report", "list_bug_reports",
                    "update_bug_report", "delete_bug_report", "set_up_access", "list_roles", "get_access", "get_user",
                    "list_users", "add_user", "set_user_role", "delete_user")
STORE = os.environ.get("BPM_STORE", "sqlite").strip().lower()
if STORE not in STORES:
    raise ValueError(f"BPM_STORE must be one of {', '.join(STORES)}, not {STORE!r}")
if STORE == "firestore":
    import db_firestore

    globals().update({name: getattr(db_firestore, name) for name in PUBLIC_FUNCTIONS + CONCERT_FUNCTIONS + BAND_FUNCTIONS})

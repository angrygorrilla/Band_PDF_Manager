"""Small SQLite store for server-side state (linked Google accounts and processing jobs)."""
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

-- one row per uploaded score; status goes queued -> processing -> uploading -> done (or error)
CREATE TABLE IF NOT EXISTS jobs (
    id              TEXT PRIMARY KEY,
    auth0_sub       TEXT NOT NULL,
    filename        TEXT NOT NULL,
    status          TEXT NOT NULL,
    drive_folder_id TEXT,
    parts_count     INTEGER,
    error           TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS jobs_by_user ON jobs (auth0_sub, created_at);
"""

JOB_STATUSES = ("queued", "processing", "uploading", "done", "error")
UNFINISHED_STATUSES = ("queued", "processing", "uploading")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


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


def create_job(auth0_sub, filename):
    job_id = uuid.uuid4().hex
    now = _now()
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT INTO jobs (id, auth0_sub, filename, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'queued', ?, ?)",
            (job_id, auth0_sub, filename, now, now),
        )
    return job_id


def get_job(job_id):
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row else None


def list_jobs(auth0_sub, limit=50):
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE auth0_sub = ? ORDER BY created_at DESC LIMIT ?",
            (auth0_sub, limit),
        ).fetchall()
        return [dict(r) for r in rows]


#change a job's status and any of drive_folder_id, parts_count, error
def update_job(job_id, status, **fields):
    if status not in JOB_STATUSES:
        raise ValueError(f"unknown job status {status!r}")
    allowed = {"drive_folder_id", "parts_count", "error"}
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"unknown job fields {sorted(unknown)}")
    sets = ", ".join(["status = ?", "updated_at = ?"] + [f"{k} = ?" for k in fields])
    with closing(_connect()) as conn, conn:
        conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?",
                     (status, _now(), *fields.values(), job_id))


#jobs left unfinished by a server stop will never be picked up again, so mark them failed
def fail_unfinished_jobs(message):
    placeholders = ", ".join("?" for _ in UNFINISHED_STATUSES)
    with closing(_connect()) as conn, conn:
        cur = conn.execute(
            f"UPDATE jobs SET status = 'error', error = ?, updated_at = ? WHERE status IN ({placeholders})",
            (message, _now(), *UNFINISHED_STATUSES),
        )
        return cur.rowcount

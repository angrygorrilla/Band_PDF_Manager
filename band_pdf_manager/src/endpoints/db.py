"""Small SQLite store for server-side state (linked Google accounts)."""
import os
import sqlite3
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
"""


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
            (auth0_sub, google_email, refresh_token_enc, root_folder_id, scopes,
             datetime.now(timezone.utc).isoformat()),
        )


def delete_google_account(auth0_sub):
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM google_accounts WHERE auth0_sub = ?", (auth0_sub,))

"""The same store as db.py, in Firestore (Native mode), for the hosted app: BPM_STORE=firestore.

db.py stays the one module the app imports; with BPM_STORE=firestore it hands its public functions to
the ones here. Documents mirror db.py's tables:
- google_accounts/<auth0_sub>
- jobs/<job id>: proposed_split and final_split are JSON text, as in SQLite (Firestore cannot hold the
  nested lists a split has)
- sections/<section id> and concerts/<concert id>: lists and records inside them are JSON text, as in SQLite.
  Their queries filter on one field and sort here, so they need no composite index
- vision_usage/<"2026-12">
- bug_reports/<report id>: actions is JSON text, as in SQLite
- users/<db.user_id(email)>, and roles/<name>, which holds its permissions as a list instead of a second table

Times are ISO-8601 text in UTC, as in SQLite, so they sort the same way. The queries need two composite
indexes (firestore.indexes.json): jobs by auth0_sub + created_at, and jobs by status + updated_at. Bug reports
are only sorted by created_at, which Firestore indexes by itself.

The project comes from BPM_GCP_PROJECT (or the credentials). With FIRESTORE_EMULATOR_HOST set, the
client talks to the local emulator instead (tools/test_with_firestore.py).
"""
import os
import uuid

from google.cloud import firestore
from google.cloud.firestore_v1.base_query import FieldFilter

import db

ACCOUNTS, JOBS, VISION, REPORTS = "google_accounts", "jobs", "vision_usage", "bug_reports"
USERS, ROLES = "users", "roles"
_client = None


def client():
    global _client
    if _client is None:
        _client = firestore.Client(project=os.environ.get("BPM_GCP_PROJECT") or None)
    return _client


def _col(name):
    return client().collection(name)


def _ids(query):
    return [snap.id for snap in query.select([]).stream()]


# Google accounts

def get_google_account(auth0_sub):
    snap = _col(ACCOUNTS).document(auth0_sub).get()
    return {"auth0_sub": auth0_sub, **snap.to_dict()} if snap.exists else None


def upsert_google_account(auth0_sub, google_email, refresh_token_enc, root_folder_id, scopes):
    _col(ACCOUNTS).document(auth0_sub).set({
        "google_email": google_email, "refresh_token_enc": refresh_token_enc, "root_folder_id": root_folder_id,
        "scopes": scopes, "connected_at": db._now(),
    })


def set_root_folder_id(auth0_sub, root_folder_id):
    from google.api_core.exceptions import NotFound
    try:
        _col(ACCOUNTS).document(auth0_sub).update({"root_folder_id": root_folder_id})
    except NotFound:
        pass


def delete_google_account(auth0_sub):
    _col(ACCOUNTS).document(auth0_sub).delete()


# Jobs

def create_job(auth0_sub, filename, status="queued"):
    if status not in ("queued", "awaiting_file"):
        raise ValueError(f"a job cannot start as {status!r}")
    job_id = uuid.uuid4().hex
    now = db._now()
    _col(JOBS).document(job_id).set({
        "auth0_sub": auth0_sub, "filename": filename, "status": status, "created_at": now, "updated_at": now,
        **{field: None for field in sorted(db.JOB_FIELDS)},
    })
    return job_id


def _job(snap):
    return db._job({"id": snap.id, **snap.to_dict()}) if snap.exists else None


def get_job(job_id):
    return _job(_col(JOBS).document(job_id).get())


def list_jobs(auth0_sub, limit=50):
    query = (_col(JOBS).where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
             .order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit))
    return [_job(snap) for snap in query.stream()]


def update_job(job_id, status, from_status=None, **fields):
    """As db.update_job: with from_status, a transaction changes the job only if it is still in that status."""
    if status not in db.JOB_STATUSES:
        raise ValueError(f"unknown job status {status!r}")
    data = {"status": status, "updated_at": db._now(), **db._job_values(fields)}
    ref = _col(JOBS).document(job_id)

    @firestore.transactional
    def change(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists or (from_status is not None and snap.get("status") != from_status):
            return False
        transaction.update(ref, data)
        return True

    return change(client().transaction())


def job_ids_with_status(*statuses):
    return set(_ids(_col(JOBS).where(filter=FieldFilter("status", "in", list(statuses)))))


def jobs_older_than(status, cutoff):
    return _ids(_col(JOBS).where(filter=FieldFilter("status", "==", status))
                .where(filter=FieldFilter("updated_at", "<", cutoff)))


def review_jobs_older_than(cutoff):
    return jobs_older_than("review", cutoff)


def fail_unfinished_jobs(message):
    failed = 0
    for job_id in _ids(_col(JOBS).where(filter=FieldFilter("status", "in", list(db.UNFINISHED_STATUSES)))):
        ref = _col(JOBS).document(job_id)

        @firestore.transactional
        def fail(transaction):
            snap = ref.get(transaction=transaction)
            if not snap.exists or snap.get("status") not in db.UNFINISHED_STATUSES:
                return False
            transaction.update(ref, {"status": "error", "error": message, "updated_at": db._now()})
            return True

        failed += fail(client().transaction())
    return failed


# Sections and concerts

def _section(snap):
    # players came after the first sections were made
    return db._from_store({"id": snap.id, "players": "{}", **snap.to_dict()}, db.SECTION_JSON) if snap.exists else None


def create_section(auth0_sub, name, instruments, emails, players=None):
    section_id = uuid.uuid4().hex
    _col("sections").document(section_id).create(
        db._new_section(auth0_sub, name, instruments, emails, players))
    return section_id


def get_section(section_id):
    return _section(_col("sections").document(section_id).get())


def list_sections(auth0_sub):
    query = _col("sections").where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
    return db._by_name([_section(snap) for snap in query.stream()])


def update_section(section_id, **fields):
    from google.api_core.exceptions import NotFound
    values = {**db._to_store(fields, db.SECTION_FIELDS, db.SECTION_JSON), "updated_at": db._now()}
    try:
        _col("sections").document(section_id).update(values)
    except NotFound:
        pass


def delete_section(section_id):
    _col("sections").document(section_id).delete()


def _concert(snap):
    return db._from_store({"id": snap.id, **snap.to_dict()}, db.CONCERT_JSON) if snap.exists else None


def create_concert(auth0_sub, name, concert_id=None, **fields):
    concert_id = concert_id or uuid.uuid4().hex
    # create(), not set(): it fails rather than replacing a concert that exists
    _col("concerts").document(concert_id).create(db._new_concert(auth0_sub, name, fields))
    return concert_id


def get_concert(concert_id):
    return _concert(_col("concerts").document(concert_id).get())


def list_concerts(auth0_sub):
    query = _col("concerts").where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
    return sorted((_concert(snap) for snap in query.stream()), key=lambda c: c["created_at"], reverse=True)


def _if_concert_in(concert_id, from_statuses, change):
    """Run change(transaction, ref) if the concert's status is one of from_statuses; returns whether it was."""
    ref = _col("concerts").document(concert_id)

    @firestore.transactional
    def attempt(transaction):
        snap = ref.get(transaction=transaction)
        if not snap.exists or snap.get("status") not in from_statuses:
            return False
        change(transaction, ref)
        return True

    return attempt(client().transaction())


def update_concert(concert_id, from_statuses, **fields):
    values = {**db._to_store(fields, db.CONCERT_FIELDS, db.CONCERT_JSON), "updated_at": db._now()}
    return _if_concert_in(concert_id, from_statuses, lambda transaction, ref: transaction.update(ref, values))


def delete_concert(concert_id, from_statuses):
    return _if_concert_in(concert_id, from_statuses, lambda transaction, ref: transaction.delete(ref))


def busy_concerts():
    query = _col("concerts").where(filter=FieldFilter("status", "in", list(db.BUSY_CONCERT)))
    return [(snap.id, snap.get("updated_at")) for snap in query.stream()]


# Vision pages each month

def vision_pages_used(month):
    snap = _col(VISION).document(month).get()
    return snap.get("pages") if snap.exists else 0


def reserve_vision_pages(month, pages, limit):
    ref = _col(VISION).document(month)

    @firestore.transactional
    def reserve(transaction):
        snap = ref.get(transaction=transaction)
        total = (snap.get("pages") if snap.exists else 0) + pages
        if total > limit:
            return None
        transaction.set(ref, {"pages": total})
        return total

    return reserve(client().transaction())


def release_vision_pages(month, pages):
    ref = _col(VISION).document(month)

    @firestore.transactional
    def release(transaction):
        snap = ref.get(transaction=transaction)
        if snap.exists:
            transaction.update(ref, {"pages": max(0, snap.get("pages") - pages)})

    release(client().transaction())


# Bug reports

def create_bug_report(report_id, **fields):
    _col(REPORTS).document(report_id).set(db._new_report(fields))


def _report(snap):
    return db._report({"id": snap.id, **snap.to_dict()}) if snap.exists else None


def get_bug_report(report_id):
    return _report(_col(REPORTS).document(report_id).get())


def list_bug_reports(limit=500):
    query = _col(REPORTS).order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit)
    return [_report(snap) for snap in query.stream()]


def update_bug_report(report_id, **changes):
    from google.api_core.exceptions import NotFound
    try:
        _col(REPORTS).document(report_id).update(db._report_changes(changes))
        return True
    except NotFound:
        return False


def delete_bug_report(report_id):
    _col(REPORTS).document(report_id).delete()


# Who may use the app

def _user(snap):
    return {"id": snap.id, **snap.to_dict()} if snap.exists else None


def _user_values(email, role, added_by):
    return {k: v for k, v in db._new_user(email, role, added_by).items() if k != "id"}


def set_up_access(admin_emails, user_emails):
    have = set(_ids(_col(ROLES)))
    admins = _col(USERS).where(filter=FieldFilter("role", "==", db.ADMIN_ROLE))
    no_admin = not _ids(admins.limit(1))
    nobody = no_admin and not _ids(_col(USERS).limit(1))
    people = {}
    if nobody:
        people.update({email: db.USER_ROLE for email in user_emails})
    if no_admin:
        people.update({email: db.ADMIN_ROLE for email in admin_emails})
    # all at once, so a failure part way can't leave some people out for good
    batch = client().batch()
    for name, (description, permissions) in db.DEFAULT_ROLES.items():
        if name not in have:
            batch.set(_col(ROLES).document(name), {"description": description, "permissions": sorted(permissions)})
    for email, role in people.items():
        batch.set(_col(USERS).document(db.user_id(email)), _user_values(email, role, None))
    batch.commit()


def list_roles():
    return sorted(({"name": snap.id, **snap.to_dict()} for snap in _col(ROLES).stream()), key=lambda r: r["name"])


def get_access(id):
    user = get_user(id)
    if user is None:
        return None
    role = _col(ROLES).document(user["role"]).get()
    return {"role": user["role"], "permissions": role.get("permissions") if role.exists else []}


def get_user(id):
    return _user(_col(USERS).document(id).get())


def list_users():
    return sorted((_user(snap) for snap in _col(USERS).stream()), key=lambda u: u["email"])


def add_user(email, role, added_by):
    from google.api_core.exceptions import AlreadyExists
    values = _user_values(email, role, added_by)
    try:
        _col(USERS).document(db.user_id(email)).create(values)
    except AlreadyExists:
        return None
    return {"id": db.user_id(email), **values}


def set_user_role(id, role):
    from google.api_core.exceptions import NotFound
    try:
        _col(USERS).document(id).update({"role": role})
        return True
    except NotFound:
        return False


def delete_user(id):
    _col(USERS).document(id).delete()


def clear_emulator():
    """Delete every document; only allowed against the emulator (used by the tests)."""
    import requests

    host = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not host:
        raise RuntimeError("clear_emulator() only works with FIRESTORE_EMULATOR_HOST set")
    project = client().project
    requests.delete(f"http://{host}/emulator/v1/projects/{project}/databases/(default)/documents",
                    timeout=10).raise_for_status()

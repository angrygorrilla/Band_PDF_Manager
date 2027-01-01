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
- bands/<band id> (move is a map), band_roles/<name>, and band_members/<band id>_<user id>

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
BANDS, MEMBERS, BAND_ROLES = "bands", "band_members", "band_roles"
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

def create_job(auth0_sub, filename, status="queued", band_id=None):
    if status not in ("queued", "awaiting_file"):
        raise ValueError(f"a job cannot start as {status!r}")
    job_id = uuid.uuid4().hex
    now = db._now()
    _col(JOBS).document(job_id).set({
        "auth0_sub": auth0_sub, "filename": filename, "status": status, "created_at": now, "updated_at": now,
        **{field: None for field in sorted(db.JOB_FIELDS)}, "band_id": band_id,
    })
    return job_id


def _job(snap):
    return db._job({"id": snap.id, **snap.to_dict()}) if snap.exists else None


def get_job(job_id):
    return _job(_col(JOBS).document(job_id).get())


#the band is checked here, not in the query: records from before there were bands don't name theirs (db.band_of)
def list_jobs(auth0_sub, limit=50, band_id=None):
    query = (_col(JOBS).where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
             .order_by("created_at", direction=firestore.Query.DESCENDING).limit(limit))
    jobs, page = [], list(query.stream())
    while page:
        jobs += [job for job in map(_job, page) if band_id is None or db.band_of(job) == band_id]
        if len(jobs) >= limit or len(page) < limit:
            break
        page = list(query.start_after(page[-1]).stream())
    return jobs[:limit]


def _of_band(records, band_id):
    return [r for r in records if band_id is None or db.band_of(r) == band_id]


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


def delete_job(job_id):
    _col(JOBS).document(job_id).delete()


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


def create_section(auth0_sub, name, instruments, emails, players=None, band_id=None):
    section_id = uuid.uuid4().hex
    _col("sections").document(section_id).create(
        db._new_section(auth0_sub, name, instruments, emails, players, band_id))
    return section_id


def get_section(section_id):
    return _section(_col("sections").document(section_id).get())


def list_sections(auth0_sub, band_id=None):
    query = _col("sections").where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
    return db._by_name(_of_band(map(_section, query.stream()), band_id))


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


def create_concert(auth0_sub, name, concert_id=None, band_id=None, **fields):
    concert_id = concert_id or uuid.uuid4().hex
    # create(), not set(): it fails rather than replacing a concert that exists
    _col("concerts").document(concert_id).create(db._new_concert(auth0_sub, name, fields, band_id))
    return concert_id


def get_concert(concert_id):
    return _concert(_col("concerts").document(concert_id).get())


def list_concerts(auth0_sub, band_id=None):
    query = _col("concerts").where(filter=FieldFilter("auth0_sub", "==", auth0_sub))
    return sorted(_of_band(map(_concert, query.stream()), band_id), key=lambda c: c["created_at"], reverse=True)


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
    for collection, defaults in ((ROLES, db.DEFAULT_ROLES), (BAND_ROLES, db.DEFAULT_BAND_ROLES)):
        have = set(_ids(_col(collection)))
        for name, (description, permissions) in defaults.items():
            if name not in have:
                batch.set(_col(collection).document(name),
                          {"description": description, "permissions": sorted(permissions)})
    for email, role in people.items():
        batch.set(_col(USERS).document(db.user_id(email)), _user_values(email, role, None))
    batch.commit()


def _list_roles(collection):
    return sorted(({"name": snap.id, **snap.to_dict()} for snap in _col(collection).stream()), key=lambda r: r["name"])


def list_roles():
    return _list_roles(ROLES)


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
    for band in _bands_of(id):
        if db.user_id(band["drive_email"]) != id:
            _member_ref(band["id"], id).delete()


# Bands and who is in them

def _member_ref(band_id, user_id):
    return _col(MEMBERS).document(f"{band_id}_{user_id}")


def create_band(name, drive_sub, drive_email):
    from google.api_core.exceptions import AlreadyExists
    for band_id in (db.first_band_id(drive_sub), uuid.uuid4().hex):
        member = db._new_member(band_id, drive_email, "", db.BAND_ADMIN, drive_email)
        batch = client().batch()
        batch.create(_col(BANDS).document(band_id), db._new_band(name, drive_sub, drive_email))
        batch.set(_member_ref(band_id, member["user_id"]), member)
        try:
            batch.commit()
            return band_id
        except AlreadyExists:
            continue


def _band(snap):
    # deleting and moving came after the first bands were made
    later = {"deleted_at": None, "removal_started_at": None, "move_status": None, "move": None}
    return {"id": snap.id, **later, **snap.to_dict()} if snap.exists else None


def get_band(band_id):
    return _band(_col(BANDS).document(band_id).get())


def rename_band(band_id, name):
    _col(BANDS).document(band_id).update({"name": name})


def list_band_roles():
    return _list_roles(BAND_ROLES)


def _bands_of(user_id):
    members = _col(MEMBERS).where(filter=FieldFilter("user_id", "==", user_id))
    roles = {snap.get("band_id"): snap.get("role") for snap in members.stream()}
    bands = client().get_all([_col(BANDS).document(band_id) for band_id in roles]) if roles else []
    return db._by_name([{**_band(snap), "role": roles[snap.id]} for snap in bands if snap.exists])


def list_bands(user_id):
    return [b for b in _bands_of(user_id) if not b["deleted_at"]]


def _if_band(band_id, condition, changes):
    """Change a band if condition(band) holds, in a transaction; returns whether it did."""
    ref = _col(BANDS).document(band_id)

    @firestore.transactional
    def attempt(transaction):
        band = _band(ref.get(transaction=transaction))
        if band is None or not condition(band):
            return False
        transaction.update(ref, changes(band))
        return True

    return attempt(client().transaction())


def mark_band_deleted(band_id):
    return _if_band(band_id, lambda b: not b["deleted_at"], lambda b: {"deleted_at": db._now()})


def restore_band(band_id):
    return _if_band(band_id, lambda b: b["deleted_at"] and not b["removal_started_at"], lambda b: {"deleted_at": None})


def start_band_removal(band_id, cutoff):
    return _if_band(band_id, lambda b: b["deleted_at"] and b["deleted_at"] < cutoff,
                    lambda b: {"removal_started_at": b["removal_started_at"] or db._now()})


def list_deleted_bands(drive_sub=None):
    query = _col(BANDS).where(filter=FieldFilter("deleted_at", ">", ""))  # not those with null, or without it
    return db._by_name([b for b in map(_band, query.stream()) if drive_sub in (None, b["drive_sub"])])


def update_band_move(band_id, from_statuses, status, move):
    return _if_band(band_id, lambda b: b["move_status"] in from_statuses,
                    lambda b: {"move_status": status, "move": move and {**move, "updated_at": db._now()}})


def busy_band_moves():
    return [_band(snap) for snap in
            _col(BANDS).where(filter=FieldFilter("move_status", "in", list(db.BUSY_MOVE))).stream()]


def finish_band_move(band_id, drive_sub, drive_email):
    _col(BANDS).document(band_id).update({"drive_sub": drive_sub, "drive_email": drive_email.strip().lower(),
                                          "move_status": None, "move": None})


def hand_over(table, id, auth0_sub, band_id, **fields):
    _col(table).document(id).update(db._handed_over(table, auth0_sub, band_id, fields))


def delete_band(band_id):
    for member in list_band_members(band_id):
        delete_band_member(band_id, member["user_id"])
    _col(BANDS).document(band_id).delete()


def has_records(auth0_sub):
    return any(_ids(_col(name).where(filter=FieldFilter("auth0_sub", "==", auth0_sub)).limit(1))
               for name in (JOBS, "sections", "concerts"))


def _member(snap):
    return {"plays": [], "ticked": [], **snap.to_dict()} if snap.exists else None


def get_band_member(band_id, user_id):
    return _member(_member_ref(band_id, user_id).get())


def set_ticked_parts(band_id, user_id, parts):
    _member_ref(band_id, user_id).update({"ticked": parts})


def list_band_members(band_id):
    query = _col(MEMBERS).where(filter=FieldFilter("band_id", "==", band_id))
    return sorted(map(_member, query.stream()), key=lambda m: m["email"])


def save_band_members(band_id, people, added_by):
    @firestore.transactional
    def save(transaction, some):
        refs = [ref for p in some for ref in (_col(USERS).document(db.user_id(p["email"])),
                                              _member_ref(band_id, db.user_id(p["email"])))]
        there = {snap.reference.path for snap in transaction.get_all(refs) if snap.exists}
        for p, user, member in zip(some, refs[::2], refs[1::2]):
            if user.path not in there:
                transaction.set(user, _user_values(p["email"], db.MEMBER_ROLE, added_by))
            if member.path in there:
                transaction.update(member, {"name": p["name"], "role": p["role"], "plays": p["plays"]})
            else:
                transaction.set(member, db._new_member(band_id, p["email"], p["name"], p["role"], added_by, p["plays"]))

    # a transaction holds up to 500 writes. Saving the same people again is safe, if one of several fails
    for start in range(0, len(people), 200):
        save(client().transaction(), people[start:start + 200])


def delete_band_member(band_id, user_id):
    _member_ref(band_id, user_id).delete()
    user = get_user(user_id)
    if user and user["role"] == db.MEMBER_ROLE and not _ids(
            _col(MEMBERS).where(filter=FieldFilter("user_id", "==", user_id)).limit(1)):
        _col(USERS).document(user_id).delete()


def clear_emulator():
    """Delete every document; only allowed against the emulator (used by the tests)."""
    import requests

    host = os.environ.get("FIRESTORE_EMULATOR_HOST")
    if not host:
        raise RuntimeError("clear_emulator() only works with FIRESTORE_EMULATOR_HOST set")
    project = client().project
    requests.delete(f"http://{host}/emulator/v1/projects/{project}/databases/(default)/documents",
                    timeout=10).raise_for_status()

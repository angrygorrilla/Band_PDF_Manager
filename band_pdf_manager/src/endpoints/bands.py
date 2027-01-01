"""Bands: who is in each one, and what they may do there.

A band's scores, sections and concerts are shared by its members. They are kept in one person's Google Drive: that
of whoever made the band. The app opens them for the others (pdf_endpoint.get_score_file), using that person's Drive
connection, so nobody else needs access to the Drive itself.

Members are people who use the app (the users table). Adding someone who doesn't yet lets them in, with only what
their bands allow (db.MEMBER_ROLE). auth.requires_band checks a member's role on every request.
"""
import logging
import uuid

from flask import Blueprint, g, jsonify, request

import band_csv
import band_move
import band_removal
import db
import my_parts
import google_auth
import splits
from auth import (MANAGE_MEMBERS, USE_APP, band_frozen, drive_is_yours, ensure_first_band, requires_auth, requires_band, requires_permission)
from concerts import EMAIL, canonical_instrument

log = logging.getLogger(__name__)
bands_bp = Blueprint("bands", __name__)

MAX_BANDS = 20  # that one person can make
MAX_MEMBERS = 500


def _error(code, description, status=400):
    return jsonify({"code": code, "description": description}), status


def _body():
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


def _band_json(band, permissions):
    return {"id": band["id"], "name": band["name"], "role": band["role"], "permissions": permissions[band["role"]],
            "drive": {"yours": band["drive_sub"] == g.auth0_sub, "email": band["drive_email"]}}


def _permissions():
    return {r["name"]: r["permissions"] for r in db.list_band_roles()}


#the caller's bands. Someone who may have their own gets a first one if they are in none, or if they have scores
#from before there were bands
@bands_bp.route("/bands", methods=["GET"])
@requires_auth
def list_bands():
    bands = db.list_bands(db.user_id(g.current_user))
    if USE_APP in g.permissions and not any(b["drive_sub"] == g.auth0_sub for b in bands) \
            and (not bands or db.has_records(g.auth0_sub)):
        ensure_first_band()
        bands = db.list_bands(db.user_id(g.current_user))
    permissions = _permissions()
    return jsonify([_band_json(b, permissions) for b in bands])


def _band_name():
    """(name, error)"""
    name = splits.clean_name(_body().get("name"))
    return (name, None) if name else (None, _error("no_name", "Give the band a name."))


#make a band, kept in the caller's Drive. Body: {name}
@bands_bp.route("/bands", methods=["POST"])
@requires_permission(USE_APP)
def create_band():
    name, error = _band_name()
    if error:
        return error
    ensure_first_band()  # so that scores from before there were bands don't end up in the new one
    me = db.user_id(g.current_user)
    bands = db.list_bands(me)
    if sum(b["drive_sub"] == g.auth0_sub for b in bands) >= MAX_BANDS:
        return _error("too_many_bands", f"You can have up to {MAX_BANDS} bands.", 409)
    band_id = db.create_band(name, g.auth0_sub, g.current_user)
    log.info("band %s made", band_id)
    return jsonify(_band_json({**db.get_band(band_id), "role": db.BAND_ADMIN}, _permissions())), 201


@bands_bp.route("/bands/<string:band_id>", methods=["PATCH"])
@requires_band(MANAGE_MEMBERS)
def rename_band(band_id):
    name, error = _band_name()
    if error:
        return error
    db.rename_band(band_id, name)
    return jsonify(_band_json({**g.band, "name": name, "role": g.band_role}, _permissions()))


#delete a band: nobody can open it any more, and its scores are removed a week later (band_removal.py). Only the
#person whose Drive they are in may, since it is their files that go
@bands_bp.route("/bands/<string:band_id>", methods=["DELETE"])
@requires_band(MANAGE_MEMBERS)
def delete_band(band_id):
    if not drive_is_yours():
        return _error("not_your_drive", f"Only {g.band['drive_email']} can delete this band, because its scores are in "
                                        "their Google Drive.", 403)
    if band_frozen(g.band):
        return _error("band_moving", f"This band is being moved to {g.band['move']['to_email']}'s Google Drive.", 409)
    db.mark_band_deleted(band_id)
    log.info("band %s deleted; its scores go in %d days", band_id, band_removal.KEPT_FOR.days)
    return jsonify(_deleted_json(db.get_band(band_id)))


def _deleted_json(band):
    return {"id": band["id"], "name": band["name"], "deleted_at": band["deleted_at"],
            "removed_after": band_removal.removed_after(band), "can_restore": not band["removal_started_at"]}


#the bands the caller has deleted whose scores are not gone yet
@bands_bp.route("/bands/deleted", methods=["GET"])
@requires_auth
def list_deleted():
    return jsonify([_deleted_json(b) for b in db.list_deleted_bands(g.auth0_sub)])


#bring a deleted band back, as it was
@bands_bp.route("/bands/<string:band_id>/restore", methods=["POST"])
@requires_auth
def restore_band(band_id):
    band = db.get_band(band_id)
    if band is None or band["drive_sub"] != g.auth0_sub or not band["deleted_at"]:
        return _error("not_found", "There is no deleted band to bring back.", 404)
    if not db.restore_band(band_id):
        return _error("too_late", "This band's scores are being removed already. Look for them in your Google Drive's "
                                  "trash.", 409)
    log.info("band %s brought back", band_id)
    return jsonify(_band_json({**db.get_band(band_id), "role": db.BAND_ADMIN}, _permissions()))


def _move_json(band):
    move = band["move"]
    mine = drive_is_yours()
    return {"band": _band_json({**band, "role": g.band_role}, _permissions()), "move": move and {
        "status": band["move_status"], "to": move["to_email"], "yours": move["to_sub"] == g.auth0_sub,
        "done": move.get("done"), "total": move.get("total"), "error": move.get("error"),
        "can_cancel": band["move_status"] == "error" and not move.get("switching")
        and (mine or move["to_sub"] == g.auth0_sub)}}


#how far moving the band to another Drive has got: move is null if it isn't being moved
@bands_bp.route("/bands/<string:band_id>/move", methods=["GET"])
@requires_band(MANAGE_MEMBERS)
def get_move(band_id):
    return jsonify(_move_json(g.band))


#copy the band's scores to the caller's own Drive in the background, and keep it there from then on (band_move.py).
#Doing this again after an error carries on
@bands_bp.route("/bands/<string:band_id>/move", methods=["POST"])
@requires_band(MANAGE_MEMBERS)
def start_move(band_id):
    band, move = g.band, g.band["move"]
    if drive_is_yours():
        return _error("already_yours", "This band is in your Google Drive already.", 409)
    if band["move_status"] in db.BUSY_MOVE or (move and move.get("switching") and move["to_sub"] != g.auth0_sub):
        return _error("band_moving", f"This band is being moved to {move['to_email']}'s Google Drive.", 409)
    yours, theirs = db.get_google_account(g.auth0_sub), db.get_google_account(g.owner)
    if yours is None:
        return _error("drive_not_connected", "Connect your own Google Drive first.", 409)
    if theirs is None:
        return _error("old_drive_not_connected", f"{band['drive_email']}'s Google Drive isn't connected, so the scores "
                                                 "can't be copied from it. Ask them to log in and connect it.", 409)
    if band_move.same_drive(yours, theirs):
        return _error("same_drive", f"You and {band['drive_email']} have connected the same Google Drive. Connect "
                                    "another one first.", 409)
    if reason := band_move.busy_reason(g.owner, band_id):
        return _error("busy", reason, 409)
    resume = move if move and move["to_sub"] == g.auth0_sub else {"id": uuid.uuid4().hex}
    started = {**resume, "to_sub": g.auth0_sub, "to_email": g.current_user, "done": None, "total": None, "error": None}
    if not db.update_band_move(band_id, (None, "error"), "queued", started):
        return _error("band_moving", "This band is being moved already.", 409)
    try:
        band_move.enqueue(band_id)
    except Exception:
        log.exception("could not queue moving band %s", band_id)
        db.update_band_move(band_id, ("queued",), "error", {**started, "error": "Could not start. Try again."})
        return _error("not_started", "Could not start. Try again.", 502)
    log.info("band %s: a move to another Drive was started", band_id)
    return jsonify(_move_json(db.get_band(band_id))), 202


#call off a move that failed: what was copied goes to the trash, and the band stays where it is
@bands_bp.route("/bands/<string:band_id>/move", methods=["DELETE"])
@requires_band(MANAGE_MEMBERS)
def cancel_move(band_id):
    move = g.band["move"]
    if not (move and _move_json(g.band)["move"]["can_cancel"]) or not db.update_band_move(band_id, ("error",), None, None):
        return _error("cannot_cancel", "This move can't be called off now.", 409)
    try:
        band_move.trash_copies(move)
    except Exception as e:
        google_auth.disconnect_if_revoked(e, move["to_sub"])
        log.exception("band %s: could not trash what had been copied", band_id)
    return jsonify(_move_json(db.get_band(band_id)))


def _fixed(email):
    """Why this person's role can't change and they can't be removed, or None. So a band always keeps an
    admin: the person whose Drive it uses."""
    if db.user_id(email) == db.user_id(g.band["drive_email"]):
        return f"The band's scores are in {g.band['drive_email']}'s Google Drive, so they stay its admin."
    if db.user_id(email) == db.user_id(g.current_user):
        return "You can't change your own role or remove yourself. Ask another admin of the band."
    return None


def _member_json(member):
    return {"id": member["user_id"], **{k: member[k] for k in ("email", "name", "role", "plays", "ticked", "added_by", "added_at")},
            "is_you": member["user_id"] == db.user_id(g.current_user), "fixed": _fixed(member["email"])}


@bands_bp.route("/bands/<string:band_id>/members", methods=["GET"])
@requires_band(MANAGE_MEMBERS)
def list_members(band_id):
    return jsonify({"members": [_member_json(m) for m in db.list_band_members(band_id)], "roles": db.list_band_roles()})


#who plays a concert section's instruments (?instrument=Trumpet&instrument=Cornet), for filling in the section. It
#only answers: the section form adds them, and nothing is saved or shared until an admin does that
@bands_bp.route("/bands/<string:band_id>/players", methods=["GET"])
@requires_band(MANAGE_MEMBERS)
def list_players(band_id):
    names = [splits.clean_name(i) for i in request.args.getlist("instrument")]
    instruments = list(dict.fromkeys(canonical_instrument(n) for n in names if n))
    members = db.list_band_members(band_id)
    found = [(m, my_parts.in_section(m["plays"], instruments)) for m in members]
    return jsonify({"players": [{"email": m["email"], "parts": parts} for m, parts in found if parts is not None],
                    "no_instrument": sum(m["role"] == db.BAND_MEMBER and not m["plays"] for m in members)})


def _unknown_role(role):
    names = [r["name"] for r in db.list_band_roles()]
    return None if role in names else _error("bad_role", f"The role must be one of {', '.join(names)}.")


def _person_name(value):
    return " ".join(value.split())[:band_csv.MAX_NAME] if isinstance(value, str) else ""


def _plays(value):
    """(what someone plays, error). value: a list of parts, or text like "Baritone/Euphonium"."""
    plays = my_parts.read_plays(value)
    if len(plays) > my_parts.MAX_PARTS:
        return None, _error("too_many_parts", f"One person can play up to {my_parts.MAX_PARTS} parts.")
    return plays, None


#add one person. Body: {email, name, role, plays}
@bands_bp.route("/bands/<string:band_id>/members", methods=["POST"])
@requires_band(MANAGE_MEMBERS)
def add_member(band_id):
    body = _body()
    email = body["email"].strip().lower() if isinstance(body.get("email"), str) else ""
    if len(email) > 254 or not EMAIL.fullmatch(email):
        return _error("bad_email", "Enter one email address, like name@example.com.")
    if error := _unknown_role(body.get("role")):
        return error
    members = db.list_band_members(band_id)
    if any(m["email"] == email for m in members):
        return _error("already_added", f"{email} is in this band already.", 409)
    if len(members) >= MAX_MEMBERS:
        return _error("too_many_members", f"A band can have up to {MAX_MEMBERS} people.", 409)
    plays, error = _plays(body.get("plays"))
    if error:
        return error
    db.save_band_members(band_id, [{"email": email, "name": _person_name(body.get("name")), "role": body["role"],
                                    "plays": plays}], g.current_user)
    member = db.get_band_member(band_id, db.user_id(email))
    log.info("band %s: %s added as %s", band_id, member["user_id"], member["role"])
    return jsonify(_member_json(member)), 201


def _not_a_member():
    return _error("not_found", "This person isn't in the band any more.", 404)


#change a member. Body: any of {name, role, plays}
@bands_bp.route("/bands/<string:band_id>/members/<string:id>", methods=["PATCH"])
@requires_band(MANAGE_MEMBERS)
def change_member(band_id, id):
    body, member = _body(), db.get_band_member(band_id, id)
    if member is None:
        return _not_a_member()
    role = body.get("role", member["role"])
    if error := _unknown_role(role):
        return error
    if role != member["role"] and _fixed(member["email"]):
        return _error("fixed_role", _fixed(member["email"]), 409)
    name = _person_name(body["name"]) if "name" in body else member["name"]
    plays, error = _plays(body["plays"]) if "plays" in body else (member["plays"], None)
    if error:
        return error
    changed = {"name": name, "role": role, "plays": plays}
    db.save_band_members(band_id, [{"email": member["email"], **changed}], g.current_user)
    return jsonify(_member_json({**member, **changed}))


@bands_bp.route("/bands/<string:band_id>/members/<string:id>", methods=["DELETE"])
@requires_band(MANAGE_MEMBERS)
def remove_member(band_id, id):
    member = db.get_band_member(band_id, id)
    if member is None:
        return _not_a_member()
    if _fixed(member["email"]):
        return _error("fixed_role", _fixed(member["email"]), 409)
    db.delete_band_member(band_id, id)
    log.info("band %s: %s removed", band_id, id)
    return jsonify({"deleted": True})


def _unknown_note(names):
    if not names:
        return None
    return f"The app doesn't know {' or '.join(f'“{n}”' for n in names)}, so they only get parts with exactly that name."


def _compare(rows, members):
    """What the band list would do to each row's person: "add", "change", "same", or "skip" with a note of why.
    Nothing the file leaves out is changed: a blank keeps what there is, and nobody is removed."""
    there = {m["email"]: m for m in members}
    result = []
    for row in rows:
        member = there.get(row["email"])
        answer = {"line": row["line"], "email": row["email"], "was": member and member["role"], "note": row["problem"],
                  "name": row["name"] or (member["name"] if member else ""),
                  "role": row["role"] or (member["role"] if member else db.BAND_MEMBER),
                  "plays": row["plays"] or (member["plays"] if member else []), "changes": []}
        unknown = [p for p in row["plays"] if not my_parts.known(p)]
        if row["problem"]:
            action = "skip"
        elif member is None:
            action = "add"
            answer["note"] = _unknown_note(unknown)
        else:
            answer["note"] = _unknown_note(unknown)
            if answer["role"] != member["role"] and _fixed(member["email"]):
                answer.update(role=member["role"], note=_fixed(member["email"]))
            answer["changes"] = [what for what in ("role", "name", "plays") if answer[what] != member[what]]
            action = "change" if answer["changes"] else "same"
        result.append({**answer, "action": action})
    return result


#a band list as a CSV file, in the form field "file". Answers with what it would do to each person, and does it only
#if the form also says save=yes. The file is read again then, so what is saved is what is true by that time
@bands_bp.route("/bands/<string:band_id>/members/csv", methods=["POST"])
@requires_band(MANAGE_MEMBERS)
def upload_members(band_id):
    file = request.files.get("file")
    if file is None:
        return _error("no_file", "Choose a CSV file.")
    data = file.read(band_csv.MAX_BYTES + 1)
    if len(data) > band_csv.MAX_BYTES:
        return _error("file_too_large", "This file is larger than 1 MB, which is too big for a band list.", 413)
    try:
        found = band_csv.read(data)
    except band_csv.BandListError as e:
        return _error("bad_csv", str(e))
    members = db.list_band_members(band_id)
    rows = _compare(found["rows"], members)
    total = len(members) + sum(r["action"] == "add" for r in rows)
    if total > MAX_MEMBERS:
        return _error("too_many_members", f"A band can have up to {MAX_MEMBERS} people. With this list it would have "
                                          f"{total}.", 409)
    save = request.form.get("save") == "yes"
    if save:
        changes = [r for r in rows if r["action"] in ("add", "change")]
        db.save_band_members(band_id, changes, g.current_user)
        log.info("band %s: %d people added or changed from a list", band_id, len(changes))
    return jsonify({"rows": rows, "ignored": found["ignored"], "saved": save})

"""The people who may use the app, and their roles: what the admins' Users page reads and changes.

A person is added by the email address of their Google account, and gets in the next time they log in with it.
Changes count from the person's next request, because auth.py reads the role each time.
"""
import logging

from flask import Blueprint, g, jsonify, request

import db
from auth import MANAGE_USERS, requires_auth, requires_permission
from concerts import EMAIL

log = logging.getLogger(__name__)
users_bp = Blueprint("users", __name__)


def _error(code, description, status=400):
    return jsonify({"code": code, "description": description}), status


def user_json(user):
    return {**user, "is_you": user["id"] == db.user_id(g.current_user)}


def _unknown_role(role):
    """The error for a role that isn't in the table, or None."""
    names = [r["name"] for r in db.list_roles()]
    return None if role in names else _error("bad_role", f"The role must be one of {', '.join(names)}.")


def _other_user(id):
    """(user, error). Admins can't change themselves, so there is always one left to let the others in."""
    user = db.get_user(id)
    if user is None:
        return None, _error("not_found", "This person has been removed already.", 404)
    if user["id"] == db.user_id(g.current_user):
        return None, _error("own_account", "You can't change or remove your own account. Ask another admin.", 409)
    return user, None


#what the page needs to know about the caller
@users_bp.route("/me", methods=["GET"])
@requires_auth
def me():
    return jsonify({"email": g.current_user, "role": g.role, "permissions": g.permissions})


@users_bp.route("/users", methods=["GET"])
@requires_permission(MANAGE_USERS)
def list_users():
    return jsonify({"users": [user_json(u) for u in db.list_users()], "roles": db.list_roles()})


#let someone in. Body: {email, role}
@users_bp.route("/users", methods=["POST"])
@requires_permission(MANAGE_USERS)
def add_user():
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    email = body.get("email")
    email = email.strip().lower() if isinstance(email, str) else ""
    if len(email) > 254 or not EMAIL.fullmatch(email):
        return _error("bad_email", "Enter one email address, like name@example.com.")
    if error := _unknown_role(body.get("role")):
        return error
    user = db.add_user(email, body["role"], g.current_user)
    if user is None:
        return _error("already_added", f"{email} has been added already.", 409)
    log.info("user %s added as %s", user["id"], user["role"])
    return jsonify(user_json(user)), 201


#change someone's role. Body: {role}
@users_bp.route("/users/<string:id>", methods=["PATCH"])
@requires_permission(MANAGE_USERS)
def change_role(id):
    body = request.get_json(silent=True)
    role = body.get("role") if isinstance(body, dict) else None
    if error := _unknown_role(role):
        return error
    user, error = _other_user(id)
    if error:
        return error
    if not db.set_user_role(id, role):
        return _error("not_found", "This person has been removed already.", 404)
    log.info("user %s is now %s", id, role)
    return jsonify(user_json({**user, "role": role}))


#stop someone using the app, and take them out of other people's bands. Their own bands, scores and Drive connection
#are kept, for if they are added again
@users_bp.route("/users/<string:id>", methods=["DELETE"])
@requires_permission(MANAGE_USERS)
def remove_user(id):
    _, error = _other_user(id)
    if error:
        return error
    db.delete_user(id)
    log.info("user %s removed", id)
    return jsonify({"deleted": True})

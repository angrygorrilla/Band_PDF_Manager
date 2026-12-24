"""Bug reports: any logged-in user can send one, and the admins (BPM_ADMIN_EMAILS) triage them.

A report holds what the user wrote, when, the buttons they pressed before it, which screen they were on and,
if they left it in, a screenshot. It lands in the bug_reports table as "new".
"""
import io
import json
import logging
import uuid
from datetime import datetime, timezone

from flask import Blueprint, g, jsonify, request, send_file

import db
import report_files
from auth import is_admin, requires_admin, requires_auth

log = logging.getLogger(__name__)
reports_bp = Blueprint("reports", __name__)

MAX_ABOUT = 4000
MAX_NOTES = 4000
MAX_ACTIONS = 50
MAX_LABEL = 200  # an action's label, and the other short texts
MAX_SCREENSHOT_MB = 5
MAX_SCREENSHOT_BYTES = MAX_SCREENSHOT_MB * 1024 * 1024
IMAGE_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"))


def _error(code, description, status=400):
    return jsonify({"code": code, "description": description}), status


def _short(value):
    """Text from the browser, cut to MAX_LABEL; None if it is empty or not text."""
    return value.strip()[:MAX_LABEL] or None if isinstance(value, str) else None


def _time(value):
    """A time the browser sent, as ISO-8601 in UTC; None if it isn't one."""
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(timezone.utc).isoformat() if parsed.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def _actions(value):
    """The last MAX_ACTIONS buttons pressed, oldest first, without anything that isn't one."""
    found = []
    for action in value if isinstance(value, list) else []:
        if isinstance(action, dict) and _time(action.get("at")) and _short(action.get("label")):
            found.append({"at": _time(action["at"]), "label": _short(action["label"])})
    return found[-MAX_ACTIONS:]


def report_json(report):
    return {**{k: v for k, v in report.items() if k not in ("auth0_sub", "screenshot_type")},
            "has_screenshot": report["screenshot_type"] is not None}


def not_found():
    return _error("not_found", "Report not found", 404)


#what the page needs to know about the caller
@reports_bp.route("/me", methods=["GET"])
@requires_auth
def me():
    return jsonify({"email": g.current_user, "admin": is_admin(g.current_user)})


#send a report. Multipart: "report" is JSON {about, reported_at, actions: [{at, label}], screen, job_id,
#window_size}, and "screenshot" is a PNG or JPEG, or left out
@reports_bp.route("/reports", methods=["POST"])
@requires_auth
def create_report():
    try:
        body = json.loads(request.form.get("report") or "")
    except ValueError:
        body = None
    if not isinstance(body, dict):
        return _error("bad_report", "Request must include a 'report' field holding JSON")
    about = body.get("about")
    if not isinstance(about, str) or not about.strip():
        return _error("no_about", "Say what went wrong.")
    if len(about.strip()) > MAX_ABOUT:
        return _error("about_too_long", f"Keep it under {MAX_ABOUT} characters.")

    screenshot, screenshot_type = None, None
    upload = request.files.get("screenshot")
    if upload is not None:
        screenshot = upload.stream.read(MAX_SCREENSHOT_BYTES + 1)
        if len(screenshot) > MAX_SCREENSHOT_BYTES:
            return _error("screenshot_too_large", f"The picture is larger than {MAX_SCREENSHOT_MB} MB.", 413)
        # what the file is, not what the browser says it is: it is served back to an admin
        screenshot_type = next((kind for head, kind in IMAGE_TYPES if screenshot.startswith(head)), None)
        if screenshot_type is None:
            return _error("bad_screenshot", "The picture must be a PNG or JPEG.")

    report_id = uuid.uuid4().hex
    if screenshot_type:
        try:
            report_files.save(report_id, screenshot, screenshot_type)
        except Exception:
            # what the user wrote matters more than the picture
            log.exception("could not keep the screenshot of report %s", report_id)
            screenshot_type = None
    db.create_bug_report(
        report_id, auth0_sub=g.auth0_sub, email=g.current_user, about=about.strip(),
        reported_at=_time(body.get("reported_at")) or datetime.now(timezone.utc).isoformat(),
        actions=_actions(body.get("actions")), screen=_short(body.get("screen")), job_id=_short(body.get("job_id")),
        browser=_short(request.headers.get("User-Agent")), window_size=_short(body.get("window_size")),
        screenshot_type=screenshot_type)
    log.info("bug report %s received", report_id)
    return jsonify({"id": report_id, "has_screenshot": screenshot_type is not None}), 201


@reports_bp.route("/reports", methods=["GET"])
@requires_admin
def list_reports():
    return jsonify([report_json(r) for r in db.list_bug_reports()])


@reports_bp.route("/reports/<string:report_id>/screenshot", methods=["GET"])
@requires_admin
def get_screenshot(report_id):
    report = db.get_bug_report(report_id)
    if report is None:
        return not_found()
    image = report_files.read(report_id) if report["screenshot_type"] else None
    if image is None:
        return _error("not_found", "This report has no screenshot", 404)
    response = send_file(io.BytesIO(image), mimetype=report["screenshot_type"])
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "private, no-store"
    return response


#triage: change a report's status, priority (or null) or notes. Body: any of the three
@reports_bp.route("/reports/<string:report_id>", methods=["PATCH"])
@requires_admin
def triage_report(report_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not body or set(body) - db.REPORT_TRIAGE_FIELDS:
        return _error("bad_triage", "Send a status, a priority or notes")
    if "status" in body and body["status"] not in db.REPORT_STATUSES:
        return _error("bad_triage", f"The status must be one of {', '.join(db.REPORT_STATUSES)}")
    if "priority" in body and body["priority"] not in (None, *db.REPORT_PRIORITIES):
        return _error("bad_triage", f"The priority must be null or one of {', '.join(db.REPORT_PRIORITIES)}")
    if "notes" in body and (not isinstance(body["notes"], str) or len(body["notes"]) > MAX_NOTES):
        return _error("bad_triage", f"Notes must be text of at most {MAX_NOTES} characters")
    if not db.update_bug_report(report_id, **body):
        return not_found()
    return jsonify(report_json(db.get_bug_report(report_id)))


#delete a report and its screenshot (spam, or a user asking for their data to go)
@reports_bp.route("/reports/<string:report_id>", methods=["DELETE"])
@requires_admin
def delete_report(report_id):
    if db.get_bug_report(report_id) is None:
        return not_found()
    report_files.delete(report_id)  # first: if this fails, the report is still there to try again
    db.delete_bug_report(report_id)
    return jsonify({"deleted": True})

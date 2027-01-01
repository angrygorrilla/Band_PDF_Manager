"""Errors the site hits in someone's browser, sent here to be logged (src/errorReports.js), so that problems the API
never sees show up too.

Only people who are logged in can send them: an open route would let anyone fill the logs. So errors before logging
in are not seen here. What is sent can't be trusted, and an error's text can hold anything, so it is cut short,
cleaned and logged without who sent it. Nothing is stored.
"""
import logging
import re
import threading
import time
import unicodedata

from flask import Blueprint, g, jsonify, request

import telemetry
from auth import requires_auth

log = logging.getLogger(__name__)
client_errors_bp = Blueprint("client_errors", __name__)

MAX_BYTES = 8 * 1024
MAX_MESSAGE = 300
MAX_PER_HOUR = 30  # from one person. Each server process counts for itself
KINDS = ("error", "api", "upload")  # uncaught in the page; a call to the API; sending a score to storage
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")

_URL = re.compile(r"\b(?:https?|blob|file|data):\S+", re.IGNORECASE)
_EMAIL = re.compile(r"[^\s@<>\"'(),:;]+@[^\s@<>\"'(),:;]+")
_QUERY = re.compile(r"\?\S*=\S*")
_TOKEN = re.compile(r"[\w.~+/=-]{24,}")  # a login token, a key or an id: longer than any word
_SOURCE = re.compile(r"(?:.*/)?([\w.-]{1,80}:\d{1,7}:\d{1,7})")
_WORD = re.compile(r"[a-z][a-z-]{0,19}")
_CODE = re.compile(r"[\w/-]{1,40}")

_sent = {}  # {auth0_sub: (when its hour began, how many since)}
_sent_lock = threading.Lock()


def _clean(value):
    """Text from the browser on one line, without control characters (which could forge log lines), addresses of
    people or pages, or anything that could be a token."""
    if not isinstance(value, str):
        return None
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in value[:MAX_BYTES])
    for pattern, name in ((_URL, "[url]"), (_EMAIL, "[email]"), (_QUERY, "[query]"), (_TOKEN, "[removed]")):
        text = pattern.sub(name, text)
    return " ".join(text.split())[:MAX_MESSAGE] or None


def _path(value):
    """An API path without its query, or what was in its changing parts: "/jobs/3f2a/split?x=1" -> "/jobs/*/split"."""
    if not isinstance(value, str) or not value.startswith("/"):
        return None
    parts = re.split(r"[?#]", value[:500])[0].split("/")[1:9]
    return "/" + "/".join(p if not p or _WORD.fullmatch(p) else "*" for p in parts)


def _source(value):
    """Where in the code: "https://site/assets/index-ab12.js:1:234" -> "index-ab12.js:1:234"."""
    match = _SOURCE.fullmatch(re.sub(r"\?[^:]*", "", value[:1000])) if isinstance(value, str) else None
    return match and match.group(1)


def _too_many(sub):
    now = time.monotonic()
    with _sent_lock:
        for old in [s for s, (began, _) in _sent.items() if now - began >= 3600]:
            del _sent[old]
        began, count = _sent.get(sub, (now, 0))
        if count >= MAX_PER_HOUR:
            return True
        _sent[sub] = (began, count + 1)
    return False


#Body: {kind, message, source, method, path, status, code}; all but kind may be missing
@client_errors_bp.route("/client-errors", methods=["POST"])
@requires_auth
def report_client_error():
    if request.content_length is None or request.content_length > MAX_BYTES:
        return jsonify({"code": "too_large", "description": "This error report is too long."}), 413
    if _too_many(g.auth0_sub):
        return jsonify({"code": "too_many", "description": "Too many error reports. Try again later."}), 429
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or body.get("kind") not in KINDS:
        return jsonify({"code": "bad_report", "description": "Say what kind of error it is."}), 400
    method, status, code = body.get("method"), body.get("status"), body.get("code")
    fields = {
        "kind": body["kind"],
        "reason": _clean(body.get("message")),
        "source": _source(body.get("source")),
        "method": method if isinstance(method, str) and method in METHODS else None,
        "path": _path(body.get("path")),
        "status": status if type(status) is int and 0 <= status <= 599 else None,
        "code": code if isinstance(code, str) and _CODE.fullmatch(code) else None,
        "browser": _clean(request.headers.get("User-Agent")),
    }
    details = ", ".join(f"{name} {value}" for name, value in fields.items() if value is not None)
    # a warning: the browser says so, and it may be wrong
    telemetry.event(log, logging.WARNING, "browser_error", "error in a browser: %s", details, **fields)
    return "", 204

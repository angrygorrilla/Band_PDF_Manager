"""Auth0 access-token verification for the Flask API.

Based on https://auth0.com/docs/quickstart/backend/python/01-authorization
"""
import logging
import os
import threading
import time
from functools import wraps

import jwt
from flask import g, jsonify, request

log = logging.getLogger("auth")

AUTH0_DOMAIN = os.environ.get("AUTH0_DOMAIN", "dev-j3w5kkcgno5ahh5s.us.auth0.com")
API_AUDIENCE = os.environ.get("AUTH0_AUDIENCE", f"https://{AUTH0_DOMAIN}/api/v2/")
ALGORITHMS = ["RS256"]

# Custom claim added to the access token by an Auth0 Action.
# Auth0 requires custom claims to be namespaced with a URL.
EMAIL_KEY = os.environ.get("AUTH0_EMAIL_CLAIM", "https://my-app.example.com/email")
# Whether Auth0 has checked that the user owns that address (the same Action adds it). The allow list
# trusts only a checked address: anyone can sign up with an address they don't own.
EMAIL_VERIFIED_KEY = os.environ.get("AUTH0_EMAIL_VERIFIED_CLAIM", "https://my-app.example.com/email_verified")

# The allow list: a file of email addresses, one per line (# starts a comment). With
# BPM_ALLOWED_USERS_FILE unset, anyone with an Auth0 login may use the app, as on a developer's machine.
# When it is set and the file can't be read, nobody may: a broken list never opens the app to everyone.
# The file is read again at most once a minute, so a new list is used without a restart.
ALLOWED_USERS_RELOAD_SECONDS = 60
_allowed = {"path": None, "read_at": 0.0, "emails": None}
_allowed_lock = threading.Lock()


def allowed_users_path():
    return os.environ.get("BPM_ALLOWED_USERS_FILE") or None


def parse_allowed_users(text):
    emails = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if line:
            emails.add(line)
    return frozenset(emails)


def allowed_emails():
    """The addresses on the allow list, None when there is no list, or an empty set when it can't be read."""
    path = allowed_users_path()
    if not path:
        return None
    with _allowed_lock:
        now = time.monotonic()
        if _allowed["path"] != path or now - _allowed["read_at"] >= ALLOWED_USERS_RELOAD_SECONDS:
            try:
                with open(path, encoding="utf-8") as f:
                    emails = parse_allowed_users(f.read())
            except OSError as e:
                log.error("the allow list %s can't be read, so nobody is let in: %s", path, e)
                emails = frozenset()
            _allowed.update(path=path, read_at=now, emails=emails)
        return _allowed["emails"]


def check_allowed(email, payload):
    """Raises a 403 AuthError when there is an allow list and this login isn't on it."""
    emails = allowed_emails()
    if emails is None:
        return
    if payload.get(EMAIL_VERIFIED_KEY) is not True:
        raise AuthError({"code": "email_not_verified",
                         "description": "Your email address isn't verified yet. Verify it, then log in again."}, 403)
    if email.strip().lower() not in emails:
        log.info("refused a login that isn't on the allow list")
        raise AuthError({"code": "not_allowed",
                         "description": "This account isn't on the list of people who can use Band PDF Manager."}, 403)

# PyJWKClient caches the signing keys, so the JWKS is not refetched on every request.
jwks_client = jwt.PyJWKClient(f"https://{AUTH0_DOMAIN}/.well-known/jwks.json")


class AuthError(Exception):
    def __init__(self, error, status_code):
        super().__init__(error)
        self.error = error
        self.status_code = status_code


def register_auth_error_handler(app):
    @app.errorhandler(AuthError)
    def handle_auth_error(ex):
        response = jsonify(ex.error)
        response.status_code = ex.status_code
        return response


def get_token_auth_header():
    """Obtains the access token from the Authorization header."""
    auth = request.headers.get("Authorization", None)
    if not auth:
        raise AuthError({"code": "authorization_header_missing",
                         "description": "Authorization header is expected"}, 401)

    parts = auth.split()
    if parts[0].lower() != "bearer":
        raise AuthError({"code": "invalid_header",
                         "description": "Authorization header must start with Bearer"}, 401)
    if len(parts) == 1:
        raise AuthError({"code": "invalid_header", "description": "Token not found"}, 401)
    if len(parts) > 2:
        raise AuthError({"code": "invalid_header",
                         "description": "Authorization header must be Bearer token"}, 401)
    return parts[1]


def requires_auth(f):
    """Verifies the Auth0 access token and stores the caller on flask.g.

    Sets g.auth0_sub (stable user id) and g.current_user (email from the custom claim).
    With an allow list, a login that isn't on it gets a 403 (check_allowed).
    Must be the decorator closest to the view function.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        token = get_token_auth_header()
        try:
            signing_key = jwks_client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientError:
            raise AuthError({"code": "invalid_header",
                             "description": "Unable to find appropriate key"}, 401)
        except jwt.DecodeError:
            raise AuthError({"code": "invalid_header",
                             "description": "Unable to parse authentication token."}, 401)
        try:
            payload = jwt.decode(
                token,
                signing_key,
                algorithms=ALGORITHMS,
                audience=API_AUDIENCE,
                issuer=f"https://{AUTH0_DOMAIN}/",
            )
        except jwt.ExpiredSignatureError:
            raise AuthError({"code": "token_expired", "description": "token is expired"}, 401)
        except jwt.InvalidAudienceError:
            raise AuthError({"code": "invalid_audience",
                             "description": "incorrect audience, please check the audience"}, 401)
        except jwt.InvalidIssuerError:
            raise AuthError({"code": "invalid_issuer",
                             "description": "incorrect issuer, please check the issuer"}, 401)
        except jwt.PyJWTError:
            raise AuthError({"code": "invalid_header",
                             "description": "Unable to parse authentication token."}, 401)

        email = payload.get(EMAIL_KEY)
        if not email or not payload.get("sub"):
            raise AuthError({"code": "missing_claims",
                             "description": f"Token must include 'sub' and '{EMAIL_KEY}'"}, 401)
        check_allowed(email, payload)
        g.auth0_sub = payload["sub"]
        g.current_user = email
        return f(*args, **kwargs)
    return decorated

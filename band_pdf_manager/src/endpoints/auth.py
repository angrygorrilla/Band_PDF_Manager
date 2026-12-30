"""Who is calling, and what they may do: checks the login token on each request, then its owner's role.

People log in with Google through Firebase Authentication. The site sends the Firebase ID token, which is
checked as https://firebase.google.com/docs/auth/admin/verify-id-tokens describes (third-party JWT library).
"""
import os
from functools import wraps

import jwt
from flask import g, jsonify, request

import db

# The Firebase project people log in to: the same one the app runs in
FIREBASE_PROJECT = os.environ.get("BPM_GCP_PROJECT") or "band-pdf-manager"
ISSUER = f"https://securetoken.google.com/{FIREBASE_PROJECT}"
JWKS_URL = "https://www.googleapis.com/service_accounts/v1/jwk/securetoken@system.gserviceaccount.com"
ALGORITHMS = ["RS256"]
CLOCK_SKEW = 10  # seconds this machine's clock may differ from Google's

# Everything is stored under "google-oauth2|<Google account number>": the ID that Auth0, the app's first login
# service, gave people who logged in with Google. Keeping it means their scores, concerts and Drive connection
# are still theirs. It is also why the ID is called auth0_sub throughout the code and the database.
USER_ID_PREFIX = "google-oauth2|"

# PyJWKClient caches the signing keys, so they are not fetched on every request.
jwks_client = jwt.PyJWKClient(JWKS_URL)

# What someone may do. Their role says which of these they have (db.py: users, roles and role_permissions)
USE_APP = "use_app"  # log in at all: scores, concerts, reporting a problem
TRIAGE_REPORTS = "triage_reports"  # see and work through everyone's bug reports
MANAGE_USERS = "manage_users"  # add and remove people, and change their roles

# Two lists of email addresses, separated by commas, that start the users table off (db.set_up_access).
# After that, the table is what counts. The admins are used again only if there is no admin left.
ADMIN_EMAILS_VAR = "BPM_ADMIN_EMAILS"
# A * here lets in anyone with a Google account who isn't in the table, as a user. For development.
ALLOWED_EMAILS_VAR = "BPM_ALLOWED_EMAILS"
_access_ready = False  # whether this process has called db.set_up_access


def _emails(variable):
    return {e.strip().lower() for e in os.environ.get(variable, "").split(",") if e.strip()}


def _access(email):
    """{"role", "permissions"} of the person with this address, or None if they may not use the app."""
    global _access_ready
    allowed = _emails(ALLOWED_EMAILS_VAR)
    if not _access_ready:
        db.set_up_access(_emails(ADMIN_EMAILS_VAR), allowed - {"*"})
        _access_ready = True
    access = db.get_access(db.user_id(email))
    if access is None and "*" in allowed:
        access = {"role": db.USER_ROLE, "permissions": list(db.DEFAULT_ROLES[db.USER_ROLE][1])}
    return access if access and USE_APP in access["permissions"] else None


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
    """Obtains the login token from the Authorization header."""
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


def _verified_claims(token):
    """The token's claims, once its signature, project and dates have been checked."""
    try:
        signing_key = jwks_client.get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientError:
        raise AuthError({"code": "invalid_header",
                         "description": "Unable to find appropriate key"}, 401)
    except jwt.DecodeError:
        raise AuthError({"code": "invalid_header",
                         "description": "Unable to parse authentication token."}, 401)
    try:
        return jwt.decode(
            token,
            signing_key,
            algorithms=ALGORITHMS,
            audience=FIREBASE_PROJECT,
            issuer=ISSUER,
            leeway=CLOCK_SKEW,
            options={"require": ["exp", "iat", "aud", "iss", "sub"]},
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


def _google_account(claims):
    """(Google account number, email) of a Google login. Any other kind of login is refused, even if somebody
    turns one on in Firebase: only Google vouches for both the number and the address."""
    login = claims.get("firebase") or {}
    numbers = (login.get("identities") or {}).get("google.com") or []
    email = claims.get("email")
    if login.get("sign_in_provider") != "google.com" or not numbers or not email \
            or claims.get("email_verified") is not True:
        raise AuthError({"code": "not_google", "description": "Log in with a Google account."}, 401)
    return numbers[0], email


def requires_auth(f):
    """Verifies the login token, and that the caller may use the app. Stores the caller on flask.g.

    Sets g.auth0_sub (stable user id, see USER_ID_PREFIX), g.current_user (email), g.role and g.permissions.
    Must be the decorator closest to the view function.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        number, email = _google_account(_verified_claims(get_token_auth_header()))
        access = _access(email)
        if access is None:
            raise AuthError({"code": "not_invited",
                             "description": f"{email} isn't on the list of people who can use Band PDF Manager."}, 403)
        g.auth0_sub = USER_ID_PREFIX + number
        g.current_user = email
        g.role = access["role"]
        g.permissions = access["permissions"]
        return f(*args, **kwargs)
    return decorated


def requires_permission(permission):
    """requires_auth, and the caller's role must have this permission."""
    def decorator(f):
        @wraps(f)
        @requires_auth
        def decorated(*args, **kwargs):
            if permission not in g.permissions:
                raise AuthError({"code": "forbidden", "description": "Your account isn't allowed to do this."}, 403)
            return f(*args, **kwargs)
        return decorated
    return decorator

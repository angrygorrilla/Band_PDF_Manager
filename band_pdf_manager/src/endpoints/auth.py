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
USE_APP = "use_app"  # have bands of their own, with their own scores and concerts
USE_BANDS = "use_bands"  # without use_app: only the bands others have added them to
TRIAGE_REPORTS = "triage_reports"  # see and work through everyone's bug reports
MANAGE_USERS = "manage_users"  # add and remove people, and change their roles

# What someone may do in a band. Their role in that band says which (db.py: band_members, band_roles)
VIEW_OWN_PARTS = "view_own_parts"  # open and download the parts the admins say they play (my_parts.py)
VIEW_PARTS = "view_parts"  # see every score, and open the full score and every part
MANAGE_SCORES = "manage_scores"  # upload, check, change and remove scores
MANAGE_CONCERTS = "manage_concerts"  # sections and concerts, which share music with players
MANAGE_MEMBERS = "manage_members"  # who is in the band, their roles, and its name
BAND_HEADER = "X-Band"  # the id of the band a request is about
FIRST_BAND_NAME = "My band"  # until they name it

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
    return access if access and {USE_APP, USE_BANDS} & set(access["permissions"]) else None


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


def ensure_first_band():
    """The caller's first band, made if need be. What they saved before there were bands is in it (db.band_of)."""
    band_id = db.first_band_id(g.auth0_sub)
    if db.get_band(band_id) is None:
        db.create_band(FIRST_BAND_NAME, g.auth0_sub, g.current_user)
    return band_id


def band_frozen(band):
    """Whether its scores and concerts can't be changed, because it is being moved to another Drive (band_move.py)."""
    return band["move_status"] in db.BUSY_MOVE or bool((band["move"] or {}).get("switching"))


def _forbidden():
    return AuthError({"code": "forbidden", "description": "Your role in this band doesn't allow this."}, 403)


def enter_band(band_id):
    """Sets g.band, g.member, g.band_role, g.band_permissions, and g.owner: the auth0_sub of the person whose Drive holds the
    band's scores, which its jobs, sections and concerts are stored under. Refuses anyone not in the band."""
    member = db.get_band_member(band_id, db.user_id(g.current_user))
    band = db.get_band(band_id) if member else None
    if band is None or band["deleted_at"]:
        # the same answer whether or not there is such a band
        raise AuthError({"code": "not_in_band", "description": "You aren't in this band."}, 403)
    g.band, g.member, g.band_role, g.owner = band, member, member["role"], band["drive_sub"]
    g.band_permissions = next((r["permissions"] for r in db.list_band_roles() if r["name"] == member["role"]), [])


def requires_band(permission):
    """requires_auth, and the caller's role in the band must have this permission.

    The band is the one in the address (band_id), or in the X-Band header. Without either it is the caller's first
    band, for pages that were open before there were bands."""
    def decorator(f):
        @wraps(f)
        @requires_auth
        def decorated(*args, **kwargs):
            band_id = kwargs.get("band_id") or request.headers.get(BAND_HEADER)
            if not band_id:
                if USE_APP not in g.permissions:
                    raise AuthError({"code": "no_band", "description": "Choose a band first."}, 400)
                band_id = ensure_first_band()
            enter_band(band_id)
            if permission not in g.band_permissions:
                raise _forbidden()
            if permission in (MANAGE_SCORES, MANAGE_CONCERTS) and request.method != "GET" and band_frozen(g.band):
                raise AuthError({"code": "band_moving", "description": "This band is being moved to another Google Drive. "
                                 "Its scores and concerts can't be changed until that is finished."}, 409)
            return f(*args, **kwargs)
        return decorated
    return decorator


def in_band(record):
    """The job, section or concert if it is in the band the request is about, else None."""
    if record is None or record["auth0_sub"] != g.owner or db.band_of(record) != g.band["id"]:
        return None
    return record


def drive_is_yours():
    return g.owner == g.auth0_sub


def connect_drive_message(yours="Connect Google Drive first."):
    """What to do when the band's Drive isn't connected. Only the person whose Drive it is can connect it."""
    return yours if drive_is_yours() else \
        f"This band's scores are in {g.band['drive_email']}'s Google Drive, which isn't connected. Ask them to connect it."

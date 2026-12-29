"""Who is calling: checks the login token on each request, and that its owner may use the app.

People log in with Google through Firebase Authentication. The site sends the Firebase ID token, which is
checked as https://firebase.google.com/docs/auth/admin/verify-id-tokens describes (third-party JWT library).
"""
import os
from functools import wraps

import jwt
from flask import g, jsonify, request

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

# Who may use the app: email addresses, separated by commas, or * for anyone with a Google account.
# Nobody but the admins, if it isn't set.
ALLOWED_EMAILS_VAR = "BPM_ALLOWED_EMAILS"
# Who may see and triage bug reports: email addresses, separated by commas. They may always use the app.
ADMIN_EMAILS_VAR = "BPM_ADMIN_EMAILS"


def _emails(variable):
    return {e.strip().lower() for e in os.environ.get(variable, "").split(",") if e.strip()}


def is_admin(email):
    return email.strip().lower() in _emails(ADMIN_EMAILS_VAR)


def is_allowed(email):
    allowed = _emails(ALLOWED_EMAILS_VAR)
    return "*" in allowed or email.strip().lower() in allowed or is_admin(email)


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

    Sets g.auth0_sub (stable user id, see USER_ID_PREFIX) and g.current_user (email).
    Must be the decorator closest to the view function.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        number, email = _google_account(_verified_claims(get_token_auth_header()))
        if not is_allowed(email):
            raise AuthError({"code": "not_invited",
                             "description": f"{email} isn't on the list of people who can use Band PDF Manager."}, 403)
        g.auth0_sub = USER_ID_PREFIX + number
        g.current_user = email
        return f(*args, **kwargs)
    return decorated


def requires_admin(f):
    """requires_auth, and the caller must be one of BPM_ADMIN_EMAILS."""
    @wraps(f)
    @requires_auth
    def decorated(*args, **kwargs):
        if not is_admin(g.current_user):
            raise AuthError({"code": "forbidden", "description": "Only the app's admins can do this."}, 403)
        return f(*args, **kwargs)
    return decorated

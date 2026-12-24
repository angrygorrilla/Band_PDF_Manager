"""Auth0 access-token verification for the Flask API.

Based on https://auth0.com/docs/quickstart/backend/python/01-authorization
"""
import os
from functools import wraps

import jwt
from flask import g, jsonify, request

AUTH0_DOMAIN = os.environ.get("AUTH0_DOMAIN", "dev-j3w5kkcgno5ahh5s.us.auth0.com")
API_AUDIENCE = os.environ.get("AUTH0_AUDIENCE", f"https://{AUTH0_DOMAIN}/api/v2/")
ALGORITHMS = ["RS256"]

# Custom claim added to the access token by an Auth0 Action.
# Auth0 requires custom claims to be namespaced with a URL.
EMAIL_KEY = os.environ.get("AUTH0_EMAIL_CLAIM", "https://my-app.example.com/email")

# PyJWKClient caches the signing keys, so the JWKS is not refetched on every request.
jwks_client = jwt.PyJWKClient(f"https://{AUTH0_DOMAIN}/.well-known/jwks.json")


# Who may see and triage bug reports: email addresses, separated by commas. Nobody, if it isn't set.
# This trusts the token's email, so Auth0 must let in only verified addresses (the Login Allow List Action does).
ADMIN_EMAILS_VAR = "BPM_ADMIN_EMAILS"


def is_admin(email):
    admins = {e.strip().lower() for e in os.environ.get(ADMIN_EMAILS_VAR, "").split(",") if e.strip()}
    return email.strip().lower() in admins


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
        g.auth0_sub = payload["sub"]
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

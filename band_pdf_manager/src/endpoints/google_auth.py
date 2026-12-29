"""Link a user's Google Drive to their login. (auth.py checks the login itself.)

The frontend gets a one-time auth code from Google Identity Services (popup code flow) and
POSTs it here. We exchange it for a refresh token, store it encrypted, and create the
"Band PDF Manager" folder in the user's Drive.
"""
import json
import logging
import os

import requests
from cryptography.fernet import Fernet, InvalidToken
from flask import Blueprint, g, jsonify, request
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

import db
import drive_client
from auth import requires_auth

# Google may return the scopes in a different form (e.g. "email" vs the full URL);
# without this oauthlib raises "Scope has changed".
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

log = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SECRETS_DIR = os.environ.get("BPM_SECRETS_DIR", os.path.join(BASE_DIR, "secrets"))
CLIENT_SECRETS_PATH = os.environ.get(
    "GOOGLE_CLIENT_SECRETS", os.path.join(SECRETS_DIR, "google_web_client.json"))
# Set TOKEN_KEY_PATH where the key is a mounted secret (hosting): the key must then exist, because a key
# made on the spot would be lost on restart, and with it every saved Drive connection.
TOKEN_KEY_PATH = os.environ.get("TOKEN_KEY_PATH", os.path.join(SECRETS_DIR, "token_enc.key"))

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
SCOPES = ["openid", "https://www.googleapis.com/auth/userinfo.email", DRIVE_SCOPE]
REVOKE_URL = "https://oauth2.googleapis.com/revoke"

google_bp = Blueprint("google", __name__)


class GoogleConfigError(Exception):
    pass


#the OAuth client must be a "Web application" client - the old desktop ("installed") one won't work
def load_client_config():
    if not os.path.isfile(CLIENT_SECRETS_PATH):
        raise GoogleConfigError(
            f"Google OAuth client file not found at {CLIENT_SECRETS_PATH}. "
            "Create a 'Web application' OAuth client and download its JSON there.")
    with open(CLIENT_SECRETS_PATH) as f:
        config = json.load(f)
    if "web" not in config:
        raise GoogleConfigError(
            "Google OAuth client must be a 'Web application' client (found "
            f"'{next(iter(config), 'nothing')}').")
    return config


#refresh tokens are encrypted at rest; key comes from TOKEN_ENC_KEY or a generated dev key file
def _fernet():
    key = os.environ.get("TOKEN_ENC_KEY")
    if not key:
        if not os.path.isfile(TOKEN_KEY_PATH):
            if os.environ.get("TOKEN_KEY_PATH"):
                raise GoogleConfigError(f"The token encryption key is missing: TOKEN_KEY_PATH is {TOKEN_KEY_PATH}")
            os.makedirs(SECRETS_DIR, exist_ok=True)
            with open(TOKEN_KEY_PATH, "wb") as f:
                f.write(Fernet.generate_key())
        with open(TOKEN_KEY_PATH, "rb") as f:
            key = f.read().strip()
    return Fernet(key)


def encrypt_token(token):
    return _fernet().encrypt(token.encode()).decode()


def decrypt_token(token_enc):
    return _fernet().decrypt(token_enc.encode()).decode()


def _error(code, description, status):
    return jsonify({"code": code, "description": description}), status


#credentials for background work (phase 2); returns None if the user hasn't connected Drive
def get_credentials(auth0_sub):
    account = db.get_google_account(auth0_sub)
    if not account:
        return None
    web = load_client_config()["web"]
    return Credentials(
        token=None,
        refresh_token=decrypt_token(account["refresh_token_enc"]),
        token_uri=web.get("token_uri", "https://oauth2.googleapis.com/token"),
        client_id=web["client_id"],
        client_secret=web["client_secret"],
        scopes=account["scopes"].split(),
    )


DRIVE_REVOKED_MESSAGE = "Google Drive access has expired or was removed. Connect Drive again."


#Google refuses the refresh token when the user revoked access, or (in Testing mode) after 7 days;
#forget the account so the app asks them to connect again. Returns True if that happened.
def disconnect_if_revoked(error, auth0_sub):
    if isinstance(error, RefreshError) and "invalid_grant" in str(error):
        db.delete_google_account(auth0_sub)
        return True
    return False


@google_bp.route("/google/status", methods=["GET"])
@requires_auth
def status():
    account = db.get_google_account(g.auth0_sub)
    return jsonify({
        "connected": account is not None,
        "google_email": account["google_email"] if account else None,
    })


@google_bp.route("/google/connect", methods=["POST"])
@requires_auth
def connect():
    code = (request.get_json(silent=True) or {}).get("code")
    if not code:
        return _error("no_code", "Request body must be JSON with a 'code' field", 400)
    try:
        config = load_client_config()
    except GoogleConfigError as e:
        log.error("%s", e)
        return _error("google_not_configured", str(e), 500)

    # 'postmessage' is the redirect URI Google Identity Services uses for the popup code flow
    flow = Flow.from_client_config(config, scopes=SCOPES, redirect_uri="postmessage")
    try:
        flow.fetch_token(code=code)
    except Exception:
        log.exception("Google code exchange failed")
        return _error("exchange_failed", "Could not exchange the Google auth code", 400)

    granted = flow.oauth2session.token.get("scope", [])
    if isinstance(granted, str):
        granted = granted.split()
    if DRIVE_SCOPE not in granted:
        return _error("drive_scope_missing",
                      "Google Drive access was not granted. Connect again and allow Drive access.", 400)

    creds = flow.credentials
    existing = db.get_google_account(g.auth0_sub)
    refresh_token = creds.refresh_token
    if not refresh_token and existing:
        try:
            refresh_token = decrypt_token(existing["refresh_token_enc"])
        except InvalidToken:
            refresh_token = None
    if not refresh_token:
        # Google only issues a refresh token the first time a user consents
        return _error("no_refresh_token",
                      "Google did not return a refresh token. Remove Band PDF Manager at "
                      "https://myaccount.google.com/permissions and connect again.", 409)

    google_email = None
    if creds.id_token:
        claims = id_token.verify_oauth2_token(creds.id_token, GoogleRequest(), config["web"]["client_id"])
        google_email = claims.get("email")

    try:
        root_id = drive_client.ensure_root_folder(creds, existing and existing["root_folder_id"])
    except Exception:
        log.exception("Could not create the Drive folder")
        return _error("drive_error", "Connected to Google but could not create the Drive folder", 502)

    db.upsert_google_account(g.auth0_sub, google_email, encrypt_token(refresh_token),
                             root_id, " ".join(granted))
    return jsonify({"connected": True, "google_email": google_email})


@google_bp.route("/google/disconnect", methods=["POST"])
@requires_auth
def disconnect():
    account = db.get_google_account(g.auth0_sub)
    if account:
        try:
            token = decrypt_token(account["refresh_token_enc"])
            resp = requests.post(REVOKE_URL, data={"token": token}, timeout=10)
            if resp.status_code != 200:
                log.warning("Google token revoke returned %s", resp.status_code)
        except Exception:
            log.exception("Google token revoke failed; removing the stored token anyway")
        db.delete_google_account(g.auth0_sub)
    return jsonify({"connected": False, "google_email": None})

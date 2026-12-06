# Plan: Store Output in the User's Google Drive

_Written 2026-12-01. Builds on [PROGRESS.md](PROGRESS.md)._

## Goal

Stop keeping results in `src/endpoints/hosted_files/<user>/`. When a librarian uploads a score, the split per-instrument PDFs should go into **their own Google Drive**. The app lists and links to them from there. The server only holds files for the length of a processing job.

This also lays the groundwork for README goals 2 (share sections with players) and 3 (merge a Drive folder into one PDF). Both need the same Drive access.

## Key decisions

### 1. Keep Auth0 for login, and add a separate "Connect Google Drive" step

Auth0 already works and identifies the user. Google access is added as a second, explicit permission rather than replacing the login.

- **Rejected: switching login to Auth0's Google social connection and reading the Google token from Auth0.** That needs a Management API M2M token and Auth0's "store IdP tokens" settings, and refresh tokens are awkward to get. It also forces every user to log in with Google.
- **Rejected: replacing Auth0 with Google Sign-In entirely.** It throws away working code, and you'd still need the OAuth code flow below to get offline access.

### 2. The backend holds a refresh token (authorization-code flow)

Processing is asynchronous and slow (OCR). A short-lived access token sent with the upload could expire before the job finishes. Sharing (goal 2) and background merges (goal 3) also need offline access. The flow:

1. The frontend uses Google Identity Services' **code client** (`initCodeClient`, `ux_mode: 'popup'`) to get a one-time auth code.
2. The frontend POSTs the code to the backend (with the Auth0 bearer token).
3. The backend exchanges it for access and refresh tokens (`google-auth-oauthlib` `Flow`, `access_type=offline`, `prompt=consent`). It stores the refresh token **encrypted** and keyed by the Auth0 `sub`.

### 3. Scope: `https://www.googleapis.com/auth/drive.file`

- This is a non-sensitive scope, so no Google security assessment is needed to go public. It covers everything the app *creates*, which is all of goal 1 and goal 2.
- The current scope, `drive.metadata.readonly`, cannot read or write file contents, so it has to change.
- For goal 3 (a player's *existing* folder), `drive.file` only covers files the user picks through the **Google Picker**. **Spike needed:** confirm whether picking a folder grants access to the files inside it. If not, have players multi-select the files in the Picker, or fall back to `drive.readonly`. That scope is restricted: fine for ≤100 test users, but it needs a security assessment to publish.

### 4. Drive layout

```
My Drive/
  Band PDF Manager/                  ← app root folder (created once, ID stored per user)
    Hands of Mercy - Low Brass/      ← one folder per upload/job
      Hands of Mercy - Low Brass.pdf ← original score
      tuba.pdf
      euphonium.pdf
```

Files and folders are tagged with `appProperties` (`bpm_job_id`, `bpm_kind=score|part`) so the app can find them by query rather than by name. The zip step goes away, because the Drive folder replaces the zip. You can keep an optional "download all as zip" later via the Drive API.

### 5. Local disk becomes scratch only

Each job runs in its own `tempfile.TemporaryDirectory()`. The upload, OCR images, and split PDFs live there, are uploaded to Drive, and are then deleted. This also fixes bug B7 in PROGRESS.md (filename collisions and no cleanup).

### 6. Small local database for server-side state

Use SQLite via the standard `sqlite3` module (the Amplify scaffold is unused, so don't take that on now):

| Table | Columns |
|---|---|
| `google_accounts` | `auth0_sub` (PK), `google_email`, `refresh_token_enc`, `root_folder_id`, `scopes`, `connected_at` |
| `jobs` | `id` (uuid), `auth0_sub`, `filename`, `status` (`queued`/`processing`/`uploading`/`done`/`error`), `drive_folder_id`, `error`, `created_at`, `updated_at` |

Refresh tokens are encrypted with `cryptography.fernet` using a key from the env var `TOKEN_ENC_KEY`. Never log them. The frontend currently `console.log`s the Auth0 access token, so remove that too.

## Prerequisites

1. **Fix PROGRESS.md step 1 first**: the duplicate `Flask()` (B1), the upload response tuple (B2), the worker crash (B5), JSON errors (B6), and cwd-relative paths (B8). The Drive work touches the same code.
2. **Google Cloud console**:
   - `secrets/credentials.json` is currently an **"installed" (desktop) client**. Create a **Web application** OAuth client:
     - JS origin: `http://localhost:5173`
     - Redirect URI: `postmessage` for the GIS popup code flow
   - Enable the **Google Drive API** and the **Google Picker API** (Picker is for goal 3), and create an API key for Picker.
   - OAuth consent screen: add `drive.file`, add yourself as a test user.
3. Env/config: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` (or path to the web client JSON), `TOKEN_ENC_KEY`, `DB_PATH`. Frontend: `VITE_GOOGLE_CLIENT_ID`, `VITE_API_BASE`.

## Status

- ✅ **Prerequisites (B1, B2, B5, B6, B8, B9) are fixed.** Auth moved to `auth.py`, which caches the JWKS and uses `flask.g` instead of `_request_ctx_stack`. Each job runs in its own folder under `work/`. `tests/test_api.py` covers this.
- ✅ **Phase 1 is coded and unit-tested with Google mocked.** The files are `db.py`, `drive_client.py`, `google_auth.py` and `ConnectDriveButton.jsx`.
- ✅ **Phase 1 works against real Google (2026-12-05).** The Cloud project is `band-pdf-manager`: External, in Testing, with one test user. Connecting stores an encrypted refresh token and creates the "Band PDF Manager" folder (`appProperties.bpm_kind=root`). `/google/status` still reports connected after a backend restart. Disconnect hasn't been tried for real yet.
  - Fixed on the way: `Profile.jsx` asked Auth0 for a token before login finished. On localhost that fails with "consent required", and the SDK shares in-flight requests for the same token, so the Drive status check failed too.
  - The browser blocks the Google popup unless it comes from a real user click.
  - Both servers start from `.claude/launch.json` (`frontend`, `backend`). The backend runs in the root `.venv` (Python 3.10, easyocr 1.7.2, CPU torch).
- ✅ **Phase 2 is coded, unit-tested, and tried against real Drive (2026-12-05).**
  - Uploading needs Drive to be connected; otherwise it returns 409 `drive_not_connected`.
  - Each upload creates a `jobs` row and runs in `work/<job_id>/`. That folder is always deleted afterwards.
  - The worker uploads `<Title>.pdf` plus `<Title> - <Instrument>.pdf` for each part into `Band PDF Manager/<Title>/`. Pages before any instrument is named go into "Unlabelled pages".
  - Status goes `queued` → `processing` → `uploading` → `done`/`error`. Error messages are written for the user. Revoked or expired Google access disconnects the account.
  - At startup, jobs a stopped server left unfinished are marked failed.
  - `GET /jobs` and `GET /jobs/<id>` only return the caller's jobs. The uploader checks the job every 3 s and links to the Drive folder.
  - A real 5-page test score finished in ~70 s on CPU.
  - Not yet seen: the uploader's progress messages during a real upload through the file picker.
- ✅ **Phase 3 is coded, unit-tested, and tried against real Drive (2026-12-05).**
  - `GET /files` makes one Drive search for the app's `score`/`part` files that aren't trashed, groups them by `bpm_job_id`, and returns the caller's finished jobs newest first.
  - Jobs whose folder was deleted are left out. Revoked access returns 409 and disconnects; other Drive errors return 502.
  - `FileList.jsx` replaces the old react-window list. It reloads after an upload finishes and after Drive is connected or disconnected.
  - Trashing a part in Drive removes it from the list on the next refresh.
  - The optional proxy download wasn't built; links go straight to Drive. `download_button.jsx` and `get_available_files_button.jsx` are deleted.
  - Nothing in the frontend calls `/auth_get_list` or `/pdf/<filename>` any more; phase 4 removes them.
- ✅ **Phase 4 is done (2026-12-05).**
  - Removed: `/auth_get_list`, `/pdf/<filename>`, `HOSTED_DIR`, `user_directory()`, `zip_file.py`, `drive_endpoint.py`, `download_file.py`, and the stray `src/endpoints/2.3.3` file.
  - No `hosted_files/` existed on disk, so no migration script was needed.
  - Uninstalled the unused frontend packages `react-window`, `react-virtualized-auto-sizer` and `axios`.
  - `requirements.txt` now lists only what the backend imports, pinned to the tested versions. `crypto`, `frontend` and `six` are gone, and `cryptography` and `requests` are added.
  - `npm run lint` is clean.
  - Still open: `aws-amplify` and the `amplify/` scaffold are unused; keep or drop them depending on where the app is hosted. Flask stays at 2.3.3, though nothing needs that pin any more (`auth.py` uses `flask.g`).

### Setup to try Phase 1 for real

1. In Google Cloud console → APIs & Services:
   - Enable the **Google Drive API**.
   - Create an OAuth client of type **Web application**. Add the JavaScript origin `http://localhost:5173`. No redirect URI is needed (popup flow).
   - On the consent screen, add the `drive.file` scope, and add your Google account as a test user.
2. Download the client JSON to `band_pdf_manager/src/endpoints/secrets/google_web_client.json` (gitignored), or point `GOOGLE_CLIENT_SECRETS` at it.
3. Create `band_pdf_manager/.env.local` with `VITE_GOOGLE_CLIENT_ID=<the client id>` (see `.env.example`).
4. Restart both servers, log in, and click **Connect Google Drive**. A "Band PDF Manager" folder should appear in your Drive.

The refresh-token encryption key is generated on first use at `secrets/token_enc.key`. Set `TOKEN_ENC_KEY` in production instead.

## Implementation phases

### Phase 1: Connect Google Drive

**Backend**
- New `google_auth.py`:
  - `POST /google/connect {code}`: exchanges the code, stores the encrypted refresh token, creates the root folder if missing, stores `root_folder_id`.
  - `GET /google/status`: returns `{connected, google_email}`.
  - `POST /google/disconnect`: revokes the token at `https://oauth2.googleapis.com/revoke` and deletes the row.
  - `get_credentials(auth0_sub)`: builds `google.oauth2.credentials.Credentials` from the refresh token. It refreshes automatically. On `invalid_grant`, mark the account disconnected.
- New `db.py`: schema creation plus small helpers.

**Frontend**
- Load `https://accounts.google.com/gsi/client` and add a `ConnectDriveButton.jsx`. It shows "Connect Google Drive" or "Connected as x@gmail.com · Disconnect".
- Hide upload until both Auth0 and Drive are connected.

**Done when:** after connecting, the "Band PDF Manager" folder appears in your Drive, `/google/status` reports connected after a server restart, and disconnect removes access.

### Phase 2: Write job output to Drive

**Backend**
- New `drive_client.py`, which **replaces** `drive_endpoint.py` and `download_file.py`:
  - `ensure_folder(creds, name, parent_id, app_props)`
  - `upload_file(creds, local_path, parent_id, mime, app_props)` uses `MediaFileUpload(resumable=True)`.
  - `list_children(creds, folder_id)`
  - `get_file_meta(creds, file_id)`
  - Builds the service with `build("drive", "v3", credentials=creds, cache_discovery=False)`, and retries 429/5xx with backoff.
- `pdf_page_titles.py`: change `pdf_splitter` / `end_to_end_pdf` to take an **output directory** and return the list of created part paths. No more writing next to the cwd, and no `log.txt`.
- `pdf_endpoint.py`:
  - Upload: validate it's a PDF, create a `jobs` row, save into the job temp dir, enqueue `job_id`, and return `{job_id}` with status 202.
  - Worker:
    1. Load the job and set it to `processing`.
    2. Split into the temp dir and set it to `uploading`.
    3. Create the job folder under the root, then upload the original and the parts.
    4. Set it to `done` with `drive_folder_id`.
    5. On any exception, set it to `error` with a message. The worker keeps running.
  - The temp dir is always removed (`finally`).
  - New `GET /jobs` and `GET /jobs/<id>` return status, filtered to the caller's `auth0_sub`.
- Remove `zip_file.py` usage, `PDF_FOLDER`, and `user_directory()`.

**Frontend**
- After upload, poll `GET /jobs/<id>` every few seconds, and show queued/processing/uploading/done/error.

**Done when:** uploading a score creates a Drive folder with the original and one PDF per instrument, the job reaches `done`, and nothing is left behind under `src/endpoints/`. A corrupt PDF ends in `error`, and the next upload still works.

### Phase 3: List and open from Drive

**Backend**
- `GET /files` replaces `/auth_get_list`. It returns the user's job folders with their part files (`id`, `name`, `webViewLink`), built from the `jobs` table plus `list_children`.
- `GET /files/<file_id>/download`: optional proxy download. It verifies the file has the app's `appProperties` and is in the caller's root before streaming. Linking straight to `webViewLink` is simpler and usually enough.

**Frontend**
- Replace `get_available_files_button.jsx` with a plain list grouped by score. Each part links to Drive. This also fixes the react-window rendering bug and lets you delete `download_button.jsx`.

**Done when:** the list matches the Drive contents, a part file you delete in Drive disappears from the list, and another user never sees your files.

### Phase 4: Remove local storage

- Delete `hosted_files/`, `zip_file.py`, `drive_endpoint.py`, `download_file.py`, and the old `/pdf/<filename>` and `/auth_get_list` routes.
- Optional: a one-off script to upload any existing zips in `hosted_files/` to the user's Drive.
- `requirements.txt`: keep `google-api-python-client`, `google-auth`, `google-auth-oauthlib`, and add `cryptography`. Remove `crypto` and `frontend`, and pin versions.

### Later (unlocked by this work)

- **Goal 2, share with players:** read a roster (CSV upload or a Picker-selected Google Sheet). Call `permissions.create(type='user', role='reader', sendNotificationEmail=True)` on each part file or section folder. `drive.file` covers this because the app created the files.
- **Goal 3, player merge:** the player connects Drive and picks a folder or files with the Picker. The backend downloads them to a temp dir, merges them with PyPDF2, and uploads one combined PDF to the player's Drive. Depends on the `drive.file` + Picker spike above.

## Tests

- **Unit tests:** `drive_client` with a mocked service (or `googleapiclient.http.HttpMockSequence`), `db` helpers, and token encrypt/decrypt round-trip.
- **Worker tests** with a fake Drive client:
  - The happy path uploads N parts, and the temp dir is removed.
  - An exception sets the job to `error`, and the next job still processes.
- **Flask test client:** `/google/status`, `/jobs`, and `/files` require auth, return 401 without a token, and only return the caller's data.
- **Manual end-to-end** against a real test Google account before deleting the local storage (Phase 4).

## Risks and open questions

- **Folder access with `drive.file` + Picker** (goal 3). This needs a spike before committing to the scope.
- **The refresh token is only issued on first consent.** If the user re-connects without `prompt=consent`, no new refresh token arrives, so always send it.
- **Testing-mode refresh tokens expire after 7 days** while the consent screen is in "Testing" status. Expect reconnects during development, or publish the app (no review is needed for `drive.file`).
- **Quota and storage.** The original score plus the parts roughly double Drive usage per upload. Decide whether to keep the original.
- **Server deployment.** SQLite and the in-process queue are fine for one server. Hosting with multiple workers needs a shared DB and a real queue (e.g. Postgres + RQ/Celery).
- **Account mismatch.** The Auth0 email may differ from the connected Google account. That's allowed: store and show `google_email` so it's clear which Drive is used.

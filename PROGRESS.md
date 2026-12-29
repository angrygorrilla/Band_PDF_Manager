# Band PDF Manager — Progress Report

_Assessed 2026-12-01 at commit `31c4111` ("per-user file download working"), plus one uncommitted change to `download_button.jsx`._

> **Update (2026-12-06, later):** Google Cloud Vision is now the OCR, the first step of hosting on Google Cloud ([GCP_SERVERLESS_PLAN.md](GCP_SERVERLESS_PLAN.md), step G0). It reads a score in 10–15 seconds and needs no PyTorch. EasyOCR is kept unchanged as an alternate route: set `BPM_OCR=easyocr` to use it. To use Vision on a development machine, run `gcloud.cmd auth application-default login`, then `gcloud.cmd auth application-default set-quota-project band-pdf-manager`. `tools/compare_ocr.py` reads a score both ways and shows where the proposed splits differ.
>
> **Test mode for Vision:** the local dev server (`python pdf_endpoint.py`) loads `band_pdf_manager/config/development.env`, which sets `BPM_VISION_MODE=recorded`. Vision's answers then come from `band_pdf_manager/vision_recordings/`, recorded for the three test scores (Humoreske, Randy Standy Stand Tunes, Three Star Polka), so testing sends nothing to Google and uses none of the monthly 1,000 pages. Any other score fails with a "Test mode" message; set `$env:BPM_VISION_MODE = "live"` before starting the server to read it for real. Hosting never reads that file, so it calls the real API. To record another score, use `tools/record_vision.py`.
>
> **Update (2026-12-06):** [REVIEW_SPLIT_PLAN.md](REVIEW_SPLIT_PLAN.md) steps R1–R3 are built on the `review-split` branch. After OCR, an upload now stops in `review`. The librarian checks and adjusts the split on a new screen, then saves it to Drive. Leading pages with no instrument are no longer saved unless the librarian says so. OCR proposes Trumpet 1/2/3 as separate parts when the part number is printed. Frontend tests run from `band_pdf_manager/` with `npm test` (Vitest).
>
> **Update (2026-12-01, later):** Backend bugs B1, B2, B5, B6, B8 and B9 are fixed. The `App.jsx` import casing is fixed, and the uploader now reports server errors. `tests/test_api.py` adds 28 real API tests. Google Drive Phase 1 has started; see [DRIVE_STORAGE_PLAN.md](DRIVE_STORAGE_PLAN.md). Still open: the file-list rendering, and `download_button.jsx`.
>
> **Update (2026-12-05, later):** All four phases of [DRIVE_STORAGE_PLAN.md](DRIVE_STORAGE_PLAN.md) are done. Results now live in the user's Google Drive, not `hosted_files/`. The zip, local list/download, and old Drive experiment code is removed. The architecture table and several bugs below describe the old code and are kept for history.
>
> **Update (2026-12-05):** B3 and B4 are fixed. Each part now gets exactly its own pages, including the last page, single-page parts and parts that aren't next to each other. Instrument names match only as whole words, and the longest name wins. A name repeated on a page counts once. The OCR reader is created once, and pages are rendered one at a time. `tests/test_pdf_page_titles.py` adds 15 tests and replaces the placeholder. Tests run from `band_pdf_manager/` with `..\.venv\Scripts\python -m unittest discover -s tests -p "test_*.py"`. Still open in splitting: leading pages before any instrument is named go to a part named `''`, and Trumpet 1/2/3 still merge.

## Summary

Workflow 1 from the README (librarian uploads a full score → split into one PDF per instrument) works end-to-end on the happy path. It runs locally with Auth0 login and per-user storage. Workflows 2 and 3 (Google Drive sharing, and players merging a Drive folder into one PDF) have not been started beyond experimental scripts. Nothing is covered by real automated tests. Several confirmed bugs affect split accuracy, error handling, and reliability.

## Architecture (as it stands)

| Piece | Location | Notes |
|---|---|---|
| React + Vite frontend | `band_pdf_manager/src/` | Auth0 login, upload, list files, download |
| Flask API (port 5002) | `band_pdf_manager/src/endpoints/pdf_endpoint.py` | Auth0 JWT check, upload → background queue, list, download |
| OCR / splitting | `pdf_page_titles.py`, `part_names.py`, `instruments.json` | PyMuPDF renders pages → Vision (or EasyOCR) → part names from the instrument families, keys and clefs in `instruments.json` → PyPDF2 split |
| Zipping | `zip_file.py` | Zips the split folder into `hosted_files/<user>/` |
| Google Drive | `drive_endpoint.py`, `download_file.py` | Standalone experiments, not wired into the API |
| AWS Amplify | `band_pdf_manager/amplify/` | Default scaffold (Cognito + Todo model), unused |
| Page resizing | `pdf_page_slicer.py` | Empty stub |

## Verified this session

| Check | Result |
|---|---|
| `npm run build` | ✅ Builds (291 kB JS) |
| `npm run lint` | ❌ 11 errors (unused vars, undefined names in `download_button.jsx`, unreachable code) |
| Python deps importable (Py 3.13, Flask 2.3.3, cryptography) | ✅ |
| `tests/pdf_page_titles_test.py` | ⚠️ Placeholder copied from the unittest docs (string tests). Tests nothing in the project. |
| Secrets in git history | ✅ None. `secrets/` has always been gitignored |
| GET `/auth_get_list` without a token | ❌ Returns **500**, not 401 (see bug B1) |
| `instrument_pages_to_slices(['tuba','tuba','euphonium'])` | ❌ Tuba gets page 0 only, and euphonium gets an empty slice (B3) |
| `text_to_instrument` on "French Horn" / "Bass Clarinet" | ❌ Matches 2 instruments each, so the page is assigned to the previous instrument (B4) |
| Upload response `(jsonify(...),)` | ❌ Flask raises `TypeError` → 500 (B2) |

Not tested: a full manual run through the browser, and OCR accuracy on real scores.

## Working (per commit history + code reading)

- Auth0 login/logout in the frontend, and the access token includes a custom email claim
- Backend verifies RS256 JWTs against Auth0's JWKS
- Upload is queued and processed on a background thread. Output goes to `hosted_files/<sanitized-email>/<name>.zip`
- The list endpoint returns only the current user's files
- Download (from the file-list buttons) fetches the user's zip with the token

## Bugs

### Backend — `pdf_endpoint.py`
- **B1 — `app` is created twice.** `app = Flask(__name__)` is called again at ~line 162, after `CORS(app)` and `@app.errorhandler(AuthError)`. So the routes live on the second app, which has neither. Every auth failure becomes a 500, and the `flask_cors` config does nothing (which is why CORS headers are added by hand everywhere).
- **B2 — Upload returns an invalid response.** The trailing comma in `response=jsonify({...}),` makes it a 1-tuple, so Flask raises `TypeError` → 500. The file is already saved and queued by then, so processing still happens, but the UI shows "❌ File upload failed!". `downloadLink` also contains a literal JS template string (`${outputFilePath}`).
- **B5 — Any processing error kills the worker thread for good.** `process_queue` has no try/except. One bad PDF, and later uploads queue silently forever.
- **B6 — Invalid uploads can crash.** The missing-file or empty-filename paths call `flash()` with no `secret_key`, and they `redirect` an API call. A disallowed extension returns `None` → 500.
- **B7 — Uploads collide.** Uploads are saved to the process cwd under the original filename, and split output goes to `./<name>/`. Two users uploading the same filename overwrite each other. Source PDFs and split folders are never cleaned up.
- **B8 — Paths depend on the cwd.** `PDF_FOLDER` is a hard-coded absolute Windows path, but `process_pdf` and `auth_get_list` use a relative `hosted_files`. The server only works when started from `src/endpoints/`.
- **B9 — `@cross_origin` sits above `@app.route`,** so it has no effect (route registers the undecorated function).
- `ALLOWED_EXTENSIONS` accepts txt/png/jpg/gif, but the pipeline only handles PDF. No `MAX_CONTENT_LENGTH`.
- `_request_ctx_stack` is deprecated and removed in Flask 3 (why Flask is pinned to 2.3.3). Use `flask.g` instead. `g = payload[...]` in the decorator only sets a local variable.
- `handle_preflight` compares `method.lower == 'options'` (the method object, never true). It's unused.
- The JWKS is fetched over the network on every request (no caching).
- Leftover debug `print`s, including the full JWKS and access token logging in the frontend.

### Splitting — `pdf_page_titles.py`
- **B3 — Pages get dropped.** `slice(first, last)` excludes the stop page, so the last page of every part is lost and single-page parts come out empty. `images[0:max_pages]` with the default `max_pages=-1` also skips the last page of the score.
- **B4 — Substring matching misfires.** "French Horn" matches `french horn` + `horn`, "Bass Clarinet" matches `clarinet` + `bass clarinet`, and the same goes for Bass/Piccolo/Contrabass variants. A page with >1 match is assigned to the *previous* instrument. The same happens if the instrument name appears twice on a page (header + footer).
- Parts are grouped by instrument only, so Trumpet 1/2/3 merge into one file. That goes against README goal 1. Non-contiguous pages for one instrument are merged via min/max, which also pulls in the pages in between.
- Leading pages before any instrument is found get instrument `''` → files like `_.pdf` (seen in `hosted_files/_tuba.pdf` etc.).
- `easyocr.Reader(['en'])` is constructed **per page**, which reloads the model each time. That's very slow. Create it once.
- Every page is rendered at 4× zoom and held in memory before OCR. Big scores will use a lot of RAM.
- Writes `log.txt` to the cwd on every run.

### Other Python
- `zip_file.py`: archive entries keep the full source path. `".\\Py\Backup"` is an invalid escape (SyntaxWarning), and the module-level globals are unused.
- `drive_endpoint.get_creds`: checks `token.json` but loads `secrets/token.json`, and only returns inside the "not valid" branch (returns `None` when the token is valid). `download_file` writes `file.pdf` only in the error branch with `file=None`. `search_folders` builds `question` as a tuple (trailing comma). The scope `drive.metadata.readonly` cannot download file contents.
- `download_file.py`: ignores its `creds` argument, and `file.getvalue()` crashes on error.
- `requirements.txt`: `crypto` should be `cryptography` (needed by `RSAAlgorithm.from_jwk`). `frontend` is a stray package (a symptom of the wrong `fitz` install). Versions are unpinned except Flask. The stray empty file `src/endpoints/2.3.3` is a leftover from an unquoted `pip install flask==2.3.3`-style command.

### Frontend
- **`App.jsx` imports `./components/Get_available_files_button`, but the file is `get_available_files_button.jsx`.** This works on Windows only and will break on a Linux build or host.
- **`download_button.jsx` is dead and broken.** It's not imported, has no export, `getAccessTokenSilently`/`filename` are undefined, and it points to port 3000. The uncommitted change to `fetch(url, body, config)` makes it worse (`fetch` ignores the 3rd argument, and `response.data` doesn't exist). Recommend reverting and deleting it.
- **File list rendering:** `react-window` is given `itemCount={1000}`, and `AllRows` ignores `index`/`style`, so every visible row renders the entire file list. `AutoSizer` needs a parent with an explicit height. A missing `key` on fragments triggers a React warning.
- The "Get List" (no-auth) button calls the auth-only endpoint without a token and always fails.
- `Profile.jsx` calls the Auth0 **Management API** with the user's token and runs before login (`user.sub` undefined). The app uses the Management API audience as its own backend's audience. It should register a dedicated Auth0 API, and replace the placeholder claim namespace `https://my-app.example.com/email`.
- API base URL `http://127.0.0.1:5002` and the Auth0 domain/client ID are hard-coded in several files. They should move to `import.meta.env`.
- There's no upload → "processing" → "ready" status, so the user must click "Get List" manually after an unknown delay.
- Login and logout buttons are always both visible, and the upload UI shows while logged out.
- The page title is still "Vite + React", and `band_pdf_manager/README.md` is the Vite template.
- `aws-amplify` and the `amplify/` backend are unused. The scaffold's Todo model allows guest CRUD and Cognito duplicates Auth0. Decide whether to keep it.

## Next steps (suggested order)

1. **Stabilise the backend:** remove the duplicate `Flask()` (B1), fix the upload response (B2), wrap the worker in try/except with logging (B5), return JSON errors instead of `flash`/`redirect` (B6), and make paths relative to the module file (B8).
2. **Fix the split correctness bugs:** inclusive page ranges (B3), longest-match / de-duplicated instrument detection (B4), and create the OCR reader once.
3. **Add real tests** for `text_to_instrument`, `pdf_to_instruments` → slices, and `pdf_splitter` with a tiny generated PDF, plus Flask test-client tests for the auth/list/download/upload status codes. The probes in this report are a good starting set.
4. **Isolate uploads per user/job:** save to a temp dir per job, clean up afterwards, and add a job-status endpoint that the UI can poll.
5. **Clean up the frontend:** fix the import casing, delete `download_button.jsx`, fix the list rendering, add env config, and make the UI auth-aware. Get `npm run lint` to 0.
6. ~~**Auth0:** create a dedicated API audience, proper scopes and a claim namespace.~~ Replaced by Google login through Firebase Authentication.
7. **Part numbers:** detect "Trumpet 2" vs "Trumpet 3" (README goal 1).
8. **Page sizing:** implement `pdf_page_slicer.py` (A4 resize / 11×17 split).
9. **Google Drive workflows (README goals 2 & 3):** fix `get_creds`, use the `drive.readonly` scope, and implement `download_folder_contents` and merge-to-one-PDF. Then add API endpoints.
10. **Deployment:** decide on Amplify vs other hosting, pin `requirements.txt`, and move off the deprecated `_request_ctx_stack` so Flask 3 is possible.

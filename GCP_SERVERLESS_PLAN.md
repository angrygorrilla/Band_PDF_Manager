# Plan: Host Band PDF Manager on Google Cloud, Serverless

_Written 2026-12-06. Builds on the librarian review step ([REVIEW_SPLIT_PLAN.md](REVIEW_SPLIT_PLAN.md))._

## Goal

Run the app on the internet for a handful of librarians, at close to $0 a month, with nothing to look after when nobody is using it. Expected use: 1 librarian, 2–3 scores a month.

Google Cloud fits best: the app already depends on Google for Drive, Cloud Run takes the OCR container as it is, and Cloud Run allows long OCR runs (up to 60 minutes per request).

## Decisions (2026-12-06)

- **Region:** us-east1.
- **Addresses:** the free `*.web.app` and `*.run.app` ones for now. A custom domain can come later.
- **Deploying:** a `deploy` script run by hand.
- **Cloud Vision first (G0).** Try Google Cloud Vision for the text before building anything else. If it reads real scores as well as EasyOCR, PyTorch and EasyOCR leave the app, and the architecture below gets simpler: see [If Vision is adopted](#if-vision-is-adopted).
- **Vision adopted (later the same day).** Vision read three real scores (Humoreske, Randy Standy Stand Tunes, Three Star Polka) in 10–15 seconds each, with the headers read correctly. It is now the app's OCR and the default (branch `cloud-vision`). **EasyOCR stays in the code, unchanged, as an alternate route** (`BPM_OCR=easyocr`): it works on a development machine with no Google account, but it is not deployed. The rest of this plan follows [If Vision is adopted](#if-vision-is-adopted).

## Target architecture

```
Browser ──► Firebase Hosting (React build)
   │
   ├──► Cloud Run "api" (Flask, small, no OCR libraries)
   │        │  Firestore: jobs, Google accounts
   │        │  Cloud Storage: score PDFs and page images while a job waits for review
   │        └─► Cloud Tasks queue ──► Cloud Run "worker" (OCR, split, upload to Drive)
   │
   └──► Cloud Storage, directly (score upload through a signed URL)

Cloud Scheduler (hourly) ──► api /internal/cleanup
Secret Manager: Google OAuth client, token encryption key
```

| Today (one server) | On Google Cloud |
|---|---|
| Vite dev server | **Firebase Hosting** serves `npm run build` |
| Flask on port 5002 | **Cloud Run service `api`**: gunicorn, 512 MiB, scales to zero |
| In-memory queue + worker thread | **Cloud Tasks** queue calling **Cloud Run service `worker`** (`/tasks/read`, `/tasks/save`) |
| SQLite file | **Firestore** (Native mode) |
| `work/<job>/` on local disk | **Cloud Storage** bucket, `work/<job>/score.pdf` and `work/<job>/pages/<n>.png` |
| Hourly cleanup thread | **Cloud Scheduler** calling `/internal/cleanup`, plus a bucket lifecycle rule |
| Restart recovery (`recover_jobs`) | Cloud Tasks retries, plus the cleanup marking stuck jobs as failed |
| `src/endpoints/secrets/` | **Secret Manager**, mounted as files |

### If Vision is adopted

_Adopted 2026-12-06: this is the architecture to build. The diagram and table above show the EasyOCR version; read `worker` as a route of `api`._

Reading a page becomes one HTTP call to Vision, so the worker no longer needs PyTorch, EasyOCR or a large container:
- **One small container image and one Cloud Run service.** The worker routes (`/tasks/read`, `/tasks/save`) live in the `api` service, and Cloud Tasks calls that same service. There is no `worker` service.
- No model to load, so no slow first start. A 30-page score reads in well under a minute.
- Section 4 below (building a fast-starting OCR container) is no longer needed.
- Cloud Tasks stays: reading still takes longer than a browser should wait, and it keeps retries and the "only once" rules in one place.
- The service account needs access to the Vision API. Nothing else changes.

## Things that must change

### 1. Uploads go straight to Cloud Storage
Cloud Run rejects request bodies over **32 MiB**, but scanned scores can be larger (the app allows 100 MB today). So the upload becomes three steps:
1. `POST /jobs` with the filename creates the job and returns a short-lived **signed upload URL**.
2. The browser `PUT`s the PDF to that URL.
3. `POST /jobs/<id>/uploaded` checks that the file is there and is a PDF, then queues the **read** task.

The uploader shows the same progress as now. A job whose file never arrives is removed by the cleanup.

### 2. Job storage moves behind a small interface
`db.py` already has a narrow set of functions (`create_job`, `get_job`, `list_jobs`, `update_job` with `from_status`, the Google account functions, and the cleanup queries). Add a Firestore version with the same functions:
- `update_job(..., from_status=...)` becomes a Firestore transaction, so "only one save" still holds.
- `list_jobs` and the cleanup queries need two composite indexes (`auth0_sub` + `created_at`, `status` + `updated_at`).
- `BPM_STORE=sqlite|firestore` picks one. **Local development keeps SQLite.**

The work folder gets the same treatment: a `files` module with local-disk and Cloud Storage versions (save the score, save and read page images, delete a job's files).

### 3. The queue becomes Cloud Tasks
- `api` creates a task (`kind`, `job_id`) with an OIDC token for the worker's service account. `worker` only accepts calls from Cloud Tasks.
- Cloud Tasks waits **up to 30 minutes** for an HTTP task. At 3–5 seconds a page, that covers scores of several hundred pages.
- **Tasks can run twice** (a retry after a timeout). Both tasks start with a conditional status change (`queued → reading`, `splitting` claimed once), so a repeated task stops at once.
- **2 attempts at most.** A job stuck in `reading`, `splitting` or `uploading` for over an hour is marked as failed by the cleanup, with the same message as a restart gives today.
- `worker`: concurrency 1, 2 vCPU, 4 GiB, **maximum 2 instances**, which also caps the cost.

### 4. The OCR container is built to start fast

_Not needed now that Vision is the OCR. Kept for the EasyOCR alternate route, in case it is ever deployed._
- Install PyTorch's **CPU-only** build. The default build pulls in GPU libraries and makes the image several GB bigger.
- **Bake the EasyOCR model files into the image.** Otherwise every cold start downloads them.
- The first score after a quiet spell still waits roughly 20–60 seconds while the container and model load. That is acceptable because reading runs in the background.

### 5. Cleanup
- Cloud Scheduler calls `/internal/cleanup` hourly with an OIDC token. It expires review jobs after 14 days and fails stuck jobs, as now.
- A bucket **lifecycle rule deletes anything under `work/` older than 15 days**, so files left by a lost task can't pile up.

### 6. Configuration and secrets
- The frontend already reads `VITE_API_BASE` and `VITE_GOOGLE_CLIENT_ID`. Move the Auth0 domain and client ID in `main.jsx` to env too.
- The backend already reads `FRONTEND_ORIGINS`, `BPM_DB_PATH` and `GOOGLE_CLIENT_SECRETS`. Add `TOKEN_KEY_PATH`, `BPM_STORE`, the bucket name, the queue name and the worker URL.
- Secret Manager holds `google_web_client.json` and `token_enc.key`, mounted as files into `api` and `worker`.
- **The current encryption key must not be reused.** Production gets a new key, and you connect Drive once again there. No data needs moving from the local database.

### 7. Outside Google Cloud
- **Auth0:** add the production URL to the allowed callback, logout and web origins.
- **Google OAuth client:** add the production URL to the authorised JavaScript origins (the popup code flow needs it).
- **Publish the OAuth app.** In Testing mode, Drive access expires every 7 days. `drive.file` is a non-sensitive scope, so publishing needs brand verification only, not a security assessment.

## Cost (one librarian, 2–3 scores a month)

Prices are from memory as of 2026: check the pricing pages before relying on them.

| Service | Use | Monthly |
|---|---|---|
| Firebase Hosting | a few MB | $0 |
| Cloud Run (api + worker) | ~1,500 GiB-seconds for OCR; free tier is 360,000 | $0 |
| Firestore | a few hundred reads and writes | $0 |
| Cloud Storage | well under 1 GB, in a free-tier US region | $0 |
| Cloud Tasks, Cloud Scheduler | under 100 tasks, 1 job (3 are free) | $0 |
| Secret Manager | 2 secrets | $0 |
| Artifact Registry | ~1.5–3 GB of images with EasyOCR, ~0.2 GB with Vision; 0.5 GB is free | $0 with Vision, ~$0.10–0.30 without |
| Cloud Vision (if adopted) | ~90 pages; the first 1,000 a month are free, then $1.50 per 1,000 | $0 |
| Optional custom domain | | ~$1 |

**Guard rails:** a **$5 budget alert** on the billing account, maximum instances set on both Cloud Run services, and only the latest two images kept in Artifact Registry.

Region: **us-east1**, where the free tiers for Cloud Run and Cloud Storage apply.

## Steps

| Step | Contents | Done when |
|---|---|---|
| **G0 · Try Cloud Vision** | A Vision reader beside EasyOCR, picked by `BPM_OCR=easyocr\|vision`; a script that reads one score both ways and shows where the proposed splits differ; a Google Cloud project in us-east1 with the Vision API on | **Done.** Vision is the default OCR; EasyOCR is kept unchanged as the alternate route (`BPM_OCR=easyocr`). The full side-by-side comparison was stopped once Vision was chosen; the Vision results showed the part-matching rules needed work, done on branch `part-rules` |
| **G1 · Containers, still local** | One Dockerfile, no torch: split `requirements.txt` so EasyOCR and PyTorch install only for the alternate route. Gunicorn, all settings from env, `TOKEN_KEY_PATH` | The container runs locally with Docker against SQLite and local disk, reads pages with Vision, and the full flow works as it does now. **Done (2026-12-06, branch `serverless-g1`).** The image is 430 MB, with no PyTorch. Run locally in test mode, it read Humoreske (31 pages, the recorded answers matched on Linux, no quota used), showed the review screen and saved 11 parts and the full score to Drive. See [Running the container locally](#running-the-container-locally). The image and the development venv later moved to Python 3.14, which Google's libraries support; 3.15 was not chosen because EasyOCR's pyclipper has no ready-built 3.15 version |
| **G2 · Storage interfaces** | `db` and `files` with a local version and a Google Cloud version; Firestore indexes; tests run against the Firestore emulator and a fake bucket | All current tests pass with each version. **Done (2026-12-07, branch `serverless-g2`)**: see [SERVERLESS_PROGRESS.md](SERVERLESS_PROGRESS.md) |
| **G3 · Direct uploads** | Signed upload URL, `POST /jobs/<id>/uploaded`, uploader changes, removal of uploads that never arrive | An upload over 32 MiB works locally against a real bucket. **Done in code (2026-12-07, branch `serverless-g3`)**; the real-bucket check waits for G5: see [SERVERLESS_PROGRESS.md](SERVERLESS_PROGRESS.md) |
| **G4 · Cloud Tasks and cleanup** | Worker HTTP endpoints with OIDC checks, task creation, runs that are safe to repeat, cleanup endpoint, stuck-job sweep | A repeated task does nothing, and a killed worker leaves a failed job, not a stuck one. **Done in code (2026-12-07, branch `serverless-g4`)**: see [SERVERLESS_PROGRESS.md](SERVERLESS_PROGRESS.md) |
| **G5 · Deploy** | Project, APIs, service accounts with only the roles they need, Secret Manager, bucket and lifecycle rule, queue, scheduler, Firebase Hosting, Auth0 and OAuth URLs, budget alert, a `deploy` script | A real score goes from upload through review to Drive on the production URL. **Script written (2026-12-07, branch `serverless-g5`)**: [deploy/deploy.py](deploy/deploy.py), not yet run against the project; the steps left to do by hand are in [SERVERLESS_PROGRESS.md](SERVERLESS_PROGRESS.md) |

## Running the container locally

_Step G1. Docker Desktop must be running._

```powershell
docker build -t band-pdf-manager .
```

Then run it in place of the Flask dev server, on the same port, so the Vite frontend works unchanged. It uses your development secrets (read-only), your gcloud Application Default Credentials for Vision, and a Docker volume for its database and work folders:

```powershell
docker run --rm -p 5002:8080 -v bpm-data:/var/bpm/data -v bpm-work:/var/bpm/work -v "${PWD}\band_pdf_manager\src\endpoints\secrets:/var/bpm/secrets:ro" -v "${env:APPDATA}\gcloud:/home/bpm/.config/gcloud:ro" -e BPM_VISION_PROJECT=band-pdf-manager -e BPM_VISION_MODE=recorded -e "FRONTEND_ORIGINS=http://localhost:5173,http://127.0.0.1:5173" band-pdf-manager
```

- `BPM_VISION_MODE=recorded` uses the recorded answers for the test scores, so no quota is used. Leave it out to call Vision for real.
- The container starts with an empty database, so connect Google Drive again in the app.
- Settings the container reads: `PORT`, `FRONTEND_ORIGINS`, `BPM_GCP_PROJECT`, `BPM_ALLOWED_EMAILS`, `BPM_ADMIN_EMAILS`, `BPM_DB_PATH`, `BPM_WORK_DIR`, `BPM_SECRETS_DIR`, `GOOGLE_CLIENT_SECRETS`, `TOKEN_KEY_PATH` (when set, the key must exist: none is generated), `TOKEN_ENC_KEY`, `BPM_OCR`, `BPM_VISION_MODE`, `BPM_VISION_PROJECT`, `BPM_VISION_MONTHLY_PAGES`, `BPM_GCP_PROJECT`.
- The frontend build reads `VITE_API_BASE`, `VITE_GOOGLE_CLIENT_ID`, `VITE_FIREBASE_API_KEY` and `VITE_FIREBASE_PROJECT` (see `band_pdf_manager/.env.example`).

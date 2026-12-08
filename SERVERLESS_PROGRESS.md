# Serverless hosting: progress and checks before merging

_Started 2026-12-07. The steps are in [GCP_SERVERLESS_PLAN.md](GCP_SERVERLESS_PLAN.md). Each step is on its own branch, made from the one before, so merge them in order: `serverless-g2` → `serverless-g3` → `serverless-g4` → `serverless-g5`._

Nothing in these branches has created or changed anything in the Google Cloud project. Every check that needs real Google Cloud resources is listed below as a manual check.

## G2 · Storage interfaces (branch `serverless-g2`)

**Done.**

- **Database:** `db.py` keeps its functions. With `BPM_STORE=firestore`, they are replaced by the ones in `db_firestore.py`, so the rest of the app doesn't change.
  - Documents mirror the SQLite tables: `google_accounts/<auth0_sub>`, `jobs/<id>` and `vision_usage/<month>`.
  - "Only one save" and the monthly Vision limit use Firestore transactions.
  - [firestore.indexes.json](firestore.indexes.json) holds the two composite indexes the job queries need.
- **Files:** `job_files.py` keeps a job's score and page images. Set `BPM_FILES=local` (the default) for folders under `BPM_WORK_DIR`, or `BPM_FILES=gcs` for `work/<job>/…` in the bucket named by `BPM_BUCKET`.
  - The worker reads and splits inside `workspace(job_id)`. With Cloud Storage, that's a temporary copy of the score, and the page images are uploaded once reading succeeds.
- **Development:** this PC still uses SQLite and local folders. Nothing changes unless those settings are given.

**Tested:**
- All 189 backend tests pass on SQLite.
- The same 189 pass against the Firestore emulator, using `band_pdf_manager/tools/test_with_firestore.py`, which runs Google's emulator image in Docker. One SQLite-only test is skipped there. `tests/test_store.py` checks that the run really used Firestore.
- `tests/test_job_files.py` runs the same file tests against local folders and an in-memory bucket.
- The container image builds (462 MB) and loads both Google versions.

**Manual checks before merging:**
- [ ] None needed to merge: development is unchanged. Real Firestore and a real bucket are first used in G3 and G5. Those checks are listed there.

**Notes:**
- The Firestore emulator from the Google Cloud CLI needs Java 25 or newer, and this PC has Java 22. That's why the test tool uses Docker by default. `gcloud components install cloud-firestore-emulator` was run on this PC, but it's only needed with `BPM_EMULATOR=gcloud`.

## G3 · Direct uploads (branch `serverless-g3`, made from `serverless-g2`)

**Done in code.** A score now goes up in three steps, so a big scan never passes through Cloud Run (which refuses requests over 32 MiB):

1. `POST /jobs` with `{filename, size}` creates the job in a new status, `awaiting_file`, and says where to send the PDF.
   - With Cloud Storage (`BPM_FILES=gcs`), that's a signed URL to the bucket, valid for 15 minutes.
   - Locally, it's `PUT /jobs/<id>/file` on the API.
2. The browser sends the PDF there with a `PUT`, and the uploader shows the percentage sent.
3. `POST /jobs/<id>/uploaded` checks that the file arrived, starts with `%PDF-` and isn't over `BPM_MAX_UPLOAD_MB` (default 100). Then it queues the read.

**Other changes:**
- A file that isn't a PDF, or is too big, fails the job and is deleted.
- The hourly cleanup fails uploads still waiting after an hour ("The PDF never finished uploading").
- The old one-request upload (`POST /`) still works, for small files.
- On Cloud Run, signed URLs are made through the IAM API with the service's own access token, because its credentials hold no private key.

**Tested:**
- 223 backend tests pass on SQLite and on the Firestore emulator. That includes the whole flow with the files in an in-memory bucket: start, send, uploaded, read, page images, save to (fake) Drive, then the bucket emptied.
- 62 frontend tests pass, including the uploader's two targets, its progress and its error message, and `putFile`.

**Manual checks before merging:**
- [x] **Upload in the browser, locally:** done 2026-12-07 with Humoreske on `serverless-g5` (test mode). The browser used the three steps (`POST /jobs` 201, `PUT /jobs/<id>/file` 200, `POST /jobs/<id>/uploaded` 202). The score was read, the review screen showed the pages, and saving put 11 parts and the full score in Drive. Locally the file goes up too fast to watch the percentage; the frontend tests cover it.
- [x] **A real bucket, normal size:** 2026-12-08 on the hosted app, Humoreske went straight to the bucket by its signed URL (`POST /jobs` 201, then `/uploaded` 202, with no `PUT` through the API). The first try failed (500): the storage client's token is scoped to Cloud Storage only, and the IAM signing API refused it. Signing now uses its own cloud-platform credentials (commit c3b13f6).
- [ ] **A real bucket, over 32 MiB:**
  - Upload a score over 32 MiB on the hosted app.
  - This needs the bucket's CORS rule, which lets the site's address send `PUT` with `Content-Type`. The G5 deploy script sets it.
  - It also needs the API's service account to have `roles/iam.serviceAccountTokenCreator` on itself, to sign URLs. The G5 deploy script grants it.

**Notes:**
- A signed URL can't be made with your own gcloud login (user credentials can't sign). So `BPM_FILES=gcs` on this PC needs a service account key or impersonation. On Cloud Run, it works as described above.

## G4 · Cloud Tasks and cleanup (branch `serverless-g4`, made from `serverless-g3`)

**Done in code.** With `BPM_QUEUE=cloudtasks`, the API hands each task to Cloud Tasks (`task_queue.py`, through the Cloud Tasks REST API) in place of the in-memory queue.

- **How a task runs:** Cloud Tasks calls the same service back at `POST /tasks/read` or `POST /tasks/save`. It sends `{"job_id"}` and a Google-signed OIDC token for `BPM_TASKS_INVOKER`, with `BPM_SERVICE_URL` as the audience. The routes refuse anything else, an Auth0 login included.
- **Safe to repeat:** each task first claims its job (`queued → reading`, `splitting → uploading`). A repeated task finds the job taken, does nothing, and leaves its files alone.
- **The reply:** the route answers 200 once the task has run, even if the job failed, because the failure is recorded on the job. So Cloud Tasks only retries a run that was cut short.
- **Cleanup:** Cloud Scheduler calls `POST /internal/cleanup`, with the same token check. The cleanup now also fails any job stuck in `queued`, `reading`, `splitting` or `uploading` for over an hour ("Something stopped this job before it finished"). That covers a lost task or a stopped instance.
- **On Cloud Run:** a new instance starts no worker thread and no cleanup timer, and doesn't fail other jobs as a restart would, because other instances may be mid-task.
- **Development:** unchanged. `memory` is the default.

**Settings for Cloud Tasks:** `BPM_QUEUE=cloudtasks`, `BPM_TASKS_QUEUE` (`projects/<p>/locations/us-east1/queues/<name>`), `BPM_SERVICE_URL` and `BPM_TASKS_INVOKER`.

**Tested:**
- 242 backend tests pass on SQLite and on the Firestore emulator. That includes a full upload → read → review → save through the task routes, a repeated read and a repeated save, refused callers, stuck jobs, and no threads in Cloud Tasks mode.
- The image starts in Cloud Tasks mode with no worker thread, and refuses a task call without a token (403).

**Manual checks before merging (after G5 has deployed):**
- [x] **A real task:** 2026-12-08, Cloud Tasks called `POST /tasks/read` (200, 31 pages read) and `POST /tasks/save` (200, 11 parts to Drive). Google's real OIDC token passed `caller_allowed`.
- [ ] **A retry:** in Cloud Tasks, use "Force run" on a finished task (or create a copy). The job must not change.
- [x] **The scheduler:** its first hourly run, 2026-12-08 02:00 UTC, logged `POST /internal/cleanup` 200 from Google-Cloud-Scheduler.

## G5 · Deploy (branch `serverless-g5`, made from `serverless-g4`)

**Done in code, not run.** [deploy/deploy.py](deploy/deploy.py) sets up the project and deploys the app. Each step checks what already exists, so it's safe to run again. `--dry-run` prints every command and runs nothing.

- **`setup`** (once, and after changing it):
  - Turns on the APIs.
  - Makes two service accounts: `bpm-api`, which the API runs as, and `bpm-tasks`, which Cloud Tasks and Cloud Scheduler sign their calls as.
  - Gives `bpm-api` only the roles it needs: Firestore, its bucket, creating tasks, acting as `bpm-tasks`, signing URLs as itself, reading its two secrets, and writing metrics.
  - Creates Firestore (native, `us-east1`) and the indexes from [firestore.indexes.json](firestore.indexes.json).
  - Creates the bucket `<project>-jobs`: private, deletes anything under `work/` after 15 days, and lets the site send `PUT` uploads (CORS).
  - Creates the secrets through stdin, so neither appears on a command line:
    - `bpm-google-client`, from this PC's `google_web_client.json`;
    - `bpm-token-key`, a **new** key made on the spot. Production never uses this PC's key.
  - Creates the image repository (keeps the newest 2 images) and the task queue (2 tries a task, 2 at a time).
- **`deploy`** (each release):
  - Builds the image and pushes it, tagged with the git commit.
  - Deploys Cloud Run service `api` with: 1 CPU, 1 GiB, 30-minute timeout, 0 to 2 instances, the secrets mounted, and the Firestore, bucket and Cloud Tasks settings.
  - Sets `BPM_SERVICE_URL` once the URL is known, and lets `bpm-tasks` call the service.
  - Points the hourly `bpm-cleanup` schedule at `/internal/cleanup`.
  - Builds the frontend with that API URL and deploys it to Firebase Hosting ([firebase.json](firebase.json), [.firebaserc](.firebaserc)). `VITE_GOOGLE_CLIENT_ID` still comes from `band_pdf_manager/.env.local`.
- **`--test-mode`** deploys with `BPM_VISION_MODE=recorded`: only the recorded test scores can be read, and no Vision quota is used.

**Tested:** `deploy/test_deploy.py` checks the dry-run commands: roles, the bucket, secrets only through stdin, the queue, the Cloud Run settings, and the order of the steps. Run it with `.venv\Scripts\python -m unittest discover -s deploy`. The script has **not** been run against Google Cloud.

**Manual checks before merging:**
- [ ] Read through the output of `.venv\Scripts\python deploy\deploy.py all --dry-run` once, before the first real run.

## Before the first deploy, and after it

These can't be scripted, or need someone signed in.

**Before:**
- [ ] **Add Firebase to the project:** at console.firebase.google.com, "Add project" and pick `band-pdf-manager`. Hosting needs it.
- [ ] **Sign in:** `gcloud auth login` as a project owner, and `npx firebase-tools login`. Docker Desktop must be running. (gcloud needs `CLOUDSDK_PYTHON` pointing at Python 3.10 or newer: the system Python 3.8 is too old.)
- [ ] **Budget alert:** in Billing → Budgets, a small monthly budget (for example $10) with emails at 50%, 90% and 100%.
- [ ] **Disk space:** the image build needs a few GB free on C:.

**Run:**
- [x] `.venv\Scripts\python deploy\deploy.py setup`: run 2026-12-08 with no errors. Checked afterwards: the two service accounts and `bpm-api`'s roles, Firestore (native, `us-east1`) with both indexes building, the bucket (private, uniform access, 15-day `work/` rule, CORS for `PUT` from both site addresses), both secrets, the image repository with its cleanup policy, and the queue (running, 2 tries, 2 at a time).
- [x] Then `.venv\Scripts\python deploy\deploy.py deploy --test-mode` for the first try. It prints the API and site URLs at the end.
  - 2026-12-08, first run: the API is live at `https://api-eyzxgplcma-ue.a.run.app` in test mode. It refuses `/jobs` without a login (401) and the task and cleanup routes without Google's token (403). Its logs show no warnings. The hourly `bpm-cleanup` schedule is set.
  - The first attempt failed at Cloud Run because `gcloud.cmd` runs through `cmd.exe`, which split the settings at `|`. The settings now go in a file (`--env-vars-file`), and a test checks no `gcloud` argument holds `| ^ & < >`.
  - Publishing the site first failed ("resolving hosting target of a site with no site name"), because Firebase wasn't added to the project. After adding it (the project is on the Blaze plan, since billing is on), `.venv\Scripts\python deploy\deploy.py site` published it to `https://band-pdf-manager.web.app`. The Firebase CLI used the `gcloud` sign-in; no separate `firebase login` was needed.
  - Checked: the site loads, its code calls the Cloud Run API (not `127.0.0.1`), and the API allows the site's address (CORS preflight 200).

**After (with those URLs):**
- [x] **Auth0:** add `https://band-pdf-manager.web.app` to the application's Allowed Callback URLs, Allowed Logout URLs and Allowed Web Origins.
- [x] **Google OAuth client:** add `https://band-pdf-manager.web.app` to its Authorized JavaScript origins.
- [x] **OAuth consent screen:** published 2026-12-08, after filling in Branding (home page `https://band-pdf-manager.web.app`, privacy policy `https://band-pdf-manager.web.app/privacy.html`, which the site now serves).
- [x] **Connect Drive again** on the hosted app: it has a new token key, so it can't read this PC's saved connection.
- [x] **The whole flow:** 2026-12-08, Humoreske in test mode: uploaded to the bucket, read through Cloud Tasks (31 pages), reviewed, saved through Cloud Tasks (11 parts to Drive), and the bucket left empty.
- [ ] **Still open:** the G3 check over 32 MiB, and the G4 retry check.
- [x] **Live Vision:** deployed 2026-12-08 without `--test-mode` (revision `api-00006`, `BPM_VISION_MODE=live`, limit 1,000 pages a month). A real score was read on the hosted app after the part-rules deploy.

## Allow list (branch `allow-list`)

Until now any Auth0 login could use the hosted app, and so its Vision pages and storage. Now only the people on a short list can.

- **The list** is the secret `bpm-allowed-users`: one email address per line. It is not in the repository, so the addresses don't reach GitHub. Cloud Run mounts it at `/var/bpm/allow/allowed_users.txt` (`BPM_ALLOWED_USERS_FILE`).
- **Changing it:** `deploy.py allow` shows it; `deploy.py allow --add a@example.com --remove b@example.com` saves a new version. The API reads the file again at most once a minute.
- **The check** (`check_allowed` in `auth.py`) runs on every request with a login, after the token is verified:
  - an address not on the list gets 403 `not_allowed`;
  - so does an address Auth0 hasn't verified (403 `email_not_verified`), since anyone can sign up with an address they don't own. The Auth0 Action now adds an `email_verified` claim (README, step 2).
  - With `BPM_ALLOWED_USERS_FILE` set but the file unreadable, nobody gets in. With it unset (a developer's machine), anyone with a login does.
- **The page** asks `GET /me` once after login. A refused login sees why, its email address, and a Log out button, instead of the tools.
- `deploy.py deploy` stops if there is no list yet, since the API would refuse everyone.

**To turn it on:**
- [ ] Add the `email_verified` claim to the Auth0 Action, and deploy the Action.
- [ ] `deploy.py allow --add` with each address to let in.
- [ ] `deploy.py deploy`.
- [ ] Check: an address on the list gets in; another login sees the refusal page.

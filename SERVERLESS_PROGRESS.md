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
- [ ] **Upload in the browser, locally:** run the dev API and frontend, log in, and upload a test score (for example Humoreske). Check that the percentage climbs, the score is read, and the review screen opens. I couldn't log in to the app, so this wasn't run in a browser.
- [ ] **A real bucket (after G5 has created it):**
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
- [ ] **A real task:** an upload on the hosted app is read through Cloud Tasks. Its log shows `POST /tasks/read` with 200. This is the first time a real Google OIDC token meets `caller_allowed`.
- [ ] **A retry:** in Cloud Tasks, use "Force run" on a finished task (or create a copy). The job must not change.
- [ ] **The scheduler:** "Force run" the cleanup job in Cloud Scheduler, and check the log shows `POST /internal/cleanup` with 200.

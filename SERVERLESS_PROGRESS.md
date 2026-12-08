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

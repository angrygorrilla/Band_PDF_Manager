# To do

Working list for the developer. Unlike [ROADMAP.md](ROADMAP.md), nothing here is shown on the site's "What's next" page.

## Reading scores

- [ ] **Pages naming many instruments are probably the conductor score.**
  - Today `is_conductor_page` (`band_pdf_manager/src/endpoints/pdf_page_titles.py`) only catches the word "Conductor", "Full Score" or "Condensed Score", or 4 or more *abbreviated* staff labels ("Fl.", "Cl. 1-2", "Tpt. 1-2").
  - A full-score page with staff labels written out in full ("Flute", "Clarinet 1", "Trumpet") names many instruments, so it isn't taken for anyone's part. But it isn't proposed as Conductor either: it carries on the part before it.
  - Fix: count the distinct instruments a page names, as `text_to_instrument` finds them, together with the abbreviations. When there are several (try the same 4 as `STAFF_LABELS_FOR_A_SCORE`), propose the page as Conductor.
  - Keep the review screen's guess in step (`splitModel.js`), and test with a recorded score that has a full score at the front.

## Running the app

- [ ] **A dev branch and a test deployment**, so changes can be tried on Google Cloud before they reach the live site. Today `deploy.py` deploys whatever is checked out, from any branch, straight to the live app.
  - Branches: work goes into `dev` (or feature branches merged into it). `main` holds only what is live, and is merged from `dev` once tested.
  - A test environment beside the live one, in the same project to start with:
    - a Cloud Run service `api-test`, with `BPM_VISION_MODE=recorded` by default, so testing uses no Vision quota;
    - its own Firestore collection prefix and bucket folder (or its own bucket), so test jobs never mix with real ones;
    - a second Firebase Hosting site, such as `band-pdf-manager-test.web.app`, pointing at `api-test`;
    - its URL added to the Google OAuth client's origins, and to the authorized domains in Firebase Authentication.
  - `deploy.py`: an `--env test|live` option choosing the service, site and settings. Refuse to deploy to live from anything but `main`, with no uncommitted changes.
  - GitHub Actions (roadmap, "Finish going live"):
    - [x] run the tests on every pull request (`.github/workflows/ci.yml`);
    - [x] deploy `main` to live on merge, signing in to Google Cloud with Workload Identity Federation (no stored key);
    - [ ] publish each pull request's frontend to a Firebase preview channel;
    - [ ] deploy `dev` to test on every push, once the test environment exists. The Workload Identity provider trusts only `main` today; widen its condition (`provider_trust` in `deploy.py`) to let `dev` in.

- [ ] **Telemetry, so I can see when things fail.** The logs now say what failed in a form an alert can use ([README](README.md#when-something-fails)), but nothing tells me yet.
  - [x] Log a structured line for a job that fails: the job id, the step (upload, read, save) and the reason.
  - [x] Frontend errors: the browser reports uncaught errors and failed API calls to an endpoint that logs them, so problems seen only in the browser show up too.
  - [ ] Alerts in Cloud Monitoring, sent to me by email (these need the Cloud console):
    - a job that fails: a log-based metric, and an alert on it, with the filter `resource.type="cloud_run_revision" AND resource.labels.service_name="api" AND jsonPayload.event="job_failed"`. Add `AND severity>=ERROR` to leave out uploads that never finished or were the wrong kind of file;
    - errors in the browser: the same, with `jsonPayload.event="browser_error"`, and only when there are several, as one can be somebody's lost connection;
    - server errors (5xx) from the API;
    - Cloud Tasks retries giving up;
    - the cleanup job in Cloud Scheduler failing.
  - [ ] Watch the Vision pages used this month, with a warning before the 1,000 free pages run out.
  - [ ] A small dashboard: uploads, jobs done and failed, time to read a score, and Vision pages used.

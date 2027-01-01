# To do

Working list for the developer. Unlike [ROADMAP.md](ROADMAP.md), nothing here is shown on the site's "What's next" page.

## Reading scores

- [x] **Pages naming many instruments are probably the conductor score.**
  - A page is proposed as Conductor when it says so, or has 4 or more staff labels: abbreviated ("Fl.", "Cl. 1-2"), written out in full ("Flute", "Clarinet 1"), or a mix with at least 2 in full (`is_conductor_page` and `is_full_score_page` in `band_pdf_manager/src/endpoints/pdf_page_titles.py`).
  - The review screen calls a part started at such a page Conductor too. The recorded Randy Standy score, which has a full score at the front, tests the names in full.

## Bands

- [x] **Use the band list for concerts.** Players' addresses were typed into each section by hand. The band list says what each person plays, so a section can be filled from that.
- [x] **Move a band to another person's Drive**, for when its owner leaves. Another admin moves it to theirs, and the files are copied ([README](README.md#bands)).
- [x] **Delete a band**, and say what happens to its scores. They go to the Drive's trash a week later, and until then the band can be brought back ([README](README.md#bands)).

## Running the app

- [ ] **Set up the development and test sites' Google Cloud projects**, so changes can be tried before they reach the live site. The code is ready: Terraform builds both, `dev` and `test` deploy to them, and each has its own data, users and settings ([README](README.md#the-dev-and-test-sites)).
  - [ ] the one-time steps in the README, which need the project owner's login: development first, then test;
  - [ ] try the whole flow on the test site: log in, connect Drive, upload a new score twice (the second time should use no Vision pages), save it;
  - [ ] move the live project into Terraform too (`terraform import`), so all three are described in one place;
  - [ ] protect `main`, so that only a pull request can change it;
  - [ ] publish each pull request's frontend to a Firebase preview channel.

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

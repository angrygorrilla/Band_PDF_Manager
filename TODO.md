# To do

Working list for the developer. Unlike [ROADMAP.md](ROADMAP.md), nothing here is shown on the site's "What's next" page.

## Reading scores

- [ ] **Pages naming many instruments are probably the conductor score.**
  - Today `is_conductor_page` (`band_pdf_manager/src/endpoints/pdf_page_titles.py`) only catches the word "Conductor", "Full Score" or "Condensed Score", or 4 or more *abbreviated* staff labels ("Fl.", "Cl. 1-2", "Tpt. 1-2").
  - A full-score page with staff labels written out in full ("Flute", "Clarinet 1", "Trumpet") names many instruments, so it isn't taken for anyone's part. But it isn't proposed as Conductor either: it carries on the part before it.
  - Fix: count the distinct instruments a page names, as `text_to_instrument` finds them, together with the abbreviations. When there are several (try the same 4 as `STAFF_LABELS_FOR_A_SCORE`), propose the page as Conductor.
  - Keep the review screen's guess in step (`splitModel.js`), and test with a recorded score that has a full score at the front.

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

- [ ] **Telemetry, so I can see when things fail.** Today a failure only shows in the Cloud Run logs, if I go looking.
  - Alerts in Cloud Monitoring, sent to me by email:
    - a job that ends `failed`: log a structured line with the job id, the step (upload, read, save) and the reason, and alert on a log-based metric;
    - server errors (5xx) from the API;
    - Cloud Tasks retries giving up;
    - the cleanup job in Cloud Scheduler failing.
  - Watch the Vision pages used this month, with a warning before the 1,000 free pages run out.
  - A small dashboard: uploads, jobs done and failed, time to read a score, and Vision pages used.
  - Frontend errors: report uncaught errors and failed API calls from the browser to an endpoint that logs them, so problems seen only in the browser show up too.

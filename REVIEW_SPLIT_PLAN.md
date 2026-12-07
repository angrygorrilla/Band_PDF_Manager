# Plan: Let the Librarian Check the Split Before Saving

_Written 2026-12-06. Builds on [DRIVE_STORAGE_PLAN.md](DRIVE_STORAGE_PLAN.md), whose four phases are done._

UI mockup to validate: https://claude.ai/artifact/6o5W9LKbtSkv7gpzyxy42m (interactive: drag the dots, rename, split, skip).

![Review split UI mockup: score pages with a coloured part line on the left, parts list and files to save on the right](docs/mockups/review-split.png)

_Snapshot of the mockup taken 2026-12-06. The link above has the interactive version._

## Status (2026-12-06)

R1, R2 and R3 are built on the `review-split` branch, one commit each, plus a commit of review fixes. The open questions at the end were answered with the recommendations: always review, server PNGs, 14 days, and part numbers in R3.

- **Tested:** 120 backend tests and 52 Vitest tests pass, lint is clean, and the build works. Real OCR on a generated score stops with the expected proposal and page images. The review screen was checked in a browser against a faked API, in light and dark mode, including mouse dragging and the arrow keys.
- **Not yet tested:** a real upload through Auth0 and Google Drive. This needs your sign-in.
- **Beyond the plan:**
  - R3 part-number guessing runs in two places. OCR proposes "Trumpet 1" and "Trumpet 2" as separate parts. "Start a new part here" also names the new part from the scan of its page.
  - A page image that fails to load gets a **Try again** button.
  - Files on disk are numbered, so typed part names never reach the file system.

## Goal

Today the worker reads the score with OCR, splits it and uploads the parts in one go. Nobody can fix the split if OCR got it wrong. Add a review step in the middle:

1. **Read**: the worker runs OCR and turns it into a *proposed split*. It does not split the PDF yet.
2. **Review**: the librarian sees the original pages beside a coloured line that shows which part each page goes to. They drag the dots to move where a part starts, split a part in two, rename parts, and mark pages not to save.
3. **Save**: the worker splits the PDF using the librarian's split and names, then uploads to Drive as it does now.

This also covers README goal 1's "Trumpet 2 / Trumpet 3 separate": OCR still finds instruments only, but the librarian can split and name the parts by hand.

## The split, as data

A split is an ordered list of **segments** that covers every page exactly once, with no gaps or overlaps:

```json
{"page_count": 12, "segments": [
  {"name": "Unlabelled pages", "first": 1, "last": 1,  "skip": true},
  {"name": "Flute",            "first": 2, "last": 3,  "skip": false},
  {"name": "Trumpet 1",        "first": 6, "last": 7,  "skip": false},
  {"name": "Trumpet 2",        "first": 8, "last": 8,  "skip": false}
]}
```

- Pages are numbered from 1 in the API and the UI. They are converted to 0-based indexes only inside the splitter.
- Each segment boundary is one draggable dot in the UI, so the line UI and the data match one-to-one.
- **Segments with the same name** (ignoring case and spaces at the ends) become **one file**, with the pages in order. This keeps the "non-adjacent pages of one part" behaviour from the B3 fix.
- **`skip: true`** pages go into no part file, for example a cover page or a conductor's note. The full original score is always saved too.
- The proposal also keeps what OCR read on each page (for example `"Trumpet in Bb 1"`), so the UI can show why each part was suggested.

### From OCR to a proposal

Add a `propose_split(page_texts)` function to `pdf_page_titles.py`:

- Run `text_to_instrument` then `assign_instruments`, as now.
- Turn each run of the same instrument into one segment.
- Leading pages with no instrument become `Unlabelled pages`, with `skip` set to true.
- An instrument whose pages aren't next to each other produces two segments with the same name. They are merged back into one file at save time.
- Names are title-cased (`french horn` becomes `French Horn`).

### From an approved split to files

Add a `split_to_files(segments)` function that returns `[(name, [0-based page indexes]), …]`. It drops skipped segments and merges segments that share a name. That is exactly what `pdf_splitter(slices, names, …)` already takes. Drive files keep the `<Title> - <Name>.pdf` naming, and `bpm_instrument` becomes the librarian's name.

## Job statuses

```
queued → reading → review ─(librarian saves)→ splitting → uploading → done
                     │
                     └─(librarian cancels)→ cancelled        any step → error
review jobs left for 14 days → expired
```

- `processing` becomes `reading` (OCR) and `splitting`. Old `processing` rows are already `error` after a restart, so no data migration is needed.
- New columns on `jobs`: `page_count`, `proposed_split` (JSON), `final_split` (JSON), `reviewed_at`.

## Backend changes

### Worker
The worker now has two kinds of task on the same queue. Each task is `(kind, job_id)`.

| Kind | What it does |
|---|---|
| **read** | OCR, save `proposed_split` and `page_count`, render page images, set status `review`. The job folder is kept. |
| **save** | Turn `final_split` into files, split the PDF, upload to Drive, set status `done`, then delete the job folder. |

Error handling stays as it is now: messages written for the user, the folder deleted on error, and revoked Google access disconnects the account.

### Page images
While reading, the worker renders each page at about 1× zoom to `work/<job>/pages/<n>.png` with PyMuPDF. The worker already renders pages at 4× for OCR, so this is cheap.
- **Recommended:** serve these PNGs. No new frontend library is needed, and the browser never needs the whole PDF.
- **Alternative:** pdf.js in the browser, fed by the original PDF. It gives sharper zoom but adds a ~1 MB library and worker setup. Worth it only if librarians need to zoom into pages.

### Endpoints
All endpoints need auth and only work on the caller's own jobs. Anyone else's job gets 404.

| Endpoint | Purpose |
|---|---|
| `GET /jobs/<id>/split` | `{page_count, proposed_split, ocr_text_per_page}`. Returns 409 unless the status is `review`. |
| `GET /jobs/<id>/pages/<n>.png` | One page image. The frontend fetches it with the bearer token and shows it with `URL.createObjectURL`, because `<img src>` can't send the auth header. Lazy-loaded as pages scroll into view. |
| `PUT /jobs/<id>/split` | Body `{segments}`. Validates the split, saves it as `final_split`, sets status `splitting` and queues a **save** task. Returns the job. |
| `DELETE /jobs/<id>` | Cancel a job in `review`: status `cancelled`, folder deleted. |

**Validation for `PUT /jobs/<id>/split`:**
- Segments must be contiguous, in order, and cover pages 1 to `page_count`. Each segment covers at least 1 page.
- Every segment that isn't skipped needs a name.
- Names are trimmed and cleaned: whitespace collapsed, characters other than letters, digits, spaces and `- ( ) & , . ' #` removed, at most 80 characters.
- At least one segment must not be skipped.

If the split is invalid, the endpoint returns 400 with a message per problem. The UI shows these next to the part they're about.

### Restart and cleanup
- `recover_jobs` must **not** delete the whole `work/` folder any more. Jobs in `review` keep their folder and survive a restart.
- At startup, `queued`, `reading`, `splitting` and `uploading` jobs are still marked as failed.
- Also at startup, and every hour:
  - `review` jobs older than 14 days become `expired`, and their folders are deleted.
  - Folders under `work/` with no matching job in `review` are deleted.

## Frontend changes

- **`ReviewSplit.jsx`**, the screen in the mockup:
  - It opens when a job reaches `review`: straight after an upload finishes reading, or from a "Waiting for you to check" entry in the list.
  - Left side: page images, a coloured line per segment, and draggable dots at each boundary. Dots can also be moved with the arrow keys.
  - Each page has a "Start a new part here" button.
  - Right side: the parts list, where you can rename a part, choose not to save its pages, or join it with the part next to it. Below that are a preview of the files that will be saved, **Save to Google Drive**, **Undo my changes** and **Cancel this upload**.
- **`splitModel.js`**: plain functions for move boundary, split at page, join, rename, skip, and preview files. No React, so the drag logic can be unit-tested. Add Vitest for it; there are no frontend tests yet.
- **`SingleFileUploader`** treats `review` as "waiting for you", not as finished.
- **`FileList`** shows jobs waiting for review first, with a **Check parts** button.
- Colours: parts with the same name share a colour, because they become one file. Skipped pages show a dashed grey line.

## Steps

| Step | Contents | Done when |
|---|---|---|
| **R1 · Backend** | `propose_split`, `split_to_files`, two-step worker, new columns and statuses, the 4 endpoints with validation, page images, `recover_jobs` changes, expiry | Unit and API tests pass. A real upload stops at `review`, `GET /split` returns the OCR proposal, `PUT /split` with a hand-edited split produces those exact files in Drive, and a restart during `review` keeps the job. |
| **R2 · Review screen** | `splitModel.js` + Vitest, `ReviewSplit.jsx`, uploader and list changes | The full flow works in the app: upload, check and adjust, save, files in Drive. Dragging and the arrow keys both work, and lint is clean. |
| **R3 · Polish** | Expiry notice in the UI, unsaved-changes warning, lazy page images for long scores, guessing part numbers from OCR text ("Trumpet in Bb 2" suggests "Trumpet 2") | Agreed after the R2 review |

## Open questions for you

1. **Always review, or skip when OCR is confident?** Recommendation: always review for now, because every score is cheap to check. Later, add an "auto-save when every page was recognised" setting.
2. **Page images:** server PNGs (recommended) or pdf.js?
3. **Expiry:** 14 days for un-reviewed uploads?
4. **Part numbers:** in R1/R2 the librarian types "Trumpet 1" by hand. Should guessing numbers from the OCR text wait until R3?

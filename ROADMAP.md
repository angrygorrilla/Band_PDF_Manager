# Roadmap: what comes next

_Written 2026-12-08. The app is live at https://band-pdf-manager.web.app, on Google Cloud ([GCP_SERVERLESS_PLAN.md](GCP_SERVERLESS_PLAN.md), progress in [SERVERLESS_PROGRESS.md](SERVERLESS_PROGRESS.md)). The site's "What's next" page ([band_pdf_manager/public/roadmap.html](band_pdf_manager/public/roadmap.html)) is the short, player-facing version of this file: keep the two in step._

## Where things stand

- A librarian uploads a full score. Vision reads the part name on each page, and the app proposes a split. The librarian checks it on the review screen and saves one PDF per part to their Google Drive.
- **Instruments come from one data file**, `band_pdf_manager/src/endpoints/instruments.json`, read by the backend (`part_names.py`) and the review screen (`partNames.js`). It lists instrument families with the types in each ("Bass Clarinet" is a bass in the Clarinet family), each instrument's usual key, and which instruments have treble- and bass-clef parts. Parts are named `<instrument> [in <key>] [<clef>] [<number>]`, such as "Horn in E♭" or "Euphonium T.C. 2". The key and clef are shown only where they tell parts of one instrument apart. All parts of an instrument share its Drive folder.
- Text at the top of a page, top left most of all, counts more than text lower down when choosing a page's instrument. Live Vision answers give each line's position. The recorded test scores predate that, so they fall back to reading order (top of the page first) until they are recorded again.
- Not yet covered: sections, score order, abbreviations (Tpt, Tbn), and names such as "Drum Set" or "Aux. Percussion".
- **Concerts and sections** (the Concerts tab, `concerts.py`): the librarian makes a concert from saved scores, and lists each section's instruments and email addresses. "Update Drive" copies the parts to a folder per section and shares it with those people.
- In Drive, each score is one flat folder: the full score, plus `<score> - <part>.pdf` for each part.

## 1. Part grouping, more instruments, and part types (UI)

**Goal:** the librarian can say which parts belong together, use the instruments a band usually has, and mark what kind of part a file is.

### 1a. Grouping parts

- On the review screen, put the parts into **sections**, such as Flutes, Clarinets, Trumpets or Low Brass. Each section can be folded open or shut.
- Drag a part into a section, or start a new section from selected parts.
- When saving, the librarian chooses one of three layouts:
  - **Flat** (as today): one PDF per part.
  - **By section:** a subfolder per section, such as `Humoreske/Brass/Trumpet 1.pdf`.
  - **Combined:** one PDF per section with all its parts, for players who read from a shared book.
- On the home page, "Your scores" groups each score's parts by section.

### 1b. More instruments

- Extend the list with common band names it misses: Mellophone, Alto Clarinet, Contra-alto Clarinet, Baritone (horn), Low Brass, Drum Set, Auxiliary Percussion, Keyboard, Guitar, Conductor.
- Read the usual abbreviations: Tpt, Tbn, Euph, Bari Sax, B. Cl., Fl., Hn.

### 1c. Part types

- **Score types:** each file is marked as full score, conductor (condensed) score, or part.
- **Key and clef variants:** "Trumpet in B♭", "Horn in F", "Euphonium T.C." and "Euphonium B.C." are kept apart. The variant becomes part of the file name when the score has more than one.
- **Ensemble type** for each upload: concert band, jazz band, orchestra or marching band. It narrows which instruments to look for, and in what order to list them.

**Done when:** a score with "Low Brass", "Mellophone" and treble-clef and bass-clef Euphonium parts is read with no typing. Trumpets 1–3 can be saved as one "Trumpets" PDF.

## 2. A formal instrument hierarchy

**Goal:** replace the flat list with a single data model that recognition, grouping, ordering and naming all use.

### The model

| Level | Examples |
|---|---|
| Family | Woodwinds, Brass, Percussion, Strings, Keyboard |
| Section | Clarinets, Saxophones, Trumpets, Low Brass, Mallets |
| Instrument | B♭ Clarinet, Alto Saxophone, Trumpet, Euphonium |
| Variant (key / clef) | in B♭, in E♭, in F, treble clef, bass clef |
| Part | 1, 2, 3, Solo, Optional |

- Each node has a display name, aliases and abbreviations, and its position in **score order**: the order instruments are printed in a concert band or orchestra score.
- Store it as one data file, for example `instruments.json`. The backend reads it for OCR matching and file names; the frontend reads it for the review screen's lists, sections and suggestions. This replaces both `all_instruments` and the frontend's `baseName`.
- Leave room for each librarian's own names on top of the shared file (see "Your own names" under Blue sky).

### What it enables

- **Better matching:** the most specific name wins ("Bass Clarinet" over "Clarinet"), with abbreviations and keys understood.
- **Score order:** parts are listed and saved in the order a conductor expects, not alphabetically.
- **Sections for free:** 1a's sections come from the hierarchy, and can still be changed by hand.
- **Checks:** for example "this score has Trumpet 1 and 3 but no 2", shown as a hint in review.

### Steps

1. Write the model and the data file. Load it in both backend and frontend, with tests that today's flat list maps into it one-to-one.
2. Switch OCR matching (`pdf_page_titles.py`) to the hierarchy and its aliases, and test it against the three recorded scores.
3. Switch the review screen to the hierarchy: suggestions, sections, score order.

**Done when:** the hierarchy is the only list of instruments, all three recorded scores still read the same or better, and parts appear in score order.

## 3. Suggested additions

Not yet agreed: ideas to pick from, roughly in the order I'd do them.

1. **Finish going live**
   - Merge the serverless PRs in order.
   - Upload a scan over 32 MiB on the hosted app.
   - Run the tests on every pull request with GitHub Actions, and deploy from `main`.
2. **An instrument library view:** every part for one instrument across all scores, such as all Tuba parts. This is what players actually look for.
3. **A shared band library:** several librarians working on one library, in a shared Drive, with a choice of who can upload and who can only view.
4. **Batch upload:** several scores at once, each read in turn and waiting for review.
5. **Smaller things:**
   - a custom domain;
   - a usage page showing Vision pages left this month;
   - an export of the job history;
   - an accessibility pass: keyboard use and screen reader labels.

### Nice to have: review a saved score again

Reopen a saved score's split, fix it, and replace its files in Drive. Today, saving again makes a second folder. Also allow removing a score, and its folder, from the app.

Bookmarks would make this cheap, and help on their own:

- **Mark the PDFs with bookmarks:** each saved part PDF gets a bookmark with its part name, on its first page.
- **Save a complete score with bookmarks:** the full score saved to Drive gets one bookmark per part, at the page where it starts, so it can be navigated in any PDF reader. Today the full score is saved exactly as uploaded.
- **Check for bookmarks before OCR:** when a score is uploaded, look for part bookmarks first.
  - If they cover the pages, propose the split from them and skip Vision. That saves pages from the monthly 1,000.
  - If they don't, read the pages as now.
  - Either way, the librarian still checks the split.

Reviewing a saved score again then means opening its bookmarked full score from Drive: the split comes back from the bookmarks, with no new upload and no OCR.

## 4. Blue sky

Not part of this tool for now. Recorded so the design doesn't rule them out.

- **People and the part each plays:** sections have a list of addresses today, and everyone in one gets all its parts. Naming each person's part ("Trumpet 2") would let them be sent only that.
- **Your own names:** add an instrument the app doesn't know, and fix a name once so it's right next time.
  - **Custom instruments:** in review, a part name the app doesn't know is offered as a new instrument. Once confirmed, it's recognised from then on.
  - **Learn from corrections:** when the librarian renames an OCR result (for example "Trpt" → "Trumpet"), the app stores that alias. Future scans then get it right.
  - Open question: per librarian, or shared with everyone using the app?
- **Parts as attachments:** Google emails players a link to their section's folder today. Attachments would need a mail service of our own.

## Open questions

- **Grouping layout:** should the default be flat (as today), or by section?
- **Combined section PDFs:** are they needed, or is a folder per section enough?
- **Ensemble types:** which matter first? Concert band only, or jazz band and orchestra too?

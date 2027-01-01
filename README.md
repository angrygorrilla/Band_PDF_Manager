This project aims to make managing sheet music for bands easier. 

The intended workflows are as follows:

1. As a librarian, I want to upload a PDF of the entire score, which I want seperated into pages for each instrument/player (trumpet 2/trumpet 3 seperate)
2. As a librarian, I want to share the drive links for sections of musics to the players provided in a spreadsheet
3. As a player, I want to submit a google drive folder link and create 1 pdf with all of the relevent music for printing

## Setting up a development machine

The app has a React frontend (Vite, port 5173) and a Flask API (port 5002). People log in with their Google account, the app saves parts to each librarian's Google Drive, and Google Cloud Vision reads the page headers.

### What to install

- Git
- Python 3.14
- Node.js 22
- [Google Cloud CLI](https://cloud.google.com/sdk/docs/install) (on Windows, run it as `gcloud.cmd` if PowerShell blocks `gcloud.ps1`)
- Docker Desktop: only to run the API as a container (see [GCP_SERVERLESS_PLAN.md](GCP_SERVERLESS_PLAN.md))

### 1. Get the code

```powershell
git clone https://github.com/angrygorrilla/Band_PDF_Manager.git
cd Band_PDF_Manager
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
npm --prefix band_pdf_manager install
```

`requirements.txt` has everything the app needs. `requirements-easyocr.txt` adds EasyOCR and PyTorch, which are needed only for the offline OCR route (`BPM_OCR=easyocr`).

### 2. Set up logging in with Google

People log in with their Google account, through [Firebase Authentication](https://firebase.google.com/docs/auth) in the same Google Cloud project as the rest of the app. In the [Firebase console](https://console.firebase.google.com), open the project `band-pdf-manager` (or add Firebase to your own). Then:

1. **Turn on Google login:** **Authentication → Get started → Sign-in method → Google → Enable**. Leave every other method off.
2. **Allow your machine:** in **Authentication → Settings → Authorized domains**, add `localhost`. The project's `web.app` and `firebaseapp.com` addresses should already be there.
3. **Get the web API key:** in **Project settings → General → Your apps**, add a **Web** app if there is none, and copy `apiKey` from its configuration. Put it in `band_pdf_manager/.env.local` (copy `band_pdf_manager/.env.example`) as `VITE_FIREBASE_API_KEY`. The key isn't secret: every visitor's browser gets it.
4. Using a project of your own? Also set `VITE_FIREBASE_PROJECT` there, and start the API with the same project:
   ```powershell
   $env:BPM_GCP_PROJECT = "my-project"
   ```

This machine's API lets in any Google account, as a user (`BPM_ALLOWED_EMAILS=*` in `band_pdf_manager/config/development.env`). The live app has a list: see [Who can log in](#who-can-log-in).

Logging in and connecting Google Drive are separate steps, and can use different Google accounts.

### 3. Get the Google Cloud IDs (Drive and Vision)

In the [Google Cloud console](https://console.cloud.google.com), use the project `band-pdf-manager` or create your own. Then:

1. **Enable the APIs:** Google Drive API and Cloud Vision API (**APIs & Services → Library**). Vision needs billing turned on for the project, even though the first 1,000 pages a month are free.
2. **Set up the OAuth consent screen:** choose **External**, add the scope `.../auth/drive.file`, and add your Google account as a **test user**. While the app is in Testing, a Drive connection expires after 7 days; connecting again fixes it.
3. **Create an OAuth client:** go to **Credentials → Create credentials → OAuth client ID**, type **Web application**. Add the JavaScript origins `http://localhost:5173` and `http://127.0.0.1:5173`. No redirect URI is needed.
   - Download its JSON as `band_pdf_manager/src/endpoints/secrets/google_web_client.json`. The `secrets/` folder is gitignored, so it never gets committed.
   - Put its client ID in `band_pdf_manager/.env.local` as `VITE_GOOGLE_CLIENT_ID`.
4. **Let the API use Vision as you:**
   ```powershell
   gcloud.cmd auth application-default login
   ```
   ```powershell
   gcloud.cmd auth application-default set-quota-project band-pdf-manager
   ```
5. Optional: let the app add scores that are already in Drive. This makes the API key for Google's file picker, and prints the line to put in `band_pdf_manager/.env.local`. Without it, the button is not shown:
   ```powershell
   .venv\Scripts\python deploy\deploy.py picker-key
   ```
6. Optional: set up email alerts when the month's Vision pages pass 50% and 75% of the limit:
   ```powershell
   .venv\Scripts\python band_pdf_manager\tools\setup_vision_alerts.py --project band-pdf-manager --email you@example.com
   ```

The token encryption key (`secrets/token_enc.key`) is created on first use. Keep it: without it, saved Drive connections can't be read.

### 4. Start the system

Start the API in one terminal:

```powershell
.venv\Scripts\python band_pdf_manager\src\endpoints\pdf_endpoint.py
```

Start the frontend in another:

```powershell
npm --prefix band_pdf_manager run dev
```

Open http://localhost:5173, log in, click **Connect Google Drive**, and upload a score.

**Test mode:** the dev API loads `band_pdf_manager/config/development.env`, which turns on test mode (`BPM_VISION_MODE=recorded`). Vision's answers then come from recordings of three test scores (Humoreske, Randy Standy Stand Tunes and Three Star Polka), so testing uses no Vision quota. Any other score fails with a "Test mode" message. To read other scores with the real API, start the API after running:

```powershell
$env:BPM_VISION_MODE = "live"
```

**Bug reports:** anyone logged in can press **Report a problem** at the edge of the window. The report goes in the `bug_reports` table (SQLite here, Firestore when hosted) and its screenshot in a file beside it. Admins triage the reports in the app, from **Bug reports** at the bottom of the home page. To be an admin on this machine, start the API with your login's email address (separate several with commas):

```powershell
$env:BPM_ADMIN_EMAILS = "you@example.com"
```

It is only read while there is no admin yet. After that, use the **Users** page, beside **Bug reports**.

### When something fails

Two kinds of failure are logged under a name that doesn't change. On Cloud Run the logs are JSON, so each can be searched for, or alerted on, by its fields. On this machine they are ordinary lines in the API's terminal.

| `jsonPayload.event` | What happened | Other fields |
|---|---|---|
| `job_failed` | A score couldn't be uploaded, read or saved | `job`, `step` (`upload`, `read` or `save`), `reason`, `error` (the kind of exception) |
| `browser_error` | Something broke in a logged-in person's browser | `kind` (`error`, `api` or `upload`), `reason`, `source`, `method`, `path`, `status` (0: no answer), `code`, `browser` |

To see them in the Cloud console's Logs Explorer:

```
resource.type="cloud_run_revision" AND resource.labels.service_name="api" AND jsonPayload.event="job_failed"
```

The browser's reports leave out who sent them, and the API takes email addresses, links and login tokens out before logging them (`client_errors.py`). Anyone logged in can send one, so treat what they say as a hint.

### Running the tests

```powershell
.venv\Scripts\python -m unittest discover -s band_pdf_manager\tests
```

```powershell
npm --prefix band_pdf_manager test
```

To run the backend tests against Firestore instead of SQLite (needs Docker Desktop running):

```powershell
.venv\Scripts\python band_pdf_manager\tools\test_with_firestore.py
```

## Names and folders

The review screen has two choices about what is saved, under **Files that will be saved**:

- **Name of the piece** starts as the PDF's file name. It names the folder in Drive, the full score and every part.
- **Put every file in one folder** saves the parts beside the full score. Otherwise each section of the band gets a folder (Clarinets, Low Brass), as does any folder chosen for a part. `instruments.json` says which section each instrument is in. Parts that are no instrument, such as Conductor, stay beside the full score. A score saved before there were section folders has one for each instrument with several parts, and keeps them when it is changed.

Both can be changed later with **Change parts**. The app finds a score's parts by the tags it puts on each file in Drive (`bpm_job_id`, `bpm_kind` and `bpm_instrument`), never by the folder they are in, so "Your scores" and concerts work the same either way.

## Copies of a part

Publishers often put several copies of a part in one PDF, one for each player. The app saves one of each and counts the rest: "Your scores" shows `Flute 1 ×4`. The full score in Drive keeps every page, with a bookmark for each copy.

What decides is **the picture of the page**. The title, part name and page numbers aren't enough: a trombone part in bass clef and the same part in treble clef can share all three. A copy is left out only if each of its pages looks like a page that is saved, so no music is lost. Two things help when scans of a page are only nearly alike:

- the publisher's **list of parts** near the start ("4 - Flute 1"), if the part's pages divide into that many;
- **page numbers** that start again (1/3, 2/3, 3/3, 1/3…).

The list is never enough by itself: many PDFs have it but hold one of each part. Where it and the pages differ, the review screen says so. There, **Not a copy** and **This is another copy** correct what was found. The rules are in `band_pdf_manager/src/endpoints/copies.py`.

A score split from its bookmarks isn't checked for copies, unless this app made the bookmarks.

## Finding parts

"Your scores" lists each score's parts in score order (flutes first, percussion last), the order of `instruments.json`. **By instrument** shows every part for one instrument across all the scores instead, such as all the Tuba parts. When checking a split, the review screen says if a numbered part seems to be missing, such as a Trumpet 1 and 3 with no 2.

## Concerts and sections

> **Work in progress.** Concerts are new and still being worked on. The Concerts tab says so too.

On the **Concerts** tab, a **section** ("Trumpets") has the instruments it plays and a list of email addresses, and is kept for every concert. A **concert** ("Christmas 2026") has scores chosen from those saved in Drive. **Update Drive** then makes this, sharing each section's folder (view only) with its addresses, and having Google email them a link if you choose:

```
Band PDF Manager/
  Christmas 2026/
    Trumpets Christmas 2026/
      Humoreske - Trumpet 1.pdf    a copy; the score's own folder is never shared
```

People in a section get all its parts, unless you say which they play. Someone who plays "Trumpet 2" gets a folder of their own beside the section's, `Trumpet 2 Christmas 2026`, shared with everyone who plays it. In a score with a single trumpet part, they get that. If a score has trumpets but no Trumpet 2, the concert page says so.

**Fill from the band list**, in the section's form, adds everyone in the [band](#bands) who plays its instruments, and what each plays: someone down for "Trumpet 2" gets only that, and someone down for "Trumpet" gets every trumpet part. It only adds people to the form, for the admin to check and save, so:

- addresses and parts already there are never changed or removed, even if the band list says something else;
- someone added to the band later, or taken out of it, is not followed: fill again to add people, and take out by hand those who left;
- nothing is shared until **Update Drive**.

Sections and concerts are kept in the app's database, along with a record of what was made in Drive. Everything made is also tagged in Drive, so the two can be compared each time a concert is opened:

| What happened | What the app does |
|---|---|
| A folder or part was deleted in Drive | Asks whether to make it again or drop it. Nothing is updated until you answer |
| An update was cut short | The next update finds what was made and carries on |
| A score, section or address was removed in the app | The next update trashes its copies and ends that access |
| A concert was deleted but its folders were kept | **Look for old folders** can bring it back, or trash it |

Trashing a folder first ends its players' access, because Google lets people open shared files that are in the trash. The rules are in `band_pdf_manager/src/endpoints/concerts.py`.

## Uploading a zipped folder of parts

**Upload a score** also takes a `.zip` of a score that is already split, up to 100 MB and 200 files. The app reads the part each file is from its name and folder, as below, and shows them to check. The files are then saved to Drive the way a split score's are: `<score> - <part>.pdf` in the score's own folder, with a folder for each section of the band. No pages are read with Vision, and a full score is optional.

It is also the quick way to add a whole folder that is in Drive: right-click the folder, choose **Download**, and upload the zip. This makes new copies, while the next section leaves the files where they are. It needs no API key.

**Change parts** isn't offered for such a score, since there is no split to change. **Remove** moves the app's copies to the trash. The rules are in `band_pdf_manager/src/endpoints/zip_scores.py`.

## Adding a score that is already in Drive

**Add existing score from Drive**, beside "Your scores", brings in a score the app didn't make:

1. The librarian opens the score's folder in Google's file picker and selects the files in it. With the `drive.file` permission, Google opens only what was selected: a selected folder gives us its name, but not its contents.
2. The app works out which part each file is: from its name (`Sleigh Ride - Trumpet 2.pdf`, `07_tpt2.pdf`), from the folder it is in (`Trumpets/2.pdf`), or both. It shows an example of each way, with a tick to turn it off, and every part can be typed over. Google doesn't name folders that weren't selected, so the app asks for those names when it needs them.
3. The score joins the list, and the librarian can put it in concerts.

The files are not moved, renamed or copied: the app tags them, as it tags its own. **Remove** takes the tags off and leaves the files alone. **Change parts** isn't offered, since there is no split to change. Files on shared drives, and files the librarian can only view, can't be added. The rules are in `band_pdf_manager/src/endpoints/import_scores.py` and `file_names.py`.

The deployed site needs the picker's API key too: run `deploy.py picker-key` once, then deploy.

## Changing or removing a saved score

**Change parts** under a saved score opens it again on the review screen, with the split it was saved with, and no OCR. Nothing in Drive changes until it is saved. Then:

- a part with the same name, pages and folder keeps its file and its link;
- the other parts get new files, and the files they replace go to Drive's trash. A folder left empty by this stays;
- the full score keeps its file, with new bookmarks;
- if the piece was renamed, its folder and the files it keeps are renamed too, and their links stay the same;
- a concert with the score shows the difference, and its next update swaps the outdated copies, or renames them.

**Remove** moves the score's folder, and everything in it, to the trash. Restoring the folder in Drive brings the score back to the list. Copies already made for a concert stay. The rules are in `band_pdf_manager/src/endpoints/reopen.py`.

## Bookmarks

The full score saved to Drive has a bookmark for each part, and each part PDF one with its name. The score's own bookmarks are kept, under "Original bookmarks". A score uploaded with bookmarks that name its parts, such as one saved by this app, is split from them: no pages are sent to Vision, so none of the month's 1,000 are used. The librarian still checks the split, and can choose **Scan the pages instead**. The rules are in `band_pdf_manager/src/endpoints/bookmarks.py`.

## Deploying

There are three copies of the app, each in its own Google Cloud project, so their users, scores and files never mix:

| | Development | Test | Live |
|---|---|---|---|
| **For** | trying work in progress | a last check of what is about to go live | everyone |
| **Address** | `band-pdf-manager-dev.web.app` | `band-pdf-manager-test.web.app` | [band-pdf-manager.web.app](https://band-pdf-manager.web.app) |
| **Deployed from** | `dev` | `test` | `main` |
| **Google Cloud project** | `band-pdf-manager-dev` | `band-pdf-manager-test` | `band-pdf-manager` |
| **Reading scores** | only the three recorded test scores, so it never uses Vision | any score; Vision only the first time it sees a page, 100 new pages a month | any score; Vision, 1,000 pages a month |
| **Project set up by** | Terraform | Terraform | `deploy.py setup` |

**The way a change goes live:** branch from `dev` and open a pull request into `dev`. When it works on the development site, open a pull request from `dev` into `test`. When it works there too, open one from `test` into `main`.

Merging a pull request into `main` deploys it. The GitHub Actions workflow [`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs the backend and frontend tests on every pull request and every push to `dev`, `test` or `main`. When they pass, it runs `deploy/deploy.py deploy` for that branch's copy: the API goes to Cloud Run and the site to Firebase Hosting. To redeploy without a new commit, use **Actions → Test and deploy → Run workflow**.

The workflow signs in to Google Cloud as the `bpm-deployer` service account through Workload Identity Federation, so no key is stored in GitHub. Each project accepts that sign-in only from its own branch of this repository. Terraform creates this access for the development and test sites, and `deploy/deploy.py setup-ci` for the live one.

### Who can log in

Admins manage this in the app, from **Users** at the bottom of the home page: add someone by the email address of their Google account, change their role, or remove them. It counts from the person's next click, with no redeploy. The app doesn't email them, so send them the link. Anyone else who logs in is told the app is invite-only.

| Role | May |
|---|---|
| **user** | use the app: upload scores, split them, make concerts, report a problem (`use_app`) |
| **admin** | also see the bug reports (`triage_reports`) and manage users (`manage_users`) |
| **member** | only what the bands they are in let them do (`use_bands`). Given to people a band's admin adds |

This is kept in three tables, `users`, `roles` and `role_permissions` (SQLite on this machine; when hosted, the Firestore collections `users` and `roles`). The API checks the permission, not the role, so a new role only needs rows in the tables. The code is in `band_pdf_manager/src/endpoints/auth.py` and `users.py`.

**Starting off:** two repository secrets (**Settings → Secrets and variables → Actions → Secrets**), each a list of addresses separated by commas, fill the tables the first time.

- `BPM_ADMIN_EMAILS` holds the first admins. Keep it: if there is ever no admin left, these people become admins again the next time the API starts.
- `BPM_ALLOWED_EMAILS` holds the first users. It is ignored once anyone is in the table, so you can delete it then.

The site also needs the web API key from [step 2](#2-set-up-logging-in-with-google), in a repository **variable** (the **Variables** tab beside Secrets) called `VITE_FIREBASE_API_KEY`. Without the key or `BPM_ADMIN_EMAILS`, the deploy stops before changing anything.

People's scores are stored under the ID Auth0 gave them when the app used it: `google-oauth2|` and their Google account number. The API builds the same ID from the Google login, so nothing had to be moved. This is why the code and database call it `auth0_sub`.

### Bands

Scores, sections and concerts belong to a band, and its members share them. Each member has a role in the band, which the band's admins set on its **Band** tab:

| Role in the band | May |
|---|---|
| **member** | see, open and download only the parts for what an admin says they play (`view_own_parts`) |
| **librarian** | also upload, change and remove scores (`manage_scores`), and open every full score and part (`view_parts`) |
| **admin** | also manage sections and concerts (`manage_concerts`), and the band's members and name (`manage_members`) |

- **My parts:** an admin says what each person plays, on the Band tab or in the band list: an instrument ("Trumpet"), a part ("Trumpet 2"), or several ("Baritone/Euphonium"). That is all a member can open. If it means more than one of the band's parts, they tick which are theirs. They then get those parts of every score, to download one at a time or put together as one PDF for printing. A member nobody has given an instrument sees nothing. Librarians and admins have this on a tab, and tick from all the parts.
  - "Trumpet 2" also gets "Trumpet" from a score with a single trumpet part, as a concert's sections do. "Percussion" covers every percussion instrument, and "Saxophone" every saxophone.
  - The rules are in `my_parts.py`; the one PDF is made in the browser (`printSet.js`).
- **Whose Drive:** a band's scores are saved in the Google Drive of the person who made the band. The others don't connect a Drive or get access to that one: the app opens the files for them. That person always stays an admin of the band.
- **Moving a band to another Drive:** for when that person leaves. Another admin connects their own Drive on the Band tab and presses **Move this band to my Drive**. In the background, every score is copied to it, checked, and only then is the band kept there.
  - Both Drives must be connected until it is done, because the app can open a file only through the connection that made it. Scores and concerts can't be changed meanwhile.
  - The originals stay in the old Drive as plain files: the app takes its tags off them.
  - Concert folders aren't copied. Press **Update Drive** on a concert to make and share its folders from the new Drive.
  - A move that fails changes nothing, and **Try again** copies only what is missing. The rules are in `band_move.py`.
- **Deleting a band:** the person whose Drive it is in can delete it, at the bottom of the Band tab. Nobody can open it from then on. A week later, the hourly cleanup moves the folders of its scores and concerts to that Drive's trash and ends the players' access, then forgets its sections, concerts and members. Files that were in the Drive already and only added stay there, without the app's tags. Until the removal starts, **Bring it back** undoes the deletion. If Drive isn't connected or doesn't answer, the cleanup tries again every hour, and no record goes before its files do. The rules are in `band_removal.py`.
- **Who can log in:** adding someone to a band lets them into the app, with only that band. Taking them out of their last band ends that. Anyone with the app role **user** or **admin** can make bands of their own.
- **Band list:** admins can add many people from a CSV file. Its first row names the columns: **Email** is needed, **Name** (or **First name** and **Last name**), **Instrument**, **Part** and **Role** are optional, and others are passed over. A part can be just a number beside an instrument. The app shows what would happen to each person before saving. It never removes anyone, and a blank leaves what is there. The rules are in `band_csv.py`.
- **From before there were bands:** everything someone had is in their first band, called "My band" until they rename it. Nothing in the database had to change: a score, section or concert without a `band_id` is in its owner's first band (`db.band_of`).

The tables are `bands`, `band_members`, `band_roles` and `band_role_permissions` (in Firestore, the last two are one collection). The site names the band in an `X-Band` header, and `auth.requires_band` checks the caller's role in it on every request. The code is in `band_pdf_manager/src/endpoints/bands.py`.

### The dev and test sites

[Terraform](https://developer.hashicorp.com/terraform) builds each one's Google Cloud project from [`infra/`](infra/): the project with its billing and a $5 budget alert, Firebase, the database, file storage, the task queue, the accounts the app runs as, and GitHub's permission to deploy. `infra/modules/app` describes them once, for both. What `deploy.py` needs to know too (project names, branches, APIs, roles) is in [`deploy/settings.json`](deploy/settings.json).

Until a site is set up, pushes to its branch only run the tests.

**Once, before the first one.** In PowerShell, from the repository root, with the Google Cloud CLI logged in as the owner:

```powershell
winget install Hashicorp.Terraform          # then open a new terminal
gcloud.cmd auth application-default login   # lets Terraform use your login

# where Terraform keeps its record of what it made
gcloud.cmd storage buckets create gs://band-pdf-manager-terraform --project=band-pdf-manager --location=us-east1 --uniform-bucket-level-access --public-access-prevention
gcloud.cmd storage buckets update gs://band-pdf-manager-terraform --versioning
```

**Then for each site.** These steps are for `dev`. For the test site, do them again with `test` in place of `dev`, and `TEST_` in place of `DEV_`.

1. **Build the project.** Terraform lists what it will make, and waits for you to type `yes`:
   ```powershell
   gcloud.cmd billing accounts list          # shows the ID for the next line
   $env:TF_VAR_billing_account = "YOUR-BILLING-ID"
   terraform -chdir=infra/envs/dev init
   terraform -chdir=infra/envs/dev apply
   ```
   At the end it prints two values for GitHub and the addresses of the pages for steps 2 and 3. `terraform -chdir=infra/envs/dev output` prints them again. If it stops partway because an API isn't ready yet, run `apply` again: it carries on from there.
2. **Turn on Google login.** On the `google_login` page: **Get started → Google → Enable**.
3. **Make the Google sign-in client**, for connecting Drive. On the `oauth_client` page, choose **External**, leave it in **Testing**, add the scope `.../auth/drive.file` under **Data Access**, and add each tester's address under **Audience → Test users**. Then create a **Web application** client with the JavaScript origins `https://band-pdf-manager-dev.web.app` and `https://band-pdf-manager-dev.firebaseapp.com`. Download its JSON to `band_pdf_manager/src/endpoints/secrets/google_web_client.dev.json`.
4. **Store the secrets.** This puts that client, and a new key for encrypting Drive logins, in the project's Secret Manager. They never go through Terraform:
   ```powershell
   .venv\Scripts\python deploy\deploy.py secrets --env dev
   ```
5. **Tell GitHub.** Add three repository [variables](https://github.com/angrygorrilla/Band_PDF_Manager/settings/variables/actions) (none is secret):
   - `DEV_FIREBASE_API_KEY` and `DEV_WORKLOAD_IDENTITY_PROVIDER`: what Terraform printed
   - `DEV_GOOGLE_CLIENT_ID`: the client ID from step 3
6. **Deploy it:** **Actions → Test and deploy → Run workflow**, on the branch `dev`.

**To change something later,** edit `infra/`, open a pull request (GitHub checks the configuration, without touching Google Cloud), and run `apply` for `dev`, then `test`. GitHub never runs `apply` itself. A change that the live app needs too has to be made in `deploy.py setup` as well.

Good to know:

- The admins are the live app's (`BPM_ADMIN_EMAILS`). They add other testers on each site's own **Users** page.
- Drive has to be connected again every 7 days, because Google ends a "Testing" client's connections. Use a spare Google account: files really go to its Drive, and sharing a concert really sends emails.
- The test site keeps Vision's answers in the bucket `band-pdf-manager-test-jobs`, under `vision/`, with the text of each page. Delete that folder to have pages read again. Set `BPM_VISION_MODE=cached` to work the same way on your own machine, where they are kept in `band_pdf_manager/src/endpoints/data/vision_answers`.
- To put a branch on the development site without merging it, run `deploy.py deploy --env dev` with these set in your terminal: `VITE_FIREBASE_API_KEY` and `VITE_GOOGLE_CLIENT_ID` (the values from step 5) and `BPM_ADMIN_EMAILS`.
- Terraform refuses to delete a project. That is deliberate.

### Deploying by hand

You can still deploy by hand from your own machine (see [GCP_SERVERLESS_PLAN.md](GCP_SERVERLESS_PLAN.md)). It deploys to the live app only from `main`, with nothing uncommitted. Set `VITE_FIREBASE_API_KEY` and `BPM_ADMIN_EMAILS` in your terminal first: the deploy stops without them.

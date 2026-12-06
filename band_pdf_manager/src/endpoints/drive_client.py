"""Google Drive helpers. Uses the drive.file scope, so only files this app created are visible."""
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

FOLDER_MIME = "application/vnd.google-apps.folder"
PDF_MIME = "application/pdf"
ROOT_FOLDER_NAME = "Band PDF Manager"
#execute() retries 429 and 5xx responses this many times, with exponential backoff
RETRIES = 4


def build_service(creds):
    return build("drive", "v3", credentials=creds, cache_discovery=False)


#return the id of the user's "Band PDF Manager" folder, creating it if needed
#existing_id is the id we stored last time; it's reused unless it was deleted or trashed
def ensure_root_folder(creds, existing_id=None):
    service = build_service(creds)
    if existing_id:
        try:
            meta = service.files().get(fileId=existing_id, fields="id,trashed").execute()
            if not meta.get("trashed"):
                return meta["id"]
        except HttpError as error:
            if error.resp.status != 404:
                raise

    query = ("mimeType='application/vnd.google-apps.folder' and trashed=false and "
             "appProperties has { key='bpm_kind' and value='root' }")
    found = service.files().list(q=query, spaces="drive", fields="files(id)", pageSize=1).execute()
    if found.get("files"):
        return found["files"][0]["id"]

    created = service.files().create(
        body={"name": ROOT_FOLDER_NAME, "mimeType": FOLDER_MIME, "appProperties": {"bpm_kind": "root"}},
        fields="id",
    ).execute()
    return created["id"]


def folder_url(folder_id):
    return f"https://drive.google.com/drive/folders/{folder_id}"


#every score and part pdf the app has saved that is not in the trash
#(trashing a job folder trashes its files too, so they drop out as well)
def list_job_files(service):
    query = ("trashed=false and ("
             "appProperties has { key='bpm_kind' and value='score' } or "
             "appProperties has { key='bpm_kind' and value='part' })")
    files, page_token = [], None
    while True:
        page = service.files().list(
            q=query, spaces="drive", pageSize=1000, pageToken=page_token,
            fields="nextPageToken, files(id, name, webViewLink, appProperties)",
        ).execute(num_retries=RETRIES)
        files.extend(page.get("files", []))
        page_token = page.get("nextPageToken")
        if not page_token:
            return files


#create a folder inside parent_id; app_props tag it so the app can find it again by query
def create_folder(service, name, parent_id, app_props):
    created = service.files().create(
        body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id], "appProperties": app_props},
        fields="id",
    ).execute(num_retries=RETRIES)
    return created["id"]


#upload a local file into parent_id under the given name; returns the new file's id
def upload_file(service, local_path, name, parent_id, app_props, mime=PDF_MIME):
    media = MediaFileUpload(local_path, mimetype=mime, resumable=True)
    try:
        created = service.files().create(
            body={"name": name, "parents": [parent_id], "appProperties": app_props},
            media_body=media,
            fields="id",
        ).execute(num_retries=RETRIES)
    finally:
        # MediaFileUpload keeps the file open; on Windows that blocks deleting the job folder
        media.stream().close()
    return created["id"]

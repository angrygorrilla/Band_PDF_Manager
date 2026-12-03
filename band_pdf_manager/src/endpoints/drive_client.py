"""Google Drive helpers. Uses the drive.file scope, so only files this app created are visible."""
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

FOLDER_MIME = "application/vnd.google-apps.folder"
ROOT_FOLDER_NAME = "Band PDF Manager"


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

"""Google Drive helpers. Uses the drive.file scope, so only files this app created, or the user chose
in Google's file picker, are visible."""
import io

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload, MediaIoBaseDownload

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
    return _list_all(service, query, "id, name, webViewLink, appProperties")


#the folder of every score the app has saved that is not in the trash
def list_job_folders(service):
    return _list_all(service, "trashed=false and appProperties has { key='bpm_kind' and value='job' }",
                     "id, name, appProperties")


#every score's folder, instruments' folders, full score and parts that are not in the trash, with what is needed to copy them
def list_saved(service):
    kinds = " or ".join(f"appProperties has {{ key='bpm_kind' and value='{kind}' }}"
                        for kind in ("job", "instrument", "score", "part"))
    return _list_all(service, f"trashed=false and ({kinds})", "id, name, parents, md5Checksum, appProperties")


#every file matching the query, however many pages of results it takes
def _list_all(service, query, fields, page_size=1000):
    files, page_token = [], None
    while True:
        page = service.files().list(
            q=query, spaces="drive", pageSize=page_size, pageToken=page_token,
            fields=f"nextPageToken, files({fields})",
        ).execute(num_retries=RETRIES)
        files.extend(page.get("files", []))
        page_token = page.get("nextPageToken")
        if not page_token:
            return files


#what we need to know of a file the user chose
CHOSEN_FIELDS = "id, name, mimeType, trashed, parents, webViewLink, appProperties, capabilities(canEdit)"
BATCH = 50


#run many requests in few round trips; returns {key: response}. One that fails is tried again by itself, and
#left out if the file is not there, or not one we may see
def _batch(service, requests):
    results, failed = {}, []

    def finished(key, response, error):
        if error is None:
            results[key] = response
        else:
            failed.append(key)
    keys = list(requests)
    for start in range(0, len(keys), BATCH):
        batch = service.new_batch_http_request(callback=finished)
        for key in keys[start:start + BATCH]:
            batch.add(requests[key](), request_id=key)
        batch.execute()
    for key in failed:
        try:
            results[key] = requests[key]().execute(num_retries=RETRIES)
        except HttpError as error:
            if error.resp.status != 404:
                raise
    return results


#the files with these ids that we may see and that are not in the trash, in the order given
def get_files(service, file_ids):
    found = _batch(service, {i: lambda i=i: service.files().get(fileId=i, fields=CHOSEN_FIELDS) for i in file_ids})
    return [found[i] for i in file_ids if i in found and not found[i].get("trashed")]


#what we may see in a folder: under drive.file, only what the app made or the user chose
def list_folder(service, folder_id):
    return _list_all(service, f"trashed=false and '{folder_id}' in parents", CHOSEN_FIELDS)


#change the tags of files, {id: {tag: value}}; a value of None takes the tag off. Files that are gone are passed over
def set_tags(service, tags):
    _batch(service, {i: lambda i=i: service.files().update(fileId=i, body={"appProperties": tags[i]}, fields="id")
                     for i in tags})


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


#give a file the app made new contents, and add to its tags; its id, name and link stay
def replace_file(service, file_id, local_path, app_props, mime=PDF_MIME):
    media = MediaFileUpload(local_path, mimetype=mime, resumable=True)
    try:
        service.files().update(fileId=file_id, body={"appProperties": app_props}, media_body=media,
                               fields="id").execute(num_retries=RETRIES)
    finally:
        media.stream().close()


#a file's contents, a piece at a time
def read_pieces(service, file_id, size=4 * 1024 * 1024):
    piece = io.BytesIO()
    downloader = MediaIoBaseDownload(piece, service.files().get_media(fileId=file_id), chunksize=size)
    done = False
    while not done:
        _, done = downloader.next_chunk(num_retries=RETRIES)
        yield piece.getvalue()
        piece.seek(0)
        piece.truncate()


#write a file's contents to `out`, a file open for writing, a piece at a time
def download(service, file_id, out):
    downloader = MediaIoBaseDownload(out, service.files().get_media(fileId=file_id), chunksize=8 * 1024 * 1024)
    done = False
    while not done:
        _, done = downloader.next_chunk(num_retries=RETRIES)


#the folders made in a score's folder for instruments with several parts, not in the trash
def list_instrument_folders(service, job_id):
    query = ("trashed=false and appProperties has { key='bpm_kind' and value='instrument' } and "
             f"appProperties has {{ key='bpm_job_id' and value='{job_id}' }}")
    return _list_all(service, query, "id, name")


#what the app made for one concert (its folder, section folders and copies) that is not in the trash
def list_concert_files(service, concert_id):
    query = f"trashed=false and appProperties has {{ key='bpm_concert_id' and value='{concert_id}' }}"
    return _list_all(service, query, "id, name, appProperties, permissions(id, emailAddress, role)")


#the folder of every concert the app has made that is not in the trash
def list_concert_folders(service):
    query = "trashed=false and appProperties has { key='bpm_kind' and value='concert' }"
    return _list_all(service, query, "id, name, webViewLink, appProperties")


#copy a file the app made into parent_id; returns the copy's id. app_props replace the original's
def copy_file(service, file_id, name, parent_id, app_props):
    return service.files().copy(
        fileId=file_id, body={"name": name, "parents": [parent_id], "appProperties": app_props}, fields="id",
    ).execute(num_retries=RETRIES)["id"]


def rename(service, file_id, name):
    service.files().update(fileId=file_id, body={"name": name}, fields="id").execute(num_retries=RETRIES)


#move a file or folder (and all in it) to the trash; one that is already gone is fine
def trash(service, file_id):
    try:
        service.files().update(fileId=file_id, body={"trashed": True}, fields="id").execute(num_retries=RETRIES)
    except HttpError as error:
        if error.resp.status != 404:
            raise


#let someone view a folder; Google emails them a link if notify. Returns the permission's id
def share(service, file_id, email, notify, message=None):
    options = {"sendNotificationEmail": notify}
    if notify and message:
        options["emailMessage"] = message
    return service.permissions().create(
        fileId=file_id, body={"type": "user", "role": "reader", "emailAddress": email}, fields="id", **options,
    ).execute(num_retries=RETRIES)["id"]


#take a permission away; one that is already gone is fine
def unshare(service, file_id, permission_id):
    try:
        service.permissions().delete(fileId=file_id, permissionId=permission_id).execute(num_retries=RETRIES)
    except HttpError as error:
        if error.resp.status != 404:
            raise


#Google's short reasons for refusing a request, eg. {"storageQuotaExceeded"}
def error_reasons(error):
    details = error.error_details if isinstance(error.error_details, list) else []
    return {d.get("reason") for d in details if isinstance(d, dict)}

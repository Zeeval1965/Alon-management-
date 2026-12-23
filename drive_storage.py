"""Google Drive storage for plan files uploaded by planners.

Authentication uses a service account. Its JSON key is read from the
environment variable GOOGLE_SERVICE_ACCOUNT_JSON, and the target folder id
from DRIVE_ROOT_FOLDER_ID. The root folder must be shared with the service
account (Editor). Files are stored as root / site / discipline / file name.
"""
import io
import json
import mmap
import os
import re
import tempfile
from urllib.parse import quote

from google.auth.exceptions import RefreshError, TransportError
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaIoBaseDownload, MediaIoBaseUpload

SCOPES = ["https://www.googleapis.com/auth/drive"]
FOLDER_MIME = "application/vnd.google-apps.folder"


class DriveNotConfigured(RuntimeError):
    """Raised when the Drive environment variables are missing or invalid."""


def is_configured():
    return bool(
        os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
        and os.environ.get("DRIVE_ROOT_FOLDER_ID", "").strip()
    )


def can_read():
    """Reading needs only the account; the folder of each site is set in the site's plan settings."""
    return bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip())


def _account_info():
    """The key file as a dict. Forgives what a paste adds around it (quotes, a hidden mark, a name before it) and line
    breaks that became real ones inside the key. Raises DriveNotConfigured in words that never quote the value."""
    raw = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if not raw:
        raise DriveNotConfigured("המפתח של גוגל לא הוגדר")
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0:
        raise DriveNotConfigured("הודבק טקסט שאינו קובץ המפתח, או שההתחלה שלו חסרה (הקובץ מתחיל בסימן { )")
    if end < start:
        raise DriveNotConfigured("הסוף של קובץ המפתח חסר (הקובץ מסתיים בסימן } )")
    try:
        info = json.loads(raw[start:end + 1], strict=False)
    except ValueError:
        raise DriveNotConfigured("קובץ המפתח הודבק פגום: חסר בו חלק או שהשתנו בו סימנים") from None
    if "installed" in info or "web" in info:
        raise DriveNotConfigured("זה קובץ מסוג OAuth. צריך מפתח JSON של Service Account")
    missing = [k for k in ("client_email", "private_key", "token_uri") if not info.get(k)]
    if missing:
        raise DriveNotConfigured("בקובץ המפתח חסר: " + ", ".join(missing))
    return info


def _credentials():
    info = _account_info()
    try:
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    except Exception:  # whatever the crypto library raises; its words may quote the key
        raise DriveNotConfigured("החלק private_key בקובץ המפתח פגום") from None


def account_status():
    """(the address a site's Drive folder has to be shared with, what is wrong with the key); one of them is ''."""
    try:
        return _credentials().service_account_email, ""
    except DriveNotConfigured as exc:
        return "", str(exc)


def api_page():
    """Where the Drive API of the account's own Google project is turned on."""
    try:
        project = _account_info().get("project_id") or ""
    except DriveNotConfigured:
        project = ""
    return "https://console.cloud.google.com/apis/library/drive.googleapis.com" + (f"?project={quote(project)}" if project else "")


API_OFF = "Google Drive API לא מופעל בפרויקט של גוגל"


def explain(exc):
    """What went wrong in talking to Drive, in words that say what to do."""
    if isinstance(exc, DriveNotConfigured):
        return str(exc)
    if isinstance(exc, HttpError):
        code, said = exc.resp.status, exc.content.decode("utf-8", "replace")
        if code == 403 and re.search(r"accessNotConfigured|SERVICE_DISABLED|has not been used in project", said):
            return API_OFF
        if code == 429 or code >= 500 or (code == 403 and re.search(r"[rR]ateLimitExceeded", said)):
            return "גוגל לא זמין כרגע. ננסה שוב בסריקה הבאה"
        if code in (403, 404):
            return "אין גישה לתיקייה. יש לשתף אותה בהרשאת צפייה עם הכתובת שבהגדרות, ולבדוק שהקישור נכון"
        return f"גוגל החזיר שגיאה {code}: {exc.reason[:150]}"
    if isinstance(exc, RefreshError):
        return "גוגל לא מקבל את המפתח. ייתכן שהוא נמחק. יש ליצור מפתח חדש ולהדביק אותו ב-Render"
    if isinstance(exc, (OSError, TransportError)):
        return "לא הייתה תקשורת עם גוגל. ננסה שוב בסריקה הבאה"
    return f"שגיאה לא צפויה ({type(exc).__name__})"


def folder_name(folder_id):
    """The folder's own name. Raises when the account cannot see it (a listing of such a folder may just come back empty)."""
    got = _service().files().get(fileId=folder_id, fields="name, mimeType", supportsAllDrives=True).execute()
    if got.get("mimeType") != FOLDER_MIME:
        raise DriveNotConfigured("הקישור הוא לקובץ ולא לתיקייה")
    return got["name"]


def list_tree(folder_id):
    """Every file under a folder, at any depth: [{id, name, size, md5Checksum, modifiedTime, webViewLink, folders}] where
    folders is the path of folder names down to the file. Read only."""
    svc = _service()
    out, todo, seen = [], [(folder_id, [])], set()
    while todo:
        parent, path = todo.pop()
        if parent in seen:
            continue
        seen.add(parent)
        token = None
        while True:
            got = svc.files().list(
                q=f"'{_escape_query(parent)}' in parents and trashed = false", spaces="drive", pageSize=1000, pageToken=token,
                fields="nextPageToken, files(id, name, mimeType, size, md5Checksum, modifiedTime, webViewLink)",
                supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
            for f in got.get("files", []):
                if f["mimeType"] == FOLDER_MIME:
                    todo.append((f["id"], path + [f["name"]]))
                else:
                    out.append({**f, "folders": path})
            token = got.get("nextPageToken")
            if not token:
                break
    return out


def download(file_id):
    """A file's content, fetched in parts to the disk: a large file never sits whole in memory."""
    with tempfile.TemporaryFile() as fh:
        got, done = MediaIoBaseDownload(fh, _service().files().get_media(fileId=file_id, supportsAllDrives=True), chunksize=4 * 1024 * 1024), False
        while not done:
            _status, done = got.next_chunk()
        fh.flush()
        return mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) if fh.seek(0, os.SEEK_END) else b""


def _root_folder_id():
    rid = os.environ.get("DRIVE_ROOT_FOLDER_ID", "").strip()
    if not rid:
        raise DriveNotConfigured("DRIVE_ROOT_FOLDER_ID לא מוגדר")
    return rid


def _service():
    return build("drive", "v3", credentials=_credentials(), cache_discovery=False)


def _escape_query(value):
    return value.replace("\\", "\\\\").replace("'", "\\'")


def ensure_folder(svc, parent_id, name):
    """Return the id of a child folder with this name, creating it if needed."""
    query = (
        f"name = '{_escape_query(name)}' and '{parent_id}' in parents "
        f"and mimeType = '{FOLDER_MIME}' and trashed = false"
    )
    found = svc.files().list(
        q=query,
        fields="files(id)",
        spaces="drive",
        supportsAllDrives=True,
        includeItemsFromAllDrives=True,
    ).execute().get("files", [])
    if found:
        return found[0]["id"]
    meta = {"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]}
    return svc.files().create(body=meta, fields="id", supportsAllDrives=True).execute()["id"]


def upload_plan_file(data, filename, mime, site_name, discipline):
    """Upload a plan file under root/site/discipline.

    Returns a dict with the Drive file id and a link that opens it in Drive.
    """
    svc = _service()
    site_folder = ensure_folder(svc, _root_folder_id(), site_name)
    discipline_folder = ensure_folder(svc, site_folder, discipline)
    media = MediaIoBaseUpload(
        io.BytesIO(data), mimetype=mime or "application/octet-stream", resumable=False
    )
    meta = {"name": filename, "parents": [discipline_folder]}
    created = svc.files().create(
        body=meta,
        media_body=media,
        fields="id,webViewLink",
        supportsAllDrives=True,
    ).execute()
    file_id = created["id"]
    return {
        "file_id": file_id,
        "url": created.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view",
    }

"""Keeps in Google Drive every plan that is uploaded in the app, in the folder where the plans of its kind already are.

The account that scans the folder is a service account, and such an account cannot own files in a private Drive. So writing
goes by the one-time consent of the Drive's owner (OAuth). Files are only added: nothing in Drive is changed or deleted."""
import base64
import collections
import datetime as dt
import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from cryptography.fernet import Fernet, InvalidToken
from flask import abort, flash, redirect, request, session, url_for
from google.auth.exceptions import RefreshError
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

import drive_storage
import plan_docs as P
import plan_rules as R

SCOPE = "https://www.googleapis.com/auth/drive"  # a narrower one cannot put a file in a folder that the app did not make
AUTH_URL, TOKEN_URL = "https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token"
TOKEN_KEY, WHO_KEY, SAID_KEY = "drive_keep_token", "drive_keep_who", "drive_keep_said"
UNSORTED = "הועלו מהאתר"
LOST = "ההרשאה של גוגל בוטלה או פגה. יש ללחוץ שוב על חיבור לדרייב"
API_OFF = "Google Drive API לא מופעל בפרויקט של גוגל שבו נוצר החיבור. מפעילים אותו שם, והשמירה ממשיכה לבד בתוך כרבע שעה"
_lock, _rest = threading.Lock(), [0.0]
REST_SECONDS, BUSY_KEY = 900, "drive_keep_busy"


# ---------- the connection ----------

def client():
    """(id, secret) out of the client file downloaded from Google, or None. Its value is never shown."""
    raw = os.environ.get("GOOGLE_OAUTH_CLIENT_JSON", "")
    try:
        web = json.loads(raw[raw.index("{"):raw.rindex("}") + 1], strict=False).get("web") or {}
        return (web["client_id"], web["client_secret"])
    except (ValueError, KeyError, AttributeError, TypeError):
        return None


def client_trouble():
    """What is wrong with the client file that was pasted; '' when it is good, or was not pasted yet."""
    return "" if client() or not os.environ.get("GOOGLE_OAUTH_CLIENT_JSON", "").strip() else \
        "הערך של GOOGLE_OAUTH_CLIENT_JSON לא תקין. צריך את כל תוכן הקובץ של OAuth client מסוג Web application"


def api_page():
    """Where the Drive API is turned on for the client's own project; it need not be the project of the account that scans."""
    number = client()[0].split("-")[0] if client() else ""
    return "https://console.cloud.google.com/apis/library/drive.googleapis.com" + (f"?project={number}" if number.isdigit() else "")


def _setting(key):
    r = P.db().execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return r["value"] if r else ""


def _set(**values):
    for key, value in values.items():
        P.db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (key, value))
    P.db().commit()


def _box():  # a copy of the database alone does not open the owner's Drive
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(("drive-keep:" + client()[1]).encode()).digest()))


def _token():
    kept = _setting(TOKEN_KEY)
    if not kept or not client():
        return ""
    try:
        return _box().decrypt(kept.encode()).decode()
    except InvalidToken:
        return ""


def connected():
    return bool(_token())


def state():
    """What the settings page and the plans page say about it."""
    return {"ready": client() is not None, "trouble": client_trouble(), "on": connected(), "who": _setting(WHO_KEY), "said": _setting(SAID_KEY), "api_page": api_page() if _setting(SAID_KEY) == API_OFF else ""}


def _post(url, **data):
    req = urllib.request.Request(url, urllib.parse.urlencode(data).encode())
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def _service():
    cid, secret = client()
    creds = Credentials(None, refresh_token=_token(), token_uri=TOKEN_URL, client_id=cid, client_secret=secret, scopes=[SCOPE])
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def _admin():
    me = P.core.current_contact()
    if me is None or me["is_guest"] or not me["is_admin"]:
        abort(403)
    return me


def _back(site_id):
    return redirect(url_for("plan_settings", site_id=site_id) + "#drive")


def drive_connect(site_id):
    """Sends the administrator to Google's consent page."""
    P._site(site_id)
    _admin()
    if not client():
        return _back(site_id)
    session["drive_keep"] = {"state": secrets.token_urlsafe(24), "site": site_id}
    return redirect(AUTH_URL + "?" + urllib.parse.urlencode({
        "client_id": client()[0], "redirect_uri": url_for("drive_connected", _external=True), "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": session["drive_keep"]["state"]}))


def drive_connected():
    """Google sends the administrator back here with a code that is good for one use."""
    _admin()
    asked = session.pop("drive_keep", None)
    if not asked or not client() or not secrets.compare_digest(asked["state"].encode(), request.args.get("state", "").encode()):
        abort(400)
    back = _back(asked["site"])
    if not request.args.get("code"):
        flash("החיבור לדרייב לא אושר, ולא השתנה כלום")
        return back
    try:
        got = _post(TOKEN_URL, code=request.args["code"], client_id=client()[0], client_secret=client()[1],
                    redirect_uri=url_for("drive_connected", _external=True), grant_type="authorization_code")
    except (OSError, ValueError):
        P.core.app.logger.exception("Google did not give a token")
        flash("גוגל לא השלים את החיבור. אפשר לנסות שוב")
        return back
    if SCOPE not in got.get("scope", "").split() or not got.get("refresh_token"):
        flash("ההרשאה לדרייב לא סומנה במסך של גוגל. יש ללחוץ שוב על חיבור ולסמן אותה")
        return back
    _set(**{TOKEN_KEY: _box().encrypt(got["refresh_token"].encode()).decode(), SAID_KEY: "", WHO_KEY: ""})
    try:
        _set(**{WHO_KEY: _service().about().get(fields="user(emailAddress)").execute()["user"]["emailAddress"]})
    except Exception:
        P.core.app.logger.exception("the name of the Drive account was not read")
    P.core.audit(asked["site"], "חיבור לדרייב", "קבצים שמועלים באתר נשמרים בדרייב")
    P.db().commit()
    flash("הדרייב מחובר. קבצים שמועלים באתר יישמרו גם בו")
    start()
    return back


def drive_disconnect(site_id):
    P._site(site_id)
    _admin()
    token = _token()
    P.db().execute("DELETE FROM app_settings WHERE key IN (?,?,?)", (TOKEN_KEY, WHO_KEY, SAID_KEY))
    P.core.audit(site_id, "ניתוק מהדרייב", "קבצים שמועלים באתר לא נשמרים בדרייב")
    P.db().commit()
    if token:
        try:
            _post("https://oauth2.googleapis.com/revoke", token=token)
        except (OSError, ValueError):
            P.core.app.logger.warning("Google was not told that the Drive was disconnected")
    return _back(site_id)


# ---------- the copies ----------

def waiting(site_id=None):
    """Uploaded editions that are known (valid or waiting for approval) and have no file in Drive."""
    return P.db().execute("""SELECT e.* FROM plan_editions e JOIN plan_drive v ON v.site_id=e.site_id AND COALESCE(v.folder_id,'')<>''
                             WHERE e.source='upload' AND e.drive_file_id IS NULL AND e.state IN ('current','pending') AND (? IS NULL OR e.site_id=?) ORDER BY e.id""",
                          (site_id, site_id)).fetchall()


def _live(files):
    return [f for f in files if not any(x.strip().lower() in P.OLD_FOLDERS for x in f["folders"])]


def folder_for(site_id, e, files):
    """Where an edition belongs in the site's tree: (folder id, [folders to open under it]). First beside the earlier editions of
    its plan, then where most plans of its trade, building and kind are, then a folder of its trade and building."""
    here = {f["id"]: f for f in _live(files)}
    docs = {r["id"]: r for r in P.db().execute("SELECT * FROM plan_docs WHERE site_id=?", (site_id,))}
    doc = docs.get(e["doc_id"])
    root = P.db().execute("SELECT folder_id FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()["folder_id"]
    if doc is None:
        return root, [UNSORTED]
    mates = [(here[r["drive_file_id"]], docs[r["doc_id"]]) for r in P.db().execute(
        "SELECT * FROM plan_editions WHERE site_id=? AND id<>? AND doc_id IS NOT NULL AND drive_file_id IS NOT NULL ORDER BY id DESC", (site_id, e["id"])) if r["drive_file_id"] in here]
    drawing = lambda d: d["kind"] in R.DRAWINGS
    trade = [(f, d) for f, d in mates if d["discipline"] == doc["discipline"]]
    near = [(f, d) for f, d in trade if d["building_id"] == doc["building_id"] and drawing(d) == drawing(doc)]
    for group in ([x for x in near if x[1]["id"] == doc["id"]][:1], [x for x in near if x[1]["kind"] == doc["kind"]], near):
        if group:
            return collections.Counter(f["parent"] for f, _d in group).most_common(1)[0][0], []
    b = next((x["name"] for x in P.buildings(site_id) if x["id"] == doc["building_id"]), "") if len(P.buildings(site_id)) > 1 else ""
    tops = collections.Counter(f["folder_ids"][0] for f, _d in trade if f["folder_ids"])
    return (tops.most_common(1)[0][0], [b] if b else []) if tops else (root, [x for x in (doc["discipline"], b) if x] or [UNSORTED])


def _keep(e, files, svc):
    """Puts one edition's file in Drive, or finds it there, and remembers it so that the scan does not take it in again."""
    d, data = P.db(), P.edition_bytes(e)
    if data is None:
        return False
    md5 = hashlib.md5(data).hexdigest()
    f = next((x for x in _live(files) if x.get("md5Checksum") == md5), None)  # a person put it there too
    if f is None:
        parent, more = folder_for(e["site_id"], e, files)
        for name in more:
            parent = drive_storage.ensure_folder(svc, parent, name)
        f = drive_storage.add_file(svc, parent, e["original_name"], data)
        beside = next((x for x in files if x["parent"] == parent), None)
        f = {**f, "parent": parent, "folders": beside["folders"] if beside else more, "folder_ids": beside["folder_ids"] if beside else [parent]}
        files.append(f)
    d.execute("UPDATE plan_editions SET drive_file_id=?, drive_url=?, drive_live=1 WHERE id=?", (f["id"], f.get("webViewLink"), e["id"]))
    d.execute("INSERT OR REPLACE INTO plan_drive_seen(site_id, file_id, md5, path, edition_id, seen_at) VALUES (?,?,?,?,?,?)",
              (e["site_id"], f["id"], f.get("md5Checksum") or md5, "/".join(f["folders"] + [f["name"]]), e["id"], P._now()))
    d.commit()
    return True


def explain(exc):
    if isinstance(exc, RefreshError):
        return LOST
    if isinstance(exc, HttpError) and exc.resp.status == 403 and re.search(rb"accessNotConfigured|SERVICE_DISABLED|has not been used in project", exc.content):
        return API_OFF
    if isinstance(exc, HttpError) and exc.resp.status == 403 and b"storageQuotaExceeded" in exc.content:
        return "אין מקום פנוי בדרייב"
    if isinstance(exc, HttpError) and exc.resp.status in (403, 404):
        return "לחשבון שחובר אין הרשאת עריכה בתיקיית האתר. יש לחבר את החשבון שהתיקייה שלו"
    return drive_storage.explain(exc)


def keep_all():
    """Every uploaded plan that is not in Drive yet. One that fails is tried again at the next scan."""
    if not connected():
        return 0
    n, said = 0, ""
    with _lock:
        now = dt.datetime.now()  # another process of the server may be at it: the same file is not sent twice
        got = P.db().execute("""INSERT INTO app_settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value<?""",
                             (BUSY_KEY, now.isoformat(), (now - dt.timedelta(minutes=30)).isoformat())).rowcount
        P.db().commit()
        if not got:
            return 0
        for site_id in sorted({e["site_id"] for e in waiting()}):
            try:
                folder = P.db().execute("SELECT folder_id FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()["folder_id"]
                svc = _service()
                files = drive_storage.list_tree(folder, svc)
                for e in waiting(site_id):
                    n += _keep(e, files, svc)
            except Exception as exc:
                P.db().rollback()
                P.core.app.logger.exception("uploaded plans of site %s were not kept in Drive", site_id)
                said = explain(exc)
                _rest[0] = time.monotonic() + REST_SECONDS
        P.db().execute("DELETE FROM app_settings WHERE key=?", (BUSY_KEY,))
        _set(**{SAID_KEY: said})
    return n


def _job():
    with P.core.app.app_context():
        keep_all()


def start():
    """Goes on by itself: the person who uploaded or approved does not wait for Drive. After a failure it rests a while."""
    if P.core.app.config.get("TESTING"):
        keep_all()
    elif connected() and waiting() and not _lock.locked() and time.monotonic() > _rest[0]:
        threading.Thread(target=_job, name="drive-keep", daemon=True).start()


def add_routes(app):
    app.add_url_rule("/sites/<int:site_id>/plans/drive/connect", "drive_connect", drive_connect, methods=["POST"])
    app.add_url_rule("/sites/<int:site_id>/plans/drive/disconnect", "drive_disconnect", drive_disconnect, methods=["POST"])
    app.add_url_rule("/drive/connected", "drive_connected", drive_connected, methods=["GET"])

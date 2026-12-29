"""The site's plan register: plans, trade lists, annexes and special specifications, each with its editions.

A file comes in (upload, or a scan of the site's Drive folder), is read in the background (plan_reader), is matched to the
plan it is an edition of (plan_rules) and waits for the supervisor. Only an approval makes an edition the current one;
the one before it stays in the history. What does not agree inside a file opens one task for the supervisor.
Registered on the application at the end of app.py; core = that module."""
import datetime as dt
import difflib
import hashlib
import json
import os
import re
import shutil
import threading
import time
import uuid

from flask import abort, g, has_request_context, url_for

import drive_storage
import plan_reader
import plan_rules as R

core = None  # the application module, set by register()
check_docs = None  # the check documents, set by register()
intake = None  # plan_intake, which counts how the intake goes, set by register()

SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_buildings (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, key TEXT DEFAULT '', name TEXT NOT NULL,
  aka TEXT  -- another name of the building in folders and files; NULL = never set by hand, see KNOWN_AKA
);
CREATE TABLE IF NOT EXISTS plan_levels (  -- a floor named by hand for a relative level of a building
  site_id INTEGER NOT NULL, building_id INTEGER NOT NULL, rel REAL NOT NULL, floor_key TEXT, label TEXT, PRIMARY KEY(building_id, rel)
);
CREATE TABLE IF NOT EXISTS plan_docs (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, kind TEXT NOT NULL, discipline TEXT, track TEXT, building_id INTEGER,
  title TEXT NOT NULL, sheet_no TEXT, level REAL, floors TEXT DEFAULT '[]', created_at TEXT, cancelled_at TEXT, recheck TEXT
);
CREATE INDEX IF NOT EXISTS ix_plan_docs_site ON plan_docs(site_id);
CREATE TABLE IF NOT EXISTS plan_editions (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, doc_id INTEGER, state TEXT NOT NULL, edition TEXT, edition_date TEXT,
  stage TEXT, title TEXT, fields TEXT DEFAULT '{}', reasons TEXT DEFAULT '[]', hints TEXT DEFAULT '{}', read_how TEXT, read_started TEXT,
  file_path TEXT, ext TEXT, original_name TEXT, sha256 TEXT, size INTEGER, source TEXT, drive_file_id TEXT, drive_url TEXT,
  uploaded_at TEXT, uploaded_by TEXT, uploaded_by_id INTEGER, decided_at TEXT, decided_by TEXT, decide_note TEXT,
  replaced_by INTEGER, legacy_plan_id INTEGER UNIQUE
);
CREATE INDEX IF NOT EXISTS ix_plan_editions_site ON plan_editions(site_id, state);
CREATE INDEX IF NOT EXISTS ix_plan_editions_doc ON plan_editions(doc_id);
CREATE TABLE IF NOT EXISTS plan_files (  -- the same edition in another format (DWG beside its PDF)
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, edition_id INTEGER NOT NULL, file_path TEXT, ext TEXT, original_name TEXT, sha256 TEXT
);
CREATE TABLE IF NOT EXISTS plan_issues (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, edition_id INTEGER NOT NULL, doc_id INTEGER, task_id INTEGER, key TEXT NOT NULL,
  text TEXT NOT NULL, for_order INTEGER DEFAULT 0, status TEXT DEFAULT 'open', fixed_by INTEGER  -- open, note, fine, fixed, or same: asked by another row of its task
);
CREATE INDEX IF NOT EXISTS ix_plan_issues_site ON plan_issues(site_id, status);
CREATE TABLE IF NOT EXISTS plan_offices (  -- an office whose sheets a supervisor confirmed once on this site
  site_id INTEGER NOT NULL, office_key TEXT NOT NULL, office TEXT, discipline TEXT, hint TEXT, confirmed_by TEXT, confirmed_at TEXT,
  PRIMARY KEY(site_id, office_key)
);
CREATE TABLE IF NOT EXISTS plan_people (  -- who may upload, and in which discipline
  site_id INTEGER NOT NULL, contact_id INTEGER NOT NULL, discipline TEXT NOT NULL, PRIMARY KEY(site_id, contact_id, discipline)
);
CREATE TABLE IF NOT EXISTS plan_drive (
  site_id INTEGER PRIMARY KEY, folder_id TEXT, last_scan TEXT, last_result TEXT
);
CREATE TABLE IF NOT EXISTS plan_drive_seen (
  site_id INTEGER NOT NULL, file_id TEXT NOT NULL, md5 TEXT NOT NULL, path TEXT, edition_id INTEGER, seen_at TEXT, missing INTEGER DEFAULT 0,
  PRIMARY KEY(site_id, file_id, md5)
);
CREATE TABLE IF NOT EXISTS plan_intake (  -- every file on its way in (plan_intake.py)
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, batch INTEGER NOT NULL, source TEXT, name TEXT, path TEXT DEFAULT '', discipline TEXT DEFAULT '',
  file_id TEXT, md5 TEXT, state TEXT NOT NULL, why TEXT DEFAULT '', tries INTEGER DEFAULT 0, edition_id INTEGER, found_at TEXT, done_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_plan_intake_site ON plan_intake(site_id, batch, state);
CREATE INDEX IF NOT EXISTS ix_plan_intake_edition ON plan_intake(edition_id);
"""
STATE_LABEL = {"reading": "בקריאה", "review": "לבדיקה", "pending": "ממתינה לאישור", "current": "בתוקף", "replaced": "הוחלפה", "rejected": "נדחתה"}
EXTS = (".pdf", ".dwg", ".dxf", ".xlsx", ".xls", ".docx", ".doc")
MAX_FILE = 50 * 1024 * 1024
KEEP_FREE = 150 * 1024 * 1024  # the disk also holds the database: a file is refused before it fills up
NEW_DAYS = 7
GROUPS = ("חזיתות וחתכים", "סכמות ופרטים עקרוניים", "פרטים מיוחדים לאתר", "מדרגות ופרטים", "תוכניות נוספות", "רשימות, נספחים ומפרטים")
OFFICE_COMMON = {"הנדסת", "הנדסה", "מהנדסים", "מהנדס", "אדריכלים", "אדריכל", "אדריכלות", "אדריכלי", "בנין", "בניין", "משרד", "יועצים", "יועץ",
                 "ייעוץ", "יעוץ", "תכנון", "ושות", "קונסטרוקציה", "קונסטרוקטור", "אינסטלציה", "engineering", "engineers", "architects"}  # in many offices' names
DEFAULT_LINKS = [["אדריכל", "רשימה", ""], ["אדריכל", "נספח", ""]]
STALE_READ_MINUTES = 20
SMALL_PDF = 3 * 1024 * 1024  # up to here a file's own text is looked at on the way
RETRY_MINUTES = 5      # a file the reading service did not answer for is tried again after this long
WAIT_LIMIT_MINUTES = 45  # a file that found no free memory for this long goes to a person
SCAN_EVERY_MINUTES = 55
BY_ITSELF = "אוטומטית"  # who decided, when an older edition went to the history with nobody asked
GONE = {"old": "הקובץ הועבר לתיקיית OLD", "gone": "הקובץ כבר לא בתיקייה בדרייב"}  # plan_editions.gone; 'kept' = a person said it is still valid
OLD_FOLDERS = ("old", "ישן", "ארכיון", "archive")
ENDPOINTS = ("plans_view", "plan_file", "plan_upload", "plan_doc_view", "plan_doc_action", "plan_review", "plan_decide", "plan_note_approve", "plans_approve",
             "plan_edition_file", "plan_settings", "plan_scan", "plans_reading", "plan_intake_view", "plan_retry", "plan_stop",
             "plan_list", "plan_list_file", "plan_open", "plan_sheet", "plan_beside", "plan_sheet_state", "plan_tile", "drive_connect", "drive_disconnect",
             "checks_view", "checks_gather", "check_view", "check_act", "check_pdf", "check_cut_image", "check_state", "check_frame")
MANAGER_PAGES = ("plan_review", "plan_settings", "plan_intake_view", "checks_view", "check_view", "check_pdf", "check_cut_image", "check_state", "check_frame")
READERS = 1            # files read at the same time; the site runs on the same small server
MAX_STARTS = 2         # a file whose reading was cut off this many times (the server went down) is not started again
STOP_KEY = "plan_intake_stopped"
TOO_HEAVY = "הקובץ כבד מדי לקריאה אוטומטית. יש למלא את הפרטים ידנית"
BLOCK_ONLY = "נקראו הפרטים שבכותרת ובטבלת השינויים. השרטוט עצמו לא נקרא"
NOT_NOW = "קריאת הקובץ לא הצליחה כרגע. אפשר לנסות שוב או למלא ידנית"
PAUSE_AFTER = 3        # the reading service did not answer this many times in a row: wait
PAUSE_MINUTES = 10
PAUSE_KEY = "plan_reader_paused_until"
PAUSE_WHY_KEY = "plan_reader_paused_why"  # 'credit' or 'key': the reading service waits for a person; '' = it did not answer
LOOK_SECONDS = 20      # a reader with nothing to do now looks again this often while files still wait
_reader_lock = threading.Lock()
_readers = []
FIRST = "אוטומטית, גרסה ראשונה"  # who decided, when the first edition of a plan became valid with nobody asked
FIRST_BY_ITSELF = True
_place_lock = threading.Lock()  # two files of one plan are placed one after the other, so they never open it twice
_scan_lock = threading.Lock()


def db():
    return core.db()


def _now():
    return dt.datetime.now().isoformat(timespec="minutes")


def _who(c):
    return f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() or c["email"] or ""


def can_manage(me, site_id):
    """Approves, corrects and sets up the site's plans: the administrator, or a role that may change plans (the supervisor)."""
    if me is None:
        return False
    if me["is_guest"]:
        return core._guest_sees(me, site_id)  # a one-hour guest sees the supervisor's view and changes nothing
    return bool(me["is_admin"]) or any("plans" in core.role_sections(r, True, site_id) for r in core._roles_cached(me, site_id))


def upload_disciplines(me, site_id):
    """The disciplines this person may upload in: all (None) for who manages the plans, else the ones assigned to them."""
    if can_manage(me, site_id):
        return None
    if me is None or me["is_guest"] or not core.may_open(me, site_id, "plans_view"):
        return []
    return [r[0] for r in db().execute("SELECT discipline FROM plan_people WHERE site_id=? AND contact_id=? ORDER BY discipline",
                                       (site_id, me["id"]))]


# ---------- buildings, floors and heights ----------

def buildings(site_id):
    """The site's buildings. Taken from the invoices the first time (or one building, named as the site)."""
    d = db()
    rows = d.execute("SELECT * FROM plan_buildings WHERE site_id=? ORDER BY id", (site_id,)).fetchall()
    if rows:
        return rows
    site = d.execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
    if site is None:
        return []
    known = [(k, x["label"]) for k, x in core.site_floors(site_id).items()] if has_request_context() else []
    if len(known) < 2:
        known = [(known[0][0] if known else "", site["name"])]
    for k, name in known:
        d.execute("INSERT INTO plan_buildings(site_id, key, name) VALUES (?,?,?)", (site_id, k, name))
    d.commit()
    return d.execute("SELECT * FROM plan_buildings WHERE site_id=? ORDER BY id", (site_id,)).fetchall()


KNOWN_AKA = {"התבור 46": "בית העמודים"}  # said by the user, 2026-12-23


def aka_of(b):
    return KNOWN_AKA.get(R.clean(b["name"]), "") if b["aka"] is None else b["aka"]


def aka_names(b):
    """The other names of a building, written with commas between them."""
    return [x for x in (R.norm_title(x) for x in aka_of(b).split(",")) if x]


def folder_building(site_id, folders):
    """The building the folders of a file name, the innermost first. Another name (which may be the name of the whole site
    too) counts only when no folder says the building's own name."""
    rows = buildings(site_id)
    for names_of in (lambda b: [R.norm_title(b["name"])], aka_names):
        for folder in reversed(folders):
            t = R.norm_title(folder)
            hit = [b for b in rows if any(n and n in t for n in names_of(b))]
            if len(hit) == 1:
                return hit[0]["name"]
    return ""


def _named_in(rows, text):
    """The buildings a text names, by name or number."""
    t = R.norm_title(text)
    return [b["id"] for b in rows if t and (R.norm_title(b["name"]) in t or (b["key"] and re.search(rf"(?<!\d){re.escape(b['key'])}(?!\d)", t))
                                            or any(re.search(r"\d", n) and re.search(rf"(?<!\d){re.escape(n)}(?!\d)", t) for n in aka_names(b)))]


def _by_word(rows, text):
    """The building that 'בניין העמודים' or 'בניין התבור' names with no number: the one with that other name, or, for the
    word of the address that they share, the only one with no other name. None when it does not tell."""
    word = re.search(r"(?<![א-ת])בניי?ן ה?([א-ת]{3,})(?! ?\d)(?![א-ת])", R.norm_title(text))
    own = lambda b: {w for n in aka_names(b) for w in R._name_words(n)} - R._ANY_PROJECT
    if not word or word[1] in R._ANY_PROJECT:
        return None
    hit = [b["id"] for b in rows if word[1] in own(b)] or ([b["id"] for b in rows if not own(b)] if all(word[1] in R._name_words(b["name"]) for b in rows) else [])
    return hit[0] if len(hit) == 1 else None


def _any_name(rows, text):
    """The buildings a text names in any way, also by another name with no number."""
    t = R.norm_title(text)
    return set(_named_in(rows, text)) | {b["id"] for b in rows if any(n in t for n in aka_names(b))}


def building_of(site_id, *texts, building="", folder="", sure=False):
    """(the building a file belongs to, whether it is clear). The only building when the site has one; (None, True) for a
    file of several buildings ('44-46'); (None, False) when nothing says. A name without a number that is only another name
    of a building counts only where a building is named, never in a title: there it can be the name of the whole site.
    sure = without that name, which is the project's on every sheet of some planners."""
    rows = buildings(site_id)
    if len(rows) == 1:
        return rows[0]["id"], True
    if len({tuple(x) for x in map(lambda part: _any_name(rows, part), re.split(r"[\\/+&]", building)) if len(x) == 1}) > 1:
        return None, True  # 'בית העמודים / התבור 44'
    for text in (building, folder):
        hit = _named_in(rows, text)
        if len(hit) == 1:
            return hit[0], True
    for text in (building, *texts):
        if _by_word(rows, text):
            return _by_word(rows, text), True
    for text in texts:  # the first that names a building decides, also when it names several
        hit = _named_in(rows, text)
        if hit:
            return (hit[0] if len(hit) == 1 else None), True
    if len(_named_in(rows, building)) > 1:
        return None, True
    if sure:
        return None, False
    t = R.norm_title(building)
    hit = [b["id"] for b in rows if any(n in t for n in aka_names(b))]
    return (hit[0], True) if len(hit) == 1 else (None, False)


def building_clash(site_id, folder, *texts):
    """The building's name written in the file, when it is not the building of the folder it lies in; else ''."""
    rows = buildings(site_id)
    for text in texts if folder and len(rows) > 1 else ():
        t = R.norm_title(text)
        hit = [b["name"] for b in rows if R.norm_title(b["name"]) in t]
        if len(_named_in(rows, text)) == 1 and hit and hit != [folder]:
            return hit[0]
    return ""


# 'קרקע' that is the soil itself and not the ground floor: a soil report, the soil consultant, underground, the ceiling over the floor
_SOIL = "".join(rf"(?<!(?<![א-ת]){w} )" for w in ("דוח", "דוחות", "יועץ", "יועצי", "מי", "סקר", "סקרי", "תת", "בדיקת", "בדיקות", "חקירת", "עוגן", "עוגני", "קידוח", "קידוחי", "עבודות", "תקרת", "מעל"))
_GROUND_WORD = re.compile(r"(?<!קומת )(?<!מפלס )" + _SOIL + r"(?<![א-ת])קרקע(?![א-ת])")


def floors_written(text):
    """The floors named on a sheet or in a planner's index, where the ground floor may be called just 'קרקע'."""
    return core.floors_in(_GROUND_WORD.sub("קומת קרקע", R.clean(text)))


def doc_floors(f):
    """Floor keys a file names in words; the foundations when it is a foundations plan with no level."""
    read = core.floors_in if f.get("discipline") in ("קרקע", "ביסוס וקרקע", "יועץ קרקע") else floors_written
    keys = list(dict.fromkeys(read(", ".join(f.get("floors") or [])) + read(f.get("title_written") or f.get("title") or "")))
    if not keys and not f.get("levels") and re.search(r"ביסוס|יסודות|כלונס|רפסוד", f.get("title") or ""):
        keys = ["raft"]
    return keys


def floor_label(key, label=""):
    return label or ("יסודות" if key == "raft" else core.FLOOR_LABEL(key) if key else "")


def building_floors(site_id, b):
    """The building's floors top down: key, name, relative level and height above sea level, all as the plans write them.
    Heights differ between buildings and between floors, so they are never typed in, assumed or carried over: a floor's
    height above sea level comes only from a plan of that floor (written on it, or that plan's own ±0.00 plus the level).
    abs_from says which plan. Read once per request."""
    cache = g.setdefault("_plan_floors", {}) if has_request_context() else {}
    if b["id"] in cache:
        return [{**r} for r in cache[b["id"]]]
    found = []
    for r in db().execute("""SELECT p.id, p.level, p.title, e.fields, e.state FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id
                             WHERE p.site_id=? AND p.cancelled_at IS NULL AND p.kind IN ('תוכנית','סכמה עקרונית') AND (p.building_id=? OR p.building_id IS NULL)
                             AND e.state IN ('current','pending') ORDER BY e.state='current' DESC, e.id DESC""", (site_id, b["id"])):
        if not any(x["id"] == r["id"] for x in found):  # the valid edition speaks for its plan; before the first approval, the waiting one
            found.append({"id": r["id"], "level": r["level"], "title": r["title"], "f": json.loads(r["fields"] or "{}")})
    named = []
    for x in found:  # a floor's name, as a plan of that level writes it: in its title or text, or beside the level
        keys = doc_floors(x["f"])
        if x["level"] is not None and len(keys) == 1:
            named.append({"rel": x["level"], "key": keys[0], "label": ""})
        for lv in x["f"].get("levels") or []:
            keys = core.floors_in(lv.get("name") or "")
            if len(keys) == 1:
                named.append({"rel": lv["rel"], "key": keys[0], "label": ""})
    named = [n for n in named if len({m["key"] for m in named if abs(m["rel"] - n["rel"]) < 0.02}) == 1]
    by_hand = [{"rel": r["rel"], "key": r["floor_key"] or "", "label": r["label"] or ""} for r in
               db().execute("SELECT * FROM plan_levels WHERE building_id=? ORDER BY rel", (b["id"],))]
    levels = [x["level"] for x in found if x["level"] is not None]
    rows = R.floor_rows(levels, [n for n in named if any(abs(n["rel"] - v) < 0.02 for v in levels)] + by_hand)
    for r in rows:
        here = [x for x in found if x["level"] is not None and any(abs(x["level"] - v) < 0.02 for v in r["all"])]
        r["name"] = floor_label(r["key"], r["label"])  # '' = no plan names it: the level stands for it
        r["level"], r["abs"], r["abs_from"] = R.level_text(r["rel"]), None, ""
        for x in here:
            height = R.height_of(x["f"], x["level"])
            if height is not None:
                r["abs"], r["abs_from"] = f"{height:.2f}", x["title"]
                r["rel"], r["level"] = x["level"], R.level_text(x["level"])
                break
        r["low"] = r["rel"] < -0.6 if not r["key"] else core._floor_zone(r["key"]) == "basement"
    cache[b["id"]] = rows
    return [{**r} for r in rows]


def zeros_of(site_id, b):
    """What the building's plans write for ±0.00 above sea level: [{'abs', 'n' plans}], the most common first."""
    count = {}
    for r in db().execute("""SELECT e.fields FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id WHERE p.site_id=? AND p.cancelled_at IS NULL
                             AND (p.building_id=? OR p.building_id IS NULL) AND e.state='current'""", (site_id, b["id"])):
        z = json.loads(r["fields"] or "{}").get("zero_abs")
        if z is not None:
            count[z] = count.get(z, 0) + 1
    return [{"abs": f"{z:.2f}", "n": n} for z, n in sorted(count.items(), key=lambda x: -x[1])]


def _row_of(rows, level):
    return next((r for r in rows if level is not None and any(abs(x - level) < 0.02 for x in r["all"])), None)


def _height_no(row, rows):
    """Where a floor stands in the section: by its level; one known only by name, next to the named floors around it."""
    if row["rel"] is not None:
        return row["rel"], 0
    no = core.FLOOR_ORDER(row["key"])
    if row["key"] in ("roof", "raft"):
        return no * 100, no
    known = [(core.FLOOR_ORDER(r["key"]), r["rel"]) for r in rows if r["key"] and r["rel"] is not None]
    under, over = [rel for n, rel in known if n < no], [rel for n, rel in known if n > no]
    return (max(under) + 0.01 if under else min(over) - 0.01 if over else no * 3.3), no


# ---------- taking a file in ----------

def file_problem(data, ext):
    """Why this file is not taken, or ''. The content has to be what the name says."""
    if ext not in EXTS:
        return "סוג הקובץ לא נתמך. אפשר להעלות PDF, DWG, DXF, Excel ו-Word"
    if len(data) > MAX_FILE:
        return "הקובץ גדול מ-50MB"
    head = data[:1024]
    ok = {".pdf": b"%PDF" in head, ".dwg": head[:4] == b"AC10", ".xlsx": head[:2] == b"PK", ".docx": head[:2] == b"PK",
          ".xls": head[:4] == b"\xd0\xcf\x11\xe0", ".doc": head[:4] == b"\xd0\xcf\x11\xe0",
          ".dxf": head[:18] == b"AutoCAD Binary DXF" or b"SECTION" in head}[ext]
    return "" if ok else "תוכן הקובץ לא מתאים לסיומת שלו"


def _store(site_id, data, ext):
    folder = os.path.join(core.UPLOAD_DIR, "plans", str(site_id))
    os.makedirs(folder, exist_ok=True)
    if shutil.disk_usage(folder).free < len(data) + KEEP_FREE:
        raise OSError("no space")
    name = f"{uuid.uuid4().hex}{ext}"
    with open(os.path.join(folder, name), "wb") as fh:
        fh.write(data)
    return "/".join(("plans", str(site_id), name))


def twins_of(site_id, filename):
    """The editions of the last days that are the same file in another format (one name, another ending)."""
    def stem(name):
        return R.clean(os.path.splitext(name or "")[0]).lower()
    ext, me = os.path.splitext(filename or "")[1].lower(), stem(filename)
    since = (dt.datetime.now() - dt.timedelta(days=2)).isoformat(timespec="minutes")
    return [r for r in db().execute("SELECT * FROM plan_editions WHERE site_id=? AND uploaded_at>=? AND legacy_plan_id IS NULL", (site_id, since))
            if stem(r["original_name"]) == me and r["ext"] != ext]


def ingest(site_id, data, filename, by="", by_id=None, source="upload", hints=None, drive_file_id=None, drive_url=None):
    """Takes one file in. Returns (what, edition id): 'new' (waits to be read), 'same' (this exact file is already here),
    'joined' (another format of an edition that is here), or 'refused' with the reason instead of an id."""
    d = db()
    ext = os.path.splitext(filename or "")[1].lower()
    problem = file_problem(data, ext)
    if problem:
        return "refused", problem
    sha = hashlib.sha256(data).hexdigest()
    known = d.execute("SELECT id FROM plan_editions WHERE site_id=? AND sha256=? UNION SELECT edition_id FROM plan_files WHERE site_id=? AND sha256=?",
                      (site_id, sha, site_id, sha)).fetchone()
    if known:
        return "same", known[0]
    try:
        path = _store(site_id, data, ext)
    except OSError:
        if not drive_file_id:
            return "refused", "אין מספיק מקום פנוי בשרת לשמירת הקובץ"
        path = None  # the server is full: the file stays in Drive and is opened from there
    twins = twins_of(site_id, filename)
    drawing = ext in (".dwg", ".dxf")
    if drawing and twins:
        d.execute("INSERT INTO plan_files(site_id, edition_id, file_path, ext, original_name, sha256) VALUES (?,?,?,?,?,?)",
                  (site_id, twins[-1]["id"], path, ext, filename, sha))
        d.commit()
        return "joined", twins[-1]["id"]
    eid = d.execute(
        """INSERT INTO plan_editions(site_id, state, title, hints, file_path, ext, original_name, sha256, size, source, drive_file_id, drive_url,
               uploaded_at, uploaded_by, uploaded_by_id) VALUES (?,'reading',?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (site_id, os.path.splitext(filename)[0], json.dumps(hints or {}, ensure_ascii=False), path, ext, filename, sha, len(data), source,
         drive_file_id, drive_url, _now(), by, by_id)).lastrowid
    for t in twins:  # the drawing file came first and nobody could read it: it goes under the sheet that arrived now
        if t["ext"] in (".dwg", ".dxf") and t["doc_id"] is None and t["state"] in ("reading", "review"):
            d.execute("INSERT INTO plan_files(site_id, edition_id, file_path, ext, original_name, sha256) VALUES (?,?,?,?,?,?)",
                      (site_id, eid, t["file_path"], t["ext"], t["original_name"], t["sha256"]))
            d.execute("DELETE FROM plan_editions WHERE id=?", (t["id"],))
            d.execute("UPDATE plan_intake SET edition_id=?, state='same', done_at=COALESCE(done_at,?) WHERE edition_id=?", (eid, intake.now(), t["id"]))
    d.commit()
    return "new", eid


def edition_bytes(e):
    """The edition's file: from the app's disk, else from Drive. None when it is in neither, or when the file in Drive was
    replaced since: another content is never given as this edition."""
    if e["file_path"]:
        path = os.path.join(core.UPLOAD_DIR, *e["file_path"].replace("\\", "/").split("/"))
        if os.path.exists(path):
            with open(path, "rb") as fh:
                return fh.read()
    if "drive_file_id" in e.keys() and e["drive_file_id"] and drive_storage.can_read():
        data = drive_storage.download(e["drive_file_id"])
        if not e["sha256"] or hashlib.sha256(data).hexdigest() == e["sha256"]:
            return data
    return None


# ---------- reading in the background ----------

def _minutes_ago(n):
    return (dt.datetime.now() - dt.timedelta(minutes=n)).isoformat(timespec="minutes")


def stopped():
    """The intake was stopped by a person, or in the server's settings (PLAN_INTAKE_OFF=1), for all the sites."""
    return os.environ.get("PLAN_INTAKE_OFF", "").strip() not in ("", "0") or bool(db().execute("SELECT 1 FROM app_settings WHERE key=? AND value='1'", (STOP_KEY,)).fetchone())


def set_stopped(on):
    db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (STOP_KEY, "1" if on else "0"))
    if not on:
        end_pause()
    db().commit()


def _claim():
    """The next file to read: first the ones not tried yet, so files that keep failing never hold up the rest."""
    d = db()
    stale = _minutes_ago(STALE_READ_MINUTES)
    r = d.execute("SELECT id FROM plan_editions WHERE state='reading' AND (read_started IS NULL OR read_started<?) ORDER BY read_started IS NOT NULL, read_started, id LIMIT 1", (stale,)).fetchone()
    if r is None:
        return None
    got = d.execute("UPDATE plan_editions SET read_started=?, read_starts=COALESCE(read_starts,0)+1 WHERE id=? AND state='reading' AND (read_started IS NULL OR read_started<?)",
                    (_now(), r["id"], stale)).rowcount
    d.commit()
    return d.execute("SELECT * FROM plan_editions WHERE id=?", (r["id"],)).fetchone() if got else 0


def reader_paused_until():
    """Until when the reading rests because the service did not answer, or ''."""
    r = db().execute("SELECT value FROM app_settings WHERE key=?", (PAUSE_KEY,)).fetchone()
    return r[0] if r and (r[0] or "") > dt.datetime.now().isoformat(timespec="seconds") else ""


def pause_why():
    r = db().execute("SELECT value FROM app_settings WHERE key=?", (PAUSE_WHY_KEY,)).fetchone()
    return r[0] or "" if r else ""


def _pause(why=""):
    until = (dt.datetime.now() + dt.timedelta(minutes=PAUSE_MINUTES)).isoformat(timespec="seconds")
    db().executemany("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", [(PAUSE_KEY, until), (PAUSE_WHY_KEY, why)])
    db().commit()


def end_pause():
    """A person asked to go on: no waiting for the end of the pause."""
    db().execute("DELETE FROM app_settings WHERE key IN (?,?)", (PAUSE_KEY, PAUSE_WHY_KEY))


def keep_reading():
    """The reader's thread: goes on by itself after a pause and when a file's next try is due, with no page open."""
    while True:
        try:
            read_waiting()
            with core.app.app_context():
                if stopped() or not db().execute("SELECT 1 FROM plan_editions WHERE state='reading' LIMIT 1").fetchone():
                    return
        except Exception:  # a busy database, for one: the line goes on
            core.app.logger.exception("the plan reader stumbled")
        time.sleep(LOOK_SECONDS)


def read_waiting():
    """Reads the waiting files one after another until none is left, or until the reading service stops answering."""
    down = 0
    while True:
        with core.app.app_context():
            if reader_paused_until() or stopped():
                return
            e = _claim()
            if e is None:
                first_in_force()
                drive_keep.start()
                read_legends()
                check_docs.prepare()
                return
            if e:
                down = 0 if read_edition(e) else down + 1
                if down >= PAUSE_AFTER and not reader_paused_until():
                    _pause()


def kick_reader():
    if core.app.config.get("TESTING"):
        for e in db().execute("SELECT * FROM plan_editions WHERE state='reading' ORDER BY id").fetchall():
            read_edition(e)
        first_in_force()
        drive_keep.start()
        return
    first_in_force()
    drive_keep.start()
    n = db().execute("SELECT COUNT(*) FROM (SELECT 1 FROM plan_editions WHERE state='reading' LIMIT ?)", (READERS,)).fetchone()[0] or int(bool(_legends_to_read()))
    if not n or stopped():
        return
    with _reader_lock:
        _readers[:] = [t for t in _readers if t.is_alive()]
        while len(_readers) < n:
            t = threading.Thread(target=keep_reading, name="plan-reader", daemon=True)
            _readers.append(t)
            t.start()


_legend_try = [0.0]  # when the last try failed: another one only after RETRY_MINUTES


def _legends_to_read():
    if not plan_reader.available() or reader_paused_until() or time.time() - _legend_try[0] < RETRY_MINUTES * 60:
        return []
    return [e for e in _index_editions() if e["ext"] == ".pdf" and e["sha256"] and plan_reader.legend_before(e["sha256"]) is None]


def read_legends():
    """Reads the key to the letters in the drawings' numbers, once for each planner's index."""
    if stopped():
        return
    for e in _legends_to_read():
        try:
            data = edition_bytes(e)
            if data is None:
                continue
            (plan_reader.read if core.app.config.get("TESTING") else plan_reader.read_apart)(data, plan_reader.LEGEND, "")
        except (plan_reader.NoSecondTry, plan_reader.TooHeavy) as exc:
            core.app.logger.warning("the key of index %s cannot be read: %s", e["id"], exc)
            plan_reader.keep_legend(e["sha256"], {"groups": []})
        except Exception as exc:
            core.app.logger.warning("the key of index %s was not read: %s", e["id"], exc)
            _legend_try[0] = time.time()
            return


def legends(site_id, trade=""):
    """What the letters in the drawings' numbers mean, as each planner wrote in their index: [{discipline, doc_id, groups}]"""
    out = []
    for e in _index_editions(site_id):
        key = plan_reader.legend_before(e["sha256"]) or {}
        groups = [{"title": R.clean(g.get("title")).strip(":. "), "rows": rows} for g in key.get("groups") or []
                  if (rows := [{"code": R.clean(r.get("code")), "words": R.clean(r.get("words"))} for r in g.get("rows") or [] if R.clean(r.get("code")) and R.clean(r.get("words"))])]
        if groups and trade in ("", e["discipline"]):
            out.append({"discipline": e["discipline"], "doc_id": e["doc_id"], "groups": groups})
    return out


def _index_editions(site_id=None):
    """The newest edition of every planner's index, with its trade."""
    out = {}
    for e in db().execute("""SELECT e.*, p.discipline FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id WHERE p.kind=? AND p.cancelled_at IS NULL AND e.state IN ('current','pending')
                             AND (? IS NULL OR p.site_id=?) ORDER BY COALESCE(e.edition_date,''), e.id""", (R.INDEX, site_id, site_id)):
        out[e["doc_id"]] = e
    return list(out.values())


def _title_block(data):
    """What the sheet's title block says in the file's own text; {} when it cannot be told."""
    if data is None:
        return {}
    try:
        return (plan_reader.title_block if core.app.config.get("TESTING") else plan_reader.title_block_apart)(data)
    except Exception as exc:  # a damaged file, or one with nothing written in it
        core.app.logger.info("no title block in the text: %s", exc)
        return {}


def read_edition(e):
    """Reads one file and puts it in its place. A file that cannot be read goes to the supervisor with the reason.
    False when the reading service did not answer."""
    raw, how, trouble, answered, data = {}, "", "", True, None
    finished = lambda: db().execute("UPDATE plan_editions SET read_starts=0, wait_since=NULL WHERE id=?", (e["id"],))  # it ended, well or not: the server stood
    hint = " ".join(r["hint"] for r in db().execute("SELECT hint FROM plan_offices WHERE site_id=? ORDER BY confirmed_at DESC LIMIT 10", (e["site_id"],)) if r["hint"])
    try:
        data = edition_bytes(e) if (e["read_starts"] or 0) <= MAX_STARTS else None
        if (e["read_starts"] or 0) > MAX_STARTS:
            trouble = TOO_HEAVY
        elif data is None:
            trouble = "הקובץ לא נמצא בשרת"
        else:
            raw, how = (plan_reader.read if core.app.config.get("TESTING") else plan_reader.read_apart)(data, e["ext"], hint)
    except plan_reader.TooHeavy as exc:
        core.app.logger.warning("plan %s is too heavy: %s", e["id"], exc)
        trouble = TOO_HEAVY
    except plan_reader.ServerBusy as exc:
        core.app.logger.warning("plan %s waits: %s", e["id"], exc)
        if not e["wait_since"] or e["wait_since"] > _minutes_ago(WAIT_LIMIT_MINUTES):
            db().execute("UPDATE plan_editions SET read_started=NULL, read_starts=0, wait_since=COALESCE(wait_since,?) WHERE id=?", (_now(), e["id"]))
            db().commit()
            return False
        trouble = "לא היה בשרת מספיק זיכרון פנוי לקריאת הקובץ. אפשר לנסות שוב או למלא ידנית"
    except plan_reader.ServiceClosed as exc:  # nothing to do with this file: it keeps its place and its tries
        core.app.logger.error("the reading service is closed (%s): %s", exc.why, exc)
        finished()
        db().execute("UPDATE plan_editions SET read_started=NULL WHERE id=?", (e["id"],))
        _pause(exc.why)
        return False
    except plan_reader.NoSecondTry as exc:
        core.app.logger.warning("plan %s was read to no use: %s", e["id"], exc)
        trouble = "הקובץ נקרא ולא התקבלו ממנו פרטים, או שהקריאה ארכה יותר מדי. יש למלא את הפרטים ידנית"
    except plan_reader.ReaderUnavailable as exc:
        core.app.logger.warning("plan %s was not read: %s", e["id"], exc)
        answered = False
        if intake.try_later(e["id"]):  # stays in line: _claim takes it again after RETRY_MINUTES
            finished()
            db().execute("UPDATE plan_editions SET read_started=? WHERE id=?", (_minutes_ago(STALE_READ_MINUTES - RETRY_MINUTES), e["id"]))
            db().commit()
            return False
        trouble = NOT_NOW
    except Exception:
        core.app.logger.exception("plan %s could not be read", e["id"])
        trouble = "קריאת הקובץ נכשלה. אפשר לנסות שוב או למלא ידנית"
    if e["ext"] == ".pdf" and how != "text":
        block = _title_block(data if data is not None else edition_bytes(e))
        if block and trouble:  # what is written in the title block tells which plan and edition it is: nobody has to type it
            raw, how, trouble = {**block, "note": BLOCK_ONLY}, "claude", ""
        elif raw:
            raw = plan_reader.filled(raw, block)
    finished()
    db().commit()
    try:
        f = R.normalize(raw, core.PLAN_DISCIPLINES)
        with _place_lock:
            place(e["id"], f, how, trouble)
            intake.was_read(e["id"], trouble)
            db().commit()
    except Exception:
        db().rollback()
        core.app.logger.exception("plan %s could not be placed", e["id"])
        db().execute("UPDATE plan_editions SET state='review', reasons=? WHERE id=?",
                     (json.dumps([["read", "קריאת הקובץ נכשלה. אפשר לנסות שוב או למלא ידנית"]], ensure_ascii=False), e["id"]))
        intake.was_read(e["id"], "קריאת הקובץ נכשלה. אפשר לנסות שוב או למלא ידנית")
        db().commit()
    return answered


def edition_fields(e):
    f = R.normalize({})
    f.update(json.loads(e["fields"] or "{}"))
    f["file_date"] = R.file_date(e["original_name"]) if "original_name" in e.keys() else ""
    return f


def _level_of(f):
    """The one level a plan is of; None for a section, a stairs sheet or a plan of several levels."""
    rels = {x["rel"] for x in f["levels"]}
    return rels.pop() if f["kind"] == "תוכנית" and len(rels) == 1 else None


def office_key(name):
    """One office however its name is written: with 'בע"מ' or without, with a dash or a space."""
    t = re.sub(r"\b(בע ?מ|ltd|limited)\b", " ", R.norm_title(re.sub(r"[\"'׳״.]", "", R.clean(name))))
    return re.sub(r"\s+", " ", t).strip()


def office_known(site_id, name):
    key = office_key(name)
    keys = {office_key(r["office"]) for r in db().execute("SELECT office FROM plan_offices WHERE site_id=?", (site_id,))}
    return key in keys or bool(difflib.get_close_matches(key, keys, 1, 0.9))


def own_title(f):
    """The name as the sheet itself writes it: files are matched to plans by it. What is shown may be the index's name."""
    return f.get("title_written") or f["title"]


def _identity(f, bid):
    return {"kind": f["kind"], "discipline": f["discipline"], "track": f["track"], "title": own_title(f), "sheet_no": f["sheet_no"],
            "building_id": bid, "level": _level_of(f), "floors": set(doc_floors(f)), "edition": f["edition"], "items": f["items"],
            "changes": f["changes"], "edition_date": f["edition_date"]}


def _docs_for_match(site_id):
    items = {}
    for r in db().execute("""SELECT e.doc_id, e.fields FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE p.site_id=? AND p.kind='רשימה' AND p.cancelled_at IS NULL
                             AND e.state IN ('current','pending') ORDER BY e.edition_date, e.id""", (site_id,)):
        items[r["doc_id"]] = json.loads(r["fields"] or "{}").get("items")
    last = {}
    for r in db().execute("""SELECT e.doc_id, e.edition, e.edition_date, e.fields FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE p.site_id=?
                             AND e.state IN ('current','pending') ORDER BY e.edition_date, e.id""", (site_id,)):
        f = json.loads(r["fields"] or "{}")
        last[r["doc_id"]] = {"edition": r["edition"], "edition_date": r["edition_date"], "changes": f.get("changes") or [], **({"title": f["title_written"]} if f.get("title_written") else {})}
    return [{**dict(r), "floors": set(json.loads(r["floors"] or "[]")), "items": items.get(r["id"]), **last.get(r["id"], {"edition": None})}
            for r in db().execute("SELECT * FROM plan_docs WHERE site_id=? AND cancelled_at IS NULL", (site_id,))]


def place(eid, f, how="", trouble=""):
    """Decides where a file that was read goes: to approval when everything is clear, else to the supervisor to check,
    with the reasons in words."""
    d = db()
    e = d.execute("SELECT * FROM plan_editions WHERE id=?", (eid,)).fetchone()
    hints = json.loads(e["hints"] or "{}")
    reasons = []
    if hints.get("only") and f["discipline"] and f["discipline"] != hints.get("discipline"):
        reasons.append(["discipline", f"בקובץ נקרא התחום {f['discipline']}, והוא הועלה בתחום {hints.get('discipline')}"])
    for k in ("title", "discipline", "edition", "stage", "kind", "track"):  # what a person wrote wins over what was read
        if hints.get(k):
            f[k] = hints[k]
    f["kind"] = f["kind"] or hints.get("folder_kind", "") or ("תוכנית" if hints.get("title") else "")
    f["discipline"] = f["discipline"] or hints.get("folder_discipline", "")
    f["track"] = f["track"] or hints.get("folder_track", "")
    if how == "claude" and not f["title"] and not hints.get("kind"):
        f["title"] = _title_not_written(e, f)
    if not hints.get("kind"):
        f["kind"] = R.drawing_kind(f["kind"], f["title"], f["sheet_no"], f["discipline"], _level_of(f))
        if R.one_item(f, e["original_name"]):
            f.update(_as_detail(f, e))
        if not f["edition_date"] and not f["changes"]:
            f["edition_date"] = _date_at_top(e)
    if f["kind"] == "רשימה" and not hints.get("title") and R.restored(f) and not re.search("שחזור|שימור", f["title"]):
        f["title"] += " - שחזור"  # the same office has a list of the new items under the same name
    f["file_date"] = R.file_date(e["original_name"])
    if trouble:
        reasons.append(["read", trouble])
    elif not how and not f["title"]:
        reasons.append(["read", "קובץ מהסוג הזה לא נקרא אוטומטית. יש למלא את הפרטים"])
    elif not f["title"]:
        reasons.append(["title", "שם התוכנית לא נמצא בקובץ" if how == "claude" else "קריאת תוכניות אוטומטית לא מופעלת. יש למלא את הפרטים"])
    if f["title"] and not f["kind"]:
        reasons.append(["kind", "לא ברור אם זו תוכנית, רשימה, נספח או מפרט"])
    if f["title"] and not f["discipline"]:
        reasons.append(["discipline", "התחום לא נמצא בקובץ"])
    folder = hints.get("folder_building", "")
    named = lambda sure: building_of(e["site_id"], f["title"], e["original_name"], building=f["building"], folder=folder, sure=sure)
    bid, clear = named(True)
    principle = f["kind"] in (R.SCHEME, R.INDEX) and len(buildings(e["site_id"])) > 1
    first = index_building(e["site_id"], f, e["original_name"], first=True)[0] if how == "claude" else None
    if principle and f["kind"] == R.SCHEME and not R.says_principle(f):  # called a scheme by its drawing alone: it may be one building's
        principle = (first or bid) is None
    if principle:  # good for every building, whatever folder or name it came with
        bid, clear = None, True
    elif first:  # the planner's index comes before what the sheet says
        bid, clear = first, True
    if not clear:
        bid, clear = index_building(e["site_id"], f, e["original_name"])
    if not clear:
        bid, clear = named(False)
    f["sheet_by_index"] = number_by_index(e["site_id"], bid, f, e["original_name"])
    name_by_index(e["site_id"], bid, f, hints)
    f["other_site"] = other_site(e["site_id"], f["project"])
    if f["other_site"]:
        reasons.append(["site", f"בקובץ כתוב הפרויקט {f['other_site']}, והוא נמצא בתיקייה של האתר הזה"])
    elif how == "claude" and f["title"]:
        stranger = not_of_site(e["site_id"], f)
        if stranger:
            reasons.append(["site", stranger])
    other = "" if principle else building_clash(e["site_id"], folder, f["building"], f["title"], e["original_name"])
    if other:
        reasons.append(["building", f"בקובץ כתוב {other}, והוא נמצא בתיקייה של {folder}"])
    if not clear and f["kind"] in (*R.DRAWINGS, "רשימה"):
        reasons.append(["building", "לא ברור לאיזה בניין הקובץ שייך"])
    if how == "claude" and f["title"]:
        # a small detail often has no title block: who issued it is then not known, and that alone holds nothing back
        if f["office"] and not office_known(e["site_id"], f["office"]):
            reasons.append(["office", f"קובץ ראשון של {f['office']}. אישור אחד של הפרטים, והבאים ייקלטו לפיו"])
    docs = [x for x in _docs_for_match(e["site_id"]) if principle or not (clear and bid is None and x["building_id"])]  # a plan of all the buildings is no edition of one's
    listed = {R.norm_sheet(x["key"]) for _id, disc, index in _indexes(e["site_id"]) if disc == f["discipline"] for x in index["sheets"]}
    verdict, ids, why = R.match_doc({**_identity(f, bid), "listed": listed}, docs) if f["title"] and f["kind"] else ("doubt", [], "")
    if verdict == "doubt" and why:
        reasons.append(["doubt", why])
    f["rivals"] = ids[:4] if verdict != "new" else []  # the plans it may be an edition of: a person compares them
    doc_id = ids[0] if verdict == "same" else None
    if doc_id:
        reasons += _order_reasons(doc_id, e["id"], f)
    f["building_id"], f["all_buildings"] = bid, bid is None and clear
    after = later_one(doc_id, f, hints) if how == "claude" and [r[0] for r in reasons] == ["older"] else None
    d.execute("UPDATE plan_editions SET fields=?, title=?, edition=?, edition_date=?, stage=?, read_how=? WHERE id=?",
              (json.dumps(f, ensure_ascii=False), f["title"] or e["title"], f["edition"], f["edition_date"], f["stage"], how, eid))
    if after is not None:
        to_history(e, after, doc_id)
        drop_empty_docs(e["site_id"])
        return
    if not reasons:
        doc_id = doc_id or new_doc(e["site_id"], f, bid)
    d.execute("UPDATE plan_editions SET state=?, reasons=?, doc_id=? WHERE id=?",
              ("review" if reasons else "pending", json.dumps(reasons, ensure_ascii=False), doc_id, eid))
    drop_empty_docs(e["site_id"])
    if how == "claude":
        issues = R.find_issues(f, e["original_name"] or "")
        z = height_question(e["site_id"], bid, f, doc_id)
        twin = sheet_question(e["site_id"], bid, f, eid)
        open_issues(eid, issues + [x for x in (z, twin) if x])
    if f["kind"] == R.INDEX and not reasons and e["state"] in ("reading", "review"):  # it tells what sheets that came before it are
        reconsider(e["site_id"])
        settle_by_index(e["site_id"])


def other_site(site_id, project):
    """The name of another site of the app that a file gives as its project; '' when it names this one too, or none."""
    names = {r["id"]: r["name"] for r in db().execute("SELECT id, name FROM sites")}
    t = f" {R.norm_title(project)} "
    hit = {i for i, name in names.items() if R.norm_title(name) and f" {R.norm_title(name)} " in t}
    return "" if site_id in hit or len(hit) != 1 else names[hit.pop()]


def site_marks(site_id):
    """What a plan of this site carries: {'names': names and addresses of its project, 'jobs': the planners' job numbers}.
    Written in the settings, and learned from each file a person confirmed. Before the first of these, from the plans in force."""
    r = db().execute("SELECT value FROM app_settings WHERE key=?", (f"plan_marks:{site_id}",)).fetchone()
    if r:
        return json.loads(r["value"])
    out = {"names": [], "jobs": []}
    for e in db().execute("SELECT fields FROM plan_editions WHERE site_id=? AND state='current' ORDER BY id", (site_id,)):
        _learn(out, json.loads(e["fields"] or "{}"))
    return out


def save_marks(site_id, marks):
    db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (f"plan_marks:{site_id}", json.dumps(marks, ensure_ascii=False)))


def _learn(marks, f):
    for key, val in (("names", f.get("project")), ("names", f.get("address")), ("jobs", f.get("job_no"))):
        if key == "jobs" and re.fullmatch(r"(\d)\1{2,}", val or ""):
            continue  # '9999' stands where an office has no number yet: it would fit plans of its other projects
        if val and val not in marks[key] and not (key == "names" and R.names_place(val, marks["names"])):
            marks[key].append(val)


def not_of_site(site_id, f):
    """Why a plan for execution is not known to be of this site; '' when it carries a job number, a name or an address of
    the site, or is no plan for execution. A detail with no title block at all has nowhere to write them."""
    said = [f.get("project"), f.get("address"), f.get("building"), f["title"]]
    if f["stage"] != R.EXECUTION or f["kind"] not in R.DRAWINGS or (f["kind"] == R.DETAIL and not any((*said[:3], f.get("job_no"), f["office"]))):
        return ""
    s, marks = db().execute("SELECT name, address FROM sites WHERE id=?", (site_id,)).fetchone(), site_marks(site_id)
    names = [s["name"], (s["address"] or "").split(",")[0], *marks["names"]] + [x for b in buildings(site_id) for x in (b["name"], *aka_names(b))]
    jobs = marks["jobs"] + [R.index_job(index["sheets"]) for _id, disc, index in _indexes(site_id) if disc == f["discipline"]]
    if R.has_job(f, jobs) or any(R.names_place(x, names) for x in said if x):
        return ""
    found = ", ".join(x for x in (f.get("project") and f"פרויקט {f['project']}", f.get("address") and f"כתובת {f['address']}", f.get("job_no") and f"מספר עבודה {f['job_no']}") if x)
    return "תוכנית לביצוע שלא זוהתה כשייכת לאתר, לפי מספר עבודה או לפי שם וכתובת. " + (f"כתוב בה: {found}" if found else "לא כתוב בה אף אחד מהם")


# ---------- a planner's index of drawings ----------

def _indexes(site_id):
    """The newest edition of each index: [(plan_docs id, discipline, fields)]"""
    out = {}
    for r in db().execute("""SELECT p.id, p.discipline, e.fields FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id WHERE p.site_id=? AND p.kind=?
                             AND p.cancelled_at IS NULL AND e.state IN ('current','pending') ORDER BY COALESCE(e.edition_date,''), e.id""", (site_id, R.INDEX)):
        f = json.loads(r["fields"] or "{}")
        f["sheets"] = [{**x, "key": k} for x, k in zip(f.get("sheets") or [], R.index_keys(f.get("sheets") or []))]
        out[r["id"]] = (r["id"], r["discipline"], f)
    return list(out.values())


def _index_rows(rows, index):
    """[(row of an index, the ids of the buildings it names)]. Another name of a building counts, as long as it tells rows apart."""
    sheets = index["sheets"]
    titles = [x["title"] for x in sheets]
    called = {b["id"]: R.other_names(titles, b["key"], b["name"]) for b in rows}
    site = [b["id"] for b in rows if sheets and all(any(n in R.norm_title(t) for n in aka_names(b)) for t in titles)]  # the project's name in every row
    return [(x, tuple(sorted(set(_named_in(rows, x["title"])) | {i for i in _any_name(rows, x["title"]) if i not in site}
                             | {i for i, words in called.items() if words & set(R.norm_title(x["title"]).split())}))) for x in sheets]


def _title_not_written(e, f):
    """The name of a file that carries none: a planner's index is called what it is, as a table of numbers and names often has
    no heading, and a sheet is called as the planner's index calls its number. '' when neither tells."""
    named = R.drawing_kind("רשימה", os.path.splitext(e["original_name"] or "")[0]) == R.INDEX
    if f["discipline"] and f.get("sheets") and (f["kind"] == R.INDEX or named):
        return f"רשימת תוכניות {f['discipline']}"
    rows = [x["title"] for _id, disc, index in _indexes(e["site_id"]) if disc == f["discipline"] for x in index["sheets"]
            if f["sheet_no"] and x["title"] and R.same_sheet(x["key"], f["sheet_no"])]
    return rows[0] if len(set(rows)) == 1 else ""


def _other_floor(f, title):
    """Whether a row of an index is of another floor than the sheet with its number: one of the two numbers is wrong, or the
    index is older than a sheet whose number passed to another. Such a row says nothing about the sheet."""
    mine, row = set(doc_floors(f)), set(floors_written(title))
    return bool(mine and row and not mine & row)


def name_by_index(site_id, bid, f, hints):
    """The planner's index comes first for a plan's name (a rule of the user): the name in the row of the sheet's number. The
    number, the edition and the date are only ever the sheet's own. What the sheet calls itself stays in title_written."""
    if f["kind"] not in R.DRAWINGS or not f["sheet_no"] or not f["title"] or hints.get("title") or hints.get("by_hand") or f.get("checked"):
        return False
    names = {x["title"] for _id, disc, index in _indexes(site_id) if disc == f["discipline"] for x, ids in _index_rows(buildings(site_id), index)
             if x["title"] and R.same_sheet(x["key"], f["sheet_no"]) and (bid is None or not ids or bid in ids) and not _other_floor(f, x["title"])}
    if len(names) != 1:
        names = {own_title(f)}  # also when a name taken from the index before does not hold now
    if names == {f["title"]}:
        return False
    f["title_written"], f["title"] = own_title(f), names.pop()
    if f["title_written"] == f["title"]:
        f["title_written"] = ""
    return True


def index_building(site_id, f, filename, first=False):
    """The building of a file by its row in the planner's index; (None, False) when no row fits. A row that names no building,
    among rows that name several, is a plan of the whole site. first = before asking the sheet itself: then only by the
    number on the sheet, and not by a row of another floor."""
    rows, name, found = buildings(site_id), os.path.splitext(filename or "")[0], set()
    for _id, disc, index in _indexes(site_id):
        if disc == f["discipline"]:
            listed = _index_rows(rows, index)
            several = len({ids for _x, ids in listed if len(ids) == 1}) > 1
            found |= {ids or (tuple(b["id"] for b in rows) if several else ()) for x, ids in listed
                      if R.same_sheet(x["key"], f["sheet_no"] or ("" if first else name)) and not (first and _other_floor(f, x["title"]))}
    found -= {()}
    if len(found) != 1:
        return None, False
    hit = found.pop()
    return (hit[0] if len(hit) == 1 else None), True


def number_by_index(site_id, bid, f, filename):
    """The number the planner's index gives the sheet when the one written on it belongs there to another floor, and the index
    and the file's name agree on another; else ''. It is only told: a plan's number is the one written on it."""
    rows, floors = buildings(site_id), set(doc_floors(f))
    for _id, disc, index in _indexes(site_id) if floors and f["sheet_no"] and f["kind"] in R.DRAWINGS else ():
        listed = [(x["key"], set(floors_written(x["title"]))) for x, ids in _index_rows(rows, index) if bid is None or not ids or bid in ids] if disc == f["discipline"] else []
        own = [keys for no, keys in listed if R.norm_sheet(no) == R.norm_sheet(f["sheet_no"])]
        if len(own) == 1 and own[0] and not own[0] & floors:
            fit = [no for no, keys in listed if keys == floors and re.search(rf"(?<![\w]){re.escape(no)}(?![\w])", filename or "")]
            if len(fit) == 1:
                return fit[0]
    return ""


def index_checks(site_id):
    """Each planner's index against what is held of that trade: [{doc_id, discipline, rows, extra}]. A row with no building
    in its name counts for all of them."""
    blds, held = buildings(site_id), {}
    for e in db().execute("SELECT * FROM plan_editions WHERE site_id=? AND state IN ('review','pending','current') ORDER BY id", (site_id,)):
        f = json.loads(e["fields"] or "{}")
        if f.get("kind") in R.DRAWINGS and not f.get("other_site"):
            held.setdefault(f.get("discipline"), []).append(
                {"sheet_no": f.get("sheet_by_index") or f.get("sheet_no") or "", "name": os.path.splitext(e["original_name"] or "")[0], "title": f.get("title") or e["original_name"], "building_id": f.get("building_id"),
                 "edition": e["edition"] or "", "edition_date": e["edition_date"] or "", "id": e["id"], "doc_id": e["doc_id"]})
    out = []
    for doc_id, disc, f in _indexes(site_id):
        if f.get("sheets"):
            rows = []
            for x, hit in _index_rows(blds, f):
                rows.append({**x, "building_id": hit[0] if len(hit) == 1 and len(blds) > 1 else None})
            rows, extra = R.check_index(rows, held.get(disc, []))
            out.append({"doc_id": doc_id, "discipline": disc, "date": f.get("edition_date") or "", "rows": rows, "extra": extra})
    return out


def index_note(check, bid):
    """What one building has of an index: {n, have, missing, old}"""
    rows = [r for r in check["rows"] if r["building_id"] in (None, bid)]
    count = lambda s: sum(r["state"] == s for r in rows)
    return {"doc_id": check["doc_id"], "discipline": check["discipline"], "n": len(rows), "have": len(rows) - count("missing"), "missing": count("missing"), "old": count("old")}


def _date_at_top(e):
    """The date at the head of a small PDF that is on this disk, by its own text; '' when there is none."""
    path = os.path.join(core.UPLOAD_DIR, *(e["file_path"] or "").replace("\\", "/").split("/")) if e["file_path"] else ""
    if e["ext"] != ".pdf" or not path or not os.path.exists(path) or os.path.getsize(path) > SMALL_PDF:
        return ""
    try:
        with open(path, "rb") as fh:
            return R.date_at_top(plan_reader.pdf_text(fh.read(), 1))
    except Exception as exc:  # a damaged file: the date stays unknown
        core.app.logger.warning("no text in plan %s: %s", e["id"], exc)
        return ""


def missing_dates():
    """Editions already taken in with no date, when the file does write one: a date with the month's name was not understood before."""
    d = db()
    for e in d.execute("SELECT * FROM plan_editions WHERE read_how='claude' AND COALESCE(edition_date,'')='' AND state IN ('current','pending','replaced')").fetchall():
        f, raw = edition_fields(e), plan_reader.read_before(e["sha256"])
        got = R.normalize(raw, core.PLAN_DISCIPLINES) if raw else f
        day = got["edition_date"] or ("" if got["changes"] else _date_at_top(e))
        if day:
            f.update(edition_date=day, doc_date=got["doc_date"] or f["doc_date"], changes=got["changes"] or f["changes"])
            d.execute("UPDATE plan_editions SET edition_date=?, fields=? WHERE id=?", (day, json.dumps(f, ensure_ascii=False), e["id"]))


def _as_detail(f, e):
    """One item's page out of a list, as the detail it is, by the name its file was given."""
    return {"kind": R.DETAIL, "title": R.clean(os.path.splitext(e["original_name"] or "")[0]) or f["title"]}


def details_out_of_lists():
    """Pages of one item that were taken in as a whole list, before that was told apart: they stood in the list's place."""
    d = db()
    for e in d.execute("""SELECT e.* FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE p.kind='רשימה' AND e.read_how='claude' AND e.state IN ('current','pending')
                          AND NOT EXISTS (SELECT 1 FROM plan_editions x WHERE x.doc_id=e.doc_id AND x.id<>e.id)""").fetchall():
        f = edition_fields(e)
        if R.one_item(f, e["original_name"]):
            f.update(_as_detail(f, e))
            d.execute("UPDATE plan_editions SET fields=?, title=? WHERE id=?", (json.dumps(f, ensure_ascii=False), f["title"], e["id"]))
            d.execute("UPDATE plan_docs SET kind=?, title=? WHERE id=?", (f["kind"], f["title"], e["doc_id"]))


def _order_reasons(doc_id, eid, f):
    """An edition that is older than, or numbered the same as, one that is already here."""
    out = []
    for c in db().execute("SELECT * FROM plan_editions WHERE doc_id=? AND id<>? AND state IN ('current','pending')", (doc_id, eid)):
        order = R.edition_order(f, edition_fields(c))
        if order == -1 and c["state"] == "current":
            out.append(["older", f"המהדורה ישנה מזו שבתוקף ({c['edition'] or R._heb(c['edition_date'] or '')}). אישור ישמור אותה בהיסטוריה"])
        elif order == 0:
            out.append(["same_no", f"כבר יש מהדורה {c['edition'] or R._heb(c['edition_date'] or '')} של התוכנית הזאת, עם תוכן אחר"])
    return out[:1]


def one_in_force():
    """A plan with two editions in force, both issued for execution: the later was approved with no mark of its stage on the
    sheet, and its table of changes says it. The earlier goes to the history."""
    d = db()
    for (doc_id,) in d.execute("SELECT doc_id FROM plan_editions WHERE state='current' AND doc_id IS NOT NULL GROUP BY doc_id HAVING COUNT(*)>1").fetchall():
        rows = [(e, edition_fields(e)) for e in d.execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='current'", (doc_id,))]
        rows = [(e, f) for e, f in rows if R.for_work(f)]
        last = next(((e, f) for e, f in rows if all(x["id"] == e["id"] or R.edition_order(f, g) == 1 for x, g in rows)), None)
        if last and len(rows) > 1:
            for e, _f in rows:
                if e["id"] != last[0]["id"]:
                    d.execute("UPDATE plan_editions SET state='replaced', replaced_by=? WHERE id=?", (last[0]["id"], e["id"]))
                    core.audit(e["site_id"], "מהדורה ישנה נשמרה בהיסטוריה", f"{e['title']} מהדורה {e['edition'] or ''}, אוטומטית")
            _update_doc(doc_id, last[1], last[1].get("building_id"))


def dates_of_unnumbered():
    """Editions with no number that were taken in by the date in their title block, which stays the first issue's."""
    d = db()
    for e in d.execute("SELECT * FROM plan_editions WHERE read_how='claude' AND COALESCE(edition,'')='' AND state IN ('current','pending','replaced')").fetchall():
        f = edition_fields(e)
        day = "" if json.loads(e["hints"] or "{}").get("edition_date") else R.table_date(f)
        if f["changes"] and day > (e["edition_date"] or "") == f["doc_date"]:
            f["edition_date"] = day
            d.execute("UPDATE plan_editions SET edition_date=?, fields=? WHERE id=?", (day, json.dumps(f, ensure_ascii=False), e["id"]))


def names_by_index(site_id):
    """The names of the plans already here, by the planner's index."""
    d = db()
    for e in d.execute("""SELECT e.* FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE e.site_id=? AND p.cancelled_at IS NULL AND e.read_how='claude'
                          AND e.state IN ('pending','current') ORDER BY e.id""", (site_id,)).fetchall():
        f = edition_fields(e)
        if name_by_index(site_id, f.get("building_id"), f, json.loads(e["hints"] or "{}")):
            d.execute("UPDATE plan_editions SET fields=?, title=? WHERE id=?", (json.dumps(f, ensure_ascii=False), f["title"], e["id"]))
            if e["state"] == "current" or not d.execute("SELECT 1 FROM plan_editions WHERE doc_id=? AND state='current'", (e["doc_id"],)).fetchone():
                d.execute("UPDATE plan_docs SET title=? WHERE id=?", (f["title"], e["doc_id"]))


def numbers_as_written():
    """Sheets whose number was changed by the planner's index get back the one written on them; what the index says stays a note."""
    d = db()
    for e in d.execute("SELECT * FROM plan_editions WHERE fields LIKE '%\"sheet_written\": \"_%'").fetchall():
        f = edition_fields(e)
        written = f.pop("sheet_written", "")
        if written and not f.get("checked"):
            f["sheet_by_index"], f["sheet_no"] = f["sheet_no"], written
            if e["state"] in ("pending", "current") and e["doc_id"]:
                d.execute("UPDATE plan_docs SET sheet_no=? WHERE id=?", (written, e["doc_id"]))
        d.execute("UPDATE plan_editions SET fields=? WHERE id=?", (json.dumps(f, ensure_ascii=False), e["id"]))


def settle_by_index(site_id):
    """Plans taken in before the planner's index: their name and building by it, and a note when it gives a sheet another
    number. The building is changed only while the plan became valid by itself and has one edition; a scheme got "every
    building" by a rule and not by a person, so one that names its building is put there also after it was approved."""
    d = db()
    names_by_index(site_id)
    for e in d.execute("""SELECT e.* FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE e.site_id=? AND p.cancelled_at IS NULL AND e.read_how='claude'
                          AND e.state IN ('pending','current')
                          AND NOT EXISTS (SELECT 1 FROM plan_editions x WHERE x.doc_id=e.doc_id AND x.id<>e.id)""", (site_id,)).fetchall():
        f, hints = edition_fields(e), json.loads(e["hints"] or "{}")
        if f["kind"] not in R.DRAWINGS or R.says_principle(f) or hints.get("by_hand") or f.get("checked"):
            continue
        scheme = f["kind"] == R.SCHEME
        if not scheme and e["state"] == "current" and e["decided_by"] != FIRST:
            continue
        bid = index_building(site_id, f, e["original_name"], first=True)[0]
        clear = bool(bid)
        if not clear:
            bid, clear = building_of(site_id, own_title(f), e["original_name"], building=f["building"], folder=hints.get("folder_building", ""), sure=True)
        if not clear:
            bid, clear = index_building(site_id, f, e["original_name"])
        was = (f.get("building_id"), f.get("sheet_by_index") or "")
        if clear and (bid or not scheme):
            f.update(building_id=bid, all_buildings=bid is None)
        number = f["sheet_by_index"] = number_by_index(site_id, f.get("building_id"), f, e["original_name"])
        if was != (f.get("building_id"), number):
            d.execute("UPDATE plan_editions SET fields=? WHERE id=?", (json.dumps(f, ensure_ascii=False), e["id"]))
            d.execute("UPDATE plan_docs SET building_id=? WHERE id=?", (f.get("building_id"), e["doc_id"]))
            if number and not d.execute("SELECT 1 FROM plan_issues WHERE edition_id=? AND key LIKE 'index_no:%'", (e["id"],)).fetchone():
                open_issues(e["id"], [sheet_question(site_id, f.get("building_id"), f, e["id"])])


def _surely_older(f, new):
    """Whether what was read is without doubt an earlier edition of the same sheet. The edition's number decides, also when
    the dates say otherwise: no earlier edition is issued after a later one, so one of the dates was written or read
    wrongly (date_clash says so). What was issued for execution is not put aside for a later edition that was not."""
    f, new = {**f, "title": own_title(f)}, {**new, "title": own_title(new)}
    same = lambda k, norm: norm(f[k]) == norm(new[k])
    a, b = _level_of(f), _level_of(new)
    history = R.one_history({**f, "floors": doc_floors(f)}, {**new, "floors": doc_floors(new)})
    named = history or same("title", R.norm_title) and same("sheet_no", R.norm_sheet) or R.one_plan({**f, "level": a}, {**new, "level": b}) \
        or R.renumbered({**f, "floors": doc_floors(f)}, {**new, "floors": doc_floors(new)}) \
        or f["kind"] == "רשימה" and R.list_trade(f["title"]) == R.list_trade(new["title"]) and bool(R.same_items(f, new))
    return bool(R.is_earlier(f, new) and named and f["kind"] == new["kind"] and (new["stage"] == f["stage"] or R.for_work(new))
                and (history or a is None or b is None or abs(a - b) < 0.02))


def date_clash(e):
    """An earlier edition of the plan that carries a later date than this one, in words; '' when there is none."""
    f = edition_fields(e)
    if not e["doc_id"] or not f["edition_date"] or e["state"] not in ("current", "pending"):
        return ""
    for c in db().execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='replaced' AND edition_date>? ORDER BY id DESC", (e["doc_id"], f["edition_date"])):
        if f["edition"] and c["edition"] and R.edition_order(edition_fields(c), f) == -1:
            return f"התאריכים לא מסתדרים: במהדורה {c['edition']} כתוב {R._heb(c['edition_date'])}, ובמהדורה {f['edition']} כתוב {R._heb(f['edition_date'])}"
    return ""


def later_one(doc_id, f, hints):
    """The valid edition that a file is surely older than, or None. What a person took out of the history is left to them."""
    if hints.get("not_old"):
        return None
    return next((c for c in db().execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='current'", (doc_id,)) if _surely_older(f, edition_fields(c))), None)


def to_history(e, after, doc_id):
    db().execute("UPDATE plan_editions SET state='replaced', reasons='[]', doc_id=?, replaced_by=?, decided_at=?, decided_by=? WHERE id=?",
                 (doc_id, after["id"], _now(), BY_ITSELF, e["id"]))
    core.audit(e["site_id"], "מהדורה ישנה נשמרה בהיסטוריה", f"{e['title']} מהדורה {e['edition'] or ''}, אוטומטית")


def new_doc(site_id, f, bid):
    return db().execute(
        "INSERT INTO plan_docs(site_id, kind, discipline, track, building_id, title, sheet_no, level, floors, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (site_id, f["kind"], f["discipline"], f["track"], bid, f["title"], f["sheet_no"], _level_of(f), json.dumps(doc_floors(f)), _now())).lastrowid


def drop_empty_docs(site_id):
    """A plan whose only edition turned out to belong to another plan is no plan."""
    db().execute("DELETE FROM plan_docs WHERE site_id=? AND NOT EXISTS (SELECT 1 FROM plan_editions e WHERE e.doc_id=plan_docs.id)", (site_id,))


def _update_doc(doc_id, f, bid):
    db().execute("UPDATE plan_docs SET kind=?, discipline=?, track=?, building_id=?, title=?, sheet_no=?, level=?, floors=? WHERE id=?",
                 (f["kind"], f["discipline"], f["track"], bid, f["title"], f["sheet_no"], _level_of(f), json.dumps(doc_floors(f)), doc_id))


def sheet_question(site_id, bid, f, eid):
    """The same sheet number on another plan of the same planner: whoever issued them has to correct one."""
    no = R.norm_sheet(f["sheet_no"])
    if not no or f["kind"] not in R.DRAWINGS:
        return None
    if f.get("sheet_by_index"):
        return {"key": R._key("index_no", no), "order": False, "text": f"על התוכנית כתוב מספר גיליון {f['sheet_no']}. לפי רשימת התוכניות של המתכנן ושם הקובץ זה גיליון {f['sheet_by_index']}"}
    me = (R.norm_title(own_title(f)), _level_of(f), doc_floors(f))
    for r in db().execute("SELECT * FROM plan_editions WHERE site_id=? AND id<>? AND state IN ('review','pending','current') ORDER BY id", (site_id, eid)):
        o = edition_fields(r)
        if R.norm_sheet(o["sheet_no"]) == no and o["discipline"] == f["discipline"] and o.get("building_id") == bid and (R.norm_title(own_title(o)), _level_of(o), doc_floors(o)) != me:
            floor = ", ".join(o["floors"]) if R.norm_title(own_title(o)) == me[0] else ""
            return {"key": R._key("sheet", no), "order": False, "text": f"מספר הגיליון {f['sheet_no']} מופיע גם על \"{o['title']}\"" + (f" ({floor})" if floor else "")}
    return None


def height_question(site_id, bid, f, doc_id):
    """Two plans of the same floor that give different heights above sea level: a question to the planners. Different
    heights in different buildings or floors are normal."""
    level = _level_of(f)
    mine = R.height_of(f, level)
    if mine is None or bid is None:
        return None
    for r in db().execute("""SELECT p.title, e.fields FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id WHERE p.site_id=? AND p.building_id=?
                             AND p.id<>? AND p.cancelled_at IS NULL AND e.state IN ('current','pending') AND ABS(p.level-?)<0.02""", (site_id, bid, doc_id or 0, level)):
        other = R.height_of(json.loads(r["fields"] or "{}"), level)
        if other is not None and abs(other - mine) > 0.004:
            return {"key": R._key("height", level, mine, other), "order": True,
                    "text": f"הגובה מעל פני הים של מפלס {R.level_text(level)} הוא {mine:.2f} בקובץ הזה ו-{other:.2f} בתוכנית \"{r['title']}\""}
    return None


# ---------- things to clarify: one task per file ----------

def _supervisor(site_id):
    return db().execute(
        f"""SELECT c.* FROM memberships m JOIN contacts c ON c.id=m.contact_id WHERE m.site_id=? AND COALESCE(m.no_access,0)=0
            AND m.site_role IN ({','.join('?' * len(core.SITE_LEAD_ROLES))}) ORDER BY m.rowid LIMIT 1""", (site_id, *core.SITE_LEAD_ROLES)).fetchone()


def _office_words(name):
    return {w for w in office_key(name).split() if len(w) > 2 and w not in OFFICE_COMMON}


def planner_of(site_id, discipline, office):
    """The person who answers for a sheet: the planner of its trade on this site, from the office written on it. Someone
    set for the trade in the plans settings comes first; else the contact's own role and office tell. None = not known,
    and nobody is guessed: another office's planner of the same trade is not the one to ask."""
    d, words = db(), _office_words(office)
    chosen = {r[0] for r in d.execute("SELECT contact_id FROM plan_people WHERE site_id=? AND discipline=?", (site_id, discipline))}
    leads = {r[0] for r in d.execute(f"SELECT contact_id FROM memberships WHERE site_id=? AND site_role IN ({','.join('?' * len(core.SITE_LEAD_ROLES))})",
                                     (site_id, *core.SITE_LEAD_ROLES))}
    found = []
    for c in d.execute("""SELECT * FROM contacts WHERE COALESCE(is_guest,0)=0 AND id IN (SELECT contact_id FROM memberships WHERE site_id=?)
                          ORDER BY id""", (site_id,)):
        same = office_key(c["org"]) == office_key(office) if words else False
        near = len(words & _office_words(f"{c['org'] or ''} {_who(c)}"))
        if c["id"] not in chosen and (c["id"] in leads or not discipline or R.discipline_of(c["role"], core.PLAN_DISCIPLINES) != discipline or not near):
            continue
        # the office's own name in the person's name: the head of the office before its workers
        found.append((c["id"] in chosen, same, near, len(words & _office_words(_who(c))), -c["id"], c))
    return max(found, key=lambda x: x[:5])[5] if found else None


def _answers_for(site_id, f):
    """(contact or None, the name to write) of who a sheet's questions are for."""
    c = planner_of(site_id, f.get("discipline") or "", f.get("office") or "")
    if c:
        return c, _who(c)
    if f.get("office") or f.get("discipline"):
        return None, f.get("office") or f["discipline"]
    lead = _supervisor(site_id)  # the sheet does not say whose it is
    return lead, _who(lead) if lead else ""


def _place_of(site_id, f):
    """(building key, floor key) of a file as its plan writes them; None for what it does not say, or for several floors."""
    b = next((x for x in buildings(site_id) if x["id"] == f.get("building_id")), None)
    keys = doc_floors(f)
    if not keys and b:
        row = _row_of(building_floors(site_id, b), _level_of(f))
        keys = [row["key"]] if row and row["key"] else []
    return (b["key"] or None) if b else None, keys[0] if len(keys) == 1 else None


def where_is(edition_id, manage):
    """Which plan a file is, and where it stands on the plans page, in words; '' when it was not placed yet, or is not this person's to see."""
    e = db().execute("SELECT * FROM plan_editions WHERE id=?", (edition_id,)).fetchone()
    p = db().execute("SELECT * FROM plan_docs WHERE id=?", (e["doc_id"],)).fetchone() if e and e["doc_id"] else None
    if p is None or e["state"] not in ("current", "pending", "replaced") + (("review",) if manage else ()):
        return ""
    b = next((x for x in buildings(e["site_id"]) if x["id"] == p["building_id"]), None)
    floors = " ו".join(floor_label(k) for k in sorted(effective_floors(p), key=core.FLOOR_ORDER))
    return ", ".join(x for x in (f"\"{p['title']}\"", b["name"] if b else "", floors, f"מהדורה {e['edition']}" if e["edition"] else "",
                                 f"מתאריך {R._heb(e['edition_date'])}" if e["edition_date"] else "",
                                 {"pending": "מחכה לאישור", "replaced": "מהדורה קודמת", "review": "מחכה לבדיקת פרטים"}.get(e["state"], "")) if x)


def reassign_issue_tasks(site_id):
    """Open tasks of plans whose responsible was set by the system get the planner known now, and the plan's floor when the
    system left it out. What a person changed stays."""
    d, n = db(), 0
    for t in d.execute(f"""SELECT * FROM tasks WHERE site_id=? AND id IN (SELECT task_id FROM plan_issues WHERE site_id=?)
                           AND status NOT IN ({','.join('?' * len(core.CLOSED_STATUSES))})""", (site_id, site_id, *core.CLOSED_STATUSES)).fetchall():
        e = d.execute("SELECT e.* FROM plan_issues i JOIN plan_editions e ON e.id=i.edition_id WHERE i.task_id=? ORDER BY i.id LIMIT 1", (t["id"],)).fetchone()
        if e is None:
            continue
        f, was = edition_fields(e), t["assignee_text"] or ""
        if t["place_building"] is not None and t["place_floor"] is None:  # a person who chooses "no floor" leaves '' here
            building, floor = _place_of(site_id, f)
            if floor and building == t["place_building"]:
                d.execute("UPDATE tasks SET place_floor=? WHERE id=?", (floor, t["id"]))
        links = d.execute("SELECT a.raw_name, a.is_cc, c.* FROM task_assignments a JOIN contacts c ON c.id=a.contact_id WHERE a.task_id=?", (t["id"],)).fetchall()
        # the system writes the person's name both on the task and on the link; an assignment by hand does not
        ours = len(links) == 1 and links[0]["raw_name"] == was == _who(links[0]) if links else was in ("", f["office"], f["discipline"])
        c, name = _answers_for(site_id, f)
        if not ours or (name == was and [x["id"] for x in links] == ([c["id"]] if c else [])):
            continue
        d.execute("DELETE FROM task_assignments WHERE task_id=?", (t["id"],))
        d.execute("UPDATE tasks SET assignee_text=? WHERE id=?", (name, t["id"]))
        _link_responsible(t["id"], c)
        core.log_task_status(t["id"], "שינוי אחראי", f"מ-{was or 'בלי אחראי'} ל-{name or 'בלי אחראי'} (לפי המתכנן של התוכנית)")
        n += 1
    return n


def _link_responsible(task_id, c):
    if c:
        db().execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,?,1,1)", (task_id, c["id"], _who(c)))


def open_issues(eid, issues):
    """Opens one task for what is new among the file's questions, and marks as corrected the earlier editions' questions that
    this edition answers. A question asked before is never asked again."""
    d = db()
    e = d.execute("SELECT * FROM plan_editions WHERE id=?", (eid,)).fetchone()
    f = edition_fields(e)
    questions_with_their_plans(e["site_id"])
    before = d.execute("SELECT * FROM plan_issues WHERE site_id=? AND status IN ('open','note') AND (edition_id=? OR (doc_id IS NOT NULL AND doc_id=?))",
                       (e["site_id"], eid, e["doc_id"])).fetchall()
    settle_issues(e, before, {i["key"] for i in issues})
    known = {b["key"] for b in before} | {r["key"] for r in d.execute("SELECT key FROM plan_issues WHERE status='fine' AND (edition_id=? OR (doc_id IS NOT NULL AND doc_id=?))", (eid, e["doc_id"]))}
    # words the reader could not make out are no question: whoever needs them opens the file
    fresh = [i for i in issues if i["key"] not in known and (i["order"] or not i["key"].startswith("read:") or R.about_version(i["key"], i["text"]))]
    for i in fresh:
        if not R.opens_task(i["key"], i["text"], i["order"]):
            d.execute("INSERT INTO plan_issues(site_id, edition_id, doc_id, key, text, for_order, status) VALUES (?,?,?,?,?,?,'note')",
                      (e["site_id"], eid, e["doc_id"], i["key"], i["text"], int(i["order"])))
    fresh = [i for i in fresh if R.opens_task(i["key"], i["text"], i["order"])]
    if not fresh:
        return None
    today = dt.date.today().isoformat()
    n = 1
    while d.execute("SELECT 1 FROM tasks WHERE site_id=? AND public_no=?", (e["site_id"], f"{today}#ת{n}")).fetchone():
        n += 1
    lines, said = _task_lines([(i["text"], i["order"]) for i in fresh])
    text = _task_head(e, f) + said
    building, floor = _place_of(e["site_id"], f)
    who, name = _answers_for(e["site_id"], f)
    tid = d.execute(
        "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, assignee_text, place_building, place_floor) VALUES (?,?,'תוכניות',?,'פתוחה',?,?,?,?)",
        (e["site_id"], f"{today}#ת{n}", text, today, name, building, floor)).lastrowid
    for k, x in enumerate(lines, 1):
        d.execute("INSERT INTO task_subitems(task_id, position, text) VALUES (?,?,?)", (tid, k, x))
    _link_responsible(tid, who)
    core.log_task_status(tid, "פתוחה", "נפתחה מקריאת תוכנית")
    for i in fresh:
        d.execute("INSERT INTO plan_issues(site_id, edition_id, doc_id, task_id, key, text, for_order) VALUES (?,?,?,?,?,?,?)",
                  (e["site_id"], eid, e["doc_id"], tid, i["key"], i["text"], int(i["order"])))
    return tid


def _task_head(e, f):
    return f"לברר ב\"{f['title'] or e['title']}\"" + (f" מהדורה {f['edition']}" if f["edition"] else "") + ": "


def _task_lines(asked):
    """(the lines of a task that asks these [(text, before an order)], the same as one text)"""
    lines = [text + (" (לברר לפני הזמנה)" if order else "") for text, order in asked]
    return lines, lines[0] if len(lines) == 1 else " ".join(f"{k}. {x}." for k, x in enumerate(lines, 1))


def said_by_itself(text, issues):
    """Whether a task still says only what the system wrote in it: its head and questions of its plan, whichever of them were
    taken out of it since."""
    rest, n = re.subn(r'^לברר ב".*?"(?: מהדורה [^:]{1,20})?: ', "", text)
    for x in sorted(_task_lines([(i["text"], i["for_order"]) for i in issues])[0], key=len, reverse=True):
        rest = rest.replace(x, "")
    return n == 1 and not re.sub(r"\d+\.|[\s.]", "", rest)


def notes_out_of_tasks():
    """Tasks opened on plans, before that was stopped, for what the reader noticed in the drawing itself: it stays on the plan
    as a note that waits for the supervisor, and the task is closed when nobody has begun to deal with it. A task that asks
    something else too keeps only that."""
    d, today = db(), dt.date.today().isoformat()
    for t in d.execute("SELECT * FROM tasks WHERE status='פתוחה' AND id IN (SELECT task_id FROM plan_issues WHERE status='open')").fetchall():
        asked = d.execute("SELECT * FROM plan_issues WHERE task_id=? ORDER BY id", (t["id"],)).fetchall()
        needless = [i for i in asked if i["status"] == "open" and not R.opens_task(i["key"], i["text"], i["for_order"])]
        left = [i for i in asked if i["status"] == "open" and i not in needless]
        if not needless:
            continue
        if left:
            was, now = (_task_lines([(i["text"], i["for_order"]) for i in x]) for x in (asked, left))
            if not t["text"].endswith(": " + was[1]):
                continue  # a person wrote in it
            d.execute("UPDATE tasks SET text=? WHERE id=?", (t["text"][:-len(was[1])] + now[1], t["id"]))
            for line in set(was[0]) - set(now[0]):
                d.execute("DELETE FROM task_subitems WHERE task_id=? AND text=?", (t["id"], line))
        else:
            d.execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (today, t["id"]))
            d.execute("DELETE FROM task_closure_pending WHERE task_id=?", (t["id"],))
            core.log_task_status(t["id"], "בוצע", "ההערה עברה לתוכנית עצמה, ומחכה שם לאישור המפקח")
        d.executemany("UPDATE plan_issues SET status='note' WHERE id=?", [(i["id"],) for i in needless])


def plan_notes(site_id):
    """{doc id: the notes on what a plan says}: those that wait for the supervisor, those approved and those a later edition no
    longer has. None is ever deleted (a rule of the user)."""
    out = {}
    for r in db().execute("""SELECT i.*, e.edition, x.edition AS fixed_in FROM plan_issues i JOIN plan_editions e ON e.id=i.edition_id LEFT JOIN plan_editions x ON x.id=i.fixed_by
                             WHERE i.site_id=? AND i.doc_id IS NOT NULL ORDER BY i.id""", (site_id,)):
        if r["status"] == "note" or r["decided_at"] or r["status"] == "fixed" and not R.opens_task(r["key"], r["text"], r["for_order"]):
            out.setdefault(r["doc_id"], []).append(r)
    return out


def approve_note(i, decision):
    """The supervisor approves a note: who, when and what was decided are kept with it."""
    d, who = db(), _who(core.current_contact())
    d.execute("UPDATE plan_issues SET status='fine', decided_by=?, decided_at=?, decision=? WHERE id=? AND status='note'", (who, _now(), decision, i["id"]))
    title = d.execute("SELECT title FROM plan_docs WHERE id=?", (i["doc_id"],)).fetchone()[0]
    core.audit(i["site_id"], "הערה בתוכנית אושרה", f"{title}: {i['text']}" + (f" החלטה: {decision}" if decision else ""))


def settle_issues(e, before, keys):
    """Questions of earlier editions that no longer appear: corrected. When a task has none left, its closing is suggested."""
    d = db()
    if e["doc_id"] is None or e["state"] == "review":
        return
    tasks, f = set(), edition_fields(e)
    later = {r["id"] for r in d.execute("SELECT * FROM plan_editions WHERE doc_id=? AND id<>?", (e["doc_id"], e["id"])) if R.is_earlier(f, edition_fields(r))}
    for b in before:
        if b["edition_id"] != e["id"] and b["edition_id"] not in later and b["key"] not in keys:
            d.execute("UPDATE plan_issues SET status='fixed', fixed_by=? WHERE id=?", (e["id"], b["id"]))
            tasks.add(b["task_id"])
    for t in tasks:
        left = d.execute("SELECT 1 FROM plan_issues WHERE task_id=? AND status='open'", (t,)).fetchone()
        live = d.execute(f"SELECT 1 FROM tasks WHERE id=? AND status NOT IN ({','.join('?' * len(core.CLOSED_STATUSES))})", (t, *core.CLOSED_STATUSES)).fetchone()
        if not left and live:
            d.execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,NULL,?)", (t, _now()))


def questions_with_their_plans(site_id=None):
    """A question belongs to the plan that its edition belongs to now: a file may have been asked about while it still waited
    for its details and had no plan, or may have moved to another plan since."""
    db().execute("""UPDATE plan_issues SET doc_id=(SELECT e.doc_id FROM plan_editions e WHERE e.id=plan_issues.edition_id)
                    WHERE (? IS NULL OR site_id=?) AND EXISTS (SELECT 1 FROM plan_editions e WHERE e.id=plan_issues.edition_id AND e.doc_id IS NOT NULL AND e.doc_id IS NOT plan_issues.doc_id)""",
                 (site_id, site_id))


def _task_of(task_id):
    """The task that a question lives on in: the one it was opened in, or the one that it was merged into."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    for _ in range(20):
        if t is None or not t["merged_into"]:
            return t
        t = db().execute("SELECT * FROM tasks WHERE id=?", (t["merged_into"],)).fetchone()
    return None


def ask_by_the_valid_edition(e):
    """What is asked about a plan is what its valid edition says, in one task that names this edition. Editions of one plan
    may be read in any order, so an earlier one may have asked last: what only it says counts as corrected, and what it seemed
    to correct is asked again. The former words stay in the task's history, and a task in which a person wrote is left as it is."""
    d, f = db(), edition_fields(e)
    if e["read_how"] != "claude" or not e["doc_id"] or d.execute("SELECT 1 FROM plan_editions WHERE doc_id=? AND id<>? AND state='current'", (e["doc_id"], e["id"])).fetchone():
        return
    questions_with_their_plans(e["site_id"])
    past = {r[0] for r in d.execute("SELECT id FROM plan_editions WHERE doc_id=? AND state='replaced'", (e["doc_id"],))}
    rows = [r for r in d.execute("SELECT * FROM plan_issues WHERE doc_id=? ORDER BY id", (e["doc_id"],)) if r["edition_id"] in past or r["edition_id"] == e["id"]]
    if not past or not rows:
        return
    bid = f.get("building_id")
    extra = (height_question(e["site_id"], bid, f, e["doc_id"]), sheet_question(e["site_id"], bid, f, e["id"]))
    now = {i["key"] for i in R.find_issues(f, e["original_name"] or "") + [x for x in extra if x]}
    closed = lambda t: t is None or t["status"] in core.CLOSED_STATUSES
    asked, tasks = {r["key"] for r in rows if r["status"] not in ("fixed", "same")}, {}
    for r in rows:
        t = _task_of(r["task_id"]) if r["task_id"] else None
        if t is not None and not closed(t):
            tasks[t["id"]] = t
        if r["status"] in ("open", "note"):
            if r["key"] not in now and r["edition_id"] != e["id"]:
                d.execute("UPDATE plan_issues SET status='fixed', fixed_by=? WHERE id=?", (e["id"], r["id"]))
            elif r["key"] in now and r["edition_id"] > e["id"]:  # a question of an edition that was read later is not shown on this one
                d.execute("UPDATE plan_issues SET edition_id=? WHERE id=?", (e["id"], r["id"]))
        elif r["status"] == "fixed" and r["fixed_by"] in past and r["key"] in now - asked:
            note = not R.opens_task(r["key"], r["text"], r["for_order"])
            if note or not closed(t):
                asked.add(r["key"])
                d.execute("UPDATE plan_issues SET status=?, fixed_by=NULL, edition_id=? WHERE id=?", ("note" if note else "open", e["id"], r["id"]))
    if tasks:
        _one_task(e, f, tasks)


def _one_task(e, f, tasks):
    """The open tasks of a plan's questions become one, which asks what is still open in the words of the valid edition."""
    d, mine = db(), {}
    for r in d.execute("SELECT * FROM plan_issues WHERE site_id=? AND task_id IS NOT NULL ORDER BY id", (e["site_id"],)):
        t = _task_of(r["task_id"])
        if t is not None and t["id"] in tasks:
            mine.setdefault(t["id"], []).append(r)

    valid = {r[0] for r in d.execute("SELECT id FROM plan_editions WHERE doc_id=? AND state IN ('current','replaced')", (e["doc_id"],))}
    tasks = {k: t for k, t in tasks.items() if all(i["edition_id"] in valid for i in mine[k] if i["task_id"] == k) and said_by_itself(t["text"], mine[t["id"]])}
    if not tasks:
        return
    head = tasks.pop(max(tasks))
    for t in tasks.values():
        core.move_task_records(head["id"], t["id"])
        d.execute("UPDATE tasks SET status='בוטלה', merged_into=? WHERE id=?", (head["id"], t["id"]))
        core.log_task_status(t["id"], "בוטלה", f"אוחדה למשימה אחת לתוכנית, {head['id']}")
    ids = [i["id"] for k in (head["id"], *tasks) for i in mine[k] if i["edition_id"] in valid]  # a task of another plan may have been merged into it by hand
    d.execute(f"UPDATE plan_issues SET task_id=? WHERE id IN ({','.join('?' * len(ids))})", (head["id"], *ids))
    left, seen = [], set()
    for i in d.execute("SELECT * FROM plan_issues WHERE task_id=? AND status='open' ORDER BY edition_id<>?, id", (head["id"], e["id"])).fetchall():
        same = {i["key"], re.sub(r"\W", "", i["text"])}  # each of the merged tasks may have asked it, once with a comma and once without
        if same & seen:
            d.execute("UPDATE plan_issues SET status='same' WHERE id=?", (i["id"],))
        else:
            left.append(i)
        seen |= same
    if not left:
        d.execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,NULL,?)", (head["id"], _now()))
        return
    d.execute("DELETE FROM task_closure_pending WHERE task_id=? AND meeting_id IS NULL", (head["id"],))
    lines, said = _task_lines([(i["text"], i["for_order"]) for i in left])
    text = _task_head(e, f) + said
    if text != head["text"]:
        d.execute("UPDATE tasks SET text=? WHERE id=?", (text, head["id"]))
        d.execute("DELETE FROM task_subitems WHERE task_id=?", (head["id"],))
        for k, x in enumerate(lines, 1):
            d.execute("INSERT INTO task_subitems(task_id, position, text) VALUES (?,?,?)", (head["id"], k, x))
        core.log_task_status(head["id"], "הנוסח עודכן לפי המהדורה שבתוקף", f"הנוסח הקודם: {head['text']}")


def ask_by_the_valid_editions():
    """Once: tasks that stayed with the words of an earlier edition."""
    questions_with_their_plans()
    for e in db().execute("""SELECT * FROM plan_editions e WHERE state='current' AND doc_id IS NOT NULL
                             AND EXISTS (SELECT 1 FROM plan_editions x WHERE x.doc_id=e.doc_id AND x.state='replaced')""").fetchall():
        ask_by_the_valid_edition(e)


def open_issue_rows(site_id):
    """{doc id or None: [issues]} of tasks that are still open: what is shown on the plans, so only what is about the version."""
    out = {}
    for r in db().execute(f"""SELECT i.*, e.title AS e_title FROM plan_issues i JOIN tasks t ON t.id=i.task_id JOIN plan_editions e ON e.id=i.edition_id
                              WHERE i.site_id=? AND i.status='open' AND t.status NOT IN ({','.join('?' * len(core.CLOSED_STATUSES))}) ORDER BY i.id""",
                          (site_id, *core.CLOSED_STATUSES)):
        if R.about_version(r["key"], r["text"]):
            out.setdefault(r["doc_id"], []).append(r)
    return out


def corrected_tasks(site_id):
    """Tasks whose questions a later edition answered: {task id: edition}"""
    return {r["task_id"]: r["edition"] or "" for r in db().execute(
        "SELECT i.task_id, e.edition FROM plan_issues i JOIN plan_editions e ON e.id=i.fixed_by WHERE i.site_id=? AND i.status='fixed'", (site_id,))}


# ---------- decisions ----------

def confirm_fields(e, f, bid, doc_choice):
    """The supervisor checked the fields: the edition goes to approval, and the office's sheets are known from now on."""
    d, me = db(), core.current_contact()
    alone = e["doc_id"] and not d.execute("SELECT 1 FROM plan_editions WHERE doc_id=? AND id<>?", (e["doc_id"], e["id"])).fetchone()
    doc_id = doc_choice or (e["doc_id"] if alone else new_doc(e["site_id"], f, bid))
    f["building_id"] = bid
    if not f.get("other_site"):  # a person says it is of this site: so is what else carries its project or job number
        marks = site_marks(e["site_id"])
        _learn(marks, f)
        save_marks(e["site_id"], marks)
    f["other_site"] = ""  # a person looked and kept it here
    f["checked"] = 1
    if not d.execute("SELECT 1 FROM plan_editions WHERE doc_id=? AND state IN ('current','replaced')", (doc_id,)).fetchone():
        _update_doc(doc_id, f, bid)  # nothing approved yet: the plan is what this first edition says
    d.execute("UPDATE plan_editions SET doc_id=?, state='pending', reasons='[]', fields=?, title=?, edition=?, edition_date=?, stage=? WHERE id=?",
              (doc_id, json.dumps(f, ensure_ascii=False), f["title"], f["edition"], f["edition_date"], f["stage"], e["id"]))
    d.execute("UPDATE plan_issues SET doc_id=? WHERE edition_id=?", (doc_id, e["id"]))
    e = d.execute("SELECT * FROM plan_editions WHERE id=?", (e["id"],)).fetchone()
    if e["read_how"] == "claude":
        before = d.execute("SELECT * FROM plan_issues WHERE site_id=? AND status IN ('open','note') AND doc_id=?", (e["site_id"], doc_id)).fetchall()
        z = height_question(e["site_id"], bid, f, doc_id)
        settle_issues(e, before, {i["key"] for i in R.find_issues(f, e["original_name"] or "") + [x for x in (z, sheet_question(e["site_id"], bid, f, e["id"])) if x]})
    drop_empty_docs(e["site_id"])
    core.audit(e["site_id"], "אישור פרטי תוכנית", f["title"])
    if not f["office"]:
        reconsider(e["site_id"])
        return
    key = office_key(f["office"])
    hint = f"{f['office']} ({f['discipline']})" + (f": sheet numbers look like {f['sheet_no']}." if f["sheet_no"] else ".")
    d.execute("INSERT OR REPLACE INTO plan_offices(site_id, office_key, office, discipline, hint, confirmed_by, confirmed_at) VALUES (?,?,?,?,?,?,?)",
              (e["site_id"], key, f["office"], f["discipline"], hint, _who(me), _now()))
    reconsider(e["site_id"])  # files that waited only because the office was new are clear now
    if f["kind"] == R.INDEX:
        settle_by_index(e["site_id"])


def reconsider(site_id, root=None):
    """Puts the files that wait for a check in their place again, by the rules and the settings of now. Nothing is read
    again: what each file said is kept. root = the name of the linked Drive folder, when what the folders say is to be
    looked at again too. Returns how many files no longer wait for a check."""
    d, n = db(), 0
    for e in d.execute("SELECT * FROM plan_editions WHERE site_id=? AND state IN ('review','pending') AND read_how='claude' ORDER BY id", (site_id,)).fetchall():
        if d.execute("SELECT state FROM plan_editions WHERE id=?", (e["id"],)).fetchone()[0] != e["state"]:
            continue  # an index that found its place in this round has already placed it
        hints, was = json.loads(e["hints"] or "{}"), json.loads(e["fields"] or "{}")
        old = hints.get("folder_discipline", "")
        if root is not None and e["source"] == "drive":
            seen = d.execute("SELECT path FROM plan_drive_seen WHERE site_id=? AND edition_id=? ORDER BY missing, seen_at DESC LIMIT 1", (site_id, e["id"])).fetchone()
            if seen:
                hints = {k: v for k, v in hints.items() if not k.startswith("folder_")}
                hints.update(path_hints(site_id, seen["path"].split("/")[:-1], root))
        now = hints.get("folder_discipline", "")
        if e["state"] == "pending" and not (old and old != now and was.get("discipline") == old and not e["decided_at"]):
            continue  # already clear; only a trade that came from a folder read wrongly is put right
        if any(r[0] == "read" for r in json.loads(e["reasons"] or "[]")):
            continue
        raw = plan_reader.read_before(e["sha256"])
        f = R.normalize(raw, core.PLAN_DISCIPLINES) if raw else edition_fields(e)
        if not raw and old and f["discipline"] == old != now:
            f["discipline"] = ""
        d.execute("UPDATE plan_editions SET hints=?, doc_id=NULL WHERE id=?", (json.dumps(hints, ensure_ascii=False), e["id"]))
        drop_empty_docs(site_id)
        place(e["id"], f, "claude")
        n += e["state"] == "review" and d.execute("SELECT state FROM plan_editions WHERE id=?", (e["id"],)).fetchone()[0] == "pending"
    reassign_issue_tasks(site_id)  # who the planners are may be known only now
    return n


def first_in_force():
    """The first edition of a plan becomes valid by itself, with what has to be checked in it shown on it. An edition that
    replaces a valid one waits for a person, and so does what a person took back or left waiting, a file that is no longer
    in the folder, and two editions with no telling which is later. A site is looked at only when all its files were
    read, so that of several editions that came together the last one is taken."""
    if not FIRST_BY_ITSELF:
        return
    with _place_lock:
        d, by_site, docs = db(), {}, {}
        for e in d.execute("""SELECT e.* FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE e.state='pending' AND p.cancelled_at IS NULL
                              AND NOT EXISTS (SELECT 1 FROM plan_editions c WHERE c.doc_id=e.doc_id AND c.state='current')
                              AND NOT EXISTS (SELECT 1 FROM plan_editions c WHERE c.site_id=e.site_id AND c.state='reading') ORDER BY e.id""").fetchall():
            docs.setdefault(e["doc_id"], []).append(e)
        for mine in docs.values():
            if any(json.loads(e["hints"] or "{}").get("by_hand") for e in mine):
                continue
            here = [e for e in mine if e["gone"] not in GONE]
            last = [e for e in here if all(o is e or R.edition_order(edition_fields(e), edition_fields(o)) == 1 for o in here)]
            if last:
                noted = bool(concerns(last[0]))
                approve(last[0], FIRST)
                by_site.setdefault(last[0]["site_id"], []).append(noted)
        for site_id, noted in by_site.items():
            n, m = len(noted), sum(noted)
            tell_users(site_id, ("תוכנית אחת נכנסה לתוקף" if n == 1 else f"{n} תוכניות נכנסו לתוקף")
                       + ("" if not m else ". יש בה מה לבדוק לפני שימוש" if n == 1 else f". ב-{m} מהן יש מה לבדוק לפני שימוש" if m > 1 else ". באחת מהן יש מה לבדוק לפני שימוש") + ".")
        d.commit()


def left_to_a_person(eid):
    """A person decided that this edition waits: it does not become valid by itself."""
    hints = json.loads(db().execute("SELECT hints FROM plan_editions WHERE id=?", (eid,)).fetchone()[0] or "{}")
    db().execute("UPDATE plan_editions SET hints=? WHERE id=?", (json.dumps({**hints, "by_hand": 1}, ensure_ascii=False), eid))


def approve(e, by=""):
    """by = who decided when it was no person; its news is then told once for all. Makes the edition the current one of its stage; the one before it goes to the history. An edition older than the
    current one goes straight to the history. Returns 'current' or 'replaced'."""
    d, f = db(), edition_fields(e)
    now, who = _now(), by or _who(core.current_contact())
    valid = d.execute("SELECT * FROM plan_editions WHERE doc_id=? AND id<>? AND state='current'", (e["doc_id"], e["id"])).fetchall()
    peers = [c for c in valid
             if (c["stage"] or "לא מוגדר") in (e["stage"] or "לא מוגדר", "לא מוגדר") or R.for_work(f) and R.for_work(edition_fields(c))]
    newer = next((c for c in valid if (c in peers or R.for_work(edition_fields(c))) and R.is_earlier(f, edition_fields(c))), None)
    if newer is not None:
        d.execute("UPDATE plan_editions SET state='replaced', replaced_by=?, decided_at=?, decided_by=? WHERE id=?", (newer["id"], now, who, e["id"]))
        core.audit(e["site_id"], "מהדורה ישנה נשמרה בהיסטוריה", f"{e['title']} מהדורה {e['edition'] or ''}")
        return "replaced"
    for c in peers:
        d.execute("UPDATE plan_editions SET state='replaced', replaced_by=? WHERE id=?", (e["id"], c["id"]))
    d.execute("UPDATE plan_editions SET state='current', decided_at=?, decided_by=?, decide_note=NULL WHERE id=?", (now, who, e["id"]))
    for c in d.execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='pending'", (e["doc_id"],)).fetchall():
        if c["read_how"] == "claude" and not json.loads(c["hints"] or "{}").get("not_old") and _surely_older(edition_fields(c), f):
            to_history(c, e, c["doc_id"])
    others = [c for c in d.execute("SELECT stage FROM plan_editions WHERE doc_id=? AND id<>? AND state='current'", (e["doc_id"], e["id"]))]
    if R.for_work(f) or not any(c["stage"] == R.EXECUTION for c in others):
        _update_doc(e["doc_id"], f, f.get("building_id"))
    if peers:
        d.execute("UPDATE plan_docs SET recheck=NULL WHERE id=?", (e["doc_id"],))
        flag_dependents(e)
    ask_by_the_valid_edition(d.execute("SELECT * FROM plan_editions WHERE id=?", (e["id"],)).fetchone())
    core.audit(e["site_id"], "אישור מהדורה", f"{e['title']} מהדורה {e['edition'] or ''}" + (f", במקום {peers[0]['edition'] or ''}" if peers else "") + (f", {by}" if by else ""))
    if not by:
        tell_people(e, peers[0] if peers else None)
    return "current"


def undo(e):
    """Takes an approval or a rejection back: the edition waits for approval again, and what it replaced is valid again."""
    d = db()
    back = d.execute("SELECT * FROM plan_editions WHERE replaced_by=? AND doc_id=? AND state='replaced' ORDER BY decided_at DESC", (e["id"], e["doc_id"])).fetchall()
    seen = set()
    for c in back:
        if c["decided_by"] == BY_ITSELF:  # it was never valid: it waits as before
            d.execute("UPDATE plan_editions SET state='pending', replaced_by=NULL, decided_at=NULL, decided_by=NULL WHERE id=?", (c["id"],))
            continue
        if edition_fields(c)["stage"] not in seen and R.edition_order(edition_fields(e), edition_fields(c)) != -1 and (c["decided_at"] or "") <= (e["decided_at"] or ""):
            seen.add(edition_fields(c)["stage"])
            d.execute("UPDATE plan_editions SET state='current', replaced_by=NULL WHERE id=?", (c["id"],))
            _update_doc(c["doc_id"], edition_fields(c), edition_fields(c).get("building_id")) if edition_fields(c)["title"] else None
    d.execute("UPDATE plan_editions SET state=?, decided_at=NULL, decided_by=NULL, decide_note=NULL WHERE id=?", ("pending" if e["doc_id"] else "review", e["id"]))
    left_to_a_person(e["id"])
    core.audit(e["site_id"], "ביטול החלטה על מהדורה", f"{e['title']} מהדורה {e['edition'] or ''}")


def not_old(e):
    """A person says that an edition which went to the history by itself is no earlier edition: it waits for its details."""
    hints = {**json.loads(e["hints"] or "{}"), "not_old": 1}
    db().execute("UPDATE plan_editions SET state='review', replaced_by=NULL, decided_at=NULL, decided_by=NULL, hints=?, reasons=? WHERE id=?",
                 (json.dumps(hints, ensure_ascii=False), json.dumps([["doubt", "הוצאה מההיסטוריה. יש לבחור אם זו תוכנית חדשה או מהדורה של תוכנית קיימת"]], ensure_ascii=False), e["id"]))
    core.audit(e["site_id"], "הוצאה מההיסטוריה", f"{e['title']} מהדורה {e['edition'] or ''}")


NO_OFFICE = "לא כתוב מי הוציא"
NO_DATE = "לא נמצא תאריך"


def name_clash(f, filename):
    """The sheet number that the file's name gives when it is of the same form as the one read and is another one."""
    no = R.norm_sheet(f["sheet_no"])
    if not re.search(r"[A-Za-zא-ת]", no) or not re.search(r"\d", no):
        return ""  # a bare number in a file's name may be anything
    name = R.clean(os.path.splitext(filename or "")[0]).upper()
    if no in R.norm_sheet(name):
        return ""
    form = r"[\s.]*".join(r"\d+" if x.isdigit() else re.escape(x) for x in re.findall(r"\d+|\D", no))
    found = re.search(rf"(?<![A-Z0-9א-ת]){form}(?!\d)", name)
    return found.group(0) if found else ""


def doubts(e):
    """What a person should look at before approving an edition that waits, in words. Empty = all is clear, and it can be
    approved together with others. Questions about what the plan says hold nothing back: they go with it (concerns)."""
    f, out = edition_fields(e), []
    if e["gone"] in GONE:
        out.append(GONE[e["gone"]])
    if e["read_how"] == "claude" and not f.get("checked"):
        if f["kind"] == "תוכנית" and not f["sheet_no"]:
            out.append("לא נמצא מספר תוכנית")
        if not f["edition_date"]:
            out.append(NO_DATE)
        other = name_clash(f, e["original_name"])
        if other:
            out.append(f"בשם הקובץ כתוב {other}, ובתוכנית {f['sheet_no']}")
        if not f["office"]:
            out.append(NO_OFFICE)
    return out


def questions(e, issues=None):
    """The open questions about what an edition says, in words. issues = the open ones of its plan, when they were read already."""
    if issues is None:
        issues = open_issue_rows(e["site_id"]).get(e["doc_id"], [])
    return [i["text"] + (" (לברר לפני הזמנה)" if i["for_order"] else "") for i in issues
           if i["edition_id"] == e["id"] or e["doc_id"] and i["edition_id"] < e["id"]]  # a question of a later edition is not of this one


def concerns(e, issues=None):
    """What is shown on an edition to whoever opens it: only what is about its version, its dates and its table of changes."""
    fine = json.loads(e["hints"] or "{}").get("fine") or ()  # what a person looked at and found right
    return [x for x in dict.fromkeys(questions(e, issues) + [index_says(e), date_clash(e), *(t for t in doubts(e) if t == NO_DATE or t in GONE.values())]) if x and x not in fine]


def mark_fine(e):
    """A person says that what is marked on a plan is right: the mark goes away wherever it is shown, and its question is closed
    with its task when nothing else is asked there. A new remark, on this edition or on a later one, is marked again."""
    d, asked = db(), open_issue_rows(e["site_id"]).get(e["doc_id"], []) if e["doc_id"] else []
    who, tasks = _who(core.current_contact()), []
    also = d.execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='current' AND id<>?", (e["doc_id"], e["id"])).fetchall() if e["doc_id"] else []
    texts = {x["id"]: concerns(x, asked) for x in [e, *also]}
    for i in asked:
        d.execute("UPDATE plan_issues SET status='fine', decided_by=?, decided_at=? WHERE id=?", (who, _now(), i["id"]))
    for t in {i["task_id"] for i in asked}:
        if not d.execute("SELECT 1 FROM plan_issues WHERE task_id=? AND status='open'", (t,)).fetchone():
            d.execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (dt.date.today().isoformat(), t))
            core.log_task_status(t, "בוצע", "הסימון בתוכנית אושר כתקין")
            tasks.append(t)
    for x in [e, *also]:
        hints = json.loads(x["hints"] or "{}")
        hints.update(fine=[*hints.get("fine", []), *texts[x["id"]]], fine_by=who)
        if x["id"] == e["id"]:
            hints.update(fine_issues=[*hints.get("fine_issues", []), *(i["id"] for i in asked)], fine_tasks=[*hints.get("fine_tasks", []), *tasks])
        d.execute("UPDATE plan_editions SET hints=? WHERE id=?", (json.dumps(hints, ensure_ascii=False), x["id"]))
    core.audit(e["site_id"], "סימון בתוכנית אושר כתקין", f"{e['title']}: " + "; ".join(texts[e["id"]]))


def unmark_fine(e):
    """The mark is shown again, and its question and task are open again."""
    d = db()
    for x in d.execute("SELECT * FROM plan_editions WHERE id=? OR doc_id=? AND state='current'", (e["id"], e["doc_id"])).fetchall():
        hints = json.loads(x["hints"] or "{}")
        for i in hints.get("fine_issues", []):
            d.execute("UPDATE plan_issues SET status='open', decided_by=NULL, decided_at=NULL WHERE id=? AND status='fine'", (i,))
        for t in hints.get("fine_tasks", []):
            if d.execute("UPDATE tasks SET status='פתוחה', closed_at=NULL WHERE id=? AND status='בוצע'", (t,)).rowcount:
                core.log_task_status(t, "פתוחה", "הסימון בתוכנית הוחזר")
        d.execute("UPDATE plan_editions SET hints=? WHERE id=?", (json.dumps({k: v for k, v in hints.items() if not k.startswith("fine")}, ensure_ascii=False), x["id"]))
    core.audit(e["site_id"], "סימון בתוכנית הוחזר", e["title"])


def links_of(site_id):
    r = db().execute("SELECT value FROM app_settings WHERE key=?", (f"plan_links:{site_id}",)).fetchone()
    return json.loads(r["value"]) if r else DEFAULT_LINKS


def flag_dependents(e):
    """A plan changed: the lists and annexes that lean on it, on the same building and floors, are marked to be checked. A new
    edition of a list or an annex only replaces its own earlier one, as a plan's does, and asks nothing of the others."""
    d = db()
    doc = d.execute("SELECT * FROM plan_docs WHERE id=?", (e["doc_id"],)).fetchone()
    if doc["kind"] not in R.DRAWINGS:
        return
    floors = effective_floors(doc)
    for x in d.execute("SELECT * FROM plan_docs WHERE site_id=? AND cancelled_at IS NULL AND id<>?", (e["site_id"], doc["id"])).fetchall():
        hit = any(src == doc["discipline"] and kind == x["kind"] and (not disc or disc == x["discipline"]) for src, kind, disc in links_of(e["site_id"]))
        theirs = effective_floors(x)
        same_place = (not x["building_id"] or not doc["building_id"] or x["building_id"] == doc["building_id"]) and (not floors or not theirs or floors & theirs)
        if hit and same_place:
            d.execute("UPDATE plan_docs SET recheck=? WHERE id=?", (f"\"{doc['title']}\" התחלפה" + (f" למהדורה {e['edition']}" if e["edition"] else ""), x["id"]))


def drop_marks_of_lists():
    """Marks to check a document that were put on it because a list changed, before lists stopped doing so."""
    d = db()
    for x in d.execute("SELECT id, site_id, recheck FROM plan_docs WHERE recheck IS NOT NULL").fetchall():
        kinds = {r[0] for r in d.execute("SELECT kind FROM plan_docs WHERE site_id=? AND ? LIKE '\"' || title || '\" התחלפה%'", (x["site_id"], x["recheck"]))}
        if kinds and not kinds & set(R.DRAWINGS):
            d.execute("UPDATE plan_docs SET recheck=NULL WHERE id=?", (x["id"],))


def effective_floors(doc):
    """The floor keys a plan belongs to: its level's floor, or the floors it names."""
    out = set(json.loads(doc["floors"] or "[]"))
    if doc["level"] is not None and doc["building_id"]:
        b = db().execute("SELECT * FROM plan_buildings WHERE id=?", (doc["building_id"],)).fetchone()
        row = _row_of(building_floors(doc["site_id"], b), doc["level"]) if b else None
        out = {row["key"]} if row and row["key"] else out
    return out


def _site_people(site_id):
    return db().execute("""SELECT DISTINCT m.site_role, m.notify_freq, c.* FROM memberships m JOIN contacts c ON c.id=m.contact_id
                           WHERE m.site_id=? AND COALESCE(m.no_access,0)=0 AND COALESCE(m.notify_freq,'')<>'כבוי'""", (site_id,)).fetchall()


def tell_people(e, old):
    """The change goes into the daily digest of the contractor's people and of the planners with a discipline on the site."""
    what = f"מהדורה {e['edition']}" if e["edition"] else "מהדורה חדשה"
    text = f"תוכנית בתוקף: \"{e['title']}\", {what}, {e['stage'] or ''}".rstrip(", ") + (f". מחליפה את מהדורה {old['edition'] or 'הקודמת'}." if old else ".")
    tell_users(e["site_id"], text)


def tell_users(site_id, text):
    planners, sent = {r[0] for r in db().execute("SELECT contact_id FROM plan_people WHERE site_id=?", (site_id,))}, set()
    for c in _site_people(site_id):
        if c["id"] in sent or (c["email"] or "").endswith(".invalid") or not (c["site_role"] in core.DESK_CONTRACTOR_ROLES or c["id"] in planners):
            continue
        sent.add(c["id"])
        core.enqueue(site_id, c, text, "יומי", "email")


def tell_supervisor(site_id, text):
    for c in _site_people(site_id):
        if c["site_role"] in core.SITE_LEAD_ROLES:
            core.enqueue(site_id, c, text, "יומי", "email")


# ---------- what is new for a person ----------

def news(site_id, me, since):
    """What happened in the site's plans after a time, newest first: [{id, doc_id, title, sub, what, css, url, at}]. An edition that
    became valid is news for everyone; what waits for a person, or a file that left the folder, for those who manage the
    plans. What the person did themselves is no news to them."""
    manage, me_name, out = can_manage(me, site_id), _who(me), []
    for e in db().execute(f"""SELECT * FROM (SELECT e.*, p.cancelled_at, EXISTS(SELECT 1 FROM plan_editions o WHERE o.replaced_by=e.id) later, CASE WHEN e.state='current' THEN e.decided_at
                              ELSE COALESCE((SELECT MAX(i.done_at) FROM plan_intake i WHERE i.edition_id=e.id AND i.state IN ('read','unread')), e.uploaded_at) END came
                              FROM plan_editions e LEFT JOIN plan_docs p ON p.id=e.doc_id WHERE e.site_id=? AND e.state IN ({"'current','pending','review'" if manage else "'current'"}))
                              WHERE cancelled_at IS NULL AND (came>? OR gone_at>?)""", (site_id, since, since)):
        left = manage and e["state"] == "current" and e["gone"] in GONE and (e["gone_at"] or "") > since
        if not left and ((e["came"] or "") <= since or e["state"] == "current" and e["decided_by"] == me_name):
            continue
        what = "הקובץ ירד מהתיקייה" if left else {"current": "מהדורה חדשה בתוקף", "pending": "מחכה לאישור", "review": "לבדיקת פרטים"}[e["state"]]
        if what == "מהדורה חדשה בתוקף" and not e["later"]:
            what = "תוכנית חדשה בתוקף"
        f, blds = edition_fields(e), {b["id"]: b["name"] for b in buildings(site_id)}
        bid, known = file_building(e, f)
        where = "" if len(blds) < 2 else blds.get(bid) or ("כל הבניינים" if known else "לא ידוע לאיזה בניין")
        among = {"url": url_for("plans_view", site_id=site_id, b=bid or next(iter(blds))) + f"#p-{e['doc_id']}", "words": f"הצגה בין תוכניות {where}" if known else "הצגה בין התוכניות"} \
            if e["doc_id"] and where and e["state"] != "review" else None
        out.append({"id": e["id"], "doc_id": e["doc_id"], "building_id": bid, "among": among, "title": e["title"] or e["original_name"], "what": what, "at": e["gone_at"] if left else e["came"],
                    "css": "check" if left or e["state"] == "review" else "wait" if e["state"] == "pending" else "new",
                    "url": url_for("plan_review", edition_id=e["id"]) if e["state"] == "review" else url_for("plan_open", edition_id=e["id"]),
                    "sub": " · ".join(x for x in (f["discipline"], f["sheet_no"], where, f"מהדורה {e['edition']}" if e["edition"] else "", R._heb(e["edition_date"] or "")) if x)})
    return sorted(out, key=lambda x: (x["at"], x["id"]), reverse=True)


# ---------- what the screens show ----------

def site_plans(site_id):
    """Every plan of the site with its editions and marks. Read once per request."""
    if has_request_context() and site_id in g.get("_site_plans", {}):
        return g._site_plans[site_id]
    d = db()
    eds = {}
    for e in d.execute("SELECT * FROM plan_editions WHERE site_id=? ORDER BY COALESCE(edition_date, uploaded_at), id", (site_id,)):
        eds.setdefault(e["doc_id"], []).append(e)
    issues, notes = open_issue_rows(site_id), plan_notes(site_id)
    week = (dt.datetime.now() - dt.timedelta(days=NEW_DAYS)).isoformat(timespec="minutes")
    out = []
    for r in d.execute("SELECT * FROM plan_docs WHERE site_id=? ORDER BY discipline, sheet_no, title", (site_id,)):
        mine = eds.get(r["id"], [])
        cur = [e for e in mine if e["state"] == "current"]
        cur = next((e for e in reversed(cur) if e["stage"] == R.EXECUTION), cur[-1] if cur else None)
        wait = [e for e in mine if e["state"] == "pending"]
        review = [e for e in mine if e["state"] == "review"]
        if not cur and not wait and not review:
            if not any(e["state"] == "replaced" for e in mine):
                continue  # only rejected editions
        show = cur or (wait or review or mine)[-1]
        name = os.path.splitext(R.clean(show["original_name"]))[0] if r["kind"] == R.DETAIL else ""  # people know a detail by its file's name
        fresh = bool(cur and (cur["decided_at"] or "") >= week and any(e["replaced_by"] == cur["id"] for e in mine))
        about = [x for x in (r["sheet_no"], f"מהדורה {show['edition']}" if show["edition"] else "", R._heb(show["edition_date"] or ""),
                             f"קובץ: {name}" if name and R.norm_title(name) != R.norm_title(r["title"]) else "") if x]
        out.append({"id": r["id"], "doc": r, "title": r["title"], "discipline": r["discipline"] or "ללא תחום", "sheet": r["sheet_no"] or "", "kind": r["kind"],
                    "building_id": r["building_id"], "level": r["level"], "floors": json.loads(r["floors"] or "[]"), "current": cur, "wait": wait, "editions": mine,
                    "issues": issues.get(r["id"], []), "notes": notes.get(r["id"], []), "to_approve": [i for i in notes.get(r["id"], []) if i["status"] == "note"], "recheck": r["recheck"], "fresh": fresh, "cancelled": bool(r["cancelled_at"]), "show": show, "latest": newer(show, wait) or show,
                    "review": review, "about": about, "sub": " · ".join([r["discipline"]] * bool(r["discipline"]) + about)})
    out.sort(key=lambda p: R.trade_order(p["discipline"]))  # inside a trade the order of the sheets' numbers stays
    if has_request_context():
        g.setdefault("_site_plans", {})[site_id] = out
    return out


def is_update(e, editions):
    """Whether the edition came after another one of its plan: only then the day its file came in says something."""
    return any(x["id"] < e["id"] and x["state"] != "rejected" for x in editions)


def updated_on(p):
    """The day the shown edition of a plan came in, when it updated an earlier one; '' for a plan's first edition."""
    e = p["show"]
    return (e["uploaded_at"] or "")[:10] if is_update(e, p["editions"]) else ""


def by_building(site_id):
    """What the app holds for each building and trade: [{name, rows: [{name, n, current, wait, check, reading}]}]. Every
    trade shows under every building, so a trade that has nothing in one of them is seen."""
    blds, cells, trades = buildings(site_id), {}, set()
    for e in db().execute("SELECT state, hints, fields FROM plan_editions WHERE site_id=? AND state IN ('reading','review','pending','current')", (site_id,)):
        f, hints = json.loads(e["fields"] or "{}"), json.loads(e["hints"] or "{}")
        bid = f.get("building_id") or (building_of(site_id, folder=hints.get("folder_building", ""))[0] if not f else None)
        trade = f.get("discipline") or hints.get("discipline") or hints.get("folder_discipline") or "תחום לא ידוע"
        place_ = bid if bid or len(blds) == 1 else "all" if f.get("all_buildings") or e["state"] in ("pending", "current") else "?"
        trades.add(trade)
        c = cells.setdefault((place_ or blds[0]["id"], trade), {"n": 0, "current": 0, "wait": 0, "check": 0, "reading": 0})
        c["n"] += 1
        c[{"review": "check", "pending": "wait"}.get(e["state"], e["state"])] += 1
    none = {"n": 0, "current": 0, "wait": 0, "check": 0, "reading": 0}
    out = [{"name": b["name"], "rows": [{"name": t, **cells.get((b["id"], t), none)} for t in sorted(trades, key=R.trade_order)]} for b in blds]
    for key, name in (("all", "משותף לכל הבניינים"), ("?", "לא ידוע לאיזה בניין")):
        rows = [{"name": t, **cells[(key, t)]} for t in sorted(trades, key=R.trade_order) if (key, t) in cells]
        if rows:
            out.append({"name": name, "rows": rows})
    return out if trades else []


def file_building(e, f=None):
    """(building id or None, whether that is known) of a file that waits for a check: what was read, else its name and folder."""
    f = f or edition_fields(e)
    if f.get("building_id") or f.get("all_buildings"):
        return f.get("building_id"), True
    return building_of(e["site_id"], f["title"], e["original_name"], building=f["building"], folder=json.loads(e["hints"] or "{}").get("folder_building", ""))


def _group_of(p):
    kind = R.drawing_kind(p["kind"], p["title"], p["sheet"], p["discipline"], p["level"])
    if kind not in R.DRAWINGS:
        return GROUPS[5]
    view = re.search(r"(?<![א-ת])ה?(?:חזית|חזיתות|חתך|חתכים|חתכי)(?![א-ת])", p["title"])
    if view and (kind == "תוכנית" or not re.search(r"פרטי?(?![א-ת])|סכי?מ|עקרוני", p["title"])):  # whatever kind it was read as
        return GROUPS[0]
    if kind != "תוכנית":
        return GROUPS[1 if kind == R.SCHEME else 2]
    return GROUPS[3] if re.search(r"מדרג|פרט|מעלית|מעליות", p["title"]) else GROUPS[4]


def _under_the_roof(rows, plans):
    """{plan id: row} of sheets called 'קומת גג' that draw the top storey and not the roof over it. The architect may give that
    name to a storey other planners number ('קומה 6'). A planner who has both a 'קומת גג' and an upper or technical roof, and no
    sheet of that storey by its number, uses the architect's name."""
    word = lambda p: R.norm_title(p["title"])
    plain = lambda p: "גג" in word(p) and not re.search(r"עליון|טכני", word(p))
    storey = next((r for p in plans if p["discipline"] == "אדריכל" and p["kind"] == "תוכנית" and word(p) == R.norm_title("קומת גג")
                   for r in [_row_of(rows, p["level"])] if r and (r["key"] or "").startswith("f")), None)
    out = {}
    for trade in {p["discipline"] for p in plans} if storey else ():
        mine = [p for p in plans if p["discipline"] == trade and p["kind"] == "תוכנית"]
        if any(p["floors"] == [storey["key"]] or _row_of(rows, p["level"]) is storey for p in mine):
            continue
        roofs = [p for p in mine if p["floors"] == ["roof"] and p["level"] is None]
        if any(not plain(p) for p in roofs):
            out.update({p["id"]: storey for p in roofs if plain(p)})
    return out


def building_view(site_id, b, plans, many):
    """The building in section: its floors top down with the plans of each, then what belongs to no single floor."""
    mine = [p for p in plans if not p["cancelled"] and (p["building_id"] == b["id"] or p["building_id"] is None)]
    rows = building_floors(site_id, b)
    for r in rows:
        r["plans"] = []
    by_key = {r["key"]: r for r in rows if r["key"]}
    groups, under = {}, _under_the_roof(rows, mine)
    for p in mine:
        row = None
        if _group_of(p) in GROUPS[3:5]:
            row = under.get(p["id"]) or _row_of(rows, p["level"])
            if row is None and p["level"] is None and len(p["floors"]) == 1:
                k = p["floors"][0]
                if k not in by_key:
                    by_key[k] = {"key": k, "name": floor_label(k), "rel": None, "level": "", "abs": None, "abs_from": "", "low": core._floor_zone(k) == "basement",
                                 "plans": [], "all": []}
                    rows.append(by_key[k])
                row = by_key[k]
        (row["plans"] if row else groups.setdefault(_group_of(p), [])).append(p)
    rows.sort(key=lambda r: _height_no(r, rows), reverse=True)
    lists = [p for p in mine if p["kind"] == "רשימה" and p["current"] and p["floors"]]
    missing = []
    for trade in sorted({p["discipline"] for p in lists}):
        have = {k for p in lists if p["discipline"] == trade for k in p["floors"]}
        gaps = [r["name"] for r in rows if r["key"] and r["key"] != "raft" and r["key"] not in have]
        if gaps:
            missing.append({"trade": trade, "floors": gaps})
    return {"b": b, "up": [r for r in rows if not r["low"]], "low": [r for r in rows if r["low"]],
            "groups": [(name, groups[name]) for name in GROUPS if name in groups], "missing": missing, "many": many, "n": len(mine)}


def plan_links_for(site_id, building_key, floors):
    """The valid plans of a floor, for a task card and for the home page: [{title, sub, url}]"""
    if not floors:
        return []
    ids = [b["id"] for b in buildings(site_id) if not building_key or b["key"] == building_key or not b["key"]]
    out = []
    for b in buildings(site_id):
        if b["id"] not in ids:
            continue
        rows = building_floors(site_id, b)
        for p in site_plans(site_id):
            if p["cancelled"] or not p["current"] or p["building_id"] not in (b["id"], None) or any(x["id"] == p["id"] for x in out):
                continue
            row = _row_of(rows, p["level"])
            keys = {row["key"]} if row and row["key"] else set(p["floors"])
            if keys & set(floors):
                out.append({"id": p["id"], "title": p["title"], "sub": p["sub"] + (" · יש סוגיות לבדיקה" if concerns(p["current"], p["issues"]) else ""), "url": url_for("plan_open", edition_id=p["current"]["id"])})
    return out


def task_plan(task_id, me):
    """The plan a task was opened on, or None: {title, edition, state, url (its page), open (the sheet itself), check (where it is approved), place}.
    'open' is empty for whoever may not see this edition."""
    e = db().execute("SELECT e.* FROM plan_issues i JOIN plan_editions e ON e.id=i.edition_id WHERE i.task_id=? ORDER BY i.id LIMIT 1", (task_id,)).fetchone()
    if e is None:
        return None
    manage = can_manage(me, e["site_id"])
    seen = manage or e["state"] in ("current", "replaced", "pending")
    return {"title": e["title"], "edition": e["edition"], "state": STATE_LABEL[e["state"]], "place": _place_of(e["site_id"], edition_fields(e)),
            "url": url_for("plan_doc_view", doc_id=e["doc_id"]) if e["doc_id"] else "",
            "open": url_for("plan_open", edition_id=e["id"]) if seen else "",
            "check": url_for("plan_review", edition_id=e["id"]) if manage and e["state"] in ("review", "pending") else ""}


def today_group(site_id, me, row, by_id):
    """The home page's box: what to clarify in plans, and the editions that wait for a decision."""
    ids = list(dict.fromkeys(i["task_id"] for v in open_issue_rows(site_id).values() for i in v))
    rows = [row(by_id[i], "לברר מול המתכנן") for i in ids if i in by_id]
    counts = dict(db().execute("SELECT state, COUNT(*) FROM plan_editions WHERE site_id=? AND state IN ('pending','review') GROUP BY state", (site_id,)).fetchall())
    counts["gone"] = len(gone_plans(site_plans(site_id)))
    links = [{"name": name, "n": counts[k], "url": url_for("plans_view", site_id=site_id, show=show)}
             for k, name, show in (("pending", "תוכניות מחכות לאישור", "wait"), ("review", "קבצים לבדיקת פרטים", "check"), ("gone", "תוכניות בתוקף שהקובץ שלהן ירד מהתיקייה", "gone")) if counts.get(k)]
    checks = check_docs.today_links(site_id)
    return {"key": "plans", "title": "תוכניות", "why": "דברים לברר בתוכניות, ומהדורות שמחכות להחלטה", "rows": rows, "links": links + checks,
            "n": len(rows) + sum(counts.values()) + sum(x["n"] for x in checks), "more_url": url_for("plans_view", site_id=site_id), "more_label": "לכל התוכניות"}


def to_treat(site_id):
    """How many of the site's plans and files wait for whoever manages them: questions, notes to approve, editions to approve,
    files whose details are missing and files that left the folder. A plan counts once. The number beside "תוכניות" in the bar."""
    d = db()
    live = {r["id"]: r["recheck"] for r in d.execute("SELECT id, recheck FROM plan_docs WHERE site_id=? AND cancelled_at IS NULL", (site_id,))}
    plans = check_docs.unanswered(site_id) | {k for k in open_issue_rows(site_id) if k} | {k for k, again in live.items() if again}
    plans |= {r[0] for r in d.execute("SELECT DISTINCT doc_id FROM plan_issues WHERE site_id=? AND status='note' AND doc_id IS NOT NULL", (site_id,))}
    files, waits, gone = 0, set(), set()
    for e in d.execute("SELECT doc_id, state, gone FROM plan_editions WHERE site_id=? AND state IN ('review','pending','current')", (site_id,)):
        if e["state"] == "review":
            files += 1
        elif e["state"] == "pending":
            waits.add(e["doc_id"])
        elif e["gone"] in GONE:
            gone.add(e["doc_id"])
    return len((plans | waits | gone) & set(live)) + files


def recent_changes(site_ids, days=14):
    """Editions that became valid lately, newest first, for the contractor's and the planners' desk."""
    if not site_ids:
        return []
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="minutes")
    return [{"title": r["title"], "edition": r["edition"], "site_id": r["site_id"], "when": R._heb((r["decided_at"] or "")[:10]),
             "url": url_for("switch_site", to=r["site_id"], next=url_for("plan_open", edition_id=r["id"]))}
            for r in db().execute(f"""SELECT e.* FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE e.state='current' AND e.decided_at>=? AND p.cancelled_at IS NULL
                                      AND e.site_id IN ({','.join('?' * len(site_ids))}) ORDER BY e.decided_at DESC, e.id DESC LIMIT 8""", (since, *site_ids))]


# ---------- the site's Drive folder ----------

def folder_id_of(text):
    t = (text or "").strip()
    m = re.search(r"/folders/([\w-]{10,})", t)
    return m.group(1) if m else t if re.fullmatch(r"[\w-]{10,}", t) else ""


def path_hints(site_id, folders, root=""):
    """What the folders say about a file: discipline, track, kind and building. Only fills what the file itself does not say.
    root is the linked folder itself: it may be the folder of one discipline."""
    out = {}
    disc = R.discipline_of(root, core.PLAN_DISCIPLINES)
    if disc:
        out["folder_discipline"] = disc
    for name in folders:
        disc = "" if R.norm_title(name) == "קרקע" else R.discipline_of(name, core.PLAN_DISCIPLINES)  # a folder of the ground floor
        if disc:
            out["folder_discipline"] = disc
        if name.strip() in R.TRACKS:
            out["folder_track"] = name.strip()
        kind = R.folder_kind(name)
        if kind:
            out["folder_kind"] = kind
    named = folder_building(site_id, folders)
    if named:
        out["folder_building"] = named
    return out


SCAN_FAILED = "הסריקה נכשלה: "


def scanning():
    return _scan_lock.locked() or bool(_scan_wanted)


def scan_state(row):
    """What the last scan of a site came to: {"kind": none / waiting / running / cut / failed / done, "words", "at"}."""
    if row is None or not row["folder_id"]:
        return {"kind": "none", "words": "", "at": ""}
    said = row["last_result"] or ""
    at = intake._clock(dt.datetime.fromisoformat(row["last_scan"])).strftime("%d.%m.%y %H:%M") if row["last_scan"] else ""
    if not said and scanning():
        return {"kind": "running", "words": "", "at": at}
    if not said:
        return {"kind": "cut" if at else "waiting", "words": "", "at": at}
    return {"kind": "failed" if said.startswith(SCAN_FAILED) else "done", "words": said, "at": at}


def scan_drive(site_id):
    """Reads the site's folder tree and takes in every file, or new content of a file, not seen before. Nothing is changed in
    Drive. Returns the counts."""
    d = db()
    row = d.execute("SELECT * FROM plan_drive WHERE site_id=?", (site_id,)).fetchone()
    if row is None or not row["folder_id"]:
        return None
    n = {"new": 0, "old": 0, "skipped": 0, "failed": 0}
    d.execute("UPDATE plan_drive SET last_scan=?, last_result=NULL WHERE site_id=?", (_now(), site_id))
    d.commit()
    try:
        root = drive_storage.folder_name(row["folder_id"])
        files = drive_storage.list_tree(row["folder_id"])
        present, moved, line = set(), set(), []
        sheets = {R.clean(os.path.splitext(f["name"])[0]).lower() for f in files if f["name"].lower().endswith(".pdf")}
        files.sort(key=lambda f: f["name"].lower().endswith((".dwg", ".dxf")))  # a drawing file joins its sheet, so the sheets go first
        for f in files:  # first everything there is, so the intake screen knows the whole amount from the start
            if any(x.strip().lower() in OLD_FOLDERS for x in f["folders"]):
                n["old"] += 1
                moved.add(f["id"])
                continue
            present.add(f["id"])
            ext, md5 = os.path.splitext(f["name"])[1].lower(), f.get("md5Checksum") or f.get("modifiedTime") or ""
            if d.execute("SELECT 1 FROM plan_drive_seen WHERE site_id=? AND file_id=? AND md5=?", (site_id, f["id"], md5)).fetchone():
                # the file, or the link to the folder, may have moved since: what the folders say is taken from the path
                d.execute("UPDATE plan_drive_seen SET path=? WHERE site_id=? AND file_id=? AND md5=?", ("/".join(f["folders"] + [f["name"]]), site_id, f["id"], md5))
                continue
            hints, path = path_hints(site_id, f["folders"], root), "/".join(f["folders"])
            why = f"סוג שלא נקלט ({ext[1:].upper() or 'בלי סיומת'})" if ext not in EXTS else "גדול מ-50MB" if int(f.get("size") or 0) > MAX_FILE else ""
            if ext == ".dwg" and R.clean(os.path.splitext(f["name"])[0]).lower() not in sheets:
                why = "DWG בלי PDF באותו שם"  # nothing can be read from it, and whole sets of these would only wait for a person
            known = d.execute("SELECT id, state FROM plan_intake WHERE site_id=? AND file_id=? AND md5=? ORDER BY id DESC LIMIT 1", (site_id, f["id"], md5)).fetchone()
            if why:
                n["skipped"] += 1
                if known is None:
                    intake.add(site_id, f["name"], "drive", "skipped", why, path, file_id=f["id"], md5=md5)
                continue
            if known and known["state"] in ("found", "failed", "skipped"):
                d.execute("UPDATE plan_intake SET state='found', why='', done_at=NULL, batch=?, found_at=? WHERE id=?", (intake.batch_of(site_id), intake.now(), known["id"]))
                row_id = known["id"]
            else:
                row_id = intake.add(site_id, f["name"], "drive", path=path, discipline=hints.get("folder_discipline", ""), file_id=f["id"], md5=md5)
            line.append((f, md5, hints, row_id))
        here = {x[3] for x in line}
        for r in d.execute("SELECT id FROM plan_intake WHERE site_id=? AND source='drive' AND state='found'", (site_id,)).fetchall():
            if r["id"] not in here:  # left the folder, or changed there, before it was fetched
                d.execute("DELETE FROM plan_intake WHERE id=?", (r["id"],))
        d.commit()
        halted = False
        for f, md5, hints, row_id in line:
            if stopped():  # the rest stays in line for the next scan
                halted = True
                break
            final = False
            try:
                data = drive_storage.download(f["id"])
                final = bool(file_problem(data, os.path.splitext(f["name"])[1].lower()))  # the file itself is not good: no use in fetching it every hour
                what, info = ingest(site_id, data, f["name"], by="דרייב", source="drive", hints=hints, drive_file_id=f["id"], drive_url=f.get("webViewLink"))
            except Exception:
                core.app.logger.exception("Drive file %s was not taken in", f["id"])
                what, info = "refused", "הקובץ לא ירד מהדרייב. ננסה שוב בסריקה הבאה"
            intake.taken(row_id, what, info)
            n["new"] += what == "new"
            n["failed"] += what == "refused"
            if what != "refused" or final:
                d.execute("INSERT OR REPLACE INTO plan_drive_seen(site_id, file_id, md5, path, edition_id, seen_at) VALUES (?,?,?,?,?,?)",
                          (site_id, f["id"], md5, "/".join(f["folders"] + [f["name"]]), None if final else info, _now()))
            d.commit()
            if what == "new" and not core.app.config.get("TESTING"):
                kick_reader()  # reading goes on while the rest is fetched
        with _place_lock:
            reconsider(site_id, root)
            d.commit()
        for r in d.execute("SELECT DISTINCT file_id FROM plan_drive_seen WHERE site_id=?", (site_id,)).fetchall():
            d.execute("UPDATE plan_drive_seen SET missing=? WHERE site_id=? AND file_id=?", (int(r[0] not in present), site_id, r[0]))
        link_files(site_id, files)
        if present:  # an empty folder says that the link is wrong, not that every plan is gone
            mark_gone(site_id, present, moved)
        words = f"{n['new']} קבצים חדשים" + (f", {n['failed']} לא נקלטו" if n["failed"] else "") + (f", {n['skipped']} מסוג שלא נקלט" if n["skipped"] else "") \
            + (f", {n['old']} בתיקיות ישנות" if n["old"] else "")
        if R.discipline_of(root, core.PLAN_DISCIPLINES):
            words += f". מחוברת רק התיקייה \"{root.strip()}\", ולכן אין כאן תחומים אחרים"
        if halted:
            words = "הסריקה נעצרה. " + words
        if not files:
            words = "אין קבצים בתיקייה"
    except Exception as exc:
        core.app.logger.exception("Drive scan of site %s failed", site_id)
        d.rollback()
        words = SCAN_FAILED + drive_storage.explain(exc)
    d.execute("UPDATE plan_drive SET last_result=? WHERE site_id=?", (words, site_id))
    d.commit()
    return n


def link_files(site_id, files):
    """Each edition's link leads to the file that holds it in the folder now. A file that was uploaded again under another id
    gets the new link; one whose content was replaced by a later edition leads there no more (drive_live=0)."""
    d, here = db(), {}
    of = {(r["file_id"], r["md5"]): r["edition_id"] for r in d.execute("SELECT * FROM plan_drive_seen WHERE site_id=? AND edition_id IS NOT NULL", (site_id,))}
    for f in files:
        eid = of.get((f["id"], f.get("md5Checksum") or f.get("modifiedTime") or ""))
        if eid and not any(x.strip().lower() in OLD_FOLDERS for x in f["folders"]):
            here.setdefault(eid, []).append(f)
    for e in d.execute("SELECT id, ext, source, drive_file_id, drive_url, drive_live FROM plan_editions WHERE site_id=? AND source IN ('drive','upload')", (site_id,)).fetchall():
        mine = [f for f in here.get(e["id"], []) if os.path.splitext(f["name"])[1].lower() == e["ext"]]
        f = next((x for x in mine if x["id"] == e["drive_file_id"]), mine[0] if mine else None)
        if f:
            new = (f["id"], f.get("webViewLink") or f"https://drive.google.com/file/d/{f['id']}/view", 1)
        elif e["drive_file_id"] and e["source"] == "drive":  # a copy the app put in another folder is not in this tree
            new = (e["drive_file_id"], e["drive_url"], 0)
        else:
            continue
        if new != (e["drive_file_id"], e["drive_url"], e["drive_live"]):
            d.execute("UPDATE plan_editions SET drive_file_id=?, drive_url=?, drive_live=? WHERE id=?", (*new, e["id"]))


def rivals_of(e):
    """The editions a person compares a waiting one with: the last one of its plan, or of each plan it may belong to."""
    ids = [e["doc_id"]] if e["doc_id"] else edition_fields(e).get("rivals") or []
    out = []
    for i in ids:
        rows = [c for c in db().execute("SELECT * FROM plan_editions WHERE doc_id=? AND id<>? AND state IN ('current','pending') ORDER BY state, id DESC", (i, e["id"]))]
        if rows:
            out.append(rows[0])
    return out


def index_says(e):
    """What the planner's own index says when it knows a later edition than the one held here; '' otherwise."""
    if e["state"] not in ("current", "pending"):
        return ""
    if not has_request_context():
        return _index_old(e["site_id"]).get(e["id"], "")
    kept = g.setdefault("_index_old", {})
    if e["site_id"] not in kept:
        kept[e["site_id"]] = _index_old(e["site_id"])
    return kept[e["site_id"]].get(e["id"], "")


def _index_old(site_id):
    return {r["file"]["id"]: f"באינדקס של היועץ רשומה מהדורה {r['edition'] or R._heb(r['date'] or '')}, וכאן מהדורה {r['file']['edition'] or R._heb(r['file']['edition_date'] or '')}"
            for x in index_checks(site_id) for r in x["rows"] if r["state"] == "old"}


def drive_link(e):
    """The link to the edition's own file in Drive, or '' when the file there is gone or holds another edition."""
    ok = e["drive_url"] and (e["drive_live"] == 1 or e["drive_live"] is None and e["state"] != "replaced" and e["gone"] not in GONE)
    return e["drive_url"] if ok else ""


def newer(e, others):
    """The latest of some editions of the plan that is later than e and stands or waits for approval, or None. An edition for
    review is not later than one for execution."""
    best = None
    for c in others:
        if c["id"] != e["id"] and c["state"] in ("current", "pending") and not (c["stage"] != R.EXECUTION and e["stage"] == R.EXECUTION) \
                and R.edition_order(dict(c), dict(best or e)) == 1:
            best = c
    return best


def newer_words(e):
    """What to say on an edition that is not the last one of its plan; '' on the last."""
    c = newer(e, db().execute("SELECT * FROM plan_editions WHERE doc_id=?", (e["doc_id"],)).fetchall()) if e["doc_id"] else None
    name = f"מהדורה {c['edition']}" if c and c["edition"] else "מהדורה חדשה יותר"
    return "" if c is None else f"זו לא הגרסה האחרונה. {name} " + ("בתוקף" if c["state"] == "current" else "מחכה לאישור")


def mark_gone(site_id, present, moved):
    """Marks the editions whose file left the folder, or went to a folder of old plans, and tells the supervisor once about
    valid ones that nothing newer stands for."""
    d, files, fresh = db(), {}, []
    for r in d.execute("SELECT edition_id, file_id FROM plan_drive_seen WHERE site_id=? AND edition_id IS NOT NULL", (site_id,)):
        files.setdefault(r["edition_id"], set()).add(r["file_id"])
    for e in d.execute("SELECT * FROM plan_editions WHERE site_id=? AND state IN ('current','pending','review')", (site_id,)).fetchall():
        ids = files.get(e["id"])
        if not ids:
            continue
        now = None if ids & present else "old" if ids & moved else "gone"
        if now == e["gone"] or now and e["gone"] == "kept":
            continue
        d.execute("UPDATE plan_editions SET gone=?, gone_at=? WHERE id=?", (now, _now() if now else None, e["id"]))
        if now and not e["gone"] and e["state"] == "current":
            fresh.append(e["id"])
    if has_request_context():
        g.pop("_site_plans", None)
    fresh = [p for p in gone_plans(site_plans(site_id)) if p["current"]["id"] in fresh] if fresh else []
    if fresh:
        names = ", ".join(f"\"{p['title']}\"" for p in fresh[:5]) + (f" ועוד {len(fresh) - 5}" if len(fresh) > 5 else "")
        tell_supervisor(site_id, f"הקובץ של {'תוכנית בתוקף' if len(fresh) == 1 else f'{len(fresh)} תוכניות בתוקף'} כבר לא בתיקייה בדרייב, ואין מהדורה חדשה במקומו: {names}. לבדוק אם עדיין בתוקף.")


def gone_plans(plans):
    """The plans whose valid edition's file left the Drive folder with no newer edition on its way."""
    return [p for p in plans if not p["cancelled"] and p["current"] and p["current"]["gone"] in GONE and not p["wait"] and not p["review"]]


_scan_wanted = []  # sites asked for, in order


def _scan_job():
    while _scan_wanted and _scan_lock.acquire(blocking=False):  # what is asked for during a scan is done by it, afterwards
        try:
            while _scan_wanted:
                i = _scan_wanted.pop(0)
                try:
                    with core.app.app_context():
                        scan_drive(i)
                        kick_reader()
                except Exception:  # one site's trouble does not hold the others
                    core.app.logger.exception("Drive scan of site %s stopped", i)
        finally:
            _scan_lock.release()


def start_scan(ids):
    if stopped():
        return
    if core.app.config.get("TESTING"):
        for i in ids:
            scan_drive(i)
        kick_reader()
        return
    _scan_wanted.extend(i for i in ids if i not in _scan_wanted)
    threading.Thread(target=_scan_job, name="plan-scan", daemon=True).start()


def scan_due():
    """Called by the scheduled mail check: scans the sites whose last scan is about an hour old, and goes on with files that
    wait to be read (a restart may have cut the reading off)."""
    kick_reader()
    check_docs.prepare()
    if stopped() or not drive_storage.can_read():
        return []
    old = (dt.datetime.now() - dt.timedelta(minutes=SCAN_EVERY_MINUTES)).isoformat(timespec="minutes")
    cut = (dt.datetime.now() - dt.timedelta(minutes=10)).isoformat(timespec="seconds")  # files wait and nothing moved: a restart cut the scan off
    ids = [r[0] for r in db().execute("""SELECT site_id FROM plan_drive WHERE COALESCE(folder_id,'')<>'' AND (COALESCE(last_scan,'')<? OR (COALESCE(last_scan,'')<? AND EXISTS (SELECT 1 FROM plan_intake i WHERE i.site_id=plan_drive.site_id AND i.state='found')
                                          AND NOT EXISTS (SELECT 1 FROM plan_intake i WHERE i.site_id=plan_drive.site_id AND COALESCE(i.done_at,i.found_at)>=?)))""",
                                       (old, cut[:16], cut))]
    if ids:
        start_scan(ids)
    return ids


# ---------- moving in what the previous screen kept ----------

def migrate(c, upload_dir):
    """Every row of the previous plans table becomes an edition, once, with its history: the last upload of each stage is the
    current one, the earlier ones were replaced. c is a plain connection (init_db)."""
    rows = c.execute("""SELECT p.id, p.site_id, p.title, p.version, p.file_path, p.original_name, p.uploaded_at, p.discipline, p.drive_file_id, p.drive_url,
                               p.uploaded_by, p.stage FROM plans p WHERE NOT EXISTS (SELECT 1 FROM plan_editions e WHERE e.legacy_plan_id=p.id)
                        ORDER BY p.uploaded_at, p.id""").fetchall()
    groups = {}
    for r in rows:
        groups.setdefault((r[1], R.discipline_of(r[7], ()) or r[7] or "אחר", r[2]), []).append(r)
    for (site_id, disc, title), items in groups.items():
        f = R.normalize({})
        f.update(kind="תוכנית", title=title, discipline=disc)
        level = re.search(r"[+\-]\d+\.\d+", title or "")
        if level:
            f["levels"] = [{"name": "", "rel": R.number(level.group(0))}]
        doc = c.execute("INSERT INTO plan_docs(site_id, kind, discipline, title, level, floors, created_at) VALUES (?,?,?,?,?,?,?)",
                        (site_id, "תוכנית", disc, title, _level_of(f), json.dumps(doc_floors(f)), items[0][6])).lastrowid
        current = {}
        for r in items:
            f = {**f, "edition": r[3] or "", "stage": r[11] or "לא מוגדר", "edition_date": (r[6] or "")[:10]}
            path = os.path.join(upload_dir, r[4]) if r[4] else ""
            sha = None
            if path and os.path.isfile(path):
                with open(path, "rb") as fh:
                    sha = hashlib.sha256(fh.read()).hexdigest()
            eid = c.execute(
                """INSERT INTO plan_editions(site_id, doc_id, state, edition, edition_date, stage, title, fields, file_path, ext, original_name, sha256, source,
                       drive_file_id, drive_url, uploaded_at, uploaded_by, decided_at, decided_by, legacy_plan_id)
                   VALUES (?,?,'current',?,?,?,?,?,?,?,?,?,'legacy',?,?,?,?,?,'הועבר מהמסך הקודם',?)""",
                (site_id, doc, f["edition"], f["edition_date"], f["stage"], title, json.dumps(f, ensure_ascii=False), r[4],
                 os.path.splitext(r[5] or "")[1].lower(), r[5], sha, r[8], r[9], r[6], r[10], r[6], r[0])).lastrowid
            if f["stage"] in current:
                c.execute("UPDATE plan_editions SET state='replaced', replaced_by=? WHERE id=?", (eid, current[f["stage"]]))
            current[f["stage"]] = eid
    if not c.execute("SELECT 1 FROM app_settings WHERE key='plan_dates_by_table'").fetchone():  # once: files read before the table decided
        for eid, raw in c.execute("SELECT id, fields FROM plan_editions WHERE read_how='claude'").fetchall():
            f = {**R.normalize({}), **json.loads(raw or "{}")}
            day = R.table_date(f)
            if day != f["edition_date"]:
                f["edition_date"] = day
                c.execute("UPDATE plan_editions SET fields=?, edition_date=? WHERE id=?", (json.dumps(f, ensure_ascii=False), day, eid))
        c.execute("INSERT INTO app_settings(key, value) VALUES ('plan_dates_by_table', '1')")
    if not c.execute("SELECT 1 FROM app_settings WHERE key='plan_dates_mended'").fetchone():  # once: a year that lost a digit
        for eid, sha, raw in c.execute("SELECT id, sha256, fields FROM plan_editions WHERE read_how='claude'").fetchall():
            f, read = {**R.normalize({}), **json.loads(raw or "{}")}, plan_reader.read_before(sha)
            if not read or all(x["date"] for x in f["changes"]):
                continue
            new = R.normalize(read)
            if new["edition"] != f["edition"] or [x["no"] for x in new["changes"]] != [x["no"] for x in f["changes"]]:
                continue  # a person wrote another edition
            if f["edition_date"] in {x["date"] for x in f["changes"]} | {"", f["doc_date"]}:
                f["edition_date"] = new["edition_date"]
            f["changes"] = new["changes"]
            c.execute("UPDATE plan_editions SET fields=?, edition_date=? WHERE id=?", (json.dumps(f, ensure_ascii=False), f["edition_date"], eid))
        c.execute("INSERT INTO app_settings(key, value) VALUES ('plan_dates_mended', '1')")
    if not c.execute("SELECT 1 FROM app_settings WHERE key='plan_heavy_again'").fetchone():  # once: files that were too heavy until now
        for eid, reasons in c.execute("SELECT id, reasons FROM plan_editions WHERE state='review' AND COALESCE(read_how,'')=''").fetchall():
            if any(r[0] == "read" and r[1] in (TOO_HEAVY, NOT_NOW) for r in json.loads(reasons or "[]")):
                c.execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, doc_id=NULL WHERE id=?", (eid,))
                c.execute("UPDATE plan_intake SET state='reading', why='', tries=0, done_at=NULL WHERE edition_id=?", (eid,))
        c.execute("INSERT INTO app_settings(key, value) VALUES ('plan_heavy_again', '1')")
    if not c.execute("SELECT 1 FROM app_settings WHERE key='plan_heavy_by_parts'").fetchone():  # once: heavy sheets whose title block was not seen
        for eid, sha, reasons in c.execute("SELECT id, sha256, reasons FROM plan_editions WHERE state='review' AND ext='.pdf'").fetchall():
            if any(r[0] == "title" or r[0] == "read" and r[1] in (TOO_HEAVY, NOT_NOW) for r in json.loads(reasons or "[]")):
                plan_reader.forget(sha)
                c.execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, doc_id=NULL WHERE id=?", (eid,))
                c.execute("UPDATE plan_intake SET state='reading', why='', tries=0, done_at=NULL WHERE edition_id=?", (eid,))
        c.execute("INSERT INTO app_settings(key, value) VALUES ('plan_heavy_by_parts', '1')")
    if not c.execute("SELECT 1 FROM app_settings WHERE key='plan_title_by_text'").fetchone():  # once: what waits for details that are written in the file (what was read is kept, and not paid for again)
        for eid, reasons in c.execute("SELECT id, reasons FROM plan_editions WHERE state='review' AND ext='.pdf'").fetchall():
            if any(r[0] in ("read", "title", "kind", "building") for r in json.loads(reasons or "[]")):
                c.execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, doc_id=NULL WHERE id=?", (eid,))
                c.execute("UPDATE plan_intake SET state='reading', why='', tries=0, done_at=NULL WHERE edition_id=?", (eid,))
        c.execute("INSERT INTO app_settings(key, value) VALUES ('plan_title_by_text', '1')")


def register(app, module):
    """Adds the plan screens to the application."""
    global core, intake, drive_keep, check_docs
    core = module
    import drive_keep
    drive_keep.add_routes(app)
    import plan_intake
    intake = plan_intake
    import plan_screens
    plan_screens.add_routes(app)
    import plan_list
    plan_list.add_routes(app)
    import check_docs
    check_docs.add_routes(app)
    app.before_request(_go_on_after_start)


_started = threading.Event()


def _go_on_after_start():
    """The server's first request after it came up: files that waited for reading when it went down are read again, and
    files that wait for a check are put in their place by the rules of this version."""
    if _started.is_set() or core.app.config.get("TESTING"):
        return
    _started.set()
    try:
        again_by_new_rules()
    except Exception:
        db().rollback()
        core.app.logger.exception("the waiting plans were not looked at again")
    try:
        kick_reader()
    except Exception:
        core.app.logger.exception("the plan reader did not start")


RULES = "2027-01-12"  # changes when the rules of placing a file do


def floors_as_written():
    """The floors kept beside each plan, as the edition that speaks for it names them by the rules of this version."""
    d, seen = db(), set()
    for r in d.execute("""SELECT p.id, p.floors, e.fields FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id
                          WHERE e.state IN ('current','pending') ORDER BY e.state='current' DESC, e.id DESC""").fetchall():
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        keys = doc_floors(json.loads(r["fields"] or "{}"))
        if keys and keys != json.loads(r["floors"] or "[]"):
            d.execute("UPDATE plan_docs SET floors=? WHERE id=?", (json.dumps(keys), r["id"]))


def again_by_new_rules():
    d = db()
    if d.execute("SELECT 1 FROM app_settings WHERE key='plan_rules' AND value=?", (RULES,)).fetchone():
        return
    d.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES ('plan_rules', ?)", (RULES,))
    d.commit()
    with _place_lock:
        details_out_of_lists()
        missing_dates()
        dates_of_unnumbered()
        one_in_force()
        numbers_as_written()
        floors_as_written()
        drop_marks_of_lists()
        notes_out_of_tasks()
        ask_by_the_valid_editions()
        d.commit()
        for (site_id,) in d.execute("SELECT DISTINCT site_id FROM plan_editions WHERE state IN ('review','pending','current')").fetchall():
            reconsider(site_id)
            settle_by_index(site_id)
            d.commit()


def _site(site_id):
    return db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)

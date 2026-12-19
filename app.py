"""MVP skeleton: sites, contacts, protocol import with approval, tasks, outbox."""
import datetime as dt
import hashlib
import secrets
import json
import os
import re
import sqlite3
import tempfile
import threading
import uuid
from collections import Counter

import openpyxl
from flask import get_flashed_messages, has_request_context, Flask, abort, flash, g, jsonify, redirect, render_template_string, request, send_from_directory, session, url_for
from markupsafe import Markup, escape
import html as html_lib
import bisect
from flask_wtf.csrf import CSRFError, CSRFProtect, generate_csrf
from werkzeug.security import check_password_hash, generate_password_hash

import drive_storage
import protocol_engine
import inbox
import task_hygiene
import topic_model
import search_engine
import threads as thread_engine
from protocol_parser import (COLUMN_FIELDS, COLUMN_FIELD_LABELS, extract_rows, extract_rows_checked,
                             extract_supervision_items, fix_visual, looks_like_heading, scan_tables, extract_mapped,
                             scan_picture_tables, guess_columns)
import scan_reader
import invoice_reader

DB_PATH = os.environ.get("APP_DB", os.path.join(os.path.dirname(__file__), "app.db"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS sites (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, address TEXT,
  land_date TEXT, delivery_date TEXT, months_total INTEGER, contract_ref TEXT,
  digest_time TEXT DEFAULT '08:00', weekly_day TEXT DEFAULT 'ראשון'
);
CREATE TABLE IF NOT EXISTS contacts (
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, first_name TEXT, last_name TEXT,
  role TEXT, org TEXT, phone TEXT, mobile TEXT, address TEXT, short_name TEXT,
  pref_channel TEXT DEFAULT 'whatsapp', is_consultant INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS memberships (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, contact_id INTEGER NOT NULL,
  site_role TEXT NOT NULL, permission TEXT, notify_freq TEXT,
  UNIQUE(site_id, contact_id, site_role)
);
CREATE TABLE IF NOT EXISTS meetings (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, kind TEXT NOT NULL,
  meeting_date TEXT, source_name TEXT, month_current INTEGER, month_total INTEGER,
  status TEXT DEFAULT 'draft', staged_rows TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, public_no TEXT NOT NULL,
  topic_no TEXT, topic TEXT, text TEXT, assignee_text TEXT,
  status TEXT DEFAULT 'פתוחה', target_text TEXT, target_date TEXT,
  last_meeting_id INTEGER, UNIQUE(site_id, public_no)
);
CREATE TABLE IF NOT EXISTS task_targets (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, target_text TEXT, meeting_id INTEGER
);
CREATE TABLE IF NOT EXISTS task_assignments (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, contact_id INTEGER NOT NULL,
  raw_name TEXT, confirmed INTEGER DEFAULT 0, UNIQUE(task_id, contact_id)
);
CREATE TABLE IF NOT EXISTS mail_senders (email TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS mail_inbox (
  id INTEGER PRIMARY KEY, message_id TEXT UNIQUE, received TEXT, sender TEXT, subject TEXT,
  site_id INTEGER, status TEXT
);
CREATE TABLE IF NOT EXISTS mail_review (
  id INTEGER PRIMARY KEY, message_id TEXT, received TEXT, sender TEXT, subject TEXT,
  site_id INTEGER, kind TEXT, reason TEXT, filename TEXT, file_path TEXT, recipients TEXT,
  status TEXT DEFAULT 'ממתין'
);
CREATE TABLE IF NOT EXISTS column_templates (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, signature TEXT NOT NULL, layout TEXT NOT NULL,
  created_at TEXT, created_by TEXT, UNIQUE(site_id, signature)
);
CREATE TABLE IF NOT EXISTS intake_log (
  id INTEGER PRIMARY KEY, created_at TEXT, site_id INTEGER, meeting_id INTEGER,
  event TEXT, summary TEXT
);
CREATE TABLE IF NOT EXISTS intake_jobs (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, kind TEXT, filename TEXT NOT NULL, path TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'waiting', result TEXT, meeting_ids TEXT, attempts INTEGER DEFAULT 0,
  created_at TEXT, started_at TEXT, finished_at TEXT, created_by TEXT
);
CREATE TABLE IF NOT EXISTS equivalences (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, kind TEXT NOT NULL,
  variant TEXT NOT NULL, canonical TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'ממתין', created_at TEXT, decided_by TEXT, decided_at TEXT,
  UNIQUE(site_id, kind, variant)
);
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY, site_id INTEGER, contact_id INTEGER, channel TEXT,
  body TEXT, mode TEXT DEFAULT 'מיידי', status TEXT DEFAULT 'queued', created TEXT
);
CREATE TABLE IF NOT EXISTS admin_queue (
  id INTEGER PRIMARY KEY, site_id INTEGER, meeting_id INTEGER, item_json TEXT,
  reason TEXT, status TEXT DEFAULT 'פתוח', created TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, topic TEXT NOT NULL, text TEXT NOT NULL,
  decided_on TEXT, source TEXT, created TEXT
);
CREATE TABLE IF NOT EXISTS supervision_items (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, report_date TEXT, item_no TEXT,
  text TEXT, photo TEXT, UNIQUE(site_id, report_date, item_no)
);
CREATE TABLE IF NOT EXISTS task_status_log (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, status TEXT, handled_by TEXT,
  changed_by TEXT, changed_at TEXT
);
CREATE TABLE IF NOT EXISTS task_closure_pending (
  task_id INTEGER PRIMARY KEY, meeting_id INTEGER, created_at TEXT
);
CREATE TABLE IF NOT EXISTS task_status_options (
  name TEXT PRIMARY KEY, kind TEXT NOT NULL, sort INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS severity_levels (name TEXT PRIMARY KEY, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS item_types (name TEXT PRIMARY KEY, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS task_comments (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, contact_id INTEGER, text TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS task_images (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, meeting_id INTEGER, site_id INTEGER,
  file TEXT NOT NULL, topic TEXT, created_at TEXT, UNIQUE(task_id, file)
);
CREATE TABLE IF NOT EXISTS task_attachments (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, site_id INTEGER NOT NULL,
  original_name TEXT NOT NULL, stored_name TEXT NOT NULL, mime TEXT, size INTEGER,
  uploaded_by TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS task_attachment_captions (
  attachment_id INTEGER PRIMARY KEY, caption TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS task_docs (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, name TEXT NOT NULL, created_at TEXT
);
CREATE TABLE IF NOT EXISTS task_links (
  token_hash TEXT PRIMARY KEY, task_id INTEGER NOT NULL, contact_id INTEGER NOT NULL,
  created_at TEXT, expires_at TEXT
);
CREATE TABLE IF NOT EXISTS task_occurrences (
  id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL, meeting_id INTEGER, number TEXT,
  topic TEXT, text TEXT, target TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS plans (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, title TEXT NOT NULL, version TEXT,
  file_path TEXT NOT NULL, original_name TEXT, uploaded_at TEXT
);
CREATE TABLE IF NOT EXISTS task_group_rejects (
  group_key TEXT PRIMARY KEY, created_at TEXT
);
CREATE TABLE IF NOT EXISTS task_subitems (
  task_id INTEGER NOT NULL, position INTEGER NOT NULL, text TEXT NOT NULL,
  PRIMARY KEY(task_id, position)
);
CREATE TABLE IF NOT EXISTS task_keywords (
  task_id INTEGER NOT NULL, keyword TEXT NOT NULL, PRIMARY KEY(task_id, keyword)
);
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS topic_summaries (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, title TEXT NOT NULL, created_at TEXT NOT NULL,
  created_by TEXT, rows TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS topic_summaries_site ON topic_summaries(site_id, created_at);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY, at TEXT NOT NULL, site_id INTEGER, actor TEXT, action TEXT NOT NULL, detail TEXT
);
CREATE INDEX IF NOT EXISTS audit_log_site ON audit_log(site_id, at);
CREATE TABLE IF NOT EXISTS contact_aliases (
  site_id INTEGER NOT NULL, alias TEXT NOT NULL, contact_id INTEGER NOT NULL, created_at TEXT,
  PRIMARY KEY(site_id, alias)
);
CREATE TABLE IF NOT EXISTS site_delete_requests (
  token_hash TEXT PRIMARY KEY, site_id INTEGER NOT NULL, requested_by TEXT, created_at TEXT, expires_at TEXT
);
CREATE TABLE IF NOT EXISTS stage_status (
  site_id INTEGER NOT NULL, level TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL,
  PRIMARY KEY(site_id, level, stage)
);
CREATE TABLE IF NOT EXISTS invoices (
  site_id INTEGER NOT NULL, invoice_no INTEGER NOT NULL, month TEXT NOT NULL, file_name TEXT, created_at TEXT,
  PRIMARY KEY(site_id, invoice_no)
);
CREATE TABLE IF NOT EXISTS invoice_items (
  site_id INTEGER NOT NULL, invoice_no INTEGER NOT NULL, code TEXT NOT NULL, chapter TEXT, description TEXT,
  pct REAL, amount REAL, PRIMARY KEY(site_id, invoice_no, code)
);
CREATE TABLE IF NOT EXISTS chapter_links (
  site_id INTEGER NOT NULL, chapter TEXT NOT NULL, topic TEXT NOT NULL, PRIMARY KEY(site_id, chapter)
);
CREATE TABLE IF NOT EXISTS item_advances (
  site_id INTEGER NOT NULL, code TEXT NOT NULL, pct REAL NOT NULL, PRIMARY KEY(site_id, code)
);
CREATE TABLE IF NOT EXISTS chapter_names (
  site_id INTEGER NOT NULL, chapter TEXT NOT NULL, name TEXT NOT NULL, PRIMARY KEY(site_id, chapter)
);
CREATE TABLE IF NOT EXISTS invoice_chapters (
  site_id INTEGER NOT NULL, chapter TEXT NOT NULL, approved_at TEXT, PRIMARY KEY(site_id, chapter)
);
CREATE TABLE IF NOT EXISTS schedule_acts (
  site_id INTEGER NOT NULL, building TEXT NOT NULL, name TEXT NOT NULL, planned_start TEXT, planned_end TEXT,
  PRIMARY KEY(site_id, building, name, planned_start)
);
"""

def _secret_key():
    """APP_SECRET when set (as on Render). Otherwise a random key made on first run and kept in a
    file beside the database, never in the code: a key anyone can read would let them sign in as anyone."""
    if os.environ.get("APP_SECRET"):
        return os.environ["APP_SECRET"]
    path = os.environ.get("APP_SECRET_FILE") or os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), ".secret_key")
    try:
        with open(path, encoding="utf-8") as fh:
            key = fh.read().strip()
        if key:
            return key
    except FileNotFoundError:
        pass
    key = secrets.token_hex(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(key)
    return key


app = Flask(__name__)
app.secret_key = _secret_key()
# CSRF: every POST must carry the token of the signed-in browser, so another site cannot send
# forms in a user's name. The token lives as long as the session (pages stay open for hours on site).
app.config["WTF_CSRF_TIME_LIMIT"] = None
csrf = CSRFProtect(app)
# Behind Render's proxy: links in messages use https and the real host, and the login cookie travels
# only over https. Locally (tests, development) nothing changes.
BEHIND_PROXY = bool(os.environ.get("RENDER") or os.environ.get("APP_BEHIND_PROXY"))
if BEHIND_PROXY:
    from werkzeug.middleware.proxy_fix import ProxyFix
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
    app.config["PREFERRED_URL_SCHEME"] = "https"
app.config["SESSION_COOKIE_SECURE"] = BEHIND_PROXY
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # one request: files beyond this are refused
_POST_FORM = re.compile(r"""(<form\b[^>]*\bmethod\s*=\s*["']?post["']?[^>]*>)""", re.I)


@app.after_request
def _add_csrf_field(resp):
    """Adds the CSRF field to every POST form on an HTML page, so no template has to remember it."""
    if resp.mimetype != "text/html" or resp.direct_passthrough or resp.is_streamed:
        return resp
    html = resp.get_data(as_text=True)
    if "<form" not in html.lower():
        return resp
    field = f'<input type="hidden" name="csrf_token" value="{generate_csrf()}">'
    new = _POST_FORM.sub(lambda m: m.group(1) + field, html)
    if new != html:
        resp.set_data(new)
    return resp


@app.errorhandler(CSRFError)
def _csrf_failed(_):
    """A form from a page that was open too long (the sign-in ended, the server was updated, or the tab was
    restored after the browser closed). Nothing is saved; instead of a dead end, the person is taken back:
    to the sign-in when they are no longer signed in, otherwise to the page they came from, freshly loaded."""
    msg = "הדף היה פתוח זמן רב ורוענן. בצעו שוב את הפעולה."
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message="הדף היה פתוח זמן רב. רעננו את הדף ונסו שוב."), 400
    if "cid" not in session or request.endpoint == "login":
        return redirect(url_for("login", expired=1))  # the sign-in page says the earlier sign-in ended
    from urllib.parse import urlsplit
    ref = urlsplit(request.referrer or "")
    back = None
    if ref.path and (not ref.netloc or ref.netloc == request.host):
        back = _safe_next(ref.path + (f"?{ref.query}" if ref.query else ""), None)
    flash(msg)
    return redirect(back or url_for("sites"))


@app.errorhandler(413)
def _too_large(_):
    msg = "הקובץ גדול מדי (עד 100MB בבת אחת)."
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message=msg), 413
    return (f'<!doctype html><html lang="he" dir="rtl"><meta charset="utf-8"><title>הקובץ גדול מדי</title>'
            f'<body style="font-family:Arial;padding:24px"><h1 style="color:#C62828">הקובץ גדול מדי</h1>'
            f'<p>{msg}</p><p><a href="javascript:history.back()">חזרה</a></p></body></html>'), 413


def short_no(value):
    """The protocol date part of a stored task number ('2026-11-02#3' -> '2026-11-02')."""
    return (value or "").split("#")[0]


def _seq_lookup():
    """public_no -> {site_id: running number}, read once per request."""
    if has_request_context() and "seq_by_no" in g:
        return g.seq_by_no
    out = {}
    for no, site_id, seq in db().execute("SELECT public_no, site_id, seq FROM tasks WHERE seq IS NOT NULL"):
        out.setdefault(no, {})[site_id] = seq
    if has_request_context():
        g.seq_by_no = out
    return out


def task_seq(value, site_id=None):
    """The task's running number. A task row carries it; for a bare stored number it is looked up, on the
    page's own site when two sites share the same stored number."""
    try:
        if value is not None and not isinstance(value, str) and "seq" in value.keys():
            return value["seq"]
    except (AttributeError, TypeError):
        pass
    no = value if isinstance(value, str) else (value["public_no"] if value is not None else None)
    if site_id is None and value is not None and not isinstance(value, str):
        try:
            site_id = value["site_id"]
        except (IndexError, KeyError):
            pass
    hits = _seq_lookup().get(no or "", {})
    if len(hits) == 1:
        return next(iter(hits.values()))
    if site_id is None and has_request_context():
        site_id = (request.view_args or {}).get("site_id") or session.get("last_site_id")
    return hits.get(site_id)


def task_label(value, site_id=None):
    """How a task number is shown: its running number and the protocol date, e.g. '#214 · 02.11.26'."""
    no = value if isinstance(value, str) or value is None else value["public_no"]
    date = short_no(no)
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", date)
    if m:
        date = f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}"
    elif date.isdigit():
        # Older tasks from a protocol without a meeting date were numbered by the protocol's inner id
        # ('116#3'); that id is not a date, so show the day the task was opened instead.
        try:
            date = _ddmmyy(value["created_at"]) if not isinstance(value, str) and value is not None else ""
        except (IndexError, KeyError):
            date = ""
    seq = task_seq(value, site_id)
    if seq is None:
        return date
    return f"\u200e#{seq} · {date}" if date else f"\u200e#{seq}"


app.jinja_env.filters["pubno"] = task_label


def _merged_children():
    """head task id -> the tasks merged into it (oldest first), read once per request."""
    if has_request_context() and "merged_children" in g:
        return g.merged_children
    out = {}
    for t in db().execute("SELECT * FROM tasks WHERE merged_into IS NOT NULL ORDER BY public_no, id"):
        out.setdefault(t["merged_into"], []).append(t)
    if has_request_context():
        g.merged_children = out
    return out


def merged_branches(task_id, _seen=None):
    """The tasks merged into this one, each with the tasks merged into it in turn (a branch and its
    sub-branches). Their own status is history: the head task carries the status."""
    seen = _seen if _seen is not None else {task_id}
    nodes = []
    for t in _merged_children().get(task_id, []):
        if t["id"] in seen:
            continue
        seen.add(t["id"])
        nodes.append({"task": t, "children": merged_branches(t["id"], seen)})
    return nodes


def merged_texts(task_id):
    """The wording of every task merged into this one, at any depth, so a search for it finds the head."""
    out = []

    def walk(nodes):
        for n in nodes:
            out.extend([n["task"]["text"], n["task"]["topic"], n["task"]["public_no"], task_label(n["task"])])
            if n["task"]["seq"] is not None:
                out.append(f"#{n['task']['seq']}")
            walk(n["children"])
    walk(merged_branches(task_id))
    return out


def merged_tree(task_id):
    """The merged tasks under their head: '↳ #47 · 08.07.25 · wording · assignee', nested."""
    nodes = merged_branches(task_id)
    if not nodes:
        return Markup("")

    def count(ns):
        return sum(1 + count(n["children"]) for n in ns)

    def render(ns):
        html = Markup('<ul class="mtree-list">')
        for n in ns:
            t = n["task"]
            line = escape(f"↳ {task_label(t)} · {t['text'] or ''}")
            if t["assignee_text"]:
                line += escape(f" · {t['assignee_text']}")
            html += Markup("<li>") + line + (render(n["children"]) if n["children"] else Markup("")) + Markup("</li>")
        return html + Markup("</ul>")

    n = count(nodes)
    title = "אוחדה אליה משימה קודמת" if n == 1 else f"אוחדו אליה {n} משימות קודמות"
    return (Markup('<details class="mtree"><summary>') + escape(title) + Markup("</summary>")
            + render(nodes) + Markup("</details>"))


app.jinja_env.globals["merged_tree"] = merged_tree
app.jinja_env.finalize = lambda v: "" if v is None else v  # an empty value is blank, never "None"
app.jinja_env.filters["dtfmt"] = lambda d: d.strftime("%d.%m.%y") if d else ""


def _ddmmyy(iso):
    """'2026-12-06' -> '06.12.26'; anything else is shown as it is."""
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}" if m else (iso or "ללא תאריך")


app.jinja_env.filters["ddmmyy"] = _ddmmyy


def _ddmmyy_hm(iso):
    """'2026-12-03T18:23' (or with seconds / a space) as '03.12.26 18:23'; other text is returned as is."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?", iso or "")
    if not m:
        return iso or ""
    day = f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}"
    return f"{day} {m.group(4)}:{m.group(5)}" if m.group(4) else day


app.jinja_env.filters["ddmmyy_hm"] = _ddmmyy_hm


def he_count(n, one, many):
    """'פרוטוקול אחד' for 1, otherwise '<n> פרוטוקולים': Hebrew does not say '1 פרוטוקולים'."""
    return one if n == 1 else f"{n} {many}"


app.jinja_env.globals["he_count"] = he_count


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def _close(_):
    d = g.pop("db", None)
    if d:
        d.close()


TASK_STATUS_SEED = [("פתוחה", "open"), ("בטיפול", "open"), ("ממתינה לאישור", "open"),
                    ("ממתין למפרט", "open"), ("לבדיקה חוזרת", "open"), ("ממתינה לבדיקה", "open"),
                    ("מעוכבת", "open"), ("לידיעה", "info"), ("בוצע", "closed"), ("בוטלה", "closed"),
                    ("החלטה", "closed"), ("שוטף", "open"), ("מעקב", "open"), ("לטיפול בהמשך", "open")]
SEVERITY_SEED = ["קריטי", "גבוה", "בינוני", "נמוך"]
ITEM_TYPE_SEED = ["הערה", "אי-דיוק", "בקשה למפרט", "נושא חזית", "חניית יועץ", "ליקוי ביצוע", "פריט פתוח"]
CLOSED_STATUSES = ("בוצע", "בוטלה", "החלטה")
INFO_STATUSES = ("לידיעה",)
DEFERRED_STATUS = "לטיפול בהמשך"  # set aside until a date or a construction stage; stays open, never closes by itself
UNTREATED_AFTER_DEFAULT = 3  # protocols of its kind without a mention before an open task counts as untreated
LED_DONE, LED_OPEN, LED_MUTED = "#2E7D32", "#F9A825", "#9E9E9E"
LED_TINT = {LED_DONE: "#EAF6EC", LED_OPEN: "#FFF6E0", LED_MUTED: "#F2F2F2"}  # soft background per status block
LED_INK = {LED_DONE: "#1D6B33", LED_OPEN: "#7A4F00", LED_MUTED: "#444444"}  # readable text on that background


def led_color(status):
    """Visual status dot: green = בוצע, gray = לידיעה/בוטלה, amber = still open."""
    if status == "בוצע":
        return LED_DONE
    if status in ("לידיעה", "בוטלה"):
        return LED_MUTED
    return LED_OPEN


def meeting_day(rows):
    """The protocol's own date (ISO): the most common date among its rows, or None."""
    dates = Counter(parse_date(r.get("meeting_date")) for r in rows if r.get("meeting_date"))
    dates.pop(None, None)
    return dates.most_common(1)[0][0] if dates else None


def split_rows_by_date(rows):
    """A merged file holds several protocols, one per meeting date. Split its rows so each date
    becomes its own staged protocol, oldest first; rows with no readable date stay together last."""
    groups = {}
    for r in rows:
        groups.setdefault(parse_date(r.get("meeting_date")), []).append(r)
    return sorted(groups.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))


def backfill_dates(c):
    """Fill dates that older records never had: meeting dates from their rows, task opening
    dates from the earliest protocol that mentioned them, and publish times from those dates."""
    for mid, staged in c.execute("SELECT id, staged_rows FROM meetings WHERE meeting_date IS NULL").fetchall():
        day = meeting_day(json.loads(staged or "[]"))
        if day:
            c.execute("UPDATE meetings SET meeting_date=? WHERE id=?", (day, mid))
    c.execute("UPDATE meetings SET published_at=meeting_date WHERE published_at IS NULL AND status='published'")
    days = {mid: d for mid, d in c.execute("SELECT id, meeting_date FROM meetings").fetchall()}
    for tid, last in c.execute("SELECT id, last_meeting_id FROM tasks WHERE created_at IS NULL").fetchall():
        ids = {r[0] for r in c.execute("SELECT meeting_id FROM task_targets WHERE task_id=?", (tid,)).fetchall()}
        ids.add(last)
        found = sorted(days[i] for i in ids if days.get(i))
        if found:
            c.execute("UPDATE tasks SET created_at=? WHERE id=?", (found[0], tid))
    c.execute("UPDATE tasks SET published_at=created_at WHERE published_at IS NULL")


# Spelling mistakes that are wrong on any project. Loaded for every site as pending:
# nothing is applied until the site's supervisor approves it.
GENERAL_TOPIC_EQUIVALENCES = [
    ("topic", "תיאום מערכוות", "תיאום מערכות"),
    ("topic", "תאום מערכות", "תיאום מערכות"),
    ("topic", "קונסטרוציה", "קונסטרוקציה"),
    ("topic", "קונסרוקציה", "קונסטרוקציה"),
    ("topic", "קונסטרוקצי ה", "קונסטרוקציה"),
    ("topic", "אינסטצליה", "אינסטלציה"),
    ("topic", "אנסטלציה", "אינסטלציה"),
    ("topic", "אינסטלצי ה", "אינסטלציה"),
    ("topic", "אלומניום", "אלומיניום"),
    ("topic", "קונסטורקטור", "קונסטרוקטור"),
    ("topic", "קונסטרוקט ור", "קונסטרוקטור"),
]

# Topic names that belong to one project only. Loaded only for the site with this name, as pending.
TOPIC_EQUIVALENCE_SEED = {
    "בית העמודים": [
        ("topic", "שינויי דיירים", "שינוי דיירים"),
        ("topic", "פיקוח שינוי דירים", "שינוי דיירים"),
        ("topic", "תיקי דייר", "תיק דייר"),
        ("topic", "אדריכל שימור", "אדריכלות שימור"),
    ],
}


# The shared list: rows with this site_id are read by every site and decided by the administrator.
GENERAL_SITE_ID = 0


def _seed_general_equivalences(c, now):
    """Add the shared list as pending, once. INSERT OR IGNORE keeps any earlier decision on the same variant."""
    for kind, variant, canonical in GENERAL_TOPIC_EQUIVALENCES:
        c.execute("INSERT OR IGNORE INTO equivalences(site_id, kind, variant, canonical, status, created_at) "
                  "VALUES (?,?,?,?,'ממתין',?)", (GENERAL_SITE_ID, kind, variant, canonical, now))


def _drop_site_copies_of_general_pending(c):
    """The shared list (site_id 0) is read by every site. Pending copies of its pairs left on sites by the earlier
    version are removed. Decided rows (approved, rejected, separated) and project-only pairs stay. No code
    creates pending general pairs on a site any more, so this removes only the old copies."""
    c.execute("DELETE FROM equivalences WHERE site_id<>? AND status='ממתין' AND EXISTS ("
              "SELECT 1 FROM equivalences g WHERE g.site_id=? AND g.kind=equivalences.kind "
              "AND g.variant=equivalences.variant)", (GENERAL_SITE_ID, GENERAL_SITE_ID))


def _seed_topic_equivalences(c):
    """Load the seeds as pending, once. INSERT OR IGNORE keeps every earlier decision: an approved, rejected or
    separated pair is never reset by a restart."""
    now = dt.datetime.now().isoformat(timespec="minutes")
    _seed_general_equivalences(c, now)
    for site_name, pairs in TOPIC_EQUIVALENCE_SEED.items():
        row = c.execute("SELECT id FROM sites WHERE TRIM(name)=?", (site_name,)).fetchone()
        if row is None:
            # not silent: the deploy log shows that the first suggestions did not load
            print(f"equivalence seed: no site named {site_name!r}, suggestions not loaded", flush=True)
            continue
        for kind, variant, canonical in pairs:
            c.execute("INSERT OR IGNORE INTO equivalences(site_id, kind, variant, canonical, status, created_at) "
                      "VALUES (?,?,?,?,'ממתין',?)", (row[0], kind, variant, canonical, now))


def limit_opened_logins(c):
    """Once: people whose login was opened from a site's contacts list before access followed the site
    (2026-12-17) keep access only to the sites it was opened from, as the administrator expected."""
    if c.execute("SELECT 1 FROM app_settings WHERE key='login_site_access_fix'").fetchone():
        return
    opened = {}
    for site_id, detail in c.execute(
            "SELECT site_id, detail FROM audit_log WHERE action='פתיחת כניסה למערכת' AND site_id IS NOT NULL").fetchall():
        m = re.search(r"\(([^()\s]+@[^()\s]+)\)\s*$", detail or "")
        if m:
            opened.setdefault(m.group(1).lower(), set()).add(site_id)
    for email, sites in opened.items():
        row = c.execute("SELECT id, is_admin FROM contacts WHERE LOWER(email)=?", (email,)).fetchone()
        if row is None or row[1]:
            continue
        marks = ",".join("?" * len(sites))
        c.execute(f"UPDATE memberships SET no_access=1 WHERE contact_id=? AND site_id NOT IN ({marks})", (row[0], *sites))
    c.execute("INSERT INTO app_settings(key, value) VALUES ('login_site_access_fix', ?)",
              (dt.datetime.now().isoformat(timespec="minutes"),))


def backfill_task_seq(c):
    """Tasks from before the running number get one, per site, in the order they were recorded."""
    for site_id, in c.execute("SELECT DISTINCT site_id FROM tasks WHERE seq IS NULL").fetchall():
        nxt = c.execute("SELECT COALESCE(MAX(seq), 0) FROM tasks WHERE site_id=?", (site_id,)).fetchone()[0]
        for tid, in c.execute("SELECT id FROM tasks WHERE site_id=? AND seq IS NULL ORDER BY id", (site_id,)).fetchall():
            nxt += 1
            c.execute("UPDATE tasks SET seq=? WHERE id=?", (nxt, tid))


def init_db():
    c = sqlite3.connect(DB_PATH)
    c.executescript(SCHEMA)
    _seed_topic_equivalences(c)
    _drop_site_copies_of_general_pending(c)
    c.execute("UPDATE tasks SET status='בוטלה' WHERE status='לא רלוונטי'")
    c.execute("UPDATE task_status_options SET name='בוטלה' WHERE name='לא רלוונטי'")
    for i, (name, kind) in enumerate(TASK_STATUS_SEED):
        c.execute("INSERT OR IGNORE INTO task_status_options(name, kind, sort) VALUES (?,?,?)", (name, kind, i))
    for i, name in enumerate(SEVERITY_SEED):
        c.execute("INSERT OR IGNORE INTO severity_levels(name, sort) VALUES (?,?)", (name, i))
    for i, name in enumerate(ITEM_TYPE_SEED):
        c.execute("INSERT OR IGNORE INTO item_types(name, sort) VALUES (?,?)", (name, i))
    for stmt in ("ALTER TABLE task_assignments ADD COLUMN is_responsible INTEGER DEFAULT 0",
                 "ALTER TABLE tasks ADD COLUMN print_flag INTEGER DEFAULT 0",
                 "ALTER TABLE tasks ADD COLUMN dash_flag INTEGER DEFAULT 0",
                 "ALTER TABLE task_assignments ADD COLUMN is_cc INTEGER DEFAULT 0",
                 "ALTER TABLE memberships ADD COLUMN notify_freq TEXT",
                 "ALTER TABLE sites ADD COLUMN digest_time TEXT DEFAULT '08:00'",
                 "ALTER TABLE sites ADD COLUMN weekly_day TEXT DEFAULT 'ראשון'",
                 "ALTER TABLE outbox ADD COLUMN mode TEXT DEFAULT 'מיידי'",
                 "ALTER TABLE outbox ADD COLUMN subject TEXT",
                 "ALTER TABLE outbox ADD COLUMN attempts INTEGER DEFAULT 0",
                 "ALTER TABLE outbox ADD COLUMN error TEXT",
                 "ALTER TABLE outbox ADD COLUMN sent_at TEXT",
                 "ALTER TABLE sites ADD COLUMN mail_keyword TEXT",
                 "ALTER TABLE contacts ADD COLUMN password_hash TEXT",
                 "ALTER TABLE contacts ADD COLUMN is_admin INTEGER DEFAULT 0",
                 "ALTER TABLE contacts ADD COLUMN must_change_password INTEGER DEFAULT 0",
                 # 1 = the person belongs to this site (contacts list, tasks) but cannot open it when signed in
                 "ALTER TABLE memberships ADD COLUMN no_access INTEGER DEFAULT 0",
                 # set once, when a person whose login was opened from a contacts list signs in for the first time
                 "ALTER TABLE contacts ADD COLUMN first_login_at TEXT",
                 "ALTER TABLE contacts ADD COLUMN is_guest INTEGER DEFAULT 0",
                 "ALTER TABLE contacts ADD COLUMN guest_token_hash TEXT",
                 "ALTER TABLE contacts ADD COLUMN expires_at TEXT",
                 "ALTER TABLE sites ADD COLUMN levels TEXT",
                 "ALTER TABLE sites ADD COLUMN stages TEXT",
                 "ALTER TABLE tasks ADD COLUMN created_at TEXT",
                 "ALTER TABLE tasks ADD COLUMN severity TEXT",
                 "ALTER TABLE tasks ADD COLUMN item_type TEXT",
                 "ALTER TABLE tasks ADD COLUMN sub_topic TEXT",
                 "ALTER TABLE tasks ADD COLUMN published_at TEXT",
                 "ALTER TABLE meetings ADD COLUMN published_at TEXT",
                 "ALTER TABLE tasks ADD COLUMN approver TEXT",
                 "ALTER TABLE tasks ADD COLUMN closed_at TEXT",
                 "ALTER TABLE plans ADD COLUMN discipline TEXT",
                 "ALTER TABLE plans ADD COLUMN drive_file_id TEXT",
                 "ALTER TABLE plans ADD COLUMN drive_url TEXT",
                 "ALTER TABLE plans ADD COLUMN uploaded_by TEXT",
                 "ALTER TABLE plans ADD COLUMN stage TEXT",
                 "ALTER TABLE tasks ADD COLUMN merged_into INTEGER",
                 "ALTER TABLE tasks ADD COLUMN parent_task_id INTEGER",
                 "ALTER TABLE tasks ADD COLUMN follow_up_date TEXT",
                 "ALTER TABLE tasks ADD COLUMN defer_until TEXT",
                 "ALTER TABLE tasks ADD COLUMN defer_stage TEXT",
                 "ALTER TABLE invoice_items ADD COLUMN cum REAL",
                 "ALTER TABLE invoices ADD COLUMN contract_cum REAL",
                 "ALTER TABLE invoices ADD COLUMN contract_month REAL",
                 "ALTER TABLE invoices ADD COLUMN pay_month REAL",
                 "ALTER TABLE invoices ADD COLUMN extras_cum REAL",
                 "ALTER TABLE tasks ADD COLUMN work_kind TEXT",
                 "ALTER TABLE tasks ADD COLUMN parent_manual INTEGER DEFAULT 0",
                 "ALTER TABLE meetings ADD COLUMN original_path TEXT",
                 "ALTER TABLE meetings ADD COLUMN original_saved TEXT",
                 "ALTER TABLE meetings ADD COLUMN recipients TEXT",
                 "ALTER TABLE contacts ADD COLUMN last_site_id INTEGER",
                 "ALTER TABLE contacts ADD COLUMN party_side TEXT",
                 "ALTER TABLE mail_review ADD COLUMN date_options TEXT",
                 "ALTER TABLE mail_review ADD COLUMN table_headers TEXT",
                 "ALTER TABLE tasks ADD COLUMN info_for TEXT",
                 "ALTER TABLE meetings ADD COLUMN date_confirmed INTEGER",
                 "ALTER TABLE meetings ADD COLUMN title TEXT",
                 # the one protocol screen: decisions saved before approval, and who approved
                 "ALTER TABLE meetings ADD COLUMN review_state TEXT",
                 "ALTER TABLE meetings ADD COLUMN approved_by TEXT",
                 "ALTER TABLE meetings ADD COLUMN approved_at TEXT",
                 # the supervisor's topic for a task; the protocol's own topic stays, as it identifies the task
                 "ALTER TABLE tasks ADD COLUMN topic_set TEXT",
                 "CREATE UNIQUE INDEX IF NOT EXISTS ux_mail_inbox_message ON mail_inbox(message_id)",
                 # Indexes for the busiest lookups: per-site lists filtered by status, and task occurrences.
                 "CREATE INDEX IF NOT EXISTS ix_tasks_site_status ON tasks(site_id, status)",
                 "CREATE INDEX IF NOT EXISTS ix_task_occ_task ON task_occurrences(task_id)",
                 "CREATE INDEX IF NOT EXISTS ix_admin_queue_site_status ON admin_queue(site_id, status)",
                 "CREATE INDEX IF NOT EXISTS ix_meetings_site_status ON meetings(site_id, status)",
                 # A running number per site (#1, #2, ...) that never changes, shown beside the protocol date.
                 "ALTER TABLE tasks ADD COLUMN seq INTEGER",
                 "CREATE UNIQUE INDEX IF NOT EXISTS ux_tasks_site_seq ON tasks(site_id, seq)",
                 """CREATE TRIGGER IF NOT EXISTS tasks_seq AFTER INSERT ON tasks WHEN NEW.seq IS NULL BEGIN
                      UPDATE tasks SET seq = (SELECT COALESCE(MAX(seq), 0) + 1 FROM tasks WHERE site_id = NEW.site_id)
                      WHERE id = NEW.id; END"""):
        try:
            c.execute(stmt)
        except sqlite3.OperationalError:
            pass  # column already exists
    backfill_dates(c)
    backfill_task_seq(c)
    # Tasks completed from the admin queue were saved without the protocol they came from (0 protocols, "-").
    c.execute("""INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at)
                 SELECT t.id, t.last_meeting_id, t.topic_no, t.topic, t.text, t.target_text, t.created_at FROM tasks t
                 JOIN meetings m ON m.id = t.last_meeting_id
                 WHERE NOT EXISTS (SELECT 1 FROM task_occurrences o WHERE o.task_id = t.id)""")
    # A site name saved with a space at its end showed as "פורסם באתר X ." and as a double space in file names.
    c.execute("""UPDATE sites SET name = TRIM(name) WHERE name != TRIM(name)
                 AND NOT EXISTS (SELECT 1 FROM sites o WHERE o.id != sites.id AND o.name = TRIM(sites.name))""")
    limit_opened_logins(c)
    if not c.execute("SELECT 1 FROM app_settings WHERE key='all_users_admin'").fetchone():
        c.execute("UPDATE contacts SET is_admin=1 WHERE password_hash IS NOT NULL")
        c.execute("INSERT INTO app_settings(key, value) VALUES ('all_users_admin', ?)",
                  (dt.datetime.now().isoformat(timespec="minutes"),))
    c.commit()
    c.close()


# ---------- dates & priority ----------
_DATE = re.compile(r"^(\d{1,2})[./](\d{1,2})[./](\d{2,4})$")


def parse_date(text):
    m = _DATE.match((text or "").strip())
    if not m:
        return None
    d, mth, y = (int(x) for x in m.groups())
    if y < 100:
        y += 2000
    if not 2000 <= y <= 2100:  # a typo such as 1.1.202 is not a date: it would make a task late by centuries
        return None
    try:
        return dt.date(y, mth, d).isoformat()
    except ValueError:
        return None


_ANY_DATE = re.compile(r"\d{1,2}[./]\d{1,2}[./]\d{2,4}")


def current_target_date(text):
    """A target field may hold several dates: each protocol that carried the task
    left its estimate here. The last date is the current estimate; the rest is history."""
    dates = [parse_date(d) for d in _ANY_DATE.findall(text or "")]
    dates = [d for d in dates if d]
    return dates[-1] if dates else None


def _ddmmyy(iso):
    """'2026-12-15' (or a longer ISO time) as 15.12.26; '' when there is none."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}" if m else ""


def task_schedules(site_id, today=None):
    """The implementation schedule of each task of the site, from what the protocols said over time:
    {task_id: {opened, first, current, moves, days, state, css}}. 'first' is the first target date a protocol
    gave, 'current' the one in force, 'moves' how many times the target date changed, 'days' days left
    (negative when late)."""
    today = dt.date.fromisoformat(today) if today else dt.date.today()
    history = {}
    for tid, text in db().execute(
            "SELECT g.task_id, g.target_text FROM task_targets g JOIN tasks t ON t.id = g.task_id "
            "WHERE t.site_id=? ORDER BY g.id", (site_id,)).fetchall():
        d = current_target_date(text)
        if d:
            seq = history.setdefault(tid, [])
            if not seq or seq[-1] != d:
                seq.append(d)
    out = {}
    for t in db().execute("SELECT id, created_at, target_date, target_text, status, closed_at FROM tasks WHERE site_id=?",
                          (site_id,)).fetchall():
        seq = list(history.get(t["id"], []))
        if t["target_date"] and (not seq or seq[-1] != t["target_date"]):
            seq.append(t["target_date"])  # set by hand on the site, after the last protocol
        current = t["target_date"] or (seq[-1] if seq else None)
        if current and not "2000" <= current[:4] <= "2100":
            current = None  # a date saved before the year check: not a real target
        days = (dt.date.fromisoformat(current) - today).days if current else None
        if t["status"] in CLOSED_STATUSES + INFO_STATUSES:
            # a closed task raises no flag: its date no longer means anything, only when it was closed
            days = None
            when = _ddmmyy(t["closed_at"])
            state, css = (f"{t['status']} {when}" if when else t["status"]), "s-done"
        elif t["status"] == DEFERRED_STATUS:
            days = None  # set aside for later: its date does not make it late
            state, css = DEFERRED_STATUS, "s-hold"
        elif (t["target_text"] or "").strip() == "מיידי":
            state, css = "מיידי", "s-recheck"
        elif days is None:
            state, css = "בלי יעד", "s-info"
        elif days < 0:
            state, css = f"באיחור {-days} ימים", "late"
        elif days == 0:
            state, css = "היום", "s-recheck"
        elif days <= 7:
            state, css = f"השבוע ({days} ימים)", "s-appr"
        else:
            state, css = "בזמן", "s-done"
        out[t["id"]] = {"opened": _ddmmyy(t["created_at"]), "first": _ddmmyy(seq[0]) if seq else "",
                        "current": _ddmmyy(current), "moves": max(len(seq) - 1, 0), "days": days,
                        "state": state, "css": css}
    return out


def priority_of(task, today=None):
    """0 = top. Overdue or 'מיידי' tasks come first while still open."""
    if task["status"] == "בוצע":
        return 9
    if task["status"] == DEFERRED_STATUS:
        return 2  # set aside for later: it returns through "חוזרים לטיפול", not as late
    today = today or dt.date.today().isoformat()
    if task["target_date"] and task["target_date"] < today:
        return 0
    if (task["target_text"] or "").strip() == "מיידי":
        return 1
    return 2


# ---------- importers ----------
CONTACT_EMAIL_HEADER = 'דוא"ל'


def _norm_header(value):
    """Header text with the common Hebrew/typographic quote variants mapped to a plain double quote."""
    text = str(value or "").strip()
    for quote in ("״", "”", "“", "''"):
        text = text.replace(quote, '"')
    return text


def _find_contact_sheet(wb):
    """First worksheet with a row (within the top 10) that contains a 'דוא"ל' column."""
    for ws in wb.worksheets:
        for idx, row in enumerate(ws.iter_rows(values_only=True, max_row=10)):
            header = [_norm_header(h) for h in row]
            if CONTACT_EMAIL_HEADER in header:
                return ws, idx, {h: i for i, h in enumerate(header) if h}
    return None, None, None


ROLE_ALIASES = {"בעל דירה": "בעלי דירות", "בעלי דירה": "בעלי דירות", "בעלים": "בעלי דירות",
                "יזמים": "יזם", "נציג": "נציגות", "קבלן ראשי": "קבלן", "קבלן מבצע": "קבלן"}
# Fixed site roles beside the first six. The developer's project manager sees like the supervisor (edits: EDIT_ROLES only),
# on the sites where they hold the role only; the contractor's project manager and the foreman see what the
# contractor sees.
PM_DEV, PM_CON, FOREMAN = "מנהל פרויקט (יזם)", "מנהל פרויקט (קבלן)", "מנהל עבודה"
SITE_LEAD_ROLES = ("מפקח",)  # change and approve on their own sites (for now: the supervisor only)
# For now only the supervisor (and the administrator) edits; every other role views and reads reports.
EDIT_ROLES = ("מפקח",)
# Profession names that are designers or consultants: their site role is יועצים (the profession stays on the card).
PROFESSION_WORDS = ("אדריכל", "קונסטרוקט", "יועץ", "יועצת", "מהנדס", "מתכנן", "מתכננת", "הידרולוג", "מודד",
                    "מעצב", "עיצוב פנים", "אגרונום", "שמאי")  # trades (חשמלאי, קבלן איטום…) stay as written
PM_WORDS = ("מנהל פרויקט", "מנהלת פרויקט", "ניהול פרויקט", "מנהל הפרויקט", "מנהלת הפרויקט", "מנהל האתר", "מנהלת האתר",
            'מנה"פ', "מנהפ", 'מנ"פ', "ניהול תכנון", "מנהל תכנון", "מנהלת תכנון")
SUPERVISOR_WORDS = ("פיקוח", "מפקח", "מפקחת")  # proposed only: becoming a supervisor always needs the administrator's approval
CONTRACTOR_WORDS = ("מהנדס ביצוע", "מהנדסת ביצוע", "שינוי דיירים", "שינויי דיירים", "שינויים לדיירים")
# designers and coordinators who are not written as consultants
DESIGN_WORDS = ("פיתוח", "נוף", "אדריכלות", "תיאום מערכות", "מתאם מערכות", "בים", "BIM")
FOREMAN_WORDS = ("מנהל עבודה", "מנהלת עבודה", "מנהל העבודה", "מנהל עבודות")


def fixed_role(name):
    """The fixed site role a role name stands for: (role, ambiguous). A project manager whose side is not written
    is ambiguous: the administrator chooses יזם or קבלן. (None, False) when the name is already fixed or unknown."""
    text = re.sub(r"\s+", " ", (name or "").replace("״", '"').strip())
    if not text or text in ROLE_READ or text in ROLE_WRITE:
        return None, False
    if text in ROLE_ALIASES:
        return ROLE_ALIASES[text], False
    if any(w in text for w in FOREMAN_WORDS):
        return FOREMAN, False
    if any(w in text for w in CONTRACTOR_WORDS):  # the contractor's engineers and tenant-changes staff
        return "קבלן", False
    if any(w in text for w in PM_WORDS):
        if "קבלן" in text or "ביצוע" in text:
            return PM_CON, False
        if "יזם" in text or "יזמ" in text or "מזמין" in text or "האתר" in text:
            return PM_DEV, False
        return PM_DEV, True
    if "קבלן" not in text and any(w in text for w in PROFESSION_WORDS):
        return "יועצים", False
    if "קבלן" not in text and any(re.search(rf"(^|[\s\-–]){re.escape(w)}($|[\s\-–])", text) for w in DESIGN_WORDS):
        return "יועצים", False
    if any(text == w or text.startswith(w + " ") for w in SUPERVISOR_WORDS):
        return "מפקח", False
    return None, False


# The side a person sits under, for the decision index: their role (מהנדס ביצוע, סמנכ"ל הנדסה...) is shown under it.
PARTY_SIDES = ("יזם", "קבלן", "פיקוח", "אדריכל", "יועצים", "דיירים", "אחר")


def party_side_of_text(text):
    """The side a written role or side stands for ('קבלן', 'מהנדס ביצוע' -> קבלן; 'מנהל פרויקט (יזם)' -> יזם ...),
    or '' when it says nothing about a side."""
    text = re.sub(r"\s+", " ", (text or "").replace("״", '"').strip())
    if not text:
        return ""
    if text in PARTY_SIDES:
        return text
    if "אדריכל" in text:
        return "אדריכל"
    if any(w in text for w in ("דייר", "בעלי דירות", "בעל דירה", "נציגות")):
        return "דיירים"
    fixed, ambiguous = fixed_role(text)
    role = fixed or ROLE_ALIASES.get(text, text)
    if role in ("קבלן", PM_CON, FOREMAN) or "קבלן" in text:
        return "קבלן"
    if role in ("יזם", PM_DEV) and not ambiguous or "יזם" in text or "מזמין" in text:
        return "יזם"
    if role == "מפקח" or any(w in text for w in SUPERVISOR_WORDS):
        return "פיקוח"
    if role == "יועצים":
        return "יועצים"
    return ""


NOT_A_ROLE = {"רושם", "מכותב"}  # recipient-type words; not site roles


def _site_role_of(value):
    """Site role for a free-text value from the file. Any role text is accepted; the value is
    normalised through ROLE_ALIASES. Returns None for empty text or recipient-type words."""
    text = ROLE_ALIASES.get(value or "", (value or "").strip())
    fixed, ambiguous = fixed_role(text)
    if fixed and not ambiguous and fixed not in EDIT_ROLES:  # a profession or a project manager whose side is written
        text = fixed  # (a supervisor is never made by an import: the role map proposes it for approval)
    return None if not text or text in NOT_A_ROLE else text


SECTION_LABELS = [("tasks", "משימות"), ("decisions", "החלטות"), ("supervision", "פיקוח"),
                  ("plans", "תוכניות"), ("protocols", "פרוטוקולים"), ("progress", "התקדמות")]


def site_role_rules(site_id):
    """Per-site permission rules set by the administrator: {role: {'read': [...], 'write': [...]}}.
    A role without a rule for the site keeps the default from ROLE_READ / ROLE_WRITE."""
    row = db().execute("SELECT value FROM app_settings WHERE key=?", (f"perm:{site_id}",)).fetchone()
    try:
        return json.loads(row["value"]) if row else {}
    except (ValueError, TypeError):
        return {}


def role_sections(role, write=False, site_id=None):
    """Sections a site role may use. With a site, that site's rule applies when one is set.
    Roles without a configured rule may view tasks only. Only EDIT_ROLES may edit, whatever a site rule says."""
    if write and role not in EDIT_ROLES:
        return set()
    if site_id is not None:
        rule = site_role_rules(site_id).get(role)
        if rule is not None:
            return set(rule.get("write" if write else "read", []))
    table = ROLE_WRITE if write else ROLE_READ
    if role in table:
        return table[role]
    return set() if write else DEFAULT_READ_SECTIONS


def _cell(row, col, name):
    i = col.get(name)
    if i is None or i >= len(row) or row[i] in (None, ""):
        return ""
    return str(row[i]).strip()


EMAIL_PATTERN = r"[^@\s]+@[^@\s]+\.[^@\s]+"
CONTACT_FIELDS = ["email", "first", "last", "role", "org", "phone", "mobile", "address"]


def _contact_rows(path):
    """Every non-empty row of the contacts sheet, normalised, with notes about each row."""
    wb = openpyxl.load_workbook(path, data_only=True)
    ws, header_idx, col = _find_contact_sheet(wb)
    if ws is None:
        raise ValueError('לא נמצאה עמודה בשם דוא"ל באף גיליון. ודא שהכותרת מופיעה בשורה הראשונה של הגיליון.')
    out, seen = [], {}
    for offset, r in enumerate(ws.iter_rows(min_row=header_idx + 2, values_only=True)):
        if not any(v not in (None, "") for v in r):
            continue
        email = _cell(r, col, CONTACT_EMAIL_HEADER).lower()
        first, last = _cell(r, col, "שם פרטי"), _cell(r, col, "שם משפחה")
        full = _cell(r, col, "שם מלא")
        if not first and not last and full:
            parts = full.split(None, 1)
            first, last = parts[0], (parts[1] if len(parts) > 1 else "")
        role = _cell(r, col, "תפקיד")
        if not role or role in NOT_A_ROLE:
            role = _cell(r, col, "סוג") if _cell(r, col, "סוג") not in NOT_A_ROLE else role
        line = header_idx + 2 + offset
        notes = []
        if not email:
            notes.append('חסר דוא"ל - לא ייובא')
        elif not re.fullmatch(EMAIL_PATTERN, email):
            notes.append('דוא"ל לא תקין - לא ייובא')
        elif email in seen and seen[email][1] == role:
            notes.append(f"כפילות זהה לשורה {seen[email][0]} (אותו אדם ואותו תפקיד) - מומלץ למחוק אחת מהשורות")
        elif email in seen:
            notes.append(f"מופיע גם בשורה {seen[email][0]} - יתווסף עם התפקיד שבשורה זו")
        if email and email not in seen:
            seen[email] = (line, role)
        if not first and not last:
            notes.append("חסר שם")
        out.append({"line": line, "email": email, "first": first, "last": last, "role": role,
                    "org": _cell(r, col, "ארגון"), "phone": _cell(r, col, "טלפון"),
                    "side": party_side_of_text(_cell(r, col, "צד") or _cell(r, col, "תחת")),
                    "mobile": _cell(r, col, "טלפון נייד"), "address": _cell(r, col, "כתובת"),
                    "notes": notes})
    return out


NO_EMAIL_LIKE = "no-email-%@contact.invalid"


def _name_key(first, last):
    return " ".join(f"{first or ''} {last or ''}".split())


def _placeholder_for(site_id, first, last):
    """A person of the site who was added by name only (from a protocol, with no email yet) and is the person on
    a row of a contacts file: the same name, the same two names the other way round ('גיל אורנן' / 'אורנן גיל'),
    a first name alone that only one such person has, or a name tied to them by hand. None when unsure."""
    if not site_id:
        return None
    first, last = _name_key(first, ""), _name_key(last, "")
    full = _name_key(first, last)
    if not full:
        return None
    rows = db().execute(
        """SELECT DISTINCT c.id, TRIM(COALESCE(c.first_name,'')) AS f, TRIM(COALESCE(c.last_name,'')) AS l
           FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND c.email LIKE ?""", (site_id, NO_EMAIL_LIKE)).fetchall()
    for r in rows:
        if _name_key(r["f"], r["l"]) in (full, _name_key(last, first)):
            return r["id"]
    ids = {r["id"] for r in rows}
    for r in db().execute("SELECT alias, contact_id FROM contact_aliases WHERE site_id=?", (site_id,)).fetchall():
        if r["contact_id"] in ids and _name_key(r["alias"], "") == full:
            return r["contact_id"]
    alone = [r["id"] for r in rows if not r["l"] and r["f"] == first]
    return alone[0] if len(alone) == 1 and last else None


def _fold_contact(src, dst):
    """Everything of contact src (sites, tasks, names, notes) moves to dst, and src is removed."""
    if src == dst:
        return
    for (table,) in db().execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        if table == "contacts" or "contact_id" not in {c[1] for c in db().execute(f"PRAGMA table_info({table})")}:
            continue
        db().execute(f"UPDATE OR IGNORE {table} SET contact_id=? WHERE contact_id=?", (dst, src))
        db().execute(f"DELETE FROM {table} WHERE contact_id=?", (src,))
    db().execute("DELETE FROM contacts WHERE id=?", (src,))


def fold_name_duplicates(site_id):
    """A person added by name only (from a protocol, no email) who is the same name as a person of the site
    with an email ('סאלח' added by hand, then 'סאלח' imported with saleh@...): joined into that person, with
    their tasks and names. Returns how many were joined."""
    rows = db().execute(
        """SELECT DISTINCT c.id, c.first_name, c.last_name, c.email FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0""", (site_id,)).fetchall()
    groups = {}
    for r in rows:
        groups.setdefault(_name_key(r["first_name"], r["last_name"]), []).append(r)
    joined = 0
    for key, group in groups.items():
        real = [r for r in group if not (r["email"] or "").endswith("@contact.invalid")]
        if not key or len(real) != 1:
            continue
        for r in group:
            if r["id"] != real[0]["id"]:
                _fold_contact(r["id"], real[0]["id"])
                audit(site_id, "איחוד איש קשר כפול", f"{key}: איש הקשר בלי דוא\"ל אוחד עם {real[0]['email']}")
                joined += 1
    return joined


def import_match(site_id, row):
    """What importing a file row will do: ('new', None), ('email', contact) when the email is known, or
    ('name', contact) when it is a person added earlier by name only, who gets the email (and, when the email
    already belongs to someone, is joined into that person)."""
    email = (row.get("email") or "").strip().lower()
    known = db().execute("SELECT * FROM contacts WHERE email=?", (email,)).fetchone() if email else None
    pid = _placeholder_for(site_id, row.get("first"), row.get("last"))
    if pid is not None and (known is None or known["id"] != pid):
        return "name", db().execute("SELECT * FROM contacts WHERE id=?", (pid,)).fetchone()
    return ("email", known) if known is not None else ("new", None)


def import_rows(rows, site_id=None, site_role=None):
    """Write rows (dicts with CONTACT_FIELDS) as contacts, and as members of the site when a role is known.
    A known person keeps the name written in the app; the file's role, organization, phones and address replace
    the old ones when the file has them, and an empty cell keeps what is there. Nothing is deleted.
    Rows without a usable email are skipped. Returns (added, skipped)."""
    added = skipped = 0
    for row in rows:
        email = (row.get("email") or "").strip().lower()
        if not email or not re.fullmatch(EMAIL_PATTERN, email):
            skipped += 1
            continue
        # a person added earlier by name only keeps their tasks and names: the file gives them their email
        pid = _placeholder_for(site_id, row.get("first"), row.get("last"))
        if pid is not None:
            known = db().execute("SELECT id FROM contacts WHERE email=?", (email,)).fetchone()
            if known is None:
                db().execute("UPDATE contacts SET email=? WHERE id=?", (email, pid))
            else:
                _fold_contact(pid, known["id"])
        db().execute(
            """INSERT INTO contacts(email, first_name, last_name, role, org, phone, mobile, address, party_side)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(email) DO UPDATE SET
                 party_side=COALESCE(NULLIF(excluded.party_side,''), contacts.party_side),
                 first_name=COALESCE(NULLIF(contacts.first_name,''), excluded.first_name),
                 last_name=COALESCE(NULLIF(contacts.last_name,''), excluded.last_name),
                 role=COALESCE(NULLIF(excluded.role,''), contacts.role),
                 org=COALESCE(NULLIF(excluded.org,''), contacts.org),
                 phone=COALESCE(NULLIF(excluded.phone,''), contacts.phone),
                 mobile=COALESCE(NULLIF(excluded.mobile,''), contacts.mobile),
                 address=COALESCE(NULLIF(excluded.address,''), contacts.address)""",
            (email, (row.get("first") or "").strip(), (row.get("last") or "").strip(),
             (row.get("role") or "").strip(), (row.get("org") or "").strip(), (row.get("phone") or "").strip(),
             (row.get("mobile") or "").strip(), (row.get("address") or "").strip(), row.get("side") or None))
        # a role cell may list several roles ("יועץ קרקע, מפקח"): each one becomes its own membership
        parts = [_site_role_of(p) for p in (row.get("role") or "").split(",")]
        membership_roles = [r for r in parts if r] or ([site_role] if site_role else [])
        if site_id and membership_roles:
            cid = db().execute("SELECT id FROM contacts WHERE email=?", (email,)).fetchone()[0]
            for membership_role in dict.fromkeys(membership_roles):
                db().execute("INSERT OR IGNORE INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)",
                             (site_id, cid, membership_role))
        added += 1
    db().commit()
    return added, skipped


def import_contacts(path, site_id=None, site_role=None):
    """Import every usable row of the file. Returns (added, skipped)."""
    return import_rows(_contact_rows(path), site_id=site_id, site_role=site_role)


def _words(text):
    return set(re.findall(r"[\w\u0590-\u05FF]{2,}", (text or "").replace('"', "")))


# Same matter = at least 60% of the words overlap. Below that the row is a different matter.
SAME_TASK_OVERLAP = 0.6
SUBTASK_MIN_SIMILARITY = 0.25  # a new row joins a task of the same topic as a sub-task only from this word overlap


def same_task(existing, row):
    """Same public number is not enough: numbers restart in every meeting.
    Treat it as the same task only when the topic matches and the wording overlaps."""
    # identical wording is the same task whatever the topic spelling ("אינסטלצי ה" vs "אינסטלציה");
    # the responsible is not a key: a change of responsible is recorded as an event on the task
    row_task = {"topic": row.get("topic"), "text": row.get("task")}
    if (task_hygiene.exact_text(existing["text"]) and len(_words(row.get("task"))) >= 4
            and task_hygiene.exact_text(existing["text"]) == task_hygiene.exact_text(row.get("task"))
            and not task_hygiene.is_tenant(row_task) and not task_hygiene.is_tenant(dict(existing))):
        return True
    ta, tb = _words(existing["topic"]), _words(row.get("topic"))
    if ta and tb and not (ta & tb):  # topic column is free text; share at least one word
        return False
    a, b = _words(existing["text"]), _words(row.get("task"))
    if len(a) < 4 or len(b) < 4:  # too short to tell apart: never guess
        return False
    return len(a & b) / max(len(a), len(b)) >= SAME_TASK_OVERLAP


def to_queue(site_id, meeting_id, row, reason):
    db().execute(
        "INSERT INTO admin_queue(site_id, meeting_id, item_json, reason, created) VALUES (?,?,?,?,?)",
        (site_id, meeting_id, json.dumps(row, ensure_ascii=False), reason,
         dt.datetime.now().isoformat(timespec="minutes")))


def log_dropped_row(site_id, meeting_id, row, reason, status):
    """Keeps a record of a protocol row that was removed (yellow at publication, or deleted by hand)."""
    db().execute(
        "INSERT INTO admin_queue(site_id, meeting_id, item_json, reason, created, status) VALUES (?,?,?,?,?,?)",
        (site_id, meeting_id, json.dumps(row, ensure_ascii=False), reason,
         dt.datetime.now().isoformat(timespec="minutes"), status))


def protocol_already_has(task_id, iso_date):
    if not iso_date:
        return False
    return db().execute(
        """SELECT 1 FROM task_occurrences o JOIN meetings mm ON mm.id = o.meeting_id
           WHERE o.task_id=? AND mm.meeting_date=?""", (task_id, iso_date)).fetchone() is not None


EXECUTION_KINDS = ("ביצוע", "שבועית")  # a weekly protocol is an execution protocol: one kind
PROTOCOL_KINDS = ("ביצוע", "תכנון להיתר", "שימור", "סופרפוזיציה")  # the kinds a protocol is stored as


WORK_KINDS = ("ביצוע", "תכנון")  # a task is execution or design work


def task_work_kinds(site_id):
    """task_id -> 'ביצוע' or 'תכנון': as set by hand, else by the kind of the first protocol the task appeared in
    (execution protocols are ביצוע; permit design, conservation and superposition are תכנון). A task with no
    protocol counts as ביצוע."""
    first = {}
    for tid, kind in db().execute(
            """SELECT o.task_id, m.kind FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id
               WHERE m.site_id=? ORDER BY m.meeting_date, m.id""", (site_id,)).fetchall():
        first.setdefault(tid, kind)
    out = {}
    for r in db().execute("""SELECT t.id, t.work_kind, m.kind FROM tasks t LEFT JOIN meetings m ON m.id = t.last_meeting_id
                             WHERE t.site_id=?""", (site_id,)).fetchall():
        if r[1] in WORK_KINDS:
            out[r[0]] = r[1]
        else:
            kind = first.get(r[0], r[2])
            out[r[0]] = "ביצוע" if not kind or kind in EXECUTION_KINDS else "תכנון"
    return out


def norm_kind(kind):
    """The kind a protocol is stored and compared as. 'שבועית' (older protocols) is 'ביצוע'."""
    return "ביצוע" if kind in EXECUTION_KINDS else kind


def kind_group(kind):
    """Stored kinds that count as the same kind (older weekly protocols were stored as 'שבועית')."""
    return EXECUTION_KINDS if kind in EXECUTION_KINDS else (kind,)


def _same_kind_task_ids(site_id, kind):
    """Ids of the site's tasks that appear in at least one protocol of this kind."""
    group = kind_group(kind)
    return {r[0] for r in db().execute(
        "SELECT DISTINCT o.task_id FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
        f"WHERE m.site_id=? AND m.kind IN ({','.join('?' * len(group))})", (site_id, *group)).fetchall()}


def _log_intake(site_id, event, summary, meeting_id=None):
    """One line in the intake log: what happened to a mail or a protocol, in words."""
    db().execute("INSERT INTO intake_log(created_at, site_id, meeting_id, event, summary) VALUES (?,?,?,?,?)",
                 (dt.datetime.now().isoformat(timespec="minutes"), site_id, meeting_id, event, summary))


def match_row(site_id, kind, r, used):
    """The existing task a protocol row continues, and the task it would sit under as a sub-task:
    (task or None, parent task id or None). The one rule publishing applies, also used by the preview.
    used: (task id, row date) pairs already taken by earlier rows of the same protocol."""
    day = r.get("meeting_date")
    # Only tasks that already appear in protocols of the same kind can match: a planning-for-permit
    # protocol never links to execution tasks, and the reverse.
    same_kind = _same_kind_task_ids(site_id, kind)
    candidates = [t for t in db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()
                  if (t["id"], day) not in used and t["id"] in same_kind]
    hits = [t for t in candidates if same_task(t, r)]
    if len(hits) > 1:
        # The same wording, word for word, is the same task even when similar tasks exist
        # ('floor 1' and 'floor 9'); with several such, the latest one carries on.
        exact = task_hygiene.exact_text(r.get("task"))
        word_for_word = [t for t in hits if exact and task_hygiene.exact_text(t["text"]) == exact]
        if word_for_word:
            hits = [max(word_for_word, key=lambda t: t["id"])]
    if len(hits) > 1:  # a repeated upload of the same protocol date points at the task it already made
        seen = [t for t in hits if protocol_already_has(t["id"], parse_date(day))]
        if len(seen) == 1:
            hits = seen
    if not hits and _words(r.get("task")):
        # Same wording already published from this same protocol date: a repeated upload, not a new item.
        hits = [t for t in candidates if _words(t["text"]) == _words(r.get("task"))
                and protocol_already_has(t["id"], parse_date(day))]
    parent_id = None
    if len(hits) > 1:
        # Several tasks match: the row becomes its own task, a sub-task of the most similar one (decided).
        parent_id = max(hits, key=lambda t: task_hygiene.similarity(t["text"] or "", r.get("task") or ""))["id"]
        hits = []
    if not hits and parent_id is None:
        # Same topic and kind, and wording that shares the matter: a sub-task under the closest task of
        # that topic. A topic alone ("קבלן") says nothing about the matter, so it never links by itself.
        topic_key = _words(r.get("topic"))
        same_topic = [t for t in candidates if topic_key and _words(t["topic"]) == topic_key]
        close = [(task_hygiene.similarity(t["text"] or "", r.get("task") or ""), t["id"]) for t in same_topic]
        close = [c for c in close if c[0] >= SUBTASK_MIN_SIMILARITY]
        if close:
            parent_id = max(close)[1]
    parent_id = _head_of(parent_id)  # one level only: never under another sub-task
    return (hits[0] if hits else None), parent_id


def resolve_row(site_id, kind, r, used):
    """match_row, unless the person decided on the protocol screen (row 'link'): a new task, the
    continuation of a chosen task, or a sub-task of a chosen task. Publishing and the preview both use it."""
    link = r.get("link") or {}
    mode = link.get("mode")
    if mode == "new":
        return None, None
    if mode in ("task", "sub") and link.get("id"):
        t = db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (link["id"], site_id)).fetchone()
        if t is not None:
            if mode == "sub":
                return None, _head_of(t["id"])
            if (t["id"], r.get("meeting_date")) not in used:
                return t, None
    return match_row(site_id, kind, r, used)


ROW_CHOICE_MIN = 0.3   # a task this similar is offered as a choice for a row
ROW_DOUBT_MIN = 0.5    # a new row this similar to an existing task needs a decision


def row_candidates(site_id, kind, rows, limit=3):
    """For each row, up to `limit` tasks of the same kind of protocol that it may continue: (task, share %)."""
    same_kind = _same_kind_task_ids(site_id, kind)
    tasks = [t for t in db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND status != 'בוטלה'", (site_id,)).fetchall()
        if t["id"] in same_kind]
    out = []
    for r in rows:
        text = r.get("task") or ""
        if r.get("skip") or not text.strip():
            out.append([])
            continue
        scored = sorted(((task_hygiene.similarity(t["text"] or "", text), t) for t in tasks),
                        key=lambda x: (-x[0], -x[1]["id"]))
        out.append([(t, round(100 * sc)) for sc, t in scored[:limit] if sc >= ROW_CHOICE_MIN])
    return out


GONE_KEEP_STATUSES = ("מעקב", "שוטף", DEFERRED_STATUS)  # ongoing items: dropping out of a protocol does not mean done


def gone_preview(m, preview, history_only):
    """Open tasks that publishing this full protocol would send to the closure check, each with a suggestion:
    [(task, suggested action)]. The same rule publishing applies; empty for other kinds or an older protocol."""
    if m["kind"] not in EXECUTION_KINDS or history_only:
        return []
    listed = {p["task"]["id"] for p in preview if p.get("task") is not None}
    for r in json.loads(m["staged_rows"] or "[]"):
        if r.get("flags") and not r.get("skip") and r.get("task"):
            listed.update(t["id"] for t in db().execute(
                "SELECT * FROM tasks WHERE site_id=?", (m["site_id"],)).fetchall() if same_task(t, r))
    gone = db().execute(
        """SELECT t.* FROM tasks t JOIN meetings lm ON lm.id = t.last_meeting_id
           WHERE t.site_id=? AND t.status NOT IN ('בוצע', 'בוטלה', 'החלטה') AND lm.kind IN (?,?) AND t.last_meeting_id != ?
           ORDER BY t.seq, t.id""", (m["site_id"], *EXECUTION_KINDS, m["id"])).fetchall()
    return [(t, "keep" if t["status"] in GONE_KEEP_STATUSES else "done") for t in gone if t["id"] not in listed]


GONE_ACTIONS = {"done": "בוצע", "keep": "נשארת פתוחה", "info": "לידיעה", "later": "להחליט אחר כך"}


def apply_gone_decisions(meeting_id, decisions):
    """The decisions taken on the protocol screen about tasks that dropped out of it ({task id: action})."""
    m = db().execute("SELECT site_id FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    today = dt.date.today().isoformat()
    done = 0
    for tid, action in (decisions or {}).items():
        t = db().execute("SELECT id FROM tasks WHERE id=? AND site_id=?", (int(tid), m["site_id"])).fetchone()
        if t is None or action not in ("done", "keep", "info"):
            continue
        db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (t["id"],))
        if action == "done":
            db().execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (today, t["id"]))
            log_task_status(t["id"], "בוצע", "נסגרה באישור הפרוטוקול: לא הופיעה בו")
        elif action == "info":
            db().execute("UPDATE tasks SET status='לידיעה' WHERE id=?", (t["id"],))
            log_task_status(t["id"], "לידיעה", "באישור הפרוטוקול: לא הופיעה בו")
        done += 1
    return done


REVIEW_TAG_NAMES = {"new": "חדשה", "same": "ללא שינוי", "changed": "השתנה", "sub": "תת-משימה",
                    "yellow": "צהוב", "skip": "לא יפורסם"}


def row_preview(m):
    """What publishing this draft would do to each of its rows, without writing anything:
    ([{"tag", "task", "parent", "diff"}] in the rows' own order, history_only).
    tag: new / same / changed / sub / yellow / skip; diff: {field: (old, new)} for target, assignee and task."""
    staged = json.loads(m["staged_rows"] or "[]")
    live = [r for r in staged if not r.get("skip")]
    this_day = meeting_day(live) or m["meeting_date"]
    group = kind_group(m["kind"])
    latest = db().execute(
        f"SELECT MAX(meeting_date) FROM meetings WHERE site_id=? AND status='published' AND id != ? "
        f"AND kind IN ({','.join('?' * len(group))})", (m["site_id"], m["id"], *group)).fetchone()[0]
    history_only = bool(this_day and latest and this_day < latest)

    def key(i):
        try:
            return dt.datetime.strptime(staged[i].get("meeting_date") or "", "%d.%m.%y")
        except ValueError:
            return dt.datetime.min
    out = [{"tag": "skip", "task": None, "parent": None, "diff": {}} for _ in staged]
    used = set()
    for i in sorted((i for i, r in enumerate(staged) if not r.get("skip")), key=key):  # publishing's order
        r = staged[i]
        if r.get("flags"):
            out[i]["tag"] = "yellow"
            continue
        match, parent_id = resolve_row(m["site_id"], m["kind"], r, used)
        if match is not None:
            used.add((match["id"], r.get("meeting_date")))
            diff = {}
            if (match["target_text"] or "").strip() != (r.get("target") or "").strip():
                diff["target"] = (match["target_text"] or "", r.get("target") or "")
            old_who, new_who = (match["assignee_text"] or "").strip(), (r.get("assignee") or "").strip()
            if new_who and old_who and frozenset(_words(old_who)) != frozenset(_words(new_who)):
                diff["assignee"] = (old_who, new_who)
            if task_hygiene.exact_text(match["text"]) != task_hygiene.exact_text(r.get("task")):
                diff["task"] = (match["text"] or "", r.get("task") or "")
            out[i].update(tag="changed" if diff else "same", task=match, diff=diff)
        elif parent_id is not None:
            out[i].update(tag="sub", parent=db().execute("SELECT * FROM tasks WHERE id=?", (parent_id,)).fetchone())
        else:
            out[i]["tag"] = "new"
    return out, history_only


def publish_meeting(meeting_id):
    """Publish approved rows. Anything the system cannot match with confidence goes to
    the admin queue instead of being guessed. Rows are processed in meeting-date order."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone()
    if m["status"] == "published":
        return {"published": 0, "queued": 0, "already": True}  # a second click never publishes twice
    site_id = m["site_id"]
    rows = [r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")]
    # A protocol older than the latest published one of its kind (a late summary, an archive) only adds
    # history: it creates missing tasks, but never overrides today's dates, people or statuses.
    this_day = meeting_day(rows) or m["meeting_date"]
    group = kind_group(m["kind"])
    latest = db().execute(
        f"SELECT MAX(meeting_date) FROM meetings WHERE site_id=? AND status='published' AND id != ? "
        f"AND kind IN ({','.join('?' * len(group))})", (site_id, meeting_id, *group)).fetchone()[0]
    history_only = bool(this_day and latest and this_day < latest)
    protected = set()  # tasks behind a yellow row: not counted as missing from this protocol

    def key(r):
        d = r.get("meeting_date") or ""
        try:
            return dt.datetime.strptime(d, "%d.%m.%y")
        except ValueError:
            return dt.datetime.min
    rows.sort(key=key)

    published, queued = [], []
    resp_changes = 0  # responsibility changes recorded by this publish
    chosen = {}  # task id -> the contact chosen for it on the protocol screen
    members = {r[0] for r in db().execute("SELECT contact_id FROM memberships WHERE site_id=?", (site_id,)).fetchall()}
    used = set()  # (task, protocol date): one task appears at most once per protocol
    for r in rows:
        number = str(r["number"]).strip()
        if r.get("flags"):
            # A yellow row that was not corrected or released is removed at publication; the removal is logged.
            # The task it was read from is still in the protocol, so it is not sent to the closure check.
            log_dropped_row(site_id, meeting_id, r, "; ".join(r["flags"]), "נמחק בפרסום")
            queued.append(number)
            if r.get("task"):
                protected.update(t["id"] for t in db().execute(
                    "SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall() if same_task(t, r))
            continue
        # Numbers restart in every meeting, so identity comes from content, not from the number.
        day = r.get("meeting_date")
        match, parent_id = resolve_row(site_id, m["kind"], r, used)
        target_date = current_target_date(r["target"])
        if match is None:
            base = f"{r.get('meeting_date') or this_day or dt.date.today().isoformat()}#{number}"
            public = base
            n = 2
            while db().execute("SELECT 1 FROM tasks WHERE site_id=? AND public_no=?", (site_id, public)).fetchone():
                public = f"{base}-{n}"
                n += 1
            cur = db().execute(
                """INSERT INTO tasks(site_id, public_no, topic_no, topic, text, assignee_text,
                       target_text, target_date, last_meeting_id, created_at, severity, item_type, published_at,
                       parent_task_id)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (site_id, public, r["number"], r["topic"], r["task"], r["assignee"],
                 r["target"], target_date, meeting_id,
                 parse_date(r.get("meeting_date")) or dt.date.today().isoformat(),
                 suggest_severity(r["task"]), suggest_item_type(r["task"]),
                 dt.datetime.now().isoformat(timespec="minutes"), parent_id))
            task_id = cur.lastrowid
        else:
            task_id = match["id"]
            old_who, new_who = (match["assignee_text"] or "").strip(), (r.get("assignee") or "").strip()
            if not history_only and new_who and old_who and frozenset(_words(old_who)) != frozenset(_words(new_who)):
                # responsibility changed: recorded as an event on the same task, not a new task
                log_task_status(task_id, "שינוי אחראי", f"מ-{old_who} ל-{new_who} (פרוטוקול {day or meeting_id})")
                resp_changes += 1
                db().execute("UPDATE tasks SET assignee_text=? WHERE id=?", (new_who, task_id))
                transfer_assignments(task_id, new_who)
            if history_only:
                pass  # an older protocol does not replace the current target
            elif match["target_text"] != r["target"]:  # new estimate from this protocol
                db().execute(
                    "UPDATE tasks SET target_text=?, target_date=?, last_meeting_id=? WHERE id=?",
                    (r["target"], target_date, meeting_id, task_id))
        done_here = bool(re.search(r"(^|\s)בוצע$", (r.get("target") or "").strip()))  # 'בוצע' or 'dd.mm.yy בוצע'
        if history_only and match is not None:
            done_here = False  # an older protocol never changes a task's status today
        if match is not None and match["status"] in CLOSED_STATUSES and not done_here and not history_only:
            db().execute("UPDATE tasks SET status='לבדיקה חוזרת', closed_at=NULL WHERE id=?", (task_id,))
            log_task_status(task_id, "לבדיקה חוזרת", "הופיעה שוב בפרוטוקול לאחר סגירה")
        db().execute("INSERT INTO task_targets(task_id, target_text, meeting_id) VALUES (?,?,?)",
                     (task_id, r["target"], meeting_id))
        if not history_only and not done_here and not (r.get("target") or "").strip():
            # an open task with no target is followed up (TASK_MERGE_RULES §3); its last protocol date is kept
            if db().execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()[0] == "פתוחה":
                db().execute("UPDATE tasks SET status='מעקב', last_meeting_id=? WHERE id=?", (meeting_id, task_id))
                log_task_status(task_id, "מעקב", "אין יעד בפרוטוקול")
        db().execute(
            "INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) VALUES (?,?,?,?,?,?,?)",
            (task_id, meeting_id, number, r.get("topic"), r.get("task"), r.get("target"),
             dt.datetime.now().isoformat(timespec="minutes")))
        for name in r.get("images") or []:
            db().execute(
                "INSERT OR IGNORE INTO task_images(task_id, meeting_id, site_id, file, topic, created_at) VALUES (?,?,?,?,?,?)",
                (task_id, meeting_id, site_id, name, (r.get("topic") or "").strip() or "ללא נושא",
                 dt.datetime.now().isoformat(timespec="minutes")))
        if done_here:
            db().execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (dt.date.today().isoformat(), task_id))
        published.append(task_id)
        used.add((task_id, day))
        if r.get("contact_id") in members:
            chosen[task_id] = r["contact_id"]
            remember_alias(site_id, r["contact_id"], r.get("assignee"))

    # Decisions written in a protocol ('החלטה') are stored by topic, once per text and date.
    for r in rows:
        if "החלטה" in (r.get("target") or ""):
            topic = r.get("subject") or r.get("topic") or "כללי"
            day = r.get("meeting_date") or ""
            exists = db().execute("SELECT 1 FROM decisions WHERE site_id=? AND text=? AND decided_on=?",
                                  (site_id, r["task"], day)).fetchone()
            if not exists:
                db().execute(
                    "INSERT INTO decisions(site_id, topic, text, decided_on, source, created) VALUES (?,?,?,?,?,?)",
                    (site_id, topic, r["task"], day, "פרוטוקול", dt.datetime.now().isoformat(timespec="minutes")))

    # Done by removal: only for full protocols, only tasks that were in this protocol's
    # listing and are missing from it. Tasks matched into the queue are not closed.
    if m["kind"] in EXECUTION_KINDS and not history_only:
        listed_ids = set(published) | protected
        # only tasks from the same kind of protocol (weekly and execution are one kind)
        gone = db().execute(
            """SELECT t.id FROM tasks t JOIN meetings lm ON lm.id = t.last_meeting_id
               WHERE t.site_id=? AND t.status NOT IN ('בוצע', 'בוטלה', 'החלטה') AND lm.kind IN (?,?) AND t.last_meeting_id != ?""",
            (site_id, *EXECUTION_KINDS, meeting_id)).fetchall()
        for t in gone:
            if t["id"] not in listed_ids:
                db().execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,?,?)",
                             (t["id"], meeting_id, dt.datetime.now().isoformat(timespec="minutes")))
    for task_id in published:
        if not history_only:
            db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (task_id,))
        suggest_assignees(task_id)
    for task_id, cid in chosen.items():
        _confirm_assignment(task_id, cid)
    try:
        gone_decisions = json.loads(m["review_state"] or "{}").get("gone", {})
    except (ValueError, AttributeError):
        gone_decisions = {}
    decided = apply_gone_decisions(meeting_id, gone_decisions) if not history_only else 0
    me = current_contact() if has_request_context() else None
    approver = ((f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]) if me else None)
    db().execute("UPDATE meetings SET status='published', published_at=?, meeting_date=COALESCE(meeting_date, ?), "
                 "approved_by=?, approved_at=? WHERE id=?",
                 (dt.datetime.now().isoformat(timespec="minutes"), meeting_day(rows), approver,
                  dt.datetime.now().isoformat(timespec="minutes"), meeting_id))
    audit(site_id, "פרסום פרוטוקול", f"{protocol_title(m)} ({m['kind']}, {meeting_day(rows) or ''}): "
          f"{len(published)} משימות" + (f", {decided} הכרעות על משימות שנעלמו" if decided else "")
          + (f", {sum(1 for r in rows if r.get('decided'))} הכרעות על סעיפים" if any(r.get('decided') for r in rows) else ""))
    # Summary of this publish for the intake log.
    pub_ids = set(published)
    seen_elsewhere = {r[0] for r in db().execute(
        "SELECT DISTINCT task_id FROM task_occurrences WHERE meeting_id != ?", (meeting_id,)).fetchall()}
    new_count = sum(1 for t in pub_ids if t not in seen_elsewhere)
    day = meeting_day(rows) or str(meeting_id)
    pending_close = db().execute(
        "SELECT COUNT(*) FROM task_closure_pending WHERE meeting_id=?", (meeting_id,)).fetchone()[0]
    kind_name = m["kind"] or ""
    _log_intake(site_id, "פרסום פרוטוקול",
                f"{kind_name} {day}: פורסמו {len(pub_ids)} משימות - {new_count} חדשות, "
                f"{len(pub_ids) - new_count} חזרו מפרוטוקולים קודמים. שינויי אחראי: {resp_changes}. "
                f"ממתינות לאישור סגירה: {pending_close}. לתור המנהל: {len(queued)}."
                + (" פרוטוקול ישן מהאחרון שפורסם: נוסף להיסטוריה בלבד." if history_only else "")
                + (f" הוכרעו {decided} משימות שלא הופיעו בו." if decided else "")
                + (f" אושר על ידי {approver}." if approver else ""),
                meeting_id)
    db().commit()
    return {"published": len(published), "queued": len(queued), "history_only": history_only}


# ---------- notifications (queued; provider adapter attaches later) ----------
# Membership frequency wins over system defaults:
#   'מיידי' / 'יומי' / 'שבועי' = receive, delivered now / in a daily or weekly digest
#   'כבוי'                     = receive nothing, even if the system would send
#   None                       = system default (supervisors get the site's default schedule)
# Every message without an explicit 'מיידי' goes out at the site's default time
# (sites.digest_time, weekly_day for 'שבועי').
SUPERVISOR_ROLES = ("מפקח", "מנהל מערכת", "מנהל פרויקט (יזם)")
FREQS = ("מיידי", "יומי", "שבועי", "כבוי")


def recipients_for_event(site_id):
    rows = db().execute(
        """SELECT m.notify_freq, m.site_role, c.* FROM memberships m
           JOIN contacts c ON c.id = m.contact_id WHERE m.site_id=?""", (site_id,)).fetchall()
    out = []
    for r in rows:
        if r["notify_freq"] == "כבוי":
            continue
        if r["notify_freq"]:
            out.append((r, r["notify_freq"]))
        elif r["site_role"] in SUPERVISOR_ROLES:
            out.append((r, "יומי"))  # site default: goes out at the site's digest time
    return out


# Development phase: every outgoing message (updates, reminders, FYI) goes to the
# developer instead of the real stakeholder. The intended recipient is kept in the text.
DEV_MODE = os.environ.get("APP_DEV_MODE", "1") == "1"
# The owner's address and mobile come from the environment only; personal details stay out of the code.
DEV_EMAIL = os.environ.get("APP_DEV_EMAIL") or "dev@localhost"
DEV_MOBILE = os.environ.get("APP_DEV_MOBILE", "")  # kept for when WhatsApp is connected
if DEV_MODE and not os.environ.get("APP_DEV_EMAIL"):
    import warnings
    warnings.warn("APP_DEV_EMAIL is not set: development messages are queued for dev@localhost "
                  "and reach nobody. Set APP_DEV_EMAIL to your address.", stacklevel=1)


def dev_contact():
    """The one recipient that receives everything while the system is in development:
    the owner's mobile (WhatsApp) when set, otherwise the owner's email."""
    row = db().execute("SELECT * FROM contacts WHERE email=?", (DEV_EMAIL,)).fetchone()
    if row is None:
        db().execute(
            "INSERT INTO contacts(email, first_name, last_name, role, is_consultant, pref_channel, mobile) "
            "VALUES (?,?,?,?,0,'whatsapp',?)", (DEV_EMAIL, "בעל הפרויקט", "", "בדיקות", DEV_MOBILE))
        db().commit()
    elif DEV_MOBILE and row["mobile"] != DEV_MOBILE:
        db().execute("UPDATE contacts SET mobile=?, pref_channel='whatsapp' WHERE id=?",
                     (DEV_MOBILE, row["id"]))
        db().commit()
    return db().execute("SELECT * FROM contacts WHERE email=?", (DEV_EMAIL,)).fetchone()


def enqueue(site_id, contact, body, mode, channel=None):
    if DEV_MODE:
        intended = f"{contact['first_name']} {contact['last_name']}".strip() or contact["email"]
        body = f"[פיתוח - במקור אל: {intended}] {body}"
        contact = dev_contact()
    if DEV_MODE:
        channel = "email"  # until WhatsApp is connected, development messages go to the owner's email
    elif channel is None:
        channel = "email" if contact["is_consultant"] else (contact["pref_channel"] or "whatsapp")
    db().execute(
        "INSERT INTO outbox(site_id, contact_id, channel, body, mode, created) VALUES (?,?,?,?,?,?)",
        (site_id, contact["id"], channel, body, mode, dt.datetime.now().isoformat(timespec="minutes")))


def notify_task_event(task, text):
    for contact, mode in recipients_for_event(task["site_id"]):
        enqueue(task["site_id"], contact, text, mode)
    db().commit()


def notify_supervisors_task_handled(task, by_name, new_status):
    text = (f"משימה {task_label(task)} ({task['topic'] or 'ללא נושא'}): {task['text'][:120]} "
            f"- עודכנה לסטטוס '{new_status}' על ידי {by_name}.")
    notify_task_event(task, text)


MAIL_SUBJECT = "עדכון ממערכת ניהול הפרויקט"
MAIL_MAX_ATTEMPTS = 3


_PY_WEEKDAY = {"שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5, "ראשון": 6}


def digest_due_at(created, mode, digest_time, weekly_day):
    """When a row queued at `created` goes out: 'מיידי' at once; 'יומי' at the first digest time
    after it was queued; 'שבועי' at the first digest time on the site's weekly day after it was queued."""
    if mode not in ("יומי", "שבועי"):
        return created
    try:
        hh, mm = (int(x) for x in (digest_time or "08:00").split(":"))
        slot = created.replace(hour=hh, minute=mm, second=0, microsecond=0)
    except ValueError:
        slot = created.replace(hour=8, minute=0, second=0, microsecond=0)
    if slot < created:
        slot += dt.timedelta(days=1)
    if mode == "שבועי":
        want = _PY_WEEKDAY.get(weekly_day or "ראשון", 6)
        slot += dt.timedelta(days=(want - slot.weekday()) % 7)
    return slot


def deliver_outbox(limit=200, now=None):
    """Send queued email rows. 'מיידי' rows go out one by one. 'יומי' and 'שבועי' rows wait for the site's
    digest time (and weekly day) and then go out together: one mail per person, site and schedule.
    A failed send stays queued and is retried on the next run, until it has failed MAIL_MAX_ATTEMPTS times.
    A row without an address is marked failed at once."""
    import mail_sender
    now = now or dt.datetime.now()
    counts = {"sent": 0, "dry_run": 0, "failed": 0, "retry": 0, "waiting": 0}
    rows = db().execute(
        """SELECT o.id, o.body, o.subject, o.attempts, o.mode, o.created, o.site_id, o.contact_id, c.email,
                  s.name AS site_name, s.digest_time, s.weekly_day FROM outbox o
           LEFT JOIN contacts c ON c.id = o.contact_id LEFT JOIN sites s ON s.id = o.site_id
           WHERE o.channel='email' AND o.status='queued' ORDER BY o.id LIMIT ?""", (limit,)).fetchall()
    batches = {}  # key -> rows sent together in one mail
    for r in rows:
        if not r["email"]:
            db().execute("UPDATE outbox SET status='failed', error=? WHERE id=?", ("אין כתובת מייל לאיש הקשר", r["id"]))
            counts["failed"] += 1
            continue
        mode = r["mode"] if r["mode"] in ("יומי", "שבועי") else "מיידי"
        try:
            created = dt.datetime.fromisoformat(r["created"])
        except (TypeError, ValueError):
            created = now
        if digest_due_at(created, mode, r["digest_time"], r["weekly_day"]) > now:
            counts["waiting"] += 1
            continue
        key = ("row", r["id"]) if mode == "מיידי" else (r["contact_id"], r["site_id"], mode)
        batches.setdefault(key, []).append(r)
    for key, group in batches.items():
        first = group[0]
        ids = [r["id"] for r in group]
        marks = ",".join("?" * len(ids))
        if key[0] == "row":
            subject, body = first["subject"] or MAIL_SUBJECT, first["body"]
        else:
            title = "סיכום יומי" if key[2] == "יומי" else "סיכום שבועי"
            subject = f"{title} - {first['site_name'] or MAIL_SUBJECT}"
            body = f"{title} ({len(group)} עדכונים):\n\n" + "\n\n".join(f"• {r['body']}" for r in group)
        attempts = max((r["attempts"] or 0) for r in group) + 1
        try:
            status, msg_id = mail_sender.deliver(first["email"], subject, body)
        except Exception as exc:  # network or authorization error: keep the rows for another try
            done = attempts >= MAIL_MAX_ATTEMPTS
            db().execute(f"UPDATE outbox SET status=?, attempts=?, error=? WHERE id IN ({marks})",
                         ("failed" if done else "queued", attempts, str(exc)[:300], *ids))
            counts["failed" if done else "retry"] += len(ids)
            continue
        if status == "sent":
            db().execute(f"UPDATE outbox SET status='sent', attempts=?, error=NULL, sent_at=? WHERE id IN ({marks})",
                         (attempts, now.isoformat(timespec="minutes"), *ids))
            counts["sent"] += len(ids)
        else:  # dry run: nothing left the system, so the rows are not sent again later
            db().execute(f"UPDATE outbox SET status='dry_run', attempts=? WHERE id IN ({marks})", (attempts, *ids))
            counts["dry_run"] += len(ids)
    db().commit()
    return counts


def send_task_reminders(site_id, today=None):
    """Queue reminders for open tasks that are overdue or due within a day (site default time)."""
    today = today or dt.date.today()
    limit = (today + dt.timedelta(days=1)).isoformat()
    tasks = db().execute(
        """SELECT * FROM tasks WHERE site_id=? AND status NOT IN ('בוצע', 'לידיעה', 'בוטלה', 'החלטה')
           AND (target_date IS NOT NULL AND target_date <= ?)""", (site_id, limit)).fetchall()
    for t in tasks:
        when = "באיחור" if t["target_date"] < today.isoformat() else "תאריך היעד הוא מחר או היום"
        text = (f"תזכורת: משימה {task_label(t)} ({t['topic'] or 'ללא נושא'}): {t['text'][:120]} - {when}.")
        # reminders go to the site's recipients (by their settings) and to the task's responsible
        # party only; other people on the task (view-only, or copied) keep their link but get no copy
        assignees = db().execute(
            """SELECT c.* FROM task_assignments a JOIN contacts c ON c.id = a.contact_id
               WHERE a.task_id=? AND a.confirmed=1 AND a.is_responsible=1""", (t["id"],)).fetchall()
        seen = set()
        for contact, mode in recipients_for_event(site_id):
            seen.add(contact["id"])
            enqueue(site_id, contact, text, mode)
        for a in assignees:
            if a["id"] not in seen:
                enqueue(site_id, a, text, "יומי")  # site default schedule
                seen.add(a["id"])
    db().commit()


def digest(site_id, mode):
    """Bundle queued messages of one frequency per recipient (run by a daily or weekly job)."""
    rows = db().execute(
        "SELECT contact_id, body FROM outbox WHERE site_id=? AND mode=? AND status='queued' ORDER BY id",
        (site_id, mode)).fetchall()
    bundles = {}
    for r in rows:
        bundles.setdefault(r["contact_id"], []).append(r["body"])
    return {cid: "\n".join(items) for cid, items in bundles.items()}


WEEKDAYS = ("ראשון", "שני", "שלישי", "רביעי", "חמישי", "שישי", "שבת")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@app.route("/sites/<int:site_id>/schedule", methods=["POST"])
def site_schedule(site_id):
    """Site-wide default for scheduled (daily / weekly) messages."""
    t = request.form.get("digest_time", "08:00")
    d = request.form.get("weekly_day", "ראשון")
    if not _TIME.match(t) or d not in WEEKDAYS:
        abort(400)
    db().execute("UPDATE sites SET digest_time=?, weekly_day=? WHERE id=?", (t, d, site_id))
    n = request.form.get("untreated_after", type=int)
    if n is not None:
        if not 1 <= n <= 12:
            abort(400)
        db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (f"untreated_after:{site_id}", str(n)))
    db().commit()
    return redirect(url_for("site_manage", site_id=site_id))


def site_waiting_counts(site_id, light=False):
    """What waits for a manager on a site, by kind. light=True leaves out the slower duplicate checks
    (the site page shows only the kinds it links to)."""
    d = db()
    counts = {
        "drafts": d.execute("SELECT COUNT(*) FROM meetings WHERE site_id=? AND status!='published'", (site_id,)).fetchone()[0]
                  + d.execute("SELECT COUNT(*) FROM mail_review WHERE site_id=? AND status='ממתין'", (site_id,)).fetchone()[0],
        "yellow": len(_yellow_rows(site_id)),
        "closure": d.execute("SELECT COUNT(*) FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id WHERE t.site_id=?",
                             (site_id,)).fetchone()[0],
        "splits": sum(len(g["parts"]) if g["manual"] else 1 for g in split_fragments(site_id)),
        "inbox": inbox_count(site_id),
    }
    if not light:
        counts["duplicates"] = len(duplicate_pairs(site_id))
        counts["repeats"] = len(repeat_pairs(site_id))
        counts["dedupe"] = counts["duplicates"] + counts["repeats"] + _pending_equivalences(site_id)
    return counts


@app.route("/sites/<int:site_id>/dedupe")
def dedupe_hub(site_id):
    """'כפילויות ואיחוד' opens on the first tab that holds something to decide."""
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    tabs = dedupe_tabs(site_id)
    if not tabs:
        abort(403)
    return redirect(next((t["url"] for t in tabs if t["n"]), tabs[0]["url"]))


@app.route("/sites/<int:site_id>/manage")
def site_manage(site_id):
    """Site management: every screen needed to run the site (SITE_HUB, by role), with what is waiting,
    then the site settings: guest link, digest settings and the construction schedule."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    counts = site_waiting_counts(site_id)
    hub = hub_groups(SITE_HUB, me, site_id, counts)
    body = HUB_TPL + """
{% if can_settings %}<h3>הגדרות אתר</h3>{% endif %}
{% if is_admin %}<form method="post" action="{{ url_for('site_guest_link', site_id=s['id']) }}" style="margin:6px 0"><button>קישור צפייה ללא סיסמה לשעה</button></form>{% endif %}
<form method="post" action="{{ url_for('site_schedule', site_id=s['id']) }}">
שעת שליחה לסיכומים (ברירת מחדל לכל האתר) <input name="digest_time" value="{{ s['digest_time'] }}" size="5">
יום לסיכום שבועי <select name="weekly_day">{% for d in weekdays %}<option {% if d == s['weekly_day'] %}selected{% endif %}>{{ d }}</option>{% endfor %}</select>
<br>משימה פתוחה נחשבת "לא טופלה" אחרי <input type="number" name="untreated_after" min="1" max="12" value="{{ untreated_n }}" style="width:4em" aria-label="מספר פרוטוקולים"> פרוטוקולים מאותו סוג שלא הזכירו אותה
<button>שמירה</button></form>
<h3>לוח זמנים לבנייה</h3>
<p>עלייה לקרקע {{ land_txt }} · מסירה לפי חוזה {{ delivery_txt }} · חודש מסירה מחושב {{ end_txt }} · חודש ביצוע נוכחי {{ month_txt }}</p>
{% if months_strip %}<div class="mstrip" title="חודשי הביצוע לפי החוזה">{% for m in months_strip %}<span class="mcell {{ m }}"></span>{% endfor %}</div>{% endif %}
"""
    return page("ניהול אתר - " + s["name"], body, s=s, hub=hub, is_admin=bool(me and me["is_admin"]),
                can_settings=access_decision(me, "site_schedule", {"site_id": site_id}, "POST") is None, weekdays=WEEKDAYS,
                untreated_n=untreated_after(site_id),
                land_txt=_dmy(s["land_date"]), delivery_txt=_dmy(s["delivery_date"]),
                months_strip=construction_months_strip(s["land_date"], s["months_total"]),
                month_txt=construction_schedule(s["land_date"], s["months_total"])[1],
                end_txt=construction_schedule(s["land_date"], s["months_total"])[0] or "לא נקבע")


@app.route("/sites/<int:site_id>/updates")
def site_updates(site_id):
    """One place for every action that updates tasks and protocols: each existing form opens in a tab."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    groups = [
        ("עדכון משימות", [("שיוך משימות", "assignments"), ("ללא שיוך ותיקונים", "site_warnings"),
                          ("בדיקת כללי משימות", "task_hygiene_view"), ("החלטות", "decisions_view"),
                          ("בדיקת המשכיות", "continuity_view"), ("חוטי נושא", "topic_threads_view"),
                          ("צימודי מילים ונושאים", "site_equivalences"), ("אנשי קשר", "site_contacts")]),
        ("פרוטוקולים", [("העלאת פרוטוקול", "meeting_upload"), ("מאגר פרוטוקולים", "site_protocols"),
                        ("פרוטוקולים לפי פגישה", "meetings_index"), ("תמונות לפי נושא", "site_images")]),
        ("דוחות ושליחה", [("פיקוח", "supervision_view"), ("תוכניות", "plans_view"),
                          ("התקדמות", "progress_view"), ("לוח התקדמות", "progress_board"),
                          ("דוח CC", "cc_report"), ("הדפסה", "site_print"),
                          ("ביקורת", "site_audit"), ("שליחת קישורים", "site_send_links")]),
    ]
    # Flat list of (index, label, endpoint); the side bar and the frames share these indexes.
    flat, nav, idx = [], [], 0
    for group, items in groups:
        row = []
        for label, ep in items:
            row.append((idx, label, ep))
            flat.append((idx, label, ep))
            idx += 1
        nav.append((group, row))
    body = """
<style>
main:has(.upd){max-width:none}
.upd{display:flex;flex-direction:column;gap:10px;width:100%}
.upd nav{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:center;padding-bottom:6px;border-bottom:1px solid #E0E0E0}
.upd nav > div{display:contents}
.upd nav a{display:block;padding:6px 10px;border-radius:999px;cursor:pointer;color:var(--brand);border:1px solid transparent}
.upd nav a.on{background:var(--brand);color:#fff}
.upd nav h4{margin:0;color:#6B6B6B;font-size:0.8125rem}
.upd nav h4::after{content:" ·";color:#BDBDBD}
.upd > div{width:100%}
</style>
<div class="upd">
<nav>{% for g, row in nav %}<h4>{{ g }}</h4>{% for i, label, ep in row %}<a id="updnav{{ i }}" onclick="showTab({{ i }})">{{ label }}</a>{% endfor %}{% endfor %}</nav>
<div>{% for i, label, ep in flat %}<iframe id="updtab{{ i }}" data-src="{{ url_for(ep, site_id=s['id'], embed=1) }}" title="{{ label }}" style="width:100%;height:80vh;border:1px solid #ddd;border-radius:8px;display:none"></iframe>{% endfor %}</div>
</div>
<script>
function showTab(i){
  document.querySelectorAll('iframe[id^="updtab"]').forEach(function(f,j){f.style.display=(j===i)?'block':'none';});
  document.querySelectorAll('nav a[id^="updnav"]').forEach(function(a,j){a.classList.toggle('on',j===i);});
  var f=document.getElementById('updtab'+i);
  if(f && !f.getAttribute('src')){f.setAttribute('src',f.getAttribute('data-src'));}
}
showTab(0);
</script>
"""
    return page("עדכוני משימות ופרוטוקולים", body, s=s, nav=nav, flat=flat)


def digest_slots(site):
    """When the scheduled digests of a site go out: daily at digest_time, weekly on weekly_day."""
    return {"יומי": f"כל יום ב-{site['digest_time']}",
            "שבועי": f"כל {site['weekly_day']} ב-{site['digest_time']}"}


@app.route("/memberships/<int:membership_id>/freq", methods=["POST"])
def membership_freq(membership_id):
    freq = request.form.get("freq") or None
    if freq not in (None, *FREQS):
        abort(400)
    db().execute("UPDATE memberships SET notify_freq=? WHERE id=?", (freq, membership_id))
    db().commit()
    return ("", 204)


QUEUE_CSS = """<style>
.qwrap{max-width:none}
.qgrp{background:#fff;border:1px solid var(--line);border-radius:12px;margin:0 0 14px;overflow:hidden}
.qgrp>header{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:12px 14px}
.qgrp>header b{font-size:1.625rem}
.qpill{display:inline-block;padding:3px 12px;border-radius:14px;font-size:0.9375rem;font-weight:700}
.qg{background:#DFF5E3;color:#1D6B33}.qo{background:#FFF1D6;color:#8A4B00}.qn{background:#ECEEF1;color:#4A5260}
.qacts{display:flex;flex-wrap:wrap;gap:8px;padding:0 14px 12px}
.qacts>*{flex:1 1 220px}.qacts button,.qacts a.qbtn{width:100%;min-height:48px;font-size:1rem}
a.qbtn{display:flex;align-items:center;justify-content:center;border-radius:6px;text-decoration:none;font-weight:600}
.qbtn.dark{background:var(--btn);color:#fff}.qbtn.light{background:#fff;border:1px solid var(--gray-line);color:var(--ink)}
button.green{background:#2E7D32;border-color:#2E7D32}button.green:hover{background:#245F27}
.qrows>summary{padding:10px 14px;border-top:1px solid var(--line);color:#1A56B8;cursor:pointer;min-height:44px}
details.qrow{border-top:1px solid #EEF0F3}
details.qrow>summary{display:flex;gap:10px;align-items:flex-start;padding:10px 14px;cursor:pointer;list-style:none;min-height:44px}
details.qrow>summary::-webkit-details-marker{display:none}
.qline{flex:1;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;line-height:1.4}
details.qrow[open] .qline{display:none}
.qmore{color:#9AA3AF;font-size:1.25rem;line-height:1}details.qrow[open] .qmore{transform:rotate(-90deg)}
.qbody{padding:0 14px 14px}
.qmeta{font-size:0.875rem;color:var(--gray)}.qsite{color:var(--brand);font-weight:700}
.qfull{font-size:1.0625rem;line-height:1.5;margin:6px 0}
.qcmp{border-radius:10px;padding:10px;margin:8px 0;font-size:0.9375rem}
.qcmp.qg{background:#F3FAF4;border:1px solid #DDEFE0;color:inherit}.qcmp.qo{background:#FFF9EE;border:1px solid #FBE7BE;color:inherit}
.qbtns{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}.qbtns button{flex:1 1 160px;min-height:46px}
.qnow{padding:0 14px 12px;margin-top:0}.qnow button{flex:1 1 120px;min-height:44px}
.qitem{border-top:1px solid #EEF0F3}.qitem details.qrow{border-top:0}
.qprog{height:8px;background:#E3E6EB;border-radius:4px;overflow:hidden;margin:6px 0}.qprog span{display:block;height:100%;background:#2F3B4C}
</style>"""

QUEUE_ROW = """{% macro qmatch(q) %}{% set f = q['found'] %}{% if f %}<div class="qcmp {{ 'qg' if f['sure'] else 'qo' }}">
<span class="qpill {{ 'qg' if f['sure'] else 'qo' }}">{{ 'כבר קיימת' if f['sure'] else 'דומה' }} · {{ f['share'] }}% מהמילים</span><br>
<a href="{{ url_for('site_search', site_id=q['site_id'], kind='משימות', q=f['public_no']) }}"><b>{{ f['public_no']|pubno }}</b></a> ({{ f['status'] }}){% if f['day'] %} · בפרוטוקול {{ f['day'] }}{% endif %}<br>
"{{ f['text']|truncate(220) }}"</div>{% endif %}
{% if q['words'] and q['site_id'] %}<p class="note" style="margin:4px 0"><a href="{{ url_for('site_protocol_search', site_id=q['site_id'], q=q['words']) }}">חיפוש בפרוטוקולים לפי המלל</a></p>{% endif %}{% endmacro %}
{% macro qmeta(q) %}<div class="qmeta">#{{ q['id'] }} · <span class="qsite">{{ q['site'] or 'ללא אתר' }}</span> · {{ q['reason'] }}{% if q['num'] %} · סעיף {{ q['num'] }}{% endif %}{% if q['topic'] %} · נושא: {{ q['topic'] }}{% endif %}{% if q['target'] %} · יעד: {{ q['target'] }}{% endif %}</div>{% endmacro %}
{% macro qrow(q) %}<div class="qitem"><details class="qrow"><summary><span class="qline">{{ q['task'] }}</span><span class="qmore" aria-hidden="true">‹</span></summary>
<div class="qbody">{{ qmeta(q) }}<div class="qfull">{{ q['task'] }}</div>{{ qmatch(q) }}</div></details>
<form method="post" action="{{ url_for('admin_queue_resolve', qid=q['id']) }}" class="qbtns qnow"><input type="hidden" name="next" value="{{ request.full_path }}">
{% if q['found'] %}<button name="action" value="same" class="green">קיימת – סגור</button>{% endif %}<button name="action" value="new">משימה חדשה</button><button name="action" value="drop" class="secondary">סגור בלי יצירה</button></form></div>{% endmacro %}"""

ADMIN_QUEUE_PAGE = QUEUE_CSS + QUEUE_ROW + """<div class="qwrap">
<p class="note">שורות שהמערכת לא זיהתה בוודאות. כל שורה הושוותה למשימות ולפרוטוקולים של האתר שלה בלבד. שום דבר לא נסגר בלי אישור.</p>
<p class="flash" style="background:#E3F0FF;color:#123E85">השורות של כל אתר נמצאות גם ב<b>תיבת החלטות</b> של האתר, יחד עם שאר ההחלטות.{% if site_id %} <a href="{{ url_for('site_inbox', site_id=site_id) }}">לתיבת ההחלטות של האתר</a>{% endif %}</p>
{% if not items %}<p>{% if site_id %}אין פריטים פתוחים לאתר הזה. <a href="?site=all">כל האתרים</a>{% else %}אין פריטים פתוחים.{% endif %}</p>{% endif %}
{% if sure %}<section class="qgrp" aria-labelledby="g-sure"><header><span class="qpill qg" id="g-sure">כבר קיימות כמשימה</span><b>{{ sure|length }}</b></header>
<p class="note" style="padding:0 14px;margin:0 0 8px">לפחות 85% מהמילים נמצאו במשימה או בשורת פרוטוקול של האתר. אפשר לפתוח כמה שורות ולבדוק לפני הסגירה.</p>
<div class="qacts"><form method="post" action="{{ url_for('admin_queue_bulk') }}" onsubmit="return confirm('לסגור {{ sure|length }} שורות שכבר קיימות כמשימה, בלי ליצור משימות?')">
<input type="hidden" name="site" value="{{ site_id or 'all' }}">{% for q in sure %}<input type="hidden" name="qid" value="{{ q['id'] }}">{% endfor %}
<button class="green">סגירת כל {{ sure|length }} בלי יצירה</button></form>
<a class="qbtn light" href="{{ url_for('admin_queue_review', site=site_id or 'all', group='sure') }}">סקירה אחת-אחת</a></div>
<details class="qrows" open><summary>{{ sure|length }} השורות</summary>{% for q in sure %}{{ qrow(q) }}{% endfor %}</details></section>{% endif %}
{% for key, label, css, rows in [('similar', 'דומות – לבדיקה', 'qo', similar), ('none', 'לא נמצאו', 'qn', notfound)] %}{% if rows %}
<section class="qgrp" aria-labelledby="g-{{ key }}"><header><span class="qpill {{ css }}" id="g-{{ key }}">{{ label }}</span><b>{{ rows|length }}</b></header>
<div class="qacts"><a class="qbtn dark" href="{{ url_for('admin_queue_review', site=site_id or 'all', group=key) }}">סקירה אחת-אחת</a></div>
<details class="qrows" open><summary>{{ rows|length }} השורות</summary>{% for q in rows %}{{ qrow(q) }}{% endfor %}</details></section>{% endif %}{% endfor %}
</div>
<script>
// A row's buttons act on the spot: the row leaves the list and the group's count goes down. "New task" opens its form.
document.addEventListener('submit', function(e){
  var f = e.target;
  if (!f.classList || !f.classList.contains('qnow')) return;
  var b = e.submitter;
  if (!b || b.value === 'new') return;
  e.preventDefault();
  var fd = new FormData(f); fd.append('action', b.value);
  f.querySelectorAll('button').forEach(function(x){ x.disabled = true; });
  fetch(f.getAttribute('action'), {method: 'POST', body: fd, credentials: 'same-origin', headers: {'X-Requested-With': 'fetch', 'Accept': 'application/json'}})
    .then(function(r){ return r.json().catch(function(){ return {}; }).then(function(d){ if (!r.ok) { throw new Error(d.message || 'לא נשמר, נסו שוב'); } return d; }); })
    .then(function(d){
      var item = f.closest('.qitem'), grp = f.closest('.qgrp');
      item.style.transition = 'opacity .3s'; item.style.opacity = '0';
      setTimeout(function(){
        item.remove();
        if (grp) {
          var n = grp.querySelectorAll('.qitem').length;
          grp.querySelectorAll('header b, .qrows>summary').forEach(function(el){ el.textContent = el.tagName === 'B' ? n : n + ' השורות'; });
          var bulk = grp.querySelector('form[action$="bulk-close"]');
          if (bulk) {
            var gone = bulk.querySelector('input[name=qid][value="' + f.getAttribute('action').split('/')[3] + '"]');
            if (gone) { gone.remove(); }
            var bb = bulk.querySelector('button'); if (bb) { bb.textContent = 'סגירת כל ' + n + ' בלי יצירה'; }
            bulk.onsubmit = function(){ return confirm('לסגור ' + n + ' שורות שכבר קיימות כמשימה, בלי ליצור משימות?'); };
          }
          if (!n) { grp.remove(); }
        }
      }, 300);
      var t = document.getElementById('ajax-toast');
      if (!t) { t = document.createElement('div'); t.id = 'ajax-toast'; t.style.cssText = 'position:fixed;bottom:16px;left:16px;right:16px;max-width:360px;margin:auto;padding:10px 14px;border-radius:6px;color:#fff;background:#2E7D32;z-index:9999'; document.body.appendChild(t); }
      t.textContent = d.message || 'נסגר'; t.style.display = 'block'; clearTimeout(t._h); t._h = setTimeout(function(){ t.style.display = 'none'; }, 3000);
    })
    .catch(function(err){ alert(err.message); f.querySelectorAll('button').forEach(function(x){ x.disabled = false; }); });
});
</script>"""

QUEUE_REVIEW_PAGE = QUEUE_CSS + QUEUE_ROW + """<div class="qwrap">
<p><a href="{{ url_for('admin_queue', site=site_id or 'all') }}">› חזרה לתור</a></p>
<p class="qmeta" style="margin:0"><span class="qpill {{ css }}">{{ label }}</span> · נותרו {{ left }}{% if later %} · {{ later }} נדחו לאחר כך{% endif %}</p>
<div class="qprog" aria-hidden="true"><span style="width:{{ pct }}%"></span></div>
{% if q %}<div class="qgrp" style="padding:14px">{{ qmeta(q) }}<div class="qfull" style="font-size:1.125rem">{{ q['task'] }}</div>{{ qmatch(q) }}
<form method="post" action="{{ url_for('admin_queue_review_decide', qid=q['id']) }}">
<input type="hidden" name="site" value="{{ site_id or 'all' }}"><input type="hidden" name="group" value="{{ group }}"><input type="hidden" name="of" value="{{ of }}">
{% if q['found'] %}<p style="margin:8px 0 0"><button name="action" value="same" class="green" style="width:100%;min-height:50px;font-size:1.0625rem">זו אותה משימה – סגור</button></p>{% endif %}
<div class="qbtns"><button name="action" value="new">משימה חדשה</button>{% if not q['found'] %}<button name="action" value="drop" class="secondary">סגור בלי יצירה</button>{% endif %}<button name="action" value="later" class="secondary">אחר כך</button></div>
</form></div>
{% else %}<div class="qgrp" style="padding:16px"><p style="font-size:1.125rem;margin:0 0 8px">סיימת את הקבוצה הזו.</p>
{% if later %}<form method="post" action="{{ url_for('admin_queue_review_restart') }}"><input type="hidden" name="site" value="{{ site_id or 'all' }}"><input type="hidden" name="group" value="{{ group }}">
<button style="width:100%;min-height:48px">חזרה ל-{{ later }} השורות שדחית לאחר כך</button></form>{% endif %}
<p><a href="{{ url_for('admin_queue', site=site_id or 'all') }}">חזרה לתור</a></p></div>{% endif %}
</div>"""


# Pictures and attached files. Without APP_UPLOAD_DIR they are kept next to the database: on Render the code
# folder is replaced at every deploy, while the database sits on the lasting disk.
CODE_UPLOAD_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uploads")
UPLOAD_DIR = os.environ.get("APP_UPLOAD_DIR") or os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "uploads")
scan_reader.CACHE_DIR = os.path.join(UPLOAD_DIR, "scan_cache")  # a picture-only file is read once


def bring_old_uploads(old=CODE_UPLOAD_DIR, new=None):
    """Copies files left in the old folder (inside the code) to the lasting one, keeping what is already there.
    Returns how many were copied. Never stops the start of the application."""
    import shutil
    new = new or UPLOAD_DIR
    copied = 0
    try:
        if os.path.abspath(old) == os.path.abspath(new) or not os.path.isdir(old):
            return 0
        for root, _, files in os.walk(old):
            for name in files:
                src = os.path.join(root, name)
                dst = os.path.join(new, os.path.relpath(src, old))
                if not os.path.exists(dst):
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    shutil.copy2(src, dst)
                    copied += 1
    except OSError:
        pass
    return copied


def storage_status():
    """Where pictures and files are kept, and how many the database lists that are missing on disk."""
    imgs = db().execute("SELECT site_id, file FROM task_images").fetchall()
    atts = db().execute("SELECT site_id, task_id, stored_name FROM task_attachments").fetchall()
    miss_img = sum(1 for r in imgs if not os.path.exists(
        os.path.join(UPLOAD_DIR, "protocol_images", str(r["site_id"]), r["file"])))
    miss_att = sum(1 for r in atts if not os.path.exists(
        os.path.join(UPLOAD_DIR, "task_files", str(r["site_id"]), str(r["task_id"]), r["stored_name"])))
    reviews = db().execute("SELECT file_path FROM mail_review WHERE status='ממתין'").fetchall()
    miss_rev = sum(1 for r in reviews if upload_file(r["file_path"]) is None)
    in_code = os.path.abspath(UPLOAD_DIR).startswith(os.path.dirname(os.path.abspath(__file__)) + os.sep)
    return {"dir": UPLOAD_DIR, "in_code": in_code, "images": len(imgs), "attachments": len(atts),
            "missing_images": miss_img, "missing_attachments": miss_att, "missing_reviews": miss_rev}


UPLOAD_SUBFOLDERS = ("mail_review", "protocol_originals", "intake_queue", "task_files", "protocol_images", "imports")


def upload_file(path):
    """A stored file, found again after the upload folder moved: the same place under UPLOAD_DIR. None if gone."""
    if not path:
        return None
    if os.path.exists(path):
        return path
    norm = path.replace("\\", "/")
    for sub in UPLOAD_SUBFOLDERS:
        mark = "/" + sub + "/"
        if mark in norm:
            alt = os.path.join(UPLOAD_DIR, sub, *norm.split(mark, 1)[1].split("/"))
            if os.path.exists(alt):
                return alt
    return None


@app.template_global()
def review_file_missing(r):
    """A file kept for review whose PDF is no longer on the server (lost before the files moved to the disk)."""
    return upload_file(r["file_path"]) is None


bring_old_uploads()
SECTION_NAV = """<p class="subnav"><a href="{{ url_for('decisions_view', site_id=site_id) }}">החלטות</a> |
<a href="{{ url_for('supervision_view', site_id=site_id) }}">דוחות פיקוח</a> |
<a href="{{ url_for('plans_view', site_id=site_id) }}">תוכניות</a> |
<a href="{{ url_for('progress_view', site_id=site_id) }}">התקדמות</a></p>"""
PAGE_CSS = """<!doctype html><html lang="he" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
html{font-size:125%}body{font-family:Arial;font-size:1rem;color:#222;background:#fff;direction:rtl;margin:16px}th{text-align:right}h1,h2{color:#0F2E46}
table{border-collapse:collapse;width:100%}th{background:#F2F2F2;color:#6B6B6B}
td,th{border:1px solid #ddd;padding:6px;vertical-align:top}
button{background:#0F2E46;color:#fff;border:0;padding:6px 12px;border-radius:999px}
input,textarea,select{padding:4px;margin:2px}
</style>"""


@app.route("/sites/<int:site_id>/task-hygiene")
def task_hygiene_view(site_id):
    """Dry run of the task rules: shows what would change. Writes nothing."""
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()
    records = [{"id": t["id"], "status": t["status"] or "", "topic": t["topic"] or "",
                "text": t["text"] or "", "responsible": t["assignee_text"] or "",
                "target": t["target_text"] or "", "buildings": [],
                "first_date": t["created_at"], "last_date": t["published_at"]}
               for t in tasks if (t["status"] or "") != "בוטלה"]
    apply_topic_pairs(site_id, records)
    by_id = {r["id"]: r for r in records}
    counts = Counter(r["status"] for r in records)
    no_target = [r for r in records
                 if r["status"] not in task_hygiene.CLOSING_STATUSES and not r["target"].strip()]
    saved_all = {}
    for tid, kw in db().execute("SELECT k.task_id, k.keyword FROM task_keywords k JOIN tasks t ON t.id = k.task_id WHERE t.site_id=?", (site_id,)).fetchall():
        saved_all.setdefault(tid, set()).add(kw)
    # review list: what the rules cannot classify (read only, nothing is changed)
    review = []
    for r in records:
        topic = task_hygiene.normalize_topic(r["topic"])
        if topic == task_hygiene.TENANT_CATEGORY:
            why = "שינויי דיירים (נשאר נפרד)"
        elif not topic:
            why = "ללא נושא"
        elif not r["responsible"].strip():
            why = "ללא אחראי"
        else:
            continue
        review.append({"id": r["id"], "topic": r["topic"], "responsible": r["responsible"],
                       "text": r["text"], "status": r["status"], "why": why})
    rejected = {r[0] for r in db().execute("SELECT group_key FROM task_group_rejects").fetchall()}
    groups = []
    for g in task_hygiene.find_merge_groups(records, saved_keywords=saved_all):
        if ",".join(str(i) for i in sorted(g)) in rejected:
            continue  # marked "לא לאחד": not proposed again
        saved = {r[0] for r in db().execute("SELECT keyword FROM task_keywords WHERE task_id=?", (g[0],)).fetchall()}
        groups.append({"members": [by_id[i] for i in g],
                       "keywords": task_hygiene.keywords([by_id[i]["text"] for i in g])
                                   + sorted(saved - set(task_hygiene.keywords([by_id[i]["text"] for i in g]))),
                       "saved": saved})
    by_id_all = {r["id"]: r for r in records}
    pairs = [{"score": p["score"], "same": p["same_topic"], "topics": p["topics"],
              "a": by_id_all[p["ids"][0]], "b": by_id_all[p["ids"][1]]}
             for p in task_hygiene.similar_pairs(records)]
    term = (request.args.get("term") or "").strip()
    subj = []
    if term:
        for g in task_hygiene.subject_groups(records, term):
            subj.append({"members": [by_id[i] for i in sorted(g)]})
    return page("בדיקת משימות (ללא שינוי)", SECTION_NAV + """
<p>סה"כ משימות: {{ total }} | פתוחות בלי יעד (יעברו למעקב): {{ no_target|length }} | קבוצות לאיחוד: {{ groups.total }}</p>
<h2>ספירה לפי סטטוס</h2>
<table><tr><th>סטטוס</th><th>כמות</th></tr>
{% for s, n in counts.items() %}<tr><td>{{ s }}</td><td>{{ n }}</td></tr>{% endfor %}</table>
<h2 id="h-review">רשימת בדיקה: מה שהכללים לא סיווגו (לקריאה בלבד) <span class="note">{{ review.total }}</span></h2>
<p><a href="{{ url_for('task_hygiene_review_csv', site_id=site_id) }}" style="background:#ADD8E6;color:#000;padding:6px 12px;border-radius:6px;text-decoration:none;font-weight:700">הורדת רשימת הבדיקה (CSV)</a></p>
<form method="post" action="{{ url_for('task_hygiene_auto_merge', site_id=site_id) }}" onsubmit="return confirm('לאחד אוטומטית את כל הקבוצות שעוברות את הכללים? כל שלב נרשם ביומן.')" style="margin:6px 0 12px">
<button style="background:#2E7D32">איחוד אוטומטי (רק קבוצות שעוברות את הכללים)</button></form>
<p class="note">אלה משימות שלא נכנסות למערכת החוקים: בלי נושא, בלי אחראי, או "שינויי דיירים". הן לא מאוחדות אוטומטית.</p>
<table><tr><th>מזהה</th><th>סיבה</th><th>נושא</th><th>אחראי</th><th>טקסט</th><th>סטטוס</th></tr>
{% for r in review.rows %}<tr><td>{{ r['id'] }}</td><td>{{ r['why'] }}</td><td>{{ r['topic'] }}</td><td>{{ r['responsible'] }}</td><td>{{ r['text'] }}</td><td>{{ r['status'] }}</td></tr>
{% else %}<tr><td colspan="6">כל המשימות סווגו</td></tr>{% endfor %}</table>
{{ pager(review) }}
<h2>איחוד לפי נושא ובניין (סעיף 7, לאישור)</h2>
<form method="get" style="margin:6px 0 10px">נושא לחיפוש: <input name="term" value="{{ term }}" placeholder="למשל: מפריד שומן"> <button>הצג</button></form>
{% if term %}<p class="note">נמצאו {{ subj|length }} קבוצות עם המילה "{{ term }}" (משימות פתוחות, בלי שינויי דיירים).</p>{% endif %}
{% for g in subj %}<h4>{{ g.members|length }} משימות · נושא: {{ term }}</h4>
<table><tr><th>מזהה</th><th>נושא</th><th>אחראי</th><th>טקסט</th><th>סטטוס</th></tr>
{% for r in g.members %}<tr><td>{{ r['id'] }}</td><td>{{ r['topic'] }}</td><td>{{ r['responsible'] }}</td><td>{{ r['text'] }}</td><td>{{ r['status'] }}</td></tr>{% endfor %}</table>
<form method="post" action="{{ url_for('task_hygiene_merge', site_id=site_id) }}" style="margin:4px 0 18px" onsubmit="return confirm('לאחד את הקבוצה לתוך המשימה הראשונה? הפעולה נרשמת ביומן.')">
<input type="hidden" name="task_id" value="{{ g.members[0]['id'] }}">
{% for r in g.members[1:] %}<input type="hidden" name="member" value="{{ r['id'] }}">{% endfor %}
<button style="background:#2E7D32">איחוד הקבוצה</button></form>
{% else %}{% if term %}<p>אין קבוצות לנושא הזה.</p>{% endif %}{% endfor %}
<h2 id="h-pairs">זוגות דומים לבחינת המפקח (לא מאוחד אוטומטית) <span class="note">{{ pairs.total }}</span></h2>
<p class="note">דמיון מילים של 60% ומעלה, בטקסט שאינו זהה. נושאים שונים מסומנים. כל איחוד דורש אישור ידני.</p>
<table><tr><th>דמיון</th><th>משימה</th><th>נושא</th><th>טקסט</th><th>סטטוס</th><th></th></tr>
{% for p in pairs.rows %}<tr><td>{{ p.score }}</td><td>{{ p.a['id'] }}<br>{{ p.b['id'] }}</td><td>{{ p.topics[0] }}{% if not p.same %}<br><b>≠ {{ p.topics[1] }}</b>{% endif %}</td>
<td>{{ p.a['text'] }}<hr>{{ p.b['text'] }}</td><td>{{ p.a['status'] }}<br>{{ p.b['status'] }}</td>
<td><form method="post" action="{{ url_for('task_hygiene_merge', site_id=site_id) }}" onsubmit="return confirm('לאחד את שתי המשימות לתוך הראשונה? הפעולה נרשמת ביומן.')">
<input type="hidden" name="task_id" value="{{ p.a['id'] }}"><input type="hidden" name="member" value="{{ p.b['id'] }}">
<button style="background:#2E7D32">איחוד</button></form></td></tr>
{% else %}<tr><td colspan="6">אין זוגות דומים</td></tr>{% endfor %}</table>
{{ pager(pairs) }}
<h2 id="h-groups">קבוצות לאיחוד (לאישור) <span class="note">{{ groups.total }}</span></h2>
{% for g in groups.rows %}<h4>{{ g.members[0]['topic'] }} · {{ g.members[0]['responsible'] }} ({{ g.members|length }} משימות)</h4>
<table><tr><th>מזהה</th><th>נושא</th><th>אחראי</th><th>טקסט</th><th>סטטוס</th></tr>
{% for r in g.members %}<tr><td>{{ r['id'] }}</td><td>{{ r['topic'] }}</td><td>{{ r['responsible'] }}</td><td>{{ r['text'] }}</td><td>{{ r['status'] }}</td></tr>{% endfor %}</table>
<form method="post" action="{{ url_for('task_hygiene_keywords', site_id=site_id) }}" style="margin:4px 0 14px">
<input type="hidden" name="task_id" value="{{ g.members[0]['id'] }}">
מילות מפתח: {% for k in g.keywords %}<label style="margin-left:8px"><input type="checkbox" name="kw" value="{{ k }}" {% if (not g.saved) or (k in g.saved) %}checked{% endif %}> {{ k }}</label>{% endfor %}
<input name="extra" placeholder="מילה נוספת" style="margin-right:8px"> <button>שמירה</button></form>
<form method="post" action="{{ url_for('task_hygiene_merge', site_id=site_id) }}" style="margin:0 0 18px" onsubmit="return confirm('לאחד את הקבוצה לתוך המשימה הראשונה? הפעולה נרשמת ביומן.')">
<input type="hidden" name="task_id" value="{{ g.members[0]['id'] }}">
{% for r in g.members[1:] %}<input type="hidden" name="member" value="{{ r['id'] }}">{% endfor %}
<button style="background:#2E7D32">איחוד הקבוצה</button></form>
<form method="post" action="{{ url_for('task_hygiene_reject', site_id=site_id) }}" style="margin:-12px 0 18px" onsubmit="return confirm('לסמן שהקבוצה לא תאוחד? היא לא תוצע שוב.')">
<input type="hidden" name="task_id" value="{{ g.members[0]['id'] }}">
{% for r in g.members %}<input type="hidden" name="member" value="{{ r['id'] }}">{% endfor %}
<button style="background:#757575">לא לאחד</button></form>
{% else %}<p>אין קבוצות</p>{% endfor %}
{{ pager(groups) }}""",
        total=len(records), counts=counts, no_target=no_target, site_id=site_id,
        groups=paginate(groups, "gp", per=10, anchor="h-groups"), review=paginate(review, "rp", anchor="h-review"),
        term=term, subj=subj, pairs=paginate(pairs, "pp", anchor="h-pairs"))


@app.route("/sites/<int:site_id>/task-hygiene/split/<int:task_id>", methods=["GET", "POST"])
def task_split_view(site_id, task_id):
    """One long task split into numbered sub-items, editable. Saved sub-items are kept in
    task_subitems; the task itself is never changed."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    t = db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (task_id, site_id)).fetchone() or abort(404)
    if request.method == "POST":
        texts = [x.strip() for x in request.form.getlist("item") if x.strip()]
        db().execute("DELETE FROM task_subitems WHERE task_id=?", (task_id,))
        for pos, txt in enumerate(texts, start=1):
            db().execute("INSERT INTO task_subitems(task_id, position, text) VALUES (?,?,?)", (task_id, pos, txt))
        db().commit()
        return redirect(url_for("task_split_view", site_id=site_id, task_id=task_id))
    saved = db().execute("SELECT text FROM task_subitems WHERE task_id=? ORDER BY position", (task_id,)).fetchall()
    parsed = task_hygiene.split_numbered(t["text"])
    items = [r[0] for r in saved]  # starts empty: the split is made by hand
    return page("פיצול משימה", """
<p><b>{{ t['topic'] or '' }}</b> · נפתחה {{ t['public_no']|pubno }}<br>{{ t['text'] }}</p>
<p class="note">הסעיפים מסודרים לפי הסדר. ערוך כל תיבה לפי הצורך ולחץ שמירה. השמירה לא משנה את המשימה המקורית.</p>
{% if parsed and parsed.head %}<p><b>כותרת:</b> {{ parsed.head }}</p>{% endif %}
<form method="post">
{% for txt in items %}
<h4>סעיף {{ loop.index }}</h4>
<textarea name="item" rows="4" style="width:100%">{{ txt }}</textarea>
{% else %}<p>לא נמצא ספרור לפיצול. אפשר להוסיף סעיף ידנית בתיבה הבאה.</p>
<textarea name="item" rows="4" style="width:100%"></textarea>{% endfor %}
<p><button>שמירה</button></p>
</form>
<p><a href="{{ url_for('task_hygiene_view', site_id=site_id) }}">חזרה לבדיקת הכללים</a></p>
""", parsed=parsed, items=items, s=s, site_id=site_id, t=t)


def _head_of(task_id):
    """The main task of task_id: itself when it has no parent, else its parent (one level only)."""
    if task_id is None:
        return None
    row = db().execute("SELECT parent_task_id FROM tasks WHERE id=?", (task_id,)).fetchone()
    return row[0] if row and row[0] and row[0] != task_id else task_id


def task_appearances(site_id):
    """For every task of the site: in how many protocols it appeared and its first and last protocol
    date. The item number is not used: it restarts in every protocol."""
    out = {}
    for tid, mid, day in db().execute(
            "SELECT o.task_id, o.meeting_id, m.meeting_date FROM task_occurrences o JOIN tasks t ON t.id = o.task_id "
            "LEFT JOIN meetings m ON m.id = o.meeting_id WHERE t.site_id=?", (site_id,)).fetchall():
        a = out.setdefault(tid, {"meetings": set(), "dates": set()})
        if mid is not None:
            a["meetings"].add(mid)
        iso = parse_date(day) or (day if day and re.fullmatch(r"\d{4}-\d{2}-\d{2}", day) else None)
        if iso:
            a["dates"].add(iso)

    def short(iso):
        return dt.date.fromisoformat(iso).strftime("%d.%m.%y")
    return {tid: {"count": len(a["meetings"]),
                  "first": short(min(a["dates"])) if a["dates"] else "",
                  "last": short(max(a["dates"])) if a["dates"] else ""}
            for tid, a in out.items()}


def _auto_merge_site(site_id):
    """Merge every proposed group that passes all rules: one topic (not empty, not tenant-change),
    a responsible person, one negation state and the similarity threshold. Other groups are skipped.
    The latest task of each group stays; the others are set to בוטלה, their history moves to it, and every step is logged.
    Returns (merged groups, cancelled tasks, skipped groups)."""
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND COALESCE(status,'') != 'בוטלה'", (site_id,)).fetchall()
    records = [{"id": t["id"], "status": t["status"] or "", "topic": t["topic"] or "", "text": t["text"] or "",
                "responsible": t["assignee_text"] or "", "target": t["target_text"] or "", "buildings": [],
                "first_date": t["created_at"], "last_date": t["published_at"]} for t in tasks]
    apply_topic_pairs(site_id, records)
    by_id = {r["id"]: r for r in records}
    saved_all = {}
    for tid, kw in db().execute("SELECT k.task_id, k.keyword FROM task_keywords k JOIN tasks t ON t.id = k.task_id WHERE t.site_id=?", (site_id,)).fetchall():
        saved_all.setdefault(tid, set()).add(kw)
    rejected = {r[0] for r in db().execute("SELECT group_key FROM task_group_rejects").fetchall()}
    merged_groups = merged_tasks = skipped = 0
    for g in task_hygiene.find_merge_groups(records, saved_keywords=saved_all):
        if ",".join(str(i) for i in sorted(g)) in rejected:
            continue
        members = [by_id[i] for i in g]
        topics = {task_hygiene.normalize_topic(m["topic"]) for m in members}
        passes = ((len(topics) == 1 and "" not in topics and task_hygiene.TENANT_CATEGORY not in topics
                   and all(m["responsible"].strip() for m in members))
                  or task_hygiene.identical_group(members))
        if not passes:
            skipped += 1
            continue
        head = max(g)  # the latest task stays and shows the latest status; earlier history moves to it
        db().execute(f"UPDATE tasks SET parent_task_id=NULL WHERE id=? AND parent_task_id IN ({','.join('?' * len(g))})",
                     (head, *g))
        for m_id in (i for i in g if i != head):
            db().execute("UPDATE task_occurrences SET task_id=? WHERE task_id=?", (head, m_id))
            move_task_records(head, m_id)
            # sub-tasks of the cancelled task now hang under the task that stays
            db().execute("UPDATE tasks SET parent_task_id=? WHERE parent_task_id=? AND id != ?", (head, m_id, head))
            db().execute("UPDATE tasks SET status='בוטלה', merged_into=? WHERE id=?", (head, m_id))
            log_task_status(m_id, "בוטלה", f"אוחדה אוטומטית לתוך משימה {head}")
        log_task_status(head, "נשארה לאחר איחוד אוטומטי", f"אוחדו אליה: {', '.join(str(i) for i in g if i != head)}")
        merged_groups += 1
        merged_tasks += len(g) - 1
    db().commit()
    return merged_groups, merged_tasks, skipped


@app.route("/sites/<int:site_id>/subitems/link", methods=["POST"])
def task_subitems_link(site_id):
    """Put the chosen tasks under one main task as sub-items, chosen by hand. Nothing is cancelled:
    each sub-item keeps its own status, person and history."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    main = request.form.get("main", type=int)
    members = [m for m in request.form.getlist("member", type=int) if m and m != main]
    if not main or not members:
        abort(400)
    ids = [main] + members
    marks = ",".join("?" * len(ids))
    found = db().execute(f"SELECT id FROM tasks WHERE site_id=? AND id IN ({marks})", (site_id, *ids)).fetchall()
    if len(found) != len(ids):
        abort(400)
    # one level only: the main task must be a head, and a task that already has sub-items cannot become one
    if db().execute("SELECT parent_task_id FROM tasks WHERE id=?", (main,)).fetchone()[0]:
        abort(400)
    for m in members:
        if db().execute("SELECT 1 FROM tasks WHERE parent_task_id=?", (m,)).fetchone():
            abort(400)
    for m in members:
        db().execute("UPDATE tasks SET parent_task_id=?, parent_manual=1 WHERE id=?", (main, m))
        log_task_status(m, "תת-משימה", f"שויכה תחת משימה {main}")
    log_task_status(main, "משימה ראשית", f"תת-משימות: {', '.join(str(m) for m in members)}")
    db().commit()
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=site_id)))


@app.route("/sites/<int:site_id>/task-hygiene/auto-merge", methods=["POST"])
def task_hygiene_auto_merge(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    mg, mt, sk = _auto_merge_site(site_id)
    return page("תוצאת איחוד אוטומטי - " + s["name"], """
<p>אוחדו {{ mg }} קבוצות ({{ mt }} משימות בוטלו לטובת המשימה האחרונה בכל קבוצה).</p>
<p>קבוצות שלא עברו את הכללים ונשארו לבדיקה ידנית: {{ sk }}.</p>
<p><a href="{{ url_for('task_hygiene_view', site_id=s['id']) }}">חזרה לבדיקת הכללים</a></p>
""", s=s, mg=mg, mt=mt, sk=sk)


@app.route("/tasks/auto-merge/<token>")
def tasks_auto_merge_all(token):
    """Periodic run for every site (called by the external scheduler): the same merge rules as the button.
    Each site is handled on its own. Only the token holder can run it."""
    import hmac
    expected = os.environ.get("TASK_AUTOMERGE_TOKEN", "")
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        abort(404)
    results = {}
    for site in db().execute("SELECT id, name FROM sites").fetchall():
        mg, mt, sk = _auto_merge_site(site["id"])
        results[site["name"]] = {"groups": mg, "cancelled": mt, "skipped": sk}
    return jsonify(results)


@app.route("/sites/<int:site_id>/task-hygiene/review.csv")
def task_hygiene_review_csv(site_id):
    """Download the review list (what the rules could not classify) as CSV. Read only."""
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = []
    pairs = topic_pair_map(site_id)
    for t in db().execute("SELECT * FROM tasks WHERE site_id=? AND COALESCE(status,'') != 'בוטלה' ORDER BY public_no", (site_id,)).fetchall():
        raw_key = task_hygiene.normalize_topic(t["topic"])
        topic = task_hygiene.normalize_topic(pairs.get(raw_key, raw_key))
        if topic == task_hygiene.TENANT_CATEGORY:
            why = "שינויי דיירים"
        elif not topic:
            why = "ללא נושא"
        elif not (t["assignee_text"] or "").strip():
            why = "ללא אחראי"
        else:
            continue
        rows.append([t["id"], t["public_no"], why, t["topic"] or "", t["assignee_text"] or "",
                     t["text"] or "", t["status"] or "", t["target_text"] or ""])
    header = ["id", "public_no", "reason", "topic", "responsible", "text", "status", "target"]
    return _csv_download("review_site_%d.csv" % site_id, header, rows)


DUPLICATE_MIN_SCORE = 0.5  # share of the shorter text's words found in the other one


def duplicate_pairs(site_id):
    """A task waiting for closure (it dropped out of the latest full protocol) and an open task of the same
    topic opened in a later protocol are probably the same matter, recorded twice. Each waiting task gets its
    most similar candidate; each candidate is used once. Nothing is merged here: a person approves each pair.
    Returns [{"old", "new", "score"}], most similar first."""
    pairs_map = topic_pair_map(site_id)

    def topic(raw):
        key = task_hygiene.normalize_topic(raw)
        return task_hygiene.normalize_topic(pairs_map.get(key, key))
    old = db().execute(
        "SELECT t.* FROM tasks t JOIN task_closure_pending p ON p.task_id = t.id WHERE t.site_id=? "
        "AND COALESCE(t.status,'') NOT IN ('בוצע','בוטלה','החלטה')", (site_id,)).fetchall()
    old_ids = {t["id"] for t in old}
    new = [t for t in db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND COALESCE(status,'') NOT IN ('בוצע','בוטלה','החלטה') "
        "AND merged_into IS NULL", (site_id,)).fetchall() if t["id"] not in old_ids]
    scored = []
    for o in old:
        for n in new:
            if n["id"] <= o["id"] or not topic(o["topic"]) or topic(o["topic"]) != topic(n["topic"]):
                continue
            score = task_hygiene.containment(o["text"] or "", n["text"] or "")
            if score >= DUPLICATE_MIN_SCORE:
                scored.append((score, task_hygiene.similarity(o["text"] or "", n["text"] or ""), o, n))
    scored.sort(key=lambda s: (-s[0], -s[1], s[2]["id"]))
    used_old, used_new, out = set(), set(), []
    for score, _sim, o, n in scored:
        if o["id"] in used_old or n["id"] in used_new:
            continue
        used_old.add(o["id"])
        used_new.add(n["id"])
        out.append({"old": o, "new": n, "score": round(100 * score)})
    return out


TASK_TABLES = ("task_status_log", "task_comments", "task_docs", "task_links", "task_assignments", "task_images",
               "task_attachments", "task_closure_pending", "task_targets", "task_occurrences", "task_subitems",
               "task_keywords")


def delete_task_rows(task_id):
    """Removes a task and everything recorded against it; tasks that pointed at it no longer do."""
    d = db()
    d.execute("DELETE FROM task_attachment_captions WHERE attachment_id IN "
              "(SELECT id FROM task_attachments WHERE task_id=?)", (task_id,))
    for table in TASK_TABLES:
        d.execute(f"DELETE FROM {table} WHERE task_id=?", (task_id,))
    d.execute("UPDATE tasks SET parent_task_id=NULL WHERE parent_task_id=?", (task_id,))
    d.execute("UPDATE tasks SET merged_into=NULL WHERE merged_into=?", (task_id,))
    d.execute("DELETE FROM tasks WHERE id=?", (task_id,))


def move_task_records(head, member):
    """What people recorded on a merged task moves to the task that stays: comments, files, photos,
    documents, personal links and the people on it (the head's responsible party stays responsible)."""
    d = db()
    for table in ("task_comments", "task_attachments", "task_docs", "task_links", "task_targets"):
        d.execute(f"UPDATE {table} SET task_id=? WHERE task_id=?", (head, member))
    d.execute("UPDATE OR IGNORE task_images SET task_id=? WHERE task_id=?", (head, member))
    head_has_responsible = d.execute(
        "SELECT 1 FROM task_assignments WHERE task_id=? AND is_responsible=1", (head,)).fetchone()
    for a in d.execute("SELECT * FROM task_assignments WHERE task_id=?", (member,)).fetchall():
        d.execute("INSERT OR IGNORE INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_cc, is_responsible) "
                  "VALUES (?,?,?,?,?,0)", (head, a["contact_id"], a["raw_name"], a["confirmed"], a["is_cc"]))
        d.execute("UPDATE task_assignments SET confirmed=MAX(confirmed, ?) WHERE task_id=? AND contact_id=?",
                  (a["confirmed"], head, a["contact_id"]))
        if a["is_responsible"] and not head_has_responsible:
            d.execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?",
                      (head, a["contact_id"]))
            head_has_responsible = True
    d.execute("DELETE FROM task_assignments WHERE task_id=?", (member,))  # a cancelled task sends no reminders
    d.execute("DELETE FROM task_closure_pending WHERE task_id=?", (member,))


def merge_tasks(head, members, note):
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (head,)).fetchone()
    audit(t["site_id"] if t else None, "מיזוג משימות", f"משימות {', '.join(map(str, members))} אוחדו אל {head}: {note}")
    return _merge_tasks(head, members, note)


def _merge_tasks(head, members, note):
    """Members become part of head: their protocol history moves to it, sub-tasks hang under it, they are
    set to בוטלה with merged_into and leave the closure queue. Every step is logged."""
    for m in members:
        db().execute("UPDATE task_occurrences SET task_id=? WHERE task_id=?", (head, m))
        move_task_records(head, m)
        db().execute("UPDATE tasks SET parent_task_id=? WHERE parent_task_id=? AND id != ?", (head, m, head))
        db().execute("UPDATE tasks SET status='בוטלה', merged_into=? WHERE id=?", (head, m))
        log_task_status(m, "בוטלה", f"{note}: אוחדה לתוך משימה {head}")
    db().execute("UPDATE tasks SET parent_task_id=NULL WHERE id=? AND parent_task_id IN "
                 f"({','.join('?' * len(members))})", (head, *members))
    log_task_status(head, "נשארה לאחר איחוד", f"{note}: אוחדו אליה משימות {', '.join(str(m) for m in members)}")


def repeat_pairs(site_id):
    """A task that a later protocol repeated word for word but that was recorded as its own sub-task
    (the earlier matching rule did that when similar tasks existed). Each pair: the earlier task and its copy."""
    rows = db().execute(
        "SELECT c.id AS cid, c.public_no AS c_no, c.status AS c_status, c.text, "
        "p.id AS pid, p.public_no AS p_no, p.status AS p_status, p.text AS p_text, "
        "EXISTS(SELECT 1 FROM task_closure_pending x WHERE x.task_id = p.id) AS p_pending "
        "FROM tasks c JOIN tasks p ON p.id = c.parent_task_id "
        "WHERE c.site_id=? AND COALESCE(c.status,'') != 'בוטלה' AND COALESCE(p.status,'') != 'בוטלה' "
        "AND c.merged_into IS NULL AND p.merged_into IS NULL ORDER BY p.public_no, c.id", (site_id,)).fetchall()
    return [r for r in rows if task_hygiene.exact_text(r["text"])
            and task_hygiene.exact_text(r["text"]) == task_hygiene.exact_text(r["p_text"])]


@app.route("/sites/<int:site_id>/repeat-duplicates", methods=["GET", "POST"])
def repeat_duplicates(site_id):
    """The supervisor joins each copy with its earlier task: the later one carries on with the whole history,
    and the earlier one leaves the closure check."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    pairs = repeat_pairs(site_id)
    if request.method == "POST":
        valid = {(r["pid"], r["cid"]) for r in pairs}
        done = 0
        for value in request.form.getlist("pair"):
            try:
                pid, cid = (int(x) for x in value.split("-"))
            except ValueError:
                continue
            if (pid, cid) in valid:
                merge_tasks(cid, [pid], "אותו נוסח בדיוק בפרוטוקול מאוחר")
                done += 1
        db().commit()
        flash(f"אוחדו {done} זוגות")
        return redirect(url_for("repeat_duplicates", site_id=site_id))
    return page("משימה שחזרה ונרשמה פעמיים - " + s["name"], """
<p class="note">משימה שהופיעה שוב בפרוטוקול באותו נוסח בדיוק, אבל נרשמה כתת-משימה חדשה, והמשימה המקורית נשלחה לבדיקת סגירה.
באיחוד, המשימה המאוחרת ממשיכה עם כל ההיסטוריה (הערות, קבצים, אחראים), והמקורית יוצאת מבדיקת הסגירה.</p>
{% if pairs %}<form method="post">
<p><label><input type="checkbox" onclick="document.querySelectorAll('.pick').forEach(function(c){c.checked=this.checked}, this)"> סימון הכול</label></p>
<table class="cards"><tr><th></th><th>הנוסח</th><th>המשימה המקורית</th><th>ההעתק</th></tr>
{% for r in pairs %}<tr><td><input type="checkbox" class="pick" name="pair" value="{{ r['pid'] }}-{{ r['cid'] }}" aria-label="איחוד"></td>
<td data-label="הנוסח">{{ r['text'] }}</td>
<td data-label="המקורית">{{ r['p_no']|pubno }} · {{ r['p_status'] }}{% if r['p_pending'] %} · <b>ממתינה לסגירה</b>{% endif %}</td>
<td data-label="ההעתק">{{ r['c_no']|pubno }} · {{ r['c_status'] }}</td></tr>{% endfor %}</table>
<p><button>איחוד הזוגות שסומנו</button></p></form>
{% else %}<p>אין משימות כאלה.</p>{% endif %}
""", s=s, pairs=pairs)


@app.route("/sites/<int:site_id>/duplicates", methods=["GET", "POST"])
def site_duplicates(site_id):
    """Pairs of tasks that are probably one matter recorded twice (see duplicate_pairs). The supervisor
    approves each pair; the later task stays, with the earlier one's history."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    pairs = duplicate_pairs(site_id)
    if request.method == "POST":
        valid = {(p["old"]["id"], p["new"]["id"]) for p in pairs}
        done = 0
        for value in request.form.getlist("pair"):
            try:
                o, n = (int(x) for x in value.split(":"))
            except ValueError:
                abort(400)
            if (o, n) not in valid:
                abort(400)
            merge_tasks(n, [o], "המשך שלא זוהה בקליטה")
            done += 1
        if done:
            _log_intake(site_id, "איחוד כפולות", f"אושרו {done} זוגות: המשימה הישנה אוחדה לתוך החדשה")
        db().commit()
        flash(f"אוחדו {done} זוגות")
        return redirect(url_for("site_duplicates", site_id=site_id))
    return page("משימות שנרשמו פעמיים - " + s["name"], """
<p class="note">בכל זוג: משימה שלא הופיעה בפרוטוקול האחרון וממתינה לאישור סגירה, ומשימה חדשה באותו נושא שנפתחה אחריה בנוסח דומה. כנראה זה אותו עניין שלא זוהה כהמשך. סמנו את הזוגות הנכונים: המשימה החדשה נשארת, וההיסטוריה של הישנה עוברת אליה. זוג שלא סומן לא משתנה.</p>
<form method="post"><table class="cards"><tr><th>לאחד</th><th>נושא</th><th>משימה ישנה (ממתינה לסגירה)</th><th>משימה חדשה</th><th>דמיון</th></tr>
{% for p in pairs %}<tr><td data-label="לאחד"><input type="checkbox" name="pair" value="{{ p.old['id'] }}:{{ p.new['id'] }}"></td><td data-label="נושא">{{ p.old['topic'] or '' }}</td>
<td data-label="ישנה">{{ p.old['public_no']|pubno }} · {{ p.old['text'] }}<br><span class="note">{{ p.old['assignee_text'] or '' }} · {{ p.old['target_text'] or '' }}</span></td>
<td data-label="חדשה">{{ p.new['public_no']|pubno }} · {{ p.new['text'] }}<br><span class="note">{{ p.new['assignee_text'] or '' }} · {{ p.new['target_text'] or '' }}</span></td>
<td data-label="דמיון">{{ p.score }}%</td></tr>
{% else %}<tr><td colspan="5">לא נמצאו זוגות</td></tr>{% endfor %}</table>
{% if pairs %}<p><button>אחד את הזוגות שסומנו</button></p>{% endif %}</form>
""", s=s, pairs=pairs)


SPLIT_MAX_DAYS = 60  # a protocol quotes meetings of the last two months at most


def split_fragments(site_id):
    """Protocols stored under a date other than the one in their file name: older intake split one file
    into fragments by dates quoted inside it. One group per file: the date in its name, the meeting that
    already has that date (target, or None) and the fragments. A group whose meetings are partly drafts
    and partly published is marked manual: it is shown and never changed here."""
    by_file = {}
    for m in db().execute("SELECT id, kind, meeting_date, status, source_name, staged_rows FROM meetings "
                          "WHERE site_id=? AND source_name IS NOT NULL AND COALESCE(date_confirmed, 0)=0 ORDER BY id",
                          (site_id,)).fetchall():
        day = date_from_filename(m["source_name"])
        if day:
            by_file.setdefault((norm_kind(m["kind"]), m["source_name"], day), []).append(m)
    groups = []
    for (kind, name, day), ms in by_file.items():
        # a stored date that matches the file name apart from a wrong year in the name is right as it is
        parts = [m for m in ms if m["meeting_date"] != day and m["meeting_date"] != _year_fixed(day, m["meeting_date"])]
        if not parts:
            continue
        targets = [m for m in ms if m["meeting_date"] == day]
        target = targets[0] if targets else None
        statuses = {m["status"] for m in parts + targets}
        # A fragment quotes an earlier meeting of the last weeks. A stored date later than the file's date,
        # or far before it, means the file name is wrong (a typo in the year), not that the file was split.
        name_suspect = any(not p["meeting_date"] or p["meeting_date"] > day
                           or (dt.date.fromisoformat(day) - dt.date.fromisoformat(p["meeting_date"])).days > SPLIT_MAX_DAYS
                           for p in parts)
        reason = ("תאריך בשם הקובץ כנראה שגוי" if name_suspect
                  else "טיוטה ופרסום מעורבים" if len(statuses) > 1 or len(targets) > 1 else "")
        groups.append({"key": str(parts[0]["id"]), "file": name, "kind": kind, "day": day, "target": target,
                       "parts": [dict(p, rows=len(json.loads(p["staged_rows"] or "[]")),
                                      problem=_date_problem(day, p["meeting_date"])[0],
                                      proposed=_date_problem(day, p["meeting_date"])[1]) for p in parts],
                       "manual": bool(reason), "reason": reason})
    groups.sort(key=lambda g: g["day"])
    # the same protocol taken twice: two parts with the same stored date and the same number of rows
    seen = {}
    for g in groups:
        for p in g["parts"]:
            seen.setdefault((p["meeting_date"], p["rows"]), []).append(p["id"])
    for g in groups:
        for p in g["parts"]:
            p["twins"] = [i for i in seen[(p["meeting_date"], p["rows"])] if i != p["id"]]
    return groups


def _year_fixed(named, stored):
    """The file-name date with the stored date's year: a file named with a wrong year."""
    try:
        return dt.date.fromisoformat(named).replace(year=dt.date.fromisoformat(stored).year).isoformat()
    except (TypeError, ValueError):
        return None


def _date_problem(named, stored):
    """What is wrong with a protocol's date, in words, and the date proposed instead (or None)."""
    if not stored:
        return f"לפרוטוקול אין תאריך שמור. בשם הקובץ כתוב {_ddmmyy(named)}.", named
    fixed = _year_fixed(named, stored)
    year_typo = fixed and fixed != named
    proposed = fixed if year_typo else named
    gap = (dt.date.fromisoformat(stored) - dt.date.fromisoformat(proposed)).days
    when = f"{abs(gap)} ימים {'אחרי' if gap > 0 else 'לפני'}"
    text = f"הפרוטוקול שמור בתאריך {_ddmmyy(stored)}, {when} התאריך שבשם הקובץ"
    if year_typo:
        text += f" ({_ddmmyy(named)}, וכנראה השנה בשם הקובץ שגויה: {dt.date.fromisoformat(named).year} במקום {dt.date.fromisoformat(stored).year})"
    else:
        text += f" ({_ddmmyy(named)})"
    return text + ".", proposed


def merge_meeting_into(part_id, target_id):
    """Move one fragment's rows and task history into the target protocol, then delete the fragment.
    A task that already appears in the target keeps that one appearance."""
    d = db()
    for o in d.execute("SELECT id, task_id FROM task_occurrences WHERE meeting_id=?", (part_id,)).fetchall():
        if d.execute("SELECT 1 FROM task_occurrences WHERE meeting_id=? AND task_id=?", (target_id, o["task_id"])).fetchone():
            d.execute("DELETE FROM task_occurrences WHERE id=?", (o["id"],))
        else:
            d.execute("UPDATE task_occurrences SET meeting_id=? WHERE id=?", (target_id, o["id"]))
    for table, col in (("task_targets", "meeting_id"), ("task_images", "meeting_id"), ("task_closure_pending", "meeting_id"),
                       ("tasks", "last_meeting_id"), ("intake_log", "meeting_id"), ("admin_queue", "meeting_id")):
        d.execute(f"UPDATE {table} SET {col}=? WHERE {col}=?", (target_id, part_id))
    part_rows = json.loads(d.execute("SELECT staged_rows FROM meetings WHERE id=?", (part_id,)).fetchone()[0] or "[]")
    target_rows = json.loads(d.execute("SELECT staged_rows FROM meetings WHERE id=?", (target_id,)).fetchone()[0] or "[]")
    day = d.execute("SELECT meeting_date FROM meetings WHERE id=?", (target_id,)).fetchone()[0]
    day_txt = _ddmmyy(day)
    for r in part_rows:
        r["meeting_date"] = day_txt
    d.execute("UPDATE meetings SET staged_rows=? WHERE id=?",
              (json.dumps(target_rows + part_rows, ensure_ascii=False), target_id))
    d.execute("DELETE FROM meetings WHERE id=?", (part_id,))


@app.route("/sites/<int:site_id>/split-repair", methods=["GET", "POST"])
def site_split_repair(site_id):
    """One time: join back protocols that an older intake split by dates quoted inside the file. Preview
    first; only the files the supervisor marks are changed. Tasks keep their history."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    groups = split_fragments(site_id)
    if request.method == "POST":
        chosen = set(request.form.getlist("group"))
        done = 0
        for g in groups:
            if g["key"] not in chosen or g["manual"]:
                continue
            parts = [p["id"] for p in g["parts"]]
            if g["target"] is None:
                target_id = parts.pop(0)
                db().execute("UPDATE meetings SET meeting_date=? WHERE id=?", (g["day"], target_id))
            else:
                target_id = g["target"]["id"]
            for pid in parts:
                merge_meeting_into(pid, target_id)
            _log_intake(site_id, "איחוד פרוטוקול מפוצל",
                        f"{g['file']}: {len(g['parts'])} חלקים אוחדו לפרוטוקול אחד בתאריך {_ddmmyy(g['day'])}", target_id)
            done += 1
        db().commit()
        flash(f"תוקנו {done} קבצים")
        return redirect(url_for("site_split_repair", site_id=site_id))
    return page("פרוטוקולים שהתפצלו - " + s["name"], """
<style>
.rp{font-size:1.125rem;line-height:1.6}
.rp h3{font-size:1.5rem!important}
.rp .lead{font-size:1.125rem;color:#333;margin:6px 0 16px}
.fixrow{border:2px solid var(--gray-line);border-right:8px solid var(--red);border-radius:12px;padding:16px 20px;margin:18px 0;background:#fff}
.fixrow .head{font-size:1.25rem;font-weight:bold}.fixrow .head a{color:#1565c0}
.fixrow .file{font-size:0.9375rem;color:#666;margin-top:2px}
.dates{display:flex;flex-wrap:wrap;gap:14px;margin:14px 0}
.dbox{flex:1 1 220px;border-radius:10px;padding:10px 14px;background:var(--gray-light)}
.dbox span{display:block;font-size:1rem;color:#555}.dbox b{display:block;font-size:1.875rem;letter-spacing:1px}
.dbox.prop{background:#E8F5E9}.dbox.prop b{color:#2E7D32}
.why{font-size:1.125rem;color:#333}
.twin{font-size:1.125rem;color:var(--red);font-weight:bold;margin-top:8px}
.fixrow .q{font-size:1.5rem;font-weight:bold;margin:16px 0 12px}
.fixrow .btns{display:flex;flex-wrap:wrap;gap:12px}
.fixrow .btns button{font-size:1.25rem;padding:12px 28px;border-radius:8px;min-height:52px}
.fixrow .yes{background:#2E7D32}.fixrow .yes:hover{background:#1B5E20}
.fixrow .no{background:#fff;color:#222;border:2px solid #888}.fixrow .no:hover{background:#F2F2F2}
.fixrow details{margin-top:12px;font-size:1rem}.fixrow details input{font-size:1.125rem;padding:6px}
.mergebox{font-size:1.0625rem}
@media (max-width:640px){.dbox b{font-size:1.625rem}.fixrow .btns button{flex:1 1 100%}}
</style>
<div class="rp">
{% if merge %}<h3>קבצים שהתפצלו: לאיחוד ({{ merge|length }})</h3>
<p class="lead">קובץ אחד נשמר בטעות כמה פרוטוקולים. באישור החלקים מאוחדים לפרוטוקול אחד בתאריך שבשם הקובץ. המשימות נשמרות.</p>
<form method="post" class="mergebox"><table class="cards"><tr><th>לאחד</th><th>קובץ</th><th>תאריך לפי שם הקובץ</th><th>פרוטוקול קיים בתאריך הזה</th><th>חלקים בתאריכים אחרים</th></tr>
{% for g in merge %}<tr><td data-label="לאחד"><input type="checkbox" name="group" value="{{ g.key }}" style="width:22px;height:22px"></td>
<td data-label="קובץ">{{ g.file }}</td><td data-label="תאריך">{{ g.day|ddmmyy }}</td>
<td data-label="קיים">{% if g.target %}<a href="{{ url_for('meeting_view', meeting_id=g.target['id']) }}">#{{ g.target['id'] }}</a>{% else %}אין; החלק הראשון יקבל את התאריך{% endif %}</td>
<td data-label="חלקים">{% for p in g.parts %}<a href="{{ url_for('meeting_view', meeting_id=p['id']) }}">#{{ p['id'] }}</a> · {{ p['meeting_date']|ddmmyy }} · {{ p['rows'] }} שורות{% if p['status'] != 'published' %} · טיוטה{% endif %}<br>{% endfor %}</td></tr>{% endfor %}</table>
<p><button style="font-size:1.125rem;padding:10px 22px">אחד את הקבצים שסומנו</button></p></form>{% endif %}
<h3>תאריכים לבדיקה ({{ fix|length }})</h3>
<p class="lead">בכל כרטיס: התאריך השמור מול התאריך בשם הקובץ. פתחו את הפרוטוקול, בדקו את התאריך בראש העמוד הראשון, וענו כן או לא.</p>
{% for g in fix %}{% for p in g.parts %}<div class="fixrow">
<div class="head"><a href="{{ url_for('meeting_view', meeting_id=p['id']) }}" target="_blank">פתיחת פרוטוקול #{{ p['id'] }}</a> · {{ p['rows'] }} שורות{% if p['status'] != 'published' %} · טיוטה{% endif %}</div>
<div class="file">{{ g.file }}</div>
<div class="dates"><div class="dbox"><span>שמור במערכת</span><b>{{ p['meeting_date']|ddmmyy }}</b></div>
<div class="dbox"><span>בשם הקובץ</span><b>{{ g.day|ddmmyy }}</b></div>
{% if p['proposed'] != g.day %}<div class="dbox prop"><span>שם הקובץ בתיקון השנה</span><b>{{ p['proposed']|ddmmyy }}</b></div>{% endif %}</div>
<div class="why">{{ p['problem'] }}</div>
{% if p['twins'] %}<div class="twin">שימו לב: כנראה אותו פרוטוקול נקלט פעמיים, ראו {% for t in p['twins'] %}<a href="{{ url_for('meeting_view', meeting_id=t) }}" target="_blank">#{{ t }}</a>{% if not loop.last %}, {% endif %}{% endfor %}. את הכפול מוחקים ב<a href="{{ url_for('site_audit', site_id=s['id']) }}">ביקורת פרוטוקולים</a>.</div>{% endif %}
<form method="post" action="{{ url_for('split_repair_date', site_id=s['id'], meeting_id=p['id']) }}">
<div class="q">לשנות את התאריך ל-{{ p['proposed']|ddmmyy }}?</div>
<div class="btns"><button class="yes" name="answer" value="yes">כן, לשנות ל-{{ p['proposed']|ddmmyy }}</button>
<button class="no" name="answer" value="no">לא, {{ p['meeting_date']|ddmmyy }} נכון</button></div>
<details><summary>תאריך אחר</summary><input name="date_other" placeholder="dd/mm/yy" style="width:130px"> <button name="answer" value="other">שמירה</button></details>
</form></div>{% endfor %}
{% else %}<p class="lead">אין תאריכים לבדיקה. הכול תקין.</p>{% endfor %}
</div>
""", s=s, merge=[g for g in groups if not g["manual"]], fix=[g for g in groups if g["manual"]])


@app.route("/sites/<int:site_id>/protocol-dates", methods=["GET", "POST"])
def protocol_dates(site_id):
    """The supervisor's table for correcting protocols by hand: every protocol of the site with the date
    saved, the date written in its file name, its kind and its rows. Only rows that were changed are saved;
    each change is logged and the date counts as confirmed."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    meetings = db().execute(
        """SELECT m.id, m.kind, m.meeting_date, m.source_name, m.status, COALESCE(m.date_confirmed, 0) AS confirmed,
                  (SELECT COUNT(*) FROM task_occurrences o WHERE o.meeting_id = m.id) AS rows
           FROM meetings m WHERE m.site_id=? ORDER BY m.meeting_date DESC, m.id DESC""", (site_id,)).fetchall()
    if request.method == "POST":
        use_name = set(request.form.getlist("use_name"))
        changes = []
        for m in meetings:
            key = str(m["id"])
            day = (request.form.get(f"date_{key}") or "").strip()
            if key in use_name and date_from_filename(m["source_name"]):
                day = date_from_filename(m["source_name"])
            kind = norm_kind(request.form.get(f"kind_{key}") or m["kind"])
            if kind not in PROTOCOL_KINDS:
                kind = m["kind"]
            try:
                day = dt.date.fromisoformat(day).isoformat() if day else m["meeting_date"]
            except ValueError:
                day = m["meeting_date"]
            if day == m["meeting_date"] and kind == m["kind"]:
                continue
            db().execute("UPDATE meetings SET meeting_date=?, kind=?, date_confirmed=1 WHERE id=?", (day, kind, m["id"]))
            what = []
            if day != m["meeting_date"]:
                what.append(f"תאריך {_ddmmyy(m['meeting_date'])} ← {_ddmmyy(day)}")
            if kind != m["kind"]:
                what.append(f"סוג {m['kind']} ← {kind}")
            _log_intake(site_id, "תיקון ידני של פרוטוקול", f"#{m['id']} {m['source_name'] or ''}: " + ", ".join(what), m["id"])
            changes.append(f"#{m['id']}: " + ", ".join(what))
        db().commit()
        flash(("נשמרו " + str(len(changes)) + " שינויים: " + " · ".join(changes)) if changes else "לא היו שינויים לשמירה")
        return redirect(url_for("protocol_dates", site_id=site_id, only=request.form.get("only") or None))
    per_day = Counter(m["meeting_date"] for m in meetings if m["meeting_date"])
    items = []
    for m in meetings:
        named = date_from_filename(m["source_name"])
        flags = []
        if named and named != m["meeting_date"]:
            flags.append("שונה משם הקובץ")
        if not m["meeting_date"]:
            flags.append("אין תאריך")
        elif per_day[m["meeting_date"]] > 1:
            flags.append("עוד פרוטוקול באותו תאריך")
        try:
            wd = WEEKDAYS[(dt.date.fromisoformat(m["meeting_date"]).weekday() + 1) % 7]
        except (TypeError, ValueError):
            wd = ""
        items.append({"m": m, "named": named, "flags": flags, "wd": wd})
    only = request.args.get("only") == "1"
    shown = [i for i in items if i["flags"]] if only else items
    return page("עריכת תאריכים וסוגי פרוטוקולים", """
<p class="subnav"><a href="{{ url_for('site_protocols', site_id=s['id']) }}">מאגר הפרוטוקולים</a><a href="{{ url_for('site_audit', site_id=s['id']) }}">ביקורת ומחיקה</a></p>
<p class="note">משנים תאריך או סוג בשורה, או מסמנים "לפי שם הקובץ", ולוחצים "שמירת השינויים". רק שורות שהשתנו נשמרות, וכל שינוי נרשם ביומן הקליטה. המשימות והסטטוסים שלהן לא משתנים.</p>
<nav class="chips" aria-label="סינון"><a href="{{ url_for('protocol_dates', site_id=s['id']) }}"{% if not only %} class="on" aria-current="true"{% endif %}>הכול <b>{{ items|length }}</b></a><a href="{{ url_for('protocol_dates', site_id=s['id'], only=1) }}"{% if only %} class="on" aria-current="true"{% endif %}>רק לבדיקה <b>{{ items|selectattr('flags')|list|length }}</b></a></nav>
<form method="post" id="pd">{% if only %}<input type="hidden" name="only" value="1">{% endif %}
<div class="pdbar"><button class="primary">שמירת השינויים</button> <span class="note" id="pd-n"></span></div>
<table class="cards pdt"><tr><th>#</th><th>שם הקובץ</th><th>תאריך בשם הקובץ</th><th>תאריך הפרוטוקול</th><th>סוג</th><th>שורות</th><th>בדיקה</th></tr>
{% for i in shown %}{% set m = i.m %}<tr{% if i.flags %} class="pdflag"{% endif %}>
<td data-label="#"><a href="{{ url_for('meeting_view', meeting_id=m['id']) }}" target="_blank">#{{ m['id'] }}</a>{% if m['status'] != 'published' %}<br><span class="note">טיוטה</span>{% endif %}</td>
<td data-label="שם הקובץ"><bdi class="fname">{{ m['source_name'] or '' }}</bdi></td>
<td data-label="תאריך בשם הקובץ">{% if i.named %}<b>{{ i.named|ddmmyy }}</b>{% if i.named != m['meeting_date'] %}<label class="usename"><input type="checkbox" name="use_name" value="{{ m['id'] }}"> לפי שם הקובץ</label>{% endif %}{% else %}<span class="note">אין תאריך בשם</span>{% endif %}</td>
<td data-label="תאריך הפרוטוקול"><input type="date" name="date_{{ m['id'] }}" value="{{ m['meeting_date'] or '' }}" data-was="{{ m['meeting_date'] or '' }}" aria-label="תאריך פרוטוקול {{ m['id'] }}"> <span class="note">{{ i.wd }}</span>{% if m['confirmed'] %}<br><span class="note">✓ אושר ידנית</span>{% endif %}</td>
<td data-label="סוג"><select name="kind_{{ m['id'] }}" data-was="{{ m['kind'] }}" aria-label="סוג פרוטוקול {{ m['id'] }}">{% for k in kinds %}<option{% if norm_kind(m['kind']) == k %} selected{% endif %}>{{ k }}</option>{% endfor %}</select></td>
<td data-label="שורות">{{ m['rows'] }}</td>
<td data-label="בדיקה">{% for f in i.flags %}<span class="pill s-recheck">{{ f }}</span> {% else %}<span class="note">תקין</span>{% endfor %}</td></tr>
{% else %}<tr><td colspan="7">אין פרוטוקולים לבדיקה</td></tr>{% endfor %}</table>
<div class="pdbar"><button class="primary">שמירת השינויים</button></div></form>
<script>
(function(){
  var f=document.getElementById('pd'), n=document.getElementById('pd-n');
  function count(){
    var c=0;
    f.querySelectorAll('[data-was]').forEach(function(el){
      var changed=el.value!==el.getAttribute('data-was'); el.closest('td').classList.toggle('pdchg',changed); if(changed)c++;});
    f.querySelectorAll('input[name=use_name]').forEach(function(b){b.closest('td').classList.toggle('pdchg',b.checked); if(b.checked)c++;});
    n.textContent=c?('שינויים שלא נשמרו: '+c):'';
  }
  f.addEventListener('input',count); f.addEventListener('change',count);
})();
</script>
<style>.pdbar{display:flex;gap:12px;align-items:center;margin:10px 0}.pdt tr.pdflag{background:#FFF8E6}
.pdt td.pdchg{background:#E8F5E9}.usename{display:flex;gap:6px;align-items:center;margin-top:4px;font-size:0.9375rem;color:#1A56B8;cursor:pointer}
.pdt input[type=date]{min-height:40px}</style>
""", s=s, items=items, shown=shown, only=only, kinds=PROTOCOL_KINDS, norm_kind=norm_kind)


@app.route("/sites/<int:site_id>/split-repair/date/<int:meeting_id>", methods=["POST"])
def split_repair_date(site_id, meeting_id):
    """Set the date of one protocol whose stored date disagrees with its file name, and mark the date as
    checked, so the protocol leaves the repair list. Tasks are not changed."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    m = db().execute("SELECT * FROM meetings WHERE id=? AND site_id=?", (meeting_id, site_id)).fetchone() or abort(404)
    answer = request.form.get("answer")
    named = date_from_filename(m["source_name"])
    if answer == "yes" and named:
        day = _date_problem(named, m["meeting_date"])[1]  # the date proposed on the screen, worked out again
    elif answer == "no" and m["meeting_date"]:
        day = m["meeting_date"]
    elif answer == "other":
        day = parse_date(_normalize_day((request.form.get("date_other") or "").strip()) or "")
    else:
        day = None
    if not day:
        abort(400)
    db().execute("UPDATE meetings SET meeting_date=?, date_confirmed=1 WHERE id=?", (day, meeting_id))
    _log_intake(site_id, "תיקון תאריך פרוטוקול",
                f"{m['source_name']}: {_ddmmyy(m['meeting_date'])} ← {_ddmmyy(day)}" if m["meeting_date"] != day
                else f"{m['source_name']}: התאריך {_ddmmyy(day)} אושר כנכון", meeting_id)
    db().commit()
    flash(f"#{meeting_id}: נשמר התאריך {_ddmmyy(day)}")
    return redirect(url_for("site_split_repair", site_id=site_id))


@app.route("/sites/<int:site_id>/task-hygiene/reject", methods=["POST"])
def task_hygiene_reject(site_id):
    """Mark a proposed group as not to be merged. It will not be proposed again. Nothing else changes."""
    ids = sorted({m for m in request.form.getlist("member", type=int) if m})
    if len(ids) < 2:
        abort(400)
    marks = ",".join("?" * len(ids))
    if len(db().execute(f"SELECT id FROM tasks WHERE site_id=? AND id IN ({marks})", (site_id, *ids)).fetchall()) != len(ids):
        abort(400)
    db().execute("INSERT OR IGNORE INTO task_group_rejects(group_key, created_at) VALUES (?,?)",
                 (",".join(str(i) for i in ids), dt.datetime.now().isoformat(timespec="minutes")))
    db().commit()
    return redirect(url_for("task_hygiene_view", site_id=site_id))


@app.route("/sites/<int:site_id>/task-hygiene/merge", methods=["POST"])
def task_hygiene_merge(site_id):
    """Merge one approved group into its first task. The other tasks keep their record: their
    protocol history moves to the first task, they are set to בוטלה with merged_into, and every
    step is logged."""
    head = request.form.get("task_id", type=int)
    members = [m for m in request.form.getlist("member", type=int) if m and m != head]
    if not head or not members:
        abort(400)
    ids = [head] + members
    marks = ",".join("?" * len(ids))
    found = db().execute(f"SELECT id FROM tasks WHERE site_id=? AND id IN ({marks})", (site_id, *ids)).fetchall()
    if len(found) != len(ids):
        abort(400)
    for m in members:
        db().execute("UPDATE task_occurrences SET task_id=? WHERE task_id=?", (head, m))
        move_task_records(head, m)
        db().execute("UPDATE tasks SET parent_task_id=? WHERE parent_task_id=? AND id != ?", (head, m, head))
        db().execute("UPDATE tasks SET status='בוטלה', merged_into=? WHERE id=?", (head, m))
        log_task_status(m, "בוטלה", f"אוחדה לתוך משימה {head}")
    log_task_status(head, "נשארה לאחר איחוד", f"אוחדו אליה משימות: {', '.join(str(m) for m in members)}")
    db().commit()
    return redirect(url_for("task_hygiene_view", site_id=site_id))


@app.route("/sites/<int:site_id>/task-hygiene/keywords", methods=["POST"])
def task_hygiene_keywords(site_id):
    """Save the keyword tags chosen for one proposed group (keyed by the group's first task).
    Writes only to task_keywords; no task is changed."""
    task_id = request.form.get("task_id", type=int)
    if not task_id or not db().execute("SELECT 1 FROM tasks WHERE id=? AND site_id=?", (task_id, site_id)).fetchone():
        abort(400)
    chosen = [k.strip() for k in request.form.getlist("kw") if k.strip()]
    extra = (request.form.get("extra") or "").strip()
    if extra:
        chosen.append(extra)
    db().execute("DELETE FROM task_keywords WHERE task_id=?", (task_id,))
    for k in dict.fromkeys(chosen):
        db().execute("INSERT INTO task_keywords(task_id, keyword) VALUES (?,?)", (task_id, k))
    db().commit()
    return redirect(url_for("task_hygiene_view", site_id=site_id))


@app.route("/sites/<int:site_id>/decisions", methods=["GET", "POST"])
def decisions_view(site_id):
    if request.method == "POST":
        topic = (request.form.get("topic") or "").strip()
        text = (request.form.get("text") or "").strip()
        if topic and text:
            db().execute(
                "INSERT INTO decisions(site_id, topic, text, decided_on, source, created) VALUES (?,?,?,?,?,?)",
                (site_id, topic, text, (request.form.get("decided_on") or "").strip(),
                 "ידני", dt.datetime.now().isoformat(timespec="minutes")))
            db().commit()
        return redirect(url_for("decisions_view", site_id=site_id))
    rows = db().execute("SELECT * FROM decisions WHERE site_id=? ORDER BY topic, id", (site_id,)).fetchall()
    return page("החלטות לפי נושא", SECTION_NAV + """
<table><tr><th>נושא</th><th>החלטה</th><th>תאריך</th><th>מקור</th></tr>
{% for r in rows %}<tr><td>{{ r['topic'] }}</td><td>{{ r['text'] }}</td><td>{{ r['decided_on'] }}</td><td>{{ r['source'] }}</td></tr>
{% else %}<tr><td colspan="4">אין החלטות עדיין</td></tr>{% endfor %}</table>
<h2>החלטה חדשה</h2>
<form method="post"><input name="topic" placeholder="נושא (למשל חשמל)" required>
<input name="text" placeholder="ההחלטה" required size="60">
<input name="decided_on" placeholder="תאריך (dd.mm.yy)"><button>שמור</button></form>""",
        rows=rows, site_id=site_id)


@app.route("/sites/<int:site_id>/supervision", methods=["GET", "POST"])
def supervision_view(site_id):
    if request.method == "POST":
        f = request.files.get("file")
        report_date = (request.form.get("report_date") or "").strip()
        if f and report_date:
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                f.save(tmp.name)
            try:
                for it in extract_supervision_items(tmp.name):
                    db().execute(
                        """INSERT OR REPLACE INTO supervision_items(site_id, report_date, item_no, text, photo)
                           VALUES (?,?,?,?,?)""",
                        (site_id, report_date, it["item_no"], it["text"], it["photo"]))
            finally:
                os.unlink(tmp.name)
            db().commit()
        return redirect(url_for("supervision_view", site_id=site_id))
    rows = db().execute(
        "SELECT * FROM supervision_items WHERE site_id=? ORDER BY report_date, CAST(item_no AS INTEGER)",
        (site_id,)).fetchall()
    return page("דוחות פיקוח", SECTION_NAV + """
<table><tr><th>תאריך דוח</th><th>פריט</th><th>תיאור</th><th>תמונה</th></tr>
{% for r in rows %}<tr><td>{{ r['report_date'] }}</td><td>{{ r['item_no'] }}</td>
<td>{{ r['text'] }}</td><td>{{ r['photo'] }}</td></tr>
{% else %}<tr><td colspan="4">אין דוחות עדיין</td></tr>{% endfor %}</table>
<h2>העלאת דוח פיקוח</h2>
<form method="post" enctype="multipart/form-data">
<input type="file" name="file" accept="application/pdf" required>
<input name="report_date" placeholder="תאריך הדוח (dd.mm.yy)" required>
<button>העלה</button></form>""",
        rows=rows, site_id=site_id)


PLAN_DISCIPLINES = ["אגרונום", "איטום", "איתור תשתיות", "אינסטלציה", "אל הרס", "אלומיניום", "אסבסט",
                    "אקוסטיקה", "אקספונט", "אשפה", "אדריכל", "בטיחות", "בים", "בניה ירוקה", "הדמיות",
                    "הידרולוג", "הסדרי תנועה", "יועץ בריכות", "יועץ קרינה", "תנועה", "יזם", "כתב כמויות",
                    "מודד", "מכון התעודה", "מכון העתקות", "מיגון", "מיזוג", "מלונאות", "מסד", "מעליות",
                    "נגישות", "עטלפים", "פיקוח", "פיתוח", "קונסטרוקטור", "קרקע", "ציורי קיר", "תאום מערכות",
                    "תאורה", "תרמי", "חשמל", "אחר"]
PLAN_STAGES = ["לא מוגדר", "פנימי", "לעיון", "להתייחסות יועצים", "למכרז", "לביצוע"]
EXECUTION_STAGE = "לביצוע"


def plan_file_name(site_name, discipline, title, version, original):
    """File name in Drive: site_discipline_plan_version.ext, with characters Drive or Windows dislike removed."""
    ext = os.path.splitext(original or "")[1].lower()
    parts = [(p or "").strip() for p in (site_name, discipline, title, version)]
    base = "_".join(re.sub(r'[\\/:*?"<>|\s]+', "_", p) for p in parts if p)
    return (base or "plan") + ext


def plan_history(rows):
    """Plans grouped by discipline and title. Each group lists its uploads oldest first, the days
    since the previous upload, the current (latest) upload and the average gap between uploads."""
    groups = {}
    for r in rows:
        groups.setdefault((r["discipline"] or "", r["title"]), []).append(r)
    out = []
    for (discipline, title), items in groups.items():
        ordered = sorted(items, key=lambda r: (r["uploaded_at"] or "", r["id"]))
        versions, prev_at, gaps = [], None, []
        for r in ordered:
            gap = None
            try:
                at = dt.datetime.fromisoformat(r["uploaded_at"]) if r["uploaded_at"] else None
                if at and prev_at:
                    gap = (at - prev_at).days
                    gaps.append(gap)
                prev_at = at or prev_at
            except ValueError:
                pass
            versions.append({"row": r, "gap": gap})
        execution = [r for r in ordered if (r["stage"] or "") == EXECUTION_STAGE]
        out.append({"discipline": discipline, "title": title, "versions": versions,
                    "current": ordered[-1], "execution": execution[-1] if execution else None,
                    "avg_gap": round(sum(gaps) / len(gaps)) if gaps else None})
    return sorted(out, key=lambda g: (g["discipline"], g["title"]))


@app.route("/sites/<int:site_id>/plans", methods=["GET", "POST"])
def plans_view(site_id):
    site = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.files.get("file")
        title = (request.form.get("title") or "").strip()
        discipline = (request.form.get("discipline") or "").strip() or "אחר"
        stage = (request.form.get("stage") or "").strip()
        if stage not in PLAN_STAGES:
            stage = "לא מוגדר"
        version = (request.form.get("version") or "").strip()
        if f and title:
            uploaded_at = dt.datetime.now().isoformat(timespec="minutes")
            me = current_contact()
            who = (f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]) if me else ""
            name = plan_file_name(site["name"], discipline, title, version, f.filename)
            if drive_storage.is_configured():
                try:
                    stored = drive_storage.upload_plan_file(f.read(), name, f.mimetype, site["name"], discipline)
                except Exception as exc:  # the file is not stored locally when Drive fails
                    flash(f"ההעלאה ל-Drive נכשלה: {exc}")
                    return redirect(url_for("plans_view", site_id=site_id))
                db().execute(
                    """INSERT INTO plans(site_id, title, version, file_path, original_name, uploaded_at,
                           discipline, drive_file_id, drive_url, uploaded_by, stage)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (site_id, title, version, "", name, uploaded_at, discipline,
                     stored["file_id"], stored["url"], who, stage))
                flash("התוכנית הועלתה ל-Drive.")
            else:
                os.makedirs(os.path.join(UPLOAD_DIR, str(site_id)), exist_ok=True)
                ext = os.path.splitext(f.filename or "")[1].lower()
                stored_path = os.path.join(str(site_id), f"{uuid.uuid4().hex}{ext}")
                f.save(os.path.join(UPLOAD_DIR, stored_path))
                db().execute(
                    """INSERT INTO plans(site_id, title, version, file_path, original_name, uploaded_at,
                           discipline, uploaded_by, stage)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (site_id, title, version, stored_path, f.filename, uploaded_at, discipline, who, stage))
                flash("התוכנית נשמרה (Drive לא מוגדר עדיין).")
            db().commit()
        return redirect(url_for("plans_view", site_id=site_id))
    rows = db().execute("SELECT * FROM plans WHERE site_id=? ORDER BY uploaded_at DESC, id DESC", (site_id,)).fetchall()
    return page("תוכניות וגרסאות - " + site["name"], """
<p class="note">סה"כ {{ groups|length }} תוכניות · {{ rows|length }} העלאות</p>
{% for g in groups %}
<h3>{{ g['discipline'] or 'ללא תחום' }} · {{ g['title'] }}</h3>
<p class="note">{{ g['versions']|length }} העלאות · נוכחית: {{ g['current']['version'] or '—' }} ({{ g['current']['uploaded_at'] or '' }}){% if g['execution'] %} · לביצוע: מהדורה {{ g['execution']['version'] or '—' }} ({{ g['execution']['uploaded_at'] or '' }}){% else %} · אין מהדורה לביצוע{% endif %}{% if g['avg_gap'] is not none %} · ממוצע {{ g['avg_gap'] }} ימים בין העלאות{% endif %}</p>
<table class="cards"><tr><th>מהדורה</th><th>שלב</th><th>הועלה</th><th>מי</th><th>ימים מהקודמת</th><th>קובץ</th></tr>
{% for v in g['versions'] %}<tr><td data-label="מהדורה">{{ v['row']['version'] or '' }}</td><td data-label="שלב">{{ v['row']['stage'] or '' }}</td><td data-label="הועלה">{{ v['row']['uploaded_at'] or '' }}</td><td data-label="מי">{{ v['row']['uploaded_by'] or '' }}</td><td data-label="ימים מהקודמת">{{ v['gap'] if v['gap'] is not none else '' }}</td><td data-label="קובץ">{% if v['row']['drive_url'] %}<a href="{{ v['row']['drive_url'] }}" target="_blank" rel="noopener">פתיחה בדרייב</a>{% else %}<a href="{{ url_for('plan_file', plan_id=v['row']['id']) }}">הורדה</a>{% endif %}</td></tr>
{% endfor %}</table>
{% else %}<p class="note">עדיין לא הועלו תוכניות.</p>{% endfor %}
<h3>תוכנית חדשה</h3>
<form method="post" enctype="multipart/form-data">
<p><select name="discipline">{% for d in disciplines %}<option>{{ d }}</option>{% endfor %}</select>
<select name="stage">{% for s_name in stages %}<option{% if s_name == 'לא מוגדר' %} selected{% endif %}>{{ s_name }}</option>{% endfor %}</select>
<input name="title" placeholder="שם התוכנית (למשל חתך א-א)" required size="30">
<input name="version" placeholder="מהדורה" size="8"></p>
<p><input type="file" name="file" accept=".pdf,.dwg,.dxf,.xlsx,.xls,.docx" required> <button>העלאה</button></p></form>
<p class="note">{{ storage_note }}</p>""",
        rows=rows, groups=plan_history(rows), s=site, url_for=url_for, disciplines=PLAN_DISCIPLINES,
        stages=PLAN_STAGES,
        storage_note=("הקבצים נשמרים בתיקיית Drive של האתר והתחום." if drive_storage.is_configured()
                      else "Drive לא מוגדר עדיין: הקבצים נשמרים באתר בלבד."))


@app.route("/plans/<int:plan_id>/file")
def plan_file(plan_id):
    r = db().execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if r is None:
        abort(404)
    if r["drive_url"]:
        return redirect(r["drive_url"])
    return send_from_directory(UPLOAD_DIR, r["file_path"], as_attachment=True,
                               download_name=r["original_name"] or "plan")


# ---------- access: login and roles per site ----------
# Roles on a site (memberships.site_role) and what each may read or change.
# Assumption to confirm with the owner: owners do not see supervision reports.
ROLE_READ = {
    "מפקח": {"tasks", "decisions", "supervision", "plans", "protocols", "progress"},
    "יזם": {"tasks", "decisions", "supervision", "plans", "progress"},
    "נציגות": {"tasks", "decisions", "supervision", "plans", "progress"},
    "בעלי דירות": {"tasks", "decisions", "plans", "progress"},
    "יועצים": {"tasks", "decisions", "plans", "progress"},
    "קבלן": {"tasks", "decisions", "plans", "progress"},
    PM_DEV: {"tasks", "decisions", "supervision", "plans", "protocols", "progress"},
    PM_CON: {"tasks", "decisions", "plans", "progress"},
    FOREMAN: {"tasks", "decisions", "plans", "progress"},
}
DEFAULT_READ_SECTIONS = {"tasks"}
ROLE_WRITE = {
    "מפקח": {"tasks", "decisions", "supervision", "plans", "protocols", "progress"},
}

# endpoint -> section it belongs to; endpoints not listed are administrator-only
SECTION_OF = {
    "dedupe_hub": "tasks",
    "site_view": "tasks", "site_manage": "tasks", "site_updates": "tasks", "site_live": "tasks", "task_status": "tasks", "task_attach": "tasks", "task_attachment_file": "tasks", "task_attachment_caption": "tasks", "assignments": "tasks", "confirm_assignee": "tasks",
    "set_responsible": "tasks", "add_responsible": "tasks", "toggle_cc": "tasks", "site_contacts": "tasks", "cc_report": "tasks",
    "site_warnings": "tasks", "site_audit": "tasks", "task_closure": "tasks", "closure_bulk": "tasks",
    "task_comment_add": "tasks", "task_doc_add": "tasks", "site_send_links": "tasks", "site_protocol_search": "protocols", "site_protocols": "protocols", "intake_enqueue": "protocols", "intake_status": "protocols", "intake_retry": "protocols", "intake_remove": "protocols", "site_protocols_publish": "protocols", "meeting_update": "protocols", "meeting_delete": "protocols", "site_drafts_delete": "protocols", "site_equivalences": "protocols", "equivalence_add": "protocols", "equivalence_decide": "protocols", "progress_board": "protocols", "topic_threads_view": "tasks", "mail_review_ingest": "protocols", "mail_review_dismiss": "protocols", "site_held_dismiss": "protocols", "site_held_retry_dates": "protocols", "protocol_image": "protocols", "site_images": "protocols", "assignments_rematch": "tasks", "contact_card": "tasks", "task_triage": "tasks", "site_heading_rows": "tasks", "inbox_queue_action": "tasks", "inbox_queue_complete": "tasks", "site_inbox": "tasks", "inbox_accept": "tasks",
    "site_search": "tasks", "task_print_flag": "tasks", "site_print": "tasks", "site_print_clear": "tasks", "site_tasks_pdf": "tasks", "topic_summaries_view": "tasks", "topic_summary_pdf": "tasks", "recipient_file": "tasks", "supervisor_board": "tasks", "next_meeting_view": "tasks", "site_payments": "tasks", "plan_vs_paid_page": "tasks", "building_map_page": "tasks", "recipient_file_pdf": "tasks", "topic_summary_view": "tasks",
    "task_edit": "tasks", "task_cancel": "tasks", "task_defer": "tasks", "task_kind": "tasks", "task_dash_flag": "tasks", "task_release": "tasks", "task_desk": "tasks",
    "assign_task": "tasks", "task_target": "tasks", "task_subitems_link": "tasks", "site_duplicates": "tasks", "repeat_duplicates": "tasks", "site_schedule": "tasks", "continuity_view": "tasks", "site_split_repair": "tasks", "split_repair_date": "tasks", "protocol_dates": "protocols", "topic_model_view": "tasks",
    "decisions_view": "decisions",
    "supervision_view": "supervision",
    "plans_view": "plans", "plan_file": "plans",
    "meeting_upload": "protocols", "meeting_review": "protocols", "meeting_original": "protocols", "meeting_view": "protocols", "meetings_index": "protocols",
    "yellow_view": "protocols", "protocol_desk": "protocols", "catch_up_check": "protocols", "catch_up": "protocols", "review_columns": "protocols", "contact_quick_add": "tasks", "missing_people_view": "tasks", "audit_log_view": "tasks", "meeting_row_release": "protocols", "meeting_row_delete": "protocols",
    "progress_view": "progress", "progress_save": "progress",
}
# task_link_view is open to anyone holding a valid link; it shows and changes only that one task
PUBLIC_ENDPOINTS = {"login", "logout", "static", "task_link_view", "admin_site_delete_approve", "guest_enter", "mail_poll",
                    "tasks_auto_merge_all"}  # both scheduled runs are protected by their own token
# contact import and editing: administrator and supervisors (deleting field values: administrator only)
MANAGER_ENDPOINTS = {"contacts_import", "contacts_import_preview", "contacts_import_confirm", "contact_edit",
                     "contact_role_add", "contact_role_remove", "contact_delete", "site_contact_detach"}
CONTACT_EDIT_FIELDS = [("first_name", "שם פרטי"), ("last_name", "שם משפחה"), ("org", "ארגון"),
                       ("role", "תפקיד"), ("phone", "טלפון"), ("mobile", "נייד"),
                       ("email", 'דוא"ל'), ("address", "כתובת")]


def is_manager(contact):
    """Administrator, or anyone who is a supervisor (מפקח) on some site."""
    if contact is None:
        return False
    if contact["is_admin"]:
        return True
    marks = ",".join("?" * len(SITE_LEAD_ROLES))
    return db().execute(f"SELECT 1 FROM memberships WHERE contact_id=? AND COALESCE(no_access,0)=0 AND site_role IN ({marks})",
                        (contact["id"], *SITE_LEAD_ROLES)).fetchone() is not None


# A sign-in lasts while it is used: after SESSION_IDLE_HOURS without a request, or SESSION_MAX_HOURS after
# signing in, the server ends it, even if the browser kept its cookie (a browser that restores its tabs).
SESSION_IDLE_HOURS = float(os.environ.get("SESSION_IDLE_HOURS", "8"))
SESSION_MAX_HOURS = float(os.environ.get("SESSION_MAX_HOURS", "24"))
app.config["PERMANENT_SESSION_LIFETIME"] = dt.timedelta(hours=SESSION_MAX_HOURS)


def start_session(contact_id):
    """A fresh sign-in: nothing of the previous one is kept (no last site), so it starts from the site choice."""
    session.clear()
    # The cookie outlives closing the browser (phones close it often); the server still ends the
    # sign-in after SESSION_IDLE_HOURS unused or SESSION_MAX_HOURS in all.
    session.permanent = True
    now = dt.datetime.now().timestamp()
    session["cid"] = contact_id
    session["since"] = session["seen"] = now


def _session_expired():
    """True when the signed-in session has run out. Marks the session as used (at most once a minute)."""
    if "cid" not in session:
        return False
    now = dt.datetime.now().timestamp()
    since, seen = session.get("since"), session.get("seen")
    if since is None:  # signed in before this rule: it carries the earlier sign-in's site, so it ends once
        return True
    if now - since > SESSION_MAX_HOURS * 3600 or (seen and now - seen > SESSION_IDLE_HOURS * 3600):
        return True
    if not seen or now - seen > 60:
        session["seen"] = now
    return False


def current_contact():
    if "cid" not in session:
        return None
    if "_me" not in g:
        g._me = db().execute("SELECT * FROM contacts WHERE id=?", (session["cid"],)).fetchone()
        if g._me is not None and g._me["is_guest"]:
            if not g._me["expires_at"] or g._me["expires_at"] < dt.datetime.now().isoformat(timespec="minutes"):
                session.pop("cid", None)  # the guest window has closed
                g._me = None
    return g._me


def roles_on_site(contact, site_id):
    """The person's roles on this site, as far as signing in goes: a membership marked no_access gives none."""
    rows = db().execute("SELECT site_role FROM memberships WHERE site_id=? AND contact_id=? AND COALESCE(no_access,0)=0",
                        (site_id, contact["id"])).fetchall()
    return {r["site_role"] for r in rows}


def _roles_cached(contact, site_id):
    """roles_on_site, read once per request: a page's links are all checked against the same roles."""
    cache = g.setdefault("_roles", {})
    key = (contact["id"], site_id)
    if key not in cache:
        cache[key] = roles_on_site(contact, site_id)
    return cache[key]


def _confirmed_cached(contact, task_id):
    """is_confirmed_assignee for many links on one page: the person's confirmed tasks are read once."""
    if task_id is None:
        return False
    cache = g.setdefault("_confirmed", {})
    if contact["id"] not in cache:
        cache[contact["id"]] = {r[0] for r in db().execute(
            "SELECT task_id FROM task_assignments WHERE contact_id=? AND confirmed=1", (contact["id"],))}
    return task_id in cache[contact["id"]]


EMAIL_ROLES = {"מפקח", "יזם", "נציגות", "מנהל פרויקט (יזם)"}


def can_see_phones(site_id):
    """Phone numbers are shown only to administrators and to this site's supervisor; contractors,
    other participants and guests see name and role only."""
    me = current_contact()
    return me is not None and is_supervisor(me, site_id)


def can_see_emails(site_id):
    """Participants' email addresses are shown only to administrators and to the supervisor,
    the developer and the committee on this site."""
    me = current_contact()
    if me is None:
        return False
    return bool(me["is_admin"]) or bool(roles_on_site(me, site_id) & EMAIL_ROLES)


LINK_DAYS = 14
LINK_STATUSES_EXCLUDED = ("בוצע", "לידיעה", "בוטלה")  # 'בוצע' is a closure request, see below


def make_task_link(task_id, contact_id):
    """A personal link to one task for one contact. Only the hash is stored."""
    token = secrets.token_urlsafe(24)
    now = dt.datetime.now()
    db().execute("INSERT INTO task_links(token_hash, task_id, contact_id, created_at, expires_at) VALUES (?,?,?,?,?)",
                 (hashlib.sha256(token.encode()).hexdigest(), task_id, contact_id,
                  now.isoformat(timespec="minutes"), (now + dt.timedelta(days=LINK_DAYS)).isoformat(timespec="minutes")))
    return token


def is_confirmed_assignee(contact, task_id):
    if task_id is None:
        return False
    return db().execute("SELECT 1 FROM task_assignments WHERE task_id=? AND contact_id=? AND confirmed=1",
                        (task_id, contact["id"])).fetchone() is not None


def my_sites(contact):
    """The sites this person works on, with their roles there and whether they manage the site.
    An administrator works on every site."""
    out = []
    for s in db().execute("SELECT id, name FROM sites ORDER BY id").fetchall():
        roles = sorted(r for r in roles_on_site(contact, s["id"]) if r)
        if not roles and not contact["is_admin"]:
            continue
        out.append({"id": s["id"], "name": s["name"], "roles": roles or ["מנהל אפליקציה"],
                    "manage": is_task_manager(contact, s["id"])})
    return out


def remember_site(contact, site_id):
    """The site this person is working on now: kept in the session and on the contact, so the next
    sign-in opens it."""
    session["last_site_id"] = site_id
    if contact["last_site_id"] != site_id:
        db().execute("UPDATE contacts SET last_site_id=? WHERE id=?", (site_id, contact["id"]))
        db().commit()


def is_task_manager(contact, site_id):
    """May change tasks on this site: an administrator, or anyone whose site role is allowed to
    edit the tasks section (the per-site permission rules, which default to the supervisor)."""
    if contact["is_admin"]:
        return True
    return any("tasks" in role_sections(role, write=True, site_id=site_id)
               for role in roles_on_site(contact, site_id))


def is_supervisor(contact, site_id):
    """Supervisor of this site, or an administrator. Used for actions reserved to the supervisor."""
    return bool(contact["is_admin"]) or bool(set(SITE_LEAD_ROLES) & roles_on_site(contact, site_id))


def _sites_of_contact(contact_id):
    return {r[0] for r in db().execute("SELECT site_id FROM memberships WHERE contact_id=?", (contact_id,)).fetchall()}


def _supervised_sites(contact):
    marks = ",".join("?" * len(SITE_LEAD_ROLES))
    return {r[0] for r in db().execute(f"SELECT site_id FROM memberships WHERE contact_id=? AND COALESCE(no_access,0)=0 AND site_role IN ({marks})",
                                       (contact["id"], *SITE_LEAD_ROLES)).fetchall()}


def can_manage_contact(contact, contact_id):
    """Administrator: any contact. A supervisor: only a contact whose site memberships are all on sites this
    supervisor supervises. A person who belongs to another site is changed by the administrator only."""
    if contact["is_admin"]:
        return True
    target = db().execute("SELECT is_admin FROM contacts WHERE id=?", (contact_id,)).fetchone()
    if target is not None and target["is_admin"]:
        return False  # an administrator's details (and login email) are changed by an administrator only
    sites = _sites_of_contact(contact_id)
    return bool(sites) and sites <= _supervised_sites(contact)


def can_add_role(contact, contact_id, site_id):
    """Adding a site role: the supervisor of that site, and only for a person already within the supervisor's
    own sites, or a person with no site yet."""
    if contact["is_admin"]:
        return True
    if site_id not in _supervised_sites(contact):
        return False
    sites = _sites_of_contact(contact_id)
    return not sites or sites <= _supervised_sites(contact)


def task_status_names(kind=None):
    if kind:
        rows = db().execute("SELECT name FROM task_status_options WHERE kind=? ORDER BY sort", (kind,)).fetchall()
    else:
        rows = db().execute("SELECT name FROM task_status_options ORDER BY sort").fetchall()
    return [r[0] for r in rows]


def suggest_severity(text):
    """Suggested severity from the text only; the supervisor can change it."""
    t = text or ""
    if re.search(r"קריטי|מיידי|בטיחות", t):
        return "קריטי"
    if re.search(r"דחוף|גבוה", t):
        return "גבוה"
    return "בינוני"


def suggest_item_type(text):
    t = text or ""
    if "חזית" in t:
        return "נושא חזית"
    if re.search(r"חני(?:ית|ה)", t):
        return "חניית יועץ"
    if re.search(r"אי[- ]?דיוק|סתירה|אי התאמה", t):
        return "אי-דיוק"
    if "מפרט" in t:
        return "בקשה למפרט"
    if re.search(r"ליקוי|פגם|תיקון", t):
        return "ליקוי ביצוע"
    return "הערה"


def task_repeat_count(task_id):
    """How many different protocols mention this task."""
    return db().execute("SELECT COUNT(DISTINCT meeting_id) FROM task_targets WHERE task_id=?",
                        (task_id,)).fetchone()[0]


def short(text, n=90):
    s = text or ""
    return s if len(s) <= n else s[:n] + "…"


def aged_over_30(task):
    """Open for more than 30 days, by the recorded opening date."""
    try:
        return bool(task["created_at"]) and (dt.date.today() - dt.date.fromisoformat(task["created_at"])).days > 30
    except ValueError:
        return False


def site_open_closed(site_id):
    """Only how many tasks are open and closed: one count query, for pages that list every site."""
    open_names, closed_names = set(task_status_names("open")), set(task_status_names("closed"))
    out = {"open": 0, "closed": 0}
    for status, n in db().execute("SELECT status, COUNT(*) FROM tasks WHERE site_id=? AND merged_into IS NULL GROUP BY status",
                                  (site_id,)):
        if status in open_names:
            out["open"] += n
        elif status in closed_names:
            out["closed"] += n
    return out


def site_kpis(site_id):
    open_names = task_status_names("open")
    closed_names = task_status_names("closed")
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    today = dt.date.today()
    open_t = [t for t in tasks if t["status"] in open_names]

    def aged(t):
        try:
            return bool(t["created_at"]) and (today - dt.date.fromisoformat(t["created_at"])).days > 30
        except ValueError:
            return False
    reps = {t["id"]: task_repeat_count(t["id"]) for t in open_t}
    return {
        "open": len(open_t),
        "repeats_open": sum(1 for t in open_t if reps[t["id"]] >= 2),
        "critical_open": sum(1 for t in open_t if t["severity"] == "קריטי"),
        "awaiting_spec": sum(1 for t in open_t if t["status"] == "ממתין למפרט"),
        "awaiting_approval": sum(1 for t in open_t if t["status"] == "ממתינה לאישור"),
        "aged_over_30": sum(1 for t in open_t if aged(t)),
        "closed": sum(1 for t in tasks if t["status"] in closed_names),
    }


def site_recommendations(site_id):
    """Action suggestions in the same order the review tool used."""
    open_names = task_status_names("open")
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()
    open_t = [t for t in tasks if t["status"] in open_names]
    reps = {t["id"]: task_repeat_count(t["id"]) for t in open_t}
    today = dt.date.today()

    def line(t):
        return short(t["text"])
    recs = []
    for t in sorted([t for t in open_t if reps[t["id"]] >= 2], key=lambda t: -reps[t["id"]])[:6]:
        recs.append(f'לסגור סופית את "{line(t)}" – הופיעה {reps[t["id"]]} פעמים')
    for t in [t for t in open_t if t["severity"] == "קריטי"][:5]:
        recs.append(f"טיפול דחוף בפריט קריטי: {line(t)}")
    for t in [t for t in open_t if t["status"] == "ממתין למפרט"][:5]:
        recs.append(f"להשלים מפרט: {line(t)}")
    for t in [t for t in open_t if t["status"] == "ממתינה לאישור"][:5]:
        recs.append(f"לקבל אישור: {line(t)}")
    aged = []
    for t in open_t:
        try:
            if t["created_at"] and (today - dt.date.fromisoformat(t["created_at"])).days > 30:
                aged.append(t)
        except ValueError:
            pass
    for t in aged[:5]:
        recs.append(f"לעדכן סטטוס או לסגור (פתוח מעל 30 יום): {line(t)}")
    return recs[:20]


def log_task_status(task_id, status, handled_by=""):
    """Record who changed a task's status and when. Outside a request (scheduled work) the
    change is recorded as made by the system."""
    me = current_contact() if has_request_context() else None
    who = (f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]) if me else "מערכת"
    db().execute(
        "INSERT INTO task_status_log(task_id, status, handled_by, changed_by, changed_at) VALUES (?,?,?,?,?)",
        (task_id, status, handled_by, who, dt.datetime.now().isoformat(timespec="minutes")))


# Screens for running the site (closures, assignments, audits, links): only those who may change tasks.
# Everyone else with tasks access keeps the views (site, tasks, contacts, reports) but not these.
MANAGER_PAGES = {"audit_log_view", "missing_people_view", "dedupe_hub", "site_warnings", "site_inbox", "site_audit", "assignments", "site_send_links", "site_duplicates",
                 "site_split_repair", "cc_report", "repeat_duplicates", "continuity_view",
                 "task_edit", "topic_threads_view", "progress_board", "site_equivalences", "yellow_view",
                 "protocol_dates", "topic_model_view", "supervisor_board", "site_payments", "plan_vs_paid_page", "building_map_page", "next_meeting_view"}


def _site_of_args(view_args):
    """The site a request is about: from its address, or from the task, plan, protocol or review it names."""
    args = view_args or {}
    if args.get("site_id") is not None:
        return args["site_id"]
    if "task_id" in args and has_request_context():
        # a page can link to hundreds of tasks: their sites are read once per request
        if "_task_sites" not in g:
            g._task_sites = dict(db().execute("SELECT id, site_id FROM tasks").fetchall())
        return g._task_sites.get(args["task_id"])
    for key, sql in (("task_id", "SELECT site_id FROM tasks WHERE id=?"), ("plan_id", "SELECT site_id FROM plans WHERE id=?"),
                     ("meeting_id", "SELECT site_id FROM meetings WHERE id=?"),
                     ("review_id", "SELECT site_id FROM mail_review WHERE id=?")):
        if key in args:
            row = db().execute(sql, (args[key],)).fetchone()
            return row["site_id"] if row else None
    return None


def _assigned_cached(contact, task_id):
    """The person is linked to this task as someone who handles it (confirmed or not)."""
    if task_id is None:
        return False
    cache = g.setdefault("_assigned", {})
    if contact["id"] not in cache:
        cache[contact["id"]] = {r[0] for r in db().execute(
            "SELECT task_id FROM task_assignments WHERE contact_id=?", (contact["id"],))}
    return task_id in cache[contact["id"]]


def access_decision(me, endpoint, view_args, method):
    """None when this person may use the endpoint, else 'login', 403 or 404. The gate (require_access),
    the management hub and the link filter all use this one rule."""
    if endpoint in PUBLIC_ENDPOINTS or endpoint is None:
        return None
    if me is None:
        return "login"
    if me["is_admin"] or endpoint in ("switch_site", "choose_site", "my_items", "desk", "change_password"):  # they check the person's own sites themselves
        return None
    if endpoint in MANAGER_ENDPOINTS:
        return None if is_manager(me) else 403
    task_id = (view_args or {}).get("task_id")
    if endpoint == "task_attachment_file" and _confirmed_cached(me, task_id):
        return None  # the handler checks the rule itself
    if endpoint == "task_comment_add" and _assigned_cached(me, task_id):
        return None  # a person may add a comment on their own task
    section = SECTION_OF.get(endpoint)
    if section is None:
        return 403  # administrator-only screen
    site_id = _site_of_args(view_args)
    if site_id is None:
        return 404
    write = method == "POST" or endpoint in MANAGER_PAGES
    if not any(section in role_sections(r, write, site_id) for r in _roles_cached(me, site_id)):
        return 403
    return None


@app.before_request
def require_access():
    if _session_expired():
        session.clear()
        if request.endpoint not in PUBLIC_ENDPOINTS and request.endpoint is not None:
            return redirect(url_for("login", expired=1))
    me = current_contact()
    if request.endpoint == "sites" and me is not None and not me["is_admin"]:
        # the list of all sites is the administrator's; anyone else goes home to their own site
        mine = my_sites(me)
        if desk_kind(me):
            return redirect(url_for("desk"))
        if len(mine) > 1:
            return redirect(url_for("choose_site"))
        if mine:
            return redirect(url_for("site_view", site_id=mine[0]["id"]))
    if me is not None and me["must_change_password"] and request.endpoint not in (
            "change_password", "logout", "login", "static") and request.endpoint not in PUBLIC_ENDPOINTS:
        return redirect(url_for("change_password"))  # signed in with a temporary password: choose one first
    decision = access_decision(me, request.endpoint, request.view_args, request.method)
    if decision == "login":
        return redirect(url_for("login"))
    if decision is not None:
        abort(decision)
    return _active_site_lock(me)


# The active site: the one this sign-in works on (session["last_site_id"]). Opening a page of another site asks
# first, and a change sent from an old tab of another site is not saved, so nothing goes to the wrong site.
SITE_LOCK_FREE = {"switch_site", "choose_site", "logout", "login", "static", "my_items", "desk", "change_password"}


def _app_page_site(url):
    """(True, its site or None) when url is a page of this application, else (False, None)."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit(url or "")
    except ValueError:
        return False, None
    if not url or (u.netloc and u.netloc != request.host):
        return False, None
    try:
        endpoint, args = app.url_map.bind(request.host).match(u.path, method="GET")
    except Exception:
        return False, None
    if endpoint in PUBLIC_ENDPOINTS:
        return False, None
    return True, _site_of_args(args)


def _active_site_lock(me):
    if me is None or request.endpoint is None or request.endpoint in PUBLIC_ENDPOINTS | SITE_LOCK_FREE:
        return None
    active = session.get("last_site_id")
    if active is None:
        return None  # no site opened yet in this sign-in: the first one becomes the active site
    site = _site_of_args(request.view_args)
    if site is None or site == active:
        return None
    from_app, ref_site = _app_page_site(request.referrer)
    if request.method in ("GET", "HEAD"):
        # only a page the browser opens is stopped; pictures, files and the page's own updates load as usual
        if request.headers.get("Sec-Fetch-Dest") != "document":
            return None
        if from_app and ref_site is None:
            return None  # chosen from a page of no site (general administration, the site choice)
        return redirect(url_for("switch_site", to=site, next=request.full_path.rstrip("?"), ask=1))
    # a change: refused only when it was sent from a page of a site that is no longer the active one (an old tab)
    if not from_app or ref_site is None or ref_site == active:
        return None
    names = dict(db().execute("SELECT id, name FROM sites WHERE id IN (?,?)", (site, active)).fetchall())
    msg = (f"השינוי לא נשמר: הדף שייך לאתר {names.get(site, '')}, אבל האתר הפעיל הוא {names.get(active, '')}. "
           f"רענן את הדף או עבור אתר.")
    if _wants_json():
        return jsonify(ok=False, message=msg, blocked=True), 409
    from urllib.parse import urlsplit
    u = urlsplit(request.referrer)
    back = u.path + ("?" + u.query if u.query else "")
    return redirect(url_for("switch_site", to=site, next=back, ask=1, blocked=1), 303)


_LINK = re.compile(r'<a\b[^>]*?\bhref="([^"#][^"]*)"[^>]*>.*?</a>', re.S | re.I)
_FORM = re.compile(r'<form\b([^>]*)>.*?</form>', re.S | re.I)
_ACTION = re.compile(r'\baction\s*=\s*["\']([^"\']*)["\']', re.I)
_METHOD = re.compile(r'\bmethod\s*=\s*["\']?(\w+)', re.I)


def _allowed_url(me, url, method, cache):
    """Whether a link or form on the page leads somewhere this person may go. Outside links: yes."""
    path = url.split("?", 1)[0].split("#", 1)[0]
    if not path.startswith("/") or path.startswith("//"):
        return True
    key = (path, method)
    if key not in cache:
        if "_adapter" not in cache:
            cache["_adapter"] = app.url_map.bind("localhost")
        try:
            endpoint, args = cache["_adapter"].match(path, method=method)
        except Exception:
            cache[key] = True  # not a page of this app (or another method): left as it is
        else:
            cache[key] = access_decision(me, endpoint, args, method) is None
    return cache[key]


@app.after_request
def _hide_what_cannot_be_used(resp):
    """Buttons, links and forms a person cannot use are left out of the page, so nobody is sent to a refusal.
    The server still checks every request; this only keeps the page honest."""
    if resp.status_code != 200 or resp.direct_passthrough or not (resp.content_type or "").startswith("text/html"):
        return resp
    me = current_contact() if "cid" in session else None
    if me is None or me["is_admin"]:
        return resp
    cache = {}
    html = resp.get_data(as_text=True)

    def form(m):
        attrs = m.group(1)
        action = _ACTION.search(attrs)
        method = _METHOD.search(attrs)
        method = "POST" if method and method.group(1).lower() == "post" else "GET"
        url = action.group(1) if action and action.group(1) else request.path
        return m.group(0) if _allowed_url(me, url, method, cache) else ""
    html = _FORM.sub(form, html)
    html = _LINK.sub(lambda m: m.group(0) if _allowed_url(me, m.group(1), "GET", cache) else "", html)
    resp.set_data(html)
    return resp


_FIELD = re.compile(r'<(input|select|textarea)\b([^>]*)>', re.I)
_NAME = re.compile(r'\bname\s*=\s*["\']([^"\']*)["\']', re.I)
_PLACEHOLDER = re.compile(r'\bplaceholder\s*=\s*(["\'])(.*?)\1', re.I | re.S)
_TYPE = re.compile(r'\btype\s*=\s*["\']?(\w+)', re.I)
FIELD_NAMES = {
    "status": "סטטוס", "by": "מי טיפל", "file": "קובץ", "caption": "כיתוב", "topic": "נושא", "text": "טקסט",
    "target_text": "יעד", "assignee_text": "לטיפול", "item": "סעיף", "ch": "בחירה", "kind": "סוג",
    "number": "מספר סעיף", "task": "משימה", "assignee": "לטיפול", "target": "יעד", "address": "כתובת",
    "site_id": "אתר", "first_name": "שם פרטי", "last_name": "שם משפחה", "org": "ארגון", "role": "תפקיד",
    "phone": "טלפון", "mobile": "נייד", "email": 'דוא"ל', "site_role": "תפקיד באתר", "sort": "מיון",
    "meeting_date": "תאריך הפגישה", "main": "משימה ראשית", "name": "שם", "digest_time": "שעת שליחה לסיכומים",
    "weekly_day": "יום לסיכום שבועי", "on": "תאריך", "ym": "חודש", "q": "חיפוש", "from": "מתאריך",
    "to": "עד תאריך", "land_date": "תאריך עלייה לקרקע", "delivery_date": "תאריך מסירה",
    "months_total": "חודשי ביצוע", "contract_ref": "מספר חוזה", "discipline": "תחום", "stage": "שלב",
    "levels": "קומות", "stages": "שלבים", "comment": "הערה", "date": "תאריך", "password": "סיסמה",
    "member": "משימה", "contact": "איש קשר", "level": "קומה", "note": "הערה", "keyword": "מילת מפתח",
}


def _label_fields(html):
    """Every form field gets a name a screen reader can say: its own hint, or the field's meaning.
    Fields that already have a label (around them, by aria-label or by title) are left as they are."""
    opens = [x.start() for x in re.finditer(r"<label\b", html, re.I)]
    closes = [x.start() for x in re.finditer(r"</label", html, re.I)]

    def inside_label(pos):
        i, j = bisect.bisect_left(opens, pos) - 1, bisect.bisect_left(closes, pos) - 1
        return i >= 0 and (j < 0 or opens[i] > closes[j])

    def one(m):
        tag, attrs = m.group(1), m.group(2)
        low = attrs.lower()
        if "aria-label" in low or "title=" in low or "aria-labelledby" in low:
            return m.group(0)
        kind = _TYPE.search(attrs)
        if kind and kind.group(1).lower() in ("hidden", "submit", "button", "image", "reset"):
            return m.group(0)
        if inside_label(m.start()):
            return m.group(0)
        hint = _PLACEHOLDER.search(attrs)
        name = _NAME.search(attrs)
        label = hint.group(2).strip() if hint and hint.group(2).strip() else \
            FIELD_NAMES.get(re.sub(r"(_\d+)+$", "", name.group(1)) if name else "")
        if not label:
            return m.group(0)
        safe = str(escape(html_lib.unescape(label)))  # the hint arrives escaped; escape it once for the new attribute
        end = "/>" if attrs.rstrip().endswith("/") else ">"
        body = attrs.rstrip()[:-1] if end == "/>" else attrs
        return f'<{tag}{body} aria-label="{safe}"{end}'
    return _FIELD.sub(one, html)


@app.after_request
def _accessible_fields(resp):
    if resp.status_code != 200 or resp.direct_passthrough or not (resp.content_type or "").startswith("text/html"):
        return resp
    resp.set_data(_label_fields(resp.get_data(as_text=True)))
    return resp


def _error_page(code, title, text):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, message=text), code
    return (f'<!doctype html><html lang="he" dir="rtl"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{title}</title>'
            f'<body style="font-family:Arial,sans-serif;padding:24px;max-width:640px;margin:auto">'
            f'<h1 style="color:#C62828">{title}</h1><p style="font-size:1.125rem">{text}</p>'
            f'<p><a href="javascript:history.back()">חזרה לדף הקודם</a> · <a href="/">לדף הבית</a></p></body></html>'), code


@app.errorhandler(403)
def _forbidden(_):
    return _error_page(403, "אין הרשאה", "הדף או הפעולה האלה אינם פתוחים לתפקיד שלך באתר.")


@app.errorhandler(404)
def _not_found(_):
    return _error_page(404, "הדף לא נמצא", "ייתכן שהקישור ישן או שהרשומה נמחקה.")


def note_first_login(row):
    """The first sign-in of a person invited from a contacts list: kept on the contact (shown in ניהול כללי) and
    in the audit log of each site they can open."""
    if row["first_login_at"]:
        return
    now = dt.datetime.now().isoformat(timespec="minutes")
    db().execute("UPDATE contacts SET first_login_at=? WHERE id=? AND first_login_at IS NULL", (now, row["id"]))
    name = f"{row['first_name'] or ''} {row['last_name'] or ''}".strip() or row["email"]
    for (site_id,) in db().execute("SELECT DISTINCT site_id FROM memberships WHERE contact_id=? AND COALESCE(no_access,0)=0",
                                   (row["id"],)).fetchall():
        audit(site_id, "כניסה ראשונה למערכת", f"{name} ({row['email']})")
    db().commit()


def first_logins(days=30):
    """(people invited who signed in for the first time in the last `days` days, newest first;
    people invited who have not signed in yet). Each with the sites they can open."""
    since = (dt.datetime.now() - dt.timedelta(days=days)).isoformat(timespec="minutes")
    fresh = (dt.datetime.now() - dt.timedelta(days=3)).isoformat(timespec="minutes")

    def with_sites(rows):
        out = []
        for r in rows:
            seen, _ = login_sites(r["id"])
            out.append({**dict(r), "sites": seen})
        return out
    came = db().execute("""SELECT id, first_name, last_name, email, first_login_at, COALESCE(must_change_password,0) AS pw_temp,
                                  first_login_at >= ? AS fresh
                           FROM contacts WHERE first_login_at >= ? AND COALESCE(is_guest,0)=0
                           ORDER BY first_login_at DESC""", (fresh, since)).fetchall()
    waiting = db().execute("""SELECT id, first_name, last_name, email FROM contacts
                              WHERE password_hash IS NOT NULL AND COALESCE(must_change_password,0)=1
                                AND first_login_at IS NULL AND COALESCE(is_admin,0)=0 AND COALESCE(is_guest,0)=0
                              ORDER BY first_name, last_name""").fetchall()
    return with_sites(came), with_sites(waiting)


@app.route("/login", methods=["GET", "POST"])
def login():
    error = ""
    if request.method == "POST":
        email = (request.form.get("email") or "").strip().lower()
        pw = request.form.get("password") or ""
        row = db().execute("SELECT * FROM contacts WHERE lower(email)=?", (email,)).fetchone()
        if row and row["password_hash"] and check_password_hash(row["password_hash"], pw):
            start_session(row["id"])
            if row["must_change_password"]:
                note_first_login(row)
                return redirect(url_for("change_password"))
            if row["is_admin"]:
                return redirect(url_for("sites"))
            if desk_kind(row):
                return redirect(url_for("desk"))
            mine = my_sites(row)
            # one site: straight in; more than one: the person picks the site to open
            if len(mine) == 1:
                return redirect(url_for("site_view", site_id=mine[0]["id"]))
            return redirect(url_for("choose_site"))
        error = "פרטי ההתחברות שגויים"
    return render_template_string(
        PAGE_CSS + """<h1>כניסה</h1>{% if expired %}<p class="note">הכניסה הקודמת הסתיימה. יש להיכנס שוב.</p>{% endif %}<p style="color:#C62828">{{ error }}</p>
<form method="post"><input name="email" placeholder="דוא״ל" required>
<input name="password" type="password" placeholder="סיסמה" required>
<button>כניסה</button></form>""", error=error, expired=request.args.get("expired") == "1")


@app.route("/choose-site")
def choose_site():
    """After sign-in, for someone who works on more than one site: every site of theirs, with the role
    they hold there and what is open, so they choose which one to open."""
    me = current_contact()
    mine = my_sites(me)
    if len(mine) == 1:
        return redirect(url_for("site_view", site_id=mine[0]["id"]))
    cards = []
    for x in mine:
        kp = site_open_closed(x["id"])
        cards.append({**x, "open": kp["open"], "closed": kp["closed"], "last": x["id"] == me["last_site_id"],
                      "awaiting": protocols_waiting(x["id"]) if can_approve_protocols(me, x["id"]) else 0})
    return page("בחירת אתר", """
{% if cards %}<p class="note">יש לך גישה ליותר מאתר אחד. בחר את האתר שברצונך לראות. אפשר לעבור אתר בכל רגע מהפס העליון.</p>
<p><a href="{{ url_for('my_items') }}">הפריטים שלי מכל האתרים ←</a></p>
<div class="sitepick">{% for c in cards %}<a href="{{ url_for('switch_site', to=c.id) }}"><b>{{ c.name }}</b>
<span>{{ c.roles|join(', ') }}{% if c.manage %} · ניהול{% endif %}</span>
{% if c.awaiting %}<span style="color:#C62828;font-weight:700">● {{ 'פרוטוקול חדש ממתין לאישור' if c.awaiting == 1 else c.awaiting ~ ' פרוטוקולים ממתינים לאישור' }}</span>{% endif %}
<small>{{ c.open }} משימות פתוחות · {{ c.closed }} בוצעו{% if c.last %} · האתר האחרון שבו עבדת{% endif %}</small></a>{% endfor %}</div>
{% else %}<p>עדיין לא שויכת לאף אתר. פנה למפקח האתר או למנהל המערכת.</p>{% endif %}
<style>.sitepick{display:grid;grid-template-columns:repeat(auto-fit,minmax(16.25rem,1fr));gap:14px;margin-top:12px}
.sitepick a{display:flex;flex-direction:column;gap:4px;padding:18px;background:#fff;border:1px solid var(--line);border-radius:12px;color:var(--ink);text-decoration:none;min-height:44px}
.sitepick a:hover{border-color:#9AA3AF}.sitepick b{font-size:1.25rem}.sitepick small{color:var(--gray)}</style>
""", cards=cards)


SITE_TAG_COLORS = ("#1565C0", "#6A1B9A", "#00695C", "#AD1457", "#4E342E", "#283593")
MY_BUCKETS = (("late", "באיחור", "#C62828"), ("week", "השבוע", "#B85C00"), ("later", "בהמשך", "#5B6B80"))


def my_items_of(me, today=None, managed=False):
    """The person's own open tasks on every site of theirs where they may see tasks, split into late, this week
    (target within 7 days, or set aside for later and come back) and later. Only their sites, only what is theirs."""
    today = today or dt.date.today().isoformat()
    week_end = (dt.date.fromisoformat(today) + dt.timedelta(days=7)).isoformat()
    out = {k: [] for k, _, _ in MY_BUCKETS}
    sites = [x for x in my_sites(me) if me["is_admin"] or any("tasks" in role_sections(r, site_id=x["id"]) for r in x["roles"])]
    all_sites = sites
    if managed:  # every open task of the sites this person manages (supervisor, developer's PM, administrator)
        sites = [x for x in sites if is_task_manager(me, x["id"])]
    for x in sites:
        color = SITE_TAG_COLORS[[y["id"] for y in all_sites].index(x["id"]) % len(SITE_TAG_COLORS)]
        stages = reached_stages(x["id"])
        kinds = task_work_kinds(x["id"])
        if managed:
            rows = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (x["id"],)).fetchall()
        else:
            rows = db().execute(
                """SELECT DISTINCT t.* FROM tasks t JOIN task_assignments a ON a.task_id = t.id
                   WHERE t.site_id=? AND a.contact_id=? AND (a.confirmed=1 OR a.is_responsible=1) AND t.merged_into IS NULL""",
                (x["id"], me["id"])).fetchall()
        live = [t for t in rows if t["status"] not in CLOSED_STATUSES + INFO_STATUSES]
        holders = ball_holders(x["id"], live) if managed else {}
        for t in rows:
            if t["status"] in CLOSED_STATUSES + INFO_STATUSES:
                continue
            sched = ""
            if t["status"] == DEFERRED_STATUS:
                back = deferred_due(t, today, stages)
                key, sched = ("week", "חזרה לטיפול") if back else ("later", f"לטיפול בהמשך: {defer_label(t['defer_until'], t['defer_stage'])}")
            elif priority_of(t, today) <= 1:
                key = "late"
                if t["target_date"]:
                    sched = f"באיחור {(dt.date.fromisoformat(today) - dt.date.fromisoformat(t['target_date'])).days} ימים"
                else:
                    sched = "מיידי"
            elif t["target_date"] and t["target_date"] <= week_end:
                key, sched = "week", f"יעד: {_ddmmyy_dot(t['target_date'])}"
            else:
                key, sched = "later", (f"יעד: {_ddmmyy_dot(t['target_date'])}" if t["target_date"] else (t["target_text"] or "בלי יעד"))
            out[key].append({"site": x["name"], "site_id": x["id"], "color": color, "text": t["text"] or "",
                             "id": t["id"], "kind": kinds.get(t["id"], "ביצוע"),
                             "who": holders[t["id"]]["key"] if t["id"] in holders else "",
                             "no": t["public_no"], "when": sched, "target": t["target_date"] or "9999",
                             "url": url_for("switch_site", to=x["id"], next=url_for("site_view", site_id=x["id"], f="all" if managed else "mine"))})
    for k in out:
        out[k].sort(key=lambda r: (r["target"], r["site"], r["no"] or ""))
    return [{"key": k, "label": lbl, "color": col, "rows": out[k]} for k, lbl, col in MY_BUCKETS], sites


@app.route("/my-items")
def my_items():
    """Option א: one list of the person's own items on all their sites, late, this week and later."""
    me = current_contact()
    manages = any(is_task_manager(me, x["id"]) for x in my_sites(me))
    scope = request.args.get("scope")
    if scope not in ("mine", "managed"):
        # someone who manages sites and holds nothing personally starts on everything open in their sites
        mine_any = any(b["rows"] for b in my_items_of(me)[0])
        scope = "managed" if manages and not mine_any else "mine"
    managed = manages and scope == "managed"
    buckets, sites = my_items_of(me, managed=managed)
    scopes = [{"label": "שלי", "on": not managed, "url": url_for("my_items", scope="mine")},
              {"label": "כל הפתוחות באתרים שאני מנהל", "on": managed, "url": url_for("my_items", scope="managed")}] if manages else []
    return page("הפריטים שלי מכל האתרים", """
{% if scopes %}<nav class="chips" aria-label="איזה פריטים">{% for c in scopes %}<a href="{{ c.url }}"{% if c.on %} class="on" aria-current="true"{% endif %}>{{ c.label }}</a>{% endfor %}</nav>{% endif %}
<p class="note">{% if managed %}כל המשימות הפתוחות באתרים שאתה מנהל{% else %}המשימות שבאחריותך או שויכו אליך, בכל האתרים שלך{% endif %}{% if sites|length > 1 %} ({{ sites|map(attribute='name')|join(', ') }}){% endif %}. לחיצה פותחת את האתר.</p>
{% for b in buckets %}<section class="mybox" aria-labelledby="my-{{ b.key }}"><h2 id="my-{{ b.key }}" style="background:{{ b.color }}">{{ b.label }} <span>{{ b.rows|length }}</span></h2>
{% for r in b.rows %}<a class="myrow" href="{{ r.url }}"><span class="mytop"><span class="sitetag" style="background:{{ r.color }}">{{ r.site }}</span>{% if r.who %}<span class="mywho">{{ r.who }}</span>{% endif %}<small>{{ r.when }}</small></span><span class="mytext">{{ r.text }}</span></a>
{% else %}<p class="note" style="padding:8px 14px;margin:0">{{ 'אין משימות פתוחות כאן.' if managed else 'אין כאן משימות שמשויכות אליך.' }}</p>{% endfor %}</section>{% endfor %}
<style>.mybox{background:#fff;border:1px solid var(--line);border-radius:12px;overflow:hidden;margin:0 0 14px}
.mybox h2{color:#fff;margin:0;padding:9px 14px;font-size:1.0625rem;display:flex}.mybox h2 span{margin-inline-start:auto;font-size:0.875rem;font-weight:400}
.myrow{display:flex;flex-direction:column;gap:3px;padding:9px 14px;border-top:1px solid #EEF1F5;color:var(--ink);text-decoration:none;min-height:44px}
.myrow:hover{background:var(--gray-light)}.mytop{display:flex;gap:8px;align-items:center}.mytop small{margin-inline-start:auto;color:#4A5260;font-size:0.8125rem}
.mywho{font-size:0.8125rem;color:#36404D}.sitetag{color:#fff;border-radius:999px;padding:2px 9px;font-size:0.8125rem;font-weight:600;white-space:nowrap}.mytext{font-size:1rem}</style>
""", buckets=buckets, sites=sites, scopes=scopes, managed=managed)


# ---------- שולחן העבודה: a home of their own for the contractor's people and for the consultants ----------
# Option א of "מבנה האתר לפי תפקיד" (16.12.2026): whoever only carries out work (contractor, the contractor's
# project manager, the foreman) or designs (consultants) gets one home over all their sites, built around
# "what is waiting for me", and a short menu. Whoever manages a site (supervisor, developer's PM, administrator)
# keeps today's screens.

DESK_CONTRACTOR_ROLES = {"קבלן", PM_CON, FOREMAN}
DESK_CONSULTANT_ROLES = {"יועצים"}
# wording that says the task waits for someone else (a plan, an approval, an answer)
WAIT_WORDS = re.compile(r"ממתינ|בהמתנה|לאחר (?:קבלת|אישור|השלמת)|מותנ|בכפוף ל|טרם (?:התקבל|אושר|נמסר)|עד לקבלת|תלוי ב")
# wording that says the task is a submission for approval (a specification, a sample, a plan)
SUBMIT_WORDS = re.compile(r"להגיש|הגשת|הגשה|להעביר לאישור|לאישור|מפרט|דוגמ|להוציא תוכנ|להעביר תוכנ")


def desk_kind(me):
    """'contractor' or 'consultant' for someone who manages no site and whose roles are the contractor's or the
    consultants'; None for everyone else (they keep today's screens)."""
    if me is None or me["is_admin"]:
        return None
    if has_request_context():
        cache = g.setdefault("_desk_kind", {})
        if me["id"] in cache:
            return cache[me["id"]]
    sites = my_sites(me)
    roles = {r for x in sites for r in x["roles"]}
    kind = None
    if sites and not any(x["manage"] for x in sites) and roles <= (DESK_CONTRACTOR_ROLES | DESK_CONSULTANT_ROLES):
        kind = "contractor" if roles & DESK_CONTRACTOR_ROLES else "consultant"
    if has_request_context():
        g._desk_kind[me["id"]] = kind
    return kind


def _desk_site(me, site_id=None):
    """The site the site links of the menu open: the page's, else the last one opened, else the first."""
    ids = [x["id"] for x in my_sites(me)]
    for cand in (site_id, session.get("last_site_id"), me["last_site_id"]):
        if cand in ids:
            return cand
    return ids[0] if ids else None


def _desk_menu(me, kind, site_id):
    """The short menu of option א: בית, המשימות שלי, החלטות ולידיעה, תוכניות (and the progress by floor for the
    contractor). Site screens open on the page's site, else the last one opened."""
    if site_id is not None and site_id != session.get("last_site_id"):
        remember_site(me, site_id)
    sid = _desk_site(me, site_id)
    items = [("בית", "desk", None), ("המשימות שלי", "my_items", None)]
    if sid is not None:
        items += [("החלטות במקצוע שלי" if kind == "consultant" else "החלטות ולידיעה", "recipient_file", sid),
                  ("תוכניות", "plans_view", sid)]
        if kind == "contractor":
            items.append(("לוח זמנים וקומות", "progress_view", sid))
    side = []
    for label, ep, s_id in items:
        if s_id is not None and not may_open(me, s_id, ep):
            continue
        side.append({"group": "", "label": label, "url": url_for(ep, site_id=s_id) if s_id is not None else url_for(ep),
                     "on": request.endpoint == ep, "count": 0})
    title = ""
    if site_id is not None:
        row = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
        title = row["name"] if row is not None else ""
    return {"side": side, "side_groups": [{"name": "", "items": side}], "side_title": title,
            "home_url": url_for("desk"), "app_admin_url": "", "switch_sites": my_sites(me),
            "current_site_id": site_id or sid, "on_site": bool(title)}


def desk_data(me, kind, today=None):
    """What the desk shows: the person's open items (late, this week), what waits for others or is a submission
    (by wording), new decisions and items for information that went to them, and one row per site."""
    today = today or dt.date.today().isoformat()
    buckets, sites = my_items_of(me, today=today)
    by = {b["key"]: b["rows"] for b in buckets}
    live = by["late"] + by["week"] + by["later"]
    waiting = [r for r in live if WAIT_WORDS.search(r["text"])]
    submits = [r for r in live if SUBMIT_WORDS.search(r["text"])] if kind == "consultant" else []
    field = [r for r in live if r["kind"] == "ביצוע"] if kind == "consultant" else []
    design = [r for r in live if r["kind"] != "ביצוע"] if kind == "consultant" else []
    news, per_site = [], []
    for x in sites:
        mine = _mine_only(recipient_files(x["id"]), me)
        for kind_key, label in (("decisions", "החלטה"), ("info", "לידיעה")):
            for f in mine.values():
                for i in f[kind_key]:
                    news.append({**i, "label": label, "site": x["name"], "site_id": x["id"]})
        rows = [r for r in live if r["site_id"] == x["id"]]
        per_site.append({"id": x["id"], "name": x["name"], "roles": x["roles"], "open": len(rows),
                         "late": sum(1 for r in by["late"] if r["site_id"] == x["id"]),
                         "url": url_for("switch_site", to=x["id"], next=url_for("site_view", site_id=x["id"], f="mine"))})
    seen, uniq = set(), []
    for n in sorted(news, key=lambda i: (i["date"] or "", i["no"] or ""), reverse=True):
        if (n["site_id"], n["id"]) not in seen:
            seen.add((n["site_id"], n["id"]))
            uniq.append(n)
    return {"late": by["late"], "week": by["week"], "later": by["later"], "waiting": waiting, "submits": submits,
            "field": field, "design": design, "news": uniq[:8], "news_total": len(uniq), "sites": per_site}


DESK_TPL = """
<p class="note">{{ 'מה מחכה לך בכל האתרים שלך' if kind == 'contractor' else 'מה מחכה לתשובה, לתוכנית או לאישור שלך, בכל האתרים שלך' }}. לחיצה על שורה פותחת אותה באתר.</p>
{% macro rows(list, empty, limit=6) %}{% for r in list[:limit] %}<a class="myrow" href="{{ r.url }}"><span class="mytop">{% if multi %}<span class="sitetag" style="background:{{ r.color }}">{{ r.site }}</span>{% endif %}<small>{{ r.when }}</small></span><span class="mytext">{{ r.text }}</span></a>
{% else %}<p class="note dk-empty">{{ empty }}</p>{% endfor %}{% if list|length > limit %}<a class="dk-more" href="{{ url_for('my_items') }}">עוד {{ list|length - limit }} ברשימה המלאה ←</a>{% endif %}{% endmacro %}
<div class="dk-grid">
{% if kind == 'contractor' %}
<section class="mybox"><h2 style="background:#B85C00">השבוע <span>{{ d.week|length }}</span></h2>{{ rows(d.week, 'אין משימות עם יעד בשבוע הקרוב.') }}</section>
<section class="mybox"><h2 style="background:#C62828">באיחור אצלי <span>{{ d.late|length }}</span></h2>{{ rows(d.late, 'אין משימות באיחור.') }}</section>
<section class="mybox"><h2 style="background:#5B6B80">מחכה לאחרים <span>{{ d.waiting|length }}</span></h2><p class="note dk-sub">לפי הנוסח: משימות שכתוב בהן שהן ממתינות לתוכנית, לאישור או לתשובה.</p>{{ rows(d.waiting, 'אין משימות שכתוב בהן שהן ממתינות לאחרים.') }}</section>
{% else %}
<section class="mybox"><h2 style="background:#C62828">שאלות מהשטח שמחכות לך <span>{{ d.field|length }}</span></h2><p class="note dk-sub">משימות שלך שעלו בפרוטוקולי ביצוע.</p>{{ rows(d.field, 'אין שאלות מהביצוע שמחכות לך.') }}</section>
<section class="mybox"><h2 style="background:#B85C00">הגשות לאישור <span>{{ d.submits|length }}</span></h2><p class="note dk-sub">לפי הנוסח: מפרט, דוגמה, תוכנית או הגשה.</p>{{ rows(d.submits, 'אין הגשות פתוחות.') }}</section>
<section class="mybox"><h2 style="background:#5B6B80">מהתכנון <span>{{ d.design|length }}</span></h2><p class="note dk-sub">משימות שלך מפרוטוקולי תכנון.</p>{{ rows(d.design, 'אין משימות תכנון פתוחות.') }}</section>
{% endif %}
<section class="mybox"><h2 style="background:#1F2937">{{ 'החלטות ולידיעה שנוגעות אליך' if kind == 'contractor' else 'החלטות ולידיעה במקצוע שלך' }} <span>{{ d.news_total }}</span></h2>
{% for n in d.news %}<div class="myrow"><span class="mytop"><span class="dk-kind{% if n.label == 'החלטה' %} dec{% endif %}">{{ n.label }}</span>{% if multi %}<span class="sitetag" style="background:#36404D">{{ n.site }}</span>{% endif %}{% if n.topic %}<span class="mywho">{{ n.topic }}</span>{% endif %}<small>{{ n.date|ddmmyy if n.date else '' }}</small></span><span class="mytext">{{ n.text }}</span></div>
{% else %}<p class="note dk-empty">אין החלטות או סעיפים לידיעה שנשלחו אליך.</p>{% endfor %}</section>
</div>
<h2 class="dk-h">האתרים שלי</h2>
<div class="sitepick">{% for x in d.sites %}<a href="{{ x.url }}"><b>{{ x.name }}</b><span>{{ x.roles|join(', ') }}</span><small>{{ he_count(x.open, 'פתוחה אחת שלי', 'פתוחות שלי') }}{% if x.late %} · <b style="color:#C62828;font-size:inherit">{{ x.late }} באיחור</b>{% endif %}</small></a>{% endfor %}</div>
<style>.dk-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(20rem,1fr));gap:14px;align-items:start}
.dk-grid .mybox{margin:0}.dk-empty{padding:8px 14px;margin:0}.dk-sub{padding:6px 14px 0;margin:0;font-size:0.8125rem}
.dk-more{display:block;padding:10px 14px;border-top:1px solid #EEF1F5;min-height:24px}
.dk-kind{font-size:0.8125rem;font-weight:700;padding:2px 9px;border-radius:999px;background:#E8EEF7;color:#1D3F73}.dk-kind.dec{background:#FDE8E8;color:#A3191B}
.dk-h{margin:24px 0 10px;font-size:1.25rem}
.mybox{background:#fff;border:1px solid var(--line);border-radius:12px;overflow:hidden}
.mybox h2{color:#fff;margin:0;padding:9px 14px;font-size:1.0625rem;display:flex}.mybox h2 span{margin-inline-start:auto;font-size:0.875rem;font-weight:400}
.myrow{display:flex;flex-direction:column;gap:3px;padding:9px 14px;border-top:1px solid #EEF1F5;color:var(--ink);text-decoration:none;min-height:44px}
a.myrow:hover{background:var(--gray-light)}.mytop{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.mytop small{margin-inline-start:auto;color:#4A5260;font-size:0.8125rem}
.mywho{font-size:0.8125rem;color:#36404D}.sitetag{color:#fff;border-radius:999px;padding:2px 9px;font-size:0.8125rem;font-weight:600;white-space:nowrap}.mytext{font-size:1rem}
.sitepick{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));gap:12px}
.sitepick a{display:flex;flex-direction:column;gap:4px;padding:16px;background:#fff;border:1px solid var(--line);border-radius:12px;color:var(--ink);text-decoration:none;min-height:44px}
.sitepick a:hover{border-color:#9AA3AF}.sitepick b{font-size:1.125rem}.sitepick small{color:var(--gray)}</style>
"""


@app.route("/desk")
def desk():
    """שולחן העבודה (option א): the home of the contractor's people and of the consultants, over all their sites."""
    me = current_contact()
    kind = desk_kind(me)
    if kind is None:
        return redirect(url_for("sites"))
    d = desk_data(me, kind)
    return page("שולחן העבודה שלי", DESK_TPL, d=d, kind=kind, multi=len(d["sites"]) > 1)


# ---------- אינדקס החלטות: decisions, items for information and documents, by side and role ----------

RECIPIENT_TABS = (("decisions", "החלטות"), ("info", "לידיעה"), ("docs", "מסמכים"))


def party_of_contact(c):
    """The organisation of a person, else their name (used to tell one recipient from another)."""
    return clean_topic(c["org"] or "") or f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()


def contact_side(c, site_role=""):
    """The side a person sits under: the one set on their contact card, else what their card role or site role says."""
    return (c["party_side"] if c["party_side"] in PARTY_SIDES else "") or party_side_of_text(c["role"]) \
        or party_side_of_text(site_role) or "אחר"


def task_recipients(site_id):
    """task_id -> [{"side", "role", "contact_id", "org"}] for everyone linked to the task as responsible or confirmed."""
    out = {}
    for r in db().execute(
            """SELECT a.task_id, c.id, c.org, c.first_name, c.last_name, c.role, c.party_side, m.site_role
               FROM task_assignments a JOIN tasks t ON t.id = a.task_id JOIN contacts c ON c.id = a.contact_id
               LEFT JOIN memberships m ON m.contact_id = c.id AND m.site_id = t.site_id
               WHERE t.site_id=? AND (a.confirmed=1 OR a.is_responsible=1)""", (site_id,)).fetchall():
        rec = {"side": contact_side(r, r["site_role"]), "role": clean_topic(r["role"] or "") or clean_topic(r["site_role"] or "") or "",
               "contact_id": r[1], "org": party_of_contact(r)}
        if not any(x["contact_id"] == rec["contact_id"] for x in out.get(r[0], [])):
            out.setdefault(r[0], []).append(rec)
    return out


def _written_recipient(text):
    text = clean_topic(text or "")
    return {"side": party_side_of_text(text) or "אחר", "role": text, "contact_id": None, "org": text} if text else None


def recipient_files(site_id):
    """side -> {"decisions", "info", "docs", "roles"}: what went to each side (קבלן, יזם, אדריכל...), every item with the
    roles under that side it went to. A decision stays for good (it binds its recipient). A row whose target column
    says 'החלטה' or 'לידיעה' counts too. A document (topic summary) goes to the sides responsible for its items."""
    recips = task_recipients(site_id)
    files = {}

    def box(side):
        return files.setdefault(side, {"decisions": [], "info": [], "docs": [], "roles": {}})

    for t in db().execute(
            """SELECT t.*, m.meeting_date, m.kind AS meeting_kind FROM tasks t LEFT JOIN meetings m ON m.id = t.last_meeting_id
               WHERE t.site_id=? AND t.merged_into IS NULL AND COALESCE(t.status, '') != 'בוטלה'
                 AND (t.status IN ('החלטה', 'לידיעה') OR t.target_text LIKE '%החלטה%' OR t.target_text LIKE '%לידיעה%')""",
            (site_id,)).fetchall():
        kind = "decisions" if t["status"] == "החלטה" or (t["status"] != "לידיעה" and "החלטה" in (t["target_text"] or "")) else "info"
        who = list(recips.get(t["id"], [])) or [x for x in [_written_recipient(t["assignee_text"])] if x]
        if kind == "info" and t["info_for"]:
            extra = _written_recipient(t["info_for"])
            if extra and not any(x["side"] == extra["side"] for x in who):
                who.append(extra)
        sides = {}
        for x in who:
            sides.setdefault(x["side"], []).append(x)
        for side, people in sides.items():
            roles = sorted({x["role"] for x in people if x["role"]})
            item = {"id": t["id"], "no": t["public_no"], "topic": clean_topic(t["topic"]) or "", "text": t["text"] or "",
                    "date": t["meeting_date"] or (t["closed_at"] or "")[:10], "meeting": t["meeting_kind"] or "",
                    "roles": roles, "contacts": {x["contact_id"] for x in people if x["contact_id"]},
                    "orgs": {x["org"] for x in people if x["org"]}}
            b = box(side)
            b[kind].append(item)
            for r in roles:
                b["roles"][r] = b["roles"].get(r, 0) + 1
    for x in db().execute("SELECT * FROM topic_summaries WHERE site_id=? ORDER BY created_at DESC, id DESC",
                          (site_id,)).fetchall():
        rows = json.loads(x["rows"] or "[]")
        sides = []
        for r in rows:
            for y in recips.get(r.get("task_id"), []) or [z for z in [_written_recipient(r.get("people"))] if z]:
                if y["side"] not in sides:
                    sides.append(y["side"])
        for side in sides:
            box(side)["docs"].append({"id": x["id"], "title": x["title"], "date": x["created_at"][:10], "count": len(rows)})
    for f in files.values():
        for kind in ("decisions", "info"):
            f[kind].sort(key=lambda i: (i["date"] or "", i["no"] or ""), reverse=True)
    return files


def _mine_only(files, me):
    """For someone who does not manage the site: only what went to them or to their organisation."""
    mine = party_of_contact(me)
    out = {}
    for side, f in files.items():
        g = {k: [i for i in f[k] if me["id"] in i["contacts"] or mine in i["orgs"]] for k in ("decisions", "info")}
        if g["decisions"] or g["info"]:
            g["docs"], g["roles"] = [], {}
            for i in g["decisions"] + g["info"]:
                for r in i["roles"]:
                    g["roles"][r] = g["roles"].get(r, 0) + 1
            out[side] = g
    return out


def _recipient_choice(site_id, me, files):
    """The sides this person may open, in the usual order (יזם, קבלן, פיקוח, אדריכל, יועצים, דיירים, others), and
    the one chosen (the busiest when none is asked for)."""
    order = {x: i for i, x in enumerate(PARTY_SIDES)}
    keys = sorted(files, key=lambda k: (order.get(k, len(PARTY_SIDES) - 1), k))
    who = request.args.get("who", "")
    if who not in keys:
        who = max(keys, key=lambda k: len(files[k]["decisions"]) + len(files[k]["info"])) if keys else ""
    return keys, who


def _index_files(site_id, me):
    files = recipient_files(site_id)
    return files if is_task_manager(me, site_id) else _mine_only(files, me)


@app.route("/sites/<int:site_id>/recipients")
def recipient_file(site_id):
    """Option ג: one side at a time (קבלן, יזם, אדריכל... chips at the top), then the roles under it (מהנדס ביצוע,
    מנהל פרויקט...), and their decisions and items for information in a compact table, newest first, filtered by kind;
    documents under their own chip. A long wording shows two lines and opens in full on a tap. The side of each person
    is set on their contact card (or the contacts file, column 'צד'); without it, it follows their role."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    files = _index_files(site_id, me)
    keys, who = _recipient_choice(site_id, me, files)
    tab = request.args.get("tab") if request.args.get("tab") in ("all", "decisions", "info", "docs") else "all"
    f = files.get(who) or {"decisions": [], "info": [], "docs": [], "roles": {}}
    role = request.args.get("role", "")
    if role not in f["roles"]:
        role = ""
    pick = (lambda i: role in i["roles"]) if role else (lambda i: True)
    dec = [i for i in f["decisions"] if pick(i)]
    info = [i for i in f["info"] if pick(i)]
    rows = ([dict(i, kind="החלטה") for i in dec] if tab in ("all", "decisions") else []) + \
           ([dict(i, kind="לידיעה") for i in info] if tab in ("all", "info") else [])
    rows.sort(key=lambda i: (i["date"] or "", i["no"] or ""), reverse=True)
    sides = [{"key": k, "n": len(files[k]["decisions"]) + len(files[k]["info"])} for k in keys]
    roles = sorted(f["roles"].items(), key=lambda kv: (-kv[1], kv[0]))
    kinds = [("all", "הכל", len(dec) + len(info)), ("decisions", "החלטות", len(dec)), ("info", "לידיעה", len(info)),
             ("docs", "מסמכים", len(f["docs"]))]
    manager = is_task_manager(me, site_id)
    people = []
    if manager and who:
        ids = sorted({c for i in f["decisions"] + f["info"] for c in i["contacts"]})
        people = db().execute(f"SELECT id, first_name, last_name, role FROM contacts WHERE id IN ({','.join('?' * len(ids)) or 'NULL'}) "
                              "ORDER BY first_name, last_name", ids).fetchall()
    return page("אינדקס החלטות", """
{% if not who %}<p class="note">אין עדיין החלטות, סעיפים לידיעה או מסמכים שעברו {% if manager %}למקבל כלשהו{% else %}אליך{% endif %} באתר הזה.</p>{% else %}
{% if sides|length > 1 %}<nav class="chips dxwho" aria-label="צד">{% for x in sides %}<a href="{{ url_for('recipient_file', site_id=s['id'], who=x.key, tab=tab) }}"{% if x.key == who %} class="on" aria-current="true"{% endif %}>{{ x.key }} {{ x.n }}</a>{% endfor %}</nav>{% endif %}
{% if roles|length > 1 %}<nav class="chips dxrole" aria-label="תפקיד">
<a href="{{ url_for('recipient_file', site_id=s['id'], who=who, tab=tab) }}"{% if not role %} class="on" aria-current="true"{% endif %}>כל {{ who }}</a>
{% for r, n in roles %}<a href="{{ url_for('recipient_file', site_id=s['id'], who=who, tab=tab, role=r) }}"{% if r == role %} class="on" aria-current="true"{% endif %}>{{ r }} {{ n }}</a>{% endfor %}</nav>{% endif %}
<p class="dxhead"><b>{{ who }}{% if role %} · {{ role }}{% endif %}</b>
<a href="{{ url_for('recipient_file_pdf', site_id=s['id'], who=who, role=role or None) }}" download>PDF</a></p>
<nav class="chips" aria-label="סוג">{% for k, lbl, n in kinds %}<a href="{{ url_for('recipient_file', site_id=s['id'], who=who, tab=k, role=role or None) }}"{% if k == tab %} class="on" aria-current="true"{% endif %}>{{ lbl }} {{ n }}</a>{% endfor %}</nav>
{% if tab == 'docs' %}<table class="dxt"><tr><th>נשמר</th><th>מסמך</th><th>סעיפים</th></tr>
{% for d in f.docs %}<tr><td>{{ d.date|ddmmyy }}</td><td><a href="{{ url_for('topic_summary_view', site_id=s['id'], summary_id=d.id) }}">{{ d.title }}</a> · <a href="{{ url_for('topic_summary_pdf', site_id=s['id'], summary_id=d.id) }}" download>PDF</a></td><td>{{ d.count }}</td></tr>
{% else %}<tr><td colspan="3" class="note">אין מסמכים.</td></tr>{% endfor %}</table>
{% else %}<table class="dxt dxcards"><tr class="dxth"><th>תאריך</th><th>סוג</th><th>סעיף</th><th>נושא</th></tr>
{% for i in rows %}<tr><td class="dxdt">{{ i.date|ddmmyy if i.date else '' }}</td><td class="dxkd"><span class="dxchip {{ 'd' if i.kind == 'החלטה' else 'i' }}">{{ i.kind }}</span></td>
<td class="dxtx"><details><summary>{{ i.text }}</summary><div class="note">{{ i.no|pubno }}{% if i.meeting %} · {{ i.meeting }}{% endif %}{% if i.roles %} · אל: {{ i.roles|join(', ') }}{% endif %}{% if i.kind == 'החלטה' %} · מחייב את המקבל{% endif %}</div></details></td><td class="dxtp">{{ i.topic }}</td></tr>
{% else %}<tr><td colspan="4" class="note">אין כאן פריטים.</td></tr>{% endfor %}</table>{% endif %}
{% if people %}<details class="dxpeople"><summary>מי נמצא תחת {{ who }} ({{ people|length }}) · שינוי צד</summary>
<p class="note">הצד נקבע בכרטיס איש הקשר (שדה "צד") או בקובץ אנשי הקשר (עמודה "צד"). בלי צד הוא נקבע לפי התפקיד.</p>
<ul>{% for p in people %}<li>{{ p['first_name'] or '' }} {{ p['last_name'] or '' }}{% if p['role'] %} · {{ p['role'] }}{% endif %} · <a href="{{ url_for('contact_edit', contact_id=p['id']) }}">שינוי צד</a></li>{% endfor %}</ul></details>{% endif %}
{% endif %}
<style>.dxwho,.dxrole{flex-wrap:nowrap;overflow-x:auto;padding-bottom:4px}.dxwho a,.dxrole a{white-space:nowrap}.dxrole a{font-size:0.8125rem;min-height:32px}
.dxhead{display:flex;gap:10px;align-items:baseline;margin:6px 0}.dxhead a{margin-inline-start:auto}
.dxt{width:100%;border-collapse:collapse;background:#fff;font-size:0.875rem}.dxt th{background:var(--gray-light);text-align:right;padding:6px 5px;font-weight:600}
.dxt td{padding:6px 5px;border-top:1px solid #EEF1F5;vertical-align:top}.dxt td:first-child{white-space:nowrap}
.dxtx{width:100%}.dxtx summary{list-style:none;cursor:pointer;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.dxtx summary::-webkit-details-marker{display:none}.dxtx details[open] summary{display:block}
.dxchip{display:inline-block;border-radius:999px;padding:0 7px;font-size:0.8125rem;white-space:nowrap}.dxchip.d{background:#EDE9FE;color:#5B21B6}.dxchip.i{background:#E0F2FE;color:#075985}
.dxpeople{margin-top:14px}.dxpeople summary{cursor:pointer;color:#1A56B8}
@media (max-width:600px){
.dxcards,.dxcards tbody{display:block;background:none}.dxcards .dxth{display:none}
.dxcards tr{display:grid;grid-template-columns:auto auto minmax(0,1fr);grid-template-areas:"kd dt tp" "tx tx tx";
column-gap:8px;row-gap:6px;align-items:center;background:#fff;border:1px solid #E5E7EB;border-radius:10px;padding:10px 12px;margin-bottom:8px}
.dxcards td{display:block;padding:0;border:0;width:auto}
.dxcards .dxkd{grid-area:kd}.dxcards .dxdt{grid-area:dt;color:#6B7280;font-size:0.8125rem}
.dxcards .dxtp{grid-area:tp;color:#6B7280;font-size:0.8125rem;text-align:left;line-height:1.35}
.dxcards .dxtx{grid-area:tx;font-size:0.9375rem;line-height:1.45}.dxcards .dxtx summary{-webkit-line-clamp:3}
.dxcards .dxtx .note{margin-top:6px;font-size:0.8125rem;line-height:1.5}
.dxcards td[colspan]{grid-column:1/-1}}</style>
""", s=s, who=who, sides=sides, roles=roles, role=role, kinds=kinds, rows=rows, f=f, tab=tab, manager=manager, people=people)


@app.route("/sites/<int:site_id>/recipients.pdf")
def recipient_file_pdf(site_id):
    import tasks_pdf
    from urllib.parse import quote
    from flask import Response
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    files = _index_files(site_id, me)
    keys, who = _recipient_choice(site_id, me, files)
    if not who:
        abort(404)
    f = files[who]
    role = request.args.get("role", "")
    if role not in f["roles"]:
        role = ""
    pick = (lambda i: role in i["roles"]) if role else (lambda i: True)
    title = f"{who} · {role}" if role else who

    def row(i, status):
        return {"no": f"{_ddmmyy_dot(i['date'])} · {i['no']}" if i["date"] else (i["no"] or ""), "topic": i["topic"],
                "text": i["text"], "people": ", ".join(i["roles"]) or who, "target": "", "status": status}

    dec = [row(i, "החלטה") for i in f["decisions"] if pick(i)]
    info = [row(i, "לידיעה") for i in f["info"] if pick(i)]
    sections = [("החלטות", "החלטה מחייבת את מקבלה.", dec), ("לידיעה", "", info),
                ("מסמכים", "סיכומי נושא שנשמרו, שצד זה אחראי על אחד מסעיפיהם.",
                 [{"no": _ddmmyy_dot(d["date"]), "topic": "", "text": d["title"], "people": who, "target": "",
                   "status": f"{d['count']} סעיפים"} for d in f["docs"]])]
    made = dt.datetime.now().strftime("%d.%m.%Y %H:%M")
    data = tasks_pdf.build_tasks_pdf(s["name"], made, sections,
                                     summary=f"{s['name']} · {len(dec)} החלטות, {len(info)} לידיעה, {len(f['docs'])} מסמכים",
                                     doc_heading=f"אינדקס החלטות – {title}", label=title[:60])
    return Response(data, mimetype="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=\"recipient-{site_id}.pdf\"; filename*=UTF-8''{quote(f'אינדקס החלטות {title}.pdf')}"})


@app.route("/switch-site", methods=["GET", "POST"])
def switch_site():
    """Move to another site this person works on. The choice is remembered for the next sign-in.
    With ask=1 it first asks (a page of another site was opened, or a change came from an old tab)."""
    me = current_contact()
    to = request.values.get("to", type=int)
    mine = {s["id"]: s for s in my_sites(me)}
    if to is None or to not in mine:
        abort(403)
    nxt = request.values.get("next") or ""
    if not _safe_next(nxt, "") or _app_page_site(nxt)[1] != to:
        nxt = url_for("site_view", site_id=to)  # back only to a page of the site moved to
    if request.method == "GET" and request.args.get("ask") == "1":
        cur = db().execute("SELECT id, name FROM sites WHERE id=?", (session.get("last_site_id"),)).fetchone()
        return page("מעבר לאתר אחר", """
<div class="switchask">
{% if blocked %}<p class="flash" style="background:#FFEBEE;border-color:#C62828;color:#B71C1C"><b>השינוי לא נשמר.</b> הוא נשלח מדף של האתר {{ target['name'] }}, אבל האתר הפעיל שלך עכשיו הוא {{ cur['name'] if cur else '' }}. כך לא נשמר דבר לאתר הלא נכון.</p>{% endif %}
<p style="font-size:1.125rem">{% if cur %}אתה עובד כרגע באתר <b>{{ cur['name'] }}</b>.{% endif %} {% if blocked %}כדי לשמור את השינוי, עבור לאתר <b>{{ target['name'] }}</b> ושלח אותו שוב.{% else %}הדף שביקשת שייך לאתר <b>{{ target['name'] }}</b>.{% endif %}</p>
<form method="post" action="{{ url_for('switch_site') }}" style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
<input type="hidden" name="to" value="{{ target['id'] }}"><input type="hidden" name="next" value="{{ nxt }}">
<button class="primary">מעבר לאתר {{ target['name'] }}</button>
{% if cur %}<a href="{{ url_for('site_view', site_id=cur['id']) }}">הישארות באתר {{ cur['name'] }}</a>{% endif %}</form>
<p class="note">בכל רגע עובדים באתר אחד. כך שינוי לא נשמר בטעות לאתר אחר מלשונית ישנה.</p></div>
""", target=mine[to], cur=cur, nxt=nxt, blocked=request.args.get("blocked") == "1")
    remember_site(me, to)
    return redirect(nxt)


@app.route("/logout")
def logout():
    session.clear()  # the next sign-in starts from the site choice, with no site of this one
    return redirect(url_for("login"))


def set_password_cli(email, password):
    init_db()
    c = sqlite3.connect(DB_PATH)
    cur = c.execute("UPDATE contacts SET password_hash=? WHERE lower(email)=?",
                    (generate_password_hash(password), email.strip().lower()))
    c.commit()
    print("updated" if cur.rowcount else "no such contact")


DEFAULT_STAGES = ["הריסה", "שורינג", "חפירה", "שלד", "מפגשי חזית", "אקוסטיקה",
                  "בניין ירוק", "אינסטלציה", "תשתיות חלשות"]  # from the spec; to be confirmed per site
STATUS_OPTIONS = ("לא התחיל", "בביצוע", "הושלם")
STATUS_BG = {"לא התחיל": "#FFFFFF", "בביצוע": "#FBE9E9", "הושלם": "#F2F2F2"}


def site_levels_stages(site):
    levels = [x.strip() for x in (site["levels"] or "").splitlines() if x.strip()]
    stages = [x.strip() for x in (site["stages"] or "").splitlines() if x.strip()] or DEFAULT_STAGES
    return levels, stages


@app.route("/sites/<int:site_id>/progress", methods=["GET", "POST"])
def progress_view(site_id):
    site = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
    if site is None:
        abort(404)
    if request.method == "POST":
        if request.form.get("action") == "config":
            db().execute("UPDATE sites SET levels=?, stages=? WHERE id=?",
                         (request.form.get("levels", ""), request.form.get("stages", ""), site_id))
        else:
            level = request.form.get("level", "")
            stage = request.form.get("stage", "")
            status = request.form.get("status", "")
            if status in STATUS_OPTIONS and level and stage:
                db().execute("INSERT OR REPLACE INTO stage_status(site_id, level, stage, status) VALUES (?,?,?,?)",
                             (site_id, level, stage, status))
        db().commit()
        return redirect(url_for("progress_view", site_id=site_id))
    site = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
    levels, stages = site_levels_stages(site)
    cells = {(r["level"], r["stage"]): r["status"] for r in db().execute(
        "SELECT level, stage, status FROM stage_status WHERE site_id=?", (site_id,)).fetchall()}
    writable = request.method == "GET"
    return page("התקדמות לפי קומה ושלב", SECTION_NAV + """
{% if not levels %}<p>עדיין לא הוגדרו קומות. הגדר אותן למטה, שורה לכל קומה.</p>{% endif %}
<table><tr><th>קומה \\ שלב</th>{% for s in stages %}<th>{{ s }}</th>{% endfor %}</tr>
{% for l in levels %}<tr><th>{{ l }}</th>
{% for s in stages %}{% set st = cells.get((l, s), 'לא התחיל') %}
<td style="background:{{ bg[st] }}"><form method="post">
<input type="hidden" name="level" value="{{ l }}"><input type="hidden" name="stage" value="{{ s }}">
<select name="status" onchange="this.form.submit()">{% for o in options %}
<option {% if o == st %}selected{% endif %}>{{ o }}</option>{% endfor %}</select></form></td>
{% endfor %}</tr>{% endfor %}</table>
<h2>הגדרות האתר</h2>
<form method="post"><input type="hidden" name="action" value="config">
<p>קומות (שורה לכל קומה):</p><textarea name="levels" rows="6" cols="30">{{ site['levels'] or '' }}</textarea>
<p>שלבים (שורה לכל שלב, ריק = ברירת המחדל):</p><textarea name="stages" rows="9" cols="30">{{ site['stages'] or '' }}</textarea>
<p><button>שמור הגדרות</button></p></form>""",
        levels=levels, stages=stages, cells=cells, bg=STATUS_BG, options=STATUS_OPTIONS, site=site,
        site_id=site_id)


def _queue_items(site_id):
    """Open queued rows (one site, or all with None), each with the task of its own site that holds its words."""
    where, args = (" AND q.site_id=?", (site_id,)) if site_id else ("", ())
    rows = db().execute(
        """SELECT q.*, s.name AS site_name FROM admin_queue q LEFT JOIN sites s ON s.id = q.site_id
           WHERE q.status='פתוח'""" + where + " ORDER BY q.id", args).fetchall()
    items = []
    finders = {}
    for r in rows:
        d = json.loads(r["item_json"])
        if r["site_id"] not in finders:
            finders[r["site_id"]] = _existing_finder(r["site_id"])
        items.append({"id": r["id"], "site": r["site_name"] or "", "site_id": r["site_id"], "reason": r["reason"],
                      "num": d.get("number", ""), "topic": d.get("topic", ""), "task": d.get("task", ""),
                      "target": d.get("target", ""), "found": finders[r["site_id"]](d.get("task", "")),
                      "words": " ".join(_search_words(d.get("task", "")))})
    return items


def _queue_group(item):
    f = item["found"]
    return "sure" if f and f["sure"] else ("similar" if f else "none")


QUEUE_GROUPS = {"sure": ("כבר קיימות כמשימה", "qg"), "similar": ("דומות – לבדיקה", "qo"), "none": ("לא נמצאו", "qn")}


@app.route("/admin/queue")
def admin_queue():
    """Administrator only. The rows in three groups: already a task, similar to one, not found (ב)."""
    sites, site_id = _admin_site_pick()
    items = _queue_items(site_id)
    by = {k: [i for i in items if _queue_group(i) == k] for k in QUEUE_GROUPS}
    return page("תור מנהל מערכת", SITE_PICK_FORM + ADMIN_QUEUE_PAGE, items=items, sites=sites, site_id=site_id,
                sure=by["sure"], similar=by["similar"], notfound=by["none"])


@app.route("/admin/queue/review")
def admin_queue_review():
    """Administrator only. One row at a time with the task found for it (ג). 'Later' rows wait for the end."""
    sites, site_id = _admin_site_pick()
    group = request.args.get("group") if request.args.get("group") in QUEUE_GROUPS else "similar"
    later = set(session.get("q_later", []))
    rows = [i for i in _queue_items(site_id) if _queue_group(i) == group]
    waiting = [i for i in rows if i["id"] not in later]
    of = request.args.get("of", "")
    total = max(int(of) if of.isdigit() else 0, len(rows))  # the group's size when the review began
    label, css = QUEUE_GROUPS[group]
    done = max(total - len(rows), 0)
    return page("סקירת התור", QUEUE_REVIEW_PAGE, q=waiting[0] if waiting else None, left=len(waiting),
                later=len(rows) - len(waiting), pct=round(100 * done / total) if total else 100, of=total,
                group=group, label=label, css=css, site_id=site_id)


@app.route("/admin/queue/<int:qid>/review", methods=["POST"])
def admin_queue_review_decide(qid):
    """Administrator only. same: it is already a task, closed. drop: closed. new: the completion form, then back.
    later: shown again at the end of the group."""
    q = db().execute("SELECT * FROM admin_queue WHERE id=? AND status='פתוח'", (qid,)).fetchone() or abort(404)
    site = request.form.get("site") or "all"
    site = site if site == "all" or site.isdigit() else "all"
    group = request.form.get("group") if request.form.get("group") in QUEUE_GROUPS else "similar"
    of = request.form.get("of", "")
    back = url_for("admin_queue_review", site=site, group=group, of=of if of.isdigit() else None)
    action = request.form.get("action")
    if action == "new":
        return redirect(url_for("admin_queue_complete", qid=qid, next=back))
    if action == "later":
        session["q_later"] = list(dict.fromkeys(session.get("q_later", []) + [qid]))[-500:]
    elif action in ("same", "drop"):
        db().execute("UPDATE admin_queue SET status=? WHERE id=?",
                     ("נסגר: קיימת כמשימה" if action == "same" else "נסגר בלי יצירה", qid))
        db().commit()
    else:
        abort(400)
    return redirect(back)


@app.route("/admin/queue/review/restart", methods=["POST"])
def admin_queue_review_restart():
    """Administrator only: the rows put off with 'later' come back into the review."""
    session.pop("q_later", None)
    site = request.form.get("site") or "all"
    group = request.form.get("group") if request.form.get("group") in QUEUE_GROUPS else "similar"
    return redirect(url_for("admin_queue_review", site=site if site == "all" or site.isdigit() else "all", group=group))


QUEUE_SURE_SHARE = 0.85  # the row's words found in one task or protocol row: it is already recorded
QUEUE_SIMILAR_SHARE = 0.5


def _search_words(text, n=4):
    """The row's longest words, for a protocol search link (every word must appear)."""
    words = sorted(dict.fromkeys(task_hygiene.normalize_text(text)), key=lambda w: (-len(w), w))
    return [w for w in words if not w.isdigit()][:n]


def _existing_finder(site_id):
    """Returns find(text): the task of this site whose wording, or one of whose protocol rows, holds the text.
    Compares words only within this site. None when nothing shares at least half of the row's words."""
    cands = []
    for t in db().execute("SELECT id, public_no, text, status FROM tasks WHERE site_id=? AND status != 'בוטלה'",
                          (site_id,)).fetchall():
        cands.append((task_hygiene.normalize_text(t["text"]), t, ""))
    for o in db().execute("""SELECT o.text, m.meeting_date, t.id, t.public_no, t.text AS ttext, t.status
                             FROM task_occurrences o JOIN tasks t ON t.id = o.task_id
                             LEFT JOIN meetings m ON m.id = o.meeting_id
                             WHERE t.site_id=? AND t.status != 'בוטלה'""", (site_id,)).fetchall():
        cands.append((task_hygiene.normalize_text(o["text"]),
                      {"id": o["id"], "public_no": o["public_no"], "text": o["ttext"], "status": o["status"]},
                      o["meeting_date"] or ""))

    def find(text):
        words = task_hygiene.normalize_text(text)
        if len(words) < 3:
            return None
        best = None
        for cw, t, day in cands:
            if not cw:
                continue
            share = len(words & cw) / len(words)
            if best is None or share > best[0]:
                best = (share, t, day)
        if best is None or best[0] < QUEUE_SIMILAR_SHARE:
            return None
        share, t, day = best
        return {"share": round(100 * share), "sure": share >= QUEUE_SURE_SHARE, "task_id": t["id"],
                "public_no": t["public_no"], "text": t["text"], "status": t["status"], "day": day}
    return find


@app.route("/admin/queue/bulk-close", methods=["POST"])
def admin_queue_bulk():
    """Administrator only (not in SECTION_OF): close many queued rows at once without creating tasks."""
    ids = [int(x) for x in request.form.getlist("qid") if x.isdigit()]
    done = 0
    for qid in ids:
        done += db().execute("UPDATE admin_queue SET status=? WHERE id=? AND status='פתוח'",
                             ("נסגר בלי יצירה", qid)).rowcount
    db().commit()
    flash(f"{done} שורות נסגרו בלי יצירת משימות.")
    site = request.form.get("site") or "all"
    return redirect(url_for("admin_queue", site=site if site == "all" or site.isdigit() else "all"))


@app.route("/admin/queue/<int:qid>/resolve", methods=["POST"])
def admin_queue_resolve(qid):
    """action 'new': the row is completed in the form first (no task is created from an incomplete row).
    action 'drop': the row is left out."""
    q = db().execute("SELECT * FROM admin_queue WHERE id=? AND status='פתוח'", (qid,)).fetchone()
    if q is None:
        abort(404)
    back = _safe_next(request.form.get("next"), url_for("admin_queue"))
    action = request.form.get("action")
    if action == "new":
        return redirect(url_for("admin_queue_complete", qid=qid, next=back))
    same = action == "same"
    db().execute("UPDATE admin_queue SET status=? WHERE id=?", ("נסגר: קיימת כמשימה" if same else "נסגר בלי יצירה", qid))
    db().commit()
    if _wants_json():
        return jsonify(ok=True, message="נסגר: קיימת כמשימה" if same else "נסגר בלי יצירה")
    return redirect(back)


# No status requires a target date before a task can be recorded (decided 3 Dec 2026).
NEEDS_TARGET_STATUSES = ()


@app.route("/admin/queue/<int:qid>/complete", methods=["GET", "POST"])
def admin_queue_complete(qid):
    """Complete the missing details of a queued row; the task is created only when every required field is set."""
    me = current_contact()
    if not (me and me["is_admin"]):
        abort(403)
    return _queue_complete(qid)


INBOX_QUEUE_STATUS = {"same": "נסגר: קיימת כמשימה", "drop": "נסגר: לא משימה"}


def _inbox_queue_row(site_id, qid):
    """An open queued row of this site, else 404 (the row's id alone carries no site)."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    return db().execute("SELECT * FROM admin_queue WHERE id=? AND site_id=? AND status='פתוח'",
                        (qid, site_id)).fetchone() or abort(404)


@app.route("/sites/<int:site_id>/inbox/queue/<int:qid>/<action>", methods=["POST"])
def inbox_queue_action(site_id, qid, action):
    """From the decision inbox: same = the row is an existing task, drop = not a task, new = the completion form."""
    _inbox_queue_row(site_id, qid)
    if action == "new":
        return redirect(url_for("inbox_queue_complete", site_id=site_id, qid=qid))
    if action not in INBOX_QUEUE_STATUS:
        abort(400)
    db().execute("UPDATE admin_queue SET status=? WHERE id=?", (INBOX_QUEUE_STATUS[action], qid))
    db().commit()
    message = "השורה קושרה למשימה הקיימת." if action == "same" else "השורה סומנה: לא משימה."
    if _wants_json():
        return jsonify(ok=True, hide=True, message=message)
    flash(message)
    return redirect(url_for("site_inbox", site_id=site_id))


@app.route("/sites/<int:site_id>/inbox/queue/<int:qid>/complete", methods=["GET", "POST"])
def inbox_queue_complete(site_id, qid):
    """The completion form of a queued row, for the site's task managers; back to the inbox."""
    _inbox_queue_row(site_id, qid)
    return _queue_complete(qid, site_id)


def inbox_count(site_id):
    """How many decisions wait in the site's inbox: open queued rows, tasks that dropped out of a protocol,
    and open tasks with no one confirmed (headings among them). One quick count, for the menu."""
    d = db()
    queue = d.execute("SELECT COUNT(*) FROM admin_queue WHERE site_id=? AND status='פתוח'", (site_id,)).fetchone()[0]
    rest = d.execute(
        """SELECT COUNT(*) FROM tasks t WHERE t.site_id=? AND (
               t.id IN (SELECT task_id FROM task_closure_pending)
               OR (t.status NOT IN ('בוצע', 'לידיעה', 'בוטלה')
                   AND NOT EXISTS (SELECT 1 FROM task_assignments a WHERE a.task_id=t.id AND a.confirmed=1)))""",
        (site_id,)).fetchone()[0]
    return queue + rest


INBOX_GROUPS = [("new", "שורות חדשות שלא זוהו", "t-new", "המערכת לא בטוחה אם זו משימה, משימה קיימת או כותרת"),
                ("gone", "נעלמו מהפרוטוקול", "t-gone", "הופיעו בפרוטוקול קודם ולא הופיעו בפרוטוקול המלא האחרון"),
                ("who", "בלי אחראי", "t-who", "השם שבפרוטוקול לא נמצא, או לא בוודאות, באנשי הקשר של האתר")]

INBOX_PAGE = """
<style>
.ibar{display:flex;flex-wrap:wrap;gap:10px 14px;align-items:center;background:#fff;border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:0 0 12px;position:sticky;top:0;z-index:6;box-shadow:0 2px 6px rgba(0,0,0,.05)}
.iseg{display:inline-flex;border:1px solid var(--gray-line);border-radius:8px;overflow:hidden}.iseg a{padding:7px 14px;text-decoration:none;color:var(--ink)}.iseg a.on{background:var(--ink);color:#fff}
.ibar select{min-height:36px}.ileft{margin-inline-start:auto;font-weight:700}
.iprog{display:inline-block;width:150px;height:8px;background:#E3E6EB;border-radius:4px;overflow:hidden;vertical-align:middle}.iprog span{display:block;height:100%;width:0;background:#2E7D32;transition:width .3s}
.igrp{background:#fff;border:1px solid var(--line);border-radius:12px;margin:0 0 12px;overflow:visible}
.igrp>header{display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;padding:10px 14px;background:var(--gray-light);border-bottom:1px solid var(--line);border-radius:12px 12px 0 0}
.igrp>header small{color:var(--gray);font-size:0.875rem}.igrp>header form{margin:0 0 0 0;margin-inline-start:auto}
.itag{display:inline-block;border-radius:12px;padding:1px 10px;font-size:0.875rem;font-weight:700}
.t-new{background:#FFF1D6;color:#8A4B00}.t-gone{background:#E3F0FF;color:#1B4F8C}.t-who{background:#EFE7FB;color:#5B2C91}
.icnt{font-size:1.125rem}
.irow{display:flex;gap:12px;align-items:center;padding:9px 14px;border-top:1px solid #EEF0F3}.igrp>header+.irow{border-top:0}
.irow .itx{flex:1;min-width:0;line-height:1.45}.irow .ihint{display:block;font-size:0.8125rem;color:var(--gray)}.irow .idate{color:var(--gray);font-size:0.8125rem;margin-inline-end:4px;white-space:nowrap}
.irow .itags .itag{font-size:0.8125rem;margin-inline-start:4px}
.iacts{display:flex;gap:6px;flex:none;align-items:center;flex-wrap:wrap;justify-content:flex-end}.iacts form{margin:0;display:flex;gap:4px}.iacts button{padding:6px 12px;min-height:36px}
button.igo{background:#2E7D32;border-color:#2E7D32;color:#fff}button.igo:hover{background:#245F27}
.iacts select{max-width:170px;min-height:36px}
.clmenu{position:relative}.clmenu>summary{list-style:none;cursor:pointer;border:1px solid var(--gray-line);border-radius:6px;padding:6px 12px;min-height:36px;display:flex;align-items:center;background:#fff;font-size:0.9375rem}
.clmenu>summary::-webkit-details-marker{display:none}
.clpop{position:absolute;inset-inline-end:0;top:calc(100% + 4px);z-index:8;background:#fff;border:1px solid var(--gray-line);border-radius:10px;box-shadow:0 6px 18px rgba(0,0,0,.15);padding:8px;min-width:220px}
.clpop .infofor{flex-direction:column;align-items:stretch}.clpop .infofor button{width:100%}
.iempty{background:#fff;border:1px solid var(--line);border-radius:12px;padding:22px;text-align:center;font-size:1.125rem}
@media (max-width:640px){.irow{flex-wrap:wrap}.iacts{width:100%;justify-content:stretch}.iacts>*{flex:1}.iacts button,.clmenu>summary{width:100%;justify-content:center;min-height:44px}.iacts form{flex:1}.ileft{margin:0}.igrp>header form{margin:0;width:100%}.igrp>header form button{width:100%}}
</style>
<!--INFO_MENU-->
<p class="note" style="margin-top:0">מה שנשאר מפרוטוקולים שפורסמו לפני המסך האחד, או שלא הוכרע בו. פרוטוקול חדש מטפלים בו ב<a href="{{ url_for('protocol_desk', site_id=s['id']) }}">מסך הפרוטוקולים</a>. הכפתור הירוק הוא ההצעה של המערכת.</p>
<div class="ibar"><span class="iseg">{% if latest %}<a {% if box.meeting_id == latest.id %}class="on" {% endif %}href="{{ url_for('site_inbox', site_id=s['id'], meeting=latest.id) }}">מהפרוטוקול {{ latest.date }}</a>{% endif %}<a {% if not box.meeting_id %}class="on" {% endif %}href="{{ url_for('site_inbox', site_id=s['id'], meeting='all') }}">הכול</a></span>
{% if box.meetings|length > 1 %}<select aria-label="פרוטוקול אחר" onchange="if(this.value)location.href=this.value"><option value="">פרוטוקול אחר…</option>{% for m in box.meetings %}<option value="{{ url_for('site_inbox', site_id=s['id'], meeting=m.id) }}" {% if m.id == box.meeting_id %}selected{% endif %}>{{ m.date }} · {{ m.open }}</option>{% endfor %}</select>{% endif %}
<span class="iprog" aria-hidden="true"><span id="iprog"></span></span> <span class="note" id="idone">טופלו 0 מתוך {{ box.total }}</span>
<span class="ileft">נותרו <span id="ileft">{{ box.total }}</span></span></div>
{% if not box.total %}<div class="iempty">✓ אין החלטות שמחכות{% if box.meeting_id %} מהפרוטוקול הזה. <a href="{{ url_for('site_inbox', site_id=s['id'], meeting='all') }}">הכול</a>{% endif %}</div>{% endif %}
{% for key, label, css, hint in groups %}{% set rows = box[key] %}{% if rows %}
<section class="igrp" data-grp="{{ key }}"><header><span class="itag {{ css }}">{{ label }}</span> <b class="icnt">{{ rows|length }}</b> <small>{{ hint }}</small>
{% set sug = rows|selectattr('suggest')|rejectattr('suggest.action', 'equalto', 'new')|list %}{% if sug %}
<form method="post" action="{{ url_for('inbox_accept', site_id=s['id']) }}" data-confirm="{{ accept_text(sug) }}" onsubmit="return confirm(this.dataset.confirm)">
<input type="hidden" name="group" value="{{ key }}"><input type="hidden" name="meeting" value="{{ box.meeting_id or 'all' }}">{% for r in sug %}<input type="hidden" name="row" value="{{ r.kind }}:{{ r.id }}">{% endfor %}
<button class="igo">✓ קבל את כל ההצעות ({{ sug|length }})</button></form>{% endif %}</header>
{% for r in rows %}<div class="irow" data-row data-key="{{ r.kind }}:{{ r.id }}">
<div class="itx">{% if r.date %}<span class="idate">{{ r.date }}</span>{% endif %}{% if r.topic %}<b>{{ r.topic }}:</b> {% endif %}{{ r.text }}{% if r.tags|length > 1 %}<span class="itags">{% for t in r.tags %}<span class="itag t-who">{{ t }}</span>{% endfor %}</span>{% endif %}{% if r.hint %}<span class="ihint">{{ r.hint }}</span>{% endif %}</div>
<div class="iacts">
{% if r.kind == 'queue' %}
{% for act, lbl in [('same', 'זו הקיימת'), ('new', 'משימה חדשה'), ('drop', 'לא משימה')] %}{% if act != 'same' or r.suggest.action == 'same' %}
<form method="post" {% if act != 'new' %}data-ajax {% endif %}action="{{ url_for('inbox_queue_action', site_id=s['id'], qid=r.id, action=act) }}"><button class="{{ 'igo' if r.suggest.action == act else 'secondary' }}">{{ '✓ ' if r.suggest.action == act }}{{ lbl }}</button></form>{% endif %}{% endfor %}
{% elif r.kind == 'heading' %}
<form method="post" data-ajax action="{{ url_for('task_triage', task_id=r.task_id) }}"><button class="igo" name="action" value="delete">✓ לא משימה</button></form>
{% elif r.kind == 'gone' %}
<form method="post" data-ajax action="{{ url_for('task_closure', task_id=r.task_id, action='approve') }}"><button class="igo">✓ בוצע</button></form>
<form method="post" data-ajax action="{{ url_for('task_closure', task_id=r.task_id, action='keep') }}"><button class="secondary">פתוחה</button></form>
<details class="clmenu"><summary>לידיעה ▾</summary><div class="clpop">{{ info_buttons(r.task_id) }}</div></details>
{% else %}
{% if r.suggest %}<form method="post" data-ajax action="{{ url_for('assign_task', task_id=r.task_id) }}"><input type="hidden" name="contact_id" value="{{ r.suggest.value }}"><button class="igo">✓ {{ r.suggest.label }}</button></form>{% endif %}
<form method="post" data-ajax action="{{ url_for('assign_task', task_id=r.task_id) }}"><select name="contact_id" required aria-label="אחראי" data-search><option value="">{{ 'אחר…' if r.suggest else 'בחר אחראי…' }}</option>{% for c in people %}<option value="{{ c['id'] }}">{{ c|person }}</option>{% endfor %}</select><button class="secondary">שייך</button></form>
<details class="clmenu"><summary>לידיעה ▾</summary><div class="clpop">{{ info_buttons(r.task_id) }}</div></details>
{% endif %}
</div></div>{% endfor %}</section>{% endif %}{% endfor %}
<script>
(function(){
  var total = {{ box.total }};
  function recount(){
    var left = document.querySelectorAll('.irow').length;
    document.querySelectorAll('[data-grp]').forEach(function(g){
      var n = g.querySelectorAll('.irow').length;
      g.querySelector('.icnt').textContent = n;
      if (!n) { g.remove(); }
    });
    document.getElementById('ileft').textContent = left;
    document.getElementById('idone').textContent = 'טופלו ' + (total - left) + ' מתוך ' + total;
    document.getElementById('iprog').style.width = (total ? Math.round(100 * (total - left) / total) : 100) + '%';
  }
  // a row decided on its own also leaves 'accept all' of its group
  document.addEventListener('submit', function(e){
    var row = e.target.closest && e.target.closest('[data-row]');
    if (!row) return;
    row.dataset.leaving = '1';
  }, true);
  document.addEventListener('row-gone', function(){
    document.querySelectorAll('[data-grp] form[action$="/inbox/accept"]').forEach(function(f){
      f.querySelectorAll('input[name=row]').forEach(function(i){
        if (!document.querySelector('[data-row][data-key="' + i.value + '"]')) { i.remove(); }
      });
      var n = f.querySelectorAll('input[name=row]').length;
      if (!n) { f.remove(); } else { f.querySelector('button').textContent = '✓ קבל את כל ההצעות (' + n + ')'; }
    });
    recount();
  });
  document.addEventListener('click', function(e){
    document.querySelectorAll('.clmenu[open]').forEach(function(m){ if (!m.contains(e.target)) { m.open = false; } });
  });
})();
</script>
"""


def _accept_text(rows):
    """What 'accept all' will do, in words, before it is done."""
    n = {}
    for r in rows:
        n[r["suggest"]["action"]] = n.get(r["suggest"]["action"], 0) + 1
    parts = [(n.get("same", 0), "יקושרו למשימה הקיימת"), (n.get("drop", 0) + n.get("heading", 0), "יסומנו: לא משימה"),
             (n.get("done", 0), "ייסגרו כבוצע"), (n.get("assign", 0), "ישויכו לאחראי המוצע")]
    return "לבצע? " + ", ".join(f"{k} {w}" for k, w in parts if k)


@app.route("/sites/<int:site_id>/inbox")
def site_inbox(site_id):
    """The decision inbox: every decision about the site's open tasks, by group, each with a suggestion.
    meeting=<id> shows what that protocol raised (the default is the newest with open rows); meeting=all shows all."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    want = request.args.get("meeting", "")
    latest_id = inbox.default_meeting(db(), site_id, _queue_items, heading_tasks)
    meeting_id = None if want == "all" else (int(want) if want.isdigit() else latest_id)
    box = inbox.build_inbox(db(), site_id, meeting_id, _queue_items, heading_tasks)
    latest = next((m for m in box["meetings"] if m["id"] == latest_id), None)
    return page("החלטות שנשארו", INBOX_PAGE.replace("<!--INFO_MENU-->", INFO_MENU), s=s, box=box, latest=latest, groups=INBOX_GROUPS,
                people=site_people(site_id), info_names=info_names_of(site_id), accept_text=_accept_text)


@app.route("/sites/<int:site_id>/inbox/accept", methods=["POST"])
def inbox_accept(site_id):
    """'Accept all suggestions' of one group: each row that was shown (form 'row' = kind:id) and still has a
    suggestion gets it. A new task needs its form, so those rows are left for one by one."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    group = request.form.get("group")
    if group not in ("new", "gone", "who"):
        abort(400)
    shown = set(request.form.getlist("row"))
    box = inbox.build_inbox(db(), site_id, None, _queue_items, heading_tasks)
    today = dt.date.today().isoformat()
    done = 0
    for r in box[group]:
        s = r["suggest"]
        if f"{r['kind']}:{r['id']}" not in shown or not s:
            continue
        if s["action"] in INBOX_QUEUE_STATUS and r["kind"] == "queue":
            db().execute("UPDATE admin_queue SET status=? WHERE id=?", (INBOX_QUEUE_STATUS[s["action"]], r["id"]))
        elif s["action"] == "heading":
            db().execute("UPDATE tasks SET status='בוטלה' WHERE id=?", (r["task_id"],))
            db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (r["task_id"],))
            log_task_status(r["task_id"], "בוטלה", "כותרת בפרוטוקול, לא משימה")
        elif s["action"] == "done":
            db().execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (today, r["task_id"]))
            db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (r["task_id"],))
            log_task_status(r["task_id"], "בוצע", "נסגרה לאחר היעלמה מפרוטוקול מלא")
        elif s["action"] == "assign":
            _confirm_assignment(r["task_id"], s["value"])
        else:
            continue
        done += 1
    db().commit()
    flash(f"בוצעו {done} החלטות.")
    meeting = request.form.get("meeting") or "all"
    return redirect(url_for("site_inbox", site_id=site_id, meeting=meeting if meeting == "all" or meeting.isdigit() else "all"))


def _queue_complete(qid, site_id=None):
    """The completion form of a queued row. With site_id the row must belong to that site."""
    q = db().execute("SELECT * FROM admin_queue WHERE id=? AND status='פתוח'", (qid,)).fetchone()
    if q is None or (site_id is not None and q["site_id"] != site_id):
        abort(404)
    back = url_for("site_inbox", site_id=site_id) if site_id is not None else url_for("admin_queue")
    row = json.loads(q["item_json"])
    site = db().execute("SELECT * FROM sites WHERE id=?", (q["site_id"],)).fetchone()
    contacts = site_people(q["site_id"])
    statuses = task_status_names()
    kind_labels = {"open": "פתוחה", "info": "לידיעה", "closed": "סגורה"}
    status_rows = [{"name": r["name"], "label": kind_labels.get(r["kind"], r["kind"])}
                   for r in db().execute("SELECT name, kind FROM task_status_options ORDER BY sort").fetchall()]
    candidates = [t for t in db().execute("SELECT * FROM tasks WHERE site_id=? AND status != 'בוטלה'",
                                          (q["site_id"],)).fetchall() if same_task(t, row)]
    raw = (row.get("assignee") or "").strip()
    guess = next((c["id"] for c in contacts
                  if f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() == raw), None)
    errors = []
    if request.method == "POST":
        f = request.form
        topic = f.get("topic", "").strip()
        text = f.get("text", "").strip()
        contact_id = f.get("contact_id", type=int)
        status = f.get("status", "")
        target_iso = f.get("target_date", "").strip()
        parent_id = f.get("parent_id", type=int)
        if not topic:
            errors.append("חסר נושא")
        if not text:
            errors.append("חסר תיאור משימה")
        if not contact_id or not any(c["id"] == contact_id for c in contacts):
            errors.append("חסר אחראי מרשימת אנשי הקשר של האתר")
        if status not in statuses:
            errors.append("יש לבחור סטטוס")
        if status in NEEDS_TARGET_STATUSES and not target_iso:
            errors.append("לסטטוס זה נדרש תאריך יעד")
        if target_iso:
            try:
                dt.date.fromisoformat(target_iso)
            except ValueError:
                errors.append("תאריך היעד אינו תקין")
        if parent_id and not any(t["id"] == parent_id for t in candidates):
            errors.append("המשימה שנבחרה לשיוך אינה מתאימה")
        if not errors:
            day = row.get("meeting_date") or (db().execute(
                "SELECT meeting_date FROM meetings WHERE id=?", (q["meeting_id"],)).fetchone() or [None])[0] or ""
            base = f"{day or dt.date.today().isoformat()}#{row['number']}"
            public, n = base, 2
            while db().execute("SELECT 1 FROM tasks WHERE site_id=? AND public_no=?", (q["site_id"], public)).fetchone():
                public, n = f"{base}-{n}", n + 1
            target_text = _dmy(target_iso) if target_iso else (row.get("target") or "")
            # Without a target date the task is followed up in one month.
            follow_up = None if target_iso else (dt.date.today() + dt.timedelta(days=30)).isoformat()
            cur = db().execute(
                """INSERT INTO tasks(site_id, public_no, topic_no, topic, text, assignee_text, status,
                       target_text, target_date, parent_task_id, last_meeting_id, created_at, follow_up_date, parent_manual)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (q["site_id"], public, row.get("number"), topic, text, raw, status, target_text,
                 target_iso or None, parent_id or None, q["meeting_id"], dt.date.today().isoformat(), follow_up,
                 1 if parent_id else 0))
            new_id = cur.lastrowid
            name = next(f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() for c in contacts if c["id"] == contact_id)
            db().execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,?,1)",
                         (new_id, contact_id, name))
            db().execute("INSERT INTO task_targets(task_id, target_text, meeting_id) VALUES (?,?,?)",
                         (new_id, target_text, q["meeting_id"]))
            # the protocol it came from, so the task shows "הופיעה בפרוטוקול אחד" and its protocol, like any other
            if q["meeting_id"]:
                db().execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                             "VALUES (?,?,?,?,?,?,?)", (new_id, q["meeting_id"], row.get("number"), topic, text, target_text,
                                                        dt.datetime.now().isoformat(timespec="minutes")))
            db().execute("UPDATE admin_queue SET status=? WHERE id=?", ("נוצרה משימה", qid))
            db().commit()
            return redirect(_safe_next(request.values.get("next"), back))
    values = {
        "topic": request.form.get("topic", row.get("topic") or "") if request.method == "POST" else (row.get("topic") or ""),
        "text": request.form.get("text", row.get("task") or "") if request.method == "POST" else (row.get("task") or ""),
        "contact_id": request.form.get("contact_id", type=int) if request.method == "POST" else guess,
        "status": request.form.get("status", "") if request.method == "POST" else ("פתוחה" if "פתוחה" in statuses else (statuses[0] if statuses else "")),
        "target_date": request.form.get("target_date", "") if request.method == "POST" else "",
        "parent_id": request.form.get("parent_id", type=int) if request.method == "POST" else None,
    }
    return page("השלמת פריט מהתור", """
<p>אתר: <b>{{ site['name'] }}</b> · מספר {{ row.number }} · סיבה: {{ q['reason'] }}</p>
<p class="note">כתוב בפרוטוקול: {{ raw or 'לא צוין' }} · יעד כתוב: {{ row.target or 'לא צוין' }}</p>
{% if errors %}<div class="flash">{% for e in errors %}<div>{{ e }}</div>{% endfor %}</div>{% endif %}
<form method="post"><input type="hidden" name="next" value="{{ request.values.get('next', '') }}">
<p>נושא <input name="topic" value="{{ v['topic'] }}" required></p>
<p>תיאור המשימה<br><textarea name="text" rows="3" style="width:100%" required>{{ v['text'] }}</textarea></p>
<p>אחראי <select name="contact_id" required><option value="">בחר</option>{% for c in contacts %}<option value="{{ c['id'] }}" {% if c['id'] == v['contact_id'] %}selected{% endif %}>{{ c|person }}</option>{% endfor %}</select></p>
<p>סטטוס: <b id="status-label">{{ v['status'] }}</b> <button type="button" onclick="document.getElementById('status-dlg').showModal()">בחירת סטטוס</button></p>
<input type="hidden" name="status" id="status-input" value="{{ v['status'] }}">
<dialog id="status-dlg" style="max-width:460px">
<h3>בחירת סטטוס</h3>
<div style="display:grid;gap:8px">{% for o in status_rows %}<label style="font-size:1.0625rem;padding:8px;border:1px solid #ddd;border-radius:8px;display:block"><input type="radio" name="status_pick" value="{{ o['name'] }}" {% if o['name'] == v['status'] %}checked{% endif %}> {{ o['name'] }} <span class="note">({{ o['label'] }})</span></label>{% endfor %}</div>
<p><button type="button" onclick="pickStatus()">אישור</button> <button type="button" onclick="document.getElementById('status-dlg').close()">ביטול</button></p>
</dialog>
<script>function pickStatus(){var r=document.querySelector('input[name=status_pick]:checked');if(r){document.getElementById('status-input').value=r.value;document.getElementById('status-label').textContent=r.value;}document.getElementById('status-dlg').close();}</script>
<p>תאריך יעד (חובה לסטטוס "לביצוע" ו"לתכנון") <input type="date" name="target_date" value="{{ v['target_date'] }}"></p>
{% if candidates %}<p>האם לשייך למשימה קיימת?<br>
<label><input type="radio" name="parent_id" value="" {% if not v['parent_id'] %}checked{% endif %}> לא, משימה עצמאית</label><br>
{% for t in candidates %}<label><input type="radio" name="parent_id" value="{{ t['id'] }}" {% if v['parent_id'] == t['id'] %}checked{% endif %}> כן: {{ t['public_no']|pubno }} · {{ t['text'] }}</label><br>{% endfor %}</p>{% endif %}
<button>שמור והכנס לרשומות</button>
</form>
<p><a href="{{ url_for('admin_queue') }}">חזרה לתור</a></p>
""", s=site, site=site, row=row, q=q, raw=raw, contacts=contacts, statuses=statuses, candidates=candidates,
        errors=errors, v=values, status_rows=status_rows)


def _confirm_assignment(task_id, cid):
    """The supervisor's choice: the contact is linked and confirmed, and replaces the other pending suggestions."""
    db().execute(
        "INSERT OR IGNORE INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,?,1)",
        (task_id, cid, ""))
    db().execute("UPDATE task_assignments SET confirmed=1 WHERE task_id=? AND contact_id=?", (task_id, cid))
    db().execute("DELETE FROM task_assignments WHERE task_id=? AND confirmed=0 AND contact_id<>?", (task_id, cid))
    if not db().execute("SELECT 1 FROM task_assignments WHERE task_id=? AND is_responsible=1", (task_id,)).fetchone():
        db().execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?", (task_id, cid))


@app.route("/tasks/<int:task_id>/assign", methods=["POST"])
def assign_task(task_id):
    """Assign the task to a contact chosen from the site's list (the supervisor's decision)."""
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    cid = request.form.get("contact_id", type=int)
    member = db().execute("SELECT 1 FROM memberships WHERE site_id=? AND contact_id=?",
                          (t["site_id"], cid)).fetchone() if cid else None
    if not member:
        abort(400)
    _confirm_assignment(task_id, cid)
    remember_alias(t["site_id"], cid, db().execute("SELECT assignee_text FROM tasks WHERE id=?", (task_id,)).fetchone()[0])
    db().commit()
    if request.form.get("stay") == "1":
        # from the site page: the task stays in its list and its "לטיפול" cell shows the new name
        who = ", ".join(p["name"] for p in _linked_people(t["site_id"]).get(task_id, []))
        return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]), message="המשימה שויכה.", who=who)
    return _task_reply(task_id, url_for("site_warnings", site_id=t["site_id"]), hide=True,
                       message="המשימה שויכה.")


FAST_STATUSES = ("פתוחה", "בוצע", "לידיעה")  # the site page's quick buttons; every other status is in the popup


@app.route("/tasks/<int:task_id>/target", methods=["POST"])
def task_target(task_id):
    """Supervisor sets a task's target from the site page: in N days, a date, or words such as למעקב."""
    t = _guard_task(task_id)
    days = request.form.get("in_days", type=int)
    day = (request.form.get("target_day") or "").strip()
    words = (request.form.get("target_text") or "").strip()
    if days is not None:
        if not 0 <= days <= 366:
            abort(400)
        target = (dt.date.today() + dt.timedelta(days=days)).strftime("%d.%m.%y")
    elif day:
        try:
            target = dt.date.fromisoformat(day).strftime("%d.%m.%y")  # stored the way protocols write it
        except ValueError:
            abort(400)
    elif words:
        target = words[:60]
    else:
        abort(400)
    db().execute("UPDATE tasks SET target_text=?, target_date=? WHERE id=?", (target, current_target_date(target), task_id))
    db().commit()
    return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]), message="היעד עודכן.", target=target)


@app.route("/tasks/<int:task_id>/kind", methods=["POST"])
def task_kind(task_id):
    """Correct by hand whether a task is execution or design work ('' returns it to the protocol's kind)."""
    t = _guard_task(task_id)
    kind = (request.form.get("work_kind") or "").strip()
    if kind and kind not in WORK_KINDS:
        abort(400)
    db().execute("UPDATE tasks SET work_kind=? WHERE id=?", (kind or None, task_id))
    db().commit()
    shown = kind or task_work_kinds(t["site_id"]).get(task_id, "ביצוע")
    return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]), message=f"המשימה סומנה: {shown}.")


@app.route("/tasks/<int:task_id>/defer", methods=["POST"])
def task_defer(task_id):
    """Set a task aside for later ('לטיפול בהמשך'): it stays open and returns by a date, by a construction stage
    of the site, or by both, whichever comes first."""
    t = _guard_task(task_id)
    until = (request.form.get("defer_until") or "").strip()
    stage = (request.form.get("defer_stage") or "").strip()
    if until:
        try:
            until = dt.date.fromisoformat(until).isoformat()
        except ValueError:
            abort(400)
    if stage:
        site = db().execute("SELECT * FROM sites WHERE id=?", (t["site_id"],)).fetchone()
        if stage not in site_levels_stages(site)[1]:
            abort(400)
    if not until and not stage:
        if _wants_json():
            return jsonify(ok=False, message="בחרו תאריך חזרה או שלב בנייה."), 400
        abort(400)
    db().execute("UPDATE tasks SET status=?, closed_at=NULL, defer_until=?, defer_stage=? WHERE id=?",
                 (DEFERRED_STATUS, until or None, stage or None, task_id))
    db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (task_id,))
    me = current_contact()
    who = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() if me else ""
    log_task_status(task_id, DEFERRED_STATUS, f"{defer_label(until, stage)}, על ידי {who or 'לא צוין'}")
    db().commit()
    return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]),
                       message=f"המשימה סומנה לטיפול בהמשך ({defer_label(until, stage)}).")


def defer_label(until, stage):
    """'חוזרת ב-dd.mm.yy או בשלב X' for a task set aside for later."""
    parts = []
    if until:
        parts.append("ב-" + _ddmmyy(until))
    if stage:
        parts.append("בשלב " + stage)
    return "חוזרת " + " או ".join(parts) if parts else "בלי מועד חזרה"


def reached_stages(site_id):
    """Construction stages that have started somewhere on the site (any floor in progress or done)."""
    return {r[0] for r in db().execute(
        "SELECT DISTINCT stage FROM stage_status WHERE site_id=? AND status IN ('בביצוע', 'הושלם')", (site_id,))}


def deferred_due(task, today, stages):
    """A task set aside for later is due again when its date arrives or its stage starts, whichever first.
    Set aside with neither (from the status list), it counts as due, so it is not forgotten."""
    if task["status"] != DEFERRED_STATUS:
        return False
    until, stage = task["defer_until"], task["defer_stage"]
    if not until and not stage:
        return True
    return bool((until and until <= today) or (stage and stage in stages))


def untreated_after(site_id):
    """How many protocols of a task's kind may pass without mentioning it before it counts as untreated."""
    row = db().execute("SELECT value FROM app_settings WHERE key=?", (f"untreated_after:{site_id}",)).fetchone()
    try:
        n = int(row["value"]) if row else UNTREATED_AFTER_DEFAULT
    except (TypeError, ValueError):
        n = UNTREATED_AFTER_DEFAULT
    return min(max(n, 1), 12)


def untreated_since(site_id, tasks):
    """{task_id: protocols since its last mention} for open tasks that the last N published protocols of their
    kind did not mention. Such a task is never closed: it stays open, chained to its topic, and is raised."""
    n = untreated_after(site_id)
    meetings = db().execute("SELECT id, kind FROM meetings WHERE site_id=? AND status='published' "
                            "ORDER BY meeting_date, published_at, id", (site_id,)).fetchall()
    rank = {r["id"]: (i, norm_kind(r["kind"])) for i, r in enumerate(meetings)}
    last = {}
    for tid, mid in db().execute(
            "SELECT o.task_id, o.meeting_id FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
            "WHERE m.site_id=? AND m.status='published'", (site_id,)).fetchall():
        if mid in rank and (tid not in last or rank[mid][0] > rank[last[tid]][0]):
            last[tid] = mid
    out = {}
    for t in tasks:
        mid = last.get(t["id"])
        if mid is None:
            continue  # never in a published protocol (added by hand): nothing to measure
        i, kind = rank[mid]
        since = sum(1 for j, k in rank.values() if k == kind and j > i)
        if since >= n:
            out[t["id"]] = since
    return out


def _guard_task(task_id):
    """The task's row, for a change only a task manager may make (404 if missing, 403 otherwise)."""
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    return t


@app.route("/tasks/<int:task_id>/print-flag", methods=["POST"])
def task_print_flag(task_id):
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    db().execute("UPDATE tasks SET print_flag=CASE WHEN print_flag=1 THEN 0 ELSE 1 END WHERE id=?", (task_id,))
    db().commit()
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"])))


DASHBOARD_PIN_LIMIT = 10  # most tasks the dashboard shows as urgent


@app.route("/tasks/<int:task_id>/dash-flag", methods=["POST"])
def task_dash_flag(task_id):
    """Supervisor picks a task from the search results to show on the dashboard, up to DASHBOARD_PIN_LIMIT."""
    t = db().execute("SELECT site_id, dash_flag FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    back = _safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"]))
    if not t["dash_flag"]:
        n = db().execute("SELECT COUNT(*) FROM tasks WHERE site_id=? AND dash_flag=1", (t["site_id"],)).fetchone()[0]
        if n >= DASHBOARD_PIN_LIMIT:
            flash(f"בלוח הבקרה כבר מוצגות {DASHBOARD_PIN_LIMIT} משימות. הסירו אחת כדי להוסיף.")
            return redirect(back)
    db().execute("UPDATE tasks SET dash_flag=CASE WHEN dash_flag=1 THEN 0 ELSE 1 END WHERE id=?", (task_id,))
    db().commit()
    return redirect(back)


@app.route("/tasks/<int:task_id>/cancel", methods=["POST"])
def task_cancel(task_id):
    """'Delete' from the list: the task is set to בוטלה and kept in the database, so it can be restored."""
    t = db().execute("SELECT site_id, status FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    if t["status"] != "בוטלה":
        db().execute("UPDATE tasks SET status='בוטלה' WHERE id=?", (task_id,))
        log_task_status(task_id, "בוטלה", "בוטלה מרשימת המשימות")
        db().commit()
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"])))


@app.route("/sites/<int:site_id>/task-desk")
def task_desk(site_id):
    """The site's control panel for open tasks: every change to a task is made from here.
    Readers see the list; people with edit permission see the actions."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    manage = is_task_manager(me, site_id)
    sup = is_supervisor(me, site_id)
    rows = db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND COALESCE(status,'') NOT IN ('בוצע','בוטלה') "
        "ORDER BY COALESCE(target_date,'9999-12-31'), id", (site_id,)).fetchall()
    return page("לוח טיפול במשימות - " + s["name"], """
<p class="subnav"><a href="{{ url_for('assignments', site_id=s['id']) }}">שיוך משימות</a></p>
<p class="note">{{ rows|length }} משימות פתוחות. {% if not manage %}צפייה בלבד: אין לך הרשאת עריכה באתר.{% endif %}</p>
<table class="cards"><tr><th>פתיחה</th><th>משימה</th><th>לטיפול</th><th>יעד</th><th>סטטוס</th><th>פעולות</th></tr>
{% for t in rows %}
<tr style="{{ 'opacity:.6' if t['status'] in ('לידיעה',) else '' }}">
<td data-label="פתיחה"><b>{{ t['public_no']|pubno }}</b></td>
<td data-label="משימה">{{ t['topic'] or '' }}<br>{{ t['text'] or '' }}{% if t['parent_task_id'] %} <span class="pill">תת-משימה</span>{% endif %}</td>
<td data-label="לטיפול">{{ t['assignee_text'] or '' }}</td>
<td data-label="יעד">{{ t['target_text'] or '' }}</td>
<td data-label="סטטוס">
{% if manage %}<form method="post" action="{{ url_for('task_status', task_id=t['id']) }}" style="margin:0">
<input type="hidden" name="next" value="{{ request.full_path }}">
<select name="status">{% for st in statuses %}<option value="{{ st }}" {% if st == t['status'] %}selected{% endif %}>{{ st }}</option>{% endfor %}</select>
<button>שמור</button></form>
{% else %}{{ t['status'] or '' }}{% endif %}
</td>
<td data-label="פעולות">
{% if manage %}
<a href="{{ url_for('task_edit', task_id=t['id'], next=request.full_path) }}">עריכה</a>
· <a href="{{ url_for('assignments', site_id=s['id']) }}">שיוך</a>
<form method="post" action="{{ url_for('task_print_flag', task_id=t['id']) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button style="background:none;border:none;color:#5B2C91;padding:0">{{ 'בטל הדפסה' if t['print_flag'] else 'להדפסה' }}</button></form>
<form method="post" action="{{ url_for('task_dash_flag', task_id=t['id']) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button style="background:none;border:none;color:#8A4B00;padding:0">{{ 'הסר מדחוף' if t['dash_flag'] else 'דחוף' }}</button></form>
{% if t['parent_task_id'] and sup %}<form method="post" action="{{ url_for('task_release', task_id=t['id']) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button style="background:none;border:none;color:#5B2C91;padding:0">שחרר</button></form>{% endif %}
<form method="post" action="{{ url_for('task_cancel', task_id=t['id']) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button onclick="return confirm('למחוק את המשימה מהרשימה?')" style="background:none;border:none;color:#B00020;padding:0">מחק</button></form>
{% endif %}
</td></tr>
{% else %}<tr><td colspan="6">אין משימות פתוחות.</td></tr>{% endfor %}
</table>
""", s=s, rows=rows, manage=manage, sup=sup, statuses=task_status_names())


@app.route("/tasks/<int:task_id>/release", methods=["POST"])
def task_release(task_id):
    """Release a sub-task from its head task. Only the site supervisor (or an admin) may do it.
    The task keeps its own text, status and person, and becomes a task of its own. parent_manual=1
    keeps the automatic grouping from linking it again."""
    t = db().execute("SELECT site_id, parent_task_id, status FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_supervisor(current_contact(), t["site_id"]):
        abort(403)
    if t["parent_task_id"]:
        db().execute("UPDATE tasks SET parent_task_id=NULL, parent_manual=1 WHERE id=?", (task_id,))
        log_task_status(task_id, t["status"], "שוחררה מתת-משימה")
        db().commit()
    if _wants_json():
        # the site page removes the sub-task line in place, so the person keeps their place on the page
        return jsonify(ok=True, released=True, message="תת-המשימה שוחררה והפכה למשימה עצמאית.")
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"])))


@app.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
def task_edit(task_id):
    """Supervisor edits a task's wording, topic, target, responsible and status. Every save is logged."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    back = _safe_next(request.values.get("next"), url_for("site_view", site_id=t["site_id"]))
    if request.method == "POST":
        text = (request.form.get("text") or "").strip()
        status = request.form.get("status") or ""
        if not text or status not in task_status_names():
            abort(400)
        topic = (request.form.get("topic") or "").strip()
        target = (request.form.get("target_text") or "").strip()
        day = (request.form.get("target_day") or "").strip()
        if day and day != (t["target_date"] or ""):
            # a date picked in the calendar wins over the words; it is stored the way protocols write it
            try:
                target = dt.date.fromisoformat(day).strftime("%d.%m.%y")
            except ValueError:
                abort(400)
        who = (request.form.get("assignee_text") or "").strip()
        # the date that drives "overdue" always follows the target as now written
        db().execute("UPDATE tasks SET topic=?, text=?, target_text=?, target_date=?, assignee_text=?, status=? WHERE id=?",
                     (topic, text, target, current_target_date(target), who, status, task_id))
        if status in CLOSED_STATUSES and status != t["status"]:
            db().execute("UPDATE tasks SET closed_at=? WHERE id=?", (dt.date.today().isoformat(), task_id))
        elif status not in CLOSED_STATUSES:
            db().execute("UPDATE tasks SET closed_at=NULL WHERE id=?", (task_id,))  # reopened: no close date
        log_task_status(task_id, status, "עריכה ידנית")
        db().commit()
        return redirect(back)
    return page("עריכת משימה", """
<style>.eform{display:grid;gap:14px;max-width:760px}.eform label{display:flex;flex-direction:column;gap:4px;font-weight:600}
.eform .two{display:grid;grid-template-columns:repeat(auto-fit,minmax(13.75rem,1fr));gap:14px}.eform .acts{display:flex;gap:10px;align-items:center}</style>
<form method="post" action="{{ url_for('task_edit', task_id=t['id']) }}" class="eform">
<input type="hidden" name="next" value="{{ back }}">
<div class="two"><label>נושא <input name="topic" value="{{ t['topic'] or '' }}"></label>
<label>סטטוס <select name="status">{% for o in options %}<option {% if o == t['status'] %}selected{% endif %}>{{ o }}</option>{% endfor %}</select></label></div>
<label>משימה <textarea name="text" rows="5">{{ t['text'] or '' }}</textarea></label>
<div class="two"><label>תאריך יעד <input type="date" name="target_day" value="{{ t['target_date'] or '' }}"></label>
<label>או יעד במילים <input name="target_text" list="target-words" value="{{ t['target_text'] or '' }}"></label></div>
<datalist id="target-words"><option value="מיידי"><option value="למעקב"><option value="החלטה"><option value="לידיעה"></datalist>
<label>לטיפול <input name="assignee_text" value="{{ t['assignee_text'] or '' }}"></label>
<div class="acts"><button class="primary">שמירה</button><a href="{{ back }}">ביטול</a></div></form>
""", t=t, back=back, options=task_status_names())


@app.route("/task-statuses", methods=["GET", "POST"])
def task_statuses_view():
    """Administrator only (not in SECTION_OF). Adds a status tasks can use. Only open or info kinds:
    the closing statuses are fixed in the code (CLOSED_STATUSES)."""
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        kind = request.form.get("kind") or ""
        if not name or kind not in ("open", "info"):
            abort(400)
        nxt = db().execute("SELECT COALESCE(MAX(sort), 0) + 1 FROM task_status_options").fetchone()[0]
        db().execute("INSERT OR IGNORE INTO task_status_options(name, kind, sort) VALUES (?,?,?)", (name, kind, nxt))
        db().commit()
        return redirect(url_for("task_statuses_view"))
    rows = db().execute("SELECT name, kind FROM task_status_options ORDER BY sort").fetchall()
    return page("סטטוסים של משימות", """
<p><a href="javascript:history.back()">חזרה</a></p>
<table class="cards"><tr><th>סטטוס</th><th>סוג</th></tr>
{% for r in rows %}<tr><td data-label="סטטוס">{{ r['name'] }}</td><td data-label="סוג">{{ {'open': 'פעילה', 'info': 'לידיעה', 'closed': 'סגורה'}.get(r['kind'], r['kind']) }}</td></tr>{% endfor %}</table>
<h3>סטטוס חדש</h3>
<form method="post"><input name="name" placeholder="שם הסטטוס" required>
<select name="kind"><option value="open">פעילה (מופיעה למעלה)</option><option value="info">לידיעה</option></select>
<button>הוספה</button></form>
<p class="note">סטטוסים שסוגרים משימה נקבעים בקוד ואינם ניתנים להוספה כאן.</p>""", rows=rows)


def _meeting_day(text):
    """A meeting date as a date object, or None. Accepts dd.mm.yy, dd.mm.yyyy and yyyy-mm-dd."""
    for fmt in ("%d.%m.%y", "%d.%m.%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime((text or "").strip(), fmt).date()
        except ValueError:
            continue
    return None


@app.route("/sites/<int:site_id>/meetings")
def meetings_index(site_id):
    """Index of the summaries (protocols) that reached the site: date, kind, source name, status, rows.
    Search by text (kind or source name) and by date range. Read only."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    q = (request.args.get("q") or "").strip()
    d_from = _meeting_day(request.args.get("from"))
    d_to = _meeting_day(request.args.get("to"))
    rows = []
    for m in db().execute("SELECT * FROM meetings WHERE site_id=?", (site_id,)).fetchall():
        day = _meeting_day(m["meeting_date"])
        if q and q not in ((m["kind"] or "") + " " + (m["source_name"] or "")):
            continue
        if d_from and (day is None or day < d_from):
            continue
        if d_to and (day is None or day > d_to):
            continue
        try:
            count = len(json.loads(m["staged_rows"] or "[]"))
        except (ValueError, TypeError):
            count = 0
        rows.append({"id": m["id"], "day": day, "date_text": m["meeting_date"] or "", "kind": m["kind"] or "",
                     "source": m["source_name"] or "", "status": m["status"] or "", "count": count,
                     "recipients": m["recipients"] or ""})
    rows.sort(key=lambda r: (r["day"] is None, r["day"] or dt.date.min), reverse=True)
    return page("סיכומי פגישות - " + s["name"], """
<p class="note">כל הסיכומים שהגיעו לאתר. ניתן לחפש לפי טקסט (סוג או שם מקור) ולפי טווח תאריכים. עמודת הנמענים מתמלאת מכותרות To ו-Cc של המייל בזמן הקליטה.</p>
<form method="get" style="margin:8px 0">
חיפוש: <input name="q" value="{{ q }}" maxlength="200"> מתאריך: <input name="from" value="{{ request.args.get('from','') }}" placeholder="dd.mm.yy">
עד תאריך: <input name="to" value="{{ request.args.get('to','') }}" placeholder="dd.mm.yy"> <button>חיפוש</button></form>
<p class="note">נמצאו {{ rows|length }} סיכומים.</p>
<table><tr><th>תאריך</th><th>סוג</th><th>שם מקור</th><th>סטטוס</th><th>שורות</th><th>משתתפים / מכותבים</th></tr>
{% for r in rows %}<tr><td>{{ r['date_text'] }}</td><td>{{ r['kind'] }}</td><td>{{ r['source'] }}</td>
<td>{{ r['status'] }}</td><td>{{ r['count'] }}</td><td>{{ r['recipients'] or 'לא נשמר' }}</td></tr>
{% else %}<tr><td colspan="6">לא נמצאו סיכומים</td></tr>{% endfor %}</table>
""", rows=rows, q=q)


def _site_phrases():
    """Site name -> [site name, mail keyword]. A subject belongs to a site when it holds either one;
    the same rule decides the site in mail intake (site_for_subject)."""
    return {r["name"]: [p for p in (r["name"], r["mail_keyword"]) if (p or "").strip()]
            for r in db().execute("SELECT name, mail_keyword FROM sites").fetchall()}


def site_for_subject(subject):
    """(site row or None, how many sites matched). A subject matches a site when it contains the site's
    name or its mail keyword (spaces collapsed). Two or more sites is never guessed."""
    norm = " ".join((subject or "").split())
    matches = []
    for site in db().execute("SELECT id, name, mail_keyword FROM sites").fetchall():
        phrases = [" ".join((p or "").split()) for p in (site["name"], site["mail_keyword"])]
        if any(p and p in norm for p in phrases):
            matches.append(site)
    return (matches[0] if len(matches) == 1 else None), len(matches)


def other_site_named(site_id, *texts):
    """The other site a protocol's title or file name names ('בית העמודים : סיכום פגישה' on הלל הזקן 14),
    when it names exactly one other site and not this one. None otherwise."""
    norm = " ".join(" ".join(t or "" for t in texts).split())
    if not norm:
        return None
    hits = []
    for site in db().execute("SELECT id, name, mail_keyword FROM sites").fetchall():
        phrases = [" ".join((p or "").split()) for p in (site["name"], site["mail_keyword"])]
        if any(p and p in norm for p in phrases):
            hits.append(site)
    if any(h["id"] == site_id for h in hits) or len(hits) != 1:
        return None
    return hits[0]


def misfiled_meetings(site_id=None):
    """Protocols filed under a site while their title or file name names another site: [(meeting, other site)]."""
    rows = db().execute("SELECT * FROM meetings" + (" WHERE site_id=?" if site_id else "") + " ORDER BY meeting_date, id",
                        (site_id,) if site_id else ()).fetchall()
    return [(m, o) for m in rows for o in [other_site_named(m["site_id"], m["title"], m["source_name"])] if o is not None]


def role_map_plan():
    """Memberships, on all sites, whose role name stands for a fixed role: one row each, with the proposal."""
    names = {r[0]: r[1] for r in db().execute("SELECT id, name FROM sites")}
    out = []
    for r in db().execute(
            """SELECT m.id, m.site_id, m.contact_id, m.site_role, c.first_name, c.last_name, c.org, c.role
               FROM memberships m JOIN contacts c ON c.id = m.contact_id ORDER BY m.site_id, c.first_name, c.last_name""").fetchall():
        fixed, ambiguous = fixed_role(r["site_role"])
        from_card = False
        if not fixed and r["site_role"] not in EDIT_ROLES:
            # the role written on the person's contact card (the contacts list) when the site role says nothing more
            card = ROLE_ALIASES.get((r["role"] or "").strip(), (r["role"] or "").strip())
            fixed, ambiguous = fixed_role(card) if card not in ROLE_READ else (card, False)
            from_card = bool(fixed)
        if not fixed or fixed == r["site_role"]:
            continue
        out.append({"id": r["id"], "from_card": from_card, "edit": fixed in EDIT_ROLES, "site": names.get(r["site_id"], ""), "site_id": r["site_id"], "contact_id": r["contact_id"],
                    "name": f"{r['first_name'] or ''} {r['last_name'] or ''}".strip(), "org": r["org"] or "",
                    "card_role": r["role"] or "", "current": r["site_role"], "to": fixed, "ambiguous": ambiguous,
                    "gets": sorted(SECTION_NAMES[k] for k in ROLE_READ.get(fixed, set())),
                    "had": sorted(SECTION_NAMES[k] for k in role_sections(r["site_role"], site_id=r["site_id"]))})
    return out


SECTION_NAMES = dict(SECTION_LABELS)


@app.route("/admin/role-map", methods=["GET", "POST"])
def role_map_view():
    """Administrator: move free-text role names to the fixed roles, after seeing every change on all sites.
    Nothing changes before the approval, and only the rows left marked."""
    if not current_contact()["is_admin"]:
        abort(403)
    plan = role_map_plan()
    if request.method == "POST":
        picked = set(request.form.getlist("pick", type=int))
        done = 0
        for row in plan:
            if row["id"] not in picked:
                continue
            to = request.form.get(f"to_{row['id']}") or row["to"]
            if to not in (PM_DEV, PM_CON) and to != row["to"]:
                continue  # only the two project-manager sides may be chosen instead of the proposal
            d = db()
            if d.execute("SELECT 1 FROM memberships WHERE site_id=? AND contact_id=? AND site_role=?",
                         (row["site_id"], row["contact_id"], to)).fetchone():
                d.execute("DELETE FROM memberships WHERE id=?", (row["id"],))
            else:
                d.execute("UPDATE memberships SET site_role=? WHERE id=?", (to, row["id"]))
            if not row["card_role"]:  # the written profession stays on the person's card
                d.execute("UPDATE contacts SET role=? WHERE id=?", (row["current"], row["contact_id"]))
            audit(row["site_id"], "שינוי תפקיד", f"{row['name']}: {row['current']} ← {to}")
            done += 1
        db().commit()
        flash(f"עודכנו {done} תפקידים." if done else "לא סומן אף תפקיד לעדכון.")
        return redirect(url_for("role_map_view"))
    return page("מיפוי תפקידים לתפקידים קבועים", """
<p class="note">שמות תפקיד שנכתבו בחופשיות (אדריכל, יועץ חשמל, מנהל פרויקט…) מקבלים היום רק צפייה במשימות. כאן רואים, בכל האתרים,
לאיזה תפקיד קבוע כל אחד יעבור ומה ישתנה לו. ההצעה נלקחת מהתפקיד באתר, ואם הוא לא אומר יותר, מהתפקיד שבכרטיס איש הקשר (רשימת אנשי הקשר). זו תצוגה מקדימה: לא נשמר דבר עד האישור, ורק השורות המסומנות. שם המקצוע נשמר בכרטיס האיש.</p>
<p class="note"><b>מנהל פרויקט (יזם)</b> רואה כמו המפקח, רק באתרים שבהם יש לו את התפקיד (בשלב הזה רק המפקח עורך ומאשר). <b>מנהל פרויקט (קבלן)</b> ו<b>מנהל עבודה</b> רואים כמו הקבלן. כשלא כתוב מטעם מי, יש לבחור.</p>
{% if plan %}<form method="post"><table class="cards"><tr><th>עדכון</th><th>אתר</th><th>שם</th><th>תפקיד היום</th><th>יעבור ל</th><th>רואה היום</th><th>יראה</th></tr>
{% for r in plan %}<tr><td data-label="עדכון"><input type="checkbox" name="pick" value="{{ r.id }}"{% if not r.edit %} checked{% endif %} aria-label="עדכון {{ r.name }}"></td>
<td data-label="אתר">{{ r.site }}</td><td data-label="שם">{{ r.name }}{% if r.org %}<div class="note">{{ r.org }}</div>{% endif %}</td>
<td data-label="תפקיד היום">{{ r.current }}{% if r.from_card %}<div class="note">בכרטיס: {{ r.card_role }}</div>{% endif %}</td>
<td data-label="יעבור ל">{% if r.ambiguous %}<select name="to_{{ r.id }}" aria-label="מטעם מי"><option>{{ pm_dev }}</option><option>{{ pm_con }}</option></select><div class="note raised">לא כתוב מטעם מי: בחר</div>{% else %}<b>{{ r.to }}</b>{% endif %}{% if r.edit %}<div class="note raised">נותן הרשאת עריכה: לא מסומן מראש</div>{% endif %}</td>
<td data-label="רואה היום">{{ r.had|join(', ') }}</td><td data-label="יראה">{{ r.gets|join(', ') }}</td></tr>{% endfor %}</table>
<p><button class="primary">אישור ועדכון השורות המסומנות</button></p></form>
{% else %}<p>כל התפקידים כבר קבועים. אין מה למפות.</p>{% endif %}
""", plan=plan, pm_dev=PM_DEV, pm_con=PM_CON)


@app.route("/admin/misfiled-protocols")
def misfiled_protocols():
    """Admin check: protocols whose title names another site than the one they were filed under."""
    if not current_contact()["is_admin"]:
        abort(403)
    rows = misfiled_meetings()
    names = {r["id"]: r["name"] for r in db().execute("SELECT id, name FROM sites").fetchall()}
    tasks = {m["id"]: db().execute("SELECT COUNT(DISTINCT task_id) FROM task_occurrences WHERE meeting_id=?", (m["id"],)).fetchone()[0]
             for m, _ in rows}
    return page("פרוטוקולים שנראים שייכים לאתר אחר", """
<p class="note">פרוטוקולים שנקלטו לאתר אחד, אבל שורת הנושא או שם הקובץ שלהם מזכירים אתר אחר. המשימות שלהם מופיעות באתר שאליו נקלטו.</p>
<table class="cards"><tr><th>נקלט לאתר</th><th>הכותרת מזכירה</th><th>פרוטוקול</th><th>תאריך</th><th>מצב</th><th>משימות</th></tr>
{% for m, o in rows %}<tr><td data-label="נקלט לאתר">{{ names[m['site_id']] }}</td><td data-label="הכותרת מזכירה"><b>{{ o['name'] }}</b></td>
<td data-label="פרוטוקול"><a href="{{ url_for('meeting_review', meeting_id=m['id']) if m['status'] != 'published' else url_for('meeting_view', meeting_id=m['id']) }}">{{ protocol_title(m) }}</a></td>
<td data-label="תאריך">{{ m['meeting_date'] or '' }}</td><td data-label="מצב">{{ 'פורסם' if m['status'] == 'published' else 'טיוטה' }}</td><td data-label="משימות">{{ tasks[m['id']] }}</td></tr>
{% else %}<tr><td colspan="6">לא נמצאו פרוטוקולים כאלה.</td></tr>{% endfor %}</table>
""", rows=rows, names=names, tasks=tasks)


def _gmail_check_page(title, note, scan):
    """Shared page for the dry run: lists the mail rows that scan() returns. Writes nothing."""
    import gmail_reader  # imported here so the app still starts if Gmail is not configured
    try:
        rows = scan(gmail_reader)
    except Exception as exc:  # show the failure plainly instead of a server error page
        return page(title, "<p>הבדיקה נכשלה: {{ err }}</p>", err=str(exc))
    return page(title, """
<p class="note">""" + note + """</p>
<table><tr><th>תאריך</th><th>כותרת</th><th>שויך לאתר</th><th>נמענים</th><th>קבצים מצורפים</th></tr>
{% for r in rows %}<tr><td>{{ r['date'] }}</td><td>{{ r['subject'] }}</td>
<td>{{ r['site'] or 'לא שויך' }}</td><td>{{ r['to'] }}{% if r['cc'] %} | עותק: {{ r['cc'] }}{% endif %}</td>
<td>{{ r['attachments']|map(attribute='name')|join(', ') }}</td></tr>
{% else %}<tr><td colspan="5">לא נמצאו הודעות</td></tr>{% endfor %}</table>
""", rows=rows)


@app.route("/gmail-check")
def gmail_check():
    """Dry run (admin only), general view: all recent mail and the site each subject belongs to. Writes nothing."""
    me = current_contact()
    if not me or not me["is_admin"]:
        abort(403)
    return _gmail_check_page("בדיקת Gmail (ללא שינוי)",
                             "הודעות מ-14 הימים האחרונים, והאתר שאליו כל כותרת משויכת. לא נקלט דבר.",
                             lambda gr: gr.scan_for_sites(_site_phrases()))


@app.route("/sites/<int:site_id>/gmail-check")
def site_gmail_check(site_id):
    """Dry run (admin only), one site: only the recent mail whose subject routes to this site. Writes nothing."""
    me = current_contact()
    if not me or not me["is_admin"]:
        abort(403)
    s = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    return _gmail_check_page("בדיקת Gmail - " + s["name"],
                             "הודעות מ-14 הימים האחרונים ששויכו לאתר הזה. לא נקלט דבר.",
                             lambda gr: [r for r in gr.scan_for_sites(_site_phrases()) if r["site"] == s["name"]])


@app.route("/sites/<int:site_id>/print")
def site_print(site_id):
    """Printable list of the tasks marked for printing."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = db().execute("SELECT * FROM tasks WHERE site_id=? AND print_flag=1 ORDER BY public_no",
                        (site_id,)).fetchall()
    return page("להדפסה - " + s["name"], """
<style>@media print { header, .noprint { display: none !important; } main { padding: 0; } }</style>
<p class="noprint"><button onclick="window.print()">הדפסה</button>
<form method="post" action="{{ url_for('site_print_clear', site_id=s['id']) }}" style="display:inline">
<button onclick="return confirm('לבטל את כל הסימונים להדפסה?')">ביטול כל הסימונים</button></form></p>
<h3>משימות להדפסה ({{ rows|length }})</h3>
<table><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th>לטיפול (כפי שכתוב)</th><th>יעד</th><th>סטטוס</th></tr>
{% for t in rows %}<tr><td>{{ t['public_no']|pubno }}</td><td>{{ t['topic'] or '' }}</td><td>{{ t['text'] }}</td>
<td>{{ t['assignee_text'] or '' }}</td><td>{{ t['target_text'] or '' }}</td><td>{{ t['status'] }}</td></tr>
{% else %}<tr><td colspan="6">לא סומנו משימות להדפסה</td></tr>{% endfor %}</table>
""", rows=rows, s=s, url_for=url_for)


@app.route("/sites/<int:site_id>/print/clear", methods=["POST"])
def site_print_clear(site_id):
    db().execute("UPDATE tasks SET print_flag=0 WHERE site_id=?", (site_id,))
    db().commit()
    return redirect(url_for("site_print", site_id=site_id))


PDF_SECTIONS = [  # status group -> section title, in the order they appear in the file
    ("open", "משימות פתוחות"), ("info", "לידיעה"), ("decision", "החלטות"),
    ("done", "בוצעו"), ("cancel", "בוטלו"),
]


def _pdf_group(status):
    if status == "לידיעה":
        return "info"
    if status == "החלטה":
        return "decision"
    if status == "בוצע":
        return "done"
    if status == "בוטלה":
        return "cancel"
    return "open"


def task_bundles(site_id):
    """task id -> the summaries (bundles) it was saved in: [{id, title}], newest first."""
    out = {}
    for x in db().execute("SELECT id, title, rows FROM topic_summaries WHERE site_id=? ORDER BY created_at DESC, id DESC",
                          (site_id,)).fetchall():
        for r in json.loads(x["rows"] or "[]"):
            if r.get("task_id"):
                out.setdefault(r["task_id"], []).append({"id": x["id"], "title": x["title"]})
    return out


@app.route("/sites/<int:site_id>/summaries/<int:summary_id>")
def topic_summary_view(site_id, summary_id):
    """One bundle: the tasks saved together, as they are today (status, responsible), beside the PDF as saved."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    x = db().execute("SELECT * FROM topic_summaries WHERE id=? AND site_id=?", (summary_id, site_id)).fetchone() or abort(404)
    saved = json.loads(x["rows"] or "[]")
    ids = [r["task_id"] for r in saved if r.get("task_id")]
    now = {t["id"]: t for t in db().execute(
        f"SELECT * FROM tasks WHERE site_id=? AND id IN ({','.join('?' * len(ids)) or 'NULL'})", (site_id, *ids)).fetchall()}
    people = _linked_people(site_id)
    rows = []
    for r in saved:
        t = now.get(r.get("task_id"))
        rows.append({"saved": r, "t": t,
                     "who": ", ".join(p["name"] for p in people.get(t["id"], []) if p["name"]) or (t["assignee_text"] or "") if t else r.get("people", "")})
    open_n = sum(1 for r in rows if r["t"] is not None and r["t"]["status"] not in CLOSED_STATUSES)
    return page(x["title"], """
<p class="subnav"><a href="{{ url_for('topic_summaries_view', site_id=s['id']) }}">כל הסיכומים</a><a href="{{ url_for('topic_summary_pdf', site_id=s['id'], summary_id=x['id']) }}" download>הורדת PDF (כפי שנשמר)</a></p>
<p class="note">מקבץ של {{ rows|length }} משימות, נשמר {{ x['created_at'][:10]|ddmmyy }}{% if x['created_by'] %} על ידי {{ x['created_by'] }}{% endif %}. המשימות נשארות נפרדות; כאן רואים את המצב שלהן היום. {{ open_n }} עדיין פתוחות.</p>
<table class="cards"><tr><th>מס'</th><th>נושא</th><th>משימה</th><th>אחראי</th><th>סטטוס היום</th></tr>
{% for r in rows %}<tr><td data-label="מס'">{{ r.saved['no'] }}</td><td data-label="נושא">{{ r.saved['topic'] }}</td>
<td data-label="משימה" style="width:100%">{{ r.t['text'] if r.t else r.saved['text'] }}{% if r.t and r.t['text'] != r.saved['text'] %}<div class="note">בנוסח שנשמר: {{ r.saved['text'] }}</div>{% endif %}</td>
<td data-label="אחראי">{{ r.who }}</td>
<td data-label="סטטוס היום">{% if r.t %}<span class="pill {{ sclass.get(r.t['status'], '') }}">{{ r.t['status'] }}</span>{% else %}<span class="note">המשימה כבר לא קיימת</span>{% endif %}</td></tr>{% endfor %}</table>
""", s=s, x=x, rows=rows, open_n=open_n, sclass=STATUS_CLASS)


def topic_summaries_latest(site_id, n=10):
    return db().execute("SELECT id, title, created_at, created_by, rows FROM topic_summaries WHERE site_id=? "
                        "ORDER BY created_at DESC, id DESC LIMIT ?", (site_id, n)).fetchall()


@app.route("/sites/<int:site_id>/summaries", methods=["GET", "POST"])
def topic_summaries_view(site_id):
    """Topic summaries: the items checked on the topic page, kept as a document under a title, each exported as PDF.
    The wording is frozen as it was on the day of saving. Saving and deleting: the supervisor (task managers)."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    manage = is_task_manager(me, site_id)
    if request.method == "POST":
        if not manage:
            abort(403)
        if request.form.get("action") == "delete":
            sid = request.form.get("summary_id", type=int)
            row = db().execute("SELECT title FROM topic_summaries WHERE id=? AND site_id=?", (sid, site_id)).fetchone()
            if row:
                db().execute("DELETE FROM topic_summaries WHERE id=?", (sid,))
                audit(site_id, "מחיקת סיכום", row["title"])
                db().commit()
                flash(f"הסיכום \"{row['title']}\" נמחק.")
            return redirect(url_for("topic_summaries_view", site_id=site_id))
        title = (request.form.get("summary_title") or "").strip().strip("-– ").strip()[:200]
        ids = [int(x) for x in request.form.getlist("task") if x.isdigit()]
        tasks = db().execute(f"SELECT * FROM tasks WHERE site_id=? AND id IN ({','.join('?' * len(ids)) or 'NULL'})",
                             (site_id, *ids)).fetchall() if ids else []
        if not title or not tasks:
            flash("לא נשמר: צריך כותרת וסעיף מסומן אחד לפחות.")
            return redirect(url_for("topic_model_view", site_id=site_id) + "#split")
        people = _linked_people(site_id)
        rows = []
        for t in sorted(tasks, key=lambda t: (t["created_at"] or "", t["id"])):
            names = ", ".join(p["name"] for p in people.get(t["id"], []) if p["name"])
            rows.append({"no": task_label(t, site_id), "date": _ddmmyy_dot(t["created_at"][:10]) if t["created_at"] else "",
                         "topic": clean_topic(t["topic"]) or "", "text": t["text"] or "",
                         "people": names or (t["assignee_text"] or ""), "status": t["status"] or "", "task_id": t["id"],
                         "target": (t["target_text"] or "").strip() or (_ddmmyy_dot(t["target_date"]) if t["target_date"] else "")})
        who = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]
        cur = db().execute("INSERT INTO topic_summaries(site_id, title, created_at, created_by, rows) VALUES (?,?,?,?,?)",
                           (site_id, title, dt.datetime.now().isoformat(timespec="minutes"), who,
                            json.dumps(rows, ensure_ascii=False)))
        audit(site_id, "שמירת סיכום", f"{title}: {len(rows)} סעיפים")
        db().commit()
        flash(f"הסיכום \"{title}\" נשמר עם {len(rows)} סעיפים.")
        return redirect(url_for("topic_summaries_view", site_id=site_id, new=cur.lastrowid))
    items = db().execute("SELECT * FROM topic_summaries WHERE site_id=? ORDER BY created_at DESC, id DESC", (site_id,)).fetchall()
    return page("סיכומי נושא", """
<p class="note">סעיפים שסומנו במסך <a href="{{ url_for('topic_model_view', site_id=s['id']) }}">זיהוי נושאים</a> ונשמרו כמסמך עם כותרת.
הנוסח נשמר כפי שהיה ביום השמירה. כל סיכום יוצא כקובץ PDF.</p>
{% if items %}<table class="cards"><tr><th>כותרת</th><th>נשמר</th><th>סעיפים</th><th>קובץ</th>{% if manage %}<th></th>{% endif %}</tr>
{% for x in items %}<tr{% if x['id'] == new %} style="background:#FFF8E1"{% endif %}><td data-label="כותרת"><a href="{{ url_for('topic_summary_view', site_id=s['id'], summary_id=x['id']) }}"><b>{{ x['title'] }}</b></a></td>
<td data-label="נשמר">{{ x['created_at'][:10]|ddmmyy }}{% if x['created_by'] %} · {{ x['created_by'] }}{% endif %}</td>
<td data-label="סעיפים">{{ counts[x['id']] }}</td>
<td data-label="קובץ"><a href="{{ url_for('topic_summary_pdf', site_id=s['id'], summary_id=x['id']) }}" download>הורדת PDF</a></td>
{% if manage %}<td><form method="post" onsubmit="return confirm('למחוק את הסיכום?')" style="margin:0"><input type="hidden" name="action" value="delete"><input type="hidden" name="summary_id" value="{{ x['id'] }}"><button class="secondary">מחיקה</button></form></td>{% endif %}</tr>{% endfor %}</table>
{% else %}<p>עדיין אין סיכומים. מסמנים סעיפים במסך זיהוי נושאים ולוחצים "שמירת המסומנות כסיכום".</p>{% endif %}
""", s=s, items=items, manage=manage, new=request.args.get("new", type=int),
                counts={x["id"]: len(json.loads(x["rows"] or "[]")) for x in items})


@app.route("/sites/<int:site_id>/summaries/<int:summary_id>.pdf")
def topic_summary_pdf(site_id, summary_id):
    import tasks_pdf
    from urllib.parse import quote
    from flask import Response
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    x = db().execute("SELECT * FROM topic_summaries WHERE id=? AND site_id=?", (summary_id, site_id)).fetchone() or abort(404)
    rows = json.loads(x["rows"] or "[]")
    saved = _ddmmyy_dot(x["created_at"][:10])
    data = tasks_pdf.build_tasks_pdf(
        s["name"], saved, [("סעיפים", "", rows)],
        summary=f"{s['name']} · נשמר {saved}" + (f" על ידי {x['created_by']}\u200f" if x["created_by"] else "") + f" · {he_count(len(rows), 'סעיף אחד', 'סעיפים')} · הנוסח כפי שהיה ביום השמירה",
        doc_heading=x["title"], label=x["title"][:60])
    fname = f"{x['title']} - {saved}.pdf".replace("/", "-")
    return Response(data, mimetype="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=\"summary-{summary_id}.pdf\"; filename*=UTF-8''{quote(fname)}"})


@app.route("/sites/<int:site_id>/tasks.pdf")
def site_tasks_pdf(site_id):
    """Every task of the site as a PDF: open, for information, decisions, done and cancelled. Decisions
    recorded apart from tasks and rows of protocols not yet approved are added only for those who may see them."""
    import tasks_pdf
    from urllib.parse import quote
    from flask import Response
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    people = _linked_people(site_id)
    heads = {t["id"]: t for t in tasks}

    def target_of(t):
        txt = (t["target_text"] or "").strip()
        return txt or (_ddmmyy_dot(t["target_date"]) if t["target_date"] else "")

    def row_of(t):
        text = t["text"] or ""
        parent = heads.get(t["parent_task_id"]) if t["parent_task_id"] else None
        if parent is not None:
            text = f"(תת-משימה של {task_label(parent, site_id)}) {text}"
        names = ", ".join(p["name"] for p in people.get(t["id"], []) if p["name"])
        return {"no": task_label(t, site_id), "topic": clean_topic(t["topic"]) or "", "text": text,
                "people": names or (t["assignee_text"] or ""), "target": target_of(t), "status": t["status"] or ""}

    groups = {k: [] for k, _ in PDF_SECTIONS}
    for t in sorted(tasks, key=lambda t: (clean_topic(t["topic"]) or "￿", t["seq"] or 0, t["public_no"] or "")):
        groups[_pdf_group(t["status"])].append(row_of(t))
    if may_open(me, site_id, "decisions_view"):
        for d in db().execute("SELECT * FROM decisions WHERE site_id=? ORDER BY topic, decided_on, id",
                              (site_id,)).fetchall():
            groups["decision"].append({"no": _ddmmyy_dot(d["decided_on"]) if d["decided_on"] else "", "topic": clean_topic(d["topic"]) or "",
                                       "text": d["text"] or "", "people": "", "target": "", "status": "החלטה"})
    sections = [(title, "", groups[k]) for k, title in PDF_SECTIONS]
    # Rows of protocols not yet approved: only for those who take in protocols (others see nothing before approval).
    drafts = []
    if may_open(me, site_id, "protocol_desk"):
        for m in db().execute("SELECT * FROM meetings WHERE site_id=? AND status='draft' ORDER BY meeting_date, id",
                              (site_id,)).fetchall():
            src = f"{_ddmmyy_dot(m['meeting_date']) if m['meeting_date'] else 'ללא תאריך'} · {protocol_title(m)}"
            for r in json.loads(m["staged_rows"] or "[]"):
                if r.get("skip"):
                    continue
                drafts.append({"no": f"{r.get('number') or ''} · {src}".strip(" ·"), "topic": clean_topic(r.get("topic")) or "",
                               "text": r.get("task") or "", "people": r.get("assignee") or "",
                               "target": r.get("target") or "", "status": "טרם אושרה"})
        sections.append(("טרם אושרו לפרסום", "שורות מפרוטוקולים שעדיין לא אושרו. הן אינן משימות עד האישור.", drafts))
    total = sum(len(g) for g in groups.values())
    summary = f"סה\"כ {total}: " + ", ".join(f"{title} {len(groups[k])}" for k, title in PDF_SECTIONS)
    if drafts:
        summary += f". טרם אושרו לפרסום: {len(drafts)}"
    data = tasks_pdf.build_tasks_pdf(s["name"], dt.datetime.now().strftime("%d.%m.%Y %H:%M"), sections, summary)
    fname = f"משימות - {s['name']} - {dt.date.today().strftime('%d.%m.%y')}.pdf"
    return Response(data, mimetype="application/pdf", headers={
        "Content-Disposition": f"attachment; filename=\"tasks-site-{site_id}.pdf\"; filename*=UTF-8''{quote(fname)}"})


def _wants_json():
    """Forms sent by the page's script (fetch) want a result, not a redirect."""
    return request.headers.get("X-Requested-With") == "fetch"


def _task_reply(task_id, redirect_to, message="", hide=False, **extra):
    """Browser forms keep the usual redirect. Script forms get the new state so the row updates in place."""
    if not _wants_json():
        return redirect(redirect_to)
    row = db().execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
    st = row["status"] if row else None
    hide = hide or st is None or st in CLOSED_STATUSES + INFO_STATUSES
    return jsonify(ok=True, status=st, css=STATUS_CLASS.get(st, ""), hide=hide, message=message, **extra)


@app.route("/tasks/<int:task_id>/triage", methods=["POST"])
def task_triage(task_id):
    """For a task with no one to assign: 'info' marks it for information only, 'delete' cancels it (status בוטלה)."""
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    action = request.form.get("action")
    who = " ".join((request.form.get("info_for") or "").split())[:60]
    if action == "info":
        db().execute("UPDATE tasks SET status='לידיעה', info_for=? WHERE id=?", (who or None, task_id))
        log_task_status(task_id, "לידיעה")
    elif action == "delete":
        # Nothing is removed: the task is cancelled and hidden from open lists; search by status shows it.
        db().execute("UPDATE tasks SET status='בוטלה' WHERE id=?", (task_id,))
        log_task_status(task_id, "בוטלה")
    else:
        abort(400)
    # The supervisor has decided about this task, so it no longer waits in the closure check list.
    db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (task_id,))
    db().commit()
    return _task_reply(task_id, url_for("site_warnings", site_id=t["site_id"]), hide=True,
                       message="המשימה בוטלה." if action == "delete" else
                       (f"המשימה סומנה לידיעת {who}." if who else "המשימה סומנה לידיעה."))


ATTACH_EXTS = {"pdf", "png", "jpg", "jpeg", "webp", "heic", "doc", "docx", "xls", "xlsx", "dwg", "dxf", "txt"}
ATTACH_MAX_BYTES = 25 * 1024 * 1024


def _can_use_task_files(me, task):
    """May open the task's files: a task manager of the task's site, or a confirmed assignee of the task."""
    return is_task_manager(me, task["site_id"]) or is_confirmed_assignee(me, task["id"])


def _can_edit_task_files(me, task):
    """May attach files and captions: a task manager of the task's site only (for now, the supervisor)."""
    return is_task_manager(me, task["site_id"])


def _task_files_dir(site_id, task_id):
    return os.path.join(UPLOAD_DIR, "task_files", str(site_id), str(task_id))


def _safe_next(value, fallback):
    """Only a path inside this site is returned to; anything else goes to the fallback."""
    ok = value and value.startswith("/") and not value.startswith(("//", "/\\")) and "\n" not in value
    return value if ok else fallback


def task_attachments_map(task_ids):
    """task id -> its attachments, for one page of tasks."""
    ids = list(task_ids)
    out = {}
    if not ids:
        return out
    marks = ",".join("?" * len(ids))
    for r in db().execute(f"SELECT a.id, a.task_id, a.original_name, c.caption FROM task_attachments a "
                          f"LEFT JOIN task_attachment_captions c ON c.attachment_id = a.id "
                          f"WHERE a.task_id IN ({marks}) ORDER BY a.id", ids).fetchall():
        out.setdefault(r["task_id"], []).append(r)
    return out


@app.route("/tasks/<int:task_id>/attach", methods=["POST"])
def task_attach(task_id):
    """Attaches a file to a task. The file is kept on disk with the task and listed on its card."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    me = current_contact()
    if not _can_edit_task_files(me, t):
        abort(403)
    f = request.files.get("file")
    if f is None or not f.filename:
        abort(400)
    original = os.path.basename(f.filename)
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    back = _safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"]))
    if ext not in ATTACH_EXTS:
        flash("סוג הקובץ לא נתמך. מותר: " + ", ".join(sorted(ATTACH_EXTS)) + ".")
        return redirect(back)
    data = f.read(ATTACH_MAX_BYTES + 1)
    if len(data) > ATTACH_MAX_BYTES:
        flash("הקובץ גדול מדי (עד 25MB).")
        return redirect(back)
    stored = f"{uuid.uuid4().hex}.{ext}"
    folder = _task_files_dir(t["site_id"], task_id)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, stored), "wb") as out:
        out.write(data)
    d = db()
    cur = d.execute("INSERT INTO task_attachments(task_id, site_id, original_name, stored_name, mime, size, uploaded_by, "
              "created_at) VALUES (?,?,?,?,?,?,?,?)",
              (task_id, t["site_id"], original[:200], stored, f.mimetype or "", len(data), _contact_label(me),
               dt.datetime.now().isoformat(timespec="minutes")))
    caption = (request.form.get("caption") or "").strip()[:200]
    if caption:
        d.execute("INSERT OR REPLACE INTO task_attachment_captions(attachment_id, caption) VALUES (?,?)",
                  (cur.lastrowid, caption))
    d.commit()
    flash("הקובץ צורף למשימה ונשמר.")
    return redirect(back)


@app.route("/tasks/<int:task_id>/attachments/<int:att_id>/caption", methods=["POST"])
def task_attachment_caption(task_id, att_id):
    """Sets or clears the short caption shown under an attached file. Empty text clears it."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not _can_edit_task_files(current_contact(), t):
        abort(403)
    a = db().execute("SELECT id FROM task_attachments WHERE id=? AND task_id=?", (att_id, task_id)).fetchone() or abort(404)
    text = (request.form.get("caption") or "").strip()[:200]
    d = db()
    if text:
        d.execute("INSERT OR REPLACE INTO task_attachment_captions(attachment_id, caption) VALUES (?,?)", (a["id"], text))
    else:
        d.execute("DELETE FROM task_attachment_captions WHERE attachment_id=?", (a["id"],))
    d.commit()
    flash("הכיתוב נשמר.")
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"])))


@app.route("/tasks/<int:task_id>/attachments/<int:att_id>")
def task_attachment_file(task_id, att_id):
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not _can_use_task_files(current_contact(), t):
        abort(403)
    a = db().execute("SELECT * FROM task_attachments WHERE id=? AND task_id=?", (att_id, task_id)).fetchone() or abort(404)
    return send_from_directory(_task_files_dir(t["site_id"], task_id), a["stored_name"], as_attachment=True,
                               download_name=a["original_name"])


AUDIT_KEEP_DAYS = 365
# Actions kept in the audit log (TASK plan, stage 5): endpoint -> what was done. Publishing and merging log
# themselves (publish_meeting, merge_tasks), so they are written whatever screen or job did them.
AUDITED = {
    "site_drafts_delete": "מחיקת טיוטות", "meeting_delete": "מחיקת פרוטוקול", "site_protocols_reset": "מחיקת כל הפרוטוקולים",
    "meeting_row_delete": "מחיקת סעיף מטיוטה", "meeting_row_release": "שחרור סעיף צהוב", "task_release": "שחרור תת-משימה",
    "task_hygiene_reject": "סימון לא לאחד", "inbox_queue_action": "הכרעה", "inbox_queue_complete": "הכרעה",
    "inbox_accept": "הכרעה: קבלת כל ההצעות", "task_closure": "הכרעת סגירה", "closure_bulk": "הכרעת סגירה לכמה משימות",
    "admin_queue_review_decide": "הכרעה", "contact_delete": "מחיקת איש קשר", "contacts_bulk_delete": "מחיקת אנשי קשר",
    "mail_review_dismiss": "התעלמות מקובץ", "site_held_dismiss": "התעלמות מקבצים", "admin_site_delete_approve": "מחיקת אתר",
}


def audit(site_id, action, detail=""):
    """One line in the audit log: who, when, what. Lines older than a year are dropped."""
    me = current_contact() if has_request_context() and "cid" in session else None
    actor = ((f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]) if me else "המערכת")
    now = dt.datetime.now()
    db().execute("INSERT INTO audit_log(at, site_id, actor, action, detail) VALUES (?,?,?,?,?)",
                 (now.isoformat(timespec="minutes"), site_id, actor, action, (detail or "")[:500]))
    db().execute("DELETE FROM audit_log WHERE at < ?", ((now - dt.timedelta(days=AUDIT_KEEP_DAYS)).isoformat(timespec="minutes"),))


def _audit_site(args):
    """The site an audited request acted on, from its URL."""
    if "site_id" in args:
        return args["site_id"]
    for key, sql in (("meeting_id", "SELECT site_id FROM meetings WHERE id=?"), ("task_id", "SELECT site_id FROM tasks WHERE id=?"),
                     ("review_id", "SELECT site_id FROM mail_review WHERE id=?"), ("qid", "SELECT site_id FROM admin_queue WHERE id=?")):
        if key in args:
            r = db().execute(sql, (args[key],)).fetchone()
            return r[0] if r else None
    return None


@app.after_request
def _audit_request(resp):
    if request.method != "POST" or request.endpoint not in AUDITED or resp.status_code >= 400:
        return resp
    try:
        args = dict(request.view_args or {})
        form = "; ".join(f"{k}={','.join(v)}" for k, v in request.form.lists()
                         if k not in ("csrf_token", "next", "confirm") and any(v))
        what = ", ".join(f"{k} {v}" for k, v in args.items() if k != "site_id")
        audit(_audit_site(args), AUDITED[request.endpoint], " · ".join(x for x in (what, form) if x))
        db().commit()
    except Exception:  # the log never breaks the action itself
        app.logger.exception("audit log")
    return resp


FOLLOW_UP = "מעקב"


def may_close_follow_up(me, t):
    """A follow-up task ('מעקב') is closed only by the platform admin or by whoever approved the protocol
    that last updated it (TASK_MERGE_RULES §3). Other tasks: anyone allowed to close them."""
    if (t["status"] or "") != FOLLOW_UP or (me is not None and me["is_admin"]):
        return True
    if me is None or not t["last_meeting_id"]:
        return False
    by = db().execute("SELECT approved_by FROM meetings WHERE id=?", (t["last_meeting_id"],)).fetchone()
    name = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]
    return bool(by and by[0] and by[0] in (name, me["email"]))


FOLLOW_UP_HELD = "משימת מעקב נסגרת רק באישור מי שאישר את הפרוטוקול או מנהל המערכת. נשלחה אליהם בקשת סגירה."


@app.route("/tasks/<int:task_id>/status", methods=["POST"])
def task_status(task_id):
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    new_status = request.form["status"]
    if new_status not in task_status_names():
        abort(400)
    me = current_contact()
    if not is_task_manager(me, t["site_id"]):
        abort(403)  # for now only the supervisor changes status; the person handling it adds a comment
    if new_status in CLOSED_STATUSES and not may_close_follow_up(me, t):
        db().execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,?,?)",
                     (task_id, t["last_meeting_id"], dt.datetime.now().isoformat(timespec="minutes")))
        log_task_status(task_id, new_status, "בקשת סגירה של משימת מעקב, ממתינה לאישור")
        db().commit()
        return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]), message=FOLLOW_UP_HELD)
    # who handled it: what was typed, else the person signed in
    by_name = (request.form.get("by") or "").strip() or (
        f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() if me else "") or "לא צוין"
    if new_status in CLOSED_STATUSES:
        db().execute("UPDATE tasks SET status=?, closed_at=? WHERE id=?",
                     (new_status, dt.date.today().isoformat(), task_id))
    else:
        db().execute("UPDATE tasks SET status=?, closed_at=NULL WHERE id=?", (new_status, task_id))
    if new_status != DEFERRED_STATUS:
        db().execute("UPDATE tasks SET defer_until=NULL, defer_stage=NULL WHERE id=?", (task_id,))
    log_task_status(task_id, new_status, by_name)
    db().commit()
    if new_status != "פתוחה":
        notify_supervisors_task_handled(t, by_name, new_status)
    return _task_reply(task_id, url_for("site_view", site_id=t["site_id"]), message="הסטטוס עודכן.")


# ---------- assignee linking: text in 'לטיפול' -> contacts (supervisor confirms) ----------
def site_people(site_id):
    """The site's own people for a choice list: name, organization and roles on this site, guests left out."""
    return db().execute(
        """SELECT c.id, c.first_name, c.last_name, c.org, GROUP_CONCAT(DISTINCT m.site_role) AS roles
           FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0
           GROUP BY c.id ORDER BY c.first_name, c.last_name""", (site_id,)).fetchall()


@app.template_filter("person")
def person_label(c):
    """'first last · organization · roles' for a choice list; parts that are missing are left out."""
    keys = c.keys() if hasattr(c, "keys") else []
    parts = [f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()]
    for k in ("org", "roles"):
        if k in keys and c[k]:
            parts.append(str(c[k]).replace(",", ", "))
    return " · ".join(p for p in parts if p)


def site_aliases(site_id):
    """The names the site's people were written by in protocols and that someone tied to them by hand:
    [(alias, contact row)], longest alias first."""
    people = {p["id"]: p for p in site_people(site_id)}
    rows = db().execute("SELECT alias, contact_id FROM contact_aliases WHERE site_id=?", (site_id,)).fetchall()
    out = [(r["alias"], people[r["contact_id"]]) for r in rows if r["contact_id"] in people]
    return sorted(out, key=lambda a: -len(a[0].split()))


def alias_contacts(site_id, text):
    """Contact ids whose remembered name appears in the text as whole words."""
    clean = " " + " ".join(re.sub(r"[.…,/;]+", " ", text or "").split()) + " "
    return [p["id"] for alias, p in site_aliases(site_id) if f" {alias} " in clean]


def remember_alias(site_id, cid, text):
    """A person was picked by hand for a 'לטיפול' text that did not name them: the words that named nobody
    ('סאלח', 'מאיר ק') are kept as this person's name on the site, so the next protocol links them by itself.
    Nothing is kept when the text already names the person, names nobody new, or is long (a sentence, not a name)."""
    people = site_people(site_id)
    named, left = written_people(text, people, site_aliases(site_id))
    if any(p["id"] == cid for p in named):
        return None
    words = [w.strip("-–()\"'") for w in left.split()]
    words = [w for w in words if w and not w.isdigit()]
    if not words or len(words) > 3 or all(w in NOT_A_PERSON for w in words):
        return None
    alias = " ".join(words)
    db().execute("INSERT OR REPLACE INTO contact_aliases(site_id, alias, contact_id, created_at) VALUES (?,?,?,?)",
                 (site_id, alias, cid, dt.datetime.now().isoformat(timespec="minutes")))
    return alias


def _full_names(site_id):
    rows = db().execute(
        """SELECT DISTINCT c.id, c.first_name, c.last_name FROM memberships m
           JOIN contacts c ON c.id = m.contact_id WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0""", (site_id,)).fetchall()
    return rows


def rematch_site(site_id):
    """Run name matching again for the site's open tasks (after contacts were imported or changed)."""
    for t in db().execute("SELECT id FROM tasks WHERE site_id=? AND status NOT IN ('בוצע', 'בוטלה')", (site_id,)).fetchall():
        suggest_assignees(t["id"])
    db().commit()


def suggest_assignees(task_id):
    """Find contacts of the site whose name appears in the task's 'לטיפול' text.
    A full-name match (first and last name) is linked at once. A partial match ('ליאור י', first
    name only) is linked at once only when exactly one person on the site has that first name;
    otherwise it waits for the supervisor. The first linked person becomes responsible."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    text = t["assignee_text"] or ""
    found = []
    people = list(_full_names(t["site_id"]))
    firsts, initials = {}, {}
    for c in people:
        key = (c["first_name"] or "").strip()
        firsts[key] = firsts.get(key, 0) + 1
        ikey = (key, (c["last_name"] or "").strip()[:1])
        initials[ikey] = initials.get(ikey, 0) + 1
    hits = []  # (contact_id, matched text, first name, kind) with kind: full / initial / first
    for c in people:
        first, last = (c["first_name"] or "").strip(), (c["last_name"] or "").strip()
        if not first:
            continue
        candidates = []
        if last:
            candidates.append((f"{first} {last}", "full"))
            candidates.append((f"{first} {last[:1]}", "initial"))
        candidates.append((first, "first"))
        for cand, kind in candidates:
            if re.search(rf"(?<!\w){re.escape(cand)}(?!\w)", text):
                hits.append((c["id"], cand, first, kind))
                break
    for cid in alias_contacts(t["site_id"], text):
        if all(h[0] != cid for h in hits):
            hits.append((cid, "", "", "full"))
    # "ליאור י" fits a person with that initial; a bare "ליאור" must not also be suggested
    specific_firsts = {first for _, _, first, kind in hits if kind != "first"}
    for cid, cand, first, kind in hits:
        if kind == "first" and first in specific_firsts:
            continue
        contact = next(c for c in people if c["id"] == cid)
        ikey = (first, (contact["last_name"] or "").strip()[:1])
        # "ליאור י" is the same person as "ליאור ישראלי" when no one else on the site has that initial
        auto = kind == "full" or (kind == "first" and firsts.get(first, 0) == 1) \
            or (kind == "initial" and initials.get(ikey, 0) == 1)
        found.append((cid, cand, auto))
    # once someone is confirmed on the task, only confirmed matches are added again (no new suggestions)
    already_confirmed = db().execute(
        "SELECT 1 FROM task_assignments WHERE task_id=? AND confirmed=1", (task_id,)).fetchone() is not None
    for cid, raw, full in found:
        if already_confirmed and not full:
            continue
        db().execute(
            "INSERT OR IGNORE INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,?,?)",
            (task_id, cid, raw, 1 if full else 0))
        if full:
            db().execute("UPDATE task_assignments SET confirmed=1 WHERE task_id=? AND contact_id=?", (task_id, cid))
            has_responsible = db().execute(
                "SELECT 1 FROM task_assignments WHERE task_id=? AND is_responsible=1", (task_id,)).fetchone()
            if not has_responsible:
                db().execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?",
                             (task_id, cid))
    db().commit()
    return found


def transfer_assignments(task_id, new_text):
    """A protocol moved the task to someone else: people no longer named in 'לטיפול' leave the task
    (and stop getting its reminders); people copied on purpose stay. suggest_assignees then links the new names."""
    for a in db().execute(
            "SELECT a.contact_id, c.first_name, c.last_name FROM task_assignments a "
            "JOIN contacts c ON c.id = a.contact_id WHERE a.task_id=? AND COALESCE(a.is_cc, 0)=0",
            (task_id,)).fetchall():
        first, last = (a["first_name"] or "").strip(), (a["last_name"] or "").strip()
        names = [n for n in (f"{first} {last}".strip(), f"{first} {last[:1]}".strip() if last else "", first) if n]
        if not any(re.search(rf"(?<!\w){re.escape(n)}(?!\w)", new_text) for n in names):
            db().execute("DELETE FROM task_assignments WHERE task_id=? AND contact_id=?", (task_id, a["contact_id"]))
            log_task_status(task_id, "הוסר מהמשימה", f"{first} {last}".strip() + ": הוחלף באחראי חדש בפרוטוקול")


@app.route("/tasks/<int:task_id>/assignees/<int:contact_id>/confirm", methods=["POST"])
def confirm_assignee(task_id, contact_id):
    _guard_task(task_id)
    db().execute("UPDATE task_assignments SET confirmed=1 WHERE task_id=? AND contact_id=?",
                 (task_id, contact_id))
    # the first confirmed person on a task becomes its responsible party
    has_responsible = db().execute(
        "SELECT 1 FROM task_assignments WHERE task_id=? AND is_responsible=1", (task_id,)).fetchone()
    if not has_responsible:
        db().execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?",
                     (task_id, contact_id))
    db().commit()
    t = db().execute("SELECT site_id FROM tasks WHERE id=?", (task_id,)).fetchone()
    return redirect(url_for("assignments", site_id=t["site_id"]))


@app.route("/tasks/<int:task_id>/assignees/<int:contact_id>/responsible", methods=["POST"])
def set_responsible(task_id, contact_id):
    """Make one confirmed person the responsible party; everyone else on the task is view-only."""
    t = _guard_task(task_id)
    confirmed = db().execute(
        "SELECT 1 FROM task_assignments WHERE task_id=? AND contact_id=? AND confirmed=1",
        (task_id, contact_id)).fetchone()
    if not confirmed:
        abort(400)  # only a confirmed assignee can be responsible
    db().execute("UPDATE task_assignments SET is_responsible=0 WHERE task_id=?", (task_id,))
    db().execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?",
                 (task_id, contact_id))
    db().commit()
    return redirect(url_for("assignments", site_id=t["site_id"]))


def task_has_contractor_responsible(task_id):
    """True when a responsible person on the task is the main contractor (site role קבלן)."""
    return db().execute(
        """SELECT 1 FROM task_assignments a JOIN tasks t ON t.id = a.task_id
           JOIN memberships m ON m.contact_id = a.contact_id AND m.site_id = t.site_id
           WHERE a.task_id=? AND a.is_responsible=1 AND m.site_role IN ('קבלן', 'קבלן ראשי')""", (task_id,)).fetchone() is not None


@app.route("/tasks/<int:task_id>/assignees/<int:contact_id>/responsible/add", methods=["POST"])
def add_responsible(task_id, contact_id):
    """With a main contractor responsible, everyone listed as responsible gets the reminder."""
    t = _guard_task(task_id)
    row = db().execute("SELECT confirmed, is_cc FROM task_assignments WHERE task_id=? AND contact_id=?",
                       (task_id, contact_id)).fetchone() or abort(404)
    if not row["confirmed"] or row["is_cc"] or not task_has_contractor_responsible(task_id):
        abort(400)
    db().execute("UPDATE task_assignments SET is_responsible=1 WHERE task_id=? AND contact_id=?",
                 (task_id, contact_id))
    db().commit()
    return redirect(url_for("assignments", site_id=t["site_id"]))


@app.route("/tasks/<int:task_id>/assignees/<int:contact_id>/cc", methods=["POST"])
def toggle_cc(task_id, contact_id):
    """Mark a confirmed person on a task as copied (מכותב): kept for reports, never sent a reminder."""
    t = _guard_task(task_id)
    row = db().execute("SELECT is_cc, is_responsible FROM task_assignments WHERE task_id=? AND contact_id=?",
                       (task_id, contact_id)).fetchone() or abort(404)
    if row["is_responsible"]:
        abort(400)  # the responsible party cannot also be a copy
    db().execute("UPDATE task_assignments SET is_cc=? WHERE task_id=? AND contact_id=?",
                 (0 if row["is_cc"] else 1, task_id, contact_id))
    db().commit()
    return redirect(url_for("assignments", site_id=t["site_id"]))


@app.route("/sites/<int:site_id>/cc-report")
def cc_report(site_id):
    """How often each person was copied on tasks, and which tasks."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = db().execute(
        """SELECT c.first_name, c.last_name, c.role, c.org, t.public_no, t.topic, t.text
           FROM task_assignments a JOIN tasks t ON t.id = a.task_id
           JOIN contacts c ON c.id = a.contact_id
           WHERE t.site_id=? AND a.is_cc=1 ORDER BY c.first_name, c.last_name, t.public_no""",
        (site_id,)).fetchall()
    people = {}
    for r in rows:
        key = (r["first_name"], r["last_name"] or "")
        people.setdefault(key, {"name": f"{r['first_name']} {r['last_name'] or ''}".strip(),
                                "role": r["role"] or "", "org": r["org"] or "", "tasks": []})
        people[key]["tasks"].append(f"{task_label(r)} ({r['topic'] or 'ללא נושא'})")
    return page("דוח מכותבים - " + s["name"], """
<p class="note">מספר המשימות שבהן איש הקשר סומן כמכותב. המכותבים לא מקבלים תזכורות.</p>
<table><tr><th>איש קשר</th><th>תפקיד</th><th>ארגון</th><th>מספר פעמים</th><th>משימות</th></tr>
{% for p in people.values()|sort(attribute='name') %}<tr><td>{{ p['name'] }}</td><td>{{ p['role'] }}</td>
<td>{{ p['org'] }}</td><td>{{ p['tasks']|length }}</td><td>{{ p['tasks']|join(' · ') }}</td></tr>{% else %}
<tr><td colspan="5">אין מכותבים מסומנים עדיין</td></tr>{% endfor %}</table>
<p><a href="{{ url_for('assignments', site_id=s['id']) }}">חזרה לשיוך משימות</a></p>
""", people=people, s=s, url_for=url_for)


@app.route("/sites/<int:site_id>/assignments/rematch", methods=["POST"])
def assignments_rematch(site_id):
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rematch_site(site_id)
    return redirect(url_for("assignments", site_id=site_id))


@app.route("/sites/<int:site_id>/assignments")
def assignments(site_id):
    rows = db().execute(
        """SELECT t.id AS task_id, t.public_no, t.topic, t.text, t.assignee_text, a.contact_id, a.raw_name,
                  a.confirmed, a.is_responsible, a.is_cc, c.first_name, c.last_name, c.role, c.org,
                  EXISTS(SELECT 1 FROM task_assignments x JOIN memberships m
                         ON m.contact_id = x.contact_id AND m.site_id = t.site_id
                         WHERE x.task_id = t.id AND x.is_responsible = 1 AND m.site_role IN ('קבלן', 'קבלן ראשי')) AS contractor_task
           FROM tasks t JOIN task_assignments a ON a.task_id = t.id
           JOIN contacts c ON c.id = a.contact_id
           WHERE t.site_id=? ORDER BY t.public_no, a.is_responsible DESC""", (site_id,)).fetchall()
    return page("שיוך משימות לאנשי קשר", """
<p class="note">הקישור נעשה לפי שם שמופיע בעמודת 'לטיפול'. המפקח מאשר כל שיוך לפני שהוא נכנס לתור ההודעות.
בכל משימה יש אדם אחד אחראי לביצוע, והאחרים מקבלים גישה לצפייה בלבד.</p>
<table><tr><th>משימה</th><th>תיאור המשימה</th><th>טקסט בפרוטוקול</th><th>הציע</th><th>איש קשר</th><th>תפקיד בשיוך</th><th>פעולה</th></tr>
{% for r in rows %}<tr><td>{{ r['public_no']|pubno }}</td><td style="min-width:260px">{{ r['topic'] or '' }}: {{ r['text'] }}{{ pic_mark(r['id']) }}</td><td>{{ r['assignee_text'] }}</td><td>{{ r['raw_name'] }}</td>
<td><a href="{{ url_for('contact_card', site_id=site_id, contact_id=r['contact_id']) }}">{{ r['first_name'] }} {{ r['last_name'] or '' }}</a> ({{ r['role'] or '' }}, {{ r['org'] or '' }})</td>
<td>{% if not r['confirmed'] %}ממתין לאישור{% elif r['is_responsible'] %}אחראי לביצוע{% elif r['is_cc'] %}מכותב{% else %}לצפייה{% endif %}</td>
<td>{% if not r['confirmed'] %}
<form method="post" action="{{ url_for('confirm_assignee', task_id=r['task_id'], contact_id=r['contact_id']) }}">
<button>אישור השיוך</button></form>
{% else %}{% if not r['is_responsible'] %}
<form method="post" action="{{ url_for('set_responsible', task_id=r['task_id'], contact_id=r['contact_id']) }}">
<button>הפוך לאחראי לביצוע</button></form>
{% if r['contractor_task'] and not r['is_cc'] and not r['is_responsible'] %}
<form method="post" action="{{ url_for('add_responsible', task_id=r['task_id'], contact_id=r['contact_id']) }}">
<button>הוסף כאחראי (קבלן ראשי)</button></form>{% endif %}
<form method="post" action="{{ url_for('toggle_cc', task_id=r['task_id'], contact_id=r['contact_id']) }}">
<button>{% if r['is_cc'] %}בטל מכותב{% else %}סמן כמכותב{% endif %}</button></form>{% endif %}{% endif %}</td></tr>{% endfor %}</table>
<p><a href="{{ url_for('cc_report', site_id=site_id) }}">דוח מכותבים</a></p>
<form method="post" action="{{ url_for('assignments_rematch', site_id=site_id) }}">
<button>חיפוש שיוך מחדש לפי השמות בכל המשימות הפתוחות</button></form>
""", rows=rows, url_for=url_for, site_id=site_id)


def search_terms(q):
    """Words, or quoted phrases ("ליאור ישראלי"). Every term must appear. Shared with every search screen."""
    return search_engine.search_terms(q)


def _task_dates(site_id):
    """Task id -> the dates of the published protocols it appears in, oldest first."""
    out = {}
    for tid, day in db().execute(
            "SELECT o.task_id, m.meeting_date FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
            "WHERE m.site_id=? AND m.status='published'", (site_id,)).fetchall():
        parsed = parse_date(day)
        if parsed:
            out.setdefault(tid, []).append(parsed)
    return {tid: sorted(v) for tid, v in out.items()}


def _task_history(site_id):
    """Task id -> (topic, text) as each published protocol recorded it, so an older wording is still found."""
    out = {}
    for r in db().execute(
            "SELECT o.task_id, o.topic, o.text FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
            "WHERE m.site_id=? AND m.status='published'", (site_id,)).fetchall():
        out.setdefault(r[0], []).append((r[1] or "", r[2] or ""))
    return out


def highlight(value, terms):
    text = str(value or "")
    if not terms:
        return escape(text)
    pattern = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
    out, last = [], 0
    for m in re.finditer(pattern, text, flags=re.IGNORECASE):
        out.append(escape(text[last:m.start()]))
        out.append(Markup("<mark>") + escape(m.group(0)) + Markup("</mark>"))
        last = m.end()
    out.append(escape(text[last:]))
    return Markup("").join(out)


@app.route("/sites/<int:site_id>/search")
def site_search(site_id, embed=False):
    """Search and filter: tasks or decisions; by words, status, contact, topic; quick views."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    q = (request.args.get("q") or "").strip()
    view = request.args.get("view") if request.args.get("view") in ("open", "done", "info", "repeat3", "awaiting", "aged", "repeat2") else ""
    status = request.args.get("status") or ""
    topic = request.args.get("topic") or ""
    contact_id = request.args.get("contact", type=int)
    # Default is the all-records search, unless a quick view or a task filter asks for the task list.
    default_kind = "משימות" if (view or status or topic or contact_id) else "הכל"
    kind = request.args.get("kind") if request.args.get("kind") in ("משימות", "החלטות", "הכל") else default_kind
    terms = search_terms(q)
    active = bool(terms or status or topic or contact_id or view)
    words = approved_equivalents(site_id, kind="word")
    history = _task_history(site_id)

    statuses = [r[0] for r in db().execute(
        "SELECT DISTINCT status FROM tasks WHERE site_id=? AND status IS NOT NULL ORDER BY status", (site_id,)).fetchall()]
    topics = sorted({r[0] for r in db().execute(
        "SELECT topic FROM tasks WHERE site_id=? AND topic IS NOT NULL UNION SELECT topic FROM decisions "
        "WHERE site_id=? AND topic IS NOT NULL", (site_id, site_id)).fetchall() if r[0]})
    contacts = site_people(site_id)

    tasks, decisions = [], []
    contact_names = []
    if contact_id:
        crow = db().execute("SELECT first_name, last_name FROM contacts WHERE id=?", (contact_id,)).fetchone()
        if crow and site_id in _sites_of_contact(contact_id):
            fn, ln = (crow["first_name"] or "").strip(), (crow["last_name"] or "").strip()
            contact_names = [n for n in (f"{fn} {ln}".strip(), fn) if n]
    if kind in ("משימות", "הכל") and (active or not q):
        linked = set()
        if contact_id:
            linked = {r[0] for r in db().execute(
                "SELECT task_id FROM task_assignments WHERE contact_id=?", (contact_id,)).fetchall()}
        open_names = task_status_names("open")
        closed_names = task_status_names("closed")
        for t in db().execute("SELECT * FROM tasks WHERE site_id=? ORDER BY public_no", (site_id,)).fetchall():
            if t["merged_into"]:
                continue  # a merged task is a branch of its head task, not a result of its own
            # 'open' and 'done' follow the status kinds, as the dashboard counts them (site_open_closed)
            if view == "open" and t["status"] not in open_names:
                continue
            if view == "awaiting" and t["status"] != "ממתינה לאישור":
                continue
            if view == "aged" and not (t["status"] in open_names and aged_over_30(t)):
                continue
            if view == "repeat2" and not (t["status"] in open_names and task_repeat_count(t["id"]) >= 2):
                continue
            if view == "done" and t["status"] not in closed_names:
                continue
            if view == "info" and t["status"] != "לידיעה":
                continue
            if view == "repeat3" and task_repeat_count(t["id"]) < 3:
                continue
            if status and t["status"] != status:
                continue
            if topic and (t["topic"] or "") != topic:
                continue
            if contact_id and t["id"] not in linked:
                continue
            parts = [t[k] for k in ("public_no", "topic", "text", "assignee_text", "status", "target_text")]
            parts += merged_texts(t["id"])  # the wording of the tasks merged into it finds it too
            if t["seq"] is not None:
                parts += [f"#{t['seq']}", str(t["seq"])]  # the running number finds its task
            for old_topic, old_text in history.get(t["id"], []):
                parts += [old_topic, old_text]
            if search_engine.matches(terms, search_engine.haystack(parts, words), words):
                tasks.append(t)
    if kind in ("החלטות", "הכל"):
        for d in db().execute("SELECT * FROM decisions WHERE site_id=? ORDER BY decided_on DESC, id DESC",
                              (site_id,)).fetchall():
            if topic and (d["topic"] or "") != topic:
                continue
            parts = [d[k] for k in ("topic", "text", "source", "decided_on")]
            if contact_id and not any(n in " ".join(p or "" for p in parts) for n in contact_names):
                continue
            if search_engine.matches(terms, search_engine.haystack(parts, words), words):
                decisions.append(d)

    # All record types: tasks, decisions, and every protocol row (drafts and rows that never became tasks).
    everything = []
    task_groups, dec_rows, draft_rows, loose_rows = [], [], [], []
    mention_total = done_n = open_n = 0
    most_repeated = []
    status_summary = []
    if kind == "הכל":
        first_dates = {}
        for tid, dates_list in _task_dates(site_id).items():
            first_dates[tid] = dates_list[0] if dates_list else None
        for t in tasks:
            everything.append({"type": "משימה", "date": first_dates.get(t["id"]), "topic": t["topic"] or "",
                               "text": t["text"] or "", "status": t["status"], "no": task_label(t)})
        for d in decisions:
            everything.append({"type": "החלטה", "date": thread_engine.parse_date(d["decided_on"]), "topic": d["topic"] or "",
                               "text": d["text"] or "", "status": "", "no": ""})
        for m in (db().execute("SELECT * FROM meetings WHERE site_id=? ORDER BY id", (site_id,)).fetchall() if terms else []):
            for r in json.loads(m["staged_rows"] or "[]"):
                text = " ".join(str(r.get(k) or "") for k in ("number", "topic", "task", "target", "meeting_date", "subject"))
                if search_engine.matches(terms, search_engine.haystack([text], words), words):
                    everything.append({
                        "type": "שורת פרוטוקול" + (" (טיוטה)" if m["status"] == "draft" else ""),
                        "date": thread_engine.parse_date(r.get("meeting_date")), "topic": r.get("topic") or "",
                        "text": r.get("task") or "", "status": m["status"], "no": r.get("number") or ""})
        everything.sort(key=lambda e: (e["date"] or dt.date.max))

        # Grouped by task: the overall status, the status history, and every protocol entry that matches.
        occ_all = {}
        for tid, day, otopic, otext, mid in db().execute(
                "SELECT o.task_id, COALESCE(m.meeting_date, substr(m.published_at, 1, 10)), o.topic, o.text, m.id "
                "FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
                "WHERE m.site_id=? AND m.status='published'", (site_id,)).fetchall():
            # a protocol without a meeting date counts by the day it was published
            occ_all.setdefault(tid, []).append({"date": thread_engine.parse_date(day), "topic": otopic or "",
                                                "text": otext or "", "mid": mid})
        status_log = {}
        for tid, st, at in db().execute(
                "SELECT l.task_id, l.status, l.changed_at FROM task_status_log l JOIN tasks t ON t.id = l.task_id "
                "WHERE t.site_id=? ORDER BY l.id", (site_id,)).fetchall():
            status_log.setdefault(tid, []).append(f"{st} ({(at or '')[:10]})")
        for t in tasks:
            matched = [e for e in occ_all.get(t["id"], [])
                       if search_engine.matches(terms, search_engine.haystack([e["topic"], e["text"]], words), words)]
            matched.sort(key=lambda e: (e["date"] or dt.date.min), reverse=True)
            # The same protocol line (date + text) shows once per task.
            seen_rows, unique_rows = set(), []
            for e in matched:
                key = (e["date"], e["text"].strip())
                if key not in seen_rows:
                    seen_rows.add(key)
                    unique_rows.append(e)
            matched = unique_rows
            mentions = len(matched)
            if not matched:
                # found by its number or a name, not by a protocol line: show the protocols it appeared in
                matched = sorted(occ_all.get(t["id"], []), key=lambda e: (e["date"] or dt.date.min), reverse=True)[:1] \
                    or [{"date": None, "topic": t["topic"] or "", "text": t["text"] or ""}]
            days = [e["date"] for e in matched if e["date"]]
            task_groups.append({
                "no": t["public_no"] or "",
                "text": t["text"] or "",
                "current": t["status"],
                "count": len({e["date"] or e["mid"] for e in occ_all.get(t["id"], [])}),
                "opened": _ddmmyy(t["created_at"]),
                "first": min(days) if days else None,
                "last": max(days) if days else None,
                "status_txt": " → ".join(status_log.get(t["id"], [])),
                "history": matched,
                "mentions": mentions,
                "dot": led_color(t["status"]),
                "tint": LED_TINT[led_color(t["status"])],
                "ink": LED_INK[led_color(t["status"])],
                "link": url_for("site_search", site_id=s["id"], kind="משימות", q=t["public_no"] or ""),
                "id": t["id"],
                "dash": t["dash_flag"] or 0,
                "parent": t["parent_task_id"],
            })
        task_groups.sort(key=lambda g: (g["last"] or dt.date.min, g["no"]), reverse=True)
        # Open tasks first, then the gray (info/cancelled), then done; newest first inside each block (stable sort).
        block = {LED_OPEN: 0, LED_MUTED: 1, LED_DONE: 2}
        task_groups.sort(key=lambda g: block.get(g["dot"], 0))
        occ_texts = {e["text"].strip() for lst in occ_all.values() for e in lst}
        # A decision whose text already shows as a protocol line under a task is not repeated.
        dec_rows = [e for e in everything if e["type"] == "החלטה" and e["text"].strip() not in occ_texts]
        draft_rows = [e for e in everything if e["type"].endswith("(טיוטה)")]
        loose_rows = [e for e in everything if e["type"] == "שורת פרוטוקול" and e["text"].strip() not in occ_texts]
        mention_total = sum(g["mentions"] for g in task_groups) + len(draft_rows) + len(loose_rows)
        # Tasks that keep coming back for this word: most mentions first, then most protocols.
        status_counts = Counter(g["current"] for g in task_groups)
        status_summary = [{"name": n, "n": c, "dot": led_color(n)} for n, c in
                          sorted(status_counts.items(), key=lambda kv: (block.get(led_color(kv[0]), 0), -kv[1], kv[0]))]
        most_repeated = sorted((g for g in task_groups if terms and g["mentions"] >= 2),
                               key=lambda g: (-g["mentions"], -g["count"]))[:10]
        # Counted by status kind, exactly as the dashboard counts them (site_open_closed): the dot colour
        # is only a look, and 'החלטה' or a status added later must not be counted differently on each page.
        open_kind, closed_kind = set(task_status_names("open")), set(task_status_names("closed"))
        done_n = sum(1 for g in task_groups if g["current"] in closed_kind)
        open_n = sum(1 for g in task_groups if g["current"] in open_kind)

    sort = request.args.get("sort", "")
    direction = "desc" if request.args.get("dir") == "desc" else "asc"
    task_keys = {
        "number": lambda t: (parse_date((t["public_no"] or "").split("#")[0]) or "", t["public_no"] or ""),
        "topic": lambda t: (t["topic"] or "").lower(),
        "text": lambda t: (t["text"] or "").lower(),
        "assignee": lambda t: (t["assignee_text"] or "").lower(),
        "target": lambda t: (t["target_date"] or "9999-99-99", t["target_text"] or ""),
        "status": lambda t: t["status"] or "",
        "print": lambda t: t["print_flag"] or 0,
    }
    dec_keys = {
        "topic": lambda d: (d["topic"] or "").lower(),
        "text": lambda d: (d["text"] or "").lower(),
        "date": lambda d: parse_date(d["decided_on"]) or (d["decided_on"] or ""),
        "source": lambda d: d["source"] or "",
    }
    if kind == "משימות" and sort in task_keys:
        tasks.sort(key=task_keys[sort], reverse=(direction == "desc"))
    if kind == "החלטות" and sort in dec_keys:
        decisions.sort(key=dec_keys[sort], reverse=(direction == "desc"))

    def heads(columns):
        """Column headers that sort: the same column again reverses the order."""
        args = {k: v for k, v in request.args.items() if k not in ("sort", "dir")}
        out = []
        for label, key in columns:
            nd = "desc" if (sort == key and direction == "asc") else "asc"
            arrow = ("▲" if direction == "asc" else "▼") if sort == key else ""
            out.append({"label": label, "arrow": arrow,
                        "url": url_for("site_search", site_id=s["id"], sort=key, dir=nd, **args)})
        return out
    task_heads = heads([("#", "number"), ("נושא", "topic"), ("משימה", "text"), ("לטיפול (כפי שכתוב)", "assignee"),
                        ("יעד", "target"), ("סטטוס", "status"), ("הדפסה", "print")])
    dec_heads = heads([("נושא", "topic"), ("החלטה", "text"), ("תאריך", "date"), ("מקור", "source")])

    shown = tasks if kind == "משימות" else decisions
    search_body = """
{% if not embed %}<p class="subnav"><a href="{{ url_for('meeting_upload', site_id=s['id']) }}">העלאת פרוטוקול</a><a href="{{ url_for('continuity_view', site_id=s['id']) }}">הרץ בדיקת המשכיות</a></p>
<style>
.slinks{display:flex;flex-wrap:wrap;gap:8px;font-size:0.875rem;margin:10px 0}.slinks a{display:inline-flex;align-items:center;min-height:36px;padding:0 14px;border:1px solid #D5DAE1;border-radius:999px;background:#fff;color:#3D4550;text-decoration:none}
.sform{display:grid;grid-template-columns:repeat(auto-fit,minmax(9.375rem,1fr));gap:10px;align-items:end;margin:12px 0}
.sform label{display:flex;flex-direction:column;gap:4px;font-size:0.875rem;color:#374151;min-width:0}
.sform .sfull{grid-column:1/-1}
.sform input,.sform select{width:100%;box-sizing:border-box;min-height:44px;padding:8px 10px;font-size:1rem;border:1px solid #cbd5e1;border-radius:8px;background:#fff}
.sform button{grid-column:1/-1;justify-self:start;min-width:160px;min-height:44px;font-size:1rem;font-weight:700}
@media (max-width:600px){.sform{grid-template-columns:1fr 1fr}}
</style>
<div class="slinks">
<a href="{{ url_for('site_search', site_id=s['id'], view='open') }}">משימות פתוחות</a>
<a href="{{ url_for('site_search', site_id=s['id'], view='done') }}">משימות שבוצעו</a>
<a href="{{ url_for('site_search', site_id=s['id'], view='info') }}">לידיעה</a>
<a href="{{ url_for('site_search', site_id=s['id'], kind='החלטות') }}">כל ההחלטות</a>
<a href="{{ url_for('site_search', site_id=s['id'], view='repeat3') }}">חזרו 3 פעמים ומעלה</a>
<a href="{{ url_for('site_tasks_pdf', site_id=s['id']) }}" download>ייצוא כל המשימות ל-PDF</a>
<a href="{{ url_for('site_protocol_search', site_id=s['id']) }}">חיפוש בכל הפרוטוקולים</a>
<a href="{{ url_for('site_warnings', site_id=s['id']) }}">ללא שיוך</a>
</div>
{% endif %}
{% if not embed %}<form method="get" class="sform">
<label class="sfull">מילה או צמד מילים<input name="q" value="{{ q }}" maxlength="200" placeholder='לדוגמה: "חשמל" או מילה אחת'></label>
<label>סוג <select name="kind">
<option {% if kind == 'משימות' %}selected{% endif %}>משימות</option>
<option {% if kind == 'החלטות' %}selected{% endif %}>החלטות</option>
<option {% if kind == 'הכל' %}selected{% endif %}>הכל</option></select></label>
{% if kind != 'החלטות' %}
<label>סטטוס <select name="status"><option value="">הכול</option>
{% for st in statuses %}<option {% if st == status %}selected{% endif %}>{{ st }}</option>{% endfor %}</select></label>
{% endif %}
<label>איש קשר <select name="contact"><option value="">הכול</option>
{% for c in contacts %}<option value="{{ c['id'] }}" {% if c['id'] == contact_id %}selected{% endif %}>{{ c|person }}</option>{% endfor %}</select></label>
<label>נושא <select name="topic"><option value="">הכול</option>
{% for tp in topics %}<option {% if tp == topic %}selected{% endif %}>{{ tp }}</option>{% endfor %}</select></label>
<input type="hidden" name="view" value="{{ view }}">
<input type="hidden" name="sort" value="{{ sort }}"><input type="hidden" name="dir" value="{{ direction }}">
<button>חיפוש</button>
</form>{% endif %}
{% if kind == 'החלטות' %}<p class="note">להחלטות הסינון לפי איש קשר מחפש את שמו בנוסח ההחלטה, בנושא או במקור. הסינון לפי סטטוס לא חל עליהן.</p>{% endif %}
{% if kind != 'הכל' and (shown or active or kind == 'החלטות') %}<p class="note">נמצאו {{ shown|length }} {{ kind }}.</p>{% endif %}
{% if kind == 'הכל' %}
<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(13.75rem,1fr));gap:12px;margin:12px 0">
{% if terms %}<div style="background:#F7F9FC;border:1px solid #E3E8F0;border-top:4px solid #7B8BA5;border-radius:12px;padding:14px 16px"><div style="font-size:0.8125rem;color:#5B6676">אזכורים</div><b style="display:block;font-size:2.5rem;line-height:1.15;color:#4A5568">{{ mention_total }}</b><span style="font-size:0.875rem;color:#5B6676">אזכורים של המילה</span></div>{% endif %}
<div style="background:#F3FAF4;border:1px solid #DDEFE0;border-top:4px solid #2E7D32;border-radius:12px;padding:14px 16px"><div style="font-size:0.8125rem;color:#2E7D32">הושלמו</div><b style="display:block;font-size:2.5rem;line-height:1.15;color:#2E7D32">{{ done_n }}</b><span style="font-size:0.875rem;color:#3C6E40">מתוך {{ done_n + open_n }} משימות נסגרו (בוצע, החלטה או בוטלה)</span>
<div style="height:8px;background:#DDEFE0;border-radius:4px;overflow:hidden;margin-top:10px"><div style="height:100%;width:{{ (done_n * 100 // (done_n + open_n)) if (done_n + open_n) else 0 }}%;background:#2E7D32;border-radius:4px"></div></div></div>
<div style="background:#FFF9EE;border:1px solid #FBE7BE;border-top:4px solid #F9A825;border-radius:12px;padding:14px 16px"><div style="font-size:0.8125rem;color:#8A4B00">פתוחות</div><b style="display:block;font-size:2.5rem;line-height:1.15;color:#8A4B00">{{ open_n }}</b><span style="font-size:0.875rem;color:#8A5A00">משימות פתוחות</span></div>
</div>
<p class="note" style="font-size:0.9375rem"><span style="display:inline-block;width:14px;height:14px;border-radius:50%;background:#2E7D32;vertical-align:middle"></span> בוצע &nbsp; <span style="display:inline-block;width:14px;height:14px;border-radius:50%;background:#F9A825;vertical-align:middle"></span> פתוחה &nbsp; <span style="display:inline-block;width:14px;height:14px;border-radius:50%;background:#9E9E9E;vertical-align:middle"></span> לידיעה / בוטלה</p>
{% if status_summary %}
<div style="display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 14px">{% for st in status_summary %}<span style="display:inline-flex;align-items:center;gap:6px;border:1px solid #E0E0E0;border-radius:20px;padding:6px 12px;font-size:0.9375rem;background:#fff"><span style="width:12px;height:12px;border-radius:50%;background:{{ st.dot }}"></span>{{ st.name }} <b>{{ st.n }}</b></span>{% endfor %}</div>
{% endif %}
{% if most_repeated %}
<h3>משימות שחוזרות הכי הרבה על המילה</h3>
<table class="cards"><tr><th>משימה</th><th>איזכורים</th><th>פרוטוקולים</th><th>סטטוס</th><th>חיפוש</th></tr>
{% for g in most_repeated %}<tr style="background:{{ g.tint }}"><td data-label="משימה"><span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:{{ g.dot }};margin-left:6px"></span><b>{{ g.no|pubno }}</b> · {{ hl(g.text, terms) }}</td>
<td data-label="איזכורים"><b>{{ g.mentions }}</b></td><td data-label="פרוטוקולים">{{ g.count }}</td><td data-label="סטטוס">{{ g.current }}</td>
<td data-label="חיפוש"><a href="{{ g.link }}">לחיפוש המשימה</a></td></tr>{% endfor %}</table>
{% endif %}
<p class="note" id="groups-h">נמצאו {{ task_groups|length }} משימות, {{ dec_rows|length }} החלטות, {{ draft_rows|length }} שורות בטיוטות ו-{{ loose_rows|length }} שורות פרוטוקול שלא הפכו למשימה.</p>
{% for g in task_page.rows %}
<div style="border:0.5px solid var(--border);border-right:4px solid {{ g.dot }};background:{{ g.tint }};border-radius:12px;padding:10px 14px;margin:12px 0">
<div><span style="display:inline-block;width:10px;height:10px;border-radius:50%;background:{{ g.dot }};margin-left:6px"></span><b>{{ g.no|pubno }}</b> · <span style="font-size:1.0625rem;font-weight:700;line-height:1.5">{{ hl(g.text, terms) }}</span>
<div style="margin-top:6px"><span style="display:inline-block;padding:3px 12px;border-radius:14px;background:{{ g.tint }};border:1px solid {{ g.dot }};color:{{ g.ink }};font-weight:700;font-size:0.875rem">סטטוס אחרון: {{ g.current }}</span></div></div>
<div class="note">סטטוס כללי: <b>{{ g.current }}</b>{% if g.opened %} · נפתחה {{ g.opened }}{% endif %} · {{ 'נמצאה בפרוטוקול אחד' if g.count == 1 else 'נמצאה ב-' ~ g.count ~ ' פרוטוקולים' }}{% if g.first %} · מ-{{ g.first.strftime('%d.%m.%y') }}{% endif %}{% if g.last %} עד {{ g.last.strftime('%d.%m.%y') }}{% endif %}</div>
<div class="note">היסטוריית סטטוס: {{ g.status_txt or ('נפתחה ' ~ g.current ~ ' ב-' ~ g.opened ~ ', בלי שינוי מאז' if g.opened else '-') }}</div>
<table><tr><th>פרוטוקול</th><th>נושא</th><th>רישום</th></tr>
{% for e in g.history[:1] %}<tr><td>{{ e.date.strftime('%d.%m.%y') if e.date else '-' }}</td><td>{{ hl(e.topic, terms) }}</td><td>{{ hl(e.text, terms) }}</td></tr>{% endfor %}</table>
{% if g.history|length > 1 %}<details style="margin-top:6px"><summary style="cursor:pointer;color:#5B2C91">{{ 'עוד פרוטוקול אחד' if g.history|length == 2 else 'עוד ' ~ (g.history|length - 1) ~ ' פרוטוקולים' }}</summary>
<table><tr><th>פרוטוקול</th><th>נושא</th><th>רישום</th></tr>
{% for e in g.history[1:] %}<tr><td>{{ e.date.strftime('%d.%m.%y') if e.date else '-' }}</td><td>{{ hl(e.topic, terms) }}</td><td>{{ hl(e.text, terms) }}</td></tr>{% endfor %}</table></details>{% endif %}
{{ merged_tree(g.id) }}
<p class="acts"><a href="{{ g.link }}">פתיחת המשימה</a> · <a href="{{ url_for('task_split_view', site_id=s['id'], task_id=g.id) }}" target="_blank" rel="noopener">פיצול</a>{% if can_manage %} · <a href="{{ url_for('task_edit', task_id=g.id, next=request.full_path) }}">עריכה</a>
 · <form method="post" action="{{ url_for('task_cancel', task_id=g.id) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button onclick="return confirm('למחוק את המשימה מהרשימה? אפשר לשחזר מהמסד.')" style="background:none;border:none;color:#B00020;cursor:pointer;padding:0;font:inherit">מחק</button></form>
{% if g.parent and is_supervisor %} · <form method="post" action="{{ url_for('task_release', task_id=g.id) }}" style="display:inline"><input type="hidden" name="next" value="{{ request.full_path }}"><button style="background:none;border:none;color:#5B2C91;cursor:pointer;padding:0;font:inherit">שחרר מהמשימה הראשית</button></form>{% endif %}{% endif %}</p>
{% if can_manage %}<form method="post" action="{{ url_for('task_dash_flag', task_id=g.id) }}" style="margin:0 0 8px"><input type="hidden" name="next" value="{{ request.full_path }}"><label><input type="checkbox" {% if g.dash %}checked{% endif %} onchange="this.form.submit()"> הצג בלוח הבקרה (דחוף)</label></form>{% endif %}
</div>
<hr style="border:0;border-top:4px solid #E2E8F0;margin:22px 0">
{% else %}<p>אין משימות.</p>
{% endfor %}
{{ pager(task_page) }}
{% if dec_rows %}
<h3>החלטות</h3>
<table><tr><th>תאריך</th><th>נושא</th><th>החלטה</th></tr>
{% for e in dec_rows %}<tr><td>{{ e.date.strftime('%d.%m.%y') if e.date else '' }}</td><td>{{ hl(e.topic, terms) }}</td><td>{{ hl(e.text, terms) }}</td></tr>{% endfor %}</table>
{% endif %}
{% if draft_rows %}
<h3>שורות בטיוטות (לא פורסמו)</h3>
<table><tr><th>תאריך</th><th>מספר</th><th>נושא</th><th>רישום</th></tr>
{% for e in draft_rows %}<tr><td>{{ e.date.strftime('%d.%m.%y') if e.date else '' }}</td><td>{{ e.no }}</td><td>{{ hl(e.topic, terms) }}</td><td>{{ hl(e.text, terms) }}</td></tr>{% endfor %}</table>
{% endif %}
{% if loose_rows %}
<h3>שורות פרוטוקול שלא הפכו למשימה</h3>
<table><tr><th>תאריך</th><th>מספר</th><th>נושא</th><th>רישום</th></tr>
{% for e in loose_rows %}<tr><td>{{ e.date.strftime('%d.%m.%y') if e.date else '' }}</td><td>{{ e.no }}</td><td>{{ hl(e.topic, terms) }}</td><td>{{ hl(e.text, terms) }}</td></tr>{% endfor %}</table>
{% endif %}
{% endif %}
{% if kind == 'משימות' and (active or not q) %}
<table id="rows-h"><tr>{% for h in task_heads %}<th><a href="{{ h['url'] }}">{{ h['label'] }} {{ h['arrow'] }}</a></th>{% endfor %}</tr>
{% for t in task_rows.rows %}<tr><td>{{ hl(t['public_no']|pubno, terms) }}</td><td>{{ hl(t['topic'], terms) }}</td>
<td>{{ hl(t['text'], terms) }}{{ merged_tree(t['id']) }}</td><td>{{ hl(t['assignee_text'], terms) }}</td>
<td>{{ hl(t['target_text'], terms) }}</td><td><span class="pill {{ sclass.get(t['status'], '') }}" role="button" tabindex="0" title="שינוי סטטוס" onclick="this.nextElementSibling.showModal()">{{ hl(t['status'], terms) }}</span><dialog style="text-align:right;min-width:260px">
<form method="post" action="{{ url_for('task_status', task_id=t['id']) }}" data-ajax>
<p><b>{{ t['public_no']|pubno }}</b> {{ t['text'] }}</p>
<p><select name="status" style="width:100%">{% for o in status_options %}<option {% if o == t['status'] %}selected{% endif %}>{{ o }}</option>{% endfor %}</select></p>
<p><input name="by" placeholder="מי טיפל" style="width:100%"></p>
<p><button>עדכון</button> <button type="button" onclick="this.closest('dialog').close()">ביטול</button></p>
</form></dialog></td>
<td><form method="post" action="{{ url_for('task_print_flag', task_id=t['id']) }}">
<input type="hidden" name="next" value="{{ request.full_path }}">
<input type="checkbox" {% if t['print_flag'] %}checked{% endif %} onchange="this.form.submit()" title="סמן להדפסה"></form>
<form method="post" action="{{ url_for('task_cancel', task_id=t['id']) }}" onsubmit="return confirm('לסמן את המשימה כבוטלה? אפשר לשחזר דרך היסטוריית הסטטוס.')" style="margin-top:4px">
<input type="hidden" name="next" value="{{ request.full_path }}"><button title="ביטול המשימה (נשמרת במערכת)">מחיקה</button></form></td></tr>
{% else %}<tr><td colspan="7">אין תוצאות</td></tr>{% endfor %}</table>
{{ pager(task_rows) }}
{% endif %}
{% if kind == 'החלטות' %}
<table><tr>{% for h in dec_heads %}<th><a href="{{ h['url'] }}">{{ h['label'] }} {{ h['arrow'] }}</a></th>{% endfor %}</tr>
{% for d in decisions %}<tr><td>{{ hl(d['topic'], terms) }}</td><td>{{ hl(d['text'], terms) }}</td>
<td>{{ d['decided_on'] or '' }}</td><td>{{ d['source'] or '' }}</td></tr>
{% else %}<tr><td colspan="4">אין החלטות תואמות</td></tr>{% endfor %}</table>
{% endif %}
"""
    ctx = dict(embed=embed, can_manage=is_task_manager(current_contact(), site_id),
               is_supervisor=is_supervisor(current_contact(), site_id), q=q, kind=kind, view=view, status=status, topic=topic, contact_id=contact_id, terms=terms,
        active=active, statuses=statuses, topics=topics, contacts=contacts, tasks=tasks, decisions=decisions,
        shown=shown, everything=everything, task_groups=task_groups, dec_rows=dec_rows, draft_rows=draft_rows,
        task_page=paginate(task_groups, "tp", per=20, anchor="groups-h"), task_rows=paginate(tasks, "tp", anchor="rows-h"),
        loose_rows=loose_rows, mention_total=mention_total, done_n=done_n, open_n=open_n, most_repeated=most_repeated, hl=highlight, s=s, url_for=url_for, sort=sort, direction=direction,
        task_heads=task_heads, dec_heads=dec_heads, sclass=STATUS_CLASS, status_options=task_status_names())
    if embed:
        return render_template_string(search_body, **ctx)
    return page("חיפוש וחיתוך - " + s["name"], search_body, **ctx)


@app.route("/sites/<int:site_id>/audit")
def site_audit(site_id):
    """Audit of published protocols: the same protocol recorded twice, and continuity per kind.
    A weekly protocol is expected every 7 days; other kinds only show the gap."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    meetings = db().execute(
        "SELECT * FROM meetings WHERE site_id=? AND status='published' ORDER BY id", (site_id,)).fetchall()
    items = []
    for m in meetings:
        rows = [r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")]
        dates = Counter(parse_date(r.get("meeting_date")) for r in rows if r.get("meeting_date"))
        day = dates.most_common(1)[0][0] if dates else None
        content = sorted([str(r.get("number") or ""), r.get("topic") or "", r.get("task") or "", r.get("target") or ""]
                         for r in rows)
        items.append({"m": m, "day": day, "rows": len(rows), "gap": None, "flags": [],
                      "fp": hashlib.sha1(json.dumps(content, ensure_ascii=False).encode()).hexdigest()})

    # Duplicates: same kind and date, or the same content under another meeting.
    for i, a in enumerate(items):
        if a["day"] is None:
            a["flags"].append("תאריך לא זוהה")
        for b in items[:i]:
            if a["day"] and b["day"] == a["day"] and norm_kind(b["m"]["kind"]) == norm_kind(a["m"]["kind"]):
                a["flags"].append(f"כפילות תאריך עם פגישה #{b['m']['id']}")
                break
        for b in items[:i]:
            if a["rows"] and b["fp"] == a["fp"]:
                a["flags"].append(f"תוכן זהה לפגישה #{b['m']['id']}")
                break

    # Continuity per kind, in date order.
    by_kind = {}
    for it in items:
        by_kind.setdefault(norm_kind(it["m"]["kind"]), []).append(it)
    for kind, its in by_kind.items():
        its.sort(key=lambda it: (it["day"] or "9999-99-99", it["m"]["id"]))
        prev = None
        for it in its:
            if prev and prev["day"] and it["day"]:
                gap = (dt.date.fromisoformat(it["day"]) - dt.date.fromisoformat(prev["day"])).days
                it["gap"] = gap
                if kind == "ביצוע" and gap != 7:  # execution (weekly) protocols come every 7 days
                    it["flags"].append(f"פער של {gap} ימים (צפוי 7)")
            prev = it

    items.sort(key=lambda it: (it["day"] or "9999-99-99", it["m"]["id"]))
    problems = sum(1 for it in items if it["flags"])
    return page("ביקורת פרוטוקולים - " + s["name"], """
<p class="note">נבדקו {{ items|length }} פרוטוקולים שפורסמו. עם בעיה: {{ problems }}.
המחזור השבועי צפוי כל 7 ימים. בסוגים אחרים מוצג רק הפער בין הפגישות.</p>
<table><tr><th>סוג</th><th>תאריך</th><th>מזהה</th><th>שם קובץ</th><th>שורות</th><th>ימים מהקודם</th><th>בדיקה</th><th>פעולות</th></tr>
{% for it in items %}<tr{% if it['flags'] %} class="overdue"{% endif %}><td>{{ it['m']['kind'] }}</td><td>{{ it['day'] or '' }}</td>
<td>#{{ it['m']['id'] }}</td><td><bdi class="fname">{{ it['m']['source_name'] or '' }}</bdi></td><td>{{ it['rows'] }}</td>
<td>{{ it['gap'] if it['gap'] is not none else '' }}</td><td>{{ it['flags']|join(' · ') if it['flags'] else 'תקין' }}</td>
<td><a href="{{ url_for('meeting_view', meeting_id=it['m']['id']) }}">פתיחה</a>
<form method="post" action="{{ url_for('meeting_update', meeting_id=it['m']['id']) }}" style="display:inline">
<input type="date" name="meeting_date" value="{{ it['m']['meeting_date'] or '' }}"> <select name="kind">{% for k in ['ביצוע', 'תכנון להיתר', 'שימור', 'סופרפוזיציה'] %}<option{% if norm_kind(it['m']['kind']) == k %} selected{% endif %}>{{ k }}</option>{% endfor %}</select> <button>שמירה</button></form>
<form method="post" action="{{ url_for('meeting_delete', meeting_id=it['m']['id']) }}" style="display:inline" onsubmit="return confirm('למחוק את הפרוטוקול ואת המשימות שנוצרו רק ממנו? הפעולה אינה הפיכה.')">
<input type="hidden" name="confirm" value="מחק"><button>מחיקה</button></form></td></tr>
{% else %}<tr><td colspan="8">אין פרוטוקולים שפורסמו</td></tr>{% endfor %}</table>
""", s=s, items=items, problems=problems, norm_kind=norm_kind)


@app.route("/meetings/<int:meeting_id>/update", methods=["POST"])
def meeting_update(meeting_id):
    """Correct the protocol date and kind. Tasks keep their own dates; only the protocol record changes."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    try:
        day = dt.date.fromisoformat(request.form.get("meeting_date", "")).isoformat()
    except ValueError:
        day = m["meeting_date"]
    kind = norm_kind(request.form.get("kind") or m["kind"])
    if kind not in PROTOCOL_KINDS:
        abort(400)
    db().execute("UPDATE meetings SET meeting_date=?, kind=? WHERE id=?", (day, kind, meeting_id))
    db().commit()
    return redirect(url_for("site_audit", site_id=m["site_id"]))


@app.route("/sites/<int:site_id>/drafts/delete", methods=["POST"])
def site_drafts_delete(site_id):
    """Delete the drafts ticked on the protocols page: the platform admin, or a supervisor of this site.
    Published protocols are never touched here."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    d = db()
    for raw in request.form.getlist("ids"):
        if not raw.isdigit():
            continue
        mid = int(raw)
        if d.execute("SELECT 1 FROM meetings WHERE id=? AND site_id=? AND status!='published'",
                     (mid, site_id)).fetchone():
            d.execute("DELETE FROM admin_queue WHERE meeting_id=?", (mid,))
            d.execute("DELETE FROM meetings WHERE id=?", (mid,))
    d.commit()
    return redirect(url_for("site_protocols", site_id=site_id))


@app.route("/meetings/<int:meeting_id>/delete", methods=["POST"])
def meeting_delete(meeting_id):
    """Delete a protocol and the tasks that came only from it (with what was recorded against them)."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    if request.form.get("confirm") != "מחק":
        abort(400)
    d = db()
    task_ids = [r[0] for r in d.execute(
        "SELECT DISTINCT task_id FROM task_occurrences WHERE meeting_id=?", (meeting_id,)).fetchall()]
    d.execute("DELETE FROM task_occurrences WHERE meeting_id=?", (meeting_id,))
    d.execute("DELETE FROM task_images WHERE meeting_id=?", (meeting_id,))
    d.execute("DELETE FROM task_targets WHERE meeting_id=?", (meeting_id,))
    d.execute("DELETE FROM task_closure_pending WHERE meeting_id=?", (meeting_id,))
    d.execute("DELETE FROM admin_queue WHERE meeting_id=?", (meeting_id,))
    for tid in task_ids:
        if d.execute("SELECT 1 FROM task_occurrences WHERE task_id=?", (tid,)).fetchone() is None:
            delete_task_rows(tid)
    # tasks that stay and were last seen in this protocol now point at their latest remaining protocol
    for t in d.execute("SELECT id FROM tasks WHERE last_meeting_id=?", (meeting_id,)).fetchall():
        latest = d.execute(
            "SELECT o.meeting_id FROM task_occurrences o JOIN meetings mm ON mm.id = o.meeting_id "
            "WHERE o.task_id=? ORDER BY mm.meeting_date DESC, o.id DESC LIMIT 1", (t["id"],)).fetchone()
        d.execute("UPDATE tasks SET last_meeting_id=? WHERE id=?", (latest[0] if latest else None, t["id"]))
    d.execute("DELETE FROM meetings WHERE id=?", (meeting_id,))
    d.commit()
    return redirect(url_for("site_audit", site_id=m["site_id"]))


@app.route("/tasks/<int:task_id>/closure/<action>", methods=["POST"])
def task_closure(task_id, action):
    """A task that dropped out of a full protocol waits for the supervisor: close it or keep it open."""
    if action not in ("approve", "keep"):
        abort(400)
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), t["site_id"]):
        abort(403)
    if action == "approve" and not may_close_follow_up(current_contact(), t):
        return _task_reply(task_id, url_for("site_inbox", site_id=t["site_id"]), message=FOLLOW_UP_HELD)
    if db().execute("SELECT 1 FROM task_closure_pending WHERE task_id=?", (task_id,)).fetchone():
        db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (task_id,))
        if action == "approve":
            db().execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (dt.date.today().isoformat(), task_id))
            log_task_status(task_id, "בוצע", "נסגרה לאחר היעלמה מפרוטוקול מלא")
        db().commit()
    return _task_reply(task_id, url_for("site_warnings", site_id=t["site_id"]), hide=True,
                       message="הסגירה נשמרה." if action == "approve" else "המשימה נשארה פתוחה.")


@app.route("/sites/<int:site_id>/closure-bulk", methods=["POST"])
def closure_bulk(site_id):
    """Decide many waiting closures at once: close as done, keep open, or mark for information."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    action = request.form.get("action")
    if action not in ("approve", "keep", "info"):
        abort(400)
    ids = [int(x) for x in request.form.getlist("task_id") if x.isdigit()]
    who = " ".join((request.form.get("info_for") or "").split())[:60]
    rows = db().execute(
        f"""SELECT t.id FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id
            WHERE t.site_id=? AND t.id IN ({",".join("?" * len(ids)) or "NULL"})""", (site_id, *ids)).fetchall()
    today = dt.date.today().isoformat()
    me, held = current_contact(), 0
    for (tid,) in rows:
        if action == "approve" and not may_close_follow_up(
                me, db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()):
            held += 1  # a follow-up task waits for the protocol's approver or the admin
            continue
        db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (tid,))
        if action == "approve":
            db().execute("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", (today, tid))
            log_task_status(tid, "בוצע", "נסגרה לאחר היעלמה מפרוטוקול מלא")
        elif action == "info":
            db().execute("UPDATE tasks SET status='לידיעה', info_for=? WHERE id=?", (who or None, tid))
            log_task_status(tid, "לידיעה")
    db().commit()
    word = {"approve": "נסגרו כבוצע", "keep": "נשארו פתוחות", "info": f"סומנו לידיעת {who}" if who else "סומנו לידיעה"}[action]
    flash(f"{len(rows) - held} משימות {word}." + (f" {held} משימות מעקב לא נסגרו: הן נסגרות רק באישור מי שאישר את הפרוטוקול או מנהל המערכת." if held else ""))
    return redirect(url_for("site_warnings", site_id=site_id))


@app.route("/tasks/<int:task_id>/comments", methods=["POST"])
def task_comment_add(task_id):
    """A comment on a task: by the supervisor, or by a person the task is assigned to (their reply).
    Everyone else only views. A comment from the person handling it is sent to the supervisor."""
    t = db().execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone() or abort(404)
    me = current_contact()
    manager = is_task_manager(me, t["site_id"])
    if not (manager or _assigned_cached(me, task_id)):
        abort(403)
    text = (request.form.get("text") or "").strip()[:COMMENT_MAX]
    if text:
        db().execute("INSERT INTO task_comments(task_id, contact_id, text, created_at) VALUES (?,?,?,?)",
                     (task_id, me["id"], text, dt.datetime.now().isoformat(timespec="minutes")))
        db().commit()
        if not manager:
            notify_task_comment(t, f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"], text)
    if _wants_json():
        return jsonify(ok=bool(text), message="ההערה נשמרה ונשלחה למפקח." if text else "לא נכתבה הערה.")
    flash("ההערה נשמרה." if text else "לא נכתבה הערה.")
    return redirect(_safe_next(request.form.get("next"), url_for("site_view", site_id=t["site_id"])))


COMMENT_MAX = 1000


def task_comments_map(task_ids, per_task=2):
    """task id -> its newest comments (who, at, text), newest first, for one page of tasks."""
    ids = list(task_ids)
    out = {}
    if not ids:
        return out
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        rows = db().execute(
            f"""SELECT tc.task_id, tc.text, tc.created_at, c.first_name, c.last_name, c.email
                FROM task_comments tc LEFT JOIN contacts c ON c.id = tc.contact_id
                WHERE tc.task_id IN ({",".join("?" * len(part))}) ORDER BY tc.created_at DESC, tc.id DESC""",
            part).fetchall()
        for r in rows:
            lst = out.setdefault(r["task_id"], [])
            if len(lst) < per_task:
                who = f"{r['first_name'] or ''} {r['last_name'] or ''}".strip() or (r["email"] or "")
                lst.append({"who": who, "at": (r["created_at"] or "").replace("T", " "), "text": r["text"]})
    return out


def notify_task_comment(task, by_name, text):
    notify_task_event(task, f"משימה {task_label(task)} ({task['topic'] or 'ללא נושא'}): {by_name} הוסיף/ה הערה: {text[:300]}")


@app.route("/tasks/<int:task_id>/docs", methods=["POST"])
def task_doc_add(task_id):
    t = _guard_task(task_id)
    name = (request.form.get("name") or "").strip()
    if name:
        db().execute("INSERT INTO task_docs(task_id, name, created_at) VALUES (?,?,?)",
                     (task_id, name, dt.datetime.now().isoformat(timespec="minutes")))
        db().commit()
    return redirect(url_for("site_view", site_id=t["site_id"]))


@app.route("/u/<token>", methods=["GET", "POST"])
def task_link_view(token):
    """A comment on one task, reached from a personal link. No login: the link itself is the access.
    For now only the supervisor changes the status; the person handling the task replies with a comment."""
    row = db().execute("SELECT * FROM task_links WHERE token_hash=?",
                       (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    if row is None or row["expires_at"] < dt.datetime.now().isoformat(timespec="minutes"):
        abort(404)
    t = db().execute("SELECT * FROM tasks WHERE id=?", (row["task_id"],)).fetchone() or abort(404)
    c = db().execute("SELECT * FROM contacts WHERE id=?", (row["contact_id"],)).fetchone() or abort(404)
    name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() or c["email"]
    message = ""
    if request.method == "POST":
        comment = (request.form.get("comment") or "").strip()
        doc = (request.form.get("doc") or "").strip()
        if doc:
            comment = (comment + "\n" if comment else "") + f"אסמכתא: {doc}"
        comment = comment[:COMMENT_MAX]
        if comment:
            db().execute("INSERT INTO task_comments(task_id, contact_id, text, created_at) VALUES (?,?,?,?)",
                         (t["id"], c["id"], comment, dt.datetime.now().isoformat(timespec="minutes")))
            db().commit()
            notify_task_comment(t, name, comment)
            message = "ההערה נשמרה ונשלחה למפקח."
        else:
            message = "לא נכתבה הערה."
        if _wants_json():
            return jsonify(ok=bool(comment), status=t["status"], css=STATUS_CLASS.get(t["status"], ""), message=message)
    comments = task_comments_map([t["id"]], per_task=5).get(t["id"], [])
    return page("הערה על משימה", """
<h2>הערה על משימה {{ t['public_no']|pubno }}</h2>
<p><b>{{ t['topic'] or '' }}</b></p><p>{{ t['text'] }}</p>
<p class="note">סטטוס נוכחי: <span id="status-now">{{ t['status'] }}</span>{% if t['status'] == 'לידיעה' and t['info_for'] %} · לידיעת {{ t['info_for'] }}{% endif %}</p>
{% if message %}<p class="flash">{{ message }}</p>{% endif %}
{% for m in comments %}<p class="note tcomment">💬 {{ m.who }} · {{ m.at }}: {{ m.text }}</p>{% endfor %}
<form method="post" data-ajax>
<label>הערה למפקח<br><textarea name="comment" rows="4" style="width:100%" maxlength="1000" placeholder="מה נעשה, מה חסר, מתי יסתיים"></textarea></label>
<label>אסמכתא (לא חובה: שם מסמך או קישור)<br><input name="doc" style="width:100%"></label>
<p class="note">את הסטטוס משנה המפקח, לפי ההערה שלך.</p>
<p><button>שליחת הערה</button></p>
</form>
""", t=t, message=message, comments=comments)


@app.route("/sites/<int:site_id>/send-links", methods=["GET", "POST"])
def site_send_links(site_id):
    """Send each responsible person a personal link per task, by the channel chosen in the table."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    if not is_supervisor(me, site_id):
        abort(403)
    rows = db().execute(
        """SELECT a.contact_id, c.first_name, c.last_name, c.email, t.id AS task_id, t.public_no, t.topic, t.text
           FROM task_assignments a JOIN contacts c ON c.id = a.contact_id JOIN tasks t ON t.id = a.task_id
           WHERE t.site_id=? AND a.is_responsible=1 AND a.confirmed=1
             AND t.status NOT IN ('בוצע', 'לידיעה', 'בוטלה')
           ORDER BY c.first_name, c.last_name, t.public_no""", (site_id,)).fetchall()
    sent = None
    if request.method == "POST":
        groups = {}
        for r in rows:
            ch = request.form.get(f"ch_{r['task_id']}_{r['contact_id']}", "email")
            if ch == "none":
                continue
            groups.setdefault((r["contact_id"], ch), []).append(r)
        base = request.host_url.rstrip("/")
        messages = links = 0
        for (contact_id, ch), items in groups.items():
            c = db().execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone()
            lines = [f"שלום {c['first_name'] or ''}, נא לעדכן סטטוס למשימות הבאות:"]
            for it in items:
                token = make_task_link(it["task_id"], contact_id)
                links += 1
                lines.append(f"{task_label(it)} – {it['topic'] or ''}: {(it['text'] or '')[:120]}")
                lines.append(f"לעדכון: {base}/u/{token}")
            enqueue(site_id, c, "\n".join(lines), "מיידי", channel=ch)
            messages += 1
        db().commit()
        sent = (messages, links)
    return page("שליחת קישורי עדכון - " + s["name"], """
<h2>שליחת קישורי עדכון לאחראים</h2>
<p class="note">כל אחראי מקבל קישור אישי לכל משימה. הקישור פתוח לשבועיים ומאפשר לעדכן רק את המשימה שלו.</p>
{% if sent %}<p class="flash">נוצרו {{ sent[0] }} הודעות ו-{{ sent[1] }} קישורים.</p>{% endif %}
<form method="post">
<table><tr><th>אחראי</th><th>משימה</th><th>נושא</th><th>שליחה</th></tr>
{% for r in rows %}<tr><td>{{ r['first_name'] }} {{ r['last_name'] or '' }}</td><td>{{ r['public_no']|pubno }}</td><td>{{ r['topic'] or '' }}: {{ r['text'][:80] }}</td>
<td><select name="ch_{{ r['task_id'] }}_{{ r['contact_id'] }}"><option value="email">דוא"ל</option><option value="mobile">נייד</option><option value="none">לא לשלוח</option></select></td></tr>
{% else %}<tr><td colspan="4">אין משימות פתוחות עם אחראי מאושר</td></tr>{% endfor %}</table>
<p><button>שליחה</button></p>
</form>
<p class="note">במצב פיתוח כל ההודעות נשלחות לבעלים בלבד, עם שם הנמען המקורי בגוף ההודעה.</p>
""", rows=rows, sent=sent, s=s)


@app.route("/sites/<int:site_id>/protocol-search")
def site_protocol_search(site_id):
    """Search every row of every protocol, including rows that are not tasks."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    q = request.args.get("q", "")
    terms = [x.lower() for x in search_terms(q)]
    hits = []
    if terms:
        for m in db().execute("SELECT * FROM meetings WHERE site_id=? ORDER BY id", (site_id,)).fetchall():
            for r in json.loads(m["staged_rows"] or "[]"):
                text = " ".join(str(r.get(k) or "") for k in ("number", "topic", "task", "target", "meeting_date", "subject"))
                if all(term in text.lower() for term in terms):
                    hits.append({"kind": m["kind"], "meeting": m["id"], "row": r, "skip": bool(r.get("skip"))})
    return page("חיפוש בפרוטוקולים - " + s["name"], """
<p><a href="{{ url_for('site_search', site_id=s['id']) }}">חזרה לחיפוש</a></p>
<form method="get"><input name="q" value="{{ q }}" maxlength="200" placeholder="מילה או ביטוי"> <button>חיפוש</button></form>
{% if terms %}<p class="note">{{ hits|length }} תוצאות (עד 300 מוצגות)</p>
<table><tr><th>סוג</th><th>ישיבה</th><th>תאריך</th><th>סעיף</th><th>נושא</th><th>טקסט</th><th>יעד</th></tr>
{% for h in hits[:300] %}<tr><td>{{ h['kind'] }}</td><td>#{{ h['meeting'] }}</td><td>{{ h['row'].get('meeting_date') or '' }}</td>
<td>{{ h['row'].get('number') or '' }}</td><td>{{ h['row'].get('topic') or '' }}</td><td>{{ h['row'].get('task') or '' }}</td><td>{{ h['row'].get('target') or '' }}</td></tr>{% endfor %}</table>
{% endif %}
""", s=s, q=q, terms=terms, hits=hits)


INFO_MENU = """{% macro info_buttons(tid) %}<form method="post" data-ajax action="{{ url_for('task_triage', task_id=tid) }}" class="infofor"><input type="hidden" name="action" value="info">
{% for w in info_names %}<button class="secondary" name="info_for" value="{{ w }}">לידיעת {{ w }}</button>{% endfor %}
<details><summary>לידיעת… (הוסף)</summary><input name="info_for" maxlength="60" placeholder="למשל: היזם" aria-label="לידיעת מי" disabled> <button class="secondary">שמור</button></details></form>{% endmacro %}
<style>.infofor{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:0}.infofor summary{cursor:pointer;color:#1A56B8;padding:7px 8px}
.infofor details[open]{display:flex;flex-wrap:wrap;gap:6px;align-items:center}</style>
<script>
// The typed name counts only while its box is open; a preset button sends its own name.
document.addEventListener('toggle', function(e){
  var d = e.target; if (!d.closest || !d.closest('.infofor')) return;
  var i = d.querySelector('input'); i.disabled = !d.open; i.required = d.open; if (d.open) { i.focus(); }
}, true);
</script>
"""


def info_names_of(site_id):
    """The 'for whose information' choices: the contractor, the architect, then the names used on this site."""
    return list(dict.fromkeys(["הקבלן", "האדריכל"] + [r[0] for r in db().execute(
        """SELECT info_for FROM tasks WHERE site_id=? AND info_for IS NOT NULL AND info_for != ''
           GROUP BY info_for ORDER BY COUNT(*) DESC LIMIT 8""", (site_id,)).fetchall()]))


def heading_tasks(site_id):
    """Tasks of the site that are a section heading of the protocol ('חריגים מאושרים', 'תכנון'), not a task:
    short wording with no one assigned, no target and nothing done with them yet."""
    rows = db().execute(
        """SELECT t.id, t.public_no, t.topic, t.text, t.status, t.assignee_text, t.target_text FROM tasks t
           WHERE t.site_id=? AND t.status NOT IN ('בוטלה', 'בוצע', 'לידיעה')
             AND NOT EXISTS (SELECT 1 FROM task_assignments a WHERE a.task_id=t.id)
           ORDER BY t.public_no""", (site_id,)).fetchall()
    return [r for r in rows if looks_like_heading(r["text"], r["assignee_text"], r["target_text"])]


@app.route("/sites/<int:site_id>/heading-rows", methods=["GET", "POST"])
def site_heading_rows(site_id):
    """Section headings that were recorded as tasks: the marked ones are cancelled (status בוטלה, nothing is erased)."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    rows = heading_tasks(site_id)
    if request.method == "POST":
        ids = {r["id"] for r in rows} & {int(x) for x in request.form.getlist("task_id") if x.isdigit()}
        for tid in ids:
            db().execute("UPDATE tasks SET status='בוטלה' WHERE id=?", (tid,))
            db().execute("DELETE FROM task_closure_pending WHERE task_id=?", (tid,))
            log_task_status(tid, "בוטלה", "כותרת בפרוטוקול, לא משימה")
        db().commit()
        flash(f"{len(ids)} כותרות בוטלו. הן לא יופיעו ברשימות, ואפשר למצוא אותן בחיפוש לפי סטטוס 'בוטלה'.")
        return redirect(url_for("site_warnings", site_id=site_id))
    return page("כותרות שנקלטו כמשימות - " + s["name"], """
<p class="note">שורות קצרות מהפרוטוקול שאין בהן פעולה, אחראי או יעד: כותרות של פרק, לא משימות.
סמנו את אלה לביטול. משימה שמבוטלת לא נמחקת, ואפשר למצוא אותה בחיפוש לפי סטטוס.
מעכשיו שורות כאלה לא נקלטות כמשימות.</p>
{% if rows %}<form method="post">
<p><label><input type="checkbox" checked onclick="document.querySelectorAll('.hrow').forEach(function(b){ b.checked = this.checked; }, this)"> סימון הכול</label></p>
<table class="cards"><tr><th></th><th>פתיחה</th><th>נושא</th><th>השורה</th><th>סטטוס</th></tr>
{% for r in rows %}<tr><td data-label="ביטול"><input type="checkbox" class="hrow" name="task_id" value="{{ r['id'] }}" checked aria-label="ביטול {{ r['text'] }}"></td>
<td data-label="פתיחה">{{ r['public_no']|pubno }}</td><td data-label="נושא">{{ r['topic'] or '' }}</td><td data-label="השורה"><b>{{ r['text'] }}</b></td><td data-label="סטטוס">{{ r['status'] }}</td></tr>{% endfor %}</table>
<p><button class="primary">ביטול {{ rows|length }} המסומנות</button> <a href="{{ url_for('site_warnings', site_id=s['id']) }}">חזרה להתרעות</a></p></form>
{% else %}<p>לא נמצאו כותרות שנקלטו כמשימות. <a href="{{ url_for('site_warnings', site_id=s['id']) }}">חזרה להתרעות</a></p>{% endif %}
""", rows=rows, s=s)


def _by_topic(rows):
    """[(topic, rows)] in the order of the topics' names; rows with no topic come last."""
    groups = {}
    for r in rows:
        groups.setdefault((r["topic"] or "").strip() or "ללא נושא", []).append(r)
    return sorted(groups.items(), key=lambda kv: (kv[0] == "ללא נושא", kv[0]))


@app.route("/sites/<int:site_id>/warnings")
def site_warnings(site_id):
    """Things to fix: the same person recorded more than once, tasks with no one assigned, and
    names that still wait for the supervisor. The name check is run again first."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    purge_expired_guests()
    rematch_site(site_id)
    people = db().execute(
        """SELECT c.id, c.first_name, c.last_name, c.email, c.org, m.site_role
           FROM memberships m JOIN contacts c ON c.id = m.contact_id WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0
           ORDER BY c.first_name, c.last_name, c.id""", (site_id,)).fetchall()
    groups = {}
    for p in people:
        key = ((p["first_name"] or "").strip(), (p["last_name"] or "").strip())
        if key[0] and key[1]:
            groups.setdefault(key, {})
            groups[key].setdefault(p["id"], {"email": p["email"], "org": p["org"] or "", "roles": []})
            groups[key][p["id"]]["roles"].append(p["site_role"])
    duplicates = [{"name": f"{k[0]} {k[1]}", "records": list(v.values())}
                  for k, v in groups.items() if len(v) > 1]
    unassigned = db().execute(
        """SELECT t.id, t.public_no, t.topic, t.text, t.assignee_text FROM tasks t
           WHERE t.site_id=? AND t.status NOT IN ('בוצע', 'לידיעה', 'בוטלה')
             AND NOT EXISTS (SELECT 1 FROM task_assignments a WHERE a.task_id=t.id)
           ORDER BY t.public_no""", (site_id,)).fetchall()
    pending = db().execute(
        """SELECT t.id AS task_id, t.public_no, t.topic, t.text, a.raw_name, a.contact_id, c.first_name, c.last_name, c.org
           FROM task_assignments a JOIN tasks t ON t.id = a.task_id JOIN contacts c ON c.id = a.contact_id
           WHERE t.site_id=? AND t.status NOT IN ('בוצע', 'בוטלה') AND a.confirmed=0 ORDER BY t.public_no""", (site_id,)).fetchall()
    choices = site_people(site_id)
    closures = db().execute(
        """SELECT t.id, t.public_no, t.topic, t.text FROM task_closure_pending p
           JOIN tasks t ON t.id = p.task_id WHERE t.site_id=? ORDER BY t.public_no""", (site_id,)).fetchall()
    info_names = info_names_of(site_id)
    return page("התרעות - " + s["name"], """
""" + INFO_MENU + """
<p class="flash" style="background:#E3F0FF;color:#123E85">כל ההחלטות שבדף הזה נמצאות עכשיו גם ב<a href="{{ url_for('site_inbox', site_id=s['id']) }}"><b>תיבת החלטות</b></a>, עם הצעה מוכנה לכל שורה.</p>
<p><input id="warn-q" type="search" placeholder="חיפוש בכל הדף: שם, משימה, מייל, מספר..." style="width:100%;max-width:460px;padding:8px"> <span id="warn-n" class="note"></span></p>
<h3>אנשי קשר כפולים (אותו שם, יותר מרשומה אחת) - מומלץ למחוק את הכפילות</h3>
<table><tr><th>שם</th><th>רשומות</th></tr>
{% for d in duplicates %}<tr><td>{{ d['name'] }}</td><td>{% for r in d['records'] %}{{ r['email'] if show_email else '' }} ({{ r['org'] }}: {{ r['roles']|join(', ') }})<br>{% endfor %}</td></tr>
{% else %}<tr><td colspan="2">אין כפילויות</td></tr>{% endfor %}</table>
{% if headings %}<p class="flash" style="background:#FFF4D6;color:#5C3B00">נמצאו {{ headings|length }} כותרות של פרקים מהפרוטוקול שנקלטו כמשימות (למשל "{{ headings[0]['text'] }}").
<a href="{{ url_for('site_heading_rows', site_id=s['id']) }}"><b>בדיקה וביטול</b></a></p>{% endif %}
<h3>לבדיקה: לא הופיעה בפרוטוקול המלא האחרון · <span id="cl-total">{{ closures|length }}</span></h3>
{% if closures %}<p class="note" style="margin-top:0">משימות שנעלמו מהפרוטוקול האחרון. החליטו לכל אחת: נסגרה, נשארת פתוחה, או לידיעה בלבד.</p>
<form id="bulk-close" method="post" action="{{ url_for('closure_bulk', site_id=s['id']) }}" class="clbar">
<label class="clall"><input type="checkbox" id="bulk-all"> סימון הכול</label> <b id="bulk-n">0 נבחרו</b>
<span class="clbar-acts"><button name="action" value="approve" class="cl-done">✓ סגירה כבוצע</button>
<button name="action" value="keep" class="secondary">השארה פתוחה</button>
<span class="clinfo-bulk"><select name="info_for" aria-label="לידיעת מי"><option value="">לידיעה</option>{% for w in info_names %}<option value="{{ w }}">לידיעת {{ w }}</option>{% endfor %}</select><button name="action" value="info" class="secondary">סמן</button></span></span></form>
{% for topic, items in closure_groups %}<details class="clgrp" open data-grp><summary><input type="checkbox" class="grp-all" aria-label="סימון כל {{ topic }}" onclick="event.stopPropagation()"> <b>{{ topic }}</b> <span class="clcnt">{{ items|length }}</span></summary>
{% for c in items %}<div class="clrow" data-row>
<input type="checkbox" form="bulk-close" name="task_id" value="{{ c['id'] }}" class="bulk-one" aria-label="בחירת משימה {{ c['public_no']|pubno }}">
<div class="cltext"><span class="cldate">{{ c['public_no']|pubno }}</span> {{ c['text'] }}{{ pic_mark(c['id']) }}</div>
<div class="clacts">
<form method="post" data-ajax action="{{ url_for('task_closure', task_id=c['id'], action='approve') }}"><button class="cl-done" title="סגירה כבוצע">✓ בוצע</button></form>
<form method="post" data-ajax action="{{ url_for('task_closure', task_id=c['id'], action='keep') }}"><button class="secondary" title="השארה פתוחה">פתוחה</button></form>
<details class="clmenu"><summary>לידיעה ▾</summary><div class="clpop">{{ info_buttons(c['id']) }}</div></details>
</div></div>{% endfor %}</details>{% endfor %}
{% else %}<p>אין סגירות ממתינות</p>{% endif %}
<style>
.clbar{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;background:#fff;border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin:8px 0;position:sticky;top:0;z-index:6;box-shadow:0 2px 6px rgba(0,0,0,.06)}
.clbar-acts{display:flex;flex-wrap:wrap;gap:8px;margin-inline-start:auto}.clbar.none .clbar-acts{opacity:.45}
.clinfo-bulk{display:inline-flex;gap:4px}.clall{display:inline-flex;gap:6px;align-items:center}
button.cl-done{background:#2E7D32;border-color:#2E7D32;color:#fff}button.cl-done:hover{background:#245F27}
.clgrp{background:#fff;border:1px solid var(--line);border-radius:12px;margin:0 0 10px;overflow:visible}
.clgrp>summary{display:flex;gap:10px;align-items:center;padding:10px 14px;cursor:pointer;font-size:1.0625rem;background:var(--gray-light);border-radius:12px}
.clgrp[open]>summary{border-radius:12px 12px 0 0;border-bottom:1px solid var(--line)}
.clcnt{background:#2F3B4C;color:#fff;border-radius:11px;padding:0 9px;font-size:0.8125rem;font-weight:700}
.clrow{display:flex;gap:12px;align-items:center;padding:8px 14px;border-top:1px solid #EEF0F3}.clrow:first-of-type{border-top:0}
.clrow:hover{background:#FAFBFC}.clrow input.bulk-one{width:20px;height:20px;flex:none}
.cltext{flex:1;min-width:0;line-height:1.45}.cldate{color:var(--gray);font-size:0.8125rem;white-space:nowrap;margin-inline-end:4px}
.clacts{display:flex;gap:6px;flex:none;align-items:center}.clacts form{margin:0}.clacts button{padding:6px 12px;min-height:36px}
.clmenu{position:relative}.clmenu>summary{list-style:none;cursor:pointer;border:1px solid var(--gray-line);border-radius:6px;padding:6px 12px;min-height:36px;display:flex;align-items:center;background:#fff;font-size:0.9375rem}
.clmenu>summary::-webkit-details-marker{display:none}
.clpop{position:absolute;inset-inline-end:0;top:calc(100% + 4px);z-index:8;background:#fff;border:1px solid var(--gray-line);border-radius:10px;box-shadow:0 6px 18px rgba(0,0,0,.15);padding:8px;min-width:220px}
.clpop .infofor{flex-direction:column;align-items:stretch}.clpop .infofor button{width:100%}
@media (max-width:640px){.clrow{flex-wrap:wrap;padding:10px 12px}.cltext{flex:1 1 calc(100% - 40px)}.clacts{width:100%;padding-inline-start:32px}.clacts>*{flex:1}.clacts button,.clmenu>summary{width:100%;justify-content:center;min-height:44px}
.clbar-acts{margin:0;width:100%}.clbar-acts>*{flex:1}}
</style>
<script>
(function(){
  var bar = document.getElementById('bulk-close'); if (!bar) return;
  var all = document.getElementById('bulk-all'), n = document.getElementById('bulk-n');
  function visible(list){ return Array.prototype.filter.call(list, function(b){ return b.offsetParent !== null; }); }
  function count(){
    var k = document.querySelectorAll('.bulk-one:checked').length;
    n.textContent = k + ' נבחרו'; bar.classList.toggle('none', !k);
    document.querySelectorAll('[data-grp]').forEach(function(g){
      var items = g.querySelectorAll('.clrow');
      g.querySelector('.clcnt').textContent = items.length;
      if (!items.length) { g.remove(); }
    });
    document.getElementById('cl-total').textContent = document.querySelectorAll('.clrow').length;
  }
  all.addEventListener('change', function(){ visible(document.querySelectorAll('.bulk-one')).forEach(function(b){ b.checked = all.checked; }); count(); });
  document.addEventListener('change', function(e){
    var t = e.target;
    if (t.classList && t.classList.contains('grp-all')) { t.closest('[data-grp]').querySelectorAll('.bulk-one').forEach(function(b){ b.checked = t.checked; }); }
    if (t.classList && (t.classList.contains('bulk-one') || t.classList.contains('grp-all'))) { count(); }
  });
  document.addEventListener('row-gone', count);
  // one open menu at a time; a click elsewhere closes it
  document.addEventListener('click', function(e){
    document.querySelectorAll('.clmenu[open]').forEach(function(m){ if (!m.contains(e.target)) { m.open = false; } });
  });
  bar.addEventListener('submit', function(e){
    if (!document.querySelectorAll('.bulk-one:checked').length) { e.preventDefault(); alert('לא נבחרו משימות'); }
  });
  // the page search also filters these rows
  var q = document.getElementById('warn-q');
  if (q) q.addEventListener('input', function(){
    var term = q.value.trim().toLowerCase();
    document.querySelectorAll('.clrow').forEach(function(r){
      var g = r.closest('[data-grp]');
      r.style.display = (!term || (r.textContent + ' ' + g.querySelector('summary').textContent).toLowerCase().indexOf(term) !== -1) ? '' : 'none';
    });
    document.querySelectorAll('[data-grp]').forEach(function(g){
      g.style.display = visible(g.querySelectorAll('.clrow')).length || !term ? '' : 'none';
      if (term) { g.open = true; }
    });
  });
  count();
})();
</script>
<h3>שיוכים הממתינים לאישור המפקח (שם חלקי או שם משותף לכמה אנשים)</h3>
<table><tr><th>משימה</th><th>תיאור המשימה</th><th>הטקסט בפרוטוקול</th><th>איש קשר מוצע</th><th>ארגון</th></tr>
{% for p in pending %}<tr><td>{{ p['public_no']|pubno }}</td><td style="min-width:260px">{{ p['topic'] or '' }}: {{ p['text'] }}</td>
<td>{{ p['raw_name'] }}</td>
<td><form method="post" action="{{ url_for('assign_task', task_id=p['task_id']) }}">
<select name="contact_id">{% for c in choices %}<option value="{{ c['id'] }}" {% if c['id'] == p['contact_id'] %}selected{% endif %}>{{ c|person }}</option>{% endfor %}</select>
<button>שייך</button></form></td><td>{{ p['org'] or '' }}</td></tr>
{% else %}<tr><td colspan="5">אין שיוכים ממתינים. לאישור השיוכים: <a href="{{ url_for('assignments', site_id=s['id']) }}">שיוך משימות</a></td></tr>{% endfor %}</table>
<h3>משימות פתוחות ללא שיוך לאיש קשר</h3>
<table><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th>לטיפול (כפי שכתוב)</th></tr>
{% for t in unassigned %}<tr><td>{{ t['public_no']|pubno }}</td><td>{{ t['topic'] or '' }}</td><td>{{ t['text'] }}</td>
<td>{{ t['assignee_text'] or '' }}
<form method="post" data-ajax action="{{ url_for('assign_task', task_id=t['id']) }}" style="margin-top:4px">
<select name="contact_id">{% for c in choices %}<option value="{{ c['id'] }}">{{ c|person }}</option>{% endfor %}</select>
<button>שייך</button></form>
{{ info_buttons(t['id']) }}
<form method="post" data-ajax action="{{ url_for('task_triage', task_id=t['id']) }}" style="margin-top:4px">
<button name="action" value="delete" class="secondary">בטל משימה</button></form></td></tr>
{% else %}<tr><td colspan="4">כל המשימות הפתוחות משויכות</td></tr>{% endfor %}</table>
<script>
(function(){
  var q=document.getElementById('warn-q'), n=document.getElementById('warn-n');
  if(!q) return;
  q.addEventListener('input', function(){
    var term=q.value.trim().toLowerCase(), shown=0, total=0, last=true;
    document.querySelectorAll('table tr').forEach(function(r){
      if(!r.querySelector('td')) return;
      if(r.classList.contains('warn-act')){ r.style.display = last ? '' : 'none'; return; }
      var hit = !term || r.textContent.toLowerCase().indexOf(term) !== -1;
      last = hit;
      r.style.display = hit ? '' : 'none';
      total++; if(hit) shown++;
    });
    n.textContent = term ? ('נמצאו ' + shown + ' מתוך ' + total + ' שורות') : '';
  });
})();
</script>
""", duplicates=duplicates, unassigned=unassigned, pending=pending, choices=choices, closures=closures, info_names=info_names,
        closure_groups=_by_topic(closures), headings=heading_tasks(site_id),
        show_email=can_see_emails(site_id), s=s, url_for=url_for)


@app.route("/sites/<int:site_id>/contacts/<int:contact_id>")
def contact_card(site_id, contact_id):
    """Personal details card of a contact on this site. Read-only."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    c = db().execute("SELECT id, first_name, last_name, org, role, phone, mobile, email, address FROM contacts WHERE id=?",
                     (contact_id,)).fetchone() or abort(404)
    if site_id not in _sites_of_contact(contact_id):
        abort(404)  # a person who is not on this site is not shown here
    roles = [r[0] for r in db().execute(
        "SELECT site_role FROM memberships WHERE site_id=? AND contact_id=? ORDER BY site_role",
        (site_id, contact_id)).fetchall()]
    tasks = db().execute(
        """SELECT t.id, t.public_no, t.topic, t.text, t.target_text, t.status, a.confirmed, a.is_responsible, a.is_cc FROM task_assignments a
           JOIN tasks t ON t.id = a.task_id WHERE t.site_id=? AND a.contact_id=? ORDER BY t.public_no""",
        (site_id, contact_id)).fetchall()
    f = request.args.get("f", "open")
    closed = CLOSED_STATUSES + INFO_STATUSES
    counts = {"open": sum(1 for t in tasks if t["status"] not in closed), "all": len(tasks)}
    by_status = Counter(t["status"] for t in tasks)
    st = request.args.get("status", "")
    if st:
        tasks = [t for t in tasks if t["status"] == st]
    elif f == "open":
        tasks = [t for t in tasks if t["status"] not in closed]
    name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()
    return page(f"כרטיס איש קשר: {name}" if name else "כרטיס איש קשר", """
<table>
{% if c['org'] %}<tr><th>ארגון</th><td>{{ c['org'] }}</td></tr>{% endif %}
{% if c['role'] %}<tr><th>תפקיד</th><td>{{ c['role'] }}</td></tr>{% endif %}
<tr><th>תפקיד באתר</th><td>{{ roles|join(', ') }}</td></tr>
{% if show_phone and c['phone'] %}<tr><th>טלפון</th><td><a href="tel:{{ c['phone'] }}" class="fname">{{ c['phone'] }}</a></td></tr>{% endif %}
{% if show_phone and c['mobile'] %}<tr><th>נייד</th><td><a href="tel:{{ c['mobile'] }}" class="fname">{{ c['mobile'] }}</a></td></tr>{% endif %}
{% if show_email and c['email'] %}<tr><th>דוא"ל</th><td><span class="fname">{{ c['email'] }}</span></td></tr>{% endif %}
{% if c['address'] %}<tr><th>כתובת</th><td>{{ c['address'] }}</td></tr>{% endif %}
</table>
<h2>משימות ({{ tasks|length }})</h2>
<div class="chips"><a href="{{ url_for('contact_card', site_id=s['id'], contact_id=c['id'], f='open') }}" {% if f == 'open' and not st %}class="on"{% endif %}>פתוחות <b>{{ counts.open }}</b></a>
<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=c['id'], f='all') }}" {% if f == 'all' and not st %}class="on"{% endif %}>כל הסטטוסים <b>{{ counts.all }}</b></a>
{% for k, n in by_status.most_common() %}<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=c['id'], status=k) }}" {% if st == k %}class="on"{% endif %}>{{ k }} <b>{{ n }}</b></a>{% endfor %}</div>
<table class="cards"><tr><th>משימה</th><th>יעד</th><th>סטטוס</th><th>תפקיד בשיוך</th></tr>
{% for t in tasks %}<tr><td data-label="משימה"><a href="{{ url_for('site_search', site_id=s['id'], kind='משימות', q=t['public_no'] or '') }}">{{ t['text'] }}</a><div class="note">{{ t['topic'] or '' }} · נפתחה {{ t['public_no']|pubno }}</div></td>
<td data-label="יעד">{{ t['target_text'] or '' }}</td><td data-label="סטטוס">{{ t['status'] }}</td>
<td>{% if not t['confirmed'] %}ממתין לאישור{% elif t['is_responsible'] %}אחראי לביצוע{% elif t['is_cc'] %}מכותב{% else %}לצפייה{% endif %}</td></tr>
{% else %}<tr><td colspan="4">אין משימות משויכות</td></tr>{% endfor %}</table>
<p><a href="{{ url_for('site_contacts', site_id=s['id']) }}">לכל אנשי הקשר</a></p>
""", c=c, roles=roles, tasks=tasks, f=f, st=st, counts=counts, by_status=by_status, show_email=can_see_emails(site_id), show_phone=can_see_phones(site_id),
        s=s, url_for=url_for)


@app.route("/sites/<int:site_id>/contacts")
def site_contacts(site_id):
    """Read-only list of the project's contacts, with the site roles each one holds."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = db().execute(
        """SELECT c.id, c.first_name, c.last_name, c.org, c.role AS title, c.phone, c.mobile, c.email,
                  c.password_hash IS NOT NULL AS has_login, COALESCE(c.must_change_password, 0) AS pw_temp, c.is_admin,
                  MAX(COALESCE(m.no_access, 0)) AS no_access,
                  GROUP_CONCAT(m.site_role, ', ') AS site_roles
           FROM contacts c JOIN memberships m ON m.contact_id = c.id
           WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0 GROUP BY c.id ORDER BY c.first_name, c.last_name""", (site_id,)).fetchall()
    can_edit = is_task_manager(current_contact(), site_id)
    missing = sum(1 for f in missing_people(site_id) if f["likely"]) if can_edit else 0
    open_by = dict(db().execute(
        f"""SELECT a.contact_id, COUNT(DISTINCT t.id) FROM task_assignments a JOIN tasks t ON t.id = a.task_id
            WHERE t.site_id=? AND t.merged_into IS NULL AND t.status NOT IN ({",".join("?" * len(CLOSED_STATUSES + INFO_STATUSES))})
            GROUP BY a.contact_id""", (site_id, *(CLOSED_STATUSES + INFO_STATUSES))).fetchall())
    return page("אנשי קשר - " + s["name"], """
{% if missing %}<p class="flash" style="background:#FFF3E0;color:#8A4B00"><b>{{ missing }} אחראים שכתובים במשימות חסרים ברשימה.</b> <a href="{{ url_for('missing_people_view', site_id=s['id']) }}">הוספה ושיוך המשימות שלהם</a></p>{% endif %}
{% if can_edit %}<p class="note">מנהל המערכת והמפקח יכולים לערוך פרטים. מחיקת שדות - למנהל המערכת בלבד.</p>
<p><a href="{{ url_for('contacts_import', site_id=s['id']) }}">ייבוא או עדכון רשימת אנשי הקשר של האתר מקובץ</a></p>
{% else %}<p class="note">רשימה לצפייה בלבד.</p>{% endif %}
{% if is_admin %}<form method="post" action="{{ url_for('contacts_bulk_delete') }}" onsubmit="var b=event.submitter&amp;&amp;event.submitter.dataset;if(b&amp;&amp;b.login){return b.login!=='reset'||confirm('לקבוע סיסמה זמנית חדשה? הסיסמה הנוכחית של האדם תפסיק לעבוד.')}if(b&amp;&amp;b.invite){return document.querySelectorAll('.pick:checked').length&gt;0||(alert('לא סומן אף אחד'),false)}return confirm(b&amp;&amp;b.detach?'להסיר את האדם מהאתר הזה בלבד? הוא יישאר באתרים האחרים.':'להסיר את האנשים שסומנו מהאתר {{ s['name'] }} בלבד? הם יישארו באתרים האחרים.')">
<p style="display:flex;gap:10px;flex-wrap:wrap;align-items:center"><button type="submit" formaction="{{ url_for('contacts_bulk_invite', site_id=s['id']) }}" data-invite="1">הזמנת המסומנים למערכת</button>
<span class="note">מסמנים בתיבות ולוחצים. מי שכבר נכנס למערכת לא יוזמן שוב.</span></p>{% endif %}
<style>
.cwrap{display:flex;gap:16px;align-items:flex-start}.cwrap>.ctab{flex:1;min-width:0}
.ct td{vertical-align:middle}.ct tr.pick-row{cursor:pointer}.ct tr.pick-row:hover td{background:#F3F8FC}.ct tr.sel td{background:#E7F1F8}
.ct .who{background:none;border:0;padding:0;color:var(--brand-dark);font:inherit;font-weight:700;text-decoration:underline;cursor:pointer;border-radius:0}
.ct .who:hover{background:none;color:var(--graphite)}
.chip{display:inline-block;padding:3px 10px;border-radius:999px;font-size:0.8125rem;white-space:nowrap}
.chip.n{background:#ECEFF3;color:#4A5568}.chip.w{background:#FFF1DE;color:#8A4B00}.chip.a{background:#E3F4EA;color:#1B5E20}.chip.x{background:#FDE7E7;color:#9B1C1C}
.pside{width:340px;flex:0 0 340px;position:sticky;top:12px;background:#fff;border-radius:var(--radius);box-shadow:var(--shadow);border:1px solid #9FC3DA;padding:18px}
.pside .pp{display:none;flex-direction:column;gap:12px}.pside .pp.on{display:flex}
.pside h2{margin:0;font-size:1.25rem}.pside .sub{color:var(--gray);font-size:0.875rem}
.pside button,.pside a.btn{width:100%;text-align:center}
.pside a.btn{display:block;padding:8px 18px;border-radius:999px;background:var(--brand-light);color:var(--graphite);text-decoration:none;font-weight:600}
.pside .close{display:none}
@media (max-width:900px){.cwrap{display:block}.pside{display:none;position:fixed;inset:auto 0 0 0;width:auto;max-height:75vh;overflow:auto;z-index:20;border-radius:18px 18px 0 0;box-shadow:0 -8px 24px rgba(0,0,0,.2)}.pside.open{display:block}.pside .close{display:block}}
</style>
<div class="cwrap"><div class="ctab">
<table class="ct"><tr>{% if is_admin %}<th><input type="checkbox" onclick="document.querySelectorAll('.pick').forEach(function(c){c.checked=this.checked}, this)" title="בחירת כל הרשומות" aria-label="בחירת כל הרשומות"></th>{% endif %}
<th>שם</th><th>ארגון</th><th>{{ 'תפקיד במערכת' if is_admin else 'תפקיד באתר' }}</th>{% if is_admin %}<th>הזמנה</th>{% endif %}{% if show_email %}<th>דוא"ל</th>{% endif %}{% if show_phone %}<th>טלפון</th>{% endif %}</tr>
{% for r in rows %}{% set noemail = not r['email'] or r['email'].endswith('@contact.invalid') %}<tr{% if can_edit %} class="pick-row" data-pid="{{ r['id'] }}"{% endif %}>{% if is_admin %}<td><input type="checkbox" class="pick" name="ids" value="{{ r['id'] }}" aria-label="בחירת {{ r['first_name'] }}"></td>{% endif %}
<td>{% if can_edit %}<button type="button" class="who" data-pid="{{ r['id'] }}">{{ r['first_name'] }} {{ r['last_name'] or '' }}</button>{% else %}<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=r['id']) }}">{{ r['first_name'] }} {{ r['last_name'] or '' }}</a>{% endif %}{% if open_by.get(r['id']) %} <span class="note">· {{ he_count(open_by[r['id']], 'פתוחה אחת', 'פתוחות') }}</span>{% endif %}</td>
<td>{{ r['org'] or '' }}</td>
<td>{% if r['is_admin'] %}מנהל מערכת{% else %}{% set cur = (r['site_roles'] or '').split(', ') %}{% if is_admin and cur|length == 1 and cur[0] in sys_roles %}{{ sys_roles[cur[0]] }}{% else %}{{ r['site_roles'] }}{% endif %}{% endif %}</td>
{% if is_admin %}<td>{% if r['is_admin'] %}<span class="chip a">מנהל מערכת</span>{% elif not r['has_login'] %}<span class="chip n">לא הוזמן</span>{% elif r['no_access'] %}<span class="chip x">אין גישה לאתר</span>{% elif r['pw_temp'] %}<span class="chip w">הוזמן · טרם נכנס</span>{% else %}<span class="chip a">פעיל</span>{% endif %}</td>{% endif %}
{% if show_email %}<td style="font-size:0.875rem">{% if not noemail %}<bdi>{{ r['email'] }}</bdi>{% endif %}</td>{% endif %}
{% if show_phone %}<td style="font-size:0.875rem"><bdi>{{ r['mobile'] or r['phone'] or '' }}</bdi></td>{% endif %}</tr>{% endfor %}</table>
</div>
{% if can_edit %}<aside class="pside" id="pside" aria-live="polite">
<p class="note pp on" id="pp-none" style="margin:0">לחיצה על אדם בטבלה פותחת כאן את התפקיד, ההזמנה למערכת וכל הפעולות.</p>
{% for r in rows %}{% set noemail = not r['email'] or r['email'].endswith('@contact.invalid') %}{% set self_or_admin = r['id'] == me_id or r['is_admin'] %}
<div class="pp" id="pp-{{ r['id'] }}">
<button type="button" class="secondary close" data-close="1">סגירה</button>
<div><h2>{{ r['first_name'] }} {{ r['last_name'] or '' }}</h2>
<div class="sub">{{ r['org'] or '' }}{% if r['org'] and r['title'] %} · {% endif %}{{ r['title'] or '' }}</div>
{% if show_email and not noemail %}<div class="sub"><bdi>{{ r['email'] }}</bdi></div>{% endif %}
{% if show_phone and (r['mobile'] or r['phone']) %}<div class="sub"><bdi>{{ r['mobile'] or '' }}{% if r['mobile'] and r['phone'] %} · {% endif %}{{ r['phone'] or '' }}</bdi></div>{% endif %}</div>
{% if is_admin and not self_or_admin %}{% set cur = (r['site_roles'] or '').split(', ') %}
<label style="display:flex;flex-direction:column;gap:4px;font-size:0.875rem;color:var(--gray)">תפקיד במערכת
<select name="sysrole_{{ r['id'] }}" title="קובע את דף הבית ומה רואים. נשמר מיד" onchange="this.form.requestSubmit(document.getElementById('role-{{ r['id'] }}'))">
<option value="">{{ r['site_roles'] if cur|length != 1 or cur[0] not in sys_roles else 'בחירת תפקיד' }}</option>
{% for v, label in sys_role_labels %}<option value="{{ v }}"{% if cur == [v] %} selected{% endif %}>{{ label }}</option>{% endfor %}</select></label>
<button type="submit" id="role-{{ r['id'] }}" hidden formaction="{{ url_for('contact_system_role', site_id=s['id'], contact_id=r['id']) }}" data-login="role">שמירת תפקיד</button>
<div style="display:flex;align-items:center;gap:8px;font-size:0.875rem">הזמנה: {% if not r['has_login'] %}<span class="chip n">לא הוזמן</span>{% elif r['no_access'] %}<span class="chip x">אין גישה לאתר</span>{% elif r['pw_temp'] %}<span class="chip w">הוזמן · טרם נכנס</span>{% else %}<span class="chip a">פעיל</span>{% endif %}</div>
{% if noemail %}<p class="flash" style="margin:0">אין כתובת דוא"ל, ולכן אי אפשר להזמין. מוסיפים אותה בעריכת הפרטים.</p>
{% elif not r['has_login'] %}<button type="submit" formaction="{{ url_for('contact_login_open', site_id=s['id'], contact_id=r['id']) }}" data-login="open">הזמנה למערכת</button>
{% elif r['pw_temp'] %}<button type="submit" formaction="{{ url_for('contact_login_open', site_id=s['id'], contact_id=r['id']) }}" data-login="resend" title="נשלחת סיסמה זמנית חדשה">שליחת ההזמנה שוב</button>
{% else %}<button type="submit" class="secondary" formaction="{{ url_for('contact_login_open', site_id=s['id'], contact_id=r['id']) }}" data-login="reset">סיסמה חדשה</button>{% endif %}
{% endif %}
{% if r['id'] in editable %}<a class="btn" href="{{ url_for('contact_edit', contact_id=r['id']) }}">עריכת פרטים</a>{% endif %}
<a class="btn" href="{{ url_for('contact_card', site_id=s['id'], contact_id=r['id']) }}">כרטיס ומשימות</a>
{% if is_admin and r['has_login'] and not self_or_admin %}<button type="submit" class="secondary" formaction="{{ url_for('contact_site_access', site_id=s['id'], contact_id=r['id']) }}" data-login="access">{{ 'תן גישה לאתר' if r['no_access'] else 'בטל גישה לאתר' }}</button>{% endif %}
{% if is_admin %}<button type="submit" class="secondary" formaction="{{ url_for('site_contact_detach', site_id=s['id'], contact_id=r['id']) }}" data-detach="1">הסר מהאתר</button>
{% else %}<button type="submit" class="secondary" form="detach-{{ r['id'] }}">הסר מהאתר</button>{% endif %}
</div>{% endfor %}
</aside>{% endif %}</div>
<script>
(function(){
  var side=document.getElementById('pside'); if(!side) return;
  function show(id){
    side.querySelectorAll('.pp').forEach(function(p){p.classList.toggle('on', p.id==='pp-'+id)});
    document.querySelectorAll('.ct tr.pick-row').forEach(function(t){t.classList.toggle('sel', t.dataset.pid===String(id))});
    side.classList.toggle('open', id!=='none');
    try{sessionStorage.setItem('pside-{{ s['id'] }}', id)}catch(e){}
  }
  document.querySelectorAll('.ct tr.pick-row').forEach(function(tr){
    tr.addEventListener('click', function(e){ if(e.target.closest('input,a,select')) return; show(tr.dataset.pid); });
  });
  side.querySelectorAll('[data-close]').forEach(function(b){b.addEventListener('click', function(){show('none')})});
  var last=null; try{last=sessionStorage.getItem('pside-{{ s['id'] }}')}catch(e){}
  if(last && document.getElementById('pp-'+last) && window.innerWidth>900) show(last);
})();
</script>
{% if is_admin %}<input type="hidden" name="site_id" value="{{ s['id'] }}"><p><button class="secondary">הסרת הנבחרים מהאתר</button> <span class="note">ההסרה חלה על האתר {{ s['name'] }} בלבד; האנשים נשארים באתרים האחרים שלהם. מנהל המערכת לא מוסר.</span></p>{% endif %}
{% if is_admin %}</form>{% elif can_edit %}{% for r in rows %}<form method="post" id="detach-{{ r['id'] }}" action="{{ url_for('site_contact_detach', site_id=s['id'], contact_id=r['id']) }}" onsubmit="return confirm('להסיר את האדם מהאתר הזה בלבד? הוא יישאר באתרים האחרים.')"></form>{% endfor %}{% endif %}
""", rows=rows, s=s, url_for=url_for, can_edit=can_edit, missing=missing, open_by=open_by,
        editable={r["id"] for r in rows if can_manage_contact(current_contact(), r["id"])},
        show_email=can_see_emails(site_id), show_phone=can_see_phones(site_id),
        is_admin=bool(current_contact()["is_admin"]), me_id=current_contact()["id"],
        sys_role_labels=SYSTEM_ROLE_LABELS, sys_roles=dict(SYSTEM_ROLE_LABELS))


# ---------- opening a login for a contact (from the site's contacts table) ----------
TEMP_PW_CHARS = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: read aloud or copied by hand
PASSWORD_MIN = 8


def temp_password():
    return "".join(secrets.choice(TEMP_PW_CHARS) for _ in range(10))


# A first explanation by role, sent with the first password (and shown on the screen that opens the login).
ROLE_GUIDES = {
    "supervisor": ("מפקח", [
        "אחרי הכניסה נפתח לוח הבקרה של האתר. פס אדום בראש הדף מראה פרוטוקול חדש שממתין לאישורך.",
        "פרוטוקולים לאישור: עוברים על הפרוטוקול פריט אחר פריט, מכריעים בכפילויות ובהמשכיות, ומאשרים. רק אחרי האישור המשימות מתפרסמות לכולם.",
        "יעדים השבוע (בלוח הבקרה): משימות שהיעד שלהן ב-7 הימים הקרובים. משם עוברים ל\"הכנה לישיבה הבאה\", סדר יום לפי נושא שאפשר להדפיס.",
        "לוח בקרה מפקח: נושאים בסיכון, משימות קריטיות, ועל מי הכדור.",
        "משימות וחיפוש: כל סעיפי הפרוטוקולים, עם סינון לפי סטטוס, נושא ואחראי.",
        "ביצוע וכסף: חשבונות חודשיים, לוח זמנים ומפת בניינים. פיקוח: דוחות הפיקוח.",
        "ניהול אתר: כל שאר המסכים, כמו אנשי קשר, קליטת פרוטוקולים, כפילויות ושליחת קישורים.",
    ]),
    "pm_dev": ("מנהל פרויקט (יזם)", [
        "אחרי הכניסה נפתח לוח הבקרה של האתר: נושאים למעקב, משימות פתוחות ומה באיחור.",
        "אינדקס החלטות: כל ההחלטות והסעיפים לידיעה, לפי גורם.",
        "פרוטוקולים: כל הפרוטוקולים שפורסמו באתר, לקריאה.",
        "פיקוח: דוחות הפיקוח. תוכניות: הגרסאות האחרונות לפי מקצוע.",
    ]),
    "contractor": ("קבלן", [
        "אחרי הכניסה נפתח \"שולחן העבודה שלי\", שמרכז את כל האתרים שלך.",
        "השבוע: משימות שלך שהיעד שלהן בשבוע הקרוב. באיחור אצלי: משימות שעבר היעד שלהן.",
        "מחכה לאחרים: משימות שכתוב בהן שהן ממתינות לתוכנית, לאישור או לתשובה.",
        "החלטות ולידיעה: מה שהוחלט בפרוטוקולים ונוגע אליך. החלטה מחייבת גם בלי אישור קבלה.",
        "המשימות שלי: הרשימה המלאה מכל האתרים. בכל משימה אפשר להוסיף הערה (מה נעשה, מה חסר, מתי יסתיים), וההערה נשלחת למפקח.",
        "תוכניות, ולוח זמנים וקומות: הגרסה האחרונה של כל תוכנית, ומצב הביצוע לפי קומה.",
    ]),
    "consultant": ("יועץ", [
        "אחרי הכניסה נפתח \"שולחן העבודה שלי\", שמרכז את כל האתרים שלך.",
        "שאלות מהשטח: משימות שלך שעלו בפרוטוקולי ביצוע ומחכות לתשובתך.",
        "הגשות לאישור: מפרטים, דוגמאות ותוכניות שעליך להגיש. מהתכנון: משימות שלך מפרוטוקולי תכנון.",
        "החלטות במקצוע שלי: מה שהוחלט בפרוטוקולים ונוגע למקצוע שלך.",
        "המשימות שלי: הרשימה המלאה מכל האתרים. בכל משימה אפשר להוסיף הערה, וההערה נשלחת למפקח.",
        "תוכניות: הגרסה האחרונה של כל תוכנית.",
    ]),
    "viewer": ("צופה", [
        "אחרי הכניסה נפתח לוח הבקרה של האתר: נושאים למעקב, משימות פתוחות ומה באיחור.",
        "אינדקס החלטות: ההחלטות והסעיפים לידיעה מהפרוטוקולים.",
        "תוכניות: הגרסאות האחרונות. התקדמות: מצב הבנייה לפי קומה ושלב.",
        "כשפרוטוקול חדש מתפרסם, מופיעה על כך הודעה בראש הדף.",
    ]),
    "admin": ("מנהל מערכת", [
        "אחרי הכניסה נפתח \"בית מנהל מערכת\": מה תקוע בקליטה ומה מחכה לך, וטבלה של כל האתרים.",
        "ניהול כללי: ייבוא אנשי קשר, מיפוי תפקידים, יומן קליטה, תור מנהל והגדרות.",
        "בכל אתר: לוח הבקרה, פרוטוקולים לאישור וניהול אתר, כמו המפקח.",
        "פתיחת כניסה לאדם: ניהול אתר ← אנשי קשר ← \"פתיחת כניסה\" בשורה שלו.",
    ]),
}


def role_guide(contact, site_id):
    """(title, lines) of the first explanation that fits the person's role on this site."""
    roles = roles_on_site(contact, site_id)
    if contact["is_admin"]:
        key = "admin"
    elif roles & set(SITE_LEAD_ROLES):
        key = "supervisor"
    elif PM_DEV in roles:
        key = "pm_dev"
    elif roles & DESK_CONTRACTOR_ROLES:
        key = "contractor"
    elif roles & DESK_CONSULTANT_ROLES:
        key = "consultant"
    else:
        key = "viewer"
    return ROLE_GUIDES[key]


def role_guide_text(contact, site_id):
    title, lines = role_guide(contact, site_id)
    return f"איך מתחילים ({title}):\n" + "\n".join(f"{i}. {x}" for i, x in enumerate(lines, 1))


def send_login_mail(contact, subject, body):
    """Sends the user name and first password to the person straight away, when the administrator opens the login
    (never through the outbox, so the password is not stored, and not redirected by APP_DEV_MODE: it is asked for by
    hand, for that person). APP_MAIL_TEST_TO still redirects it. Returns (sent, address, reason it was not sent)."""
    import mail_sender
    to = os.environ.get("APP_MAIL_TEST_TO") or contact["email"]
    try:
        result, _ = mail_sender.deliver(to, subject, body)
    except Exception as e:  # network or authorization: the administrator passes the details on by hand
        return False, to, f"שגיאה בשליחה ({type(e).__name__})"
    if result != "sent":
        return False, to, "שליחת דוא\"ל עדיין כבויה באתר (APP_MAIL_SEND_ENABLED)"
    return True, to, ""


def open_login(s, c, chosen=""):
    """Gives contact c a login on site s with a temporary password (a new one if they already have a login),
    applies the chosen system role, opens site s to them (a first login opens that site only) and emails them
    the user name, the password and the first explanation of their role. Commits. Returns what the screen shows."""
    had = c["password_hash"] is not None
    if chosen:
        set_site_role(s['id'], c['id'], chosen)
    pw = temp_password()
    db().execute("UPDATE contacts SET password_hash=?, must_change_password=1 WHERE id=?",
                 (generate_password_hash(pw), c['id']))
    # a login opened from a site opens that site only; more sites are opened from their own contacts list
    if not had and not c["is_admin"]:
        db().execute("UPDATE memberships SET no_access=1 WHERE contact_id=? AND site_id!=?", (c['id'], s['id']))
    db().execute("UPDATE memberships SET no_access=0 WHERE contact_id=? AND site_id=?", (c['id'], s['id']))
    name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()
    audit(s['id'], "סיסמה זמנית חדשה" if had else "פתיחת כניסה למערכת", f"{name} ({c['email']})")
    if chosen:
        audit(s['id'], "שינוי תפקיד במערכת", f"{name} ({c['email']}): {chosen}")
    db().commit()
    roles = ", ".join(sorted(roles_on_site(c, s['id'])))
    login_url = url_for("login", _external=True)
    seen, unseen = login_sites(c['id'])
    message = (f"שלום {c['first_name'] or name},\nנפתחה לך כניסה למערכת ניהול הפרוטוקולים של {s['name']}.\n"
               f"כתובת: {login_url}\nשם משתמש (דוא\"ל): {c['email']}\nסיסמה ראשונה: {pw}\n"
               "בכניסה הראשונה תתבקש לבחור סיסמה משלך.\n\n" + role_guide_text(c, s['id']))
    sent, sent_to, send_error = send_login_mail(c, f"כניסה למערכת ניהול הפרוטוקולים - {s['name']}", message)
    return {"had": had, "name": name, "roles": roles, "pw": pw, "login_url": login_url, "seen": seen,
            "unseen": unseen, "message": message, "sent": sent, "sent_to": sent_to, "send_error": send_error}


@app.route("/sites/<int:site_id>/contacts/invite", methods=["POST"])
def contacts_bulk_invite(site_id):
    """Administrator only (not in SECTION_OF): invites every marked person of this site who has an email and has
    not signed in yet (never invited, or invited and not yet in: a new temporary password is sent). People already
    using the system are left as they are. One result page lists what happened to each."""
    me = current_contact()
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    done, skipped = [], []
    for cid in dict.fromkeys(ids):
        c = db().execute("SELECT c.* FROM contacts c JOIN memberships m ON m.contact_id = c.id WHERE c.id=? AND m.site_id=?",
                         (cid, site_id)).fetchone()
        if c is None:
            continue
        name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()
        if c["id"] == me["id"] or c["is_guest"] or c["is_admin"]:
            skipped.append((name, "מנהל מערכת"))
        elif not c["email"] or c["email"].endswith("@contact.invalid"):
            skipped.append((name, 'אין כתובת דוא"ל'))
        elif c["password_hash"] is not None and not c["must_change_password"]:
            skipped.append((name, "כבר משתמש במערכת"))
        else:
            r = open_login(s, c, _chosen_system_role(cid))
            done.append({**r, "email": c["email"]})
    resp = app.make_response(page("הזמנה למערכת - " + s["name"], """
{% if done %}<p><b>{{ done|length }} הוזמנו.</b>{% if done|selectattr('sent')|list|length < done|length %} <span class="flash" style="display:inline-block">חלק מהמיילים לא נשלחו. העבר להם את הפרטים מהטבלה.</span>{% endif %}</p>
<table><tr><th>שם</th><th>תפקיד</th><th>דוא"ל</th><th>סיסמה זמנית</th><th>מייל</th></tr>
{% for d in done %}<tr><td>{{ d['name'] }}</td><td>{{ d['roles'] }}</td><td><bdi>{{ d['email'] }}</bdi></td>
<td><b style="font-family:monospace;font-size:1rem"><bdi>{{ d['pw'] }}</bdi></b></td><td>{{ '✓ נשלח' if d['sent'] else 'לא נשלח: ' ~ d['send_error'] }}</td></tr>{% endfor %}</table>
<p class="note">הסיסמאות מוצגות כאן פעם אחת בלבד. בכניסה הראשונה כל אחד יבחר סיסמה משלו. הכתובת: <bdi>{{ done[0]['login_url'] }}</bdi></p>{% endif %}
{% if skipped %}<p><b>לא הוזמנו:</b></p><ul>{% for n, why in skipped %}<li>{{ n }}: {{ why }}</li>{% endfor %}</ul>{% endif %}
{% if not done and not skipped %}<p>לא סומן אף אחד.</p>{% endif %}
<p><a href="{{ url_for('site_contacts', site_id=s['id']) }}">חזרה לאנשי הקשר</a></p>""", s=s, done=done, skipped=skipped, url_for=url_for))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/sites/<int:site_id>/contacts/<int:contact_id>/login", methods=["POST"])
def contact_login_open(site_id, contact_id):
    """Administrator only (not in SECTION_OF): gives a contact of this site a login with a temporary password,
    shown once on screen to pass on; the person must choose their own password at the first sign-in. On a contact who
    already has a login it sets a new temporary password (the old one stops working)."""
    me = current_contact()
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    c = db().execute("SELECT c.* FROM contacts c JOIN memberships m ON m.contact_id = c.id WHERE c.id=? AND m.site_id=?",
                     (contact_id, site_id)).fetchone() or abort(404)
    if c["id"] == me["id"] or c["is_guest"]:
        abort(400)
    if not c["email"] or c["email"].endswith("@contact.invalid"):
        flash(f"ל{c['first_name'] or ''} {c['last_name'] or ''} אין כתובת דוא\"ל. יש להוסיף אותה בעריכה ואז לפתוח כניסה.")
        return redirect(url_for("site_contacts", site_id=site_id))
    r = open_login(s, c, _chosen_system_role(contact_id))
    had, name, roles, pw, login_url, seen, unseen, message = (r[k] for k in (
        "had", "name", "roles", "pw", "login_url", "seen", "unseen", "message"))
    sent, sent_to, send_error = r["sent"], r["sent_to"], r["send_error"]
    resp = app.make_response(page("כניסה למערכת: " + name, """
<div class="panel" style="max-width:620px">
<p style="margin:0 0 8px"><b>{{ 'נקבעה סיסמה זמנית חדשה ל' if had else 'נפתחה כניסה ל' }}{{ name }}</b>{% if roles %} · {{ roles }}{% endif %}</p>
{% if sent %}<p class="flash" style="background:#E8F5E9;color:#1B5E20">✓ שם המשתמש והסיסמה הראשונה נשלחו בדוא"ל אל <bdi>{{ sent_to }}</bdi>.</p>
{% else %}<p class="flash">הדוא"ל לא נשלח: {{ send_error }}. העבר לו את הפרטים שלמטה בעצמך.</p>{% endif %}
<p style="margin:0 0 8px">יראה {{ 'את האתר' if seen|length == 1 else 'את האתרים' }}: <b>{{ seen|join(', ') if seen else (s['name'] if c_admin else '') }}</b>{% if c_admin %} (מנהל מערכת: כל האתרים){% endif %}.
{% if unseen and not c_admin %}<br><span class="note">רשום גם ב{{ unseen|join(', ') }}, בלי גישה. לפתיחה: אנשי הקשר של אותו אתר ← "תן גישה לאתר".</span>{% endif %}</p>
<p class="note" style="margin:0 0 10px">הסיסמה מוצגת כאן פעם אחת בלבד. בכניסה הראשונה הוא יחויב לבחור סיסמה משלו.{% if had %} הסיסמה הקודמת שלו כבר לא עובדת.{% endif %}</p>
<table><tr><th>כתובת</th><td><bdi>{{ login_url }}</bdi></td></tr><tr><th>דוא"ל</th><td><bdi>{{ email }}</bdi></td></tr>
<tr><th>סיסמה זמנית</th><td><b style="font-family:monospace;font-size:1.25rem;letter-spacing:1px"><bdi>{{ pw }}</bdi></b></td></tr></table>
<p style="margin:14px 0 4px"><b>הודעה מוכנה להעתקה</b></p>
<textarea id="lmsg" rows="16" readonly style="width:100%">{{ message }}</textarea>
<p style="display:flex;gap:10px;flex-wrap:wrap;margin:8px 0 0"><button type="button" onclick="var t=document.getElementById('lmsg');t.select();navigator.clipboard&&navigator.clipboard.writeText(t.value);this.textContent='הועתק'">העתקת ההודעה</button>
<a href="{{ url_for('site_contacts', site_id=s['id']) }}" style="align-self:center">חזרה לאנשי הקשר</a></p></div>
""", s=s, name=name, roles=roles, email=c["email"], pw=pw, had=had, login_url=login_url, message=message,
        sent=sent, sent_to=sent_to, send_error=send_error, seen=seen, unseen=unseen, c_admin=bool(c["is_admin"])))
    resp.headers["Cache-Control"] = "no-store"
    return resp


# The roles the system knows, as offered when opening a login: each one decides the home screen and what is seen
SYSTEM_ROLE_LABELS = [("מפקח", "מפקח"), (PM_DEV, PM_DEV), (PM_CON, PM_CON), ("קבלן", "קבלן"), (FOREMAN, FOREMAN),
                      ("יועצים", "יועץ"), ("יזם", "יזם"), ("נציגות", "נציגות"), ("בעלי דירות", "בעלי דירות")]


def set_site_role(site_id, contact_id, role):
    """The person's role on this site becomes this one system role (free-text roles from a contacts file go;
    the job title on the contact card stays). Access to the site and mail frequency are kept."""
    rows = db().execute("SELECT id, site_role FROM memberships WHERE site_id=? AND contact_id=? ORDER BY id",
                        (site_id, contact_id)).fetchall()
    if not rows or [r["site_role"] for r in rows] == [role]:
        return False
    keep = next((r for r in rows if r["site_role"] == role), rows[0])
    db().execute(f"DELETE FROM memberships WHERE site_id=? AND contact_id=? AND id!=?", (site_id, contact_id, keep["id"]))
    db().execute("UPDATE memberships SET site_role=? WHERE id=?", (role, keep["id"]))
    return True


def _chosen_system_role(contact_id):
    role = (request.form.get(f"sysrole_{contact_id}") or "").strip()
    return role if role in dict(SYSTEM_ROLE_LABELS) else ""


@app.route("/sites/<int:site_id>/contacts/<int:contact_id>/role", methods=["POST"])
def contact_system_role(site_id, contact_id):
    """Administrator only (not in SECTION_OF): sets the person's system role on this site, without a new password."""
    s = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    c = db().execute("SELECT c.first_name, c.last_name, c.email FROM contacts c JOIN memberships m ON m.contact_id=c.id "
                     "WHERE c.id=? AND m.site_id=?", (contact_id, site_id)).fetchone() or abort(404)
    role = _chosen_system_role(contact_id)
    name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()
    if not role:
        flash("יש לבחור תפקיד מהרשימה")
    elif set_site_role(site_id, contact_id, role):
        audit(site_id, "שינוי תפקיד במערכת", f"{name} ({c['email']}): {role}")
        db().commit()
        flash(f"{name}: התפקיד ב{s['name']} הוא עכשיו {role}")
    return redirect(url_for("site_contacts", site_id=site_id))


def login_sites(contact_id):
    """(names of the sites this person opens when signed in, names of sites they belong to without access)."""
    rows = db().execute("""SELECT s.name, MIN(COALESCE(m.no_access,0)) AS blocked FROM memberships m
                           JOIN sites s ON s.id = m.site_id WHERE m.contact_id=? GROUP BY s.id ORDER BY s.id""",
                        (contact_id,)).fetchall()
    return [r["name"] for r in rows if not r["blocked"]], [r["name"] for r in rows if r["blocked"]]


@app.route("/sites/<int:site_id>/contacts/<int:contact_id>/access", methods=["POST"])
def contact_site_access(site_id, contact_id):
    """Administrator only (not in SECTION_OF): opens or closes this site to a person who has a login.
    The person stays on the site's contacts list and keeps their tasks either way."""
    s = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = db().execute("SELECT COALESCE(no_access,0) FROM memberships WHERE site_id=? AND contact_id=?",
                        (site_id, contact_id)).fetchall() or abort(404)
    c = db().execute("SELECT first_name, last_name, email, is_admin FROM contacts WHERE id=?", (contact_id,)).fetchone()
    if c["is_admin"] or contact_id == current_contact()["id"]:
        abort(400)
    block = 0 if any(r[0] for r in rows) else 1
    db().execute("UPDATE memberships SET no_access=? WHERE site_id=? AND contact_id=?", (block, site_id, contact_id))
    name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip()
    audit(site_id, "ביטול גישה לאתר" if block else "מתן גישה לאתר", f"{name} ({c['email']})")
    db().commit()
    flash(f"{name}: {'אין לו עוד גישה ל' if block else 'נפתחה לו גישה ל'}{s['name']}")
    return redirect(url_for("site_contacts", site_id=site_id))


@app.route("/change-password", methods=["GET", "POST"])
def change_password():
    """Anyone signed in chooses their own password; required right after signing in with a temporary one."""
    me = current_contact()
    if me is None or me["is_guest"]:
        return redirect(url_for("login"))
    error = ""
    forced = bool(me["must_change_password"])
    if request.method == "POST":
        new, again = request.form.get("new") or "", request.form.get("again") or ""
        if not forced and not check_password_hash(me["password_hash"] or "", request.form.get("current") or ""):
            error = "הסיסמה הנוכחית שגויה"
        elif len(new) < PASSWORD_MIN:
            error = f"הסיסמה צריכה להיות באורך {PASSWORD_MIN} תווים לפחות"
        elif new != again:
            error = "שתי הסיסמאות אינן זהות"
        elif check_password_hash(me["password_hash"] or "", new):
            error = "יש לבחור סיסמה שונה מהסיסמה הזמנית"
        else:
            db().execute("UPDATE contacts SET password_hash=?, must_change_password=0 WHERE id=?",
                         (generate_password_hash(new), me["id"]))
            db().commit()
            flash("✓ הסיסמה נשמרה")
            return redirect(url_for("sites"))
    return page("בחירת סיסמה", """
{% if forced %}<p class="note">נכנסת עם סיסמה זמנית. לפני שממשיכים, בחר סיסמה משלך.</p>{% endif %}
{% if error %}<p class="flash">{{ error }}</p>{% endif %}
<form method="post" class="panel" style="max-width:420px;display:flex;flex-direction:column;gap:10px">
{% if not forced %}<label>הסיסמה הנוכחית <input name="current" type="password" required autocomplete="current-password"></label>{% endif %}
<label>סיסמה חדשה ({{ pw_min }} תווים לפחות) <input name="new" type="password" required minlength="{{ pw_min }}" autocomplete="new-password"></label>
<label>שוב, לאימות <input name="again" type="password" required minlength="{{ pw_min }}" autocomplete="new-password"></label>
<button>שמירה</button></form>""", forced=forced, error=error, pw_min=PASSWORD_MIN)


@app.route("/contacts/bulk-delete", methods=["POST"])
def contacts_bulk_delete():
    """Administrator only (not listed in SECTION_OF, so require_access blocks everyone else).
    From a site's list (site_id given) the people are removed from that site only: they stay on their other
    sites, and only their assignments on this site's tasks go. Without a site they are deleted everywhere."""
    me = current_contact()
    site_id = request.form.get("site_id", type=int)
    if site_id is not None and not db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone():
        abort(404)
    ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    for cid in ids:
        if cid == me["id"]:
            continue
        row = db().execute("SELECT is_admin FROM contacts WHERE id=?", (cid,)).fetchone()
        if row is None or row["is_admin"]:
            continue
        if site_id:
            db().execute("DELETE FROM task_assignments WHERE contact_id=? AND task_id IN (SELECT id FROM tasks WHERE site_id=?)",
                         (cid, site_id))
            db().execute("DELETE FROM memberships WHERE contact_id=? AND site_id=?", (cid, site_id))
            continue
        db().execute("DELETE FROM task_assignments WHERE contact_id=?", (cid,))
        db().execute("DELETE FROM memberships WHERE contact_id=?", (cid,))
        db().execute("DELETE FROM contacts WHERE id=?", (cid,))
    db().commit()
    if site_id:
        return redirect(url_for("site_contacts", site_id=site_id))
    return redirect(url_for("sites"))

# ---------- routes ----------
PAGE = """<!doctype html><html lang="he" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{{ title }}</title>
<script>try{var f=localStorage.getItem("fs");if(f)document.documentElement.setAttribute("data-fs",f)}catch(e){}</script>
<style>
:root{--graphite:#0F2E46;--navy-2:#1A4763;--teal:#5FD3C6;--teal-ink:#06312C;--copper:#2A6F97;--brand:#0F2E46;--brand-dark:#1F5F8B;--brand-light:#DCEBF8;--accent:#5FD3C6;--accent-ink:#06312C;--accent-light:#DDF6F2;--bg:#EEF5FA;--red:#B42318;--red-dark:#912018;--red-light:#FDECEA;--ink:#0F2233;--white:#FFFFFF;--gray:#55667A;--gray-light:#EEF3F8;--gray-line:#CFDBE6;--line:#DCE6EF;--btn:#0F2E46;--radius:14px;--shadow:0 2px 10px rgba(20,30,60,.07)}
html{font-size:125%;-webkit-text-size-adjust:100%;text-size-adjust:100%}@media (max-width:640px){html{font-size:112.5%}}html[data-fs="1"]{font-size:100%}html[data-fs="2"]{font-size:112.5%}html[data-fs="3"]{font-size:125%}html[data-fs="4"]{font-size:137.5%}html[data-fs="5"]{font-size:150%}
*{box-sizing:border-box}
body{font-family:"Segoe UI",system-ui,-apple-system,Arial,sans-serif;margin:0;background:#F5F6F8;color:var(--ink);line-height:1.55;font-size:1rem}
.fsz{display:flex;align-items:center;gap:4px;margin-inline-start:auto}.fsz button{background:transparent;color:#fff;border:1px solid rgba(255,255,255,.55);opacity:.9;border-radius:999px;padding:2px 10px;min-height:32px;font-weight:700;font-size:.875rem;line-height:1}.fsz button:hover{opacity:1;background:rgba(255,255,255,.12)}.fsz .big{font-size:1.0625rem}
a{color:var(--brand-dark)}a:hover{color:var(--graphite)}
header.top{background:var(--white);border-bottom:1px solid var(--line);position:relative}
header.top .bar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 18px;padding:0 20px;min-height:60px;max-width:none;margin:0 auto}
header.top .brand{text-decoration:none}
header.top .mark{display:flex;width:34px;height:34px;border-radius:50%;background:var(--accent);color:var(--accent-ink);font-weight:700;align-items:center;justify-content:center}
header.top .site-name{font-size:1.0625rem}
header.top form.switch label{display:flex;flex-direction:column;font-size:0.8125rem;color:var(--gray);line-height:1.2}
header.top form.switch select{font-size:1rem;font-weight:700;color:var(--ink);border:0;background:transparent;padding:2px 0;max-width:300px;font-family:inherit}
header.top .out{color:var(--gray);text-decoration:none;padding:10px 4px}
.side{display:flex;flex-wrap:wrap;gap:2px;align-self:stretch}
.side a{display:flex;align-items:center;padding:0 14px;color:#3D4550;text-decoration:none;font-size:0.9375rem;border-bottom:3px solid transparent;min-height:56px}
.side a:hover{color:var(--ink);background:var(--gray-light)}
.side a.on{color:var(--red);border-bottom-color:var(--red);font-weight:700}
.navcnt{display:inline-block;min-width:22px;text-align:center;background:var(--accent);color:var(--accent-ink);border-radius:11px;font-size:0.8125rem;font-weight:700;padding:0 6px;margin-inline-start:6px;line-height:20px}
.shell{display:block}
main{padding:20px 24px 40px;max-width:none;margin:0 auto;width:100%;box-sizing:border-box}
.crumbs{font-size:0.875rem;color:var(--gray);margin:0 0 4px}.crumbs a{color:var(--gray)}
h1{font-size:1.625rem;line-height:1.25;margin:4px 0 16px;color:var(--ink)}
h2{font-size:1.3125rem;margin:24px 0 8px;color:var(--ink)}
h3{color:var(--ink);font-size:1.1875rem;font-weight:700;margin-top:24px}
.subnav{display:flex;flex-wrap:wrap;gap:4px 14px}
table{border-collapse:collapse;width:100%;margin-top:8px;background:var(--white)}
td,th{border:1px solid var(--line);padding:8px 10px;vertical-align:top;font-size:1rem}
table,table td,table th{font-size:1rem!important}
table .pill{font-size:0.875rem!important}
table .note{font-size:0.9375rem!important}
table div{font-size:0.9375rem!important}
th{background:var(--gray-light);color:var(--gray);text-align:right;font-weight:600}
tr.overdue{background:var(--red-light);color:#8E1B1B;font-weight:bold}
tr.urgent{border-right:4px solid var(--accent)}
tr.done{background:var(--gray-light);color:var(--gray)}
button,input[type=submit]{background:var(--btn);color:var(--white);border:1px solid var(--btn);padding:7px 14px;border-radius:6px;cursor:pointer;font-family:inherit;font-size:0.9375rem}
button:hover{background:#1F2833}
button.primary{background:var(--brand);border-color:var(--brand)}button.primary:hover{background:var(--brand-dark)}
button.secondary{background:var(--white);color:var(--ink);border-color:var(--gray-line)}button.secondary:hover{background:var(--gray-light)}
button.danger{background:var(--white);color:#A61B1B;border-color:#E3A3A3}
input,select,textarea{border:1px solid var(--gray-line);padding:6px 8px;border-radius:6px;font-family:inherit;font-size:1rem;background:#fff;color:var(--ink)}
textarea{width:100%;max-width:900px}
.note{color:#4A5260;font-size:0.9375rem}
.flash{background:var(--red-light);color:#8E1B1B;padding:10px 12px;border-radius:6px}
.fname{unicode-bidi:isolate;direction:ltr;display:inline-block}
.filepick input[type=file]{position:absolute;width:1px;height:1px;opacity:0}
.filepick label.pick{display:inline-flex;align-items:center;min-height:40px;padding:0 14px;border:1px solid var(--gray-line);border-radius:6px;background:#fff;cursor:pointer}
.filepick .chosen{color:var(--gray);margin:0 8px}.filepick:focus-within label.pick{outline:2px solid #1A56B8}
@media (max-width:640px){table.cards,table.cards tbody,table.cards tr,table.cards td{display:block;width:100%}table.cards tr:first-child{display:none}table.cards tr{border:1px solid #ddd;border-radius:8px;margin:0 0 10px;padding:6px 10px;background:#fff}table.cards td{border:0;padding:3px 0;min-width:0!important;white-space:normal!important}table.cards td:empty{display:none}table.cards td::before{content:attr(data-label);display:block;color:#5B6470;font-size:0.8125rem}}
.pill{display:inline-block;padding:2px 10px;border-radius:12px;font-size:0.875rem;font-weight:700;background:#E9ECEF;color:#333;white-space:nowrap}
.s-open{background:#ECEEF2;color:#475467}.s-prog{background:#E3EDFF;color:#1D4FB8}.s-appr{background:#FFEFD9;color:#9A4A00}
.s-spec{background:#FFEFD9;color:#9A4A00}.s-recheck{background:#FFEFD9;color:#9A4A00}.s-review{background:#FFEFD9;color:#9A4A00}.s-decision{background:#EFE7FD;color:#5B2BB5}.s-late{background:#FDE8E7;color:#B42318}
.s-hold{background:#E4E4E4;color:#444}.s-info{background:#F4F4F4;color:#555}.s-done{background:#DFF5E3;color:#1D6B33}
.s-cancel{background:#F0F0F0;color:#666;text-decoration:line-through}
.hero{margin:0 0 12px;border-radius:8px;overflow:hidden}.hero img{width:100%;height:260px;object-fit:cover;display:block}
.kpis{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0}.kpi{flex:1 1 150px;border:1px solid var(--line);border-radius:10px;padding:12px;background:#fff;display:block;color:inherit;text-decoration:none}a.kpi:hover{border-color:#999}
.kpi b{display:block;font-size:1.625rem;color:var(--ink)}.kpi.warn b{color:#A61B1B}.kpi span{color:#4A5260;font-size:0.9375rem}
.brow{display:flex;align-items:center;gap:8px;margin:4px 0;font-size:0.875rem}.brow .lbl{width:160px}
.brow .track{flex:1;background:#E8ECF1;height:10px;border-radius:5px;overflow:hidden}
.brow .fill{display:block;height:100%;background:#5B6B80}.brow .n{width:40px;text-align:left}
.stepper{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0 14px}.step{border:1px solid var(--gray-line);border-radius:14px;padding:3px 10px;font-size:0.8125rem;color:var(--gray);background:#fff}
.step.done{background:var(--gray-light);color:#444}.step.active{background:var(--ink);border-color:var(--ink);color:#fff;font-weight:bold}
.pill[role=button]{cursor:pointer;text-decoration:underline dotted}
dialog{border:1px solid var(--gray-line);border-radius:10px;padding:16px;box-shadow:0 4px 16px rgba(0,0,0,.2)}
.hub{display:grid;grid-template-columns:repeat(auto-fit,minmax(16.25rem,1fr));gap:14px;margin:10px 0 22px}
.hub section{border:1px solid var(--line);border-radius:10px;padding:12px 14px;background:#fff}
.hub h4{margin:0 0 6px;font-size:1.0625rem}
.hub a{display:block;padding:9px 4px;border-bottom:1px solid var(--gray-light);color:var(--ink);text-decoration:none}
.hub a:last-child{border-bottom:0}.hub a:hover{background:var(--gray-light)}
.hub small{display:block;color:var(--gray);font-size:0.8125rem}
.hub .cnt{display:inline-block;min-width:22px;text-align:center;background:var(--accent);color:var(--accent-ink);border-radius:11px;font-size:0.8125rem;padding:0 6px}
.waiting{display:grid;grid-template-columns:repeat(auto-fit,minmax(11.875rem,1fr));gap:12px;margin:0 0 18px}
.waiting a{display:flex;flex-direction:column;gap:2px;padding:14px 16px;background:#fff;border:1px solid var(--line);border-radius:12px;text-decoration:none;color:var(--ink)}
.waiting a:hover{border-color:#9AA3AF}.waiting b{font-size:1.875rem;line-height:1.1}.waiting b.hot{color:#A61B1B}.waiting b.warm{color:#8A3F00}.waiting b.calm{color:#1D6B33}
.waiting small{color:var(--gray);font-size:0.8125rem}
.panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 18px;margin:0 0 18px}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.chips a{display:inline-flex;align-items:center;min-height:36px;padding:0 14px;border:1px solid var(--gray-line);border-radius:999px;background:#fff;color:#3D4550;text-decoration:none;font-size:0.875rem}
.chips a.on{background:var(--ink);border-color:var(--ink);color:#fff}.chips a b{margin-inline-start:6px}
.lastprot{margin:0 0 12px}.lastprot a{display:inline-flex;align-items:baseline;gap:6px;flex-wrap:wrap;padding:10px 16px;min-height:44px;background:#fff;border:1px solid var(--line);border-radius:999px;color:var(--ink);text-decoration:none;font-size:1rem}
.lastprot a:hover{border-color:#9AA3AF}.lastprot b{color:#1A56B8}.lastprot small{color:var(--gray)}
.topics{display:grid;grid-template-columns:repeat(auto-fill,minmax(11.25rem,1fr));gap:10px;margin:0 0 14px}
.topics a{display:flex;flex-direction:column;gap:2px;padding:12px 14px;background:#fff;border:1px solid var(--line);border-radius:12px;color:var(--ink);text-decoration:none;min-height:44px}
.topics a:hover{border-color:#9AA3AF}.topics a.on{border:2px solid var(--ink)}
.wcards{display:grid;grid-template-columns:repeat(auto-fill,minmax(16.25rem,1fr));gap:10px;margin:0 0 8px}
.wcard{display:flex;flex-direction:column;gap:8px;padding:12px 14px;background:#fff;border:1px solid var(--line);border-radius:12px;color:var(--ink);text-decoration:none}
.wcard:hover{border-color:#9AA3AF}.wcard.on{border:2px solid var(--ink)}
.whead{display:flex;align-items:baseline;gap:8px}.whead .tname{font-weight:700;font-size:1.0625rem}.whead small{margin-inline-start:auto;color:var(--gray)}
.wbar{display:flex;height:8px;border-radius:4px;overflow:hidden;background:#E8ECF1}
.b-late{background:#B71C1C}.b-unt{background:#E08A1E}.b-rest{background:#9AA8BA}
.wlegend span{display:inline-block;width:10px;height:10px;border-radius:2px;margin-inline-start:8px}
.wchips{display:flex;flex-wrap:wrap;gap:6px}.wchip{border-radius:999px;padding:3px 10px;font-size:0.8125rem;font-weight:600;background:#EEF1F5;color:#36404D}
.wchip.hot{background:#FDECEC;color:#9B1C1C}.wchip.warm{background:#FFF1DC;color:#8A4B00}.wchip.cool{background:#E3F0FF;color:#1B4F8C}
.wworst{color:var(--gray);font-size:0.8125rem}
.bcard{display:flex;flex-direction:column;border:1px solid var(--line);border-radius:12px;overflow:hidden;color:var(--ink);text-decoration:none;background:#fff}
.bhead{background:#2E7D32;color:#fff;padding:10px 14px}.bcard .bhead small,.brole{color:#fff;opacity:.88;font-size:0.8125rem}
.bcard.t-hot .bhead{background:#C62828}.bcard.t-warm .bhead{background:#B85C00}.bcard.t-cool .bhead{background:#1565C0}.bcard.noone .bhead{background:#5B6B80}
.bbody{display:flex;flex-direction:column;gap:8px;padding:10px 14px 12px}
.bcard:hover{border-color:#9AA3AF}.bcard.on{outline:2px solid var(--ink)}
.party{background:#fff;border:1px solid var(--line);border-radius:12px;margin:0 0 10px;padding:10px 14px}.party.on{outline:2px solid var(--ink)}
.party h3{margin:0 0 6px;font-size:1.125rem}.party h3 a{color:var(--ink)}.party h3 small{color:var(--gray);font-weight:400;font-size:0.875rem}
.crow{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:4px 12px;padding:6px 0;border-top:1px solid #F0F1F3;font-size:1rem}
@media (max-width:640px){.crow{grid-template-columns:1fr}}
.leds{display:flex;flex-wrap:wrap;gap:3px}.bled{display:inline-block;width:9px;height:14px;border-radius:2px;background:#43A047}
.l-late{background:#E53935}.l-unt{background:#FB8C00}.l-back{background:#1E88E5}.l-ok{background:#43A047}.l-def{background:#B0BEC5}
.wlegend .bled{height:12px;margin-inline-start:8px}.held{display:block}
.topics .tname{font-weight:700;font-size:1rem;overflow-wrap:anywhere}.topics b{font-size:1.625rem;line-height:1.1;color:#2F3B4C}.topics small{color:var(--gray);font-size:0.8125rem}
.topicon{background:#fff;border:1px solid var(--line);border-radius:10px;padding:8px 12px;display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.pager{display:flex;gap:10px;align-items:center;justify-content:space-between;margin:12px 0;color:var(--gray);font-size:0.875rem}
@media (max-width:640px){main{padding:12px 10px 32px}h1{font-size:1.375rem}table:not(.cards){display:block;overflow-x:auto}td,th{font-size:0.9375rem;padding:6px;white-space:normal}input,select,textarea{max-width:100%}button,input[type=submit],select,input:not([type=checkbox]):not([type=radio]){min-height:44px}td a,li a,.subnav a,.note a,.acts a{display:inline-block;min-height:44px;line-height:44px}.acts button{min-height:44px}main .chips a,main .slinks a{min-height:44px}.crumbs a{display:inline-block;padding:13px 0}input[type=checkbox],input[type=radio]{width:24px;height:24px;margin:10px}.kpi{flex:1 1 100%}.dash table,.dash-latest,.dash-rest{width:100%}
header.top .bar{padding:0 10px;gap:4px 10px}html,body{max-width:100vw;overflow-x:hidden}
.side{order:5;width:100%;flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch;border-top:1px solid var(--line)}.side a{min-height:48px;flex:0 0 auto;white-space:nowrap}}
/* app look: night-blue top bar with teal touches, pill buttons, soft cards */
body{background:var(--bg)}
header.top{background:linear-gradient(135deg,var(--navy-2),var(--graphite));border-bottom:0;border-radius:0 0 22px 22px;box-shadow:0 4px 16px rgba(15,46,70,.25);margin-bottom:6px}
header.top .site-name,header.top form.switch select{color:#fff}
header.top form.switch select option{color:var(--ink)}
header.top form.switch label{color:var(--teal)}
header.top .out{color:rgba(255,255,255,.85)}header.top .out:hover{color:#fff}
.side{gap:6px;align-items:center;padding:8px 0}
.side a{min-height:38px;border:0;border-radius:999px;padding:0 14px;color:#fff;background:rgba(255,255,255,.10);font-weight:600}
.side a:hover{background:rgba(255,255,255,.26);color:#fff}
.side a.on{background:#fff;color:var(--graphite);border:0}
button,input[type=submit]{border-radius:999px;padding:8px 18px;font-weight:600}
button:hover{background:#1A4763}
button.secondary{background:var(--brand-light);color:var(--graphite);border-color:var(--brand-light)}button.secondary:hover{background:#C9DEF2}
button.danger{border-radius:999px}
input,select,textarea{border-radius:10px}
.panel,.kpi,.hub section,.waiting a,.topics a,.wcard,.bcard,.party,.lastprot a,.topicon{border-color:transparent;border-radius:var(--radius);box-shadow:var(--shadow)}
.kpi:hover,.waiting a:hover,.topics a:hover,.wcard:hover,.bcard:hover,a.kpi:hover{border-color:var(--brand-light);box-shadow:0 4px 18px rgba(15,46,70,.14)}
.kpi{border-top:4px solid var(--copper)!important}.kpi b{color:var(--ink)}.kpi.warn{background:#fff;border-top-color:var(--red)!important}.kpi.warn b,.kpi.warn span{color:var(--red)}
.waiting b.hot{color:var(--red)}.waiting b.warm{color:#B8460B}
.chips a{border-color:transparent;box-shadow:var(--shadow)}.chips a.on{background:var(--brand);border-color:var(--brand)}
.topics a.on,.wcard.on{border:2px solid var(--brand)}.bcard.on,.party.on{outline-color:var(--brand)}
.step.active{background:var(--brand);border-color:var(--brand)}
table{box-shadow:var(--shadow)}
td,th{border-color:var(--line)}th{background:var(--gray-light)}
.flash{border-radius:12px}
.lastprot b{color:var(--brand)}
dialog{border-radius:18px;border-color:transparent}
button.danger:hover{background:var(--red-light)}
@media (max-width:640px){header.top{border-radius:0 0 18px 18px}.side{border-top:0;padding:6px 0 10px}.side a{min-height:44px}}
</style></head><body>
<header class="top"><div class="bar">
<a class="brand" href="{{ home_url or url_for('sites') }}" aria-label="דף הבית"><span class="mark" aria-hidden="true">{{ brand[:1] }}</span></a>
{% if switch_sites and switch_sites|length > 1 %}<form class="switch" method="get" action="{{ url_for('switch_site') }}"><label><span class="lbl">אתר</span><select name="to" onchange="this.form.submit()" aria-label="החלפת אתר">{% if not on_site %}<option value="" selected disabled>{% if app_admin_url %}כל האתרים · ניהול כללי{% else %}בחירת אתר{% endif %}</option>{% endif %}{% for o in switch_sites %}<option value="{{ o.id }}" {% if on_site and o.id == current_site_id %}selected{% endif %}>{{ o.name }} · {{ o.roles|join(', ') }}{% if o.manage %} · ניהול{% endif %}</option>{% endfor %}</select></label><noscript><button>מעבר</button></noscript></form>
{% else %}<b class="site-name">{{ brand }}</b>{% endif %}
{% if side or app_admin_url or home_url %}<nav class="side" aria-label="תפריט האתר">{% if not side and home_url %}<a href="{{ home_url }}">לוח בקרה</a>{% endif %}{% for it in side %}<a{% if it['on'] %} class="on" aria-current="page"{% endif %} href="{{ it['url'] }}">{{ it['label'] }}{% if it['count'] %} <span class="navcnt">{{ it['count'] }}</span>{% endif %}</a>{% endfor %}
{% if app_admin_url %}<a href="{{ app_admin_url }}" class="{{ 'on' if request.endpoint == 'admin_overview' else '' }}">ניהול כללי</a>{% endif %}</nav>{% endif %}
<div class="fsz" role="group" aria-label="גודל טקסט"><button type="button" onclick="fsStep(-1)" title="הקטנת טקסט" aria-label="הקטנת טקסט">א-</button><button type="button" class="big" onclick="fsStep(1)" title="הגדלת טקסט" aria-label="הגדלת טקסט">א+</button></div>
<script>function fsStep(d){var h=document.documentElement,c=parseInt(h.getAttribute("data-fs")||(matchMedia("(max-width:640px)").matches?"2":"3"),10),n=Math.max(1,Math.min(5,c+d));h.setAttribute("data-fs",n);try{localStorage.setItem("fs",n)}catch(e){}}</script>
<a class="out" href="{{ url_for('logout') }}">יציאה</a>
</div></header>
<div class="shell">
<main id="main">
{% if crumbs and crumbs|length > 1 %}<nav class="crumbs" aria-label="מיקום">{% for c in crumbs %}{% if not loop.last and c[1] %}<a href="{{ c[1] }}">{{ c[0] }}</a> › {% elif loop.last %}<span aria-current="page">{{ c[0] }}</span>{% endif %}{% endfor %}</nav>{% endif %}
<h1>{{ heading or title }}</h1>
{% for m in get_flashed_messages() %}<p class="flash">{{ m }}</p>{% endfor %}
{{ body|safe }}</main></div>
<script>
(function(){
  // File pickers speak Hebrew: the browser's own button text follows its language, so a label stands in for it.
  document.querySelectorAll('input[type=file]').forEach(function(inp, i){
    var w = document.createElement('span'); w.className = 'filepick';
    inp.parentNode.insertBefore(w, inp); w.appendChild(inp);
    if (!inp.id) { inp.id = 'filepick-' + i; }
    var l = document.createElement('label'); l.className = 'pick'; l.htmlFor = inp.id;
    l.textContent = inp.multiple ? 'בחירת קבצים' : 'בחירת קובץ';
    var c = document.createElement('span'); c.className = 'chosen'; c.textContent = 'לא נבחר קובץ';
    w.appendChild(l); w.appendChild(c);
    inp.addEventListener('change', function(){
      c.textContent = inp.files.length ? Array.prototype.map.call(inp.files, function(f){ return f.name; }).join(', ') : 'לא נבחר קובץ';
    });
  });
})();
(function(){
  function toast(text, bad){
    var t=document.getElementById('ajax-toast');
    if(!t){ t=document.createElement('div'); t.id='ajax-toast';
      t.style.cssText='position:fixed;bottom:16px;left:16px;right:16px;max-width:360px;margin:auto;padding:10px 14px;border-radius:6px;color:#fff;z-index:9999;font-size:0.875rem;box-shadow:0 2px 8px rgba(0,0,0,.2)';
      document.body.appendChild(t); }
    t.style.background = bad ? '#C62828' : '#2E7D32';
    t.textContent = text; t.style.display = 'block';
    clearTimeout(t._h); t._h = setTimeout(function(){ t.style.display = 'none'; }, 3500);
  }
  function applyResult(form, d){
    var dlg = form.closest('dialog');
    if (dlg) { dlg.close(); }
    if (d.released) {
      // a released sub-task leaves its head task's line; it shows as a task of its own on the next load
      var sub = form.closest('.subrow');
      if (sub) { sub.style.transition = 'opacity .3s'; sub.style.opacity = '0'; setTimeout(function(){ sub.remove(); }, 300); }
      return;
    }
    var row = form.closest('[data-row]') || form.closest('tr');
    if (d.hide && row) {
      // on the warnings page the buttons sit in their own row under the task's row: remove both
      var rows = [row];
      if (row.classList.contains('warn-act') && row.previousElementSibling) { rows.push(row.previousElementSibling); }
      rows.forEach(function(r){ r.style.transition = 'opacity .3s'; r.style.opacity = '0'; });
      setTimeout(function(){ rows.forEach(function(r){ r.remove(); }); document.dispatchEvent(new CustomEvent('row-gone')); }, 300);
    } else if (row && d.status) {
      var pill = row.querySelector('.pill');
      if (pill) { pill.textContent = d.status; pill.className = 'pill ' + (d.css || ''); }
    }
    var now = document.getElementById('status-now');
    if (now && d.status) { now.textContent = d.status; }
  }
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (!f.matches || !f.matches('form[data-ajax]')) return;
    e.preventDefault();
    var fd = new FormData(f);
    if (e.submitter && e.submitter.name) { fd.append(e.submitter.name, e.submitter.value); }
    var buttons = f.querySelectorAll('button');
    buttons.forEach(function(b){ b.disabled = true; });
    fetch(f.getAttribute('action') || window.location.href, {method: 'POST', body: fd, credentials: 'same-origin',
        headers: {'X-Requested-With': 'fetch', 'Accept': 'application/json'}})
      .then(function(r){ if (!r.ok) { return r.json().catch(function(){ return {}; }).then(function(d){ throw new Error(d.message || 'העדכון לא נשמר, נסו שוב'); }); } return r.json(); })
      .then(function(d){ applyResult(f, d); toast(d.message || 'העדכון נשמר', false); })
      .catch(function(err){ toast(err.message || 'העדכון לא נשמר', true); })
      .finally(function(){ buttons.forEach(function(b){ b.disabled = false; }); });
  });
})();
</script>
</body></html>"""


# Order of option א of the site structure by role (16.12.2026): home, the supervisor's board, protocols, tasks,
# decisions, execution and money, supervision, then the site's management page.
SIDE_SITE_ITEMS = [
    ("משימות", "לוח בקרה", "site_view", "tasks"),
    ("משימות", "לוח בקרה מפקח", "supervisor_board", "tasks"),  # task managers only (see _side_menu)
    ("משימות", "פרוטוקולים לאישור", "protocol_desk", "protocols"),  # those who approve protocols only
    ("משימות", "החלטות שנשארו", "site_inbox", "tasks"),  # task managers who do not approve protocols (see _side_menu)
    ("משימות", "משימות וחיפוש", "site_search", "tasks"),
    ("משימות", "אינדקס החלטות", "recipient_file", "tasks"),
    ("משימות", "ביצוע וכסף", "site_payments", "tasks"),  # task managers only: invoices, schedule, building map
    ("משימות", "פיקוח", "supervision_view", "supervision"),
    ("אתר", "ניהול אתר", "site_manage", "tasks"),
    # Every other site screen is reached from the site management page (SITE_HUB),
    # so it is not repeated here (kept routable, with the same permissions).
]

# The site management page: every screen needed to run a site, grouped by job. Each person sees only the
# screens their role may open (may_open); screens outside SECTION_OF are for the administrator only.
# (label, endpoint, what it is for, count key or None)
SITE_HUB = [
    ("מחכה להחלטה", [
        ("החלטות שנשארו", "site_inbox", "מפרוטוקולים שפורסמו לפני המסך האחד, או שלא הוכרעו בו", "inbox"),
        ("פרוטוקולים שהתפצלו ותיקון תאריכים", "site_split_repair", "חלקים לאיחוד ותאריכים שלא מתאימים לשם הקובץ", "splits"),
        ("כפילויות ואיחוד", "dedupe_hub", "משימות כפולות, המשכיות, כללי איחוד וצימודי מילים, בלשוניות", "dedupe"),
    ]),
    ("קליטת פרוטוקולים", [
        ("מאגר פרוטוקולים וטיוטות", "site_protocols", "כל הפרוטוקולים שעלו לצפייה, וטיוטות לבדיקה ופרסום", "drafts"),
        ("עריכת תאריכים וסוגים", "protocol_dates", "טבלה אחת לתיקון ידני, מול התאריך שבשם הקובץ", None),
        ("העלאת פרוטוקול", "meeting_upload", "קובץ PDF ידני, באותם כללים כמו מייל", None),
        ("כל הסיכומים שהגיעו", "meetings_index", "כולל טיוטות, נמענים וחיפוש לפי תאריך", None),
        ("ביקורת ומחיקת פרוטוקולים", "site_audit", "פרוטוקול שנקלט פעמיים, פערי תאריכים, מחיקה", None),
        ("בדיקת Gmail של האתר", "site_gmail_check", "מה הגיע במייל לאתר, בלי לקלוט", None),
    ]),
    ("מעקב ורצף לאורך פרוטוקולים", [
        ("הכנה לישיבה הבאה", "next_meeting_view", "סדר יום לפי נושא, מהדחוף ביותר, להדפסה", None),
        ("לוח התקדמות לפי נושא", "progress_board", "חדשות, ממשיכות ונסגרו מול הפרוטוקול הקודם", None),
        ("זיהוי נושאים", "topic_model_view", "הצעות: פירוק נושאים גדולים, נושא למשימות בלי נושא, משימות חדשות", None),
        ("סיכומי נושא", "topic_summaries_view", "סעיפים שנשמרו כמסמך עם כותרת, להורדה כ-PDF", None),
        ("חוטי נושא", "topic_threads_view", "כל ההיסטוריה של נושא אחד", None),
    ]),
    ("משימות ואנשים", [
        ("לוח טיפול במשימות", "task_desk", "המשימות הפתוחות לעבודה", None),
        ("יומן פעולות", "audit_log_view", "מי מחק, מיזג, שחרר, פרסם או הכריע, ומתי (נשמר שנה)", None),
        ("שיוך משימות", "assignments", "אחראים ומכותבים", None),
        ("אנשי קשר", "site_contacts", "", None),
        ("אחראים שחסרים באנשי הקשר", "missing_people_view", "שמות מעמודת \"לטיפול\" שאינם ברשימה: הוספה פעם אחת ושיוך המשימות", None),
        ("דוח CC", "cc_report", "", None),
        ("שליחת קישורים", "site_send_links", "קישור אישי לכל אחראי", None),
        ("הרשאות לפי תפקיד", "site_role_permissions", "מה כל תפקיד רואה ומשנה באתר", None),
    ]),
    ("דוחות ומסמכים", [
        ("החלטות", "decisions_view", "", None),
        ("פיקוח", "supervision_view", "", None),
        ("תוכניות", "plans_view", "", None),
        ("התקדמות לפי קומה ושלב", "progress_view", "", None),
        ("תמונות לפי נושא", "site_images", "", None),
        ("הדפסה", "site_print", "", None),
    ]),
]

# The application management page (administrator): everything that is not one site's.
APP_HUB = [
    ("קליטה", [
        ("יומן קליטה וסיכומי פרסום", "intake_log_view", "כל מייל, העלאה ופרסום, עם סיכום", None),
        ("תור מנהל", "admin_queue", "שורות שלא זוהו בוודאות", "queue"),
        ("בדיקת Gmail", "gmail_check", "מה הגיע ב-14 הימים האחרונים ולאיזה אתר", None),
    ]),
    ("אנשים והגדרות", [
        ("ייבוא אנשי קשר", "contacts_import", "", None),
        ("סנכרון תפקידים", "roles_sync", "", None),
        ("מיפוי תפקידים", "role_map_view", "אדריכל, מנהל פרויקט… לתפקידים הקבועים", None),
        ("סטטוסי משימות", "task_statuses_view", "", None),
        ("צימודים כלליים", "admin_equivalences", "לכל האתרים", None),
        ("אתר חדש", "site_new", "", None),
    ]),
    ("תחזוקת נתונים", [
        ("תיקון שיוכי תת-משימה", "repair_links_view", "", None),
        ("איחוד סוג פרוטוקול", "unify_kinds_view", "שבועית ← ביצוע", "weekly"),
        ("ייצוא משימות (CSV)", "export_tasks_csv", "", None),
        ("ייצוא פרוטוקולים (CSV)", "export_meetings_csv", "", None),
    ]),
]


def may_open(me, site_id, endpoint):
    """Whether this person may open the screen (read), by the same rule as require_access."""
    return access_decision(me, endpoint, {"site_id": site_id} if site_id is not None else {}, "GET") is None


def hub_groups(hub, me, site_id=None, counts=None):
    """The hub's groups with only the screens this person may open; empty groups are left out."""
    out = []
    for name, items in hub:
        links = []
        for label, endpoint, note, key in items:
            if not may_open(me, site_id, endpoint):
                continue
            url = url_for(endpoint, site_id=site_id) if site_id is not None else url_for(endpoint)
            links.append({"label": label, "url": url, "note": note, "count": (counts or {}).get(key) if key else None})
        if links:
            out.append({"name": name, "links": links})
    return out


HUB_TPL = """<div class="hub">{% for g in hub %}<section><h4>{{ g.name }}</h4>
{% for l in g.links %}<a href="{{ l.url }}"><b>{{ l.label }}</b>{% if l.count %} <span class="cnt">{{ l.count }}</span>{% endif %}{% if l.note %}<small>{{ l.note }}</small>{% endif %}</a>{% endfor %}
</section>{% endfor %}</div>"""


def _page_site_id():
    """The site a page belongs to: from its address, or from the protocol or task it shows."""
    args = request.view_args or {}
    if args.get("site_id") is not None:
        return args["site_id"]
    for key, sql in (("meeting_id", "SELECT site_id FROM meetings WHERE id=?"),
                     ("task_id", "SELECT site_id FROM tasks WHERE id=?")):
        if args.get(key) is not None:
            row = db().execute(sql, (args[key],)).fetchone()
            return row[0] if row else None
    return None


def _side_menu():
    """Side menu for signed-in people: the site's screens they may open, then general administration."""
    if not has_request_context():
        return {}
    me = current_contact()
    if me is None or request.endpoint is None or request.endpoint in PUBLIC_ENDPOINTS:
        return {}
    site_id = _page_site_id()
    if site_id is not None and site_id != session.get("last_site_id"):
        remember_site(me, site_id)
    side, title = [], ""
    dk = desk_kind(me)
    if dk:
        return _desk_menu(me, dk, site_id)
    if site_id is not None:
        row = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
        if row is not None:
            title = row["name"]
            sections = set()
            if not me["is_admin"]:
                for role in roles_on_site(me, site_id):
                    sections |= role_sections(role, site_id=site_id)
            seen_labels = set()
            for group, label, endpoint, section in SIDE_SITE_ITEMS:
                if endpoint == "site_inbox" and (not is_task_manager(me, site_id) or can_approve_protocols(me, site_id)):
                    continue  # whoever approves protocols finds what is left inside the protocols screen
                if endpoint == "protocol_desk" and not can_approve_protocols(me, site_id):
                    continue
                if endpoint in ("supervisor_board", "site_payments") and not is_task_manager(me, site_id):
                    continue
                if (me["is_admin"] or section in sections) and label not in seen_labels:
                    seen_labels.add(label)
                    side.append({"group": group, "label": label, "url": url_for(endpoint, site_id=site_id),
                                 "on": request.endpoint == endpoint or (endpoint == "site_payments" and request.endpoint in
                                                                         ("plan_vs_paid_page", "building_map_page")),
                                 "count": inbox_count(site_id) if endpoint == "site_inbox" else
                                 protocols_waiting(site_id) if endpoint == "protocol_desk" else 0})
    if side and len(my_sites(me)) > 1:
        side.append({"group": "", "label": "הפריטים שלי מכל האתרים", "url": url_for("my_items"),
                     "on": request.endpoint == "my_items", "count": 0})
    # Everything else lives in the two management pages: the site's (supervisor) and the application's (admin).
    home_url = ""
    if side:
        home_url = url_for("site_view", site_id=site_id)
    else:
        # a page of no site (the admin pages): back to the site last opened, not to the first site
        last = db().execute("SELECT id FROM sites WHERE id=?", (session.get("last_site_id"),)).fetchone()
        # no site opened since signing in: the site choice, never the first site or the one of an earlier sign-in
        home_url = url_for("site_view", site_id=last["id"]) if last is not None else url_for("choose_site")
    if me["is_admin"]:
        # the administrator's home (option א of the site structure by role): first in the menu, and the logo
        if not side:
            side.append({"group": "", "label": "לוח בקרה", "url": home_url, "on": False, "count": 0})
        side.insert(0, {"group": "", "label": "בית", "url": url_for("sites"), "on": request.endpoint == "sites", "count": 0})
        home_url = url_for("sites")
    groups = []
    for it in side:
        if not groups or groups[-1]["name"] != it["group"]:
            groups.append({"name": it["group"], "items": []})
        groups[-1]["items"].append(it)
    return {"side": side, "side_groups": groups, "side_title": title, "home_url": home_url,
            "app_admin_url": url_for("admin_overview") if me["is_admin"] else "",
            "switch_sites": my_sites(me), "current_site_id": site_id or session.get("last_site_id"),
            # a page of no site (general administration, choosing a site) names no site as the current one
            "on_site": bool(title)}


def _pic_mark_maker(sid):
    """Returns the camera-icon helper for one site's tasks (used by the page and by embedded tabs)."""
    pic_ids = set()
    if sid is not None:
        pic_ids = {r[0] for r in db().execute("SELECT DISTINCT task_id FROM task_images WHERE site_id=?", (sid,)).fetchall()}

    def pic_mark(task_id):
        if sid is None or task_id not in pic_ids:
            return ""
        href = url_for("site_images", site_id=sid, task=task_id)
        return Markup(f' <a href="{href}" title="יש תמונה שמורה למשימה" style="text-decoration:none">📷</a>')
    return pic_mark


PICK_SEARCH_SCRIPT = """<script>
(function(){
  if (window.__pickSearch) return;
  window.__pickSearch = true;
  function enhance(sel){
    if (sel.getAttribute('data-picker')) return;
    sel.setAttribute('data-picker', '1');
    var items = Array.prototype.map.call(sel.options, function(o){ return {value: o.value, text: o.text}; });
    var box = document.createElement('input');
    box.type = 'search';
    box.placeholder = 'חיפוש לפי שם, ארגון או תפקיד';
    box.setAttribute('aria-label', 'חיפוש אחראי');
    box.autocomplete = 'off';
    box.style.cssText = 'width:200px;margin-inline-end:4px;vertical-align:middle';
    sel.parentNode.insertBefore(box, sel);
    function show(q){
      var words = q.trim().toLowerCase().split(/\\s+/).filter(Boolean);
      var prev = sel.value;
      var matches = items.filter(function(it){
        if (it.value === '') return false;
        var t = it.text.toLowerCase();
        return words.every(function(w){ return t.indexOf(w) !== -1; });
      });
      var list = words.length ? matches : items;
      sel.innerHTML = '';
      list.forEach(function(it){
        var o = document.createElement('option'); o.value = it.value; o.text = it.text; sel.appendChild(o);
      });
      if (words.length && !matches.length) {
        var none = document.createElement('option'); none.value = ''; none.text = 'אין התאמה'; none.disabled = true;
        sel.appendChild(none);
      }
      var kept = Array.prototype.some.call(sel.options, function(o){ return o.value === prev && !o.disabled; });
      if (kept) sel.value = prev;
      else if (words.length && matches.length) sel.value = matches[0].value;
      else sel.selectedIndex = 0;
    }
    box.addEventListener('input', function(){ show(box.value); });
    box.addEventListener('keydown', function(e){
      if (e.key === 'Enter' || e.key === 'ArrowDown') { e.preventDefault(); sel.focus(); }
    });
  }
  function run(){ Array.prototype.forEach.call(document.querySelectorAll('select[data-search]'), enhance); }
  run();
  new MutationObserver(run).observe(document.body, {childList: true, subtree: true});
})();
</script>"""


# 'כפילויות ואיחוד': the screens that find tasks recorded more than once, shown as tabs of one screen.
# (label, endpoint, count key or None)
DEDUPE_TABS = [
    ("משימות שנרשמו פעמיים", "site_duplicates", "duplicates"),
    ("חזרו ונרשמו כתת-משימה", "repeat_duplicates", "repeats"),
    ("המשכיות לאורך פרוטוקולים", "continuity_view", "continuity"),
    ("כללי איחוד", "task_hygiene_view", None),
    ("צימודי מילים ונושאים", "site_equivalences", "equivalences"),
]
# a screen reached from a tab belongs to it (the continuity settings belong to the continuity tab)
DEDUPE_ENDPOINTS = {ep: ep for _, ep, _ in DEDUPE_TABS} | {"continuity_tune": "continuity_view"}


def _pending_equivalences(site_id):
    return db().execute("SELECT COUNT(*) FROM equivalences WHERE site_id=? AND status='ממתין'", (site_id,)).fetchone()[0]


def dedupe_counts(site_id):
    """What each tab holds, once per request."""
    if has_request_context() and g.get("dedupe_counts", (None,))[0] == site_id:
        return g.dedupe_counts[1]
    out = {"duplicates": len(duplicate_pairs(site_id)), "repeats": len(repeat_pairs(site_id)),
           "continuity": len(continuity_analysis(site_id)["group_rows"]),
           "equivalences": _pending_equivalences(site_id)}
    if has_request_context():
        g.dedupe_counts = (site_id, out)
    return out


def dedupe_tabs(site_id):
    me = current_contact()
    counts = dedupe_counts(site_id)
    return [{"label": label, "ep": ep, "url": url_for(ep, site_id=site_id), "n": counts.get(key) if key else None}
            for label, ep, key in DEDUPE_TABS if may_open(me, site_id, ep)]


def dedupe_strip(site_id):
    """The tab row at the top of each 'כפילויות ואיחוד' screen."""
    tabs = dedupe_tabs(site_id)
    if len(tabs) < 2:
        return ""
    current = DEDUPE_ENDPOINTS.get(request.endpoint)
    return render_template_string("""<style>
.dtabs{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 16px;padding:0 0 10px;border-bottom:1px solid var(--line)}
.dtabs b.t{font-size:0.8125rem;color:var(--gray);align-self:center;margin-inline-end:6px}
.dtabs a{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 14px;border:1px solid var(--line);border-radius:22px;background:#fff;color:var(--ink);text-decoration:none}
.dtabs a[aria-current]{background:var(--ink);border-color:var(--ink);color:#fff}
.dtabs a .n{font-weight:700}.dtabs a.zero .n{color:var(--gray);font-weight:400}
</style><nav class="dtabs" aria-label="כפילויות ואיחוד"><b class="t">כפילויות ואיחוד</b>{% for t in tabs %}<a href="{{ t.url }}"{% if t.ep == current %} aria-current="page"{% endif %}{% if t.n == 0 %} class="zero"{% endif %}>{{ t.label }}{% if t.n is not none %} <span class="n">{{ t.n }}</span>{% endif %}</a>{% endfor %}</nav>""",
                                  tabs=tabs, current=current)


def page(title, body, **ctx):
    # ?embed=1 returns just the page body, so the updates hub can show each form in a tab.
    if has_request_context() and request.args.get("embed"):
        # Embedded tabs need the same stylesheet and right-to-left direction as the full page.
        style = PAGE[PAGE.index("<style>"):PAGE.index("</style>") + len("</style>")]
        embed_body = style + '<div dir="rtl" style="padding:4px 6px;background:#fff">' + body + "</div>" + PICK_SEARCH_SCRIPT
        return render_template_string(embed_body, pic_mark=_pic_mark_maker((request.view_args or {}).get("site_id")), **ctx)
    site = ctx.get("s")
    brand = site["name"] if site is not None and "name" in site.keys() else "ניהול פרויקטים"
    crumbs = []
    sid = (request.view_args or {}).get("site_id") if has_request_context() else None
    if sid is not None:
        row = db().execute("SELECT id, name FROM sites WHERE id=?", (sid,)).fetchone()
        if row is not None:
            crumbs.append((row["name"], url_for("site_view", site_id=row["id"])))
    # The site's name is in the top bar: a page title does not repeat it ("התרעות - בית העמודים" -> "התרעות").
    heading = title
    if crumbs and title and title != crumbs[-1][0]:
        for sep in (" - ", ": "):
            if title.endswith(sep + crumbs[-1][0]):
                heading = title[: -len(sep + crumbs[-1][0])]
    if heading and (not crumbs or heading != crumbs[-1][0]):
        crumbs.append((heading, None))
    pic_mark = _pic_mark_maker(sid)
    strip = dedupe_strip(sid) if sid is not None and request.endpoint in DEDUPE_ENDPOINTS else ""

    return render_template_string(PAGE, title=title, heading=heading, body=strip + render_template_string(body, pic_mark=pic_mark, **ctx) + PICK_SEARCH_SCRIPT,
                                  url_for=url_for, get_flashed_messages=get_flashed_messages, brand=brand,
                                  crumbs=crumbs, **_side_menu())


def admin_home_data(today=None):
    """What the administrator's home shows: what is stuck in intake, what waits for them, and every site at a glance."""
    today = today or dt.date.today().isoformat()
    one = lambda sql, args=(): db().execute(sql, args).fetchone()[0]
    attention = [
        {"label": "קבצים שממתינים לבדיקה", "n": one("SELECT COUNT(*) FROM mail_review WHERE status='ממתין'"),
         "note": "שולח לא מאושר, אתר או סוג לא מזוהים, או סיכום שכבר נקלט", "url": url_for("admin_overview") + "#pending-h"},
        {"label": "קליטה שנכשלה", "n": one("SELECT COUNT(*) FROM intake_jobs WHERE status='failed'"),
         "note": "קבצים שהקליטה שלהם נעצרה, לניסיון חוזר", "url": url_for("intake_log_view")},
        {"label": "בתור הקליטה עכשיו", "n": one("SELECT COUNT(*) FROM intake_jobs WHERE status IN ('waiting','working')"),
         "note": "קבצים שעוד נקלטים", "url": url_for("intake_log_view"), "calm": True},
        {"label": "תור מנהל מערכת", "n": one("SELECT COUNT(*) FROM admin_queue WHERE COALESCE(status,'') IN ('', 'פתוח')"),
         "note": "שורות שלא זוהו בוודאות", "url": url_for("admin_queue")},
        {"label": "פרוטוקולים באתר הלא נכון", "n": len(misfiled_meetings()),
         "note": "הכותרת או שם הקובץ נוקבים באתר אחר", "url": url_for("misfiled_protocols")},
        {"label": "משתמשים בלי אתר", "n": one("""SELECT COUNT(*) FROM contacts c WHERE c.password_hash IS NOT NULL
             AND COALESCE(c.is_admin,0)=0 AND NOT EXISTS (SELECT 1 FROM memberships m WHERE m.contact_id=c.id)"""),
         "note": "יש להם כניסה למערכת, אבל לא שויכו לאף אתר", "url": url_for("role_map_view")},
    ]
    for a in attention:
        a["tone"] = "calm" if a.get("calm") or not a["n"] else "hot"
    open_names = set(task_status_names("open"))
    rows = []
    for r in db().execute("SELECT * FROM sites ORDER BY id").fetchall():
        d = dict(r)
        tasks = [t for t in db().execute("SELECT status, target_date, target_text FROM tasks WHERE site_id=? AND merged_into IS NULL",
                                         (d["id"],)).fetchall() if t["status"] in open_names]
        last = db().execute("SELECT MAX(meeting_date) FROM meetings WHERE site_id=? AND status='published'", (d["id"],)).fetchone()[0]
        days = (dt.date.fromisoformat(today) - dt.date.fromisoformat(last)).days if last else None
        end_txt = construction_schedule(d["land_date"], d["months_total"])[0]
        d.update({"open": len(tasks), "late": sum(1 for t in tasks if priority_of(t, today) <= 1),
                  "waiting": protocols_waiting(d["id"]), "last": last, "days": days, "stale": days is None or days > 21,
                  "land_shown": _dmy(d["land_date"]),
                  "delivery_shown": _dmy(d["delivery_date"]) if d["delivery_date"] else (f"{end_txt} (מחושב)" if end_txt else "")})
        rows.append(d)
    return attention, rows


@app.route("/")
def sites():
    """The administrator's home (option א of the site structure by role): what is stuck and needs them, then every
    site at a glance. Anyone else is sent to their own home before reaching it (require_access)."""
    attention, rows = admin_home_data()
    return page("בית מנהל מערכת", """
<p class="note">מה תקוע בקליטה ומה מחכה לך, ואחריו כל האתרים במבט אחד. שאר המסכים הכלליים ב<a href="{{ url_for('admin_overview') }}">ניהול כללי</a>.</p>
<div class="waiting">{% for a in attention %}<a href="{{ a.url }}"><span>{{ a.label }}</span><b class="{{ a.tone }}">{{ a.n }}</b><small>{{ a.note }}</small></a>{% endfor %}</div>
<h2>אתרים במבט אחד</h2>
<p class="note">פרוטוקול אחרון שפורסם לפני יותר מ-3 שבועות מסומן באדום. <a href="{{ url_for('site_new') }}">אתר חדש</a></p>
<table class="cards"><tr><th>אתר</th><th>פרוטוקול אחרון</th><th>ממתינים לאישור</th><th>פתוחות</th><th>באיחור או מיידי</th><th>עלייה לקרקע</th><th>מסירה</th><th></th></tr>
{% for s in rows %}<tr><td data-label="אתר"><a href="{{ url_for('site_view', site_id=s['id']) }}"><b>{{ s['name'] }}</b></a></td>
<td data-label="פרוטוקול אחרון"{% if s.stale %} style="color:#A61B1B;font-weight:700"{% endif %}>{% if s['last'] %}{{ s['last']|ddmmyy }} <small>(לפני {{ s.days }} ימים)</small>{% else %}עדיין לא פורסם{% endif %}</td>
<td data-label="ממתינים לאישור">{% if s.waiting %}<a href="{{ url_for('protocol_desk', site_id=s['id']) }}" style="color:#A61B1B;font-weight:700">{{ s.waiting }}</a>{% else %}0{% endif %}</td>
<td data-label="פתוחות">{{ s.open }}</td><td data-label="באיחור או מיידי">{% if s.late %}<b style="color:#A61B1B">{{ s.late }}</b>{% else %}0{% endif %}</td>
<td data-label="עלייה לקרקע">{{ s['land_shown'] or '—' }}</td><td data-label="מסירה">{{ s['delivery_shown'] or '—' }}</td>
<td><a href="{{ url_for('site_manage', site_id=s['id']) }}">ניהול אתר</a></td></tr>{% endfor %}</table>
<style>.waiting a small{display:block}</style>
""", attention=attention, rows=rows)


@app.route("/sites/new", methods=["GET", "POST"])
def site_new():
    if request.method == "POST":
        f = request.form
        cur = db().execute(
            "INSERT INTO sites(name, address, land_date, delivery_date, months_total, contract_ref) VALUES (?,?,?,?,?,?)",
            (f["name"].strip(), f.get("address", ""), parse_date(f.get("land_date", "")),
             parse_date(f.get("delivery_date", "")), int(f.get("months_total") or 0), f.get("contract_ref", "")))
        db().commit()
        return redirect(url_for("sites"))
    return page("אתר חדש", """
<form method="post">
<p>שם פרויקט <input name="name" required></p><p>כתובת <input name="address"></p>
<p>תאריך עלייה לקרקע (לפי החוזה, dd.mm.yy) <input name="land_date"></p>
<p>תאריך מסירה (לפי החוזה) <input name="delivery_date"></p>
<p>סך חודשי הביצוע (לפי החוזה) <input name="months_total" type="number"></p>
<p>מזהה חוזה <input name="contract_ref"></p>
<button>שמירה</button></form>""", url_for=url_for)


def _import_dir():
    return os.path.join(UPLOAD_DIR, "imports")


def _valid_token(token):
    return len(token) == 32 and all(c in "0123456789abcdef" for c in token)


def _desired_roles(role_text):
    parts = [_site_role_of(p) for p in (role_text or "").split(",")]
    return [r for r in dict.fromkeys(p for p in parts if p)]


def _role_plan(rows, site_id):
    """Compare the file with the site's roles, person by person. People not in the file keep
    their roles; a row with no role leaves that person's roles alone."""
    desired_by_contact, plan = {}, {}
    for r in rows:
        email = (r.get("email") or "").strip().lower()
        if not email or not re.fullmatch(EMAIL_PATTERN, email):
            continue
        c = db().execute("SELECT id, first_name, last_name FROM contacts WHERE email=?", (email,)).fetchone()
        if c is None:
            plan.setdefault(email, {"email": email, "name": "", "contact_id": None,
                                    "status": "לא קיים במערכת - ידולג"})
            continue
        sites = _sites_of_contact(c["id"])
        if (sites and site_id not in sites) or not can_add_role(current_contact(), c["id"], site_id):
            # a person of another site: neither shown nor changed by this site's file
            plan.setdefault(email, {"email": email, "name": "", "contact_id": None,
                                    "status": "שייך לאתר אחר - ידולג"})
            continue
        desired = desired_by_contact.setdefault(c["id"], set())
        desired.update(_desired_roles(r.get("role")))
        plan[email] = {"email": email, "name": f"{c['first_name'] or ''} {c['last_name'] or ''}".strip(),
                       "contact_id": c["id"], "status": ""}
    out = []
    for item in plan.values():
        cid = item["contact_id"]
        if cid is None:
            out.append(item)
            continue
        current = {x[0] for x in db().execute(
            "SELECT site_role FROM memberships WHERE site_id=? AND contact_id=?", (site_id, cid)).fetchall()}
        desired = desired_by_contact.get(cid, set())
        if not desired:
            item["status"] = "אין תפקיד בקובץ - לא משתנה"
            item.update(current=sorted(current), add=[], remove=[])
        else:
            item.update(current=sorted(current), add=sorted(desired - current), remove=sorted(current - desired),
                        desired=sorted(desired))
            item["status"] = "ללא שינוי" if not (desired ^ current) else "ייעודכן"
        out.append(item)
    return out


@app.route("/roles/sync", methods=["GET"])
def roles_sync():
    # people are always filed under a site chosen on purpose: the site's own link, or a choice here,
    # never the site visited last
    all_sites, chosen = _admin_site_pick(allow_all=False, follow_last=False)
    return page("סנכרון תפקידים לפי קובץ (למנהל המערכת)", """
<p class="note">לכל איש קשר שמופיע בקובץ, התפקידים באתר יהיו בדיוק אלה שבקובץ. אנשים שלא בקובץ לא ישתנו. לפני האישור תראה מה יתווסף ומה יוסר.</p>
<form method="post" action="{{ url_for('roles_sync_preview') }}" enctype="multipart/form-data">
<p>אתר <select name="site_id" required><option value="" disabled {% if not chosen %}selected{% endif %}>בחר אתר</option>{% for s in all_sites %}<option value="{{ s['id'] }}" {% if s['id'] == chosen %}selected{% endif %}>{{ s['name'] }}</option>{% endfor %}</select></p>
<p>קובץ xlsx <input type="file" name="file" accept=".xlsx" required></p>
<button>בדיקה</button></form>
""", all_sites=all_sites, chosen=chosen, url_for=url_for)


@app.route("/roles/sync/preview", methods=["POST"])
def roles_sync_preview():
    f = request.files.get("file")
    site_id = request.form.get("site_id", type=int)
    if not f or not site_id:
        flash("יש לבחור אתר וקובץ")
        return redirect(url_for("roles_sync"))
    os.makedirs(_import_dir(), exist_ok=True)
    token = uuid.uuid4().hex
    tmp_xlsx = os.path.join(_import_dir(), token + ".xlsx")
    f.save(tmp_xlsx)
    try:
        rows = _contact_rows(tmp_xlsx)
    except ValueError as exc:
        os.remove(tmp_xlsx)
        flash(str(exc))
        return redirect(url_for("roles_sync"))
    os.remove(tmp_xlsx)
    with open(_import_rows_file(token), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False)
    plan = _role_plan(rows, site_id)
    site = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    return page("בדיקת סנכרון תפקידים", """
<p class="flash">הסנכרון יחול על האתר: <b>{{ site_name }}</b> בלבד. זו תצוגה מקדימה: עדיין לא נשמר דבר.</p>
<table><tr><th>דוא"ל</th><th>שם</th><th>תפקידים היום</th><th>בקובץ</th><th>יתווסף</th><th>יוסר</th><th>סטטוס</th></tr>
{% for p in plan %}<tr><td dir="ltr">{{ p['email'] }}</td><td>{{ p['name'] }}</td>
<td>{{ (p['current'] or [])|join(', ') }}</td><td>{{ (p['desired'] or [])|join(', ') }}</td>
<td>{{ (p['add'] or [])|join(', ') }}</td><td>{{ (p['remove'] or [])|join(', ') }}</td><td>{{ p['status'] }}</td></tr>{% endfor %}</table>
<form method="post" action="{{ url_for('roles_sync_confirm') }}">
<input type="hidden" name="token" value="{{ token }}"><input type="hidden" name="site_id" value="{{ site_id }}">
<button>אישור הסנכרון</button></form>
""", plan=plan, token=token, site_id=site_id, site_name=site["name"], url_for=url_for)


@app.route("/roles/sync/confirm", methods=["POST"])
def roles_sync_confirm():
    token = request.form.get("token", "")
    site_id = request.form.get("site_id", type=int)
    path = _import_rows_file(token) if _valid_token(token) else None
    if not site_id or not path or not os.path.exists(path):
        flash("הבדיקה פגה, העלה את הקובץ שוב")
        return redirect(url_for("roles_sync"))
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)
    os.remove(path)
    for item in _role_plan(rows, site_id):
        if item.get("contact_id") is None or item["status"] != "ייעודכן":
            continue
        for role in item["remove"]:
            db().execute("DELETE FROM memberships WHERE site_id=? AND contact_id=? AND site_role=?",
                         (site_id, item["contact_id"], role))
        for role in item["add"]:
            db().execute("INSERT OR IGNORE INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)",
                         (site_id, item["contact_id"], role))
    db().commit()
    rematch_site(site_id)
    return redirect(url_for("site_view", site_id=site_id))


@app.route("/contacts/<int:contact_id>/edit", methods=["GET", "POST"])
def contact_edit(contact_id):
    c = db().execute("SELECT * FROM contacts WHERE id=?", (contact_id,)).fetchone() or abort(404)
    me = current_contact()
    if not can_manage_contact(me, contact_id):
        abort(403)
    values ={key: (c[key] or "") for key, _ in CONTACT_EDIT_FIELDS}
    error = None
    if request.method == "POST":
        for key, _ in CONTACT_EDIT_FIELDS:
            new = (request.form.get(key) or "").strip()
            if not new and not me["is_admin"]:
                new = values[key]  # supervisors cannot blank a field; only the administrator can
            values[key] = new
        email = values["email"]
        if email and not re.fullmatch(EMAIL_PATTERN, email):
            error = 'כתובת הדוא"ל לא תקינה.'
        elif email and db().execute("SELECT 1 FROM contacts WHERE email=? AND id<>?",
                                    (email, contact_id)).fetchone():
            error = 'כתובת הדוא"ל כבר שייכת לאיש קשר אחר.'
        if error is None:
            side = request.form.get("party_side") or ""
            db().execute("UPDATE contacts SET party_side=? WHERE id=?", (side if side in PARTY_SIDES else None, contact_id))
            db().execute(
                "UPDATE contacts SET first_name=?, last_name=?, org=?, role=?, phone=?, mobile=?, email=?, address=? "
                "WHERE id=?",
                (values["first_name"] or None, values["last_name"] or None, values["org"] or None,
                 values["role"] or None, values["phone"] or None, values["mobile"] or None,
                 values["email"] or None, values["address"] or None, contact_id))
            db().commit()
            return redirect(url_for("sites"))
    memberships = db().execute(
        """SELECT m.site_id, m.site_role, s.name FROM memberships m JOIN sites s ON s.id = m.site_id
           WHERE m.contact_id=? ORDER BY s.id, m.site_role""", (contact_id,)).fetchall()
    return page("עריכת איש קשר", """
<form method="post">
{% for key, label in fields %}<p>{{ label }} <input name="{{ key }}" value="{{ values[key] }}" size="30"></p>{% endfor %}
<p><label>צד (תחת מי יושב, לאינדקס ההחלטות) <select name="party_side"><option value="">אוטומטי לפי התפקיד{% if auto_side %}: {{ auto_side }}{% endif %}</option>
{% for x in sides %}<option{% if x == side %} selected{% endif %}>{{ x }}</option>{% endfor %}</select></label></p>
<button>שמירה</button></form>
{% if error %}<p class="note">{{ error }}</p>{% endif %}
{% if not is_admin %}<p class="note">שדה ריק משאיר את הערך הקיים. מחיקת שדות מותרת למנהל המערכת בלבד.</p>{% endif %}
<h3>תפקידים באתרים</h3>
<table><tr><th>אתר</th><th>תפקיד</th>{% if is_admin %}<th></th>{% endif %}</tr>
{% for m in memberships %}<tr><td>{{ m['name'] }}</td><td>{{ m['site_role'] }}</td>
{% if is_admin %}<td><form method="post" action="{{ url_for('contact_role_remove', contact_id=cid) }}">
<input type="hidden" name="site_id" value="{{ m['site_id'] }}"><input type="hidden" name="site_role" value="{{ m['site_role'] }}">
<button>הסרה</button></form></td>{% endif %}</tr>{% else %}<tr><td colspan="3">אין תפקידים</td></tr>{% endfor %}</table>
<form method="post" action="{{ url_for('contact_role_add', contact_id=cid) }}">
אתר <select name="site_id">{% for s in sites %}<option value="{{ s['id'] }}">{{ s['name'] }}</option>{% endfor %}</select>
תפקיד <input name="site_role" size="16"> <button>הוספה</button></form>
{% if is_admin and not c['is_admin'] %}
<h3>מחיקת איש קשר</h3>
<form method="post" action="{{ url_for('contact_delete', contact_id=cid) }}">
<button>מחיקת איש הקשר (מנהל המערכת בלבד)</button></form>
{% endif %}
""", fields=CONTACT_EDIT_FIELDS, values=values, error=error, is_admin=bool(me["is_admin"]),
        memberships=memberships, sites=db().execute("SELECT id, name FROM sites ORDER BY id").fetchall(),
        cid=contact_id, c=c, sides=PARTY_SIDES, side=c["party_side"] or "",
        auto_side=party_side_of_text(c["role"]) or next((party_side_of_text(m["site_role"]) for m in memberships
                                                         if party_side_of_text(m["site_role"])), ""))


@app.route("/contacts/<int:contact_id>/roles/add", methods=["POST"])
def contact_role_add(contact_id):
    db().execute("SELECT 1 FROM contacts WHERE id=?", (contact_id,)).fetchone() or abort(404)
    site_id = request.form.get("site_id", type=int)
    role = _site_role_of(request.form.get("site_role", ""))
    if not site_id or not role or not db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone():
        abort(400)
    if not can_add_role(current_contact(), contact_id, site_id):
        abort(403)
    db().execute("INSERT OR IGNORE INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)",
                 (site_id, contact_id, role))
    db().commit()
    return redirect(url_for("contact_edit", contact_id=contact_id))


@app.route("/contacts/<int:contact_id>/roles/remove", methods=["POST"])
def contact_role_remove(contact_id):
    if not current_contact()["is_admin"]:
        abort(403)  # removing a role is administrator-only, like clearing fields
    db().execute("DELETE FROM memberships WHERE contact_id=? AND site_id=? AND site_role=?",
                 (contact_id, request.form.get("site_id", type=int), request.form.get("site_role", "")))
    db().commit()
    return redirect(url_for("contact_edit", contact_id=contact_id))


@app.route("/sites/<int:site_id>/contacts/<int:contact_id>/detach", methods=["POST"])
def site_contact_detach(site_id, contact_id):
    """Removes a person from this site only. The person stays on the other sites, and their assignments on this
    site's tasks are removed. Allowed for the supervisor of this site and the administrator."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    db().execute("SELECT 1 FROM contacts WHERE id=?", (contact_id,)).fetchone() or abort(404)
    d = db()
    d.execute("DELETE FROM task_assignments WHERE contact_id=? AND task_id IN (SELECT id FROM tasks WHERE site_id=?)",
              (contact_id, site_id))
    d.execute("DELETE FROM memberships WHERE contact_id=? AND site_id=?", (contact_id, site_id))
    d.commit()
    return redirect(url_for("site_contacts", site_id=site_id))


@app.route("/contacts/<int:contact_id>/delete", methods=["POST"])
def contact_delete(contact_id):
    me = current_contact()
    if not me["is_admin"]:
        abort(403)  # deletion is administrator-only
    if contact_id == me["id"]:
        abort(400)  # the administrator cannot delete their own account
    c = db().execute("SELECT is_admin FROM contacts WHERE id=?", (contact_id,)).fetchone() or abort(404)
    if c["is_admin"]:
        abort(400)
    db().execute("DELETE FROM task_assignments WHERE contact_id=?", (contact_id,))
    db().execute("DELETE FROM memberships WHERE contact_id=?", (contact_id,))
    db().execute("DELETE FROM contacts WHERE id=?", (contact_id,))
    db().commit()
    return redirect(url_for("sites"))


@app.route("/contacts/import", methods=["GET"])
def contacts_import():
    # people are always filed under a site chosen on purpose: the site's own link, or a choice here,
    # never the site visited last
    all_sites, chosen = _admin_site_pick(allow_all=False, follow_last=False)
    return page("ייבוא אנשי קשר", """
<form method="post" action="{{ url_for('contacts_import_preview') }}" enctype="multipart/form-data">
<p><label>אתר: <select name="site_id" required>
<option value="" disabled {% if not chosen %}selected{% endif %}>בחר אתר</option>{% for s in sites %}<option value="{{ s['id'] }}" {% if s['id'] == chosen %}selected{% endif %}>{{ s['name'] }}</option>{% endfor %}</select></label></p>
<p><input type="file" name="file" accept=".xlsx" required></p>
<p><label><input type="checkbox" name="replace" value="1"> זו הרשימה המלאה של האתר: להסיר מהאתר את מי שלא מופיע בקובץ</label><br>
<span class="note">בשלב הבדיקה תראה מי יוסר, ותוכל לבטל לכל אחד. מי שמוסר נשאר במערכת ובאתרים האחרים שלו; רק לא יופיע ברשימות של האתר הזה.</span></p>
<button>בדיקה לפני ייבוא</button></form>
<p class="note">התפקיד במערכת נלקח מעמודת "תפקיד" (או "סוג") בכל שורה: יזם, נציגות, בעלי דירות, יועצים, מפקח, קבלן. בשלב הבדיקה תראה מה ייובא ומה דורש תיקון, ורק אחרי אישור הייבוא יתבצע.</p>""",
                url_for=url_for, sites=all_sites, chosen=chosen)


def _site_members_not_in(site_id, emails):
    """Members of the site whose email is not in the list: who a full list for the site would remove.
    Administrators, guests and the person importing are left out; each comes with their open tasks here."""
    me = current_contact()
    rows = db().execute(
        """SELECT c.id, c.first_name, c.last_name, c.org, c.email, GROUP_CONCAT(DISTINCT m.site_role) AS roles,
                  (SELECT COUNT(*) FROM task_assignments a JOIN tasks t ON t.id = a.task_id
                   WHERE a.contact_id = c.id AND t.site_id = m.site_id
                     AND t.status NOT IN ('בוצע', 'בוטלה', 'לידיעה')) AS open_tasks
           FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0 AND COALESCE(c.is_admin, 0)=0 AND c.id != ?
           GROUP BY c.id ORDER BY c.first_name, c.last_name""", (site_id, me["id"] if me else 0)).fetchall()
    return [r for r in rows if (r["email"] or "").strip().lower() not in emails]


def _leaving(site_id, rows):
    """Who a full list for the site would remove: not in the file by email nor by name."""
    named = {import_match(site_id, r)[1]["id"] for r in rows if import_match(site_id, r)[0] == "name"}
    out = []
    for p in _site_members_not_in(site_id, {(r.get("email") or "").strip().lower() for r in rows}):
        if p["id"] in named:
            continue
        p = dict(p)
        p["no_email"] = (p["email"] or "").endswith("@contact.invalid")
        out.append(p)
    return out


def _import_rows_file(token):
    return os.path.join(_import_dir(), token + ".json")


@app.route("/contacts/import/preview", methods=["POST"])
def contacts_import_preview():
    f = request.files.get("file")
    site_id = request.form.get("site_id", type=int)
    if site_id and not is_task_manager(current_contact(), site_id):
        abort(403)
    if not f or not site_id:
        flash("יש לבחור אתר וקובץ")
        return redirect(url_for("contacts_import"))
    os.makedirs(_import_dir(), exist_ok=True)
    token = uuid.uuid4().hex
    tmp_xlsx = os.path.join(_import_dir(), token + ".xlsx")
    f.save(tmp_xlsx)
    try:
        rows = _contact_rows(tmp_xlsx)
    except ValueError as exc:
        os.remove(tmp_xlsx)
        flash(str(exc))
        return redirect(url_for("contacts_import"))
    os.remove(tmp_xlsx)
    with open(_import_rows_file(token), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False)
    site = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
    replace = request.form.get("replace") == "1"
    leaving = _leaving(site_id, rows) if replace else []
    for r in rows:
        kind, c = import_match(site_id, r)
        r["match"] = {"new": "חדש", "email": "עדכון: " + _name_key(c["first_name"], c["last_name"]) if c else "",
                      "name": "מקבל דוא\"ל: " + _name_key(c["first_name"], c["last_name"]) + " (נוסף קודם בלי דוא\"ל)" if c else ""}[kind] \
            if r.get("email") else ""
    return page("בדיקה לפני ייבוא", """
<p class="flash">הייבוא יחול על האתר: <b>{{ site_name }}</b> בלבד.</p>
<p>שורות בקובץ: {{ rows|length }}. סמן או בטל את הסימון "ייובא" לכל שורה, ערוך כל שדה לפי הצורך, ואז לחץ על אישור.</p>
<form method="post" action="{{ url_for('contacts_import_confirm') }}">
<input type="hidden" name="token" value="{{ token }}"><input type="hidden" name="site_id" value="{{ site_id }}">
{% if replace %}<h2>יוסרו מהאתר {{ site_name }} ({{ leaving|length }})</h2>
<p class="note">אנשים שרשומים היום באתר ואינם בקובץ. הם יוסרו מרשימות האתר הזה בלבד; הם נשארים במערכת ובאתרים האחרים. בטל את הסימון למי שצריך להישאר.</p>
{% if leaving %}<table><tr><th>הסרה</th><th>שם</th><th>ארגון</th><th>תפקיד באתר</th><th>משימות פתוחות באתר</th></tr>
{% for p in leaving %}<tr><td><input type="checkbox" name="remove" value="{{ p['id'] }}" {% if not p['no_email'] %}checked{% endif %} aria-label="הסרת {{ p['first_name'] }}"></td><td>{{ p['first_name'] }} {{ p['last_name'] or '' }}{% if p['no_email'] %} <span class="note">(נוסף מפרוטוקול בלי דוא"ל, לא מסומן להסרה)</span>{% endif %}</td><td>{{ p['org'] or '' }}</td><td>{{ p['roles'] }}</td><td>{% if p['open_tasks'] %}<b style="color:#A61B1B">{{ p['open_tasks'] }}</b> (השיוך למשימות נשמר){% else %}0{% endif %}</td></tr>{% endfor %}</table>
{% else %}<p>כל הרשומים באתר מופיעים בקובץ.</p>{% endif %}
<h2>שורות הקובץ</h2>{% endif %}
<table><tr><th>ייובא</th><th>שורה</th><th>דוא"ל</th><th>שם פרטי</th><th>שם משפחה</th><th>תפקיד</th>
<th>ארגון</th><th>טלפון</th><th>נייד</th><th>כתובת</th><th>מה יקרה</th><th>הערות</th></tr>
{% for r in rows %}{% set i = loop.index0 %}
<tr style="{% if r['notes'] %}background:#fff4d6{% endif %}">
<td><input type="checkbox" name="include_{{ i }}" {% if r['email'] and not r['notes'] or (r['email'] and r['notes'] and 'מופיע גם' in r['notes'][0]) %}checked{% endif %}></td>
<td>{{ r['line'] }}</td>
<td><input name="email_{{ i }}" value="{{ r['email'] }}" dir="ltr"></td>
<td><input name="first_{{ i }}" value="{{ r['first'] }}"></td>
<td><input name="last_{{ i }}" value="{{ r['last'] }}"></td>
<td><input name="role_{{ i }}" value="{{ r['role'] }}"></td>
<td><input name="org_{{ i }}" value="{{ r['org'] }}"></td>
<td><input name="phone_{{ i }}" value="{{ r['phone'] }}" dir="ltr"></td>
<td><input name="mobile_{{ i }}" value="{{ r['mobile'] }}" dir="ltr"></td>
<td><input name="address_{{ i }}" value="{{ r['address'] }}"></td>
<td>{{ r['match'] }}</td>
<td>{{ r['notes']|join(' | ') }}</td></tr>{% endfor %}
</table>
<p><button>אישור וייבוא</button> <a href="{{ url_for('contacts_import') }}">ביטול</a></p></form>""",
                url_for=url_for, rows=rows, token=token, site_id=site_id,
                site_name=site["name"] if site else "", replace=replace, leaving=leaving)


@app.route("/contacts/import/confirm", methods=["POST"])
def contacts_import_confirm():
    token = request.form.get("token", "")
    site_id = request.form.get("site_id", type=int)
    if site_id and not is_task_manager(current_contact(), site_id):
        abort(403)
    if not _valid_token(token) or not site_id:
        flash("הבדיקה פגה, העלה את הקובץ שוב")
        return redirect(url_for("contacts_import"))
    path = _import_rows_file(token)
    if not os.path.exists(path):
        flash("הקובץ לא נמצא, העלה אותו שוב")
        return redirect(url_for("contacts_import"))
    with open(path, encoding="utf-8") as fh:
        rows = json.load(fh)
    os.remove(path)
    chosen = []
    for i, row in enumerate(rows):
        if request.form.get(f"include_{i}") != "on":
            continue
        edited = dict(row)
        for field in CONTACT_FIELDS:
            value = request.form.get(f"{field}_{i}")
            if value is not None:
                edited[field] = value
        chosen.append(edited)
    blocked = 0
    me = current_contact()
    if not me["is_admin"]:
        # a person who belongs to another site is not added here by a supervisor: the row is skipped
        allowed = []
        for row in chosen:
            email = (row.get("email") or "").strip().lower()
            found = db().execute("SELECT id FROM contacts WHERE email=?", (email,)).fetchone()
            if found and not can_add_role(me, found["id"], site_id):
                blocked += 1
            else:
                allowed.append(row)
        chosen = allowed
    added, skipped = import_rows(chosen, site_id=site_id)
    skipped += blocked
    removed = 0
    for cid in {int(x) for x in request.form.getlist("remove") if x.isdigit()}:
        row = db().execute("SELECT is_admin FROM contacts WHERE id=?", (cid,)).fetchone()
        if row is None or row["is_admin"] or cid == me["id"]:
            continue
        removed += db().execute("DELETE FROM memberships WHERE site_id=? AND contact_id=?", (site_id, cid)).rowcount > 0
    fold_name_duplicates(site_id)
    db().commit()
    rematch_site(site_id)
    flash(f"יובאו {added} שורות (איחוד לפי דוא\"ל). שורות שדולגו: {skipped}"
          + (f". הוסרו מהאתר: {removed}" if removed else ""))
    return redirect(url_for("site_view", site_id=site_id))


def _linked_people(site_id):
    """task_id -> [(contact_id, name)] for the site, for linking names to their cards."""
    out = {}
    for r in db().execute(
            """SELECT a.task_id, c.id, c.first_name, c.last_name FROM task_assignments a
               JOIN tasks t ON t.id = a.task_id JOIN contacts c ON c.id = a.contact_id
               WHERE t.site_id=? ORDER BY a.is_responsible DESC, c.first_name""", (site_id,)).fetchall():
        name = f"{r[2] or ''} {r[3] or ''}".strip()
        people = out.setdefault(r[0], [])
        # two contact cards of the same person (one not merged yet) show the name once
        if not any(p["name"] == name for p in people):
            people.append({"id": r[1], "name": name})
    return out


STATUS_CLASS = {
    "פתוחה": "s-open", "בטיפול": "s-prog", "ממתינה לאישור": "s-appr", "ממתין למפרט": "s-spec",
    "לבדיקה חוזרת": "s-recheck", "ממתינה לבדיקה": "s-review", "מעוכבת": "s-hold",
    "לידיעה": "s-info", "החלטה": "s-decision", "בוצע": "s-done", "בוטלה": "s-cancel", DEFERRED_STATUS: "s-hold",
}
SITE_IMAGES = {"הלל הזקן 14": "site-hilel14.jpg"}  # rendering shown in the site header


def site_live_data(site_id):
    """Figures shown on the site home page; also polled by the page so it stays current."""
    kp = dict(site_kpis(site_id))
    today = dt.date.today().isoformat()
    open_names = task_status_names("open")
    marks = ",".join("?" * len(open_names))
    kp["late"] = db().execute(
        f"SELECT COUNT(*) FROM tasks WHERE site_id=? AND target_date IS NOT NULL AND target_date < ? AND status IN ({marks})",
        (site_id, today, *open_names)).fetchone()[0]
    latest = db().execute(
        "SELECT * FROM meetings WHERE site_id=? AND status='published' ORDER BY meeting_date DESC, published_at DESC, id DESC LIMIT 1",
        (site_id,)).fetchone()
    return kp, latest


@app.route("/sites/<int:site_id>/live")
def site_live(site_id):
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    kp, latest = site_live_data(site_id)
    return jsonify({
        "kpis": {k: kp[k] for k in ("open", "awaiting_approval", "aged_over_30", "closed", "late")},
        "latest_meeting_id": latest["id"] if latest else 0,
        "time": dt.datetime.now().strftime("%H:%M:%S"),
    })


def _dmy(iso):
    try:
        return dt.date.fromisoformat(iso).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return iso or ""


def construction_months_strip(land_iso, total):
    """One cell per construction month: 'done', 'cur' (this month) or 'future'. Empty if not computable."""
    try:
        land = dt.date.fromisoformat(land_iso)
        total = int(total or 0)
    except (TypeError, ValueError):
        return []
    if total <= 0:
        return []
    today = dt.date.today()
    idx = (today.year * 12 + today.month - 1) - (land.year * 12 + land.month - 1)
    out = []
    for i in range(total):
        out.append("done" if i < idx else "cur" if i == idx else "future")
    return out


def construction_schedule(land_iso, total):
    """Last construction month (from the land date and the contract's month count) and the
    construction month we are in today, counting the land month as month 1."""
    try:
        land = dt.date.fromisoformat(land_iso)
        total = int(total or 0)
    except (TypeError, ValueError):
        return None, "לא נקבע"
    if total <= 0:
        return None, "לא נקבע"
    start = land.year * 12 + (land.month - 1)
    end_idx = start + total - 1
    end_txt = f"{end_idx % 12 + 1:02d}.{end_idx // 12}"
    today = dt.date.today()
    idx = today.year * 12 + (today.month - 1) - start
    if idx < 0:
        current = f"טרם החל (עלייה לקרקע ב-{_dmy(land_iso)})"
    elif idx >= total:
        current = f"הסתיימו {total} חודשי הביצוע לפי החוזה"
    else:
        current = f"{idx + 1} מתוך {total}"
    return end_txt, current


CONTINUITY_STOP = {"של", "את", "על", "עם", "ו", "ה", "ב", "ל", "מ", "כי", "או", "לא", "יש", "אל", "זה", "כל", "גם", "עד"}
CONTINUITY_THRESHOLD = 0.4  # word overlap (Jaccard) used for ranking only; a person approves every group
# recurring standing items, each about a different apartment: never merged
CONTINUITY_EXCLUDED_TOPICS = {"שינוי דיירים", "שינויי דיירים"}


_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff\u00ad]")


def clean_topic(topic):
    """A topic as read from a protocol, without what makes two equal-looking names count apart: direction marks
    and other invisible characters, non-breaking or repeated spaces, Hebrew quote variants, and a trailing
    ':', '.' or '-'."""
    t = _INVISIBLE.sub("", topic or "").replace("\u00a0", " ")
    t = t.replace("״", '"').replace("׳", "'")
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"\s*[:.\-–]+$", "", t).strip()


app.add_template_filter(clean_topic, "ctopic")


def _topic_label(t):
    """Topic name as shown in the report: spelling variants of the same topic share one name."""
    topic = clean_topic(t["topic"])
    if topic in CONTINUITY_EXCLUDED_TOPICS:
        return "שינוי דיירים"
    return topic or "ללא נושא"


AGED_DAYS = 30  # one threshold for every "old open task" figure on the site pages


def _age_days(t):
    try:
        return (dt.date.today() - dt.date.fromisoformat((t["created_at"] or "")[:10])).days
    except ValueError:
        return 0


def _words(text):
    return {w for w in re.findall(r"[0-9A-Za-z֐-׿]+", (text or "").lower())
            if len(w) > 1 and w not in CONTINUITY_STOP}


_CONTINUITY_CACHE = {}


def continuity_analysis(site_id, key_mode="topic_resp", threshold=CONTINUITY_THRESHOLD):
    """Cached wrapper. The pairwise comparison is the expensive part, so it runs again only when something
    it depends on changes: an open task's text, topic, status or people, the occurrence records, or the day."""
    today = dt.date.today().isoformat()
    rows = db().execute("SELECT id, text, topic, status, assignee_text, target_date, created_at FROM tasks "
                        "WHERE site_id=? ORDER BY id", (site_id,)).fetchall()
    links = db().execute("SELECT a.task_id, a.contact_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id "
                         "WHERE t.site_id=? ORDER BY a.task_id, a.contact_id", (site_id,)).fetchall()
    occ = db().execute("SELECT COUNT(*), MAX(id) FROM task_occurrences").fetchone()
    sig = (site_id, key_mode, threshold, today, tuple(tuple(r) for r in rows), tuple(tuple(r) for r in links),
           tuple(occ), tuple(task_status_names("open")))
    if sig in _CONTINUITY_CACHE:
        return _CONTINUITY_CACHE[sig]
    result = _continuity_analysis_uncached(site_id, key_mode, threshold)
    if len(_CONTINUITY_CACHE) > 20:
        _CONTINUITY_CACHE.clear()
    _CONTINUITY_CACHE[sig] = result
    return result


def _continuity_analysis_uncached(site_id, key_mode="topic_resp", threshold=CONTINUITY_THRESHOLD):
    """Read-only analysis of open tasks that continue one another: same topic and same responsible
    people, ranked by word overlap. Returns the counts before and after merging each group into one task."""
    today = dt.date.today().isoformat()
    open_names = task_status_names("open")
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()
    open_t = [t for t in tasks if t["status"] in open_names]
    links = {}
    for tid, cid in [(r[0], r[1]) for r in db().execute(
            "SELECT a.task_id, a.contact_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id WHERE t.site_id=?",
            (site_id,)).fetchall()]:
        links.setdefault(tid, set()).add(cid)
    occ = {tid: n for tid, n in [(r[0], r[1]) for r in db().execute(
        "SELECT o.task_id, COUNT(*) FROM task_occurrences o JOIN tasks t ON t.id = o.task_id "
        "WHERE t.site_id=? GROUP BY o.task_id", (site_id,)).fetchall()]}

    def responsible(t):
        ids = links.get(t["id"])
        return ("c", frozenset(ids)) if ids else ("t", " ".join(sorted(_words(t["assignee_text"]))))

    def reasons(t):
        out = []
        if t["target_date"] and t["target_date"] < today:
            out.append("באיחור")
        if _age_days(t) > AGED_DAYS:
            out.append(f"מעל {AGED_DAYS} יום")
        if occ.get(t["id"], 0) >= 3:
            out.append(f"חזרה ב-{occ.get(t['id'], 0)} פרוטוקולים")
        return out

    def group_key(t):
        if key_mode == "resp":
            return responsible(t)
        if key_mode == "topic":
            return t["topic"] or ""
        return (t["topic"] or "", responsible(t))

    keyed = {}
    for t in open_t:
        # tasks without a topic are never merged by topic: they stay single and are checked by hand
        topic = (t["topic"] or "").strip()
        if topic in CONTINUITY_EXCLUDED_TOPICS:
            continue
        if key_mode != "resp" and not topic:
            continue
        keyed.setdefault(group_key(t), []).append(t)
    parent = {t["id"]: t["id"] for t in open_t}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    pair_scores = {}
    for members in keyed.values():
        for i, a in enumerate(members):
            wa = _words(a["text"])
            for b in members[i + 1:]:
                wb = _words(b["text"])
                union = wa | wb
                sim = len(wa & wb) / len(union) if union else 0.0
                if sim >= threshold:
                    pair_scores[frozenset((a["id"], b["id"]))] = sim
                    parent[find(a["id"])] = find(b["id"])
    # Near-identical text is the same item even when its responsible people were typed differently
    # (one copy linked to a contact, another copy with a typed name, or none). Topic is not compared here.
    NEAR_SAME = 0.8
    for i, a in enumerate(open_t):
        if (a["topic"] or "").strip() in CONTINUITY_EXCLUDED_TOPICS:
            continue
        wa = _words(a["text"])
        for b in open_t[i + 1:]:
            if (b["topic"] or "").strip() in CONTINUITY_EXCLUDED_TOPICS:
                continue
            key = frozenset((a["id"], b["id"]))
            if key in pair_scores:
                continue
            wb = _words(b["text"])
            union = wa | wb
            sim = len(wa & wb) / len(union) if union else 0.0
            if sim >= NEAR_SAME:
                pair_scores[key] = sim
                parent[find(a["id"])] = find(b["id"])
    clusters = {}
    for t in open_t:
        clusters.setdefault(find(t["id"]), []).append(t)
    groups = [sorted(c, key=lambda t: ((t["created_at"] or ""), t["id"])) for c in clusters.values() if len(c) > 1]
    singles = [c[0] for c in clusters.values() if len(c) == 1]

    n_open = len(open_t)
    removed = sum(len(g) - 1 for g in groups)
    crit_before = sum(1 for t in open_t if reasons(t))
    crit_groups = [g for g in groups if any(reasons(t) for t in g)]
    crit_after = sum(1 for t in singles if reasons(t)) + len(crit_groups)

    def strict(t):
        return bool(t["target_date"] and t["target_date"] < today and (occ.get(t["id"], 0) >= 3 or _age_days(t) > AGED_DAYS))

    crit_strict_after = sum(1 for t in singles if strict(t)) + sum(1 for g in groups if any(strict(t) for t in g))

    topic_before = Counter(_topic_label(t) for t in open_t)
    # After merging, each group counts once, under its first task's topic; every other topic keeps only
    # its own tasks. Counting per topic this way never shows fewer than zero left.
    topic_after = Counter(_topic_label(t) for t in singles)
    for g in groups:
        topic_after[_topic_label(g[0])] += 1
    topic_removed = Counter({n: c - topic_after.get(n, 0) for n, c in topic_before.items()})
    topic_rows = [{"name": n, "before": c, "after": c - topic_removed.get(n, 0), "removed": topic_removed.get(n, 0)}
                  for n, c in topic_before.most_common()]

    crit_rows = []
    for unit in [[t] for t in singles if reasons(t)] + crit_groups:
        head = unit[0]
        rs = []
        for t in unit:
            for r in reasons(t):
                if r not in rs:
                    rs.append(r)
        crit_rows.append({"no": head["public_no"], "topic": head["topic"] or "", "text": head["text"],
                          "status": head["status"], "target": head["target_text"] or "",
                          "members": len(unit), "reasons": " · ".join(rs),
                          "sort": (0 if "באיחור" in rs else 1, -_age_days(head))})
    crit_rows.sort(key=lambda r: r["sort"])

    group_rows = []
    for g in sorted(groups, key=lambda g: -len(g)):
        members = []
        for t in g:
            best = max((pair_scores.get(frozenset((t["id"], o["id"])), 0) for o in g if o["id"] != t["id"]), default=0)
            members.append({"no": t["public_no"], "text": t["text"], "status": t["status"],
                            "target": t["target_text"] or "", "created": (t["created_at"] or "")[:10],
                            "occ": occ.get(t["id"], 0), "sim": round(best * 100)})
        group_rows.append({"topic": g[0]["topic"] or "", "who": g[0]["assignee_text"] or "", "members": members})

    return {"n_open": n_open, "removed": removed, "units_after": n_open - removed,
            "pct": round(100 * removed / n_open) if n_open else 0,
            "crit_before": crit_before, "crit_after": crit_after, "crit_strict_after": crit_strict_after,
            "topic_rows": topic_rows, "crit_rows": crit_rows, "group_rows": group_rows}


@app.route("/sites/<int:site_id>/continuity")
def continuity_view(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    mode = request.args.get("mode", "topic_resp")
    if mode not in ("topic_resp", "resp", "topic"):
        mode = "topic_resp"
    try:
        thr = min(0.9, max(0.05, float(request.args.get("thr", CONTINUITY_THRESHOLD))))
    except ValueError:
        thr = CONTINUITY_THRESHOLD
    a = continuity_analysis(site_id, mode, thr)
    return page("דוח המשכיות משימות - " + s["name"], """
<p class="subnav"><a href="{{ url_for('continuity_tune', site_id=s['id']) }}">השוואת הגדרות</a></p>
<p class="note">הדוח לקריאה בלבד ולא משנה משימות. כל קבוצה דורשת אישור לפני איחוד. דמיון הטקסט משמש לדירוג בלבד,
ומשימות נבדקות רק כשהנושא והאחראים זהים.</p>
<h3>סיכום מספרי</h3>
<table class="cards"><tr><th>מדד</th><th>לפני</th><th>אחרי איחוד</th><th>שינוי</th></tr>
<tr><td data-label="מדד">משימות פתוחות</td><td data-label="לפני">{{ a.n_open }}</td><td data-label="אחרי">{{ a.units_after }}</td><td data-label="שינוי">{{ a.removed }} ({{ a.pct }}%)</td></tr>
<tr><td data-label="מדד">משימות קריטיות</td><td data-label="לפני">{{ a.crit_before }}</td><td data-label="אחרי">{{ a.crit_after }}</td><td data-label="שינוי">{{ a.crit_before - a.crit_after }}</td></tr>
<tr><td data-label="מדד">קריטיות מחמירות (באיחור וגם חוזרת או מעל 30 יום), אחרי איחוד</td><td data-label="לפני">-</td><td data-label="אחרי">{{ a.crit_strict_after }}</td><td data-label="שינוי">-</td></tr>
</table>
<p class="note">קבוצות המשכיות שנמצאו: {{ a.group_rows|length }}</p>
<h3>השפעה לפי נושא</h3>
<table class="cards"><tr><th>נושא</th><th>פתוחות לפני</th><th>אחרי</th><th>הפחתה</th></tr>
{% for r in a.topic_rows %}<tr><td data-label="נושא">{{ r.name }}</td><td data-label="לפני">{{ r.before }}</td><td data-label="אחרי">{{ r.after }}</td><td data-label="הפחתה">{{ r.removed }}</td></tr>{% endfor %}</table>
<h3>משימות קריטיות אחרי איחוד</h3>
<table class="cards"><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th>יעד</th><th>סטטוס</th><th>למה קריטית</th><th>במקור</th></tr>
{% for r in a.crit_rows %}<tr><td data-label="פתיחה">{{ r.no|pubno }}</td><td data-label="נושא">{{ r.topic }}</td><td data-label="משימה" style="width:100%">{{ r.text }}</td><td data-label="יעד">{{ r.target }}</td><td data-label="סטטוס">{{ r.status }}</td><td data-label="למה">{{ r.reasons }}</td><td data-label="במקור">{{ r.members }}</td></tr>
{% else %}<tr><td colspan="7">אין משימות קריטיות</td></tr>{% endfor %}</table>
<h3>קבוצות לבדיקה</h3>
{% for g in a.group_rows %}<h4>{{ g.topic }} · {{ g.who }} ({{ g.members|length }} משימות)</h4>
<table class="cards"><tr><th>פתיחה</th><th>משימה</th><th>סטטוס</th><th>יעד</th><th>נוצרה</th><th>הופעות</th><th>דמיון</th></tr>
{% for m in g.members %}<tr><td data-label="פתיחה">{{ m.no|pubno }}</td><td data-label="משימה" style="width:100%">{{ m.text }}</td><td data-label="סטטוס">{{ m.status }}</td><td data-label="יעד">{{ m.target }}</td><td data-label="נוצרה">{{ m.created }}</td><td data-label="הופעות">{{ m.occ }}</td><td data-label="דמיון">{{ m.sim }}%</td></tr>
{% endfor %}</table>
{% else %}<p class="note">לא נמצאו קבוצות המשכיות.</p>{% endfor %}
""", s=s, a=a)


CONTINUITY_VARIANTS = [
    ("נושא + אחראי, סף 40%", "topic_resp", 0.40),
    ("נושא + אחראי, סף 25%", "topic_resp", 0.25),
    ("נושא + אחראי, סף 15%", "topic_resp", 0.15),
    ("אחראי בלבד (בלי נושא), סף 40%", "resp", 0.40),
    ("אחראי בלבד (בלי נושא), סף 25%", "resp", 0.25),
    ("נושא בלבד, סף 25%", "topic", 0.25),
]


def _csv_download(filename, header, rows):
    """CSV for download; UTF-8 with BOM so Hebrew opens correctly in Excel."""
    import csv
    import io
    from flask import Response
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(header)
    for r in rows:
        writer.writerow(["" if v is None else v for v in r])
    data = buf.getvalue().encode("utf-8-sig")
    return Response(data, mimetype="text/csv", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@app.route("/admin/export/tasks.csv")
def export_tasks_csv():
    """All tasks of all sites, one row each. Contact names and phone numbers are not included;
    task text is, because it is needed to compare tasks."""
    rows = db().execute("""
        SELECT s.name, t.id, t.public_no, t.topic, t.text, t.status, t.target_date, t.target_text,
               t.created_at, t.published_at,
               (SELECT COUNT(*) FROM task_assignments a WHERE a.task_id = t.id),
               COUNT(o.meeting_id), MIN(m.meeting_date), MAX(m.meeting_date)
        FROM tasks t
        JOIN sites s ON s.id = t.site_id
        LEFT JOIN task_occurrences o ON o.task_id = t.id
        LEFT JOIN meetings m ON m.id = o.meeting_id
        GROUP BY t.id
        ORDER BY s.name, t.public_no""").fetchall()
    header = ["site", "task_id", "public_no", "topic", "text", "status", "target_date", "target_text",
              "created_at", "published_at", "responsible_count", "occurrences", "first_meeting", "last_meeting"]
    return _csv_download("tasks.csv", header, rows)


@app.route("/admin/export/meetings.csv")
def export_meetings_csv():
    rows = db().execute("""
        SELECT s.name, m.id, m.meeting_date, m.status, m.month_current, m.month_total,
               (SELECT COUNT(*) FROM task_occurrences o WHERE o.meeting_id = m.id)
        FROM meetings m
        JOIN sites s ON s.id = m.site_id
        ORDER BY s.name, m.meeting_date""").fetchall()
    header = ["site", "meeting_id", "meeting_date", "status", "month_current", "month_total", "tasks_in_meeting"]
    return _csv_download("meetings.csv", header, rows)


@app.route("/sites/<int:site_id>/continuity/tune")
def continuity_tune(site_id):
    """Runs several matching rules side by side. It does not judge which groups are correct:
    each row links to the report so the groups can be checked by hand."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = []
    for name, mode, thr in CONTINUITY_VARIANTS:
        a = continuity_analysis(site_id, mode, thr)
        rows.append({"name": name, "groups": len(a["group_rows"]), "largest": max((len(g["members"]) for g in a["group_rows"]), default=0),
                     "removed": a["removed"], "after": a["units_after"], "pct": a["pct"],
                     "crit_loose": a["crit_after"], "crit_strict": a["crit_strict_after"],
                     "link": url_for("continuity_view", site_id=site_id, mode=mode, thr=thr)})
    return page("השוואת הגדרות המשכיות - " + s["name"], """
<p><a href="{{ url_for('continuity_view', site_id=s['id']) }}">חזרה לדוח</a></p>
<p><a href="{{ url_for('export_tasks_csv') }}">ייצוא כל המשימות (CSV)</a> · <a href="{{ url_for('export_meetings_csv') }}">ייצוא כל הפרוטוקולים (CSV)</a></p>
<p class="note">הכלי מחשב כמה משימות ייחסכו בכל הגדרה ומציג את הקבוצה הגדולה ביותר. הוא לא שופט נכונות:
פתח קבוצות בכל שורה ובדוק בעיניים. קבוצה גדולה מאוד בהגדרה רופפת היא סימן לאיחוד יתר.</p>
<table class="cards"><tr><th>הגדרה</th><th>קבוצות</th><th>הגדולה</th><th>יאוחדו</th><th>אחרי</th><th>הפחתה</th><th>קריטיות (רופפת)</th><th>קריטיות (מחמירה)</th><th>בדיקה</th></tr>
{% for r in rows %}<tr><td data-label="הגדרה">{{ r.name }}</td><td data-label="קבוצות">{{ r.groups }}</td><td data-label="הגדולה">{{ r.largest }}</td><td data-label="יאוחדו">{{ r.removed }}</td><td data-label="אחרי">{{ r.after }}</td><td data-label="הפחתה">{{ r.pct }}%</td><td data-label="רופפת">{{ r.crit_loose }}</td><td data-label="מחמירה">{{ r.crit_strict }}</td><td data-label="בדיקה"><a href="{{ r.link }}">פתח קבוצות</a></td></tr>{% endfor %}</table>
""", s=s, rows=rows)


SITE_PAGE_SIZE = 25


def paginate(items, param="page", per=SITE_PAGE_SIZE, anchor=""):
    """One page of a long list. Each list on a screen has its own page parameter, so paging one list keeps
    the others where they were. pager(p) draws the 'previous / page x of y / next' row."""
    items = list(items)
    pages = max(1, -(-len(items) // per))
    page_no = min(max(request.args.get(param, 1, type=int), 1), pages)
    args = {k: v for k, v in request.args.items() if k != param}

    def url(n):
        return url_for(request.endpoint, **(request.view_args or {}), **args, **({param: n} if n > 1 else {})) + (
            "#" + anchor if anchor else "")
    return {"rows": items[(page_no - 1) * per: page_no * per], "page": page_no, "pages": pages,
            "total": len(items), "first": (page_no - 1) * per + 1 if items else 0,
            "last": min(page_no * per, len(items)), "url": url}


def pager(p):
    if p["pages"] <= 1:
        return Markup("")
    return Markup(render_template_string(
        '<nav class="pager" aria-label="עמודים">{% if p.page > 1 %}<a href="{{ p.url(p.page - 1) }}">הקודם</a>'
        '{% else %}<span></span>{% endif %}<span>{{ p.first }}–{{ p.last }} מתוך {{ p.total }} · עמוד {{ p.page }} '
        'מתוך {{ p.pages }}</span>{% if p.page < p.pages %}<a href="{{ p.url(p.page + 1) }}">הבא</a>'
        '{% else %}<span></span>{% endif %}</nav>', p=p))


app.jinja_env.globals["pager"] = pager
def topic_watch(site_id, tasks, open_t, topic_of, sched, late_ids, untreated_ids, returned_ids, topic_cards):
    """The supervisor's topic cards, worst first: per topic, open tasks; late ones with their average days late and
    the latest task; untreated; for information; back for handling; average days to close. Topics with nothing open
    or for information are returned apart (quiet), with their mention counts as before."""
    by_topic = {}
    for t in tasks:
        by_topic.setdefault(topic_of[t["id"]], []).append(t)
    open_ids = {t["id"] for t in open_t}
    cards, quiet = [], []
    for c in topic_cards:
        rows = by_topic.get(c["name"], [])
        opened = [t for t in rows if t["id"] in open_ids]
        late = [t for t in opened if t["id"] in late_ids]
        unt = [t for t in opened if t["id"] in untreated_ids and t["id"] not in late_ids]
        back = sum(1 for t in opened if t["id"] in returned_ids)
        info = sum(1 for t in rows if t["status"] == "לידיעה")
        if not opened and not info:
            quiet.append(c)
            continue
        days = [-sched[t["id"]]["days"] for t in late if sched.get(t["id"], {}).get("days") is not None and sched[t["id"]]["days"] < 0]
        closed_days = []
        for t in rows:
            if t["status"] in CLOSED_STATUSES and t["closed_at"] and t["created_at"]:
                try:
                    closed_days.append((dt.date.fromisoformat(t["closed_at"][:10]) - dt.date.fromisoformat(t["created_at"][:10])).days)
                except ValueError:
                    pass
        worst = ""
        if days:
            wt = max(late, key=lambda t: -(sched[t["id"]]["days"] or 0))
            moves = sched[wt["id"]]["moves"]
            worst = f"{(wt['text'] or '')[:50]}, {-sched[wt['id']]['days']} ימים" + (f", נדחתה {moves} פעמים" if moves >= 2 else "")
        chips = []
        if late:
            chips.append({"tone": "hot", "text": f"{len(late)} באיחור" + (f" · ממוצע {round(sum(days) / len(days))} ימים" if days else "")})
        if unt:
            chips.append({"tone": "warm", "text": f"{len(unt)} לא טופלו"})
        if back:
            chips.append({"tone": "cool", "text": f"{back} חוזרים לטיפול"})
        if info:
            chips.append({"tone": "", "text": f"{info} לידיעה"})
        n = max(len(opened), 1)
        cards.append({**c, "open": len(opened), "chips": chips, "worst": worst,
                      "close_avg": round(sum(closed_days) / len(closed_days)) if len(closed_days) >= 3 else None,
                      "w_late": round(100 * len(late) / n), "w_unt": round(100 * len(unt) / n),
                      "w_rest": round(100 * max(len(opened) - len(late) - len(unt), 0) / n),
                      "_key": (-len(late), -len(unt), -back, -len(opened), -info, -c["mentions"], c["name"])})
    cards.sort(key=lambda c: c["_key"])
    return cards, quiet


BALL_NOONE = "בלי אחראי"
BALL_CARDS_SHOWN = 5  # the parties holding the most shown at once; the rest under "המשך"
BALL_LED = {"late": "באיחור", "unt": "לא טופלה", "back": "חוזרת לטיפול", "ok": "בזמן", "def": "נדחתה"}


def ball_holders(site_id, open_t):
    """task_id -> {"key", "name", "role"} for who must act now: the responsible person (or the first confirmed one),
    grouped by their organisation when they have one, else by name; tasks with a written name only are grouped by
    that name, and tasks with no one under "בלי אחראי"."""
    ids = [t["id"] for t in open_t]
    if not ids:
        return {}
    roles = {r[0]: r[1] for r in db().execute("SELECT contact_id, site_role FROM memberships WHERE site_id=?", (site_id,))}
    who = {}
    for r in db().execute(
            f"""SELECT a.task_id, c.id, c.first_name, c.last_name, c.org, c.role FROM task_assignments a
                JOIN contacts c ON c.id = a.contact_id
                WHERE a.task_id IN ({",".join("?" * len(ids))}) AND (a.confirmed=1 OR a.is_responsible=1)
                ORDER BY a.is_responsible DESC, a.confirmed DESC, a.id""", ids).fetchall():
        if r[0] in who:
            continue
        name = f"{r[2] or ''} {r[3] or ''}".strip()
        org = clean_topic(r[4] or "")
        who[r[0]] = {"key": org or name or BALL_NOONE, "name": name, "role": roles.get(r[1]) or (r[5] or "")}
    for t in open_t:
        if t["id"] not in who:
            written = clean_topic(t["assignee_text"] or "")
            who[t["id"]] = {"key": written or BALL_NOONE, "name": "", "role": ""}
    return who


def ball_days(open_t):
    """task_id -> whole days since the task last changed hands or status (or since it opened)."""
    ids = [t["id"] for t in open_t]
    if not ids:
        return {}
    since = {t["id"]: (t["created_at"] or "")[:10] for t in open_t}
    for tid, at in db().execute(
            f"SELECT task_id, MAX(changed_at) FROM task_status_log WHERE task_id IN ({','.join('?' * len(ids))}) GROUP BY task_id",
            ids).fetchall():
        if at and at[:10] > since.get(tid, ""):
            since[tid] = at[:10]
    today, out = dt.date.today(), {}
    for tid, d in since.items():
        try:
            out[tid] = max((today - dt.date.fromisoformat(d)).days, 0)
        except ValueError:
            pass
    return out


CRITICAL_SEEN = 5  # an open task that appeared in this many protocols is critical
CRITICAL_MERGES = 3  # or one that this many earlier tasks were merged into


def merged_count_and_oldest(task):
    """How many earlier tasks were merged into this one (at any depth), and the oldest opening date among them all."""
    dates = [task["created_at"] or ""]

    def walk(ns):
        n = 0
        for x in ns:
            dates.append(x["task"]["created_at"] or "")
            n += 1 + walk(x["children"])
        return n
    n = walk(merged_branches(task["id"]))
    known = [d[:10] for d in dates if re.match(r"\d{4}-\d{2}-\d{2}", d)]
    return n, (min(known) if known else "")


def ball_critical(site_id, open_t, holders, seen):
    """על מי הכדור, in words: per party (organisation, else person), its critical open tasks, each written out with
    how many protocols it appeared in, how many earlier tasks were merged into it and since when it is open.
    No time limit: the older a task, the more important, so each party's oldest comes first. Parties with none are
    left out; the party holding the oldest comes first, no one last."""
    by = {}
    for t in open_t:
        n_seen = (seen.get(t["id"]) or {}).get("count", 0)
        n_merged, since = merged_count_and_oldest(t)
        if n_seen < CRITICAL_SEEN and n_merged < CRITICAL_MERGES:
            continue
        by.setdefault(holders[t["id"]]["key"], []).append(
            {"t": t, "seen": n_seen, "merged": n_merged, "since": since, "since_txt": _ddmmyy(since)})
    out = []
    for key, rows in by.items():
        rows.sort(key=lambda r: (r["since"] or "9999", -r["seen"], -r["merged"], r["t"]["id"]))
        roles = Counter(holders[r["t"]["id"]]["role"] for r in rows if holders[r["t"]["id"]]["role"])
        out.append({"key": key, "role": roles.most_common(1)[0][0] if roles else "", "rows": rows,
                    "noone": key == BALL_NOONE, "url": url_for("site_view", site_id=site_id, f="all", who=key) + "#open-h"})
    out.sort(key=lambda p: (p["noone"], p["rows"][0]["since"] or "9999", -len(p["rows"]), p["key"]))
    return out


WATCH_CARDS_SHOWN = 5  # the worst topics shown at once; the rest under "המשך"
TOPIC_CARDS_SHOWN = 8  # topic cards on the site page before "all topics"  # open tasks shown at once on the site page
# The cards at the top of the site page: (count key, label, hint, screen, colour)
def raised_cards(site_id, untreated, returned_ids, open_t, n):
    """The manager's cards for what must come back to the table: untreated tasks (with how many topics),
    and tasks set aside for later whose date or stage has come."""
    cards = []
    if untreated:
        topics = {(t["topic"] or "").strip() or "ללא נושא" for t in open_t if t["id"] in untreated}
        cards.append({"n": len(untreated), "label": f"לא טופלו · {len(topics)} נושאים", "tone": "hot",
                      "hint": f"פתוחות שלא הוזכרו ב-{n} הפרוטוקולים האחרונים מאותו סוג. לא נסגרות מעצמן.",
                      "url": url_for("site_view", site_id=site_id, f="untreated", sort="topic") + "#open-h"})
    if returned_ids:
        cards.append({"n": len(returned_ids), "label": "חוזרים לטיפול", "tone": "warm",
                      "hint": "סומנו לטיפול בהמשך, והגיע התאריך או השלב",
                      "url": url_for("site_view", site_id=site_id, f="returned") + "#open-h"})
    return cards


WAITING_CARDS = [
    ("closure", "ממתינות לאישור סגירה", "לא הופיעו בפרוטוקול האחרון", "site_inbox", "hot"),
    ("late", "משימות באיחור", "עבר תאריך היעד, או \"מיידי\"", "site_view", "hot"),
    ("drafts", "פרוטוקולים ממתינים לאישור", "הגיעו ומחכים לטיפול במסך הפרוטוקולים", "protocol_desk", "warm"),
    ("splits", "פרוטוקולים לתיקון", "חלקים לאיחוד ותאריכים לבדיקה", "site_split_repair", "warm"),
]


TENANT_BUILDING = re.compile(r"(?:בניין|בנין|מבנה)\s*['\"׳]?\s*([א-ת](?![א-ת])|\d+|[A-Za-z](?![A-Za-z]))")
TENANT_FLAT = re.compile(r"(?:דירה|דירת|דירות|דיר['׳])\s*(?:מס(?:פר|['׳.])?\s*)?(\d+[א-ת]?)")
TENANT_PENTHOUSE = re.compile(r"פנטהאו[זס]")


def tenant_unit(text):
    """The building and apartment a tenant change is about, as a sub-category: 'בניין ב · דירה 12', 'דירה 4',
    'פנטהאוז', or '' when the text names none (TASK_MERGE_RULES §6)."""
    text = text or ""
    parts = []
    b = TENANT_BUILDING.search(text)
    if b:
        parts.append(f"בניין {b.group(1)}")
    f = TENANT_FLAT.search(text)
    if f:
        parts.append(f"דירה {f.group(1)}")
    elif TENANT_PENTHOUSE.search(text):
        parts.append("פנטהאוז")
    return " · ".join(parts)


app.jinja_env.globals["tenant_unit"] = tenant_unit


@app.route("/sites/<int:site_id>")
def site_view(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    # Execution or design: the switch is kept per site for the person until changed; everything on the page follows it.
    work_kind = task_work_kinds(site_id)
    kkey = f"work_kind:{site_id}"
    if "k" in request.args:
        session[kkey] = request.args["k"] if request.args["k"] in WORK_KINDS else ""
    kind_on = session.get(kkey, "")
    live_t = [t for t in tasks if t["status"] not in CLOSED_STATUSES + INFO_STATUSES]
    kind_n = Counter(work_kind.get(t["id"], "ביצוע") for t in live_t)
    kind_links = [{"label": lbl, "n": n, "on": key == kind_on,
                   "url": url_for("site_view", site_id=site_id, k=key or "all")}
                  for key, lbl, n in (("", "הכל", len(live_t)), ("ביצוע", "ביצוע", kind_n["ביצוע"]),
                                      ("תכנון", "תכנון", kind_n["תכנון"]))] if kind_n["תכנון"] or kind_on else []
    if kind_on:
        tasks = [t for t in tasks if work_kind.get(t["id"], "ביצוע") == kind_on]
    seen = task_appearances(site_id)  # protocols each task appeared in, first and last date
    today = dt.date.today().isoformat()
    sort = request.args.get("sort", "")
    sched = task_schedules(site_id, today)
    sort_keys = {
        "moves": lambda t: (-sched[t["id"]]["moves"], t["public_no"] or ""),
        "late": lambda t: (sched[t["id"]]["days"] if sched[t["id"]]["days"] is not None else 10 ** 6, t["public_no"] or ""),
        "opened": lambda t: (t["created_at"] or "9999", t["public_no"] or ""),
        "number": lambda t: (t["seq"] if t["seq"] is not None else 10 ** 9, t["public_no"] or ""),
        "topic": lambda t: (t["topic"] or "", t["public_no"] or ""),
        "target": lambda t: (t["target_date"] or "9999-99-99", t["public_no"] or ""),
        "status": lambda t: (t["status"] or "", t["public_no"] or ""),
    }
    open_t = [t for t in tasks if t["status"] not in CLOSED_STATUSES + INFO_STATUSES]
    # a sub-item of an open head is shown under the head, not as a row of its own
    open_ids = {t["id"] for t in open_t}
    sub_of = {}
    for t in open_t:
        if t["parent_task_id"] in open_ids:
            sub_of.setdefault(t["parent_task_id"], []).append(t)
    open_t = [t for t in open_t if t["parent_task_id"] not in open_ids]
    # Set aside for later: waits quietly until its date or stage; then it returns and is raised.
    stages_now = reached_stages(site_id)
    returned_ids = {t["id"] for t in open_t if deferred_due(t, today, stages_now)}
    parked_ids = {t["id"] for t in open_t if t["status"] == DEFERRED_STATUS} - returned_ids
    # Untreated: open, chained to its topic, and not mentioned in the last N protocols of its kind. Raised, never closed.
    untreated = {k: v for k, v in untreated_since(site_id, open_t).items() if k not in parked_ids}
    untreated_n = untreated_after(site_id)

    def urgency(t):
        p = priority_of(t, today)
        return 1 if p == 2 and (t["id"] in untreated or t["id"] in returned_ids) else p
    if sort == "added":  # newest first; tasks without a recorded date go last
        open_t.sort(key=lambda t: t["public_no"] or "")
        open_t.sort(key=lambda t: t["published_at"] or t["created_at"] or "", reverse=True)
    elif sort in sort_keys:
        open_t.sort(key=sort_keys[sort])
    else:
        open_t.sort(key=lambda t: (urgency(t), t["public_no"]))
    # one rubric per topic: tasks of the same topic stay together, in their current order. A sort the person
    # chose (number, target, added...) wins: the list then follows that order alone.
    if sort not in sort_keys and sort != "added":
        topic_order = {}
        for t in open_t:
            topic_order.setdefault(clean_topic(t["topic"]), len(topic_order))
        open_t.sort(key=lambda t: topic_order[clean_topic(t["topic"])])
    info_t = sorted([t for t in tasks if t["status"] == "לידיעה"], key=lambda t: t["public_no"])
    done_t = [t for t in tasks if t["status"] == "בוצע"]
    month = db().execute("SELECT month_current, month_total, meeting_date FROM meetings WHERE site_id=? AND status='published' AND month_current IS NOT NULL ORDER BY id DESC LIMIT 1", (site_id,)).fetchone()
    closure_ids = {r[0] for r in db().execute(
        "SELECT p.task_id FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id WHERE t.site_id=?",
        (site_id,)).fetchall()}
    last = {}
    for r in db().execute(
            """SELECT l.task_id, l.changed_by, l.changed_at FROM task_status_log l
               JOIN tasks t ON t.id = l.task_id WHERE t.site_id=? ORDER BY l.id""", (site_id,)).fetchall():
        last[r[0]] = {"changed_by": r[1], "changed_at": r[2]}
    kp, latest = site_live_data(site_id)
    total = kp["open"] + kp["closed"]
    pct = round(100 * kp["closed"] / total) if total else 0
    latest_tasks = db().execute(
        "SELECT DISTINCT t.* FROM task_occurrences o JOIN tasks t ON t.id = o.task_id WHERE o.meeting_id=? ORDER BY t.public_no",
        (latest["id"],)).fetchall() if latest else []
    latest_date = ""
    if latest:
        try:
            latest_date = dt.date.fromisoformat(latest["meeting_date"]).strftime("%d.%m.%Y")
        except (TypeError, ValueError):
            latest_date = latest["meeting_date"] or ""
    # Tasks that were closed (or marked for information) in the last two published protocols.
    last_two = [r[0] for r in db().execute(
        "SELECT id FROM meetings WHERE site_id=? AND status='published' "
        "ORDER BY meeting_date DESC, published_at DESC, id DESC LIMIT 2", (site_id,)).fetchall()]
    closing_tasks = []
    if last_two:
        closing_statuses = list(CLOSED_STATUSES) + ["לידיעה"]
        m_marks = ",".join("?" * len(last_two))
        s_marks = ",".join("?" * len(closing_statuses))
        closing_tasks = db().execute(
            f"SELECT DISTINCT t.* FROM task_occurrences o JOIN tasks t ON t.id = o.task_id "
            f"WHERE o.meeting_id IN ({m_marks}) AND t.status IN ({s_marks}) ORDER BY t.public_no",
            (*last_two, *closing_statuses)).fetchall()
        # Grouped by status, so all the 'בוצע' tasks appear one after another, then the next status.
        closing_tasks = sorted(closing_tasks, key=lambda t: (closing_statuses.index(t["status"]), t["public_no"] or ""))
    counts = Counter(t["status"] for t in tasks)
    top = max(counts.values(), default=1)
    status_rows = [{"name": n, "n": c, "w": round(100 * c / top)} for n, c in counts.most_common()]
    site_image = next((url_for("static", filename=f) for k, f in SITE_IMAGES.items() if k in s["name"]), None)
    open_names = task_status_names("open")
    # Latest-protocol list: active tasks first, other statuses grouped by status, closed tasks last.
    latest_tasks = sorted(latest_tasks, key=lambda t: (
        0 if t["status"] in open_names else 2 if t["status"] in CLOSED_STATUSES else 1,
        t["status"] or "", t["public_no"] or ""))
    open_now = [t for t in tasks if t["status"] in open_names]
    dash_tasks = sorted([t for t in open_now if t["dash_flag"]], key=lambda t: t["public_no"] or "")[:DASHBOARD_PIN_LIMIT]

    def age_days(t):
        try:
            return (dt.date.today() - dt.date.fromisoformat((t["created_at"] or "")[:10])).days
        except ValueError:
            return 0
    aged_list = sorted([t for t in open_now if age_days(t) > AGED_DAYS], key=lambda t: -age_days(t))[:4]
    aged_rows = [{"t": t, "days": age_days(t)} for t in aged_list]
    topic_counts = Counter((t["topic"] or "ללא נושא") for t in open_now).most_common(5)
    top_topics = [name for name, _ in topic_counts[:3]]
    topic_top = max((c for _, c in topic_counts), default=1)
    topic_rows = [{"name": n, "n": c, "w": round(100 * c / topic_top)} for n, c in topic_counts]

    # The page opens with what waits for this person, then one filtered, paged list of open tasks.
    me = current_contact()
    can_manage = is_task_manager(me, site_id)
    mine_ids = {r[0] for r in db().execute(
        "SELECT a.task_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id WHERE t.site_id=? AND a.contact_id=?",
        (site_id, me["id"])).fetchall()} if me else set()
    late_ids = {t["id"] for t in open_t if priority_of(t, today) <= 1} - parked_ids  # overdue, or written "מיידי"
    latest_ids = {t["id"] for t in latest_tasks}
    linked_map = _linked_people(site_id)
    noone_ids = {t["id"] for t in open_t if not linked_map.get(t["id"]) and not (t["assignee_text"] or "").strip()}
    notarget_ids = {t["id"] for t in open_t if not (t["target_text"] or "").strip()}
    filters = [("all", "כל הפתוחות", None), ("late", "באיחור ומיידי", late_ids),
               ("mine", "שלי", mine_ids), ("latest", "מהפרוטוקול האחרון", latest_ids),
               ("untreated", "לא טופלו", set(untreated)), ("returned", "חוזרים לטיפול", returned_ids),
               ("deferred", "לטיפול בהמשך", parked_ids),
               ("noone", "בלי אחראי", noone_ids), ("notarget", "בלי יעד", notarget_ids),
               ("moved", "נדחו פעמיים או יותר", {t["id"] for t in open_t if sched[t["id"]]["moves"] >= 2})]
    # someone who only carries out tasks starts on their own tasks
    default_f = "mine" if (not can_manage and mine_ids & {t["id"] for t in open_t}) else "all"
    f = request.args.get("f", default_f)
    if f not in {k for k, _, _ in filters}:
        f = "all"
    # Topics: spelling variants approved as one topic count together. A mention is one appearance of a
    # task in a published protocol, so a topic that keeps coming back weighs more.
    topic_of = site_topics(site_id, tasks)
    seen_n = dict(db().execute(
        "SELECT o.task_id, COUNT(*) FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
        "WHERE m.site_id=? AND m.status='published' GROUP BY o.task_id", (site_id,)).fetchall())
    mentions, topic_open = Counter(), Counter(topic_of[t["id"]] for t in open_t)
    for t in tasks:
        mentions[topic_of[t["id"]]] += seen_n.get(t["id"], 1)
    topic = (request.args.get("topic") or "").strip()
    topic_cards = [{"name": n, "mentions": c, "open": topic_open.get(n, 0), "on": n == topic,
                    "url": url_for("site_view", site_id=site_id, f=f, topic=n, sort=sort or None) + "#open-h"}
                   for n, c in sorted(mentions.items(), key=lambda x: (-x[1], x[0]))]
    watch_cards, quiet_cards = topic_watch(site_id, tasks, open_t, topic_of, sched, late_ids, set(untreated),
                                           returned_ids, topic_cards)
    # Who holds the ball: per party (organisation, else person), what is open with them and for how long.
    holders, held = ball_holders(site_id, open_t), ball_days(open_t)
    ball_cards = ball_critical(site_id, open_t, holders, seen) if can_manage else []
    who = (request.args.get("who") or "").strip()
    for c in ball_cards:
        c["on"] = c["key"] == who
    keep = dict((k, ids) for k, _, ids in filters)[f]
    shown_t = [t for t in open_t if (keep is None or t["id"] in keep) and (not topic or topic_of[t["id"]] == topic)
               and (not who or holders[t["id"]]["key"] == who)]
    # Tenant changes are never merged; inside the topic they are split by building and apartment.
    unit, unit_links = (request.args.get("unit") or "").strip(), []
    if topic and task_hygiene.is_tenant({"topic": topic, "text": ""}):
        units = Counter(tenant_unit(t["text"]) for t in shown_t)
        unit_links = [{"label": u or "בלי דירה", "n": n, "on": u == unit and bool(unit),
                       "url": url_for("site_view", site_id=site_id, f=f, topic=topic, unit=u or "-", sort=sort or None) + "#open-h"}
                      for u, n in sorted(units.items(), key=lambda x: (x[0] == "", x[0]))]
        for c in unit_links:
            c["on"] = (c["label"] == unit) or (unit == "-" and c["label"] == "בלי דירה")
        if unit:
            shown_t = [t for t in shown_t if tenant_unit(t["text"]) == ("" if unit == "-" else unit)]
    # the counts are of the topic being looked at, so a chip never promises tasks the list will not show
    in_topic = [t for t in open_t if not topic or topic_of[t["id"]] == topic]
    filter_links = [{"key": k, "label": lbl, "on": k == f,
                     "n": len(in_topic) if ids is None else sum(1 for t in in_topic if t["id"] in ids),
                     "url": url_for("site_view", site_id=site_id, f=k, topic=topic or None, sort=sort or None)} for k, lbl, ids in filters]
    per_page = SITE_PAGE_SIZE
    pages = max(1, -(-len(shown_t) // per_page))
    page_no = min(max(request.args.get("page", 1, type=int), 1), pages)
    page_t = shown_t[(page_no - 1) * per_page: page_no * per_page]
    waiting = []
    if can_manage:
        wc = site_waiting_counts(site_id, light=True)
        for key, label, hint, endpoint, tone in WAITING_CARDS:
            n = len(late_ids) if key == "late" else wc.get(key, 0)
            if n and may_open(me, site_id, endpoint):
                waiting.append({"n": n, "label": label, "hint": hint, "tone": tone,
                                "url": url_for(endpoint, site_id=site_id, **({"f": "late"} if key == "late" else {}))})
            if key == "late":
                waiting.extend(raised_cards(site_id, untreated, returned_ids, open_t, untreated_n))
    else:
        mine_open = [t for t in open_t if t["id"] in mine_ids]
        if mine_open:
            waiting.append({"n": len(mine_open), "label": "משימות פתוחות שלי", "hint": "באחריותך או בשיוך שלך",
                            "tone": "warm", "url": url_for("site_view", site_id=site_id, f="mine")})
            mine_late = sum(1 for t in mine_open if t["id"] in late_ids)
            if mine_late:
                waiting.append({"n": mine_late, "label": "שלי באיחור", "hint": "עבר תאריך היעד", "tone": "hot",
                                "url": url_for("site_view", site_id=site_id, f="mine")})
            mine_untreated = sum(1 for t in mine_open if t["id"] in untreated)
            if mine_untreated:
                waiting.append({"n": mine_untreated, "label": "שלי שלא טופלו",
                                "hint": f"לא הוזכרו ב-{untreated_n} הפרוטוקולים האחרונים", "tone": "hot",
                                "url": url_for("site_view", site_id=site_id, f="untreated")})
    # Someone who only carries out tasks (a contractor, a consultant) opens the site on their own tasks:
    # the list comes first, and the picture, topics and general numbers wait below, folded.
    worker_first = not can_manage and f == "mine" and any(t["id"] in mine_ids for t in open_t)
    # A protocol that arrived: those who approve see a mark until it is handled; everyone else learns of it,
    # for information only, once it is approved (for a week).
    approver = can_approve_protocols(me, site_id)
    awaiting = protocols_waiting(site_id) if approver else 0
    invoice_wanted = invoice_due(site_id) if can_manage else None
    week_ago = (dt.datetime.now() - dt.timedelta(days=PUBLISHED_NOTICE_DAYS)).isoformat(timespec="minutes")
    published_notice = [] if approver else [
        _ddmmyy_dot(r["meeting_date"]) for r in db().execute(
            "SELECT meeting_date FROM meetings WHERE site_id=? AND status='published' AND published_at >= ? "
            "ORDER BY meeting_date DESC, id DESC", (site_id, week_ago)).fetchall() if r["meeting_date"]]
    return page(s["name"], """
{% if invoice_wanted %}<a href="{{ url_for('site_payments', site_id=s['id']) }}" style="display:flex;gap:10px;align-items:center;background:#FEF0E6;color:#16202B;border-radius:12px;padding:12px 16px;margin:0 0 12px;text-decoration:none;font-weight:600">יש להעלות את החשבון של {{ invoice_wanted[5:] }}/{{ invoice_wanted[:4] }} <span style="margin-inline-start:auto;font-weight:400;font-size:0.9375rem">להעלאה ←</span></a>{% endif %}
{% if awaiting %}<a class="protmark" href="{{ url_for('protocol_desk', site_id=s['id']) }}" style="display:flex;gap:10px;align-items:center;background:var(--brand);color:#fff;border-radius:12px;padding:12px 16px;margin:0 0 12px;text-decoration:none;font-weight:700;font-size:1.125rem"><span aria-hidden="true">●</span> {{ 'פרוטוקול חדש ממתין לאישור' if awaiting == 1 else awaiting ~ ' פרוטוקולים חדשים ממתינים לאישור' }} <span style="margin-inline-start:auto;font-weight:400;font-size:0.9375rem">לטיפול ←</span></a>{% endif %}
{% for d in published_notice %}<p class="protnote" style="background:#E3F0FF;color:#1B4F8C;border-radius:10px;padding:8px 14px;margin:0 0 8px">לידיעה: פרוטוקול {{ d }} פורסם באתר {{ s['name'] }}.</p>{% endfor %}
{% if kind_links %}<nav class="chips kindsw" aria-label="ביצוע או תכנון">{% for c in kind_links %}<a href="{{ c.url }}"{% if c.on %} class="on" aria-current="true"{% endif %}>{{ c.label }} <b>{{ c.n }}</b></a>{% endfor %}<span class="note">פתוחות לפי סוג העבודה. הבחירה נשמרת לאתר הזה.</span></nav>{% endif %}
<p class="sumlink" style="margin:0 0 12px"><a class="pdfx" href="{{ url_for('topic_summaries_view', site_id=s['id']) }}">סיכומי נושא{% if summaries_n %} <b>&nbsp;{{ summaries_n }}</b>{% endif %}</a> <a class="note" href="#sum-h">האחרונים בתחתית הדף</a></p>
{% set site_top %}<div class="sitetop"><div class="sitemain">
{% if site_image %}<div class="hero"><img src="{{ site_image }}" alt="הדמיית הפרויקט"></div>{% endif %}
{% if topic_cards %}<section aria-labelledby="topic-h"><h2 id="topic-h">נושאים למעקב <span class="note">מהבעייתי ביותר</span>{% if can_manage %} <a class="note" href="{{ url_for('topic_model_view', site_id=s['id']) }}">הצעות לסידור הנושאים</a>{% endif %}</h2>
{% macro tcard(c) %}<a href="{{ c.url }}"{% if c.on %} class="on" aria-current="true"{% endif %}><span class="tname">{{ c.name }}</span><b>{{ c.mentions }}</b><small>אזכורים · {{ he_count(c.open, 'פתוחה אחת', 'פתוחות') }}</small></a>{% endmacro %}
{% macro wcard(c) %}<a class="wcard{% if c.on %} on{% endif %}" href="{{ c.url }}"{% if c.on %} aria-current="true"{% endif %}><span class="whead"><span class="tname">{{ c.name }}</span><small>{{ he_count(c.open, 'פתוחה אחת', 'פתוחות') }} · {{ he_count(c.mentions, 'אזכור אחד', 'אזכורים') }}</small></span>
<span class="wbar" aria-hidden="true"><span class="b-late" style="width:{{ c.w_late }}%"></span><span class="b-unt" style="width:{{ c.w_unt }}%"></span><span class="b-rest" style="width:{{ c.w_rest }}%"></span></span>
<span class="wchips">{% for ch in c.chips %}<span class="wchip {{ ch.tone }}">{{ ch.text }}</span>{% endfor %}</span>
{% if c.worst %}<small class="wworst">המאחרת ביותר: {{ c.worst }}</small>{% endif %}{% if c.close_avg %}<small class="wworst">זמן סגירה ממוצע: {{ c.close_avg }} ימים</small>{% endif %}</a>{% endmacro %}
{% if watch_cards %}<div class="wcards">{% for c in watch_cards[:watch_more] %}{{ wcard(c) }}{% endfor %}</div>
{% if watch_cards|length > watch_more %}<details class="more"><summary>המשך: עוד {{ watch_cards|length - watch_more }} נושאים עם פתוחות</summary><div class="wcards">{% for c in watch_cards[watch_more:] %}{{ wcard(c) }}{% endfor %}</div></details>{% endif %}
<p class="note wlegend"><span class="b-late"></span> באיחור <span class="b-unt"></span> לא טופלו <span class="b-rest"></span> שאר הפתוחות</p>
{% else %}<p class="note">אין נושאים עם משימות פתוחות.</p>{% endif %}
{% if quiet_cards %}<details class="more"><summary>נושאים בלי פתוחות ({{ quiet_cards|length }})</summary><div class="topics">{% for c in quiet_cards %}{{ tcard(c) }}{% endfor %}</div></details>{% endif %}
</section>{% endif %}
{% if can_manage %}<section aria-labelledby="week-h"><h2 id="week-h">יעדים השבוע <span class="note">משימות פתוחות שהיעד שלהן ב-7 הימים הקרובים · <a href="{{ url_for('next_meeting_view', site_id=s['id']) }}"><b>הכנה לישיבה הבאה ←</b></a></span></h2>
{% if week %}<div class="panel" style="padding:4px 14px">{% for r in week[:8] %}<div class="crow"><span class="ctext">{{ r.t['text'] }}{% if r.topic %} <small class="note">· {{ r.topic }}</small>{% endif %}{% if r.who %} <small class="note">· {{ r.who }}</small>{% endif %}</span><span class="wchips"><span class="wchip cool">{{ r.state }} · {{ r.when }}</span></span></div>{% endfor %}
{% if week|length > 8 %}<p class="note" style="margin:6px 0"><a href="{{ url_for('next_meeting_view', site_id=s['id']) }}">עוד {{ week|length - 8 }} בסדר היום לישיבה הבאה</a></p>{% endif %}</div>
{% else %}<p class="note">אין משימות פתוחות עם יעד ב-7 הימים הקרובים.</p>{% endif %}
</section>{% endif %}
{% if can_manage %}<section aria-labelledby="ball-h"><h2 id="ball-h">על מי הכדור <span class="note">המשימות הקריטיות, הישנה ביותר קודם: פתוחות שהופיעו ב-{{ crit_seen }} פרוטוקולים או יותר, או שאוחדו אליהן {{ crit_merges }} משימות או יותר</span></h2>
{% macro party(c) %}<div class="party{% if c.on %} on{% endif %}"><h3><a href="{{ c.url }}"{% if c.on %} aria-current="true"{% endif %}>{{ c.key }}</a>{% if c.role %} <small>{{ c.role }}</small>{% endif %} <small>· {{ c.rows|length }} קריטיות</small></h3>
{% for r in c.rows %}<div class="crow"><span class="ctext">{{ r.t['text'] }}{% if r.t['topic'] %} <small class="note">· {{ r.t['topic']|ctopic }}</small>{% endif %}</span><span class="wchips">{% if r.since_txt %}<span class="wchip">פתוחה מ-{{ r.since_txt }}</span>{% endif %}{% if r.seen %}<span class="wchip hot">{{ r.seen }} פרוטוקולים</span>{% endif %}{% if r.merged %}<span class="wchip warm">{{ r.merged }} איחודים</span>{% endif %}</span></div>{% endfor %}</div>{% endmacro %}
{% if ball_cards %}{% for c in ball_cards[:ball_more] %}{{ party(c) }}{% endfor %}
{% if ball_cards|length > ball_more %}<details class="more"><summary>המשך: עוד {{ ball_cards|length - ball_more }} גורמים עם משימות קריטיות</summary>{% for c in ball_cards[ball_more:] %}{{ party(c) }}{% endfor %}</details>{% endif %}
{% else %}<p class="note">אין משימות קריטיות פתוחות.</p>{% endif %}
</section>{% endif %}
<section aria-labelledby="sum-h"><h2 id="sum-h">סיכומי נושא <span class="note"><a href="{{ url_for('topic_summaries_view', site_id=s['id']) }}">כל הסיכומים</a> · <a href="{{ url_for('topic_model_view', site_id=s['id']) }}">זיהוי נושאים</a></span></h2>
{% if summaries %}<div class="panel" style="padding:6px 14px">{% for x in summaries %}<div style="display:flex;gap:8px;align-items:baseline;padding:6px 0;border-top:{{ '0' if loop.first else '1px solid #F0F1F3' }}"><a href="{{ url_for('topic_summary_view', site_id=s['id'], summary_id=x['id']) }}">{{ x['title'] }}</a> <a class="note" href="{{ url_for('topic_summary_pdf', site_id=s['id'], summary_id=x['id']) }}" download>PDF</a><small class="note" style="margin-inline-start:auto;white-space:nowrap">{{ x['created_at'][:10]|ddmmyy }}</small></div>{% endfor %}</div>
{% else %}<p class="note">עדיין אין סיכומים. מסמנים סעיפים במסך זיהוי נושאים ושומרים אותם כסיכום.</p>{% endif %}
</section>
</div>
<aside class="sitestats" aria-labelledby="wait-h">
<h2 id="wait-h">מחכה לטיפולך</h2>
{% if latest and can_see_protocol %}<p class="lastprot"><a href="{{ url_for('meeting_view', meeting_id=latest['id']) }}"><span>פרוטוקול אחרון</span> <b>{{ latest_date }}</b>{% if latest_tasks %} <small>· {{ latest_tasks|length }} משימות</small>{% endif %}</a></p>{% endif %}
{% if waiting %}<div class="waiting">{% for w in waiting %}<a href="{{ w.url }}" title="{{ w.hint }}"><span>{{ w.label }}</span><b class="{{ w.tone }}">{{ w.n }}</b></a>{% endfor %}</div>
{% else %}<p class="note">אין כרגע דבר שמחכה לטיפולך.</p>{% endif %}
<h3 class="sshead">נתונים כלליים</h3>
<a class="srow" href="{{ url_for('site_search', site_id=s['id'], view='open') }}" title="כל הסטטוסים הפתוחים (פתוחה, בטיפול, מעקב ועוד), כולל תתי-משימות"><span>משימות פתוחות <small>כל הסטטוסים הפתוחים, כולל תתי-משימות</small></span><b data-live="open">{{ kp.open }}</b></a>
<a class="srow sdone" href="{{ url_for('site_search', site_id=s['id'], view='done') }}"><span>הושלמו <b data-live="closed">{{ kp.closed }}</b> <small>מתוך {{ kp.open + kp.closed }} משימות נסגרו (בוצע, החלטה או בוטלה)</small></span><span class="pbar"><span style="width:{{ pct }}%"></span></span></a>
{% if months_strip %}<div class="srow smonth"><span>חודש ביצוע נוכחי: <b>{{ month_txt }}</b></span><span class="mstrip" title="חודשי הביצוע לפי החוזה">{% for m in months_strip %}<span class="mcell {{ m }}"></span>{% endfor %}</span></div>{% endif %}
<p class="note live-strip"><span class="live-dot"></span> עודכן <span id="live-time">{{ now_txt }}</span></p>
</aside></div>
<p class="subnav"><a href="{{ url_for('task_desk', site_id=s['id']) }}">לוח טיפול במשימות הפתוחות</a><a href="{{ url_for('site_search', site_id=s['id']) }}">סעיפי הפרוטוקול: חיפוש, סטטוסים ובדיקות</a></p>
{% if followups %}<h3>למעקב: הגיע תאריך המעקב</h3><table class="cards"><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th>מעקב עד</th><th>סטטוס</th></tr>{% for t in followups %}<tr><td data-label="פתיחה">{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] or '' }}</td><td data-label="משימה">{{ t['text'] }}</td><td data-label="מעקב עד">{{ t['follow_up_date'] }}</td><td data-label="סטטוס"><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span></td></tr>{% endfor %}</table>{% endif %}
<style>
.urgent-list{display:grid;gap:10px;margin:10px 0}
.ucard{background:#fff;border:1px solid #F0C2C2;border-inline-start:5px solid #C62828;border-radius:10px;padding:10px 14px;max-width:100%;overflow-wrap:anywhere}
.uhead{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;font-size:0.9375rem;color:#4A5568}
.utext{font-size:1.0625rem;font-weight:600;line-height:1.5;margin:6px 0}
.ucard form{margin:0}
.sitetop{display:grid;grid-template-columns:minmax(0,1fr) 18.75rem;gap:18px;align-items:start}
.sitemain .hero img{height:220px}
.sitestats{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;font-size:0.875rem;position:sticky;top:10px}
.sitestats h2{font-size:1.0625rem;margin:0 0 8px}.sitestats .sshead{font-size:0.9375rem;margin:14px 0 4px;color:var(--gray)}
.sitestats .waiting{display:flex;flex-direction:column;gap:0;margin:0}
.sitestats .waiting a,.srow{display:flex;flex-direction:row;justify-content:space-between;align-items:center;gap:8px;padding:7px 2px;border:0;border-bottom:1px solid var(--gray-light);border-radius:0;color:var(--ink);text-decoration:none;min-height:36px;background:none}
.sitestats .waiting a:hover,a.srow:hover{background:var(--gray-light)}
.sitestats .waiting b{font-size:1.125rem}.srow b{font-size:1rem}
.srow.sdone,.srow.smonth{flex-direction:column;align-items:stretch;gap:4px}.srow small{color:var(--gray)}
.sitestats .pbar{display:block;height:6px;background:#E8ECF1;border-radius:3px;overflow:hidden}.sitestats .pbar span{display:block;height:100%;background:#1E7A46}
.sitestats .lastprot{margin:0 0 8px}.sitestats .lastprot a{border-radius:10px;padding:6px 10px;font-size:0.875rem;width:100%}
.sitestats .live-strip{margin:8px 0 0;font-size:0.8125rem}
@media (max-width:900px){.sitetop{grid-template-columns:1fr}.sitestats{order:-1;position:static}}
.mstrip{display:flex;flex-wrap:wrap;gap:2px}.mcell{width:8px;height:8px;border-radius:3px;background:#E0E0E0;display:inline-block}.mcell.done{background:#5B6B80}.mcell.cur{background:var(--brand)}
</style>
{% if dash_tasks %}<h3>משימות דחופות (נבחרו מהחיפוש)</h3><div class="urgent-list">
{% for t in dash_tasks %}<div class="ucard">
<div class="uhead"><b>{{ t['public_no']|pubno }}</b><span>{{ t['topic'] }}</span><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span></div>
<div class="utext">{{ t['text'] }}</div>
{% if can_manage %}<form method="post" action="{{ url_for('task_dash_flag', task_id=t['id']) }}"><input type="hidden" name="next" value="{{ request.full_path }}"><button class="secondary">הסר מהלוח</button></form>{% endif %}
</div>{% endfor %}</div>
{% elif can_manage %}<p class="note">משימות דחופות: אין משימות דחופות מוצגות. סמנו "הצג בלוח הבקרה" בתוצאות החיפוש (עד {{ dash_limit }}).</p>{% endif %}{% endset %}
{% if not worker_first %}{{ site_top }}{% endif %}
<section aria-labelledby="open-h">
<div class="otop"><h2 id="open-h">{% if worker_first %}המשימות שלי{% else %}משימות פתוחות{% endif %} <span class="note">{{ shown_n }}{% if shown_sub_n %} · ועוד {{ shown_sub_n }} {{ 'תת-משימה שמוצגת' if shown_sub_n == 1 else 'תתי-משימות שמוצגות' }} בתוך השורה של משימת האב{% endif %}</span></h2><form method="get"><input type="hidden" name="f" value="{{ f }}">מיון לפי <select name="sort">
<option value="" {% if sort == '' %}selected{% endif %}>דחיפות (ברירת מחדל)</option>
<option value="added" {% if sort == 'added' %}selected{% endif %}>זמן פרסום (החדשים קודם)</option>
<option value="number" {% if sort == 'number' %}selected{% endif %}>מספר</option>
<option value="topic" {% if sort == 'topic' %}selected{% endif %}>נושא</option>
<option value="target" {% if sort == 'target' %}selected{% endif %}>יעד</option>
<option value="status" {% if sort == 'status' %}selected{% endif %}>סטטוס</option>
<option value="late" {% if sort == 'late' %}selected{% endif %}>ימים עד היעד (באיחור קודם)</option>
<option value="moves" {% if sort == 'moves' %}selected{% endif %}>מספר דחיות (הרבה קודם)</option>
<option value="opened" {% if sort == 'opened' %}selected{% endif %}>תאריך פתיחה (הוותיקות קודם)</option>
</select> <button>מיין</button></form><a class="pdfx" href="{{ url_for('site_tasks_pdf', site_id=s['id']) }}" download title="כל המשימות של האתר, בכל הסטטוסים">ייצוא כל המשימות ל-PDF</a></div>
{% if topic %}<p class="topicon">נושא: <b>{{ topic }}</b> <a href="{{ clear_topic }}">הצגת כל הנושאים ✕</a></p>{% endif %}{% if who %}<p class="topicon">אצל: <b>{{ who }}</b> <a href="{{ clear_who }}">הצגת כולם ✕</a></p>{% endif %}
{% if unit_links %}<nav class="chips" aria-label="לפי בניין ודירה"><a href="{{ url_for('site_view', site_id=s['id'], f=f, topic=topic, sort=sort or None) }}#open-h"{% if not unit %} class="on"{% endif %}>כל הדירות</a>{% for c in unit_links %}<a href="{{ c.url }}"{% if c.on %} class="on" aria-current="true"{% endif %}>{{ c.label }} <b>{{ c.n }}</b></a>{% endfor %}</nav>{% endif %}
<nav class="chips" aria-label="סינון משימות">{% for c in filter_links %}<a href="{{ c.url }}"{% if c.on %} class="on" aria-current="true"{% endif %}>{{ c.label }} <b>{{ c.n }}</b></a>{% endfor %}</nav>
<div class="legend"><span><span class="led" style="background:#C62828"></span>באיחור או מיידי</span><span><span class="led" style="background:#F9A825"></span>יעד קרוב</span></div>
{% if can_manage %}<form id="subitems-form" method="post" action="{{ url_for('task_subitems_link', site_id=s['id']) }}" hidden class="subtool">
<input type="hidden" name="next" value="{{ request.full_path }}">
<b>איחוד תחת משימה ראשית:</b> בחרו מבין המסומנות את המשימה הראשית, והשאר יהפכו לתת-משימות שלה. <select name="main" aria-label="המשימה הראשית">{% for h in page_t %}<option value="{{ h['id'] }}">{{ h['public_no']|pubno }} · {{ (h['text'] or '')[:40] }}</option>{% endfor %}</select>
<button>הפוך לתת-משימות</button></form>{% endif %}
{% if page_t %}<table class="cards"><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th style="min-width:220px">לטיפול</th><th>יעד</th><th style="min-width:230px">לוח זמנים</th><th>סטטוס</th><th>הדפסה</th></tr>
{% for t in page_t %}{% if loop.changed(t['topic']|ctopic) %}<tr><td colspan="8" style="background:#EEEEEE;font-weight:700">{{ t['topic']|ctopic or 'ללא נושא' }}</td></tr>{% endif %}<tr class="{{ rowclass(t) }}" data-task="{{ t['id'] }}" data-status="{{ t['status'] }}" data-no="{{ t['public_no']|pubno }}"{% if t['id'] in open_attachable %} data-attach="1"{% endif %}><td data-label="פתיחה">{% if can_manage %}<input type="checkbox" class="pick" form="subitems-form" name="member" value="{{ t['id'] }}" aria-label="בחירה">{% endif %}{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] }}</td>
<td data-label="משימה" style="width:100%">{{ t['text'] }}{{ pic_mark(t['id']) }}{% for b in bundles.get(t['id'], []) %}<div class="note">📁 במקבץ: <a href="{{ url_for('topic_summary_view', site_id=s['id'], summary_id=b.id) }}">{{ b.title }}</a></div>{% endfor %}{% for m in comments.get(t['id'], []) %}<div class="note tcomment">💬 {{ m.who }} · {{ m.at }}: {{ m.text }}</div>{% endfor %}{% if t['id'] in untreated %}<div class="note raised">לא טופלה: לא הוזכרה ב-{{ untreated[t['id']] }} הפרוטוקולים האחרונים</div>{% endif %}{% if t['status'] == 'לטיפול בהמשך' %}<div class="note{% if t['id'] in returned_ids %} raised{% endif %}">{% if t['id'] in returned_ids %}חזרה לטיפול · {% endif %}לטיפול בהמשך: {{ defer_label(t['defer_until'], t['defer_stage']) }}</div>{% endif %}{% if seen.get(t['id']) %}{% set a = seen[t['id']] %}<div class="note appear">הופיעה {{ 'בפרוטוקול אחד' if a.count == 1 else 'ב-' ~ a.count ~ ' פרוטוקולים' }}{% if a.first %} · {% if a.first == a.last %}{{ a.first }}{% else %}מ-{{ a.first }} עד {{ a.last }}{% endif %}{% endif %}</div>{% endif %}{{ merged_tree(t['id']) }}{% for c in sub_of.get(t['id'], []) %}<div class="subrow" style="margin-top:6px;padding-right:10px;border-right:3px solid #E0E0E0;font-size:0.8125rem">↳ {{ c['public_no']|pubno }} · {{ c['text'] }} · <span class="pill {{ sclass.get(c['status'], '') }}">{{ c['status'] }}</span>{% if c['assignee_text'] %} · {{ c['assignee_text'] }}{% endif %}{% if can_manage %}<div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:3px"><form method="post" action="{{ url_for('task_status', task_id=c['id']) }}" data-ajax style="margin:0"><select name="status" aria-label="סטטוס">{% for o in status_options %}<option{% if o == c['status'] %} selected{% endif %}>{{ o }}</option>{% endfor %}</select> <button>עדכון</button></form><form method="post" action="{{ url_for('task_release', task_id=c['id']) }}" data-ajax style="margin:0"><input type="hidden" name="next" value="{{ request.full_path }}"><button class="secondary" title="להפוך למשימה עצמאית">שחרור ממשימה זו</button></form></div>{% endif %}</div>{% endfor %}{% for a in open_attachments.get(t['id'], []) %}<div style="margin-top:4px"><a href="{{ url_for('task_attachment_file', task_id=t['id'], att_id=a['id']) }}">📎 {{ a['original_name'] }}</a>{% if a['caption'] %} — {{ a['caption'] }}{% endif %}{% if t['id'] in open_attachable %}<form method="post" action="{{ url_for('task_attachment_caption', task_id=t['id'], att_id=a['id']) }}" style="margin-top:2px"><input type="hidden" name="next" value="{{ request.full_path }}"><input name="caption" value="{{ a['caption'] or '' }}" placeholder="כיתוב לקובץ" maxlength="200" style="width:70%"><button>שמור כיתוב</button></form>{% endif %}</div>{% endfor %}</td><td data-label="לטיפול" class="who" style="min-width:220px;white-space:normal">{% for a in linked.get(t['id'], []) %}<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=a['id']) }}">{{ a['name'] }}</a><br>{% else %}{{ t['assignee_text'] or '' }}{% endfor %}{% if held.get(t['id']) %}<span class="note held">{{ held[t['id']] }} ימים אצלו</span>{% endif %}</td><td data-label="יעד" class="tgt">{{ t['target_text'] }}</td><td data-label="לוח זמנים" class="sched">{% set z = sched.get(t['id']) %}{% if z %}<span class="pill {{ 'late-pill' if z.css == 'late' else z.css }}">{{ z.state }}</span><div class="zgrid"><span><small>נפתחה</small>{{ z.opened or '–' }}</span><span><small>יעד ראשון</small>{{ z.first or '–' }}</span><span><small>יעד נוכחי</small>{{ z.current or '–' }}</span><span{% if z.moves >= 2 %} class="zmoved"{% endif %}><small>דחיות</small>{{ z.moves }}</span></div>{% endif %}</td><td data-label="סטטוס" class="st" style="min-width:180px"><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span>{% if t['follow_up_date'] %}<br><span class="note">למעקב עד: {{ t['follow_up_date'] }}</span>{% endif %}{% if t['id'] in closure_ids %}<br><span class="note">לבדיקה: לא הופיעה בפרוטוקול האחרון</span>{% endif %}{% if t['id'] in last %}<br><span class="note">עודכן ע"י <bdi>{{ last[t['id']]['changed_by'] }}</bdi>, {{ last[t['id']]['changed_at']|ddmmyy_hm }}</span>{% endif %}
{% if can_manage %}<form class="seg" method="post" action="{{ url_for('task_status', task_id=t['id']) }}" data-fast data-ids="{{ t['id'] }}" aria-label="עדכון סטטוס">{% for o in fast_main %}<button name="status" value="{{ o }}"{% if o == t['status'] %} class="on" aria-pressed="true"{% endif %}>{% if o == 'בוצע' %}✓ {% endif %}{{ o }}</button>{% endfor %}<button type="button" class="more-btn" data-more="{{ t['id'] }}" title="סטטוס אחר, אחראי, יעד, קובץ">עוד…</button></form>{% elif t['id'] in mine_ids %}<details class="upd"><summary>הוספת הערה</summary><form method="post" action="{{ url_for('task_comment_add', task_id=t['id']) }}"><input type="hidden" name="next" value="{{ request.full_path }}"><textarea name="text" rows="3" maxlength="1000" required style="width:100%" placeholder="מה נעשה, מה חסר, מתי יסתיים"></textarea><button>שליחה למפקח</button></form></details>{% endif %}</td>
<td data-label="הדפסה"><form method="post" action="{{ url_for('task_print_flag', task_id=t['id']) }}">
<input type="hidden" name="next" value="{{ request.full_path }}">
<input type="checkbox" {% if t['print_flag'] %}checked{% endif %} onchange="this.form.submit()" title="סמן להדפסה" aria-label="סימון להדפסה"></form></td></tr>{% endfor %}</table>
{% else %}<div class="empty-state">{% if topic and not topic_open_n %}<p><b>אין משימות פתוחות בנושא {{ topic }}.</b> {% if topic_rest %}<a href="#topic-rest">{{ topic_rest|length }} המשימות של הנושא, שנסגרו או לידיעה, מופיעות למטה.</a>{% else %}כל המשימות בנושא סגורות או לידיעה.{% endif %}</p><p><a href="{{ clear_topic }}">הצגת כל הנושאים</a></p>
{% elif f != 'all' %}<p><b>אין משימות "{{ f_label }}"{% if topic %} בנושא {{ topic }}{% endif %}.</b>{% if topic %} בנושא יש {{ topic_open_n }} משימות פתוחות.{% endif %}</p><p><a href="{{ all_url }}">הצגת כל הפתוחות{% if topic %} בנושא{% endif %}</a></p>
{% else %}<p><b>אין משימות פתוחות{% if topic %} בנושא {{ topic }}{% endif %}.</b></p>{% endif %}</div>{% endif %}
{% if pages > 1 %}<nav class="pager" aria-label="עמודים">{% if page_no > 1 %}<a href="{{ page_url(page_no - 1) }}">הקודם</a>{% endif %}<span>עמוד {{ page_no }} מתוך {{ pages }}</span>{% if page_no < pages %}<a href="{{ page_url(page_no + 1) }}">הבא</a>{% endif %}</nav>{% endif %}
</section>
{% if topic and topic_rest %}<section aria-labelledby="topic-rest"><h2 id="topic-rest">כל השאר בנושא {{ topic }} <span class="note">{{ topic_rest|length }} שנסגרו, החלטות ולידיעה</span></h2>
<table class="cards"><tr><th>פתיחה</th><th>משימה</th><th>לטיפול</th><th>סטטוס</th></tr>
{% for t in topic_rest %}<tr><td data-label="פתיחה">{{ t['public_no']|pubno }}</td><td data-label="משימה" style="width:100%">{{ t['text'] }}{% if seen.get(t['id']) %}{% set a = seen[t['id']] %}<div class="note appear">הופיעה {{ 'בפרוטוקול אחד' if a.count == 1 else 'ב-' ~ a.count ~ ' פרוטוקולים' }}{% if a.first %} · {% if a.first == a.last %}{{ a.first }}{% else %}מ-{{ a.first }} עד {{ a.last }}{% endif %}{% endif %}</div>{% endif %}{{ merged_tree(t['id']) }}</td>
<td data-label="לטיפול">{% for a in linked.get(t['id'], []) %}{{ a['name'] }}<br>{% else %}{{ t['assignee_text'] or '' }}{% endfor %}</td>
<td data-label="סטטוס"><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span>{% if t['closed_at'] %}<br><span class="note">{{ t['closed_at']|ddmmyy }}</span>{% endif %}{% if t['info_for'] %}<br><span class="note">לידיעת {{ t['info_for'] }}</span>{% endif %}</td></tr>{% endfor %}</table></section>{% endif %}
{% if worker_first %}<details class="more site-about"><summary>על האתר: נושאים, נתונים כלליים ותמונה</summary>{{ site_top }}</details>{% endif %}
{% if page_t %}{% set a0 = page_t[0]['id'] %}{% if can_manage %}<div id="bulk-bar" class="bulk-bar" hidden><b>נבחרו <span id="bulk-n">0</span></b>
<form class="seg" method="post" action="{{ url_for('task_status', task_id=a0) }}" data-fast data-bulk aria-label="עדכון לכל הנבחרות">{% for o in fast_main %}<button name="status" value="{{ o }}">{% if o == 'בוצע' %}✓ {% endif %}{{ o }}</button>{% endfor %}<button type="button" class="more-btn" data-more="bulk">עוד…</button></form>
<button type="button" class="secondary" id="bulk-clear">ניקוי בחירה</button></div>{% endif %}
<dialog id="fast-dlg" class="fast-dlg" aria-labelledby="fd-title"><p style="margin:0 0 8px"><b id="fd-title"></b></p>
<form method="post" action="{{ url_for('task_status', task_id=a0) }}" data-fast class="fd-sec" id="fd-status"><label>סטטוס <select name="status">{% for o in status_options %}<option>{{ o }}</option>{% endfor %}</select></label>
<input name="by" placeholder="מי טיפל (לא חובה)"><button>עדכון סטטוס</button></form>
{% if can_manage %}<form method="post" action="{{ url_for('assign_task', task_id=a0) }}" data-fast class="fd-sec" id="fd-assign"><input type="hidden" name="stay" value="1"><label>הוספת אחראי לטיפול <select name="contact_id" required data-search><option value="">בחירה מאנשי האתר…</option>{% for c in people %}<option value="{{ c['id'] }}">{{ c|person }}</option>{% endfor %}</select></label><button>הוספה</button></form>
<form method="post" action="{{ url_for('task_target', task_id=a0) }}" data-fast class="fd-sec" id="fd-target"><span class="fd-lbl">יעד</span><div class="quick"><button name="in_days" value="7">שבוע</button><button name="in_days" value="14">שבועיים</button><button name="in_days" value="30">חודש</button><button name="target_text" value="למעקב">למעקב</button></div>
<div class="quick"><input type="date" name="target_day" aria-label="תאריך יעד"><button>קביעת תאריך</button></div></form>
<form method="post" action="{{ url_for('task_defer', task_id=a0) }}" data-fast class="fd-sec" id="fd-defer"><span class="fd-lbl">לטיפול בהמשך</span><span class="note">המשימה נשארת פתוחה וחוזרת בתאריך או בשלב, המוקדם מביניהם.</span>
<div class="quick"><input type="date" name="defer_until" aria-label="תאריך חזרה"><select name="defer_stage" aria-label="שלב בנייה"><option value="">שלב בנייה…</option>{% for st in site_stages %}<option>{{ st }}</option>{% endfor %}</select><button>סימון</button></div></form>
<form method="post" action="{{ url_for('task_kind', task_id=a0) }}" data-fast class="fd-sec" id="fd-kind"><span class="fd-lbl">סוג העבודה</span><div class="quick"><button name="work_kind" value="ביצוע">ביצוע</button><button name="work_kind" value="תכנון">תכנון</button><button name="work_kind" value="" class="secondary">לפי הפרוטוקול</button></div></form>{% endif %}
<form method="post" enctype="multipart/form-data" action="{{ url_for('task_attach', task_id=a0) }}" class="fd-sec" id="fd-attach"><input type="hidden" name="next" value="{{ request.full_path }}"><span class="fd-lbl">צירוף קובץ או תמונה</span><input name="caption" placeholder="כיתוב (לא חובה)" maxlength="200"><input type="file" name="file" required accept=".pdf,.png,.jpg,.jpeg,.webp,.heic,.doc,.docx,.xls,.xlsx,.dwg,.dxf,.txt"><button>צירוף</button></form>
<p style="margin:10px 0 0;display:flex;gap:12px;align-items:center">{% if can_manage %}<a id="fd-edit" data-href="{{ url_for('task_edit', task_id=a0, next=request.full_path) }}" href="#">עריכה מלאה</a>{% endif %}<button type="button" class="secondary" onclick="this.closest('dialog').close()">סגירה</button></p></dialog>
<div id="fast-toast" class="fast-toast" role="status" hidden><span></span> <button type="button">ביטול</button></div>
<style>
.seg{display:flex;flex-wrap:wrap;gap:4px;margin:6px 0 0}
.seg button{padding:5px 10px;border:1px solid #C9CED6;background:#fff;color:#1F2937;border-radius:6px;font-size:0.875rem;cursor:pointer}
.seg button.on{background:#1A56B8;border-color:#1A56B8;color:#fff}
.seg button[value="בוצע"]:not(.on):hover{border-color:#2E7D32;color:#2E7D32}
.seg .more-btn,.more-btn{border-style:dashed}
.bulk-bar{position:sticky;bottom:0;z-index:50;display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center;background:#1F2937;color:#fff;padding:10px 14px;border-radius:10px;margin:10px 0}
.bulk-bar .seg{margin:0}.bulk-bar[hidden]{display:none}
.subtool{margin:8px 0;padding:10px;border:1px solid #DADDE3;border-radius:10px;background:#fff;display:flex;flex-wrap:wrap;gap:8px;align-items:center}.subtool[hidden]{display:none}
.empty-state{background:#fff;border:1px dashed #C9CED6;border-radius:10px;padding:12px 14px;margin:8px 0}.empty-state p{margin:4px 0}
.fast-dlg{max-width:460px;width:calc(100% - 24px);text-align:right}
.fd-sec{display:flex;flex-direction:column;gap:6px;border-top:1px solid #E5E7EB;padding:10px 0;margin:0}
.note.raised{color:#B71C1C;font-weight:600}
.fd-sec label{display:flex;flex-direction:column;gap:4px;font-weight:600}.fd-lbl{font-weight:600}
.fd-sec .quick{display:flex;flex-wrap:wrap;gap:6px;align-items:center}
.fast-dlg.bulk #fd-attach,.fast-dlg.bulk #fd-edit,.fast-dlg:not(.can-attach) #fd-attach{display:none}
.fast-toast{position:fixed;bottom:96px;left:16px;right:16px;max-width:380px;margin:auto;padding:10px 14px;border-radius:8px;background:#2E7D32;color:#fff;z-index:9999;display:flex;gap:10px;align-items:center;justify-content:space-between;box-shadow:0 2px 8px rgba(0,0,0,.25)}
.fast-toast[hidden]{display:none}.fast-toast.bad{background:#C62828}
.fast-toast button{background:transparent;color:#fff;border:1px solid #fff;border-radius:6px;padding:4px 10px}
@media (max-width:640px){.fast-toast{bottom:auto;top:12px}.seg button{flex:1 1 0;min-height:44px;font-size:0.9375rem}.bulk-bar{position:fixed;left:8px;right:8px;bottom:8px;margin:0}.bulk-bar .seg{width:100%}
.fast-dlg[open]{position:fixed;inset:auto 0 0 0;margin:0;max-width:none;width:100%;border-radius:14px 14px 0 0;max-height:85vh;overflow:auto}}
</style>
<script>
(function(){
  var dlg = document.getElementById('fast-dlg');
  if (!dlg) return;
  var bar = document.getElementById('bulk-bar');
  function rowOf(id){ return document.querySelector('tr[data-task="' + id + '"]'); }
  function picked(){ return Array.prototype.map.call(document.querySelectorAll('input.pick:checked'), function(c){ return c.value; })
      .filter(function(id){ var r = rowOf(id); return r && r.style.display !== 'none'; }); }
  function syncBar(){
    var ids = picked(), sub = document.getElementById('subitems-form');
    if (sub) { sub.hidden = ids.length < 2; var sel = sub.querySelector('select[name=main]'), first = null;
      Array.prototype.forEach.call(sel.options, function(o){ var on = ids.indexOf(o.value) >= 0; o.hidden = !on; o.disabled = !on; if (on && !first) first = o; });
      if (first && (sel.selectedOptions[0] || {}).disabled !== false) sel.value = first.value; }
    if (!bar) return; bar.hidden = !ids.length; document.getElementById('bulk-n').textContent = ids.length; }
  document.addEventListener('change', function(e){ if (e.target.classList && e.target.classList.contains('pick')) syncBar(); });
  var clr = document.getElementById('bulk-clear');
  if (clr) clr.addEventListener('click', function(){ document.querySelectorAll('input.pick:checked').forEach(function(c){ c.checked = false; }); syncBar(); });
  var toastEl = document.getElementById('fast-toast'), toastTimer;
  function toast(text, bad, undo){
    toastEl.querySelector('span').textContent = text;
    toastEl.classList.toggle('bad', !!bad);
    var b = toastEl.querySelector('button'); b.hidden = !undo; b.onclick = function(){ toastEl.hidden = true; undo(); };
    toastEl.hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(function(){ toastEl.hidden = true; }, undo ? 7000 : 3500);
  }
  function post(tpl, id, fd){
    return fetch(tpl.replace(/[/][0-9]+[/]/, '/' + id + '/'), {method: 'POST', body: fd, credentials: 'same-origin',
        headers: {'X-Requested-With': 'fetch', 'Accept': 'application/json'}})
      .then(function(r){ if (!r.ok) { return r.json().catch(function(){ return {}; }).then(function(d){ throw new Error(d.message || ''); }); } return r.json(); });
  }
  function show(id, d){
    var row = rowOf(id); if (!row) return;
    if (d.status){
      row.dataset.status = d.status;
      var pill = row.querySelector('td.st .pill'); if (pill){ pill.textContent = d.status; pill.className = 'pill ' + (d.css || ''); }
      row.querySelectorAll('td.st .seg button[name=status]').forEach(function(b){ var on = b.value === d.status; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });
    }
    if (d.who !== undefined){ var w = row.querySelector('td.who'); if (w) w.textContent = d.who; }
    if (d.target !== undefined){ var g = row.querySelector('td.tgt'); if (g) g.textContent = d.target; }
    if (d.hide){ row.style.display = 'none'; var c = row.querySelector('input.pick'); if (c) c.checked = false; }
    else { row.style.display = ''; }
  }
  // one form, sent for one task or for each picked task; a status change can be undone from the message
  function run(form, ids, extra){
    var tpl = form.getAttribute('action');
    var before = {};
    ids.forEach(function(id){ var r = rowOf(id); before[id] = r ? r.dataset.status : ''; });
    var buttons = form.querySelectorAll('button'); buttons.forEach(function(b){ b.disabled = true; });
    var done = [], failed = 0, msg = '';
    var chain = Promise.resolve();
    ids.forEach(function(id){
      chain = chain.then(function(){
        var fd = new FormData(form); if (extra) fd.append(extra.name, extra.value);
        return post(tpl, id, fd).then(function(d){ show(id, d); done.push({id: id, d: d}); msg = d.message || msg; })
          .catch(function(err){ failed++; if (err && err.message) msg = err.message; });
      });
    });
    chain.then(function(){
      buttons.forEach(function(b){ b.disabled = false; });
      if (dlg.open) dlg.close();
      syncBar();
      var changed = done.filter(function(x){ return x.d.status && before[x.id] && x.d.status !== before[x.id]; });
      var text = failed ? ((failed === ids.length && msg && done.length === 0) ? msg : ('לא נשמר ב-' + failed + ' משימות')) : (ids.length > 1 ? ('עודכנו ' + done.length + ' משימות') : (msg || 'נשמר'));
      var undo = (!failed && changed.length) ? function(){
        changed.forEach(function(x){
          var fd = new FormData(); fd.append('status', before[x.id]);
          var tok = document.querySelector('#fd-status input[name=csrf_token]'); if (tok) fd.append('csrf_token', tok.value);
          post(document.getElementById('fd-status').getAttribute('action'), x.id, fd).then(function(d){ show(x.id, d); })
            .catch(function(){ toast('הביטול לא נשמר', true); });
        });
      } : null;
      toast(text, !!failed, undo);
    });
  }
  document.addEventListener('submit', function(e){
    var f = e.target;
    if (!f.matches || !f.matches('form[data-fast]')) return;
    e.preventDefault();
    var ids = f.hasAttribute('data-bulk') ? picked() : (f.dataset.ids ? [f.dataset.ids] : (dlg._ids || []));
    if (!ids.length) return;
    var extra = (e.submitter && e.submitter.name) ? {name: e.submitter.name, value: e.submitter.value} : null;
    if (extra && f.id === 'fd-target') {
      // a quick button sets the target by itself; the date field is only for its own button
      var fd0 = f.querySelector('[name=target_day]'); var keep = fd0.value; fd0.value = '';
      run(f, ids, extra); fd0.value = keep; return;
    }
    run(f, ids, extra);
  });
  document.addEventListener('click', function(e){
    var b = e.target.closest && e.target.closest('[data-more]');
    if (!b) return;
    var key = b.getAttribute('data-more');
    var ids = key === 'bulk' ? picked() : [key];
    if (!ids.length) return;
    dlg._ids = ids;
    var row = rowOf(ids[0]);
    var bulk = ids.length > 1 || key === 'bulk';
    dlg.classList.toggle('bulk', bulk);
    dlg.classList.toggle('can-attach', !bulk && !!(row && row.dataset.attach));
    var mine = row && row.querySelector('td.st .seg');
    var st = document.getElementById('fd-status'); if (st) st.hidden = !mine && !bulk;
    var title = bulk ? ('עדכון ' + ids.length + ' משימות נבחרות') : ((row ? row.dataset.no + ' · ' : '') + (row ? row.querySelector('td[data-label="משימה"]').firstChild.textContent.trim().slice(0, 80) : ''));
    document.getElementById('fd-title').textContent = title;
    if (row && st) { st.querySelector('select').value = row.dataset.status; }
    var att = document.getElementById('fd-attach');
    att.setAttribute('action', att.getAttribute('action').replace(/[/][0-9]+[/]/, '/' + ids[0] + '/'));
    var ed = document.getElementById('fd-edit');
    if (ed) ed.href = ed.dataset.href.replace(/[/][0-9]+[/]/, '/' + ids[0] + '/');
    dlg.showModal();
  });
})();
</script>{% endif %}
<div class="dash">
<details class="more"><summary>משימות מהפרוטוקול האחרון{% if latest_date %} · {{ latest_date }}{% endif %} ({{ latest_tasks|length }})</summary><div class="dash-latest">
{% if latest_tasks %}<table class="cards"><tr><th>תאריך פתיחה</th><th>נושא</th><th>משימה</th><th>יעד</th><th>סטטוס</th></tr>
{% for t in latest_tasks %}<tr><td data-label="תאריך פתיחה">{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] }}</td><td data-label="משימה" style="width:100%">{{ t['text'] }}{{ pic_mark(t['id']) }}</td><td data-label="יעד">{{ t['target_text'] }}</td><td data-label="סטטוס" style="min-width:180px"><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span>
<form method="post" action="{{ url_for('task_status', task_id=t['id']) }}" data-ajax>
<select name="status" style="width:100%;min-width:150px;box-sizing:border-box">{% for o in status_options %}<option {% if o == t['status'] %}selected{% endif %}>{{ o }}</option>{% endfor %}</select>
<input name="by" placeholder="מי טיפל" style="width:100%;min-width:150px;box-sizing:border-box;margin-top:4px"><button style="margin-top:4px">עדכון</button></form>
{% for a in attachments.get(t['id'], []) %}<div style="margin-top:4px"><a href="{{ url_for('task_attachment_file', task_id=t['id'], att_id=a['id']) }}">📎 {{ a['original_name'] }}</a>{% if a['caption'] %} — {{ a['caption'] }}{% endif %}{% if t['id'] in attachable %}<form method="post" action="{{ url_for('task_attachment_caption', task_id=t['id'], att_id=a['id']) }}" style="margin-top:2px"><input type="hidden" name="next" value="{{ request.full_path }}"><input name="caption" value="{{ a['caption'] or '' }}" placeholder="כיתוב לקובץ" maxlength="200" style="width:70%"><button>שמור כיתוב</button></form>{% endif %}</div>{% endfor %}
{% if t['id'] in attachable %}<form method="post" enctype="multipart/form-data" action="{{ url_for('task_attach', task_id=t['id']) }}" style="margin-top:6px"><input type="hidden" name="next" value="{{ request.full_path }}"><input name="caption" placeholder="כיתוב (לא חובה)" maxlength="200" style="max-width:100%;margin-bottom:4px"><input type="file" name="file" required accept=".pdf,.png,.jpg,.jpeg,.webp,.heic,.doc,.docx,.xls,.xlsx,.dwg,.dxf,.txt" style="max-width:100%"><button style="margin-top:4px">צרף קובץ או תמונה</button></form>{% endif %}
{% if can_manage %}<div style="margin-top:6px"><a href="{{ url_for('task_edit', task_id=t['id'], next=request.full_path) }}">עריכה</a> ·
<form method="post" action="{{ url_for('task_cancel', task_id=t['id']) }}" style="display:inline" onsubmit="return confirm('למחוק את המשימה מהרשימה? אפשר לשחזר אותה.')"><input type="hidden" name="next" value="{{ request.full_path }}"><button style="background:#fff;color:#C62828;border:1px solid #C62828;padding:2px 8px">מחיקה</button></form></div>{% endif %}</td></tr>{% endfor %}</table>
{% elif latest %}<p class="note">בפרוטוקול זה אין משימות מקושרות.</p>{% else %}<p class="note">אין פרוטוקול מפורסם לאתר.</p>{% endif %}
</div></details>
<details class="more"><summary>נסגרו או לידיעה בשני הפרוטוקולים האחרונים ({{ closing_tasks|length }})</summary><div class="dash-rest">
{% if closing_tasks %}<table class="cards"><tr><th>תאריך פתיחה</th><th>נושא</th><th>משימה</th><th>סטטוס</th></tr>
{% for t in closing_tasks %}<tr><td data-label="תאריך פתיחה">{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] }}</td><td data-label="משימה">{{ t['text'] }}</td><td data-label="סטטוס"><span class="pill {{ sclass.get(t['status'], '') }}">{{ t['status'] }}</span></td></tr>{% endfor %}</table>
{% else %}<p class="note">אין משימות סגורות או לידיעה בשני הפרוטוקולים האחרונים.</p>{% endif %}
</div></details>
<details class="more"><summary>התפלגות סטטוסים</summary>
<div>{% for r in status_rows %}<div class="brow"><span class="lbl"><span class="pill {{ sclass.get(r.name, '') }}">{{ r.name }}</span></span><span class="track"><span class="fill" style="width:{{ r.w }}%"></span></span><span class="n">{{ r.n }}</span></div>{% endfor %}</div>
</details>
<details class="more"><summary>לידיעה ({{ info_t|length }})</summary>
<table class="cards"><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th style="min-width:220px">לטיפול</th></tr>
{% for t in info_t %}<tr><td data-label="פתיחה">{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] }}</td><td data-label="משימה" style="width:100%">{{ t['text'] }}{{ pic_mark(t['id']) }}{% if t['info_for'] %}<div class="note">לידיעת {{ t['info_for'] }}</div>{% endif %}</td><td data-label="לטיפול">{% for a in linked.get(t['id'], []) %}<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=a['id']) }}">{{ a['name'] }}</a><br>{% else %}{{ t['assignee_text'] or '' }}{% endfor %}</td></tr>{% else %}<tr><td colspan="4">אין משימות לידיעה</td></tr>{% endfor %}</table>
</details>
<details class="more"><summary>משימות שבוצעו ({{ done_t|length }})</summary>
<table class="cards"><tr><th>פתיחה</th><th>נושא</th><th>משימה</th><th style="min-width:220px">לטיפול</th></tr>
{% for t in done_t %}<tr class="done"><td data-label="פתיחה">{{ t['public_no']|pubno }}</td><td data-label="נושא">{{ t['topic'] }}</td><td data-label="משימה" style="width:100%">{{ t['text'] }}{{ pic_mark(t['id']) }}</td><td data-label="לטיפול">{% for a in linked.get(t['id'], []) %}<a href="{{ url_for('contact_card', site_id=s['id'], contact_id=a['id']) }}">{{ a['name'] }}</a><br>{% else %}{{ t['assignee_text'] or '' }}{% endfor %}</td></tr>{% endfor %}</table>
</details>
</div>
<script>
(function () {
  var url = {{ url_for('site_live', site_id=s['id'])|tojson }};
  var known = {{ latest['id'] if latest else 0 }};
  function tick() {
    fetch(url, {credentials: 'same-origin', headers: {'X-Requested-With': 'fetch'}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) return;
        if (d.latest_meeting_id !== known) { location.reload(); return; }
        document.querySelectorAll('[data-live]').forEach(function (el) {
          var k = el.getAttribute('data-live');
          if (k in d.kpis) el.textContent = d.kpis[k];
        });
        document.getElementById('live-time').textContent = d.time;
      })
      .catch(function () {});
  }
  setInterval(tick, 60000);
})();
</script>
<style>.crumbs{font-size:0.8125rem;color:#6B6B6B;padding:6px 12px;background:#fff}.crumbs a{color:#1565c0}.live-strip{display:flex;align-items:center;gap:6px}.live-dot{width:8px;height:8px;border-radius:50%;background:#2a9d4b;display:inline-block;animation:livepulse 1.6s infinite}@keyframes livepulse{0%{opacity:1}50%{opacity:.25}100%{opacity:1}}
.kpi.ok{border-color:#B7DFC0;background:#F2FAF4}.kpi.ok b{color:#2E7D32}
.kpi.open{border-color:#FFE0A3;background:#FFFBF0}.kpi.open b{color:#8A4B00}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:0.9375rem;color:#444;margin:6px 0 10px}
.led{display:inline-block;width:10px;height:10px;border-radius:50%;margin-left:4px;vertical-align:middle}
main:has(.dash){max-width:none}
.dash{display:grid;grid-template-columns:1fr;gap:14px;align-items:start;width:100%}
.dash-latest,.dash-rest{min-width:0;width:100%;overflow-x:auto}
.dash table.cards{width:100%}
@media (max-width:760px){.dash{grid-template-columns:1fr}}
table.cards td,table.cards th,.dash td,.dash th{font-size:1rem!important}
table.cards td .pill,.dash td .pill{font-size:0.875rem!important}
table.cards td[data-label="משימה"] div{font-size:0.9375rem!important}
.dash h3{font-size:1.3125rem!important}
details.mtree{margin-top:6px;font-size:0.8125rem;color:#555}
details.mtree>summary{cursor:pointer;color:#5B2C91;min-height:24px}
.mtree-list{list-style:none;margin:4px 0 0;padding:0 10px 0 0;border-right:3px solid #E0E0E0}
.mtree-list .mtree-list{margin-right:12px}
.mtree-list li{margin:3px 0}
details.more{background:#fff;border:1px solid var(--line);border-radius:10px;margin:10px 0;padding:0 14px}
details.more>summary{cursor:pointer;font-weight:700;font-size:1.0625rem;padding:12px 0;min-height:24px}
details.upd>summary{cursor:pointer;color:#1A56B8;font-weight:600;margin-top:6px;min-height:24px}
details.upd[open]{background:#F7F8FA;border-radius:8px;padding:6px}
.otop{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between}
.zgrid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px;margin-top:6px;text-align:center}
.zgrid span{background:#F3F4F6;border-radius:8px;padding:4px 2px;font-weight:700;font-size:0.8125rem!important;white-space:nowrap}
.zgrid small{display:block;font-weight:400;color:#5B6470;font-size:0.8125rem}
.zgrid .zmoved{background:#FDE7D2;color:#8A3F00}
.late-pill{background:#FDE2E1;color:#8E1B1B}
.otop form{margin:0}
.pdfx{display:inline-flex;align-items:center;min-height:40px;padding:0 14px;border:1px solid var(--brand-light);border-radius:999px;color:var(--brand-dark);background:var(--brand-light);font-weight:600;text-decoration:none;font-size:0.875rem;white-space:nowrap}
</style>
""", plan_rows=db().execute("SELECT * FROM plans WHERE site_id=? ORDER BY uploaded_at DESC, id DESC", (site_id,)).fetchall(),
        s=s, kp=kp, pct=pct, yellow_count=len(_yellow_rows(site_id)), status_rows=status_rows,
        followups=[t for t in open_now if t["follow_up_date"] and t["follow_up_date"] <= dt.date.today().isoformat()], site_image=site_image, aged_rows=aged_rows, topic_rows=topic_rows, top_topics=top_topics, is_admin=bool(current_contact() and current_contact()["is_admin"]), sclass=STATUS_CLASS, sort=sort, sched=sched, closure_ids=closure_ids, last=last, status_options=task_status_names(), weekdays=WEEKDAYS, open_t=open_t, info_t=info_t, done_t=done_t, sub_of=sub_of, seen=seen, linked=linked_map, mine_ids=mine_ids, people=site_people(site_id) if can_manage else [], fast_main=FAST_STATUSES, rowclass=lambda t: {0: "overdue", 1: "urgent", 9: "done"}.get(urgency(t), ""),
        untreated=untreated, returned_ids=returned_ids, untreated_n=untreated_n, defer_label=defer_label,
        site_stages=site_levels_stages(s)[1],
        land_txt=_dmy(s['land_date']), delivery_txt=_dmy(s['delivery_date']), months_strip=construction_months_strip(s['land_date'], s['months_total']),
        month_txt=construction_schedule(s["land_date"], s["months_total"])[1],
        end_txt=construction_schedule(s["land_date"], s["months_total"])[0] or "לא נקבע",
        latest=latest, latest_tasks=latest_tasks, latest_date=latest_date, closing_tasks=closing_tasks, now_txt=dt.datetime.now().strftime("%H:%M:%S"),
        attachments=task_attachments_map([t["id"] for t in latest_tasks]),
        attachable={t["id"] for t in latest_tasks if _can_edit_task_files(current_contact(), t)},
        open_attachments=task_attachments_map([t["id"] for t in open_t]),
        open_attachable={t["id"] for t in open_t if _can_edit_task_files(current_contact(), t)},
        can_manage=can_manage, week=week_targets(site_id) if can_manage else [], worker_first=worker_first, awaiting=awaiting, invoice_wanted=invoice_wanted, published_notice=published_notice, dash_tasks=dash_tasks, dash_limit=DASHBOARD_PIN_LIMIT,
        waiting=waiting, filter_links=filter_links, f=f, topic_open_n=len(in_topic),
        topic_rest=sorted((t for t in tasks if topic and topic_of.get(t["id"]) == topic and t["id"] not in {o["id"] for o in open_t}),
                          key=lambda t: (t["closed_at"] or t["created_at"] or "", t["id"]), reverse=True),
        f_label=next(lbl for k, lbl, _ in filters if k == f), all_url=url_for("site_view", site_id=site_id, f="all", topic=topic or None, sort=sort or None) + "#open-h", page_t=page_t, page_no=page_no, pages=pages, shown_n=len(shown_t), shown_sub_n=sum(len(sub_of.get(t["id"], [])) for t in shown_t),
        can_see_protocol=bool(latest) and may_open(me, site_id, "meeting_view"),
        kind_links=kind_links, work_kind=work_kind, kind_on=kind_on, comments=task_comments_map([t["id"] for t in open_t]), bundles=task_bundles(site_id),
        ball_cards=ball_cards, ball_more=BALL_CARDS_SHOWN, who=who, held=held, ball_led=BALL_LED,
        crit_seen=CRITICAL_SEEN, crit_merges=CRITICAL_MERGES, summaries=topic_summaries_latest(site_id),
        summaries_n=db().execute("SELECT COUNT(*) FROM topic_summaries WHERE site_id=?", (site_id,)).fetchone()[0],
        clear_who=url_for("site_view", site_id=site_id, f=f, sort=sort or None) + "#open-h",
        topic_cards=topic_cards, watch_cards=watch_cards, quiet_cards=quiet_cards, watch_more=WATCH_CARDS_SHOWN, topic=topic, topic_more=TOPIC_CARDS_SHOWN, unit=unit, unit_links=unit_links,
        clear_topic=url_for("site_view", site_id=site_id, f=f, sort=sort or None) + "#open-h",
        page_url=lambda n: url_for("site_view", site_id=site_id, f=f, topic=topic or None, sort=sort or None, page=n))


PROTOCOL_STEPS = ["העלאת מסמך", "פענוח תוכן", "השוואה להיסטוריה", "בקרת קליטה", "אישור הפיקוח", "עדכון כלל המשתמשים"]
STEPPER_TPL = """<div class="stepper">{% for n in range(1, 7) %}<span class="step {% if n < active %}done{% elif n == active %}active{% endif %}">{{ n }}. {{ step_names[n-1] }}</span>{% endfor %}</div>"""


def delete_site_data(site_id):
    """Remove a site and every record that belongs to it. Child rows (by task) go first,
    while the tasks still exist; then rows that carry site_id; then the site itself."""
    d = db()
    tables = [r[0] for r in d.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
    for t in tables:
        cols = [r[1] for r in d.execute(f"PRAGMA table_info({t})").fetchall()]
        if "task_id" in cols and "site_id" not in cols:
            d.execute(f"DELETE FROM {t} WHERE task_id IN (SELECT id FROM tasks WHERE site_id=?)", (site_id,))
    for t in tables:
        cols = [r[1] for r in d.execute(f"PRAGMA table_info({t})").fetchall()]
        if t != "sites" and "site_id" in cols:
            d.execute(f"DELETE FROM {t} WHERE site_id=?", (site_id,))
    d.execute("DELETE FROM sites WHERE id=?", (site_id,))
    d.commit()


@app.route("/admin")
def admin_overview():
    """General administration: every site, its figures, deletion requests and users with a login."""
    if not current_contact()["is_admin"]:
        abort(403)
    rows = []
    for s_row in db().execute("SELECT * FROM sites ORDER BY id").fetchall():
        kp = site_open_closed(s_row["id"])
        total = kp["open"] + kp["closed"]
        meetings = db().execute("SELECT COUNT(*) FROM meetings WHERE site_id=? AND status='published'",
                                (s_row["id"],)).fetchone()[0]
        rows.append({"s": s_row, "kp": kp, "pct": round(100 * kp["closed"] / total) if total else 0, "meetings": meetings})
    users = db().execute("SELECT first_name, last_name, email FROM contacts WHERE password_hash IS NOT NULL ORDER BY email").fetchall()
    mail_senders = db().execute("SELECT email FROM mail_senders ORDER BY email").fetchall()
    mail_inbox = db().execute("SELECT * FROM mail_inbox ORDER BY id DESC LIMIT 30").fetchall()
    sites_kw = db().execute("SELECT id, name, IFNULL(mail_keyword,'') AS kw FROM sites ORDER BY id").fetchall()
    pending = db().execute("SELECT r.*, s.name AS site_name FROM mail_review r LEFT JOIN sites s ON s.id=r.site_id "
                           "WHERE r.status='ממתין' ORDER BY r.id DESC").fetchall()
    # For a table that could not be read: its header cells, so the admin can map each column by hand.
    headers = {}
    for r in pending:
        cells = review_table_headers(r)
        if cells:
            headers[r["id"]] = cells
    field_labels = [(f, COLUMN_FIELD_LABELS[f]) for f in ("target", "update", "assignee", "task", "topic", "number")]
    counts = {"queue": db().execute("SELECT COUNT(*) FROM admin_queue WHERE COALESCE(status,'') IN ('', 'פתוח')").fetchone()[0],
              "weekly": db().execute("SELECT COUNT(*) FROM meetings WHERE kind='שבועית'").fetchone()[0]}
    hub = hub_groups(APP_HUB, current_contact(), None, counts)
    came, waiting = first_logins()
    return page("ניהול כללי", HUB_TPL + """
<div class="panel" id="first-logins">
<h3 style="margin:0 0 6px">כניסה ראשונה של משתמשים שהוזמנו{% if came|selectattr('fresh')|list %} <span style="display:inline-block;background:#E3F4EA;color:#1B5E20;border-radius:999px;padding:2px 10px;font-size:0.875rem">{% set nf = came|selectattr('fresh')|list|length %}{{ 'חדש אחד' if nf == 1 else nf ~ ' חדשים' }}</span>{% endif %}</h3>
{% if came %}<table class="cards"><tr><th>שם</th><th>אתרים</th><th>נכנס לראשונה</th><th>סיסמה</th></tr>
{% for u in came %}<tr{% if u['fresh'] %} style="background:#F1FAF4"{% endif %}><td data-label="שם"><b>{{ u['first_name'] or '' }} {{ u['last_name'] or '' }}</b>{% if u['fresh'] %} <span style="color:#1B5E20;font-size:0.8125rem">● חדש</span>{% endif %}<div class="note"><bdi>{{ u['email'] }}</bdi></div></td>
<td data-label="אתרים">{{ u['sites']|join(', ') }}</td>{% set t = u['first_login_at'] %}<td data-label="נכנס לראשונה">{{ t[8:10] }}.{{ t[5:7] }}.{{ t[2:4] }} {{ t[11:16] }}</td>
<td data-label="סיסמה">{{ 'עוד לא בחר סיסמה משלו' if u['pw_temp'] else '✓ בחר סיסמה' }}</td></tr>{% endfor %}</table>
{% else %}<p class="note" style="margin:0">אף משתמש שהוזמן לא נכנס לראשונה ב-30 הימים האחרונים.</p>{% endif %}
{% if waiting %}<p class="note" style="margin:10px 0 0"><b>הוזמנו וטרם נכנסו ({{ waiting|length }}):</b> {% for u in waiting %}{{ u['first_name'] or '' }} {{ u['last_name'] or '' }}{% if u['sites'] %} ({{ u['sites']|join(', ') }}){% endif %}{{ ', ' if not loop.last }}{% endfor %}</p>{% endif %}
</div>
{% set bad = store.in_code or store.missing_images or store.missing_attachments or store.missing_reviews %}
<div style="border:2px solid {{ '#C62828' if bad else '#2E7D32' }};background:{{ '#FFEBEE' if bad else '#E8F5E9' }};color:{{ '#B71C1C' if bad else '#1B5E20' }};border-radius:10px;padding:10px 14px;margin:8px 0;font-size:0.9375rem">
<b style="font-size:1.0625rem">{{ '⚠' if bad else '✓' }} שמירת תמונות וקבצים: {{ 'יש בעיה' if bad else 'תקין' }}</b><br>
{% if store.in_code %}התמונות נשמרות בתוך תיקיית הקוד ונמחקות בכל עדכון גרסה. יש לחבר דיסק קבוע ב-Render ולשים עליו את מסד הנתונים.
{% else %}התמונות נשמרות ליד מסד הנתונים.{% endif %}
תמונות מפרוטוקולים: {{ store.images }}{% if store.missing_images %} (<b>{{ store.missing_images }} חסרות בדיסק</b>){% endif %} ·
קבצים מצורפים: {{ store.attachments }}{% if store.missing_attachments %} (<b>{{ store.missing_attachments }} חסרים בדיסק</b>){% endif %}{% if store.missing_reviews %} · <b>{{ store.missing_reviews }} קבצים שממתינים לבדיקה חסרים בדיסק</b> (יש להעלות אותם שוב ולבחור "התעלם"){% endif %}
{% if store.missing_images or store.missing_attachments %}<br>תמונה חסרה חוזרת רק בהעלאה מחדש של הפרוטוקול שלה.{% endif %}</div>
<h3>אתרים</h3>
<p class="note">דף זה משותף לכל האתרים, ולכן מופיעים בו כולם. כל אתר מנוהל בנפרד. "ניהול אתר" פותח את כל המסכים של אותו אתר: קליטה, המשכיות, אנשים ודוחות.</p>
<table class="cards"><tr><th>אתר</th><th>פתוחות</th><th>נסגרו</th><th>אחוז סגירה</th><th>פרוטוקולים שפורסמו</th><th>מחיקה</th></tr>
{% for r in rows %}<tr><td data-label="אתר"><a href="{{ url_for('site_view', site_id=r['s']['id']) }}">{{ r['s']['name'] }}</a> · <a href="{{ url_for('site_manage', site_id=r['s']['id']) }}">ניהול אתר</a> <form method="post" action="{{ url_for('admin_site_rename', site_id=r['s']['id']) }}" style="margin-top:4px"><input name="name" value="{{ r['s']['name'] }}" maxlength="60" required style="width:70%"><button>שנה שם</button></form></td>
<td data-label="פתוחות">{{ r['kp']['open'] }}</td><td data-label="נסגרו">{{ r['kp']['closed'] }}</td><td data-label="אחוז סגירה">{{ r['pct'] }}%</td><td data-label="פרוטוקולים">{{ r['meetings'] }}</td>
<td data-label="מחיקה"><form method="post" action="{{ url_for('admin_site_delete_request', site_id=r['s']['id']) }}" onsubmit="return confirm('לשלוח בקשת מחיקה לאישור? האתר יימחק רק לאחר אישור בקישור שיישלח לבעל הפרויקט.')"><button>בקשת מחיקה</button></form></td></tr>{% endfor %}</table>
<h3>משתמשים עם גישת מנהל</h3>
<p class="note">{{ users|length }} משתמשים עם חשבון במערכת.</p>
<table class="cards"><tr><th>שם</th><th>דוא"ל</th></tr>{% for u in users %}<tr><td data-label="שם">{{ u['first_name'] or '' }} {{ u['last_name'] or '' }}</td><td data-label='דוא"ל'>{{ u['email'] }}</td></tr>{% endfor %}</table>
<h3>קליטת פרוטוקולים במייל</h3>
<p class="note">פרוטוקול שמתקבל במייל נכנס כטיוטה, ותאשר אותו מהמסך לפני הפרסום.</p>
<form method="post" action="{{ url_for('mail_poll_now') }}" style="margin:6px 0"><button>בדוק קליטה עכשיו</button></form>
<h4>הרשאות לפי תפקיד, לכל אתר</h4>
{% for s in sites_kw %}<p><a href="{{ url_for('site_role_permissions', site_id=s['id']) }}">{{ s['name'] }}</a></p>{% endfor %}
<h4>שולחים מאושרים</h4>
<table>{% for e in mail_senders %}<tr><td>{{ e['email'] }}</td><td><form method="post" action="{{ url_for('mail_admin_update') }}"><input type="hidden" name="action" value="del_sender"><input type="hidden" name="email" value="{{ e['email'] }}"><button>הסר</button></form></td></tr>{% endfor %}</table>
<form method="post" action="{{ url_for('mail_admin_update') }}"><input type="hidden" name="action" value="add_sender"><input name="email" placeholder="כתובת דוא&quot;ל" required> <button>הוסף שולח</button></form>
<h4>זיהוי האתר לפי נושא המייל</h4>
<p class="note">מייל משויך לאתר כשנושא המייל מכיל את שם האתר או את מילת המפתח שלו. מילת מפתח נדרשת רק כשהשם נכתב בנושא אחרת (למשל בקיצור). מייל שמתאים ליותר מאתר אחד נעצר לבדיקה.</p>
{% for s in sites_kw %}<form method="post" action="{{ url_for('mail_admin_update') }}" style="margin:4px 0"><input type="hidden" name="action" value="set_keyword"><input type="hidden" name="site_id" value="{{ s['id'] }}">{{ s['name'] }}: <input name="keyword" value="{{ s['kw'] }}" placeholder="לא חובה"> <button>שמור</button></form>{% endfor %}
<h4 id="pending-h">ממתין לבדיקה ({{ pending|length }})</h4>
<p class="note">קבצים שהקליטה לא החליטה לגביהם לבד: שולח לא מאושר, אתר או סוג לא מזוהים, או סיכום שכבר נקלט לאותו תאריך. בחר את האתר והסוג, ואז קלוט.</p>
{% for r in pending %}
<div style="border:1px solid #ccc;padding:8px;margin:6px 0">
<div><b><bdi class="fname">{{ r['filename'] }}</bdi></b> · {{ r['subject'] or '' }} · {{ r['sender'] or '' }}</div>
<div class="note">{{ r['reason'] }} · {{ r['received'] or '' }} · {{ r['site_name'] or 'אתר לא ידוע' }} · {{ r['kind'] or 'סוג לא ידוע' }}</div>
<div style="font-weight:600;color:#1B4F8C;margin:4px 0">← {{ held_advice(r) }}</div>
{% if review_file_missing(r) %}<p style="color:#B71C1C;font-weight:600;margin:4px 0">הקובץ כבר לא שמור בשרת (נמחק בעדכון גרסה). יש להעלות אותו שוב וללחוץ "התעלם" כאן.</p>{% endif %}
<form method="post" action="{{ url_for('mail_review_ingest', review_id=r['id']) }}">
{% if r['id'] in headers %}<div class="note">הטבלה בקובץ לא זוהתה. בחר לכל עמודה מה היא מכילה (העמודות לפי הסדר בקובץ):</div>
{% for h in headers[r['id']] %}<span style="margin-left:8px">עמודה {{ loop.index }} ({{ h[:24] }}): <select name="col_{{ loop.index0 }}"><option value="">להתעלם</option>{% for f, lbl in field_labels %}<option value="{{ f }}">{{ lbl }}</option>{% endfor %}</select></span>
{% endfor %}<br>{% endif %}
אתר: <select name="site_id" required><option value="" {% if not r['site_id'] %}selected{% endif %}>בחר אתר</option>{% for s in sites_kw %}<option value="{{ s['id'] }}" {% if s['id']==r['site_id'] %}selected{% endif %}>{{ s['name'] }}</option>{% endfor %}</select>
סוג: <select name="kind">{% for k in ['ביצוע', 'תכנון להיתר', 'שימור', 'סופרפוזיציה'] %}<option value="{{ k }}" {% if (r['kind'] or 'ביצוע') in ([k, 'שבועית'] if k == 'ביצוע' else [k]) %}selected{% endif %}>{{ 'ביצוע / שבועית' if k == 'ביצוע' else k }}</option>{% endfor %}</select>
{{ review_date_field(r) }}
<p style="margin:8px 0 4px">{% if needs_mapping(r) %}<a href="{{ url_for('review_columns', review_id=r['id']) }}" class="primary" style="padding:8px 12px;border-radius:8px;text-decoration:none">מיפוי עמודות</a> {% endif %}<button name="mode" value="open" class="primary">פתח ובדוק</button>
<button formaction="{{ url_for('mail_review_dismiss', review_id=r['id']) }}" formnovalidate class="secondary">התעלם</button></p>
<details><summary class="note" style="cursor:pointer">עוד אפשרויות</summary>
<p style="margin:6px 0"><button name="mode" value="keep_both" class="secondary">קלוט</button> <span class="note">שמירה כטיוטה בלי לפתוח אותה</span></p>
<p style="margin:6px 0"><button name="mode" value="replace" class="secondary">קלוט והחלף טיוטה קיימת</button> <span class="note">גרסה מתוקנת: מחליפה טיוטה קודמת של אותו תאריך</span></p></details>
</form>
</div>
{% else %}<p class="note">אין פריטים הממתינים לבדיקה.</p>{% endfor %}
<h4>מיילים אחרונים</h4>
<table class="cards"><tr><th>התקבל</th><th>שולח</th><th>נושא</th><th>סטטוס</th></tr>{% for m in mail_inbox %}<tr><td data-label="התקבל">{{ m['received'] }}</td><td data-label="שולח">{{ m['sender'] }}</td><td data-label="נושא">{{ m['subject'] }}</td><td data-label="סטטוס">{{ m['status'] }}</td></tr>{% else %}<tr><td colspan="4">אין עדיין</td></tr>{% endfor %}</table>
""", store=storage_status(), came=came, waiting=waiting, rows=rows, users=users, mail_senders=mail_senders, mail_inbox=mail_inbox, sites_kw=sites_kw, pending=pending,
        headers=headers, field_labels=field_labels, url_for=url_for, hub=hub)


def _save_review(meta, site_id, kind, reason, filename, pdf_bytes, recipients="", date_options=None):
    """Keeps a mail attachment that could not be taken automatically, for the admin to decide.
    The file is stored under UPLOAD_DIR so it can be ingested later.
    date_options: [(dd.mm.yy, where it was found)] when the dates disagree, offered as choices in review."""
    meta = meta or {}
    cur = db().execute(
        "INSERT INTO mail_review(message_id, received, sender, subject, site_id, kind, reason, filename, recipients, status, "
        "date_options) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (meta.get("message_id"), meta.get("received"), meta.get("sender"), meta.get("subject"),
         site_id, kind, reason, filename, recipients or None, "ממתין",
         json.dumps(date_options, ensure_ascii=False) if date_options else None))
    rid = cur.lastrowid
    folder = os.path.join(UPLOAD_DIR, "mail_review")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{rid}.pdf")
    with open(path, "wb") as fh:
        fh.write(pdf_bytes or b"")
    db().execute("UPDATE mail_review SET file_path=? WHERE id=?", (path, rid))
    return rid


def review_table_headers(r):
    """The header cells of a kept file whose table could not be read, for mapping its columns by hand.
    Reading a PDF is slow, so it is read once and the result is kept with the item."""
    if not (r["reason"] or "").startswith("תבנית טבלה לא מזוהה"):
        return []
    if r["table_headers"] is not None:
        return json.loads(r["table_headers"])
    path = upload_file(r["file_path"])
    if path is None:
        return []  # the file is gone; the page says so, and nothing is kept so it is checked again if it returns
    try:
        _rows, unknown = extract_rows_checked(path)
    except Exception:  # an unreadable stored file must not break the whole admin page
        unknown = []
    cells = [fix_visual(c or "") for c in unknown[0]] if unknown else []
    db().execute("UPDATE mail_review SET table_headers=? WHERE id=?", (json.dumps(cells, ensure_ascii=False), r["id"]))
    db().commit()
    return cells


NO_DATE_REASON = "לא נמצא תאריך פגישה"
LOOSE_FILE_DATE = re.compile(r"(\d+)\.(\d{1,2})\.(\d{4}|\d{2})(?!\d)")


def suggest_day(name):
    """A meeting date guessed from a file name, as dd/mm/yy for a date box, or ''. Looser than date_from_filename:
    '204.11.25' gives 04/11/25 (a number written right before the date). Only ever offered, never applied."""
    for m in LOOSE_FILE_DATE.finditer(name or ""):
        day, month, year = int(m.group(1)[-2:]), int(m.group(2)), int(m.group(3)[-2:])
        try:
            return dt.date(2000 + year, month, day).strftime("%d/%m/%y")
        except ValueError:
            continue
    return ""


# What to do with a held file, by why it was held (the reason's opening words).
HELD_ADVICE = [
    (NO_DATE_REASON, "כתבו את תאריך הפגישה ולחצו 'פתח ובדוק'. אם זה לא סיכום פגישה, לחצו 'התעלם'."),
    ("קובץ זהה כבר נקלט", "הקובץ כבר במערכת. לחצו 'התעלם'."),
    ("כבר יש סיכום אחר לאותו תאריך", "אם זו פגישה נוספת באותו יום (למשל פגישת תיאום אחרת), לחצו 'פתח ובדוק' "
                                      "או 'קלוט': שני הסיכומים יישמרו. אם זו גרסה מתוקנת של אותו סיכום, "
                                      "בחרו ב'עוד אפשרויות' את 'קלוט והחלף טיוטה קיימת'."),
    ("לא נמצאו שורות בקובץ", "הטבלה בקובץ לא נקראה. לחצו 'מיפוי עמודות' ואמרו מה כל עמודה. "
                             "אם זה לא סיכום פגישה (למשל אישור יציקה), לחצו 'התעלם'."),
    ("תבנית טבלה לא מזוהה", "לחצו 'מיפוי עמודות' ובחרו לכל עמודה מה היא מכילה."),
    ("התאריך בשם הקובץ שונה", "בחרו את התאריך הנכון ולחצו 'פתח ובדוק'."),
    ("מייל בלי קובץ PDF", "אין כאן קובץ לקלוט. לחצו 'התעלם'."),
]


def held_advice(r):
    """One line saying what to do with a held file."""
    reason = r["reason"] or ""
    for start, text in HELD_ADVICE:
        if reason.startswith(start):
            return text
    return "בחרו אתר וסוג ולחצו 'פתח ובדוק'. אם זה לא סיכום פגישה, לחצו 'התעלם'."


app.jinja_env.globals["held_advice"] = held_advice


def review_date_field(r):
    """The date part of a review form. When the file's dates disagree: one choice per date found (file name
    first) and a box for another date; when the file gives no date: a required box, filled with a date guessed
    from the file name; otherwise a box for a date the file does not give."""
    options = json.loads(r["date_options"]) if r["date_options"] else []
    if not options and (r["reason"] or "").startswith(NO_DATE_REASON):
        return Markup(f'<label style="font-weight:600">תאריך הפגישה: <input name="date" required value="{escape(suggest_day(r["filename"]))}" '
                      f'placeholder="dd/mm/yy" style="width:110px"></label>')
    if not options:
        return Markup('תאריך פגישה (אם לא נמצא בקובץ): <input name="date" placeholder="dd/mm/yy" style="width:110px">')
    parts = ['<fieldset style="border:1px solid var(--brand);border-radius:6px;padding:6px 10px;margin:6px 0">'
             '<legend style="color:var(--brand);font-weight:bold">באיזה תאריך הפגישה?</legend>']
    for i, (day, where) in enumerate(options):
        parts.append(f'<label style="margin-left:14px"><input type="radio" name="date" value="{escape(day)}"'
                     f'{" checked" if i == 0 else ""}> {escape(day)} <span class="note">({escape(where)})</span></label>')
    parts.append('<label>תאריך אחר: <input name="date_other" placeholder="dd/mm/yy" style="width:110px"></label>'
                 '<div class="note">הקובץ כולו יישמר כפרוטוקול אחד בתאריך שנבחר.</div></fieldset>')
    return Markup("".join(parts))


app.jinja_env.globals["review_date_field"] = review_date_field


def protocol_title(m):
    """A protocol's title line: the one kept (the mail subject, or as edited), else its file name without .pdf."""
    keys = m.keys() if hasattr(m, "keys") else []
    title = (m["title"] if "title" in keys else None) or ""
    return title.strip() or os.path.splitext(m["source_name"] or "")[0]


app.jinja_env.globals["protocol_title"] = protocol_title


def _normalize_day(text):
    """A typed date (dd/mm/yy, dd.mm.yy, dd/mm/yyyy) as dd.mm.yy, or None if it is not a real date."""
    m = re.fullmatch(r"\s*(\d{1,2})[./-](\d{1,2})[./-](\d{2}|\d{4})\s*", text or "")
    if not m:
        return None
    yy = m.group(3)[-2:]
    try:
        dt.date(2000 + int(yy), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None
    return f"{int(m.group(1)):02d}.{int(m.group(2)):02d}.{yy}"


def _ingest_pdf(site_id, pdf_bytes, filename, kind="ביצוע", recipients="", meta=None, mode="review",
                fallback_date=None, layout=None, force_date=None):
    """Same steps as the manual upload: split by date, store one draft per date.
    recipients: the mail's To and Cc as text ('אל: ...; עותק: ...'), empty for manual uploads.
    mode: 'review' (a date already taken goes to the review queue), 'replace' (existing drafts for that
    date are replaced), 'keep_both' (insert anyway).
    fallback_date: a date (dd.mm.yy) the admin typed; used only when the file gives no date.
    A file with no rows, or with a row that has no date, is never saved as a draft: it goes to review."""
    tmp = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    tmp.write(pdf_bytes)
    tmp.close()
    try:
        return _ingest_pdf_at(tmp.name, site_id, pdf_bytes, filename, kind, recipients, meta, mode,
                              fallback_date, layout, force_date)
    finally:
        try:
            os.unlink(tmp.name)  # the original is kept elsewhere (keep_original_pdf); the temp copy goes
        except OSError:
            pass


def _ingest_pdf_at(tmp_path, site_id, pdf_bytes, filename, kind, recipients, meta, mode,
                   fallback_date, layout, force_date):
    rows = extract_rows(tmp_path, image_dir=os.path.join(UPLOAD_DIR, "protocol_images", str(site_id)), layout=layout)
    if not rows and layout is None:
        saved = saved_column_layout(site_id, tmp_path)  # a table of this shape was mapped once on this site
        if saved:
            layout = saved
            rows = extract_rows(tmp_path, layout=saved)
            _log_intake(site_id, "מיפוי עמודות שמור", f"{filename}: נקרא לפי המיפוי השמור ({len(rows)} שורות)")
    kind = norm_kind(kind)
    group = kind_group(kind)
    kmarks = ",".join("?" * len(group))
    named = date_from_filename(filename)
    if force_date:
        # the date a person chose in review: the whole file is one protocol of that date
        for r in rows:
            r["meeting_date"] = force_date
    elif named and rows:
        # A file named with a date is one protocol of that date, when the file agrees: its latest date is
        # that date, or it prints none. Otherwise the intake stops here and a person chooses the date.
        inner = {parse_date(r.get("meeting_date")) for r in rows if r.get("meeting_date")} - {None}
        if inner and max(inner) != named:
            options = [(_ddmmyy(named), "לפי שם הקובץ")] + [(_ddmmyy(d), "מתוך הקובץ") for d in sorted(inner, reverse=True)]
            _save_review(meta, site_id, kind,
                         f"התאריך בשם הקובץ ({_ddmmyy(named)}) שונה מהתאריך בתוך הקובץ "
                         f"({', '.join(_ddmmyy(d) for d in sorted(inner, reverse=True))}): יש לבחור תאריך",
                         filename, pdf_bytes, recipients, date_options=options)
            _log_intake(site_id, "תאריך לא תואם", f"{filename}: נשמר לבדיקה עד שייבחר תאריך")
            return []
        named_txt = _ddmmyy(named)
        for r in rows:
            r["meeting_date"] = named_txt
    for r in rows:
        if not r.get("meeting_date") and fallback_date:
            r["meeting_date"] = fallback_date
    if not rows:
        # A table whose columns could not be read is not silently empty: the admin maps its columns in review.
        _rows, unknown = extract_rows_checked(tmp_path, layout=layout)
        reason = "תבנית טבלה לא מזוהה: יש למפות את העמודות" if unknown else "לא נמצאו שורות בקובץ"
        _save_review(meta, site_id, kind, reason, filename, pdf_bytes, recipients)
        return []
    if any(not r.get("meeting_date") for r in rows):
        _save_review(meta, site_id, kind, "לא נמצא תאריך פגישה בקובץ או בשם הקובץ", filename, pdf_bytes, recipients)
        return []
    groups = list(split_rows_by_date(rows))
    if mode == "review":
        # A date that already has a meeting of this site and kind is not decided here: the whole file
        # goes to the review queue, and the admin chooses (replace, keep both, or dismiss).
        for day, _group in groups:
            # Several summaries of one date are normal (planning meetings): only the same file again is a duplicate.
            same = db().execute(f"SELECT 1 FROM meetings WHERE site_id=? AND kind IN ({kmarks}) AND meeting_date IS ? AND source_name=?",
                                (site_id, *group, day, filename)).fetchone()
            if same:
                _save_review(meta, site_id, kind, "קובץ זהה כבר נקלט לאותו תאריך", filename, pdf_bytes, recipients)
                return []
    ids = []
    for day, group in groups:
        if mode == "replace":
            # Only drafts are replaced. A published meeting is never changed by a mail.
            # only the draft of this same file: other summaries of that day stay
            db().execute(f"DELETE FROM meetings WHERE site_id=? AND kind IN ({kmarks}) AND meeting_date IS ? AND status='draft' AND source_name=?",
                         (site_id, *group, day, filename))
        cur = db().execute(
            "INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, recipients, title) VALUES (?,?,?,?,?,?,?)",
            (site_id, kind, filename, json.dumps(group, ensure_ascii=False), day, recipients or None,
             (meta or {}).get("subject") or os.path.splitext(filename or "")[0]))
        keep_original_pdf(site_id, cur.lastrowid, pdf_bytes)
        ids.append(cur.lastrowid)
    return ids


# ---------- intake queue: many protocols are kept at once and read one by one in the background ----------
INTAKE_STALE_MINUTES = 30   # a job "working" longer than this was cut off (a restart or a deploy)
INTAKE_MAX_ATTEMPTS = 3     # after this many cut-off tries the job is marked failed
INTAKE_SHOW_DAYS = 2        # finished jobs stay listed on the protocols page this long
INTAKE_STATUS = {"waiting": "ממתין בתור", "working": "בקליטה עכשיו", "done": "נקלט", "review": "נשמר לבדיקה",
                 "failed": "נכשל"}
_intake_lock = threading.Lock()
_intake_thread = None


def enqueue_protocol(site_id, kind, filename, data, who=""):
    """Keeps one uploaded file and lists it in the queue. Nothing is read yet; the caller commits."""
    folder = os.path.join(UPLOAD_DIR, "intake_queue", str(site_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, uuid.uuid4().hex + ".pdf")
    with open(path, "wb") as out:
        out.write(data)
    cur = db().execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status, attempts, created_at, created_by) "
                       "VALUES (?,?,?,?, 'waiting', 0, ?, ?)",
                       (site_id, kind, filename, path, dt.datetime.now().isoformat(timespec="seconds"), who))
    _log_intake(site_id, "העלאה לתור", f"{filename} ({kind}): ממתין לקליטה")
    return cur.lastrowid


def _claim_intake_job():
    """The next waiting job, marked as working, or None. Only one job is read at a time, in upload order."""
    d = db()
    now = dt.datetime.now()
    stale = (now - dt.timedelta(minutes=INTAKE_STALE_MINUTES)).isoformat(timespec="seconds")
    d.execute("UPDATE intake_jobs SET status='failed', finished_at=?, result='הקליטה נקטעה כמה פעמים. אפשר לנסות שוב' "
              "WHERE status='working' AND started_at<? AND attempts>=?", (now.isoformat(timespec="seconds"), stale, INTAKE_MAX_ATTEMPTS))
    d.execute("UPDATE intake_jobs SET status='waiting' WHERE status='working' AND started_at<?", (stale,))
    cur = d.execute("UPDATE intake_jobs SET status='working', started_at=?, attempts=attempts+1 "
                    "WHERE id=(SELECT id FROM intake_jobs WHERE status='waiting' ORDER BY id LIMIT 1) "
                    "AND NOT EXISTS (SELECT 1 FROM intake_jobs WHERE status='working')",
                    (now.isoformat(timespec="seconds"),))
    d.commit()
    if cur.rowcount != 1:
        return None
    return d.execute("SELECT * FROM intake_jobs WHERE status='working' ORDER BY id LIMIT 1").fetchone()


def _finish_intake_job(job_id, status, result, meeting_ids=()):
    db().execute("UPDATE intake_jobs SET status=?, result=?, meeting_ids=?, finished_at=? WHERE id=?",
                 (status, result, ",".join(str(i) for i in meeting_ids) or None,
                  dt.datetime.now().isoformat(timespec="seconds"), job_id))
    db().commit()


def _run_intake_job(job):
    """Reads one queued file with the same rules as a single upload (a date already taken goes to review)."""
    try:
        with open(upload_file(job["path"]) or job["path"], "rb") as f:
            data = f.read()
    except OSError:
        _finish_intake_job(job["id"], "failed", "הקובץ ששמור בתור לא נמצא. יש להעלות אותו שוב")
        return
    try:
        got = _ingest_pdf(job["site_id"], data, job["filename"], kind=job["kind"], recipients="", meta=None, mode="review")
        _log_intake(job["site_id"], "קליטה מהתור", f"{job['filename']} ({job['kind']}): " +
                    (f"נוצרו {len(got)} טיוטות" if got else "לא נוצרה טיוטה, נשמר לבדיקה"))
        db().commit()
    except Exception as e:  # one bad file must not stop the queue
        db().rollback()
        app.logger.exception("intake job %s failed", job["id"])
        _finish_intake_job(job["id"], "failed", "לא ניתן היה לקרוא את הקובץ (ייתכן שאינו PDF תקין). אפשר לנסות שוב "
                           "או לבדוק את הקובץ")
        return
    if got:
        _finish_intake_job(job["id"], "done", "נוצרה טיוטה אחת" if len(got) == 1 else f"נוצרו {len(got)} טיוטות", got)
    else:
        _finish_intake_job(job["id"], "review", "לא נוצרה טיוטה: הקובץ ממתין לבדיקה בתחתית הדף (למשל לבחירת תאריך)")
    try:
        os.unlink(job["path"])  # the original PDF is kept with its protocol (keep_original_pdf) or with the review
    except OSError:
        pass


def run_intake_jobs(max_jobs=None):
    """Reads waiting jobs one after another until none is left. Returns how many were read."""
    n = 0
    while max_jobs is None or n < max_jobs:
        with app.app_context():
            job = _claim_intake_job()
            if job is None:
                break
            _run_intake_job(job)
        n += 1
    return n


def kick_intake_worker():
    """Starts the background reader if it is not running. Called after an upload, from the protocols page
    and from the scheduled mail check, so a queue cut off by a restart goes on by itself.
    In tests the queue is read at once, in the same request."""
    global _intake_thread
    if app.config.get("TESTING") and not app.config.get("INTAKE_THREAD"):
        run_intake_jobs()
        return
    with _intake_lock:
        if _intake_thread is not None and _intake_thread.is_alive():
            return
        _intake_thread = threading.Thread(target=run_intake_jobs, name="intake-queue", daemon=True)
        _intake_thread.start()


def intake_jobs_of(site_id):
    """The site's jobs to show: everything not finished, and what finished in the last INTAKE_SHOW_DAYS days."""
    since = (dt.datetime.now() - dt.timedelta(days=INTAKE_SHOW_DAYS)).isoformat(timespec="seconds")
    rows = db().execute("SELECT * FROM intake_jobs WHERE site_id=? AND (status IN ('waiting','working','failed') "
                        "OR finished_at>=?) ORDER BY id", (site_id, since)).fetchall()
    return [{"id": r["id"], "filename": r["filename"], "kind": r["kind"], "status": r["status"],
             "label": INTAKE_STATUS.get(r["status"], r["status"]), "result": r["result"] or "",
             "created_at": (r["created_at"] or "").replace("T", " ")[:16],
             "position": None} for r in rows]


INTAKE_QUEUE_TPL = """{% if jobs %}<section id="intake" class="intake">
<h3>תור קליטה <span class="note" id="iq-sum">{% set act = jobs|selectattr('status', 'in', ['waiting', 'working'])|list %}{% if act %}{{ act|length }} קבצים בקליטה. הדף מתעדכן לבד, ואפשר להמשיך לעבוד.{% else %}הקליטה הסתיימה.{% endif %}</span></h3>
<table class="cards"><tr><th>קובץ</th><th>סוג</th><th>הועלה</th><th>מצב</th><th>תוצאה</th><th></th></tr>
{% for j in jobs %}<tr data-job="{{ j.id }}"><td data-label="קובץ"><bdi class="fname">{{ j.filename }}</bdi></td><td data-label="סוג">{{ j.kind }}</td>
<td data-label="הועלה">{{ j.created_at }}</td><td data-label="מצב"><span class="pill iq-{{ j.status }}">{{ j.label }}</span></td>
<td data-label="תוצאה" class="iq-res">{{ j.result }}{% if j.status == 'done' %} · <a href="{{ url_for('site_inbox', site_id=s['id']) }}">לתיבת ההחלטות</a>{% endif %}</td>
<td data-label="">{% if j.status == 'failed' %}<form method="post" action="{{ url_for('intake_retry', site_id=s['id'], job_id=j.id) }}" style="display:inline"><button>ניסיון חוזר</button></form> {% endif %}{% if j.status not in ['waiting', 'working'] %}<form method="post" action="{{ url_for('intake_remove', site_id=s['id'], job_id=j.id) }}" style="display:inline"><button class="secondary">הסרה מהרשימה</button></form>{% endif %}</td></tr>{% endfor %}</table>
<style>.intake .pill{white-space:nowrap}.iq-waiting{background:#ECEFF1;color:#37474F}.iq-working{background:#FFF3E0;color:#E65100}
.iq-done{background:#E8F5E9;color:#1B5E20}.iq-review{background:#FFF8E1;color:#795548}.iq-failed{background:#FFEBEE;color:#B71C1C}
@media (max-width:640px){.intake table.cards td::before{display:none}.intake table.cards td[data-label="סוג"],.intake table.cards td[data-label="הועלה"]{display:none}
.intake table.cards tr{display:grid;grid-template-columns:1fr auto;gap:2px 8px;padding:8px 10px}.intake td[data-label="קובץ"]{font-weight:600}
.intake table.cards tr:first-child{display:none}.intake td.iq-res,.intake td[data-label=""]{grid-column:1 / -1}.intake td.iq-res{font-size:0.875rem;color:#5B6470}}</style>
{% if act %}<script>
(function(){
  var url = {{ url_for('intake_status', site_id=s['id'])|tojson }};
  function tick(){
    fetch(url, {credentials: 'same-origin', headers: {'Accept': 'application/json'}}).then(function(r){ return r.json(); }).then(function(d){
      var missing = false;
      d.jobs.forEach(function(j){
        var row = document.querySelector('tr[data-job="' + j.id + '"]');
        if (!row) { missing = true; return; }
        var p = row.querySelector('.pill'); p.textContent = j.label; p.className = 'pill iq-' + j.status;
        row.querySelector('.iq-res').textContent = j.result;
      });
      // all read: load the page once more, so the new drafts and the files kept for review show below
      if (!d.active || missing) { window.location.reload(); return; }
      document.getElementById('iq-sum').textContent = d.active + ' קבצים בקליטה. הדף מתעדכן לבד, ואפשר להמשיך לעבוד.';
      setTimeout(tick, 5000);
    }).catch(function(){ setTimeout(tick, 15000); });
  }
  setTimeout(tick, 4000);
})();
</script>{% endif %}
</section>{% endif %}
"""


@app.route("/sites/<int:site_id>/intake/enqueue", methods=["POST"])
def intake_enqueue(site_id):
    """Keeps the uploaded files in the queue (one or many) and answers at once; reading goes on in the background."""
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    kind = norm_kind(request.form.get("kind", "ביצוע"))
    if kind not in PROTOCOL_KINDS:
        abort(400)
    me = current_contact()
    who = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() if me else ""
    ids = []
    for f in request.files.getlist("file"):
        if f and f.filename:
            ids.append(enqueue_protocol(site_id, kind, os.path.basename(f.filename), f.read(), who))
    if not ids:
        abort(400)
    db().commit()
    kick_intake_worker()
    if _wants_json():
        return jsonify(ok=True, ids=ids)
    flash(f"{len(ids)} קבצים נכנסו לתור הקליטה. אפשר להמשיך לעבוד; המצב של כל קובץ מופיע כאן.")
    return redirect(url_for("site_protocols", site_id=site_id) + "#intake")


@app.route("/sites/<int:site_id>/intake/status")
def intake_status(site_id):
    """The queue of this site, for the protocols page to refresh itself while files are being read."""
    jobs = intake_jobs_of(site_id)
    if any(j["status"] in ("waiting", "working") for j in jobs):
        kick_intake_worker()
        jobs = intake_jobs_of(site_id)
    return jsonify(jobs=jobs, active=sum(1 for j in jobs if j["status"] in ("waiting", "working")))


def _site_job(site_id, job_id):
    return db().execute("SELECT * FROM intake_jobs WHERE id=? AND site_id=?", (job_id, site_id)).fetchone() or abort(404)


@app.route("/sites/<int:site_id>/intake/<int:job_id>/retry", methods=["POST"])
def intake_retry(site_id, job_id):
    job = _site_job(site_id, job_id)
    if job["status"] != "failed":
        abort(400)
    db().execute("UPDATE intake_jobs SET status='waiting', attempts=0, result=NULL, started_at=NULL, finished_at=NULL "
                 "WHERE id=?", (job_id,))
    db().commit()
    kick_intake_worker()
    return redirect(url_for("site_protocols", site_id=site_id) + "#intake")


@app.route("/sites/<int:site_id>/intake/<int:job_id>/remove", methods=["POST"])
def intake_remove(site_id, job_id):
    """Removes a line from the list. A file still waiting or being read is not removed."""
    job = _site_job(site_id, job_id)
    if job["status"] in ("waiting", "working"):
        abort(400)
    try:
        os.unlink(job["path"])
    except OSError:
        pass
    db().execute("DELETE FROM intake_jobs WHERE id=?", (job_id,))
    db().commit()
    return redirect(url_for("site_protocols", site_id=site_id) + "#intake")


PROTOCOL_ORIGINAL_DAYS = 365  # the original PDF is kept one year (decided), then deleted


def keep_original_pdf(site_id, meeting_id, pdf_bytes):
    """Stores the original PDF of a protocol draft next to the upload folder, so it can be read later."""
    folder = os.path.join(UPLOAD_DIR, "protocol_originals", str(site_id))
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{meeting_id}.pdf")
    with open(path, "wb") as fh:
        fh.write(pdf_bytes or b"")
    db().execute("UPDATE meetings SET original_path=?, original_saved=? WHERE id=?",
                 (path, dt.date.today().isoformat(), meeting_id))
    return path


def purge_protocol_originals(today=None):
    """Deletes original PDFs kept longer than PROTOCOL_ORIGINAL_DAYS. The extracted rows stay.
    Returns how many files were removed."""
    today = today or dt.date.today()
    removed = 0
    rows = db().execute("SELECT id, site_id, original_path, original_saved FROM meetings "
                        "WHERE original_path IS NOT NULL AND original_saved IS NOT NULL").fetchall()
    for r in rows:
        saved = dt.date.fromisoformat(r["original_saved"])
        if (today - saved).days < PROTOCOL_ORIGINAL_DAYS:
            continue
        try:
            os.remove(r["original_path"])
        except FileNotFoundError:
            pass
        db().execute("UPDATE meetings SET original_path=NULL WHERE id=?", (r["id"],))
        _log_intake(r["site_id"], "מחיקת קובץ מקורי", f"פרוטוקול #{r['id']} נמחק אחרי שנה", meeting_id=r["id"])
        removed += 1
    db().commit()
    return removed


def _kind_from_subject(subject):
    """Meeting kind from the mail subject. A weekly summary is stored as 'ביצוע', the same kind as all the
    existing weekly protocols, so duplicates are recognised. 'שימור' stays its own kind. None when neither appears."""
    if "תכנון להיתר" in subject:  # early-stage planning meetings, before execution
        return "תכנון להיתר"
    if "שבועית" in subject:
        return "ביצוע"
    if "שימור" in subject:
        return "שימור"
    return None


def _mail_recipients(msg):
    """'אל: ...; עותק: ...' from the To and Cc headers of a message, decoded. Empty if neither is set."""
    from email.header import decode_header, make_header
    parts = []
    for header, label in (("To", "אל: "), ("Cc", "עותק: ")):
        raw = msg.get(header, "")
        if raw:
            parts.append(label + str(make_header(decode_header(raw))))
    return "; ".join(parts)


def mail_poll_once():
    """Reads unread mail from the protocol mailbox. Only trusted senders are taken, and only when the
    subject contains one site's name or mail keyword. Their PDFs become drafts. Every message is logged once."""
    import imaplib
    from email import message_from_bytes
    from email.utils import parseaddr
    from email.header import decode_header, make_header
    user = os.environ.get("GMAIL_USER")
    pw = os.environ.get("GMAIL_APP_PASSWORD")
    if not user or not pw:
        return {"error": "GMAIL_USER / GMAIL_APP_PASSWORD not set"}
    senders = {r["email"].lower() for r in db().execute("SELECT email FROM mail_senders").fetchall()}
    M = imaplib.IMAP4_SSL("imap.gmail.com")
    M.login(user, pw)
    M.select("INBOX")
    _, data = M.search(None, "UNSEEN")
    summary = []
    for num in data[0].split():
        _, msg_data = M.fetch(num, "(RFC822)")
        msg = message_from_bytes(msg_data[0][1])
        msg_id = (msg.get("Message-ID") or num.decode()).strip()
        # Claim the message first. The unique index on message_id makes the claim atomic, so two
        # runs at the same time cannot both process it.
        claim = db().execute(
            "INSERT OR IGNORE INTO mail_inbox(message_id, received, status) VALUES (?,?,?)",
            (msg_id, dt.datetime.now().isoformat(timespec="minutes"), "בעיבוד"))
        db().commit()
        if claim.rowcount == 0:
            M.store(num, "+FLAGS", "\\Seen")
            continue
        sender, subject, kind, recipients, pdfs = "", str(msg.get("Subject", "") or ""), None, "", []
        try:
            sender = parseaddr(msg.get("From", ""))[1].lower()
            subject = str(make_header(decode_header(msg.get("Subject", ""))))
            received = dt.datetime.now().isoformat(timespec="minutes")
            meta = {"message_id": msg_id, "received": received, "sender": sender, "subject": subject}
            recipients = _mail_recipients(msg)
            pdfs = []
            for part in msg.walk():
                fn = part.get_filename()
                if fn and fn.lower().endswith(".pdf"):
                    pdfs.append((str(make_header(decode_header(fn))), part.get_payload(decode=True)))
            site_id = None
            ids = []
            kind = _kind_from_subject(subject)
            # One rule for every intake path: the site's name or mail keyword, found inside the subject.
            # Two sites matching at once is never guessed: the mail goes to review.
            site, n_matches = site_for_subject(subject)
            if sender not in senders:
                reason = "שולח לא מאושר"
                for fn, data in pdfs:
                    _save_review(meta, None, kind, reason, fn, data, recipients)
                status = f"{reason}: נשמרו {len(pdfs)} קבצים לבדיקה" if pdfs else reason
            elif site is None:
                reason = "יותר מאתר אחד מתאים לנושא" if n_matches > 1 else "לא זוהה אתר לפי הנושא"
                for fn, data in pdfs:
                    _save_review(meta, None, kind, reason, fn, data, recipients)
                status = f"{reason}: נשמרו {len(pdfs)} קבצים לבדיקה" if pdfs else reason
            elif kind is None:
                site_id = site["id"]
                reason = "סוג הסיכום לא מזוהה לפי הנושא"
                for fn, data in pdfs:
                    _save_review(meta, site_id, None, reason, fn, data, recipients)
                status = f"{reason}: נשמרו {len(pdfs)} קבצים לבדיקה" if pdfs else reason
            elif not pdfs:
                # A mail from a known site without a PDF is kept for the admin, not only logged.
                site_id = site["id"]
                reason = "מייל בלי קובץ PDF מצורף"
                _save_review(meta, site_id, kind, reason, "", b"", recipients)
                status = reason + ": נשמר לבדיקה"
            else:
                site_id = site["id"]
                for fn, data in pdfs:
                    ids += _ingest_pdf(site_id, data, fn, kind=kind, recipients=recipients, meta=meta)
                status = f"נקלטו {len(ids)} טיוטות" if ids else "נשמר לבדיקה במסך האדמין"
            _log_intake(site_id, "קליטת מייל", f"{subject} | מ: {sender} | {status}")
            db().execute(
                "UPDATE mail_inbox SET sender=?, subject=?, site_id=?, status=? WHERE message_id=?",
                (sender, subject, site_id, status, msg_id))
            db().commit()
        except Exception as exc:
            # One bad message never stops the intake of the others. Its files are kept for the admin
            # with the error; if even that fails, the claim is released and the next run retries it.
            db().rollback()
            status = f"שגיאה בעיבוד: {type(exc).__name__}: {str(exc)[:200]}"
            try:
                for fn, data in pdfs:
                    _save_review({"message_id": msg_id, "received": dt.datetime.now().isoformat(timespec="minutes"),
                                  "sender": sender, "subject": subject},
                                 None, kind, status, fn, data, recipients)
                _log_intake(None, "שגיאה בקליטת מייל", f"{subject} | {status}")
                db().execute("UPDATE mail_inbox SET subject=?, status=? WHERE message_id=?", (subject, status, msg_id))
                db().commit()
            except Exception:
                db().rollback()
                db().execute("DELETE FROM mail_inbox WHERE message_id=? AND status='בעיבוד'", (msg_id,))
                db().commit()
                summary.append({"subject": subject, "status": status + " (ינוסה שוב)"})
                continue
        M.store(num, "+FLAGS", "\\Seen")
        summary.append({"subject": subject, "status": status})
    M.logout()
    return {"processed": len(summary), "items": summary}


@app.route("/mail/poll/<token>")
def mail_poll(token):
    import hmac
    expected = os.environ.get("MAIL_POLL_TOKEN", "")
    if not expected or not hmac.compare_digest(token.encode(), expected.encode()):
        abort(404)
    try:
        kick_intake_worker()  # the scheduled check also resumes a queue cut off by a restart
        return jsonify(mail_poll_once())
    except Exception as exc:
        # A failed run is written to the intake log, so the admin report shows that the check did not work.
        _log_intake(None, "שגיאת בדיקה תקופתית", str(exc)[:300])
        db().commit()
        return jsonify({"error": str(exc)}), 500


@app.route("/sites/<int:site_id>/role-permissions", methods=["GET", "POST"])
def site_role_permissions(site_id):
    """Administrator only (not in SECTION_OF): what each site role may view and change on this site."""
    if not current_contact()["is_admin"]:
        abort(403)
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    roles = list(ROLE_READ.keys()) + [r for r in ROLE_WRITE if r not in ROLE_READ]
    if request.method == "POST":
        rules = {}
        for role in roles:
            rules[role] = {
                "read": [k for k, _ in SECTION_LABELS if request.form.get(f"read|{role}|{k}")],
                "write": [k for k, _ in SECTION_LABELS if request.form.get(f"write|{role}|{k}")],
            }
        db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)",
                     (f"perm:{site_id}", json.dumps(rules, ensure_ascii=False)))
        db().commit()
        return redirect(url_for("site_role_permissions", site_id=site_id))
    current = site_role_rules(site_id)

    def checked(role, mode, key):
        rule = current.get(role)
        if rule is None:  # no rule for this site yet: show the default
            return key in role_sections(role, write=(mode == "write"))
        return key in rule.get(mode, [])

    return page("הרשאות לפי תפקיד - " + s["name"], """
<p><a href="{{ url_for('admin_overview') }}">חזרה לניהול</a></p>
<p class="note">מה כל תפקיד רואה ומשנה באתר הזה. תפקיד שלא נשמר לו שינוי מקבל את ברירת המחדל.</p>
<p class="note">בשלב הזה רק המפקח (ומנהל המערכת) עורכים. כל השאר רואים ומקבלים דוחות, ומי שמשימה מוטלת עליו יכול להוסיף לה הערה.</p>
<form method="post">
{% for role in roles %}<fieldset style="margin:8px 0"><legend><b>{{ role }}</b></legend>
{% for key, label in sections %}<div>{{ label }}: <label><input type="checkbox" name="read|{{ role }}|{{ key }}" {% if checked(role, 'read', key) %}checked{% endif %}> ראייה</label>
<label{% if role not in edit_roles %} title="כרגע רק המפקח עורך"{% endif %}><input type="checkbox" name="write|{{ role }}|{{ key }}" {% if checked(role, 'write', key) and role in edit_roles %}checked{% endif %}{% if role not in edit_roles %} disabled{% endif %}> עריכה</label></div>{% endfor %}
</fieldset>{% endfor %}
<button>שמירה</button>
</form>
""", s=s, roles=roles, sections=SECTION_LABELS, checked=checked, edit_roles=EDIT_ROLES)


# ---------- word and topic pairings: only the site's supervisor approves or separates ----------
EQUIV_KINDS = {"topic": "נושא", "word": "מילה", "sentence": "משפט"}
# action -> (status it leads to, statuses it may start from)
EQUIV_TRANSITIONS = {
    "approve": ("מאושר", {"ממתין", "הופרד", "נדחה"}),
    "reject": ("נדחה", {"ממתין"}),
    "separate": ("הופרד", {"מאושר"}),
}
EQUIV_ACTION_LABEL = {"approve": "אושר", "reject": "נדחה", "separate": "הופרד"}


def approved_equivalents(site_id, kind="topic"):
    """Variant -> canonical name, for approved pairs only: the shared list first, then the site's own pairs,
    which win on the same variant. Nothing else counts."""
    rows = db().execute(
        "SELECT variant, canonical FROM equivalences WHERE site_id IN (?,?) AND kind=? AND status='מאושר' "
        "ORDER BY site_id", (GENERAL_SITE_ID, site_id, kind)).fetchall()
    return {r["variant"]: r["canonical"] for r in rows}


def topic_pair_map(site_id):
    """Normalized approved variant -> canonical topic name (approved pairs only)."""
    return {task_hygiene.normalize_topic(v): c for v, c in approved_equivalents(site_id).items()}


def apply_topic_pairs(site_id, records):
    """Before any rule reads the topics: a record whose topic is an approved variant takes the canonical name.
    Only approved pairs change anything; similar pairs stay for the supervisor."""
    pairs = topic_pair_map(site_id)
    for r in records:
        key = task_hygiene.normalize_topic(r["topic"])
        if key in pairs:
            r["topic"] = pairs[key]
    return apply_word_pairs(site_id, records)


def apply_word_pairs(site_id, records):
    """Approved word pairs: each approved misspelled word in a task text is read as its canonical word,
    so tenant-change detection and exact repeats catch misspellings too. Nothing changes without approval."""
    words = approved_equivalents(site_id, kind="word")
    if not words:
        return records
    for r in records:
        r["text"] = " ".join(words.get(w, w) for w in (r["text"] or "").split())
    return records


def site_topics(site_id, tasks):
    """task id -> the topic it is counted under: the supervisor's topic if one was set, else the protocol's,
    read through the approved topic pairs."""
    reads = [{"id": t["id"], "topic": (t["topic_set"] if "topic_set" in t.keys() and t["topic_set"] else t["topic"]) or "",
              "text": t["text"] or ""} for t in tasks]
    apply_topic_pairs(site_id, reads)
    return {r["id"]: _topic_label(r) for r in reads}


TOPIC_MODEL_RECENT = 4  # "keeps coming back" = mentioned in at least 2 of the latest 4 protocols


@app.route("/sites/<int:site_id>/topic-model", methods=["GET", "POST"])
def topic_model_view(site_id):
    """Topic detection over every protocol of the site: proposals only, each approved by the supervisor.
    A topic set here is kept beside the protocol's own topic, which still identifies the task in later protocols."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    if not is_task_manager(me, site_id):
        abort(403)
    if request.method == "POST":
        action = "merge" if request.form.get("merge") else request.form.get("action")
        who = _contact_label(me)
        if action == "merge":
            # the checked tasks become one task: the oldest stays, the others join it with all their history
            ids = [int(x) for x in request.form.getlist("task") if x.isdigit()]
            rows = db().execute(f"SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND id IN ({','.join('?' * len(ids)) or 'NULL'})",
                                (site_id, *ids)).fetchall() if ids else []
            if len(rows) < 2:
                flash("לאיחוד צריך לסמן לפחות שתי משימות.")
            else:
                rows = sorted(rows, key=lambda t: (t["created_at"] or "9999", t["id"]))
                head, members = rows[0], [t["id"] for t in rows[1:]]
                merge_tasks(head["id"], members, f"איחוד ממסך זיהוי נושאים, על ידי {who}")
                db().commit()
                flash(f"{len(members)} משימות אוחדו אל {task_label(head, site_id)}, הוותיקה מביניהן. ההיסטוריה שלהן עברה אליה.")
        elif action == "set_topic":
            topic = (request.form.get("topic") or "").strip()
            ids = [int(x) for x in request.form.getlist("task") if x.isdigit()]
            done = 0
            for tid in ids:
                done += db().execute("UPDATE tasks SET topic_set=? WHERE id=? AND site_id=?", (topic or None, tid, site_id)).rowcount
            _log_intake(site_id, "סידור נושאים", f"{done} משימות שויכו לנושא {topic}, על ידי {who}")
            flash(f"{done} משימות שויכו לנושא \"{topic}\"")
        elif action == "set_each":
            done = 0
            for raw in request.form.getlist("task"):
                if not raw.isdigit():
                    continue
                topic = (request.form.get(f"topic_{raw}") or "").strip()
                if topic:
                    done += db().execute("UPDATE tasks SET topic_set=? WHERE id=? AND site_id=?", (topic, int(raw), site_id)).rowcount
            _log_intake(site_id, "סידור נושאים", f"נושא נקבע ל-{done} משימות ללא נושא, על ידי {who}")
            flash(f"נקבע נושא ל-{done} משימות")
        elif action == "pair":
            variant, canonical = (request.form.get("variant") or "").strip(), (request.form.get("canonical") or "").strip()
            if not variant or not canonical or variant == canonical:
                abort(400)
            now = dt.datetime.now().isoformat(timespec="minutes")
            db().execute("""INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_by, decided_at)
                            VALUES (?,'topic',?,?,'מאושר',?,?,?)
                            ON CONFLICT(site_id, kind, variant) DO UPDATE SET canonical=excluded.canonical,
                            status='מאושר', decided_by=excluded.decided_by, decided_at=excluded.decided_at""",
                         (site_id, variant, canonical, now, who, now))
            _log_intake(site_id, "צימוד", f"נוסף ואושר (נושא): {variant} ← {canonical}, על ידי {who}")
            flash(f"\"{variant}\" ייספר מעכשיו כ-\"{canonical}\"")
        elif action == "not_pair":
            variant, canonical = (request.form.get("variant") or "").strip(), (request.form.get("canonical") or "").strip()
            now = dt.datetime.now().isoformat(timespec="minutes")
            db().execute("""INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_by, decided_at)
                            VALUES (?,'topic',?,?,'נדחה',?,?,?) ON CONFLICT(site_id, kind, variant) DO NOTHING""",
                         (site_id, variant, canonical, now, who, now))
            flash("ההצעה הוסרה")
        elif action == "release":
            done = 0
            for raw in request.form.getlist("task"):
                if not raw.isdigit():
                    continue
                t = db().execute("SELECT status, parent_task_id FROM tasks WHERE id=? AND site_id=?", (int(raw), site_id)).fetchone()
                if t and t["parent_task_id"]:
                    db().execute("UPDATE tasks SET parent_task_id=NULL, parent_manual=1 WHERE id=?", (int(raw),))
                    log_task_status(int(raw), t["status"], f"שוחררה מתת-משימה (חיבור ללא קשר בנוסח), על ידי {who}")
                    done += 1
            _log_intake(site_id, "שחרור תתי-משימות", f"{done} תתי-משימות שוחררו למשימות עצמאיות, על ידי {who}")
            flash(f"{done} תתי-משימות שוחררו והן עכשיו משימות עצמאיות")
        elif action == "new_task":
            topic, text = (request.form.get("topic") or "").strip(), (request.form.get("text") or "").strip()
            if not text:
                abort(400)
            today = dt.date.today().isoformat()
            public, n = f"{today}#ה", 2
            while db().execute("SELECT 1 FROM tasks WHERE site_id=? AND public_no=?", (site_id, public)).fetchone():
                public, n = f"{today}#ה{n}", n + 1
            tid = db().execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, follow_up_date) VALUES (?,?,?,?,'פתוחה',?,?)",
                (site_id, public, topic, text, today, (dt.date.today() + dt.timedelta(days=30)).isoformat())).lastrowid
            log_task_status(tid, "פתוחה", f"נפתחה מהצעת זיהוי הנושאים, על ידי {who}")
            _log_intake(site_id, "משימה חדשה מהצעה", f"{topic}: {text[:80]}, על ידי {who}")
            flash(f"נפתחה משימה חדשה בנושא \"{topic}\"")
        else:
            abort(400)
        db().commit()
        return redirect(url_for("topic_model_view", site_id=site_id) + "#" + (request.form.get("back") or ""))
    rows = db().execute("SELECT * FROM tasks WHERE site_id=? AND status != 'בוטלה'", (site_id,)).fetchall()
    topic_of = site_topics(site_id, rows)
    open_names = set(task_status_names("open"))
    tasks = [{"id": t["id"], "topic": "" if topic_of[t["id"]] == topic_model.NO_TOPIC else topic_of[t["id"]],
              "text": t["text"] or "", "open": t["status"] in open_names} for t in rows]
    by_id = {t["id"]: t for t in rows}
    model = topic_model.Model(tasks)
    known = [(r["variant"], r["canonical"]) for r in db().execute(
        "SELECT variant, canonical FROM equivalences WHERE site_id IN (?,?) AND kind='topic'", (GENERAL_SITE_ID, site_id))]
    recent = [r[0] for r in db().execute(
        "SELECT id FROM meetings WHERE site_id=? AND status='published' ORDER BY meeting_date DESC, id DESC LIMIT ?",
        (site_id, TOPIC_MODEL_RECENT))]
    occ = []
    pairs = topic_pair_map(site_id)
    for r in db().execute(
            "SELECT o.meeting_id, o.task_id, o.topic, o.text FROM task_occurrences o WHERE o.meeting_id IN (%s)"
            % ",".join("?" * len(recent) or "0"), recent).fetchall() if recent else []:
        name = topic_of.get(r["task_id"]) or pairs.get(task_hygiene.normalize_topic(r["topic"]), r["topic"])
        occ.append((r["meeting_id"], name, r["text"]))
    open_by_topic = Counter(topic_of[t["id"]] for t in rows if t["status"] in open_names)
    splits = model.split_proposals()
    untopiced = model.untopiced_proposals()
    spelling = model.spelling_proposals(known)
    new_tasks = topic_model.new_task_proposals(occ, open_by_topic, recent)
    all_topics = sorted(model.topic_words)
    # sub-tasks linked automatically whose wording shares little with their head task
    loose = []
    for c in rows:
        if c["parent_task_id"] and not c["parent_manual"] and c["parent_task_id"] in by_id:
            head = by_id[c["parent_task_id"]]
            sim = task_hygiene.similarity(head["text"] or "", c["text"] or "")
            if sim < SUBTASK_MIN_SIMILARITY:
                loose.append({"c": c, "head": head, "sim": round(100 * sim)})
    loose.sort(key=lambda x: (x["head"]["id"], x["sim"]))
    return page("זיהוי נושאים", """
<p class="note">ההצעות מחושבות מכל הפרוטוקולים של האתר, לפי מילים וצירופים שחוזרים בנוסח המשימות. שום דבר לא משתנה בלי אישור שלך.
נושא שנקבע כאן נשמר ליד הנושא שבפרוטוקול: הוא קובע את כרטיסי הנושאים והסינון, והנושא המקורי ממשיך לזהות את המשימה בפרוטוקולים הבאים.</p>
<nav class="waiting tmnav">
<a href="#split"><b class="warm">{{ splits|length }}</b><span>נושאים גדולים לפירוק</span></a>
<a href="#none"><b class="warm">{{ untopiced|length }}</b><span>משימות בלי נושא עם הצעה</span></a>
<a href="#spell"><b class="warm">{{ spelling|length }}</b><span>נושאים שנכתבו אחרת</span></a>
<a href="#new"><b class="warm">{{ new_tasks|length }}</b><span>הצעות למשימות חדשות</span></a>
<a href="#loose"><b class="hot">{{ loose|length }}</b><span>תתי-משימות שחוברו בלי קשר</span></a></nav>

<h2 id="loose">תתי-משימות שחוברו בלי קשר</h2>
<p class="note">משימות שחוברו אוטומטית כתת-משימה רק כי הנושא שלהן זהה (למשל "קבלן"), בלי קשר בנוסח. שחרור הופך אותן למשימות עצמאיות; הסטטוס, האחראי וההיסטוריה נשמרים, והן לא יחוברו שוב אוטומטית.</p>
{% if loose %}<form method="post"><input type="hidden" name="action" value="release"><input type="hidden" name="back" value="loose">
<table class="cards"><tr><th>שחרור</th><th>משימה ראשית</th><th>תת-משימה</th><th>דמיון בנוסח</th></tr>
{% for x in loose %}<tr><td data-label="שחרור"><input type="checkbox" name="task" value="{{ x.c['id'] }}" checked aria-label="שחרור"></td>
<td data-label="משימה ראשית">{{ x.head['public_no']|pubno }} · {{ x.head['text'][:110] }}</td>
<td data-label="תת-משימה">{{ x.c['public_no']|pubno }} · {{ x.c['text'][:110] }}</td>
<td data-label="דמיון">{{ x.sim }}%</td></tr>{% endfor %}</table>
<p><button class="primary">שחרור המסומנות</button></p></form>
{% else %}<p class="note">אין תתי-משימות שחוברו בלי קשר.</p>{% endif %}

<h2 id="split">פירוק נושאים גדולים</h2>
{% for g in splits %}<div class="panel"><h3 style="margin-top:0">{{ g.topic }} <span class="note">{{ g.size }} משימות</span></h3>
{% for sub in g.subs %}<details class="more"><summary>{{ sub.label }} · {{ sub.ids|length }} משימות{% if sub.existing %} <span class="pill s-done">נושא קיים</span>{% else %} <span class="note">לפי הצירוף "{{ sub.phrase }}"</span>{% endif %}</summary>
<form method="post"><input type="hidden" name="action" value="set_topic"><input type="hidden" name="back" value="split">
{% for tid in sub.ids %}<label class="tmrow"><input type="checkbox" name="task" value="{{ tid }}"> <span>{{ by_id[tid]['public_no']|pubno }} · {{ by_id[tid]['text'] }}</span></label>{% endfor %}
<p class="tmact"><label>שם הנושא <input name="topic" value="{{ sub.label }}" list="tm-topics" required></label> <button class="primary">העברת המסומנות לנושא</button></p>
<p class="tmact"><label>כותרת לסיכום <input name="summary_title" value="{{ sub.label }} - " maxlength="200" style="min-width:280px"></label> <button class="secondary" formaction="{{ url_for('topic_summaries_view', site_id=s['id']) }}">שמירת המסומנות כסיכום (PDF)</button></p>
<p class="tmact"><button class="danger" name="merge" value="1" onclick="return confirm('לאחד את כל המשימות המסומנות למשימה אחת? הוותיקה נשארת, והאחרות מצטרפות אליה עם כל ההיסטוריה. אין כפתור לביטול.')">איחוד המסומנות למשימה אחת</button> <span class="note">הוותיקה נשארת, האחרות מצטרפות אליה עם ההיסטוריה</span></p></form></details>{% endfor %}
</div>{% else %}<p class="note">אין נושא גדול שאפשר לפרק.</p>{% endfor %}

<h2 id="none">משימות בלי נושא</h2>
{% if untopiced %}<form method="post"><input type="hidden" name="action" value="set_each"><input type="hidden" name="back" value="none">
<table class="cards"><tr><th>אישור</th><th>משימה</th><th>נושא מוצע</th><th>למה</th></tr>
{% for u in untopiced %}<tr><td data-label="אישור"><input type="checkbox" name="task" value="{{ u.id }}"{% if u.strong %} checked{% endif %} aria-label="אישור"></td>
<td data-label="משימה">{{ by_id[u.id]['public_no']|pubno }} · {{ by_id[u.id]['text'] }}</td>
<td data-label="נושא מוצע"><input name="topic_{{ u.id }}" value="{{ u.topic }}" list="tm-topics" aria-label="נושא">{% if u.alt %}<br><span class="note">או: {{ u.alt }}</span>{% endif %}</td>
<td data-label="למה"><span class="note">{{ u.why|join(', ') }}</span></td></tr>{% endfor %}</table>
<p><button class="primary">שמירת הנושאים למסומנות</button></p></form>
{% else %}<p class="note">אין משימות בלי נושא שיש להן הצעה.</p>{% endif %}

<h2 id="spell">אותו נושא בכתיב אחר</h2>
{% for p in spelling %}<div class="tmpair"><span><b>{{ p.canonical }}</b> ({{ p.n_canonical }} משימות) · <b>{{ p.variant }}</b> ({{ p.n_variant }} משימות)</span>
<span class="tmbtns"><form method="post"><input type="hidden" name="back" value="spell"><input type="hidden" name="action" value="pair"><input type="hidden" name="variant" value="{{ p.variant }}"><input type="hidden" name="canonical" value="{{ p.canonical }}"><button class="primary">לחבר בשם "{{ p.canonical }}"</button></form>
<form method="post"><input type="hidden" name="back" value="spell"><input type="hidden" name="action" value="pair"><input type="hidden" name="variant" value="{{ p.canonical }}"><input type="hidden" name="canonical" value="{{ p.variant }}"><button class="secondary">לחבר בשם "{{ p.variant }}"</button></form>
<form method="post"><input type="hidden" name="back" value="spell"><input type="hidden" name="action" value="not_pair"><input type="hidden" name="variant" value="{{ p.variant }}"><input type="hidden" name="canonical" value="{{ p.canonical }}"><button class="secondary">לא אותו נושא</button></form></span></div>
{% else %}<p class="note">לא נמצאו נושאים שנכתבו אחרת.</p>{% endfor %}
<p class="note">החיבור נשמר ב<a href="{{ url_for('site_equivalences', site_id=s['id']) }}">צימודי מילים ונושאים</a>, ושם אפשר להפריד בחזרה.</p>

<h2 id="new">הצעות למשימות חדשות</h2>
<p class="note">נושאים שהוזכרו בלפחות 2 מ-{{ recent_n }} הפרוטוקולים האחרונים, ואין בהם אף משימה פתוחה.</p>
{% for p in new_tasks %}<form method="post" class="panel"><input type="hidden" name="action" value="new_task"><input type="hidden" name="back" value="new">
<p style="margin-top:0"><b>{{ p.topic }}</b> <span class="note">הוזכר ב-{{ p.mentions }} פרוטוקולים אחרונים</span></p>
<input type="hidden" name="topic" value="{{ p.topic }}"><textarea name="text" rows="2" aria-label="נוסח המשימה">{{ p.text }}</textarea>
<p class="tmact"><button class="primary">פתיחת משימה</button></p></form>
{% else %}<p class="note">אין כרגע הצעות למשימות חדשות.</p>{% endfor %}
<datalist id="tm-topics">{% for t in all_topics %}<option value="{{ t }}">{% endfor %}</datalist>
<style>.tmnav{margin-top:10px}.tmrow{display:flex;gap:8px;align-items:flex-start;padding:6px 0;border-bottom:1px solid var(--gray-light)}
.tmact{display:flex;flex-wrap:wrap;gap:10px;align-items:end}.tmact label{display:flex;flex-direction:column;gap:4px}
.tmpair{display:flex;flex-wrap:wrap;gap:10px;justify-content:space-between;align-items:center;background:#fff;border:1px solid var(--line);border-radius:10px;padding:10px 14px;margin:8px 0}.tmpair form{margin:0}.tmbtns{display:flex;flex-wrap:wrap;gap:6px}</style>
""", s=s, splits=splits, untopiced=untopiced, spelling=spelling, new_tasks=new_tasks, by_id=by_id,
        all_topics=all_topics, recent_n=len(recent), loose=loose)


@app.route("/sites/<int:site_id>/threads")
def topic_threads_view(site_id):
    """Main-topic threads: tasks grouped by topic (or by a keyword for tasks with no topic), in date order,
    with numbered sub-items. Similar tasks in different threads are suggestions for the supervisor."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    keyword = request.args.get("q", "").strip()
    tasks = [dict(r) for r in db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()]
    latest = None
    for r in db().execute("SELECT meeting_date FROM meetings WHERE site_id=? AND status='published'", (site_id,)).fetchall():
        d = thread_engine.parse_date(r[0])
        if d and (latest is None or d > latest):
            latest = d
    dates, history, occ = {}, {}, {}
    for r in db().execute(
            "SELECT o.task_id, m.meeting_date, o.topic, o.text FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
            "WHERE m.site_id=? AND m.status='published'", (site_id,)).fetchall():
        dates.setdefault(r[0], []).append(r[1])
        history.setdefault(r[0], []).append((r[2] or "", r[3] or ""))
        occ.setdefault(r[0], []).append((r[1] or "", r[2] or "", r[3] or ""))
    for t in tasks:
        t["dates"] = dates.get(t["id"], [])
    # Approved pairs only: topics and words are read as their approved canonical forms.
    reads = [{"id": t["id"], "topic": t["topic"] or "", "text": t["text"] or ""} for t in tasks]
    apply_topic_pairs(site_id, reads)
    read_by_id = {r["id"]: r for r in reads}

    def read(t):
        r = read_by_id[t["id"]]
        return r["topic"], r["text"]

    # The keyword's main thread holds every task that mentions it; the other threads hold the rest, by topic.
    words = approved_equivalents(site_id, kind="word")
    main = thread_engine.keyword_thread(tasks, keyword, read=read, latest=latest, words=words, occurrences=occ)
    in_main = {r["task"]["id"] for r in main["rows"]} if main else set()
    rest = [t for t in tasks if t["id"] not in in_main]
    threads = ([main] if main else []) + thread_engine.build_threads(rest, read=read, latest=latest)
    similar = thread_engine.suggestions(threads, read=read)
    main_rows = main["rows"] if main else []
    main_tasks = {r["task"]["id"]: r["task"] for r in main_rows}
    dates_seen = [r["date"] for r in main_rows if r["date"]]
    msum = {
        "open": sum(1 for t in main_tasks.values() if t["status"] not in CLOSED_STATUSES + INFO_STATUSES),
        "closed": sum(1 for t in main_tasks.values() if t["status"] in CLOSED_STATUSES),
        "first": min(dates_seen) if dates_seen else None,
        "last": max(dates_seen) if dates_seen else None,
        "latest_in": sum(1 for tid in main_tasks if any(r["in_latest"] for r in main_rows if r["task"]["id"] == tid)),
    }
    merges =[{"thread": name, "members": ids} for name, ids in thread_engine.merge_groups(threads, read=read)]
    label = {t["id"]: f"{t['public_no'] or ''}: {(t['text'] or '')[:90]}" for t in tasks}
    return page("חוטי נושא - " + s["name"], """
<form method="get" style="margin:8px 0">
<input name="q" value="{{ keyword }}" placeholder="מילת מפתח למשימות בלי נושא, למשל: נגרות" style="padding:8px;width:100%;max-width:420px">
<button>הצג</button>
</form>
<p class="note">משימה נכנסת לחוט לפי הנושא שלה. משימה בלי נושא נכנסת לחוט רק אם מילת המפתח מופיעה בטקסט שלה.</p>
{% if not main and not threads %}<p>אין משימות להצגה. אפשר לחפש לפי מילת מפתח.</p>{% endif %}
{% if main %}
<h3>חוט ראשי: {{ main.name }}</h3>
<div style="background:var(--bg-neutral);border-radius:12px;padding:12px 14px;margin:8px 0">
<div>נמצאו {{ main.count }} משימות · פתוחות {{ msum.open }} · סגורות {{ msum.closed }}</div>
<div class="note">{% if msum.first %}הופיעה לראשונה ב-{{ msum.first.strftime('%d.%m.%y') }}{% endif %}{% if msum.last %} · לאחרונה ב-{{ msum.last.strftime('%d.%m.%y') }}{% endif %} · בפרוטוקול האחרון: {{ msum.latest_in }}</div>
</div>
{% for r in main.rows %}
<div style="display:flex;gap:12px;margin-bottom:12px">
<div style="width:4px;border-radius:2px;background:var(--border-strong)"></div>
<div style="flex:1;min-width:0">
<div style="font-weight:500;margin-bottom:6px">{{ r.date.strftime('%d.%m.%y') if r.date else '-' }}{% if r.trail|length > 1 %} · מסלול: {{ r.trail|map('dtfmt')|join(' ← ') }}{% endif %}</div>
<div style="border:0.5px solid var(--border);border-radius:12px;padding:10px 12px">
<div style="line-height:1.6">{{ hl(r.text, [keyword]) }}</div>
{% if r.split %}<ol class="note">{% for n, body in r.split['items'] %}<li>{{ hl(body, [keyword]) }}</li>{% endfor %}</ol>{% endif %}
<div class="note" style="margin-top:6px">אחראי: {{ r.task.assignee_text or '-' }} · בפרוטוקול האחרון: {% if r.in_latest %}כן{% else %}לא{% endif %} · סטטוס אחרון: {{ r.task.status }}</div>
</div>
</div>
</div>
{% endfor %}
{% endif %}
{% set others = threads|rejectattr('name', 'equalto', keyword if keyword else None)|list %}
{% if others %}<h3 id="threads-h">כל החוטים <span class="note">{{ others|length }}</span></h3>
<p class="note">כל חוט מקופל: לחיצה על שם החוט פותחת את המשימות שלו.</p>{% endif %}
{% for g in others %}
<details class="thread"><summary><b>{{ g.name }}</b> <span class="note">({{ g.count }} משימות)</span></summary>
<table class="cards"><tr><th>פתיחה</th><th>משימה</th><th>נמצאה בפרוטוקולים</th><th>בפרוטוקול האחרון</th><th>אחראי</th><th>סטטוס</th></tr>
{% for r in g.rows %}<tr><td data-label="פתיחה">{{ r.task.public_no|pubno }}</td><td data-label="משימה" style="width:100%">{% if r.split %}{{ r.split.head }}<ol>{% for n, body in r.split['items'] %}<li>{{ body }}</li>{% endfor %}</ol>{% else %}{{ r.task.text }}{% endif %}</td><td data-label="נמצאה בפרוטוקולים">{{ r.trail|map('dtfmt')|join(' ← ') }}</td><td data-label="בפרוטוקול האחרון">{% if r.in_latest is none %}-{% elif r.in_latest %}כן{% else %}לא{% endif %}</td><td data-label="אחראי">{{ r.task.assignee_text or '' }}</td><td data-label="סטטוס">{{ r.task.status }}</td></tr>{% endfor %}</table></details>
{% endfor %}
<style>details.thread{background:#fff;border:1px solid var(--line);border-radius:10px;margin:6px 0;padding:0 12px}
details.thread>summary{cursor:pointer;min-height:44px;display:flex;align-items:center;gap:6px}
details.thread[open]{padding-bottom:10px}</style>
<h3 id="merges-h">לאיחוד: אותו טקסט חוזר בתוך החוט (לאישור המפקח)</h3>
<table class="cards"><tr><th>חוט</th><th>משימות</th></tr>
{% for m in merges.rows %}<tr><td>{{ m.thread }}</td><td>{% for i in m.members %}{{ labels[i] }}<br>{% endfor %}</td></tr>{% else %}<tr><td colspan="2">אין חזרות טקסט בחוטים</td></tr>{% endfor %}</table>
{{ pager(merges) }}
<h3 id="similar-h">הצעות לאישור המפקח (דומות בחוטים שונים, לא מתמזגות אוטומטית)</h3>
<table class="cards"><tr><th>משימה</th><th>דומה ל</th><th>דמיון</th></tr>
{% for p in similar.rows %}<tr><td>{{ labels[p.ids[0]] }}</td><td>{{ labels[p.ids[1]] }}</td><td>{{ '%.0f' % (p.score * 100) }}%</td></tr>{% else %}<tr><td colspan="3">אין הצעות</td></tr>{% endfor %}</table>
{{ pager(similar) }}
""", threads=threads, similar=paginate(similar, "sp", anchor="similar-h"), labels=label, keyword=keyword, s=s,
                main=main, msum=msum, hl=highlight, merges=paginate(merges, "mp", anchor="merges-h"))


@app.route("/sites/<int:site_id>/progress-board")
def progress_board(site_id):
    """One row per topic, compared with the previous protocol. Drafts are not counted. Every site."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    meetings = [{"id": r["id"], "date": r["meeting_date"]} for r in db().execute(
        "SELECT id, meeting_date FROM meetings WHERE site_id=? AND status != 'draft'", (site_id,)).fetchall()]
    occs = [{"task_id": r["task_id"], "meeting_id": r["meeting_id"], "topic": r["topic"] or "", "text": r["text"] or ""}
            for r in db().execute(
                "SELECT o.task_id, o.meeting_id, o.topic, o.text FROM task_occurrences o "
                "JOIN meetings m ON m.id = o.meeting_id WHERE m.site_id=? AND m.status != 'draft'", (site_id,)).fetchall()]
    pairs = topic_pair_map(site_id)

    def canonical(raw):
        key = task_hygiene.normalize_topic(raw)
        return task_hygiene.normalize_topic(pairs.get(key, key))

    board = protocol_engine.build_board(meetings, occs, canonical)
    return page("לוח מעקב פרוטוקולים - " + s["name"], """
<p>השוואה לפרוטוקול הקודם, לפי נושא.</p>
<table><tr><th>נושא</th><th>פתוחים</th><th>חדשים</th><th>נשארו מהקודם</th><th>נסגרו</th><th>חזרו</th></tr>
{% for r in board %}<tr><td>{{ r.topic }}</td><td>{{ r.open }}</td><td>{{ r.new }}</td><td>{{ r.carried }}</td><td>{{ r.closed }}</td><td>{{ r.repeats }}</td></tr>{% endfor %}
</table>
""", s=s, board=board)


def _contact_label(contact):
    return f"{contact['first_name'] or ''} {contact['last_name'] or ''}".strip() or "מפקח"


@app.route("/sites/<int:site_id>/equivalences")
def site_equivalences(site_id):
    """Supervisor's table: pairs waiting for approval, approved pairs (can be separated), rejected or separated."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    rows = db().execute("SELECT * FROM equivalences WHERE site_id=? ORDER BY kind, variant",
                        (site_id,)).fetchall()
    return page("צימודי מילים ונושאים - " + s["name"], """
<p class="note">רק המפקח מאשר, דוחה או מפריד צימוד. צימוד שאושר משמש לנרמול בפרוטוקולים הבאים. שום דבר לא נשמר בלי אישור.</p>
<h3>צימודים כלליים (חלים על כל האתרים, מאושרים על ידי מנהל המערכת)</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>מצב</th></tr>
{% for r in general %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td><td>{{ r['status'] }}</td></tr>
{% else %}<tr><td colspan="4">אין</td></tr>{% endfor %}</table>
<h3>ממתינים לאישור</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>פעולה</th></tr>
{% for r in pending %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td>
<td><form method="post" action="{{ url_for('equivalence_decide', site_id=s['id'], eid=r['id'], action='approve') }}" style="display:inline"><button>אישור צימוד</button></form>
<form method="post" action="{{ url_for('equivalence_decide', site_id=s['id'], eid=r['id'], action='reject') }}" style="display:inline"><button>דחייה</button></form></td></tr>
{% else %}<tr><td colspan="4">אין פריטים ממתינים</td></tr>{% endfor %}</table>
<h3>מאושרים</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>אושר ע"י</th><th>פעולה</th></tr>
{% for r in approved %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td><td>{{ r['decided_by'] or '' }}</td>
<td><form method="post" action="{{ url_for('equivalence_decide', site_id=s['id'], eid=r['id'], action='separate') }}" style="display:inline"><button>הפרדה</button></form></td></tr>
{% else %}<tr><td colspan="5">אין צימודים מאושרים</td></tr>{% endfor %}</table>
<h3>נדחו או הופרדו</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>מצב</th><th>פעולה</th></tr>
{% for r in other %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td><td>{{ r['status'] }}</td>
<td><form method="post" action="{{ url_for('equivalence_decide', site_id=s['id'], eid=r['id'], action='approve') }}" style="display:inline"><button>אישור צימוד</button></form></td></tr>
{% else %}<tr><td colspan="5">אין</td></tr>{% endfor %}</table>
<h3>הוספת צימוד ידני</h3>
<p class="note">צימוד שהמפקח מוסיף בעצמו נכנס כמאושר מיד.</p>
<form method="post" action="{{ url_for('equivalence_add', site_id=s['id']) }}">
<select name="kind">{% for k, label in kinds.items() %}<option value="{{ k }}">{{ label }}</option>{% endfor %}</select>
<input name="variant" required placeholder="הכתיב או המילה">
<input name="canonical" required placeholder="השם הקנוני">
<button>הוספה כמאושר</button>
</form>
""", s=s, kinds=EQUIV_KINDS,
        pending=[r for r in rows if r["status"] == "ממתין"],
        approved=[r for r in rows if r["status"] == "מאושר"],
        other=[r for r in rows if r["status"] in ("נדחה", "הופרד")],
        general=db().execute("SELECT * FROM equivalences WHERE site_id=? ORDER BY kind, variant",
                             (GENERAL_SITE_ID,)).fetchall())


@app.route("/sites/<int:site_id>/equivalences/add", methods=["POST"])
def equivalence_add(site_id):
    """Supervisor adds a pair by hand: it is approved at once, and replaces an earlier decision on the same variant."""
    me = current_contact()
    if not is_task_manager(me, site_id):
        abort(403)
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    kind = request.form.get("kind") or ""
    variant = (request.form.get("variant") or "").strip()
    canonical = (request.form.get("canonical") or "").strip()
    if kind not in EQUIV_KINDS or not variant or not canonical or variant == canonical:
        abort(400)
    now = dt.datetime.now().isoformat(timespec="minutes")
    who = _contact_label(me)
    d = db()
    d.execute("""INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_by, decided_at)
                 VALUES (?,?,?,?,'מאושר',?,?,?)
                 ON CONFLICT(site_id, kind, variant) DO UPDATE SET canonical=excluded.canonical,
                 status='מאושר', decided_by=excluded.decided_by, decided_at=excluded.decided_at""",
              (site_id, kind, variant, canonical, now, who, now))
    _log_intake(site_id, "צימוד", f"נוסף ואושר ({EQUIV_KINDS[kind]}): {variant} ← {canonical}, על ידי {who}")
    d.commit()
    return redirect(url_for("site_equivalences", site_id=site_id))


@app.route("/sites/<int:site_id>/equivalences/<int:eid>/<action>", methods=["POST"])
def equivalence_decide(site_id, eid, action):
    """Approve, reject or separate one pairing. Only the site's supervisor; every decision is logged."""
    me = current_contact()
    if not is_task_manager(me, site_id):
        abort(403)
    if action not in EQUIV_TRANSITIONS:
        abort(400)
    r = db().execute("SELECT * FROM equivalences WHERE id=? AND site_id=?", (eid, site_id)).fetchone() or abort(404)
    new_status, allowed_from = EQUIV_TRANSITIONS[action]
    if r["status"] not in allowed_from:
        abort(400)
    who = _contact_label(me)
    now = dt.datetime.now().isoformat(timespec="minutes")
    d = db()
    d.execute("UPDATE equivalences SET status=?, decided_by=?, decided_at=? WHERE id=?",
              (new_status, who, now, eid))
    _log_intake(site_id, "צימוד", f"{EQUIV_ACTION_LABEL[action]} ({EQUIV_KINDS[r['kind']]}): "
                f"{r['variant']} ← {r['canonical']}, על ידי {who}")
    d.commit()
    return redirect(url_for("site_equivalences", site_id=site_id))


@app.route("/admin/equivalences/general/<int:eid>/<action>", methods=["POST"])
def admin_equivalence_general_decide(eid, action):
    """Administrator only: approve, reject or separate one pair of the shared list. Every decision is logged."""
    me = current_contact()
    if not me["is_admin"]:
        abort(403)
    if action not in EQUIV_TRANSITIONS:
        abort(400)
    r = db().execute("SELECT * FROM equivalences WHERE id=? AND site_id=?", (eid, GENERAL_SITE_ID)).fetchone() or abort(404)
    new_status, allowed_from = EQUIV_TRANSITIONS[action]
    if r["status"] not in allowed_from:
        abort(400)
    who = _contact_label(me)
    now = dt.datetime.now().isoformat(timespec="minutes")
    d = db()
    d.execute("UPDATE equivalences SET status=?, decided_by=?, decided_at=? WHERE id=?", (new_status, who, now, eid))
    _log_intake(None, "צימוד", f"{EQUIV_ACTION_LABEL[action]} (כללי, לכל האתרים) ({EQUIV_KINDS[r['kind']]}): "
                f"{r['variant']} ← {r['canonical']}, על ידי {who}")
    d.commit()
    return redirect(url_for("admin_equivalences"))


@app.route("/admin/equivalences")
def admin_equivalences():
    """Administrator only: pairings of every site in one place, with a link to each site's supervisor table."""
    if not current_contact()["is_admin"]:
        abort(403)
    sites = db().execute("SELECT id, name FROM sites ORDER BY name").fetchall()
    rows = db().execute("SELECT * FROM equivalences ORDER BY site_id, kind, variant").fetchall()
    by_site = {s["id"]: {"name": s["name"], "pending": 0, "approved": 0, "other": 0, "items": []} for s in sites}
    for r in rows:
        entry = by_site.get(r["site_id"])
        if entry is None:
            continue
        if r["status"] == "ממתין":
            entry["pending"] += 1
        elif r["status"] == "מאושר":
            entry["approved"] += 1
        else:
            entry["other"] += 1
        entry["items"].append(r)
    return page("צימודים בכל האתרים", """
<p><a href="{{ url_for('admin_overview') }}">חזרה לניהול</a></p>
<p class="note">סיכום הצימודים לכל אתר. צימודים של אתר נעשים רק על ידי המפקח שלו. הצימודים הכלליים חלים על כל האתרים ומאושרים רק כאן.</p>
<h3>צימודים כלליים (לכל האתרים)</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>מצב</th><th>פעולה</th></tr>
{% for r in general %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td><td>{{ r['status'] }}</td>
<td>{% if r['status'] in ('ממתין', 'נדחה', 'הופרד') %}<form method="post" action="{{ url_for('admin_equivalence_general_decide', eid=r['id'], action='approve') }}" style="display:inline"><button>אישור</button></form>{% endif %}
{% if r['status'] == 'ממתין' %}<form method="post" action="{{ url_for('admin_equivalence_general_decide', eid=r['id'], action='reject') }}" style="display:inline"><button>דחייה</button></form>{% endif %}
{% if r['status'] == 'מאושר' %}<form method="post" action="{{ url_for('admin_equivalence_general_decide', eid=r['id'], action='separate') }}" style="display:inline"><button>הפרדה</button></form>{% endif %}</td></tr>
{% else %}<tr><td colspan="5">אין</td></tr>{% endfor %}</table>
<table><tr><th>אתר</th><th>ממתינים</th><th>מאושרים</th><th>נדחו או הופרדו</th><th></th></tr>
{% for sid, s in by_site.items() %}<tr><td>{{ s['name'] }}</td><td>{{ s['pending'] }}</td><td>{{ s['approved'] }}</td><td>{{ s['other'] }}</td>
<td><a href="{{ url_for('site_equivalences', site_id=sid) }}">פתיחת הטבלה</a></td></tr>
{% else %}<tr><td colspan="5">אין אתרים</td></tr>{% endfor %}</table>
{% for sid, s in by_site.items() %}{% if s['items'] %}
<h3>{{ s['name'] }}</h3>
<table><tr><th>סוג</th><th>כתיב או מילה</th><th>שם קנוני</th><th>מצב</th></tr>
{% for r in s['items'] %}<tr><td>{{ kinds[r['kind']] }}</td><td>{{ r['variant'] }}</td><td>{{ r['canonical'] }}</td><td>{{ r['status'] }}</td></tr>{% endfor %}</table>
{% endif %}{% endfor %}
""", by_site=by_site, kinds=EQUIV_KINDS,
        general=db().execute("SELECT * FROM equivalences WHERE site_id=? ORDER BY kind, variant",
                             (GENERAL_SITE_ID,)).fetchall())


def parent_link_problems():
    """Sub-task links in the data that hide a task or point the wrong way. Each site on its own.
    Returns [(task, site name, problem in words, new parent id or None)]. The older of two tasks that
    point at each other becomes the main task, as publishing does (new tasks hang under existing ones)."""
    d = db()
    rows = {r["id"]: r for r in d.execute(
        "SELECT t.id, t.site_id, t.public_no, t.text, t.status, t.merged_into, t.parent_task_id, s.name AS site_name "
        "FROM tasks t LEFT JOIN sites s ON s.id = t.site_id").fetchall()}
    parent = {tid: r["parent_task_id"] for tid, r in rows.items() if r["parent_task_id"] is not None}
    fixes = {}

    def why(tid, text, new):
        fixes[tid] = (text, new)
        parent.pop(tid, None) if new is None else parent.__setitem__(tid, new)

    for tid, p in sorted(parent.items()):
        r, pr = rows[tid], rows.get(p)
        if p == tid:
            why(tid, "מצביעה על עצמה", None)
        elif pr is None:
            why(tid, f"משימה ראשית {p} לא קיימת", None)
        elif pr["site_id"] != r["site_id"]:
            why(tid, f"משימה ראשית {p} שייכת לאתר אחר", None)
    for tid, p in sorted(parent.items()):  # loops: the older task becomes the main task
        if parent.get(p) == tid and tid < p:
            why(tid, f"הפניה מעגלית עם משימה {p}: המשימה הישנה הופכת לראשית", None)
    for tid, p in sorted(parent.items()):  # main task cancelled in a merge: follow it to the task that stayed
        target, seen = p, set()
        while rows[target]["status"] == "בוטלה" and rows[target]["merged_into"] and target not in seen:
            seen.add(target)
            target = rows[target]["merged_into"]
        if target != p:
            why(tid, f"משימה ראשית {p} אוחדה לתוך {target}", None if target == tid else target)
    for tid, p in sorted(parent.items()):  # one level only: hang under the top main task
        root, seen = p, {tid}
        while parent.get(root) is not None and root not in seen:
            seen.add(root)
            root = parent[root]
        if root != p:
            why(tid, f"משימה ראשית {p} היא בעצמה תת-משימה", None if root == tid else root)
    return [(rows[tid], rows[tid]["site_name"] or "", text, new)
            for tid, (text, new) in sorted(fixes.items(), key=lambda kv: (rows[kv[0]]["site_id"] or 0, kv[0]))]


@app.route("/admin/repair-links", methods=["GET", "POST"])
def repair_links_view():
    """Admin: one-time repair of sub-task links. GET shows what would change; POST applies it."""
    if not current_contact()["is_admin"]:
        abort(403)
    problems = parent_link_problems()
    if request.method == "POST":
        for t, _site, text, new in problems:
            db().execute("UPDATE tasks SET parent_task_id=? WHERE id=?", (new, t["id"]))
            log_task_status(t["id"], "תיקון שיוך", f"{text}. משימה ראשית: {t['parent_task_id']} ← {new or 'אין'}")
        db().commit()
        flash(f"תוקנו {len(problems)} שיוכים")
        return redirect(url_for("repair_links_view"))
    return page("תיקון שיוכי תת-משימה", """
<p class="note">שיוכים שגורמים למשימה להיעלם מדף האתר או מצביעים למקום הלא נכון. כל אתר נבדק בנפרד. שום דבר לא משתנה עד שלוחצים "תקן", וכל תיקון נרשם בהיסטוריה של המשימה.</p>
<table class="cards"><tr><th>אתר</th><th>פתיחה</th><th>משימה</th><th>סטטוס</th><th>הבעיה</th><th>ראשית היום</th><th>ראשית אחרי</th></tr>
{% for t, site, text, new in problems %}<tr><td data-label="אתר">{{ site }}</td><td data-label="פתיחה">{{ t['public_no']|pubno }}</td><td data-label="משימה">{{ t['text'] }}</td><td data-label="סטטוס">{{ t['status'] }}</td><td data-label="הבעיה">{{ text }}</td><td data-label="היום">{{ t['parent_task_id'] }}</td><td data-label="אחרי">{{ new or 'משימה ראשית' }}</td></tr>
{% else %}<tr><td colspan="7">לא נמצאו שיוכים לתיקון</td></tr>{% endfor %}</table>
{% if problems %}<form method="post"><button>תקן {{ problems|length }} שיוכים</button></form>{% endif %}
<p><a href="{{ url_for('admin_overview') }}">חזרה לניהול</a></p>
""", problems=problems)


@app.route("/admin/unify-kinds", methods=["GET", "POST"])
def unify_kinds_view():
    """Admin, one time: protocols stored as 'שבועית' become 'ביצוע', the kind every weekly protocol is
    stored as now. GET lists them per site; POST converts. Tasks are not changed."""
    if not current_contact()["is_admin"]:
        abort(403)
    rows = db().execute(
        "SELECT m.id, m.site_id, m.meeting_date, m.status, m.source_name, s.name AS site_name FROM meetings m "
        "LEFT JOIN sites s ON s.id = m.site_id WHERE m.kind='שבועית' ORDER BY s.name, m.meeting_date").fetchall()
    if request.method == "POST":
        for r in rows:
            db().execute("UPDATE meetings SET kind='ביצוע' WHERE id=?", (r["id"],))
        for site_id, n in Counter(r["site_id"] for r in rows).items():
            _log_intake(site_id, "איחוד סוג פרוטוקול", f"{n} פרוטוקולים מסוג 'שבועית' הוגדרו כ'ביצוע'")
        db().commit()
        flash(f"עודכנו {len(rows)} פרוטוקולים")
        return redirect(url_for("unify_kinds_view"))
    return page("איחוד סוג פרוטוקול: שבועית ← ביצוע", """
<p class="note">פרוטוקולים ישנים נשמרו כסוג "שבועית" וחדשים כסוג "ביצוע". ההמשכיות כבר מתייחסת לשניהם כסוג אחד; כאן הרישום עצמו מתעדכן. המשימות לא משתנות. שום דבר לא משתנה עד שלוחצים "עדכן".</p>
<table class="cards"><tr><th>אתר</th><th>תאריך</th><th>מצב</th><th>קובץ</th></tr>
{% for r in rows %}<tr><td data-label="אתר">{{ r['site_name'] or '' }}</td><td data-label="תאריך">{{ r['meeting_date'] or '' }}</td><td data-label="מצב">{{ 'פורסם' if r['status'] == 'published' else 'טיוטה' }}</td><td data-label="קובץ">{{ r['source_name'] or '' }}</td></tr>
{% else %}<tr><td colspan="4">אין פרוטוקולים מסוג "שבועית"</td></tr>{% endfor %}</table>
{% if rows %}<form method="post"><button>עדכן {{ rows|length }} פרוטוקולים ל"ביצוע"</button></form>{% endif %}
""", rows=rows)


def _admin_site_pick(allow_all=True, follow_last=True):
    """A general-admin screen that shows one site's things: the site chosen in ?site=, else the site the
    admin last worked in (never silently the first site). 'all' (where allowed) shows every site: None."""
    sites = db().execute("SELECT id, name FROM sites ORDER BY name").fetchall()
    known = {s["id"] for s in sites}
    pick = request.args.get("site") or request.args.get("site_id")
    if pick == "all" and allow_all:
        return sites, None
    if pick and pick.isdigit() and int(pick) in known:
        return sites, int(pick)
    if not follow_last:
        return sites, None
    last = session.get("last_site_id")  # this sign-in only
    return sites, (last if last in known else None)


SITE_PICK_FORM = """<form method="get" class="filters"><label>אתר <select name="site" onchange="this.form.submit()">
<option value="all" {% if not site_id %}selected{% endif %}>כל האתרים</option>
{% for s in sites %}<option value="{{ s['id'] }}" {% if s['id'] == site_id %}selected{% endif %}>{{ s['name'] }}</option>{% endfor %}
</select></label> <noscript><button>הצג</button></noscript></form>
"""


@app.route("/admin/intake-log")
def intake_log_view():
    """Admin: what the intake did, one line per mail and per publish, newest first."""
    if not current_contact()["is_admin"]:
        abort(403)
    # The log covers every site; it opens on the site the admin last worked in, with "all sites" one click away.
    sites, site_id = _admin_site_pick()
    where, args = ("WHERE l.site_id=? ", (site_id,)) if site_id else ("", ())
    entries = db().execute(
        "SELECT l.*, s.name AS site_name FROM intake_log l LEFT JOIN sites s ON s.id=l.site_id "
        + where + "ORDER BY l.id DESC LIMIT 200", args).fetchall()
    return page("יומן קליטה וסיכומים", """
<p class="note">כל קליטת מייל ופרסום פרוטוקול נרשמים כאן, עם סיכום של מה קרה. 200 הרשומות האחרונות.</p>
""" + SITE_PICK_FORM + """<table><tr><th>זמן</th><th>אתר</th><th>אירוע</th><th>סיכום</th></tr>
{% for e in entries %}<tr><td>{{ e['created_at'] }}</td><td>{{ e['site_name'] or '' }}</td>
<td>{{ e['event'] }}</td><td>{{ e['summary'] }}</td></tr>
{% else %}<tr><td colspan="4">{% if site_id %}אין עדיין רשומות לאתר הזה.{% else %}אין רשומות עדיין{% endif %}</td></tr>{% endfor %}</table>
<p><a href="{{ url_for('admin_overview') }}">חזרה לניהול</a></p>
""", entries=entries, sites=sites, site_id=site_id)


@app.route("/admin/mail/poll-now", methods=["POST"])
def mail_poll_now():
    """Runs one mail intake from the admin page, under the admin's own login (no token needed)."""
    if not current_contact()["is_admin"]:
        abort(403)
    try:
        result = mail_poll_once()
    except Exception as exc:
        result = {"error": str(exc)}
    return page("תוצאת קליטה", """
<pre>{{ text }}</pre>
<p><a href="{{ url_for('admin_overview') }}">חזרה לניהול</a></p>
""", text=json.dumps(result, ensure_ascii=False, indent=1))


MAP_REASONS = ("לא נמצאו שורות בקובץ", "תבנית טבלה לא מזוהה")


def needs_mapping(r):
    """A held file whose table the reader could not read: its columns are mapped by a person."""
    return (r["reason"] or "").startswith(MAP_REASONS)


app.jinja_env.globals["needs_mapping"] = needs_mapping


def column_signature(t):
    """The shape of a scanned table, to know it again in the next file: how it was found, how many
    columns, and its header row if it has one."""
    if t["strategy"] == "ocr":  # headings read from pictures can differ by a letter: what they mean counts
        return "|".join(["ocr", str(t["columns"])] + guess_columns(t["header"], []))
    return "|".join([t["strategy"], str(t["columns"])] + list(t["header"] or []))


def scan_with_pictures(path):
    """scan_tables, and for a file of page pictures, the table read from the pictures (when reading pictures
    is set up). scan_error says why a picture file could not be read."""
    scan = scan_tables(path)
    if scan["has_text"] or scan["tables"]:
        return scan
    try:
        with open(path, "rb") as fh:
            known = scan_reader.cached(fh.read()) is not None
        if not known and not scan_reader.available():
            scan["scan_error"] = "no_key"
            return scan
        scan["tables"] = scan_picture_tables(path)
    except scan_reader.ScanReaderUnavailable as exc:
        scan["scan_error"] = str(exc)[:200]
    return scan


def saved_column_layout(site_id, path):
    """The mapping saved on this site for a table of the same shape as one in the file, or None."""
    if not db().execute("SELECT 1 FROM column_templates WHERE site_id=? LIMIT 1", (site_id,)).fetchone():
        return None
    try:
        scan = scan_with_pictures(path)
    except Exception:
        return None
    for t in scan["tables"]:
        row = db().execute("SELECT layout FROM column_templates WHERE site_id=? AND signature=?",
                           (site_id, column_signature(t))).fetchone()
        if row:
            return json.loads(row["layout"])
    return None


MAP_FIELDS = [("", "להתעלם"), ("task", "משימה"), ("assignee", "אחראי / לטיפול"), ("target", "תאריך יעד"),
              ("topic", "נושא"), ("number", "מספר סעיף"), ("update", "עדכון / הערות")]


@app.route("/review/<int:review_id>/columns", methods=["GET", "POST"])
def review_columns(review_id):
    """Mapping the columns of a held file whose table was not read: the file is scanned for its columns and
    rows, each column gets a guessed field, the tasks it would give are shown, and it is taken in by that
    mapping. The mapping can be kept for the site, so the next file of the same shape is read by itself."""
    r = db().execute("SELECT * FROM mail_review WHERE id=?", (review_id,)).fetchone() or abort(404)
    site_id = r["site_id"]
    if site_id is None:
        if not current_contact()["is_admin"]:
            abort(403)
    elif not is_task_manager(current_contact(), site_id):
        abort(403)
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() if site_id else None
    back = url_for("protocol_desk", site_id=site_id) if site_id else url_for("admin_overview")
    if r["status"] != "ממתין":
        flash(f"הקובץ {r['filename']} כבר טופל.")
        return redirect(back)
    path = upload_file(r["file_path"]) if r["file_path"] else None
    if path is None:
        flash(f"הקובץ {r['filename']} כבר לא שמור בשרת. יש להעלות אותו שוב.")
        return redirect(back)
    try:
        scan = scan_with_pictures(path)
    except Exception as exc:
        scan = {"has_text": False, "tables": [], "error": str(exc)[:120]}
    tables = scan["tables"]
    form = request.form if request.method == "POST" else request.args
    ti = min(max(form.get("table", 0, type=int), 0), max(len(tables) - 1, 0))
    t = tables[ti] if tables else None
    cols, header_row, rows = [], False, []
    if t:
        if any(f"col_{i}" in form for i in range(t["columns"])):
            cols = [form.get(f"col_{i}", "") for i in range(t["columns"])]
            header_row = form.get("header") == "1"
        else:
            cols = list(t["guess"])
            header_row = t["header"] is not None
        cols = [c if c in COLUMN_FIELDS else "" for c in cols]
        if header_row and t["header"] is None and t["sample"]:
            header_cells = t["sample"][0]
        else:
            header_cells = t["header"] if header_row else None
        layout = {"columns": cols, "strategy": t["strategy"], "header": header_cells}
        rows = extract_mapped(path, cols, t["strategy"], header_cells) if "task" in cols else []
    if request.method == "POST" and t and form.get("go") == "1":
        if "task" not in cols:
            flash("צריך לבחור איזו עמודה היא המשימה.")
        elif not site_id:
            flash("קודם בוחרים אתר לקובץ במסך הניהול.")
        else:
            data = open(path, "rb").read()
            meta = {"message_id": r["message_id"], "received": r["received"], "sender": r["sender"], "subject": r["subject"]}
            typed = _normalize_day((form.get("date") or "").strip()) if form.get("date") else None
            ids = _ingest_pdf(site_id, data, r["filename"], kind=norm_kind(r["kind"] or "ביצוע"),
                              recipients=r["recipients"] or "", meta=meta, mode="keep_both",
                              fallback_date=typed, layout=layout)
            if form.get("remember") == "1":
                db().execute("INSERT INTO column_templates(site_id, signature, layout, created_at, created_by) "
                             "VALUES (?,?,?,?,?) ON CONFLICT(site_id, signature) DO UPDATE SET layout=excluded.layout",
                             (site_id, column_signature(t), json.dumps(layout, ensure_ascii=False),
                              dt.datetime.now().isoformat(timespec="seconds"), current_contact()["email"]))
            if ids:
                db().execute("UPDATE mail_review SET status='טופל' WHERE id=?", (review_id,))
                audit(site_id, "מיפוי עמודות וקליטה", f"{r['filename']}: {len(rows)} שורות, נוצרו {len(ids)} טיוטות")
                db().commit()
                return redirect(url_for("meeting_review", meeting_id=ids[0]))
            db().commit()
            again = db().execute("SELECT reason FROM mail_review WHERE filename=? AND status='ממתין' AND id!=? "
                                 "ORDER BY id DESC LIMIT 1", (r["filename"], review_id)).fetchone()
            if again:  # taken in again but held for another reason (e.g. no date): the new item replaces this one
                db().execute("UPDATE mail_review SET status='נדחה' WHERE id=?", (review_id,))
                db().commit()
                flash(f"העמודות נקראו, אבל הקובץ נעצר שוב: {again['reason']}")
                return redirect(back)
            flash("לא נוצרה טיוטה מהמיפוי הזה. בדקו את העמודות שנבחרו.")
    labels = dict(MAP_FIELDS)
    return page("מיפוי עמודות", """
<style>.mapt{border-collapse:collapse;width:100%;font-size:0.875rem}.mapt td,.mapt th{border:1px solid #DADDE3;padding:6px;vertical-align:top;text-align:right}
.mapt th{background:#EEF2F7;min-width:110px}.mapt select{width:100%;min-height:36px;border:1.5px solid #1B4F8C;border-radius:6px}
.mtask{border:1px solid #DADDE3;border-radius:10px;padding:8px 10px;margin:6px 0;background:#fff}</style>
<p><b><bdi class="fname">{{ r['filename'] }}</bdi></b>{% if s %} · {{ s['name'] }}{% endif %}</p>
{% if not t %}
{% if not scan.has_text and scan.scan_error == 'no_key' %}<p class="note" style="font-weight:700">הקובץ שמור כתמונות, בלי טקסט. קריאת תמונות עוד לא מוגדרת בשרת: צריך להוסיף בהגדרות Render את ANTHROPIC_API_KEY. אחרי זה הקובץ ייקרא כאן.</p>
{% elif not scan.has_text and scan.scan_error %}<p class="note" style="font-weight:700">הקובץ שמור כתמונות, וקריאת התמונות לא הצליחה ({{ scan.scan_error }}). נסו שוב בעוד כמה דקות.</p>
{% elif not scan.has_text %}<p class="note" style="font-weight:700">הקובץ שמור כתמונות, ולא נמצאה בו טבלת משימות. כנראה זה לא סיכום פגישה.</p>
{% else %}<p class="note" style="font-weight:700">לא נמצאה בקובץ טבלה, גם לא טבלה בלי קווים. כנראה זה לא סיכום פגישה (למשל אישור או מכתב).</p>{% endif %}
<form method="post" action="{{ url_for('mail_review_dismiss', review_id=r['id']) }}"><input type="hidden" name="next" value="{{ back }}"><button class="secondary">התעלם מהקובץ</button></form>
{% else %}
<p class="note">נמצאה טבלה: {{ t.columns }} עמודות, {{ t.rows }} שורות{% if t.strategy == 'text' %} (טבלה בלי קווים){% elif t.strategy == 'ocr' %} (נקראה מתמונות הקובץ: כדאי לעבור על המשימות לפני האישור){% endif %}. מתחת לכל עמודה בחרו מה היא. הניחוש כבר מסומן. העמודות מוצגות באותו סדר כמו בקובץ.</p>
{% if tables|length > 1 %}<p class="note">יש בקובץ עוד צורות טבלה: {% for x in tables %}{% if loop.index0 != ti %}<a href="?table={{ loop.index0 }}">{{ x.columns }} עמודות, {{ x.rows }} שורות</a> {% endif %}{% endfor %}</p>{% endif %}
<form method="post" id="mapform"><input type="hidden" name="table" value="{{ ti }}">
<div style="overflow-x:auto"><table class="mapt" dir="{{ 'rtl' if t.strategy == 'ocr' else 'ltr' }}"><tr>{% for c in cols %}<th dir="rtl"><select name="col_{{ loop.index0 }}" aria-label="עמודה {{ loop.index }}" onchange="this.form.submit()">{% for v, lbl in fields %}<option value="{{ v }}" {% if v == c %}selected{% endif %}>{{ lbl }}</option>{% endfor %}</select></th>{% endfor %}</tr>
{% if t.header %}<tr>{% for h in t.header %}<td dir="rtl" style="font-weight:700">{{ h }}</td>{% endfor %}</tr>{% endif %}
{% for row in t.sample[:6] %}<tr>{% for c in row %}<td dir="rtl">{{ c[:80] }}</td>{% endfor %}</tr>{% endfor %}</table></div>
<p><label><input type="checkbox" name="header" value="1" {% if header_row %}checked{% endif %} onchange="this.form.submit()"> השורה הראשונה היא כותרת, לא משימה</label></p>
<h3 style="margin:14px 0 4px">כך זה ייקלט: {{ rows|length }} משימות</h3>
{% if 'task' not in cols %}<p class="note" style="font-weight:700">בחרו איזו עמודה היא המשימה.</p>{% endif %}
{% for x in rows[:12] %}<div class="mtask"><b>{{ x.number }}.</b> {{ x.task }}{% if x.assignee %} · <b>{{ x.assignee }}</b>{% endif %}{% if x.target %} · עד {{ x.target }}{% endif %}{% if x.topic %} <span class="note">({{ x.topic }})</span>{% endif %}</div>{% endfor %}
{% if rows|length > 12 %}<p class="note">ועוד {{ rows|length - 12 }}.</p>{% endif %}
{% if rows and not rows[0].meeting_date and not named_date %}<p><label>תאריך הפגישה (לא נמצא בקובץ): <input name="date" placeholder="dd.mm.yy" required></label></p>{% endif %}
<p><label><input type="checkbox" name="remember" value="1" checked> לזכור את המיפוי לקבצים הבאים באתר הזה באותה תבנית</label></p>
<p><button class="primary" name="go" value="1" style="width:100%;min-height:48px;font-size:1.0625rem" {% if not rows %}disabled{% endif %}>קליטה ופתיחת הפרוטוקול</button></p></form>
<form method="post" action="{{ url_for('mail_review_dismiss', review_id=r['id']) }}"><input type="hidden" name="next" value="{{ back }}"><button class="secondary">זה לא פרוטוקול: התעלם</button></form>
{% endif %}
<p><a href="{{ back }}">חזרה</a></p>
""", r=r, s=s, scan=scan, t=t, tables=tables, ti=ti, cols=cols, rows=rows, header_row=header_row, back=back,
                fields=MAP_FIELDS, named_date=date_from_filename(r["filename"]))


@app.route("/admin/mail-review/<int:review_id>/ingest", methods=["POST"])
def mail_review_ingest(review_id):
    """Decision on a kept attachment: take it as a draft for the chosen site and kind.
    Allowed for the platform admin, and for a supervisor of the site it is taken for."""
    back = _safe_next(request.form.get("next"), url_for("admin_overview"))
    r = db().execute("SELECT * FROM mail_review WHERE id=?", (review_id,)).fetchone() or abort(404)
    if r["status"] != "ממתין":
        flash(f"הקובץ {r['filename']} כבר טופל.")
        return redirect(back)
    site_id = request.form.get("site_id", type=int) or r["site_id"]
    kind = norm_kind(request.form.get("kind", ""))
    mode = request.form.get("mode", "")
    open_after = mode == "open"  # 'open and check': taken in as keep_both, then the draft is opened for checking
    if open_after:
        mode = "keep_both"
    if not site_id or kind not in PROTOCOL_KINDS or mode not in ("replace", "keep_both"):
        abort(400)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    path = upload_file(r["file_path"])
    if path is None:
        flash(f"הקובץ {r['filename']} כבר לא שמור בשרת (נמחק בעדכון גרסה, לפני שהקבצים עברו לדיסק הקבוע). "
              f"יש להעלות אותו שוב, וללחוץ \"התעלם\" על הפריט הישן.")
        return redirect(back)
    with open(path, "rb") as fh:
        data = fh.read()
    meta = {"message_id": r["message_id"], "received": r["received"], "sender": r["sender"], "subject": r["subject"]}
    typed = (request.form.get("date_other") or "").strip() or (request.form.get("date") or "").strip()
    if not typed and (r["reason"] or "").startswith(NO_DATE_REASON):
        # taking it in without a date would only hold the file again: nothing is done, and the page says why
        flash(f"{r['filename']}: כתבו את תאריך הפגישה ואז לחצו שוב.")
        return redirect(back)
    fallback = _normalize_day(typed)
    if typed and not fallback:
        abort(400)
    # a date chosen for a file whose dates disagree is the protocol's date; otherwise it fills a missing date
    force = fallback if r["date_options"] else None
    if r["date_options"] and not force:
        abort(400)
    # The admin's column mapping, when the table could not be read: one field per column, left to right.
    layout = [request.form.get(f"col_{i}", "") for i in range(12) if f"col_{i}" in request.form]
    if any(f and f not in COLUMN_FIELDS for f in layout):
        abort(400)
    ids = _ingest_pdf(site_id, data, r["filename"], kind=kind, recipients=r["recipients"] or "",
                      meta=meta, mode=mode, fallback_date=fallback, layout=layout or None, force_date=force)
    db().execute("UPDATE mail_review SET status=?, site_id=?, kind=? WHERE id=?",
                 ("טופל" if ids else "לא נקלט", site_id, kind, review_id))
    _log_intake(site_id, "הקלטה מתור הבדיקה",
                f"{r['filename']} ({kind}, {mode}): נוצרו {len(ids)} טיוטות" if ids
                else f"{r['filename']} ({kind}, {mode}): לא נוצרה טיוטה")
    db().commit()
    if open_after and ids:
        return redirect(url_for("meeting_review", meeting_id=ids[0]))
    return redirect(back)


def no_date_count(rows):
    """How many held files wait only for a meeting date (the ones 'נסה שוב לזהות תאריך' reads again)."""
    return sum(1 for r in rows if (r["reason"] or "").startswith(NO_DATE_REASON))


app.jinja_env.globals["no_date_count"] = no_date_count


def _row_words(r):
    return task_hygiene.exact_text(r.get("task") or "") if isinstance(r, dict) else ""


def _same_day_kind(new_rows, old_rows):
    """How a held file's rows stand to a protocol of the same date already in the system:
    ('זהה', share) when every row is the same, ('גרסה מעודכנת', share) when most rows are, else ('פגישה נפרדת', share)."""
    a = {_row_words(r) for r in new_rows if _row_words(r)}
    b = {_row_words(r) for r in old_rows if _row_words(r)}
    if not a or not b:
        return "פגישה נפרדת", 0.0
    share = len(a & b) / max(len(a), len(b))
    if a == b:
        return "זהה", 1.0
    return ("גרסה מעודכנת" if share >= 0.6 else "פגישה נפרדת"), share


def _preview_counts(site_id, kind, rows, meeting_id=0):
    """What publishing these rows would do today: how many continue a task, change one, become a sub-task,
    are new, or are unsure (yellow). Read only."""
    fake = {"id": meeting_id, "site_id": site_id, "kind": kind, "meeting_date": None,
            "staged_rows": json.dumps(rows, ensure_ascii=False)}
    out, history_only = row_preview(fake)
    c = Counter(x["tag"] for x in out)
    return {"same": c["same"], "changed": c["changed"], "sub": c["sub"], "new": c["new"], "yellow": c["yellow"],
            "history_only": history_only}


def catch_up_report(site_id):
    """Read-only check of everything not yet published on a site, oldest first: each held file (what it is
    next to the protocols of its date, and what would be done with it) and each draft, with the tasks it
    would continue, change or open. Nothing is written: the work runs inside a savepoint that is rolled back."""
    d = db()
    d.execute("SAVEPOINT catch_up_check")
    items = []
    try:
        for r in d.execute("SELECT * FROM mail_review WHERE site_id=? AND status='ממתין' ORDER BY id", (site_id,)).fetchall():
            kind = norm_kind(r["kind"] or "ביצוע")
            item = {"source": "קובץ שנעצר", "name": r["filename"], "reason": r["reason"] or "", "day": None,
                    "what": "", "action": "", "others": [], "counts": None, "rid": r["id"], "kind": kind,
                    "group": "problem", "match": None}
            path = upload_file(r["file_path"]) if r["file_path"] else None
            if path is None:
                item.update(what="הקובץ לא שמור בשרת", action="להעלות אותו שוב, ולהתעלם מהפריט הישן")
                items.append(item)
                continue
            try:
                rows = extract_rows(path, image_dir=None)
            except Exception as exc:  # a file the reader cannot open is reported, not raised
                item.update(what="הקובץ לא נקרא", action=f"לבדוק את הקובץ ({str(exc)[:80]})")
                items.append(item)
                continue
            named = date_from_filename(r["filename"])
            inner = sorted({parse_date(x.get("meeting_date")) for x in rows if x.get("meeting_date")} - {None})
            day = named or (inner[-1] if inner else None)
            item["day"] = day.isoformat() if hasattr(day, "isoformat") else day
            if not rows:
                item.update(what="לא נמצאו שורות", action="למפות את עמודות הטבלה, או להתעלם", map=True)
                items.append(item)
                continue
            if day is None:
                item.update(what="אין תאריך", action="לבחור תאריך ואז לקלוט")
                items.append(item)
                continue
            for x in rows:
                x["meeting_date"] = _ddmmyy(item["day"])
            group = kind_group(kind)
            same_day = d.execute(f"SELECT * FROM meetings WHERE site_id=? AND kind IN ({','.join('?' * len(group))}) "
                                 f"AND meeting_date IS ?", (site_id, *group, item["day"])).fetchall()
            best = None
            for m in same_day:
                k, share = _same_day_kind(rows, json.loads(m["staged_rows"] or "[]"))
                item["others"].append({"title": protocol_title(m), "status": "פורסם" if m["status"] == "published" else "טיוטה",
                                       "kind": k, "share": round(share * 100)})
                order = {"זהה": 0, "גרסה מעודכנת": 1, "פגישה נפרדת": 2}
                if best is None or order[k] < order[best[0]]:
                    best = (k, m)
            if best is None:
                item.update(what="אין עוד סיכום לתאריך הזה", action="לקלוט", group="separate")
            elif best[0] == "זהה":
                item.update(what="זהה לסיכום שכבר במערכת", action="להתעלם: כבר נקלט", group="same")
            elif best[0] == "גרסה מעודכנת":
                item.update(what="גרסה מעודכנת של סיכום שכבר במערכת", group="update",
                            match={"id": best[1]["id"], "status": best[1]["status"], "title": protocol_title(best[1])},
                            action="להחליף את הטיוטה" if best[1]["status"] != "published" else "לקלוט: רק השינויים יעדכנו משימות")
            else:
                item.update(what="פגישה נפרדת באותו יום", action="לקלוט ולשמור את שני הסיכומים", group="separate")
            if best is None or best[0] != "זהה":
                item["counts"] = _preview_counts(site_id, kind, rows)
            items.append(item)
        for m in d.execute("SELECT * FROM meetings WHERE site_id=? AND status!='published'", (site_id,)).fetchall():
            out, history_only = row_preview(m)
            c = Counter(x["tag"] for x in out)
            items.append({"source": "טיוטה", "name": protocol_title(m), "reason": "", "day": m["meeting_date"],
                          "what": "טיוטה שמחכה לאישור", "action": "לאשר במסך הפרוטוקול", "others": [], "mid": m["id"],
                          "counts": {"same": c["same"], "changed": c["changed"], "sub": c["sub"], "new": c["new"],
                                     "yellow": c["yellow"], "history_only": history_only}})
    finally:
        d.execute("ROLLBACK TO catch_up_check")
        d.execute("RELEASE catch_up_check")
    items.sort(key=lambda i: (i["day"] is None, i["day"] or "", i["source"] != "טיוטה"))
    return items


CATCH_UP_CHOICES = [("dismiss", "להתעלם: כבר נקלט"), ("replace", "להחליף את הסיכום הקיים"),
                    ("both", "לקלוט כפגישה נוספת"), ("leave", "להשאיר לטיפול ידני")]
CATCH_UP_DEFAULT = {"same": "dismiss", "update": "replace", "separate": "both"}


def _catch_up_take(site_id, r, kind, day, replace_id=None):
    """Take one held file in as a draft of its date; an updated version first removes the draft it replaces.
    A published protocol is never removed: its update is taken in beside it and only adds what changed."""
    path = upload_file(r["file_path"])
    if path is None:
        return []
    if replace_id:
        old = db().execute("SELECT * FROM meetings WHERE id=? AND site_id=?", (replace_id, site_id)).fetchone()
        if old is not None and old["status"] != "published":
            db().execute("DELETE FROM meetings WHERE id=?", (replace_id,))
            audit(site_id, "החלפת טיוטה בקליטה מרוכזת", f"{protocol_title(old)} הוחלף ב-{r['filename']}")
    with open(path, "rb") as fh:
        data = fh.read()
    meta = {"message_id": r["message_id"], "received": r["received"], "sender": r["sender"], "subject": r["subject"]}
    ids = _ingest_pdf(site_id, data, r["filename"], kind=kind, recipients=r["recipients"] or "", meta=meta,
                      mode="keep_both", force_date=_ddmmyy(day) if day else None)
    db().execute("UPDATE mail_review SET status=? WHERE id=?", ("טופל" if ids else "לא נקלט", r["id"]))
    _log_intake(site_id, "קליטה מרוכזת", f"{r['filename']}: נוצרו {len(ids)} טיוטות")
    return ids


def _catch_up_run(site_id):
    """Approve the site's drafts oldest first while nothing needs a person; stop at the first that does.
    Returns (approved count, the draft that waits, or None)."""
    approved = 0
    while True:
        m = db().execute("SELECT * FROM meetings WHERE site_id=? AND status!='published' "
                         "ORDER BY meeting_date IS NULL, meeting_date, id LIMIT 1", (site_id,)).fetchone()
        if m is None:
            return approved, None
        if not m["meeting_date"] or other_site_named(site_id, m["title"], m["source_name"]) or review_cards(m):
            return approved, m
        publish_meeting(m["id"])
        audit(site_id, "אישור בקליטה מרוכזת", protocol_title(m))
        db().commit()
        approved += 1


@app.route("/sites/<int:site_id>/catch-up", methods=["GET", "POST"])
def catch_up(site_id):
    """The catch-up wizard: (1) sort the held files once, a whole group at a time; (2) take them in and approve
    the drafts in date order, each continuing the tasks of the one before; (3) stop only where a person decides."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not can_approve_protocols(current_contact(), site_id) or not is_task_manager(current_contact(), site_id):
        abort(403)
    if request.method == "POST":
        if request.form.get("action") == "sort":
            items = {i["rid"]: i for i in catch_up_report(site_id) if i.get("rid") and i["group"] != "problem"}
            taken = dismissed = 0
            for rid, i in sorted(items.items(), key=lambda x: (x[1]["day"] or "", x[0])):
                choice = request.form.get(f"do_{rid}", CATCH_UP_DEFAULT.get(i["group"], "leave"))
                r = db().execute("SELECT * FROM mail_review WHERE id=? AND site_id=? AND status='ממתין'", (rid, site_id)).fetchone()
                if r is None or choice == "leave":
                    continue
                if choice == "dismiss":
                    db().execute("UPDATE mail_review SET status='נדחה' WHERE id=?", (rid,))
                    dismissed += 1
                elif choice in ("replace", "both"):
                    replace_id = (i["match"] or {}).get("id") if choice == "replace" else None
                    taken += bool(_catch_up_take(site_id, r, i["kind"], i["day"], replace_id))
            audit(site_id, "מיון בקליטה מרוכזת", f"נקלטו {taken}, הוסרו {dismissed}")
            db().commit()
            flash(f"המיון בוצע: {taken} קבצים נקלטו כטיוטות, {dismissed} הוסרו ככפולים. עכשיו אפשר לקלוט לפי הסדר.")
        elif request.form.get("action") == "run":
            approved, waiting = _catch_up_run(site_id)
            if waiting is not None:
                session["catch_up_site"] = site_id
                flash(f"אושרו {approved} פרוטוקולים לפי הסדר. {protocol_title(waiting)} צריך את ההכרעה שלך: "
                      f"אחרי האישור תחזור לכאן ותמשיך.")
                return redirect(url_for("meeting_review", meeting_id=waiting["id"]))
            session.pop("catch_up_site", None)
            flash(f"אושרו {approved} פרוטוקולים לפי הסדר. לא נשאר מה לקלוט.")
        return redirect(url_for("catch_up", site_id=site_id))
    report = catch_up_report(site_id)
    held = [i for i in report if i.get("rid") and i["group"] != "problem"]
    problems = [i for i in report if i.get("rid") and i["group"] == "problem"]
    drafts = db().execute("SELECT * FROM meetings WHERE site_id=? AND status!='published' "
                          "ORDER BY meeting_date IS NULL, meeting_date, id", (site_id,)).fetchall()
    groups = Counter(i["group"] for i in held)
    return page("השלמת פרוטוקולים", """
<style>.cstep{background:#fff;border:1px solid #DADDE3;border-radius:12px;padding:14px 16px;margin:0 0 14px}.cstep.off{opacity:.55}
.cgrp{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}.cgrp span{border-radius:999px;padding:6px 12px;font-weight:700}
.cstep h2{margin:0 0 6px;font-size:1.1875rem}.cstep button.primary{min-height:48px;width:100%;font-size:1.0625rem}</style>
<p class="note">קליטה מרוכזת: מיון הקבצים שנעצרו פעם אחת, קליטה לפי סדר התאריכים כך שכל פרוטוקול ממשיך ומאחד את המשימות של הקודם, ועצירה רק בפרוטוקול שיש בו הכרעה. <a href="{{ url_for('catch_up_check', site_id=s['id']) }}">הדוח המלא (בלי שינוי)</a></p>
<section class="cstep{% if not held %} off{% endif %}"><h2>שלב 1: מה זה כל קובץ</h2>
{% if held %}<div class="cgrp"><span style="background:#F3FAF4">זהים לקובץ שכבר נקלט: {{ groups['same'] }}</span><span style="background:#FFF8EE">גרסה מעודכנת: {{ groups['update'] }}</span><span style="background:#EEF4FF">פגישה נפרדת או תאריך חדש: {{ groups['separate'] }}</span></div>
<form method="post"><input type="hidden" name="action" value="sort">
<div style="overflow-x:auto"><table class="cards"><tr><th>תאריך</th><th>קובץ</th><th>מה זה</th><th>לעשות</th></tr>
{% for i in held %}<tr><td data-label="תאריך">{{ i.day|ddmmyy if i.day else '—' }}</td><td data-label="קובץ">{{ i.name }}{% if i.match %}<div class="note">מול: {{ i.match.title }} ({{ 'פורסם' if i.match.status == 'published' else 'טיוטה' }})</div>{% endif %}</td>
<td data-label="מה זה"><b>{{ i.what }}</b>{% for o in i.others %}<div class="note">{{ o.title }}: {{ o.share }}% שורות זהות</div>{% endfor %}</td>
<td data-label="לעשות"><select name="do_{{ i.rid }}" aria-label="מה לעשות ב-{{ i.name }}">{% for v, label in choices %}{% if v != 'replace' or i.match %}<option value="{{ v }}" {% if v == defaults.get(i.group) %}selected{% endif %}>{{ label }}</option>{% endif %}{% endfor %}</select></td></tr>{% endfor %}</table></div>
<p><button class="primary">אישור המיון: קליטה של מה שנבחר</button></p></form>
{% else %}<p>אין קבצים שנעצרו למיון.</p>{% endif %}
{% if problems %}<p class="note">{{ problems|length }} קבצים צריכים טיפול ידני (אין שורות, אין תאריך או שהקובץ לא שמור) ונשארים במסך הפרוטוקולים.</p>{% endif %}</section>
<section class="cstep{% if held or not drafts %} off{% endif %}"><h2>שלב 2: קליטה לפי סדר התאריכים</h2>
<p>{{ drafts|length }} טיוטות{% if drafts %}, מ-{{ drafts[0]['meeting_date']|ddmmyy }} עד {{ drafts[-1]['meeting_date']|ddmmyy }}{% endif %}. פרוטוקול שאין בו מה להכריע מאושר לבד, וכל אחד ממשיך את המשימות של הקודם.</p>
{% if drafts and not held %}<form method="post"><input type="hidden" name="action" value="run"><button class="primary">קליטה לפי הסדר</button></form>{% elif held %}<p class="note">קודם מסיימים את שלב 1.</p>{% endif %}</section>
<section class="cstep off"><h2>שלב 3: רק מה שצריך אותך</h2><p>הקליטה נעצרת בפרוטוקול שיש בו סעיף לא ברור, ופותחת אותו במסך הפרוטוקול. אחרי האישור חוזרים לכאן וממשיכים.</p></section>
<p><a href="{{ url_for('protocol_desk', site_id=s['id']) }}">חזרה למסך הפרוטוקולים</a></p>
""", s=s, held=held, problems=problems, drafts=drafts, groups=groups, choices=CATCH_UP_CHOICES, defaults=CATCH_UP_DEFAULT)


@app.route("/sites/<int:site_id>/catch-up-check")
def catch_up_check(site_id):
    """The read-only report before a bulk catch-up: what each held file and draft is, and what would happen."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not can_approve_protocols(current_contact(), site_id):
        abort(403)
    items = catch_up_report(site_id)
    summary = Counter(i["what"] for i in items)
    return page("בדיקת קליטה מרוכזת", """
<p class="note">בדיקה בלבד: שום דבר לא נקלט, לא נמחק ולא מתפרסם. לכל קובץ שנעצר ולכל טיוטה באתר, מהתאריך הישן לחדש: מה הוא, מה מוצע לעשות בו, ומה יקרה למשימות. המספרים מחושבים מול המשימות שכבר באתר. בקליטה לפי הסדר כל פרוטוקול ימשיך את הקודם, ולכן חלק מה"חדשות" יתגלו כהמשך.</p>
<div class="chips">{% for k, n in summary.most_common() %}<span style="border:1px solid #DADDE3;border-radius:999px;padding:4px 12px;background:#fff">{{ k }} <b>{{ n }}</b></span>{% endfor %}</div>
{% if not items %}<p>אין באתר קבצים שנעצרו או טיוטות.</p>{% else %}
<div style="overflow-x:auto"><table class="cards"><tr><th>תאריך</th><th>מה</th><th>קובץ</th><th>מה זה</th><th>מוצע</th><th>משימות</th><th>מול סיכומים באותו תאריך</th></tr>
{% for i in items %}<tr><td data-label="תאריך">{{ i.day|ddmmyy if i.day else '—' }}</td><td data-label="מה">{{ i.source }}</td>
<td data-label="קובץ">{% if i.mid %}<a href="{{ url_for('meeting_review', meeting_id=i.mid) }}">{{ i.name }}</a>{% else %}{{ i.name }}{% endif %}</td>
<td data-label="מה זה"><b>{{ i.what }}</b></td><td data-label="מוצע">{{ i.action }}{% if i.map %} <a href="{{ url_for('review_columns', review_id=i.rid) }}">מיפוי עמודות</a>{% endif %}</td>
<td data-label="משימות">{% if i.counts %}{% set c = i.counts %}{{ c.same + c.changed }} ממשיכות ({{ c.changed }} עם שינוי) · {{ c.sub }} תת-משימות · {{ c.new }} חדשות{% if c.yellow %} · <b>{{ c.yellow }} לא ברורות</b>{% endif %}{% if c.history_only %}<div class="note">ישן מהפרוטוקול האחרון: יוסיף היסטוריה בלבד</div>{% endif %}{% else %}—{% endif %}</td>
<td data-label="מול סיכומים באותו תאריך">{% for o in i.others %}<div>{{ o.title }} ({{ o.status }}): {{ o.kind }}, {{ o.share }}% שורות זהות</div>{% else %}—{% endfor %}</td></tr>{% endfor %}</table></div>{% endif %}
<p><a href="{{ url_for('protocol_desk', site_id=s['id']) }}">חזרה למסך הפרוטוקולים</a></p>
""", s=s, items=items, summary=summary)


@app.route("/sites/<int:site_id>/held/retry-dates", methods=["POST"])
def site_held_retry_dates(site_id):
    """Reads again, through the intake queue, every file of the site held only because no date was found:
    the engine has learned more ways to find the date since. Each file becomes a draft, or is held again
    with the reason found now."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    me = current_contact()
    who = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip()
    sent = 0
    for r in db().execute("SELECT * FROM mail_review WHERE site_id=? AND status='ממתין' AND reason LIKE ?",
                          (site_id, NO_DATE_REASON + "%")).fetchall():
        path = upload_file(r["file_path"])
        if path is None:
            continue  # the file is gone: it stays held, and the page says so
        with open(path, "rb") as fh:
            enqueue_protocol(site_id, norm_kind(r["kind"] or "ביצוע"), r["filename"], fh.read(), who)
        db().execute("UPDATE mail_review SET status='נשלח לקליטה חוזרת' WHERE id=?", (r["id"],))
        sent += 1
    db().commit()
    if sent:
        kick_intake_worker()
        flash(f"{sent} קבצים נשלחו לקליטה חוזרת. כל קובץ שהתאריך שלו זוהה יהפוך לטיוטה; "
              f"קובץ שעדיין אין בו תאריך יחזור לרשימה. המצב של כל קובץ מופיע בתור הקליטה.")
    else:
        flash("אין קבצים שממתינים לתאריך.")
    return redirect(url_for("site_protocols", site_id=site_id) + "#intake")


@app.route("/sites/<int:site_id>/held/dismiss", methods=["POST"])
def site_held_dismiss(site_id):
    """'Ignore' for several held files of one site at once (the site's task managers)."""
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    ids = [int(i) for i in request.form.getlist("ids") if i.isdigit()]
    done = 0
    for rid in ids:
        done += db().execute("UPDATE mail_review SET status='נדחה' WHERE id=? AND site_id=? AND status='ממתין'",
                             (rid, site_id)).rowcount
    db().commit()
    flash(f"{done} קבצים הוסרו מהרשימה." if done else "לא סומנו קבצים.")
    return redirect(url_for("site_protocols", site_id=site_id))


@app.route("/admin/mail-review/<int:review_id>/dismiss", methods=["POST"])
def mail_review_dismiss(review_id):
    r = db().execute("SELECT * FROM mail_review WHERE id=?", (review_id,)).fetchone() or abort(404)
    if r["site_id"] is None:
        if not current_contact()["is_admin"]:
            abort(403)
    elif not is_task_manager(current_contact(), r["site_id"]):
        abort(403)
    db().execute("UPDATE mail_review SET status='נדחה' WHERE id=? AND status='ממתין'", (review_id,))
    db().commit()
    return redirect(_safe_next(request.form.get("next"), url_for("admin_overview")))


@app.route("/admin/mail", methods=["POST"])
def mail_admin_update():
    if not current_contact()["is_admin"]:
        abort(403)
    action = request.form.get("action")
    if action == "add_sender":
        email = request.form.get("email", "").strip().lower()
        if re.fullmatch(EMAIL_PATTERN, email):
            db().execute("INSERT OR IGNORE INTO mail_senders(email) VALUES (?)", (email,))
    elif action == "del_sender":
        db().execute("DELETE FROM mail_senders WHERE email=?", (request.form.get("email", ""),))
    elif action == "set_keyword":
        db().execute("UPDATE sites SET mail_keyword=? WHERE id=?",
                     (request.form.get("keyword", "").strip(), request.form.get("site_id")))
    else:
        abort(400)
    db().commit()
    return redirect(url_for("admin_overview"))


@app.route("/admin/sites/<int:site_id>/rename", methods=["POST"])
def admin_site_rename(site_id):
    """Admin renames a project. The name must be non-empty, at most 60 characters, and not used by another site."""
    if not current_contact()["is_admin"]:
        abort(403)
    d = db()
    d.execute("SELECT id FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    name = (request.form.get("name") or "").strip()
    if not name or len(name) > 60:
        flash("שם הפרויקט חייב להיות בין 1 ל-60 תווים.")
        return redirect(url_for("admin_overview"))
    clash = d.execute("SELECT id FROM sites WHERE name=? AND id != ?", (name, site_id)).fetchone()
    if clash:
        flash("כבר קיים פרויקט בשם הזה.")
        return redirect(url_for("admin_overview"))
    d.execute("UPDATE sites SET name=? WHERE id=?", (name, site_id))
    d.commit()
    flash("שם הפרויקט עודכן.")
    return redirect(url_for("admin_overview"))


@app.route("/admin/sites/<int:site_id>/delete", methods=["POST"])
def admin_site_delete_request(site_id):
    """Deleting a site needs approval: a link goes to the owner's mailbox and nothing is deleted yet."""
    me = current_contact()
    if not me["is_admin"]:
        abort(403)
    s_row = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    token = secrets.token_urlsafe(24)
    now = dt.datetime.now()
    db().execute("INSERT INTO site_delete_requests(token_hash, site_id, requested_by, created_at, expires_at) VALUES (?,?,?,?,?)",
                 (hashlib.sha256(token.encode()).hexdigest(), site_id, me["email"],
                  now.isoformat(timespec="minutes"), (now + dt.timedelta(days=2)).isoformat(timespec="minutes")))
    link = url_for("admin_site_delete_approve", token=token, _external=True)
    body = (f'בקשה למחיקת האתר "{s_row["name"]}" נשלחה על ידי {me["email"]}. '
            f"כל נתוני האתר יימחקו לצמיתות לאחר אישור. לאישור פתחו את הקישור (בתוקף יומיים): {link}")
    enqueue(site_id, dev_contact(), body, "מחיקת אתר", channel="email")
    db().commit()
    return page("בקשת המחיקה נשלחה", '<p>הבקשה נשלחה לאישור בעל הפרויקט. האתר לא יימחק לפני האישור.</p><p><a href="/admin">חזרה לניהול כללי</a></p>')


@app.route("/admin/approve-delete/<token>", methods=["GET", "POST"])
def admin_site_delete_approve(token):
    row = db().execute("SELECT * FROM site_delete_requests WHERE token_hash=?",
                       (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    if row is None or row["expires_at"] < dt.datetime.now().isoformat(timespec="minutes"):
        abort(404)
    s_row = db().execute("SELECT * FROM sites WHERE id=?", (row["site_id"],)).fetchone()
    name = s_row["name"] if s_row else ""
    if request.method == "POST":
        if s_row is not None:
            delete_site_data(row["site_id"])
        return page("האתר נמחק", f'<p>האתר "{name}" וכל נתוניו נמחקו.</p>')
    if s_row is None:
        abort(404)
    return page("אישור מחיקת אתר", """
<p>לאישור מחיקת האתר "{{ name }}" וכל נתוניו (משימות, פרוטוקולים, תוכניות ויומנים) לחצו על האישור. הפעולה אינה הפיכה.</p>
<form method="post"><button>אישור מחיקה סופית</button></form>""", name=name)


def reset_site_protocols(site_id):
    """Remove every protocol of a site, its drafts, and the tasks that came from them with
    everything recorded against those tasks. Contacts, the site, plans and manual decisions stay."""
    d = db()
    task_ids = [r[0] for r in d.execute("SELECT id FROM tasks WHERE site_id=?", (site_id,)).fetchall()]
    for table in ("task_status_log", "task_comments", "task_docs", "task_links", "task_assignments",
                  "task_closure_pending", "task_targets", "task_occurrences", "task_images"):
        for tid in task_ids:
            d.execute(f"DELETE FROM {table} WHERE task_id=?", (tid,))
    d.execute("DELETE FROM admin_queue WHERE site_id=?", (site_id,))
    d.execute("DELETE FROM tasks WHERE site_id=?", (site_id,))
    d.execute("DELETE FROM meetings WHERE site_id=?", (site_id,))
    d.commit()


@app.route("/sites/<int:site_id>/guest-link", methods=["POST"])
def site_guest_link(site_id):
    """Administrator only: a link that opens the site read-only, without a password, for one hour."""
    if not current_contact() or not current_contact()["is_admin"]:
        abort(403)
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    purge_expired_guests()
    token = secrets.token_urlsafe(24)
    expires = (dt.datetime.now() + dt.timedelta(hours=1)).isoformat(timespec="minutes")
    email = f"guest-{secrets.token_hex(6)}@guest.invalid"
    cur = db().execute(
        "INSERT INTO contacts(email, first_name, last_name, is_guest, guest_token_hash, expires_at) VALUES (?,?,?,?,?,?)",
        (email, "אורח", "לשעה", 1, hashlib.sha256(token.encode()).hexdigest(), expires))
    db().execute("INSERT INTO memberships(site_id, contact_id, site_role, permission) VALUES (?,?,?,?)",
                 (site_id, cur.lastrowid, "בעלי דירות", "צפייה"))
    db().commit()
    link = url_for("guest_enter", token=token, _external=True)
    return page("קישור גישה לשעה", """<p>הקישור פעיל עד {{ expires }} בלבד, לצפייה בלבד ללא סיסמה.</p>
<p><input value="{{ link }}" readonly style="width:100%" onclick="this.select()"></p>
<p><a href="{{ url_for('site_manage', site_id=site_id) }}">חזרה לניהול האתר</a></p>""", expires=expires.replace("T", " "), link=link, site_id=site_id)


def purge_expired_guests():
    """A one-hour guest leaves nothing behind: once the hour is over the guest record and its site role go."""
    now = dt.datetime.now().isoformat(timespec="minutes")
    gone = [r[0] for r in db().execute(
        "SELECT id FROM contacts WHERE is_guest=1 AND (expires_at IS NULL OR expires_at < ?)", (now,)).fetchall()]
    for cid in gone:
        db().execute("DELETE FROM memberships WHERE contact_id=?", (cid,))
        db().execute("DELETE FROM contacts WHERE id=?", (cid,))
    if gone:
        db().commit()
    return len(gone)


@app.route("/guest/<token>")
def guest_enter(token):
    purge_expired_guests()
    h = hashlib.sha256(token.encode()).hexdigest()
    row = db().execute("SELECT * FROM contacts WHERE is_guest=1 AND guest_token_hash=?", (h,)).fetchone()
    if row is None or not row["expires_at"] or row["expires_at"] < dt.datetime.now().isoformat(timespec="minutes"):
        return page("הקישור פג תוקף", "<p>הקישור אינו פעיל יותר. בקשו מהמנהל קישור חדש.</p>"), 410
    start_session(row["id"])
    m = db().execute("SELECT site_id FROM memberships WHERE contact_id=? LIMIT 1", (row["id"],)).fetchone()
    return redirect(url_for("site_view", site_id=m["site_id"]) if m else url_for("sites"))


@app.route("/sites/<int:site_id>/protocols/reset", methods=["POST"])
def site_protocols_reset(site_id):
    """Administrator only (not listed in SECTION_OF). Needs the typed confirmation."""
    if not current_contact()["is_admin"]:
        abort(403)
    s_row = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if request.form.get("confirm", "").strip() != "מחק הכול":
        return page("מחיקת פרוטוקולים", """<p>לא נמחק דבר. כדי לאשר יש לכתוב בדיוק: מחק הכול</p>
<p><a href="{{ url_for('site_protocols', site_id=s['id']) }}">חזרה למאגר הפרוטוקולים</a></p>""",
                    s=s_row, url_for=url_for), 400
    reset_site_protocols(site_id)
    return redirect(url_for("site_protocols", site_id=site_id))


@app.route("/sites/<int:site_id>/protocols/publish", methods=["POST"])
def site_protocols_publish(site_id):
    """Publish the chosen drafts (or every draft with all=1), oldest protocol date first."""
    db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if request.form.get("all"):
        ids = [r[0] for r in db().execute(
            "SELECT id FROM meetings WHERE site_id=? AND status!='published'", (site_id,)).fetchall()]
    else:
        ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
    if not ids:
        return redirect(url_for("site_protocols", site_id=site_id))
    marks = ",".join("?" * len(ids))
    drafts = db().execute(
        f"SELECT id FROM meetings WHERE site_id=? AND status!='published' AND id IN ({marks}) "
        "ORDER BY meeting_date IS NULL, meeting_date, id", (site_id, *ids)).fetchall()
    for r in drafts:
        publish_meeting(r["id"])
    return redirect(url_for("site_protocols", site_id=site_id))


# A held file's short state and its one next step on the protocols screen, by why it was held.
HELD_STATE = [
    (NO_DATE_REASON, "חסר תאריך", "להזין תאריך"),
    ("קובץ זהה כבר נקלט", "כבר נקלט", "להתעלם"),
    ("כבר יש סיכום אחר לאותו תאריך", "יש כבר סיכום לאותו תאריך", "להשוות ולהחליט"),
    ("לא נמצאו שורות בקובץ", "הטבלה לא נקראה", "למפות עמודות או להתעלם"),
    ("תבנית טבלה לא מזוהה", "טבלה לא מזוהה", "למפות עמודות"),
    ("התאריך בשם הקובץ שונה", "שני תאריכים שונים", "לבחור תאריך"),
    ("מייל בלי קובץ PDF", "אין קובץ", "להתעלם"),
]


def _iso_to_ddmmyy(text):
    """'2026-12-02' or '2026-12-02T10:30' as 02.12.26; other text as is."""
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", text or "")
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}" if m else (text or "")


def desk_incoming(held, drafts):
    """Held files and drafts as one list for the protocols screen, oldest first. Each item has its kind
    (held/draft), a short state, the one next step, and the date it is sorted by."""
    out = []
    for r in held:
        reason = r["reason"] or ""
        state, action = "צריך בדיקה", "לטפל בקובץ"
        for start, st, act in HELD_STATE:
            if reason.startswith(start):
                state, action = st, act
                break
        out.append({"kind": "held", "r": r, "state": state, "action": action, "key": (r["received"] or "")[:10],
                    "when": _iso_to_ddmmyy(r["received"]), "same_day": reason.startswith("כבר יש סיכום אחר לאותו תאריך")})
    for d in drafts:
        m = d["m"]
        staged = [r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")]
        decided = sum(1 for r in staged if r.get("decided"))
        if not staged:
            state, style, action = "לא זוהו סעיפים", "background:#FDE2E1;color:#8E1B1B", "לבדוק את הטיוטה"
        elif decided:
            state, style, action = f"בטיפול: {decided} הכרעות נשמרו", "background:#E3EEFB;color:#1B4F8C", "להמשיך בטיפול"
        else:
            state, style, action = "מוכן לבדיקה", "background:#DFF5E3;color:#1D6B33", "לבדוק ולאשר"
        out.append({"kind": "draft", "r": d, "state": state, "style": style, "action": action,
                    "key": m["meeting_date"] or "", "when": _iso_to_ddmmyy(m["meeting_date"])})
    out.sort(key=lambda i: (i["key"] == "", i["key"]))
    return out


@app.route("/sites/<int:site_id>/protocol-desk")
def protocol_desk(site_id):
    """The site's protocols waiting for approval: held files to take in, drafts to handle on the one protocol screen."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not can_approve_protocols(current_contact(), site_id):
        abort(403)
    held = db().execute("SELECT * FROM mail_review WHERE site_id=? AND status='ממתין' ORDER BY id DESC", (site_id,)).fetchall()
    drafts = [{"m": m, "rows": len([r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")])}
              for m in db().execute("SELECT * FROM meetings WHERE site_id=? AND status!='published' "
                                    "ORDER BY meeting_date IS NULL, meeting_date, id", (site_id,)).fetchall()]
    left = inbox_count(site_id) if is_task_manager(current_contact(), site_id) else 0
    return page("מסך הפרוטוקולים - " + s["name"], """
<p><a href="{{ url_for('site_protocols', site_id=s['id']) }}">חזרה לכל הפרוטוקולים</a></p>
{% if left %}<div id="left" style="background:#FFF3E0;border:1px solid #F0C98A;border-radius:10px;padding:10px 14px;margin:0 0 12px">
<b>החלטות שנשארו מפרוטוקולים קודמים ({{ left }})</b>
<p class="note" style="margin:4px 0 8px">משימות מפרוטוקולים שפורסמו לפני שהמסך האחד נכנס, או שלא הוכרעו בו: שורות שלא זוהו, משימות שנעלמו ומשימות בלי אחראי. זו עבודה חד-פעמית. כשהיא תסתיים החלק הזה ייעלם, ופרוטוקול שמאושר במסך האחד לא מוסיף לכאן.</p>
<a href="{{ url_for('site_inbox', site_id=s['id'], meeting='all') }}" style="display:inline-block;padding:8px 16px;background:#fff;border:1px solid var(--ink);color:var(--ink);border-radius:8px;text-decoration:none;font-weight:700">טיפול בהחלטות שנשארו</a></div>{% endif %}
<div class="desk-sum" style="display:flex;gap:12px;align-items:center;background:#fff;border:1px solid #DADDE3;border-radius:14px;padding:12px 14px;margin:0 0 10px">
<b style="font-size:1.875rem;color:var(--brand)">{{ incoming|length }}</b>
<span style="line-height:1.4">{{ 'פרוטוקולים מחכים לך' if incoming else 'אין פרוטוקולים שמחכים לך' }}<br><span class="note">{{ held|length }} קבצים שנעצרו · {{ drafts|length }} טיוטות</span></span>
<a href="{{ url_for('meeting_upload', site_id=s['id']) }}" style="margin-inline-start:auto;padding:8px 12px;border:1px solid #DADDE3;border-radius:10px;text-decoration:none;color:var(--ink);font-weight:700">+ העלאה</a></div>
{% if incoming|length > 1 %}<p style="margin:0 0 8px"><a href="{{ url_for('catch_up', site_id=s['id']) }}" style="display:inline-block;padding:10px 14px;border:1px solid var(--ink);border-radius:10px;text-decoration:none;color:var(--ink);font-weight:700">קליטה מרוכזת של כל הממתינים</a> <a href="{{ url_for('catch_up_check', site_id=s['id']) }}" class="note">בדיקה בלבד</a></p>{% endif %}
{% if incoming %}<div id="desk-filter" style="display:flex;gap:6px;flex-wrap:wrap;margin:0 0 8px">
<button type="button" data-f="" class="dchip on">הכול {{ incoming|length }}</button>
{% if held %}<button type="button" data-f="held" class="dchip">חסר משהו {{ held|length }}</button>{% endif %}
{% if drafts %}<button type="button" data-f="draft" class="dchip">בבדיקה {{ drafts|length }}</button>{% endif %}</div>
<p class="note" style="margin:0 0 8px">הישן למעלה. כל פרוטוקול מטופל פעם אחת: קובץ שנעצר הופך לטיוטה, וטיוטה מאושרת במסך הפרוטוקול האחד.</p>{% endif %}
<div id="incoming">
{% for it in incoming %}{% set r = it.r %}
<div class="desk-card desk-item" data-kind="{{ it.kind }}" style="border:1px solid #DADDE3;border-radius:14px;padding:12px;margin:8px 0;background:#fff">
{% if it.kind == 'held' %}
<div style="font-weight:700;line-height:1.4"><bdi class="fname">{{ r['filename'] }}</bdi></div>
<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px"><span class="note">קובץ{% if r['received'] %} · הועלה {{ it.when }}{% endif %}{% if r['subject'] %} · {{ r['subject'] }}{% endif %}</span>
<span class="dstate" style="margin-inline-start:auto;background:#FDE2E1;color:#8E1B1B">נעצר: {{ it.state }}</span></div>
<details class="dact" style="margin-top:8px"><summary class="dbtn">{{ it.action }}</summary>
<div class="note" style="margin:8px 0 4px">{{ r['reason'] }}</div>
<div style="font-weight:600;color:#1B4F8C;margin:4px 0">{{ held_advice(r) }}</div>
<form method="post" action="{{ url_for('mail_review_ingest', review_id=r['id']) }}" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:6px">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><input type="hidden" name="site_id" value="{{ s['id'] }}"><input type="hidden" name="next" value="{{ url_for('protocol_desk', site_id=s['id']) }}">
{{ review_date_field(r) }}
<label>סוג <select name="kind">{% for k in kinds %}<option {% if (r['kind'] or 'ביצוע') == k %}selected{% endif %}>{{ k }}</option>{% endfor %}</select></label>
{% if needs_mapping(r) %}<a href="{{ url_for('review_columns', review_id=r['id']) }}" class="primary" style="padding:8px 12px;border-radius:8px;text-decoration:none">מיפוי עמודות</a>{% else %}<button name="mode" value="open" class="primary">פתח ובדוק</button>{% endif %}
<button formaction="{{ url_for('mail_review_dismiss', review_id=r['id']) }}" formnovalidate class="secondary">התעלם</button>
{% if it.same_day %}<button name="mode" value="replace" class="secondary">קלוט והחלף טיוטה קיימת</button>{% endif %}
</form></details>
{% else %}{% set d = it.r %}
<div style="font-weight:700;line-height:1.4">{{ protocol_title(d['m']) }}</div>
<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px"><label class="note"><input type="checkbox" name="ids" value="{{ d['m']['id'] }}" form="desk-bulk" aria-label="סימון"> טיוטה · {{ d['m']['kind'] }} · {{ it.when or 'תאריך לא זוהה' }} · {{ d['rows'] }} סעיפים</label>
<span class="dstate" style="margin-inline-start:auto;{{ it.style }}">{{ it.state }}</span></div>
<a href="{{ url_for('meeting_review', meeting_id=d['m']['id']) }}" class="dbtn" style="margin-top:8px">{{ it.action }}</a>
{% endif %}</div>
{% endfor %}</div>
{% if incoming|length > 10 %}<button type="button" id="desk-more" class="secondary" style="width:100%">ועוד {{ incoming|length - 10 }} · להציג הכול</button>{% endif %}
<style>
.dchip{border:1px solid #DADDE3;background:#fff;color:var(--ink);border-radius:14px;padding:4px 12px;font-weight:700;font-size:0.875rem;cursor:pointer;min-height:34px}
.dchip.on{background:var(--ink);color:#fff;border-color:var(--ink)}
.dstate{border-radius:12px;padding:2px 10px;font-size:0.8125rem;font-weight:700;white-space:nowrap}
.dbtn{display:block;text-align:center;background:var(--brand);color:#fff;border-radius:10px;padding:11px;min-height:44px;box-sizing:border-box;font-weight:700;text-decoration:none;cursor:pointer;list-style:none}
.dbtn::-webkit-details-marker{display:none}
details.dact[open] > summary.dbtn{background:#fff;color:var(--ink);border:1px solid #DADDE3}
.desk-item.far{display:none}
</style>
<script>
(function(){
  var items=[].slice.call(document.querySelectorAll('.desk-item')), more=document.getElementById('desk-more'), showAll=false, f='';
  function draw(){var n=0;items.forEach(function(el){var ok=!f||el.dataset.kind===f;if(ok)n++;el.style.display=ok?'':'none';el.classList.toggle('far',ok&&!showAll&&n>10);});
    if(more)more.style.display=(!showAll&&n>10)?'':'none';}
  [].forEach.call(document.querySelectorAll('#desk-filter .dchip'),function(b){b.addEventListener('click',function(){
    f=b.dataset.f;[].forEach.call(document.querySelectorAll('#desk-filter .dchip'),function(x){x.classList.toggle('on',x===b)});draw();});});
  if(more)more.addEventListener('click',function(){showAll=true;draw();});
  draw();
})();
</script>
{% if drafts %}<details style="margin-top:10px"><summary>עוד אפשרויות: פרסום או מחיקה של כמה יחד, בלי בדיקה</summary>
<form method="post" id="desk-bulk" action="{{ url_for('site_protocols_publish', site_id=s['id']) }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
<p class="note">פרסום בלי המסך מקבל את כל ההצעות של המערכת, ומה שלא הוכרע עובר לתיבת ההחלטות.</p>
<p><button name="all" value="1" onclick="return confirm('לפרסם את כל הטיוטות לפי סדר התאריכים, בלי בדיקה?')">פרסם הכל</button>
<button>פרסם את הנבחרים</button>
<button formaction="{{ url_for('site_drafts_delete', site_id=s['id']) }}" onclick="return confirm('למחוק את הטיוטות שסומנו? הפעולה אינה הפיכה.')">מחק את הנבחרים</button></p>
</form></details>{% endif %}
""", s=s, held=held, drafts=drafts, kinds=PROTOCOL_KINDS, left=left, incoming=desk_incoming(held, drafts))


@app.route("/sites/<int:site_id>/protocols")
def site_protocols(site_id):
    """Published protocols, newest protocol date first; sort by publish time or filter to this month."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    sort = request.args.get("sort", "date")
    this_month = request.args.get("month") == "current"
    month_key = dt.date.today().strftime("%Y-%m")
    on_date = request.args.get("on", "")  # exact protocol date, ISO
    ym = request.args.get("ym", "") if not this_month else month_key  # a month, YYYY-MM
    items = []
    for m in db().execute("SELECT * FROM meetings WHERE site_id=? AND status='published'", (site_id,)).fetchall():
        if this_month and not (m["meeting_date"] or "").startswith(month_key):
            continue
        if on_date and m["meeting_date"] != on_date:
            continue
        if ym and not (m["meeting_date"] or "").startswith(ym):
            continue
        rows = [r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")]
        items.append({"m": m, "rows": len(rows)})
    if sort == "published":
        items.sort(key=lambda i: (i["m"]["published_at"] or "", i["m"]["id"]), reverse=True)
    else:
        items.sort(key=lambda i: (i["m"]["meeting_date"] or "", i["m"]["published_at"] or ""), reverse=True)
    drafts = []
    for m in db().execute("SELECT * FROM meetings WHERE site_id=? AND status!='published' ORDER BY id DESC", (site_id,)).fetchall():
        drafts.append({"m": m, "rows": len([r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")])})
    jobs = intake_jobs_of(site_id)
    if any(j["status"] in ("waiting", "working") for j in jobs):
        kick_intake_worker()  # a queue cut off by a restart goes on
        jobs = intake_jobs_of(site_id)
    return page("מאגר פרוטוקולים - " + s["name"], INTAKE_QUEUE_TPL + """
<p>
<a href="{{ url_for('site_protocols', site_id=s['id'], sort=sort) }}" {% if not this_month %}style="font-weight:bold"{% endif %}>כל הפרוטוקולים</a> · <a href="{{ url_for('protocol_desk', site_id=s['id']) }}"><b>מסך הפרוטוקולים (קליטה, תיקון, פרסום)</b></a> · <a href="{{ url_for('site_images', site_id=s['id']) }}">תמונות לפי נושא</a> ·
<a href="{{ url_for('site_protocols', site_id=s['id'], sort=sort, month='current') }}" {% if this_month %}style="font-weight:bold"{% endif %}>החודש</a>
</p>
<form method="get" style="margin-bottom:8px">{% if this_month %}<input type="hidden" name="month" value="current">{% endif %}
מיון לפי <select name="sort">
<option value="date" {% if sort != 'published' %}selected{% endif %}>תאריך הפרוטוקול (החדשים קודם)</option>
<option value="published" {% if sort == 'published' %}selected{% endif %}>זמן הפרסום (החדשים קודם)</option>
</select> <button>מיון</button></form>
<form method="get" style="margin-bottom:8px">תאריך מסוים <input type="date" name="on" value="{{ on_date }}"> חודש <input type="month" name="ym" value="{{ ym }}"> <button>הצג</button> <a href="{{ url_for('site_protocols', site_id=s['id']) }}">הצג הכול</a></form>
<table class="cards"><tr><th>סוג</th><th>תאריך הפרוטוקול</th><th>זמן הפרסום</th><th>קובץ</th><th>שורות</th><th></th></tr>
{% for i in items %}<tr><td data-label="סוג">{{ i['m']['kind'] }}</td><td data-label="תאריך הפרוטוקול">{{ i['m']['meeting_date'] or 'לא זוהה' }}</td>
<td data-label="זמן הפרסום">{{ i['m']['published_at'] or '' }}</td><td data-label="קובץ"><b>{{ protocol_title(i['m']) }}</b><div class="note"><bdi class="fname">{{ i['m']['source_name'] or '' }}</bdi></div></td><td data-label="שורות">{{ i['rows'] }}</td>
<td data-label=""><a href="{{ url_for('meeting_view', meeting_id=i['m']['id']) }}">פתיחה</a></td></tr>
{% else %}<tr><td colspan="6">{{ 'אין פרוטוקולים מפורסמים בחודש הנוכחי' if this_month else 'אין פרוטוקולים מפורסמים' }}</td></tr>{% endfor %}</table>
{% if site_pending %}<h3>ממתין לבדיקה לאתר הזה ({{ site_pending|length }})</h3>
{% if can_manage %}<form method="post" id="heldbulk" action="{{ url_for('site_held_dismiss', site_id=s['id']) }}" onsubmit="return confirm('להתעלם מכל הקבצים שסומנו? הם יורדו מהרשימה ולא ייקלטו.')"
 style="position:sticky;top:0;z-index:5;background:#F5F6F8;padding:6px 0;display:flex;gap:10px;align-items:center;flex-wrap:wrap">
<label><input type="checkbox" onclick="document.querySelectorAll('input[form=heldbulk]').forEach(function(c){c.checked=this.checked}, this)"> סמן הכול</label>
<button class="secondary">התעלם מהמסומנים</button><span class="note">לקבצים שאינם פרוטוקולים, או שכבר במערכת</span></form>
{% set nd = no_date_count(site_pending) %}{% if nd %}<form method="post" action="{{ url_for('site_held_retry_dates', site_id=s['id']) }}" style="margin:6px 0 10px">
<button class="primary">נסה שוב לזהות תאריך ({{ nd }} קבצים)</button> <span class="note">קורא מחדש את הקבצים שנעצרו כי לא נמצא בהם תאריך, עם הזיהוי המשופר (למשל תאריך שכתוב לבד בראש הפרוטוקול)</span></form>{% endif %}{% endif %}
{% for r in site_pending %}<div style="border:1px solid #ccc;padding:8px;margin:6px 0">
<div>{% if can_manage %}<input type="checkbox" name="ids" value="{{ r['id'] }}" form="heldbulk" aria-label="סימון"> {% endif %}<b><bdi class="fname">{{ r['filename'] }}</bdi></b> · {{ r['subject'] or '' }}</div>
<div class="note">{{ r['reason'] }} · {{ r['received'] or '' }}</div>
<div style="font-weight:600;color:#1B4F8C;margin:4px 0">← {{ held_advice(r) }}</div>
{% if review_file_missing(r) %}<p style="color:#B71C1C;font-weight:600;margin:4px 0">הקובץ כבר לא שמור בשרת (נמחק בעדכון גרסה). יש להעלות אותו שוב וללחוץ "התעלם" כאן.</p>{% endif %}
<form method="post" action="{{ url_for('mail_review_ingest', review_id=r['id']) }}"><input type="hidden" name="next" value="{{ request.full_path }}">
סוג: <select name="kind">{% for k in ['ביצוע', 'תכנון להיתר', 'שימור', 'סופרפוזיציה'] %}<option value="{{ k }}" {% if (r['kind'] or 'ביצוע') in ([k, 'שבועית'] if k == 'ביצוע' else [k]) %}selected{% endif %}>{{ 'ביצוע / שבועית' if k == 'ביצוע' else k }}</option>{% endfor %}</select>
{{ review_date_field(r) }}
<p style="margin:8px 0 4px">{% if needs_mapping(r) %}<a href="{{ url_for('review_columns', review_id=r['id']) }}" class="primary" style="padding:8px 12px;border-radius:8px;text-decoration:none">מיפוי עמודות</a> {% endif %}<button name="mode" value="open" class="primary">פתח ובדוק</button>
<button formaction="{{ url_for('mail_review_dismiss', review_id=r['id']) }}" formnovalidate class="secondary">התעלם</button></p>
<details><summary class="note" style="cursor:pointer">עוד אפשרויות</summary>
<p style="margin:6px 0"><button name="mode" value="keep_both" class="secondary">קלוט</button> <span class="note">שמירה כטיוטה בלי לפתוח אותה</span></p>
<p style="margin:6px 0"><button name="mode" value="replace" class="secondary">קלוט והחלף טיוטה קיימת</button> <span class="note">גרסה מתוקנת: מחליפה טיוטה קודמת של אותו תאריך</span></p></details>
</form>
</div>{% endfor %}{% endif %}
<h3>הועלו ולא פורסמו (טיוטות)</h3>
<form method="post" action="{{ url_for('site_protocols_publish', site_id=s['id']) }}">
<p><button>פרסם את הנבחרים</button> <button name="all" value="1" onclick="return confirm('לפרסם את כל הטיוטות לפי סדר התאריכים?')">פרסם הכל</button> <span class="note">מסומנים: הפרוטוקולים יפורסמו מהישן לחדש.</span>
{% if can_manage %} <button formaction="{{ url_for('site_drafts_delete', site_id=s['id']) }}" onclick="return confirm('למחוק את הטיוטות שסומנו? הפעולה אינה הפיכה.')">מחק את הטיוטות שסומנו</button>{% endif %}</p>
<table class="cards"><tr><th></th><th>סוג</th><th>תאריך הפרוטוקול</th><th>קובץ</th><th>שורות שזוהו</th><th></th></tr>
{% for d in drafts %}<tr><td data-label="בחירה"><input type="checkbox" name="ids" value="{{ d['m']['id'] }}"></td><td data-label="סוג">{{ d['m']['kind'] }}</td><td data-label="תאריך הפרוטוקול">{{ d['m']['meeting_date'] or 'לא זוהה' }}</td>
<td data-label="קובץ"><b>{{ protocol_title(d['m']) }}</b><div class="note"><bdi class="fname">{{ d['m']['source_name'] or '' }}</bdi></div></td><td data-label="שורות שזוהו">{{ d['rows'] }}{% if d['rows'] == 0 %} <span class="note">לא זוהו שורות - בדקו את הקובץ</span>{% endif %}</td>
<td data-label=""><a href="{{ url_for('meeting_review', meeting_id=d['m']['id']) }}">פתח ובדוק</a></td></tr>
{% else %}<tr><td colspan="6">אין טיוטות</td></tr>{% endfor %}</table></form>
{% if is_admin %}<h3>מחיקת כל הפרוטוקולים (למנהל בלבד)</h3>
<form method="post" action="{{ url_for('site_protocols_reset', site_id=s['id']) }}" onsubmit="return confirm('למחוק את כל הפרוטוקולים והמשימות של האתר? הפעולה אינה הפיכה.')">
<p class="note">ימחקו כל הפרוטוקולים והטיוטות, המשימות שנוצרו מהם, ההיסטוריה, השיוכים, ההערות והקבצים המקושרים למשימות. אנשי הקשר, האתר, התוכניות והחלטות שנרשמו ידנית נשארים.</p>
<input name="confirm" placeholder='כתבו "מחק הכול"'> <button>מחיקה</button></form>{% endif %}
""", s=s, items=items, sort=sort, this_month=this_month, drafts=drafts, on_date=on_date, ym=ym, jobs=jobs,
    is_admin=current_contact()["is_admin"], can_manage=is_task_manager(current_contact(), site_id),
    site_pending=db().execute("SELECT * FROM mail_review WHERE site_id=? AND status='ממתין' ORDER BY id DESC",
                              (site_id,)).fetchall())


FILE_DATE = re.compile(r"(?<!\d)(\d{2})\.(\d{2})\.(\d{4}|\d{2})(?!\d)")


def date_from_filename(name):
    """A date written in a file name (dd.mm.yy or dd.mm.yyyy) as an ISO date, or None."""
    m = FILE_DATE.search(name or "")
    if not m:
        return None
    year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
    try:
        return dt.date(year, int(m.group(2)), int(m.group(1))).isoformat()
    except ValueError:
        return None


@app.route("/sites/<int:site_id>/meetings/new", methods=["GET", "POST"])
def meeting_upload(site_id):
    if request.method == "POST":
        kind = norm_kind(request.form.get("kind", "ביצוע"))  # a weekly summary is stored as 'ביצוע'
        if kind not in PROTOCOL_KINDS:
            abort(400)
        files = [f for f in request.files.getlist("file") if f and f.filename]
        if len(files) > 1:
            # several files: they wait in the queue and are read one by one in the background
            me = current_contact()
            who = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() if me else ""
            for f in files:
                enqueue_protocol(site_id, kind, os.path.basename(f.filename), f.read(), who)
            db().commit()
            kick_intake_worker()
            flash(f"{len(files)} קבצים נכנסו לתור הקליטה. אפשר להמשיך לעבוד; המצב של כל קובץ מופיע כאן.")
            return redirect(url_for("site_protocols", site_id=site_id) + "#intake")
        ids = []
        for f in files:
            # Same rules as a mail attachment: the date check, and a date already taken goes to review.
            got = _ingest_pdf(site_id, f.read(), f.filename, kind=kind, recipients="", meta=None, mode="review")
            _log_intake(site_id, "העלאה ידנית", f"{f.filename} ({kind}): " +
                        (f"נוצרו {len(got)} טיוטות" if got else "לא נוצרה טיוטה, נשמר לבדיקה"))
            ids += got
            if not got:
                flash(f"{f.filename}: לא נקלט עדיין. הקובץ ממתין לבדיקה בתחתית המאגר (למשל לבחירת תאריך)")
        db().commit()
        if len(ids) == 1:
            return redirect(url_for("meeting_review", meeting_id=ids[0]))
        # several protocols, or files sent to review: they are listed in the protocol repository
        return redirect(url_for("site_protocols", site_id=site_id))
    return page("העלאת פרוטוקולים", STEPPER_TPL + """
<form method="post" enctype="multipart/form-data">
<p>סוג פגישה <select name="kind"><option value="ביצוע">ביצוע / שבועית</option><option>תכנון להיתר</option><option>שימור</option><option>סופרפוזיציה</option></select></p>
<p>אפשר לבחור כמה קבצים בבת אחת. תאריך הפרוטוקול נקבע לפי התאריך שבקובץ, ואם אין כזה - לפי התאריך שבשם הקובץ.</p>
<p class="note">קובץ אחד נקרא מיד ופותח את הבדיקה. כמה קבצים נכנסים לתור ונקראים אחד אחרי השני ברקע: אפשר להמשיך לעבוד, ובמאגר הפרוטוקולים רואים את המצב של כל קובץ.</p>
<input type="file" name="file" accept=".pdf" multiple required> <button>העלאה לבדיקה</button></form>
<ul id="up-list" class="note" style="list-style:none;padding:0"></ul>
<script>
(function(){
  var form = document.querySelector('form[enctype="multipart/form-data"]');
  if (!form || !window.FormData) return;
  form.addEventListener('submit', function(e){
    var input = form.querySelector('input[type=file]');
    if (!input.files || input.files.length < 2) return;  // one file: read now, as before
    e.preventDefault();
    var list = document.getElementById('up-list'), files = Array.prototype.slice.call(input.files), i = 0, bad = 0;
    form.querySelector('button').disabled = true;
    list.innerHTML = '';
    var items = files.map(function(f){ var li = document.createElement('li'); li.textContent = '⏳ ' + f.name; list.appendChild(li); return li; });
    function next(){
      if (i >= files.length) {
        if (!bad) { window.location = {{ url_for('site_protocols', site_id=site_id)|tojson }} + '#intake'; }
        else { form.querySelector('button').disabled = false; }
        return;
      }
      var k = i++, fd = new FormData();
      fd.append('kind', form.querySelector('[name=kind]').value);
      var tok = form.querySelector('[name=csrf_token]'); if (tok) fd.append('csrf_token', tok.value);
      fd.append('file', files[k]);
      var x = new XMLHttpRequest();
      x.open('POST', {{ url_for('intake_enqueue', site_id=site_id)|tojson }});
      x.setRequestHeader('X-Requested-With', 'fetch');
      x.upload.onprogress = function(ev){ if (ev.lengthComputable) items[k].textContent = '⬆ ' + files[k].name + ' · ' + Math.round(100 * ev.loaded / ev.total) + '%'; };
      x.onload = function(){ if (x.status === 200) { items[k].textContent = '✓ ' + files[k].name + ' · בתור'; }
        else { bad++; items[k].textContent = '✗ ' + files[k].name + (x.status === 413 ? ' · הקובץ גדול מדי' : ' · ההעלאה נכשלה'); }
        next(); };
      x.onerror = function(){ bad++; items[k].textContent = '✗ ' + files[k].name + ' · ההעלאה נכשלה'; next(); };
      x.send(fd);
    }
    next();
  });
})();
</script>""", url_for=url_for, site_id=site_id, active=1, step_names=PROTOCOL_STEPS)


@app.route("/protocol-images/<int:site_id>/<name>")
def protocol_image(site_id, name):
    if not re.fullmatch(r"[0-9a-f]{16}\.png", name):
        abort(404)
    return send_from_directory(os.path.join(UPLOAD_DIR, "protocol_images", str(site_id)), name)


@app.route("/sites/<int:site_id>/images")
def site_images(site_id):
    """Pictures from the protocols, newest protocol first. ?topic= shows one topic, ?meeting= one protocol."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    topic = request.args.get("topic", "")
    rows = db().execute(
        """SELECT i.file, i.topic, i.task_id, i.meeting_id, t.public_no, t.text, m.meeting_date
           FROM task_images i JOIN tasks t ON t.id = i.task_id LEFT JOIN meetings m ON m.id = i.meeting_id
           WHERE i.site_id=? ORDER BY COALESCE(m.meeting_date, '') DESC, i.meeting_id DESC, i.id""",
        (site_id,)).fetchall()
    topics = sorted({r["topic"] for r in rows})
    task_f = request.args.get("task", "")
    meeting_f = request.args.get("meeting", "")
    shown = [r for r in rows if (not topic or r["topic"] == topic) and (not task_f or str(r["task_id"]) == task_f)
             and (not meeting_f or str(r["meeting_id"]) == meeting_f)]
    # every published protocol of the site, with its picture count: a protocol with 0 is visible too
    per_meeting = db().execute(
        """SELECT m.id, m.meeting_date, m.source_name, COUNT(i.id) AS n FROM meetings m
           LEFT JOIN task_images i ON i.meeting_id = m.id
           WHERE m.site_id=? AND m.status='published' GROUP BY m.id ORDER BY m.meeting_date DESC, m.id DESC LIMIT 12""",
        (site_id,)).fetchall()
    groups = []  # [(meeting_id, date, [rows])], newest protocol first
    for r in shown:
        if not groups or groups[-1][0] != r["meeting_id"]:
            groups.append((r["meeting_id"], r["meeting_date"], []))
        groups[-1][2].append(r)
    return page("תמונות מהפרוטוקולים - " + s["name"], """
<style>
.gal-bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0 14px}
.chips{display:flex;flex-wrap:wrap;gap:6px}
.chip{display:inline-flex;align-items:center;gap:6px;padding:6px 12px;border:1px solid var(--gray-line);border-radius:18px;
  background:#fff;color:#222;text-decoration:none;font-size:0.9375rem}
.chip b{background:var(--gray-light);border-radius:10px;padding:0 7px;font-size:0.8125rem}
.chip.on{background:var(--brand);border-color:var(--brand);color:#fff}.chip.on b{background:#fff;color:var(--brand)}
.chip.empty{color:#999;border-style:dashed}
.gal-group h3{display:flex;justify-content:space-between;align-items:baseline;border-bottom:1px solid var(--gray-line);padding-bottom:4px}
.gal-group h3 a{font-size:0.875rem;font-weight:normal}
.gal{display:grid;grid-template-columns:repeat(auto-fill,minmax(13.75rem,1fr));gap:14px;margin:8px 0 22px}
.gal figure{margin:0;border:1px solid var(--gray-line);border-radius:8px;overflow:hidden;background:#fff;display:flex;flex-direction:column}
.gal button.pic{all:unset;cursor:zoom-in;display:block;background:#f7f7f7}
.gal button.pic:focus-visible{outline:3px solid var(--brand)}
.gal img{width:100%;height:180px;object-fit:contain;display:block}
.gal figcaption{padding:8px 10px;font-size:0.875rem;line-height:1.4}
.gal .topic{font-weight:bold;color:var(--brand)}
.gal .txt{color:#333;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
#viewer{max-width:96vw;max-height:96vh;padding:10px}
#viewer img{max-width:92vw;max-height:78vh;display:block;margin:0 auto}
#viewer .vbar{display:flex;justify-content:space-between;align-items:center;gap:10px;margin-top:8px}
@media (max-width:640px){.gal{grid-template-columns:repeat(2,1fr);gap:8px}.gal img{height:130px}.gal figcaption{font-size:0.8125rem}}
</style>
<div class="gal-bar"><span>פרוטוקול:</span><div class="chips">
<a class="chip {% if not meeting_f %}on{% endif %}" href="{{ url_for('site_images', site_id=s['id'], topic=topic or None) }}">כל הפרוטוקולים</a>
{% for m in per_meeting %}{% if m['n'] or meeting_f == m['id']|string %}<a class="chip {% if meeting_f == m['id']|string %}on{% endif %}"
 href="{{ url_for('site_images', site_id=s['id'], meeting=m['id'], topic=topic or None) }}">{{ m['meeting_date']|ddmmyy }} <b>{{ m['n'] }}</b></a>{% else %}<span class="chip empty" title="אין תמונות בפרוטוקול זה">{{ m['meeting_date']|ddmmyy }} <b>{{ m['n'] }}</b></span>{% endif %}{% endfor %}
</div></div>
<form class="gal-bar" method="get"><label>נושא: <select name="topic" onchange="this.form.submit()">
<option value="">כל הנושאים</option>{% for t in topics %}<option {% if t == topic %}selected{% endif %}>{{ t }}</option>{% endfor %}
</select></label>{% if meeting_f %}<input type="hidden" name="meeting" value="{{ meeting_f }}">{% endif %}
<noscript><button>הצג</button></noscript>
<span class="note">{{ shown|length }} תמונות</span></form>
{% for mid, date, items in groups %}<section class="gal-group">
<h3><span>פרוטוקול {{ date|ddmmyy }} · {{ items|length }} תמונות</span><a href="{{ url_for('meeting_view', meeting_id=mid) }}">פתיחת הפרוטוקול</a></h3>
<div class="gal">{% for r in items %}<figure>
<button type="button" class="pic" data-src="{{ url_for('protocol_image', site_id=s['id'], name=r['file']) }}"
 data-cap="{{ r['topic'] }} · פרוטוקול {{ date|ddmmyy }} — {{ r['text'] }}" aria-label="הגדלת תמונה: {{ r['topic'] }}">
<img loading="lazy" src="{{ url_for('protocol_image', site_id=s['id'], name=r['file']) }}" alt="{{ r['topic'] }}: {{ r['text'][:80] }}"></button>
<figcaption><div class="topic">{{ r['topic'] }}</div><div class="txt">{{ r['text'] }}</div>
<a href="{{ url_for('site_images', site_id=s['id'], task=r['task_id']) }}">כל התמונות של המשימה</a></figcaption></figure>{% endfor %}</div>
</section>{% else %}<p>אין תמונות{% if topic %} בנושא זה{% endif %}{% if meeting_f %} בפרוטוקול זה{% endif %}.</p>{% endfor %}
<dialog id="viewer" aria-label="צפייה בתמונה"><img id="v-img" alt=""><div class="vbar">
<button type="button" id="v-prev" aria-label="הקודמת">→ הקודמת</button><span id="v-cap" class="note"></span>
<button type="button" id="v-next" aria-label="הבאה">הבאה ←</button></div>
<p style="text-align:center;margin:8px 0 0"><a id="v-open" target="_blank">פתיחה בגודל מלא</a> · <button type="button" onclick="document.getElementById('viewer').close()">סגירה</button></p></dialog>
<script>
(function(){
  var pics=[].slice.call(document.querySelectorAll('.gal button.pic')), dlg=document.getElementById('viewer'), at=0;
  function show(i){ at=(i+pics.length)%pics.length; var b=pics[at];
    document.getElementById('v-img').src=b.dataset.src; document.getElementById('v-img').alt=b.dataset.cap;
    document.getElementById('v-cap').textContent=b.dataset.cap; document.getElementById('v-open').href=b.dataset.src; }
  pics.forEach(function(b,i){ b.addEventListener('click',function(){ show(i); dlg.showModal(); }); });
  document.getElementById('v-prev').onclick=function(){ show(at-1); };
  document.getElementById('v-next').onclick=function(){ show(at+1); };
  dlg.addEventListener('click',function(e){ if(e.target===dlg) dlg.close(); });
  document.addEventListener('keydown',function(e){ if(!dlg.open) return;
    if(e.key==='ArrowLeft') show(at+1); if(e.key==='ArrowRight') show(at-1); });
})();
</script>""", s=s, topics=topics, shown=shown, per_meeting=per_meeting, meeting_f=meeting_f, topic=topic, groups=groups)


@app.route("/meetings/<int:meeting_id>/view")
def meeting_view(meeting_id):
    """A published protocol as it was written: its own rows, with the status each task has today."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    rows = db().execute(
        """SELECT o.number, o.topic, o.text, o.target, t.status, t.id AS task_id
           FROM task_occurrences o JOIN tasks t ON t.id = o.task_id WHERE o.meeting_id=? ORDER BY o.id""",
        (meeting_id,)).fetchall()
    try:
        date_txt = dt.date.fromisoformat(m["meeting_date"]).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        date_txt = "לא זוהה"
    pics = {}
    for pr in db().execute("SELECT task_id, file FROM task_images WHERE meeting_id=? ORDER BY id", (meeting_id,)).fetchall():
        pics.setdefault(pr["task_id"], []).append(pr["file"])
    return page(f"פרוטוקול {date_txt}", """
<p class="subnav"><a href="{{ url_for('site_protocols', site_id=m['site_id']) }}">מאגר הפרוטוקולים</a><a href="{{ url_for('protocol_dates', site_id=m['site_id']) }}">תיקון תאריך וסוג</a></p>
<p><b>{{ protocol_title(m) }}</b></p>
<p>סוג: {{ m['kind'] }} · תאריך: {{ date_txt }} · קובץ: <bdi class="fname">{{ m['source_name'] or '' }}</bdi></p>
<p class="note">שינוי סטטוס נשמר מיד כשבוחרים ברשימה, על שמך.</p>
<style>.qstat{margin:0}.qstat select.qsel{min-height:36px;border:1px solid var(--gray-line);border-radius:999px;padding:4px 12px;font-size:0.9375rem;font-weight:700;cursor:pointer}</style>
<table class="cards"><tr><th>#</th><th>נושא</th><th>משימה</th><th>יעד</th><th>סטטוס היום</th></tr>
{% for r in rows %}<tr><td data-label="#">{{ r['number'] }}</td><td data-label="נושא">{{ r['topic'] or '' }}</td>
<td data-label="משימה" style="width:100%">{{ r['text'] }}{{ pic_mark(r['task_id']) }}{% for f in pics.get(r['task_id'], []) %} <a href="{{ url_for('protocol_image', site_id=m['site_id'], name=f) }}" target="_blank"><img src="{{ url_for('protocol_image', site_id=m['site_id'], name=f) }}" style="max-width:160px;max-height:110px;display:block;margin-top:4px;border:1px solid #ddd"></a>{% endfor %}</td><td data-label="יעד">{{ r['target'] or '' }}</td>
<td data-label="סטטוס היום" style="white-space:nowrap"><form method="post" action="{{ url_for('task_status', task_id=r['task_id']) }}" data-ajax class="qstat">
<select name="status" class="qsel {{ sclass.get(r['status'], '') }}" aria-label="סטטוס" onchange="this.className='qsel';this.form.requestSubmit()">{% for o in options %}<option {% if o == r['status'] %}selected{% endif %}>{{ o }}</option>{% endfor %}</select></form></td></tr>
{% else %}<tr><td colspan="5">אין שורות בפרוטוקול זה</td></tr>{% endfor %}</table>""",
        m=m, rows=rows, date_txt=date_txt, sclass=STATUS_CLASS, options=task_status_names(), pics=pics)


@app.route("/meetings/<int:meeting_id>/original")
def meeting_original(meeting_id):
    """The original PDF of a protocol, shown in the browser (kept PROTOCOL_ORIGINAL_DAYS, then gone)."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    path = m["original_path"]
    if not path or not os.path.exists(path):
        abort(404)
    return send_from_directory(os.path.dirname(path), os.path.basename(path), mimetype="application/pdf",
                               download_name=(m["source_name"] or f"{meeting_id}.pdf"))


def _ddmmyy_slash(iso):
    """An ISO date as dd/mm/yy for a date box, or ''."""
    try:
        return dt.date.fromisoformat(iso).strftime("%d/%m/%y")
    except (TypeError, ValueError):
        return ""


PUBLISHED_NOTICE_DAYS = 7


def _ddmmyy_dot(iso):
    try:
        return dt.date.fromisoformat(iso).strftime("%d.%m.%y")
    except (TypeError, ValueError):
        return iso or ""


def can_approve_protocols(contact, site_id):
    """Takes in and approves the site's protocols: an administrator, or a site role allowed to change
    the protocols section (by default the supervisor; a site manager once given that permission)."""
    if contact is None:
        return False
    if contact["is_admin"]:
        return True
    return any("protocols" in role_sections(role, write=True, site_id=site_id)
               for role in roles_on_site(contact, site_id))


def protocols_waiting(site_id):
    """Protocols that arrived and wait for approval: drafts and held files."""
    d = db()
    return (d.execute("SELECT COUNT(*) FROM meetings WHERE site_id=? AND status!='published'", (site_id,)).fetchone()[0]
            + d.execute("SELECT COUNT(*) FROM mail_review WHERE site_id=? AND status='ממתין'", (site_id,)).fetchone()[0])


def _review_state(m):
    try:
        state = json.loads(m["review_state"] or "{}")
    except ValueError:
        state = {}
    return state if isinstance(state, dict) else {}


def _apply_row_decision(site_id, r, value):
    """One decision taken on a row's card: 'task:<id>' (the same task, as written now), 'keepold:<id>' (the same
    task, keeping its current wording, target and responsible), 'sub:<id>', 'new', 'notask' or 'release' (a yellow
    row kept as it is). The row remembers it was decided, so the card opens with the choice."""
    kind, _, num = (value or "").partition(":")
    if not kind:
        return
    if kind == "notask":
        r["skip"] = True
    elif kind == "release":
        r["flags"] = []
    elif kind == "new":
        r["link"] = {"mode": "new"}
    elif kind in ("task", "sub", "keepold") and num.isdigit():
        t = db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (int(num), site_id)).fetchone()
        if t is None:
            return
        r["link"] = {"mode": "sub" if kind == "sub" else "task", "id": t["id"]}
        if kind == "keepold":
            r["task"], r["target"] = t["text"] or r.get("task"), t["target_text"] or ""
            if (t["assignee_text"] or "").strip():
                r["assignee"] = t["assignee_text"]
    else:
        return
    r["decided"] = value


def word_diff(old, new):
    """The two texts as HTML, words that were removed marked <del> in the old one and added ones <ins> in the new."""
    import difflib
    a, b = (old or "").split(), (new or "").split()
    left, right = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        old_part, new_part = " ".join(a[i1:i2]), " ".join(b[j1:j2])
        if op == "equal":
            left.append(str(escape(old_part)))
            right.append(str(escape(new_part)))
        else:
            if old_part:
                left.append(f"<del>{escape(old_part)}</del>")
            if new_part:
                right.append(f"<ins>{escape(new_part)}</ins>")
    return Markup(" ".join(left)), Markup(" ".join(right))


def task_history(task_id):
    """The protocols a task appeared in, oldest first: [(dd.mm.yy, target written then)]."""
    return [(_ddmmyy_dot(r["meeting_date"]), r["target"] or "") for r in db().execute(
        "SELECT m.meeting_date, o.target FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
        "WHERE o.task_id=? AND m.status='published' ORDER BY m.meeting_date, o.id", (task_id,)).fetchall()]


def _parse_link(value):
    """A row's 'שיוך' choice: '' (the suggestion), 'new', 'task:<id>' or 'sub:<id>'."""
    value = (value or "").strip()
    if value == "new":
        return {"mode": "new"}
    mode, _, num = value.partition(":")
    if mode in ("task", "sub") and num.isdigit():
        return {"mode": mode, "id": int(num)}
    return None


def _row_extras(m, rows, preview, cands):
    """Per row of a draft: the tasks to choose from, whether it needs a decision, and the suggested person."""
    extra = []
    for i, r in enumerate(rows):
        pv = preview[i] if preview else None
        options = []
        for t, share in cands[i]:
            options.append({"task": t, "share": share})
        for t in ((pv or {}).get("task"), (pv or {}).get("parent")):
            if t is not None and all(o["task"]["id"] != t["id"] for o in options):
                options.insert(0, {"task": t, "share": None})
        link = r.get("link") or {}
        if link.get("id") and all(o["task"]["id"] != link["id"] for o in options):
            t = db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (link["id"], m["site_id"])).fetchone()
            if t is not None:
                options.insert(0, {"task": t, "share": None})
        doubt = bool(pv and not link and not r.get("skip") and (
            pv["tag"] == "sub" or (pv["tag"] == "new" and cands[i] and cands[i][0][1] >= 100 * ROW_DOUBT_MIN)))
        cid = r.get("contact_id")
        if cid is None and not r.get("skip"):
            cid = inbox.match_contact(db(), m["site_id"], r.get("assignee"))
        if cid is None and not r.get("skip"):
            by_alias = alias_contacts(m["site_id"], r.get("assignee"))
            cid = by_alias[0] if len(by_alias) == 1 else None
        extra.append({"options": options, "doubt": doubt, "link": link, "cid": cid})
    return extra


def review_cards(m):
    """The decision cards a draft would show on the protocol screen (none: nothing for a person to decide)."""
    rows = json.loads(m["staged_rows"] or "[]")
    preview, history_only = row_preview(m)
    cands = row_candidates(m["site_id"], m["kind"], rows)
    gone = gone_preview(m, preview, history_only)
    gone_saved = _review_state(m).get("gone", {})
    extra = _row_extras(m, rows, preview, cands)
    confirmed = {r[0] for r in db().execute(
        "SELECT DISTINCT a.task_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id "
        "WHERE t.site_id=? AND a.confirmed=1", (m["site_id"],)).fetchall()}
    return _decision_cards(m, rows, preview, extra, confirmed, gone, gone_saved)


@app.route("/meetings/<int:meeting_id>/review", methods=["GET", "POST"])
def meeting_review(meeting_id):
    """The one protocol screen: date, title line and original PDF; every row with what publishing will do,
    which task it continues and who is responsible; the tasks that dropped out of it; one approval for all."""
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    rows = json.loads(m["staged_rows"] or "[]")
    if request.method == "POST" and m["status"] == "published":
        flash("הפרוטוקול כבר פורסם")
        return redirect(url_for("site_view", site_id=m["site_id"]))
    if request.method == "POST":
        typed = (request.form.get("meeting_date") or "").strip()
        day = None
        if typed and typed != _ddmmyy_slash(m["meeting_date"]):
            day = _normalize_day(typed)
            if day is None:
                flash(f"תאריך לא תקין: {typed}. לא נשמר דבר.")
                return redirect(url_for("meeting_review", meeting_id=meeting_id))
        members = {r[0] for r in db().execute("SELECT contact_id FROM memberships WHERE site_id=?",
                                              (m["site_id"],)).fetchall()}
        for i, r in enumerate(rows):
            before = (r.get("number"), r.get("topic"), r.get("task"), r.get("assignee"), r.get("target"))
            r["number"] = request.form.get(f"number_{i}", r["number"])
            r["topic"] = request.form.get(f"topic_{i}", r["topic"])
            r["task"] = request.form.get(f"task_{i}", r["task"])
            r["assignee"] = request.form.get(f"assignee_{i}", r["assignee"])
            r["target"] = request.form.get(f"target_{i}", r["target"])
            r["skip"] = bool(request.form.get(f"skip_{i}"))
            if f"link_{i}" in request.form:
                link = _parse_link(request.form.get(f"link_{i}"))
                if link:
                    r["link"] = link
                else:
                    r.pop("link", None)
            if f"contact_{i}" in request.form:
                cid = request.form.get(f"contact_{i}", type=int)
                if cid in members:
                    r["contact_id"] = cid
                else:
                    r.pop("contact_id", None)
            if request.form.get(f"nobody_{i}"):
                r["no_contact_ok"] = True
            elif f"contact_{i}" in request.form:
                r.pop("no_contact_ok", None)
            if request.form.get(f"decide_{i}"):
                r["card"] = request.form.get(f"card_{i}") or r.get("card")
                ct = request.form.get(f"cardtask_{i}") or ""
                r["card_task"] = int(ct) if ct.isdigit() else r.get("card_task")
            _apply_row_decision(m["site_id"], r, request.form.get(f"decide_{i}"))
            after = (r.get("number"), r.get("topic"), r.get("task"), r.get("assignee"), r.get("target"))
            # A yellow row is cleared when someone corrects it or releases it on purpose.
            if r.get("flags") and (before != after or request.form.get(f"release_{i}")):
                r["flags"] = []
            if day:
                r["meeting_date"] = day  # the whole protocol moves to the chosen date
        state = _review_state(m)
        gone = {k[5:]: v for k, v in request.form.items() if k.startswith("gone_") and k[5:].isdigit() and v in GONE_ACTIONS}
        if gone or "gone_shown" in request.form:
            state["gone"] = gone
        db().execute("UPDATE meetings SET staged_rows=?, review_state=? WHERE id=?",
                     (json.dumps(rows, ensure_ascii=False), json.dumps(state, ensure_ascii=False), meeting_id))
        if day:
            db().execute("UPDATE meetings SET meeting_date=?, date_confirmed=1 WHERE id=?", (parse_date(day), meeting_id))
        if "title" in request.form:
            db().execute("UPDATE meetings SET title=? WHERE id=?", (request.form["title"].strip() or None, meeting_id))
        other = other_site_named(m["site_id"], request.form.get("title") or m["title"], m["source_name"])
        if request.form.get("action") == "publish" and other is not None and request.form.get("site_ok") != "1":
            db().commit()
            flash(f"לא אושר: שורת הנושא או שם הקובץ מזכירים את האתר {other['name']}, והפרוטוקול נקלט לאתר אחר. "
                  f"אם הוא באמת שייך לאתר הזה, סמנו זאת ליד כפתור האישור. אחרת מחקו את הטיוטה וקלטו אותה לאתר הנכון.")
            return redirect(url_for("meeting_review", meeting_id=meeting_id))
        if request.form.get("action") == "publish":
            res = publish_meeting(meeting_id)
            flash(f"הפרוטוקול והמשימות שלו אושרו: {res['published']} משימות עודכנו."
                  if not res.get("already") else "הפרוטוקול כבר פורסם")
            if session.get("catch_up_site") == m["site_id"]:
                return redirect(url_for("catch_up", site_id=m["site_id"]))
            nxt = db().execute("SELECT id FROM meetings WHERE site_id=? AND status!='published' "
                               "ORDER BY meeting_date IS NULL, meeting_date, id LIMIT 1", (m["site_id"],)).fetchone()
            if nxt is not None or db().execute("SELECT 1 FROM mail_review WHERE site_id=? AND status='ממתין'",
                                               (m["site_id"],)).fetchone():
                return redirect(url_for("protocol_desk", site_id=m["site_id"]))
            return redirect(url_for("site_view", site_id=m["site_id"]))
        db().commit()
        flash("נשמר. אפשר לחזור ולהמשיך מאותה נקודה.")
        return redirect(url_for("meeting_review", meeting_id=meeting_id))
    group = kind_group(m["kind"])
    same_day = db().execute(
        f"SELECT * FROM meetings WHERE site_id=? AND id!=? AND meeting_date IS ? AND kind IN ({','.join('?' * len(group))})",
        (m["site_id"], meeting_id, m["meeting_date"], *group)).fetchall() if m["meeting_date"] else []
    has_pdf = bool(m["original_path"] and os.path.exists(m["original_path"]))
    draft = m["status"] != "published"
    preview, history_only = row_preview(m) if draft else (None, False)
    cands = row_candidates(m["site_id"], m["kind"], rows) if draft else [[] for _ in rows]
    gone = gone_preview(m, preview, history_only) if draft else []
    state = _review_state(m)
    gone_saved = state.get("gone", {})
    if fold_name_duplicates(m["site_id"]):
        db().commit()
    people = site_people(m["site_id"])
    names = {c["id"]: f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() for c in people}
    extra = _row_extras(m, rows, preview, cands)
    live = [i for i, r in enumerate(rows) if not r.get("skip")]
    confirmed = {r[0] for r in db().execute(
        "SELECT DISTINCT a.task_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id "
        "WHERE t.site_id=? AND a.confirmed=1", (m["site_id"],)).fetchall()}
    summary = {
        "new": sum(1 for i in live if preview and preview[i]["tag"] == "new"),
        "cont": sum(1 for i in live if preview and preview[i]["tag"] in ("same", "changed")),
        "sub": sum(1 for i in live if preview and preview[i]["tag"] == "sub"),
        "yellow": sum(1 for i in live if preview and preview[i]["tag"] == "yellow"),
        "doubt": sum(1 for i in live if extra[i]["doubt"]),
        "nobody": sum(1 for i in live if not extra[i]["cid"] and preview and preview[i]["tag"] != "yellow"
                      and not (preview[i]["task"] is not None and preview[i]["task"]["id"] in confirmed)),
        "later": sum(1 for t, sug in gone if gone_saved.get(str(t["id"]), sug) == "later"),
        "close": sum(1 for t, sug in gone if gone_saved.get(str(t["id"]), sug) == "done"),
        "gone": len(gone),
    }
    cards = _decision_cards(m, rows, preview, extra, confirmed, gone, gone_saved) if draft else []
    new_people = [f for f in missing_people(m["site_id"], [
        {"assignee_text": r.get("assignee"), "status": "פתוחה", "text": r.get("task")} for r in rows
        if not r.get("skip") and (r.get("assignee") or "").strip()]) if f["likely"]] if draft else []
    carded = {c["i"] for c in cards if c["i"] is not None}
    summary["plain"] = sum(1 for i in live if i not in carded)
    return page("טיפול בפרוטוקול", PROTOCOL_SCREEN_TPL, cards=cards, roles=_site_role_choices(m["site_id"]), new_people=new_people, same_people=people,
                other_site=other_site_named(m["site_id"], m["title"], m["source_name"]) if draft else None,
                site_name=(db().execute("SELECT name FROM sites WHERE id=?", (m["site_id"],)).fetchone() or {"name": ""})["name"],
                people_json=[{"id": p["id"], "label": person_label(p)} for p in people], carded=carded, rows=rows, m=m, day_txt=_ddmmyy_slash(m["meeting_date"]),
                same_day=same_day, has_pdf=has_pdf, preview=preview, history_only=history_only,
                tag_names=REVIEW_TAG_NAMES, field_names={"target": "יעד", "assignee": "אחראי", "task": "נוסח"},
                extra=extra, people=people, names=names, gone=gone, gone_saved=gone_saved, gone_actions=GONE_ACTIONS,
                summary=summary, draft=draft, can_approve=can_approve_protocols(current_contact(), m["site_id"]))


def _person_line(t):
    bits = [t["status"] or ""]
    if (t["assignee_text"] or "").strip():
        bits.append("אחראי: " + t["assignee_text"].strip())
    if (t["target_text"] or "").strip():
        late = t["target_date"] and t["target_date"] < dt.date.today().isoformat() and t["status"] not in CLOSED_STATUSES
        bits.append("יעד " + t["target_text"].strip() + (" (באיחור)" if late else ""))
    return " · ".join(b for b in bits if b)


def written_people(text, people, aliases=()):
    """The site's people that a protocol's 'לטיפול' text names, in the order written, and the words left over
    that name nobody on the site yet ('סאלח אריק' with only אריק known -> [אריק], 'סאלח').
    A full name counts; a first name alone counts when only one person on the site has it."""
    words = [w.strip("-–()\"'״׳") for w in " ".join(re.sub(r"[.…,/;]+", " ", text or "").split()).split()]
    words = [w for w in words if w]
    used = [False] * len(words)
    firsts, bare = {}, {}
    for p in people:
        first = (p["first_name"] or "").strip()
        firsts[first] = firsts.get(first, 0) + 1
        if not (p["last_name"] or "").strip():
            bare[first] = bare.get(first, 0) + 1  # people known by a first name only, as added from a protocol
    found = []
    for alias, p in aliases:  # names tied to a person by hand earlier ('סאלח' is סאלח מוחמד)
        a = alias.split()
        for k in range(len(words) - len(a) + 1):
            if words[k:k + len(a)] == a and not any(used[k:k + len(a)]):
                used[k:k + len(a)] = [True] * len(a)
                if all(p["id"] != q["id"] for _, q in found):
                    found.append((k, p))
                break
    for p in people:
        first, last = (p["first_name"] or "").strip(), (p["last_name"] or "").strip()
        if not first or any(p["id"] == q["id"] for _, q in found):
            continue
        for k, w in enumerate(words):
            if used[k] or w != first:
                continue
            nxt = words[k + 1] if k + 1 < len(words) else ""
            if last and nxt and not used[k + 1] and (nxt == last or (len(nxt) <= 2 and last.startswith(nxt[:1]))):
                used[k] = used[k + 1] = True
            elif firsts.get(first) == 1 or (not last and bare.get(first) == 1 and not _last_of_other(first, nxt, people)):
                # a first name alone: the only one on the site, or the one person added by exactly that name
                used[k] = True
            else:
                continue
            found.append((k, p))
            break
    found.sort(key=lambda x: x[0])
    left = " ".join(w for k, w in enumerate(words) if not used[k])
    return [p for _, p in found], left


def _last_of_other(first, word, people):
    """Whether the word after a first name is the last name, or its initial, of another person with that first name."""
    if not word:
        return False
    for q in people:
        last = (q["last_name"] or "").strip()
        if (q["first_name"] or "").strip() == first and last and (word == last or (len(word) <= 2 and last.startswith(word[:1]))):
            return True
    return False


NAME_SEPARATORS = re.compile(r"[,/;+\n]|\s[-–]\s")


def _site_role_choices(site_id):
    roles = [r[0] for r in db().execute(
        "SELECT site_role FROM memberships WHERE site_id=? GROUP BY site_role ORDER BY COUNT(*) DESC", (site_id,)).fetchall() if r[0]]
    for r in ("קבלן", "יועצים", "מפקח", PM_DEV, PM_CON, FOREMAN):
        if r not in roles:
            roles.append(r)
    return roles


def add_site_contact(site_id, first, last, org, role):
    """A person of the site known by name only (no email yet). The same name on the site is not added twice."""
    same = db().execute(
        """SELECT c.id FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND TRIM(COALESCE(c.first_name,''))=? AND TRIM(COALESCE(c.last_name,''))=?""",
        (site_id, first, last)).fetchone()
    if same is not None:
        return same["id"]
    cid = db().execute(
        "INSERT INTO contacts(email, first_name, last_name, org, role) VALUES (?,?,?,?,?)",
        (f"no-email-{secrets.token_hex(6)}@contact.invalid", first, last, org or None, role)).lastrowid
    db().execute("INSERT OR IGNORE INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)", (site_id, cid, role))
    return cid


def _relink_site_tasks(site_id):
    """Link every task of the site to the people its 'לטיפול' text names, by the usual rule (suggest_assignees).
    Returns how many task links were added."""
    before = db().execute("SELECT COUNT(*) FROM task_assignments a JOIN tasks t ON t.id = a.task_id WHERE t.site_id=?",
                          (site_id,)).fetchone()[0]
    for (tid,) in db().execute("SELECT id FROM tasks WHERE site_id=? AND COALESCE(assignee_text,'') != ''", (site_id,)).fetchall():
        suggest_assignees(tid)
    return db().execute("SELECT COUNT(*) FROM task_assignments a JOIN tasks t ON t.id = a.task_id WHERE t.site_id=?",
                        (site_id,)).fetchone()[0] - before


NOT_A_PERSON = {"קבלן", "הקבלן", "אדריכל", "האדריכל", "אדריכלית", "יועץ", "היועץ", "יועצת", "יועצים", "מפקח", "המפקח",
                "פיקוח", "הפיקוח", "כולם", "כל", "הצוות", "צוות", "דיירים", "הדיירים", "נציגות", "הנציגות", "יזם", "היזם",
                "מנהל", "מתכנן", "המתכנן", "מתכננים", "לידיעה", "ו", "וכל", "של", "עם", "את", "בעלי", "דירות", "חברת"}


def missing_people(site_id, texts=None):
    """Names written in the 'לטיפול' column of the site's tasks that match nobody in its contacts:
    [{"first", "last", "tasks", "open", "sample", "likely"}], most open tasks first. 'likely' is False for words
    that name a role or a group ('קבלן', 'כולם'), which are shown but not picked by default."""
    people = site_people(site_id)
    aliases = site_aliases(site_id)
    found = {}
    source = texts if texts is not None else db().execute(
        "SELECT id, assignee_text, status, text FROM tasks WHERE site_id=? AND merged_into IS NULL "
        "AND COALESCE(assignee_text,'') != ''", (site_id,)).fetchall()
    for t in source:
        names = []
        for part in NAME_SEPARATORS.split(t["assignee_text"] or ""):
            _, left = written_people(part, people, aliases)
            words = [w.strip("-–()\"'") for w in left.split()]
            words = [w for w in words if w and not w.isdigit()]
            if len(words) == 2 and not any(w in NOT_A_PERSON for w in words) and len(words[0]) > 1:
                names.append((words[0], words[1]))  # 'מאיר קלימי': one person, first and last name
                continue
            for w in words:
                if len(w) <= 2 and names and not names[-1][1] and w not in NOT_A_PERSON:
                    names[-1] = (names[-1][0], w)  # 'מאיר ק' : the initial of the last name
                else:
                    names.append((w, ""))
        for first, last in names:
            f = found.setdefault((first, last), {"first": first, "last": last, "tasks": 0, "open": 0, "sample": t["text"] or "",
                                                 "likely": first not in NOT_A_PERSON and len(first) > 1})
            f["tasks"] += 1
            if t["status"] not in CLOSED_STATUSES + INFO_STATUSES:
                f["open"] += 1
    return sorted(found.values(), key=lambda f: (not f["likely"], -f["open"], -f["tasks"], f["first"]))


NEW_ROLE = "__new__"
# A role (תחום) list with no role chosen in advance and a way to open a new one: picking "+ תחום חדש" shows a box.
ROLE_PICK_JS = Markup("""<script>(function(){if(window.__rolePick)return;window.__rolePick=true;
function sync(sel){var box=sel.parentNode.querySelector('[data-role-new]');if(!box)return;var on=sel.value==='__new__';box.hidden=!on;if(on)box.focus();}
document.addEventListener('change',function(e){if(e.target.matches&&e.target.matches('select[data-role]'))sync(e.target);
if(e.target.matches&&e.target.matches('select[data-same]')){var k=e.target.name.slice(5),c=e.target.form.querySelector('input[name=pick][value="'+k+'"]');if(c&&e.target.value)c.checked=false;}});
document.addEventListener('DOMContentLoaded',function(){document.querySelectorAll('select[data-role]').forEach(sync);
document.querySelectorAll('select[data-same]').forEach(function(x){var c=x.form&&x.form.querySelector('input[name=pick][value="'+x.name.slice(5)+'"]');if(c&&x.value)c.checked=false;});});
document.addEventListener('submit',function(e){var f=e.target,all=f.querySelector&&f.querySelector('select[name=role_all]');if(!all)return;
function val(sel){if(!sel||!sel.value)return '';if(sel.value!=='__new__')return sel.value;var b=sel.parentNode.querySelector('[data-role-new]');return b?b.value.trim():'';}
var missing=[];f.querySelectorAll('input[name=pick]:checked').forEach(function(c){var k=c.value,sel=f.querySelector('select[name=role_'+k+']'),same=f.querySelector('select[name=same_'+k+']');
if(same&&same.value)return;
if(!val(sel)&&!val(all)){var n=f.querySelector('[name=first_'+k+']');missing.push(n?n.value:k);}});
if(missing.length){e.preventDefault();var m=f.querySelector('[data-role-msg]');if(!m){m=document.createElement('p');m.setAttribute('data-role-msg','');m.className='flash';all.closest('.allbar').appendChild(m);}
m.textContent='לא נוסף אף אחד: בחרו תחום למעלה, לכל המסומנים ('+missing.join(', ')+').';all.focus();all.scrollIntoView({block:'center'});}});})();</script>""")


def role_pick(name, roles, empty="בחרו תחום", label="תחום"):
    """A role select with an empty first choice and '+ תחום חדש', and the box for a new role's name."""
    opts = "".join(f"<option>{escape(r)}</option>" for r in roles)
    return Markup(f'<span class="rolepick" style="display:inline-flex;gap:6px;flex-wrap:wrap;align-items:center">'
                  f'<select name="{name}" data-role aria-label="{escape(label)}"><option value="">{escape(empty)}</option>{opts}'
                  f'<option value="{NEW_ROLE}">+ תחום חדש…</option></select>'
                  f'<input name="{name}_new" data-role-new hidden placeholder="שם התחום, למשל קבלן" aria-label="שם התחום החדש" style="width:170px"></span>')


def same_guess(first, last, people):
    """The one person of the site a written name most likely is: the same first name (and last, when written),
    or a last name written alone ('גיל' for אורנן גיל). None when no one or more than one fits."""
    first, last = (first or "").strip(), (last or "").strip()
    fits = [p for p in people if (p["first_name"] or "").strip() == first
            and (not last or (p["last_name"] or "").strip() in (last, "") or (p["last_name"] or "").strip().startswith(last[:1]) and len(last) <= 2)]
    if not fits and not last:
        fits = [p for p in people if (p["last_name"] or "").strip() == first]
    return fits[0]["id"] if len(fits) == 1 else None


def same_pick(k, people, rows):
    """'Same person as': a name written in a protocol ('גיל') that is someone already in the contacts ('אורנן גיל'),
    or another name in the same list. Picking one keeps the written name as that person's name on the site and
    links its tasks to them, instead of adding a new person."""
    row = rows[k] if k < len(rows) else {"first": "", "last": ""}
    guess = same_guess(row["first"], row["last"], people)
    opts = "".join(f'<option value="{p["id"]}"{" selected" if p["id"] == guess else ""}>{escape(person_label(p))}</option>'
                   for p in people)
    others = "".join(f'<option value="row:{j}">{escape((f["first"] + " " + f["last"]).strip())} (מהרשימה כאן)</option>'
                     for j, f in enumerate(rows) if j != k)
    groups = (f'<optgroup label="באנשי הקשר">{opts}</optgroup>' if opts else "") + \
             (f'<optgroup label="מהרשימה כאן">{others}</optgroup>' if others else "")
    return Markup(f'<select name="same_{k}" data-same aria-label="אותו אדם כמו" style="max-width:220px">'
                  f'<option value="">אדם חדש</option>{groups}</select>')


app.jinja_env.globals.update(role_pick=role_pick, ROLE_PICK_JS=ROLE_PICK_JS, same_pick=same_pick)


def picked_role(form, name):
    """The role chosen in a role_pick field: an existing one, or the new one typed in its box; None if none."""
    value = form.get(name) or ""
    if value == NEW_ROLE:
        value = form.get(f"{name}_new") or ""
    return _site_role_of(" ".join(value.split())[:60])


@app.route("/sites/<int:site_id>/audit-log")
def audit_log_view(site_id):
    """Who deleted, merged, released, published or decided what on the site, newest first (kept a year)."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    action = request.args.get("action", "")
    rows = db().execute("SELECT * FROM audit_log WHERE site_id=?" + (" AND action=?" if action else "") +
                        " ORDER BY at DESC, id DESC LIMIT 500", (site_id, action) if action else (site_id,)).fetchall()
    actions = [r[0] for r in db().execute("SELECT DISTINCT action FROM audit_log WHERE site_id=? ORDER BY action", (site_id,)).fetchall()]
    return page("יומן פעולות - " + s["name"], """
<p class="note">כל מחיקה, מיזוג, שחרור, פרסום והכרעה באתר: מי, מתי ומה. נשמר שנה. מוצגות 500 השורות האחרונות.</p>
{% if actions %}<div class="chips"><a href="{{ url_for('audit_log_view', site_id=s['id']) }}" {% if not action %}class="on"{% endif %}>הכול</a>
{% for a in actions %}<a href="{{ url_for('audit_log_view', site_id=s['id'], action=a) }}" {% if a == action %}class="on"{% endif %}>{{ a }}</a>{% endfor %}</div>{% endif %}
<table class="cards"><tr><th>מתי</th><th>מי</th><th>פעולה</th><th>פרטים</th></tr>
{% for r in rows %}<tr><td data-label="מתי">{{ r['at'].replace('T', ' ') }}</td><td data-label="מי">{{ r['actor'] }}</td><td data-label="פעולה"><b>{{ r['action'] }}</b></td><td data-label="פרטים">{{ r['detail'] }}</td></tr>
{% else %}<tr><td colspan="4">עוד לא נרשמו פעולות.</td></tr>{% endfor %}</table>
""", s=s, rows=rows, actions=actions, action=action)


@app.route("/sites/<int:site_id>/missing-people", methods=["GET", "POST"])
def missing_people_view(site_id):
    """Responsible people named on the site's tasks who are not in its contacts: add them once, and their tasks
    are linked to them, so each person's tasks can be listed."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    if fold_name_duplicates(site_id):
        _relink_site_tasks(site_id)
        db().commit()
    if request.method == "POST":
        back = request.form.get("next", "")
        back = back if back.startswith("/meetings/") and "//" not in back else url_for("missing_people_view", site_id=site_id)
        all_role, all_org = picked_role(request.form, "role_all"), " ".join((request.form.get("org_all") or "").split())[:80]
        same = {k[5:]: v for k, v in request.form.items() if k.startswith("same_") and v}
        picks, keys = [], []
        for k in request.form.getlist("pick"):
            first = " ".join((request.form.get(f"first_{k}") or "").split())[:60]
            if not first or k in same:
                continue
            role = picked_role(request.form, f"role_{k}") or all_role
            if not role:
                flash(f"לא נבחר תחום ל{first}. בחרו תחום לכל המסומנים למעלה, או לכל אחד בשורה שלו.")
                return redirect(back)
            picks.append((first, " ".join((request.form.get(f"last_{k}") or "").split())[:60],
                          " ".join((request.form.get(f"org_{k}") or "").split())[:80] or all_org, role))
            keys.append(k)
        added, made = 0, {}
        for k, (first, last, org, role) in zip(keys, picks):
            cid = made[k] = add_site_contact(site_id, first, last, org, role)
            written = " ".join((request.form.get(f"written_{k}") or "").split())[:60]
            if written and written != f"{first} {last}".strip():
                # the name as the protocol wrote it, when it was corrected here: the next protocol links it by itself
                db().execute("INSERT OR REPLACE INTO contact_aliases(site_id, alias, contact_id, created_at) VALUES (?,?,?,?)",
                             (site_id, written, cid, dt.datetime.now().isoformat(timespec="minutes")))
            added += 1
        known = {p["id"] for p in site_people(site_id)}
        tied, skipped = 0, []
        for k, v in same.items():
            written = " ".join((request.form.get(f"written_{k}") or "").split())[:60] or \
                " ".join(f'{request.form.get(f"first_{k}") or ""} {request.form.get(f"last_{k}") or ""}'.split())[:60]
            cid = made.get(v[4:]) if v.startswith("row:") else (int(v) if v.isdigit() and int(v) in known else None)
            if not written:
                continue
            if cid is None:
                skipped.append(written)  # 'same as' a row of the list that was not added
                continue
            db().execute("INSERT OR REPLACE INTO contact_aliases(site_id, alias, contact_id, created_at) VALUES (?,?,?,?)",
                         (site_id, written, cid, dt.datetime.now().isoformat(timespec="minutes")))
            audit(site_id, "אותו אדם", f"{written} = איש קשר {cid}")
            tied += 1
        linked = _relink_site_tasks(site_id)
        db().commit()
        msg = f"נוספו {added} אנשים לאנשי הקשר"
        if tied:
            msg += f", {tied} שמות קושרו לאנשים שכבר ברשימה"
        flash(msg + f", ונוספו {linked} שיוכים למשימות.")
        if skipped:
            flash("לא קושרו: " + ", ".join(skipped) + ". השורה שנבחרה עבורם לא סומנה להוספה.")
        return redirect(back)
    items = missing_people(site_id)
    return page("אחראים שחסרים באנשי הקשר - " + s["name"], """
<p class="note">שמות שכתובים בעמודת "לטיפול" במשימות של האתר, ואינם באנשי הקשר. הוסיפו אותם פעם אחת: המשימות שלהם ישויכו אליהם, ובכרטיס של כל איש קשר יופיעו המשימות שלו, הפתוחות ובכל הסטטוסים. אפשר לתקן שם, להשלים שם משפחה, ארגון ותפקיד לפני ההוספה. אנשים שנוספו כך עדיין בלי דוא"ל, ואפשר להשלים אותו באנשי הקשר.</p>
{% if not items %}<p class="flash" style="background:#DFF5E3;color:#1D6B33">כל האחראים שכתובים במשימות נמצאים באנשי הקשר.</p>{% else %}
<form method="post">
<div class="allbar" style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:#fff;border:1px solid #DADDE3;border-radius:10px;padding:10px;margin:8px 0">
<b style="width:100%">לכל המסומנים</b>
<input name="org_all" placeholder="ארגון, למשל שם הקבלן" aria-label="ארגון לכל המסומנים" style="width:170px">{{ role_pick('role_all', roles, label='תחום לכל המסומנים') }}
<span class="note" style="width:100%">אפשר לשנות לאדם מסוים בשורה שלו. שורה שנשארת "כמו למעלה" מקבלת את מה שנבחר כאן.</span></div>
<div style="overflow-x:auto"><table class="cards"><tr><th>להוסיף</th><th>שם פרטי</th><th>שם משפחה</th><th>ארגון</th><th>תחום</th><th>או: אותו אדם כמו</th><th>משימות</th></tr>
{% for f in items %}{% set k = loop.index0 %}<tr>
<td data-label="להוסיף"><input type="checkbox" name="pick" value="{{ k }}" {% if f.likely %}checked{% endif %} aria-label="להוסיף את {{ f.first }}"></td>
<td data-label="שם פרטי"><input type="hidden" name="written_{{ k }}" value="{{ (f.first ~ ' ' ~ f.last)|trim }}"><input name="first_{{ k }}" value="{{ f.first }}" style="width:120px"></td>
<td data-label="שם משפחה"><input name="last_{{ k }}" value="{{ f.last }}" style="width:120px"></td>
<td data-label="ארגון"><input name="org_{{ k }}" placeholder="כמו למעלה" style="width:140px"></td>
<td data-label="תחום">{{ role_pick('role_' ~ k, roles, empty='כמו למעלה') }}</td>
<td data-label="או: אותו אדם כמו">{{ same_pick(k, people, items) }}</td>
<td data-label="משימות">{{ f.open }} פתוחות · {{ f.tasks }} בסך הכול<div class="note">{{ f.sample[:80] }}</div></td></tr>{% endfor %}</table></div>
<p class="note">שם שהוא אדם שכבר ברשימה (למשל "גיל" שהוא "אורנן גיל"): בחרו אותו ב"אותו אדם כמו". השם יישמר ככינוי שלו, והמשימות שכתוב בהן "גיל" ישויכו אליו. שום משימה לא נמחקת.</p>
<p><button class="primary">הוספת המסומנים ושיוך המשימות שלהם</button> <span class="note">מילים כמו "קבלן" או "כולם" לא מסומנות מראש.</span></p>
</form>{% endif %}
<p><a href="{{ url_for('site_contacts', site_id=s['id']) }}">לרשימת אנשי הקשר</a></p>
{{ ROLE_PICK_JS }}
""", s=s, items=items, roles=_site_role_choices(site_id), people=site_people(site_id))


@app.route("/sites/<int:site_id>/contacts/quick", methods=["POST"])
def contact_quick_add(site_id):
    """A responsible person named in a protocol who is not among the site's contacts: added from the protocol
    screen with a name, organization and role. Without an email they cannot sign in until one is added."""
    if not (is_task_manager(current_contact(), site_id) or can_approve_protocols(current_contact(), site_id)):
        abort(403)
    first = " ".join((request.form.get("first_name") or "").split())[:60]
    last = " ".join((request.form.get("last_name") or "").split())[:60]
    org = " ".join((request.form.get("org") or "").split())[:80]
    role = picked_role(request.form, "role")
    if not first:
        return jsonify(ok=False, message="חסר שם"), 400
    if not role:
        return jsonify(ok=False, message="בחרו תחום, או פתחו תחום חדש"), 400
    cid = add_site_contact(site_id, first, last, org, role)
    _relink_site_tasks(site_id)
    db().commit()
    label = person_label({"first_name": first, "last_name": last, "org": org, "roles": role})
    return jsonify(ok=True, id=cid, label=label, message=f"{first} {last}".strip() + " נוסף לאנשי הקשר של האתר")


def _decision_cards(m, rows, preview, extra, confirmed, gone, gone_saved):
    """The items of a draft that need a person, one card each, in the protocol's order, then the tasks that
    dropped out of it. Everything else (unchanged rows, clearly new rows with a responsible) is approved as is."""
    cards = []
    people = site_people(m["site_id"])
    aliases = site_aliases(m["site_id"])
    for i, r in enumerate(rows):
        pv = preview[i] if preview else None
        if r.get("skip") and not r.get("decided"):
            continue
        x = extra[i]
        base = {"i": i, "row": r, "pv": pv, "x": x, "other": None, "share": None, "choices": [], "picked": r.get("decided") or ""}
        if r.get("skip"):
            base["picked"] = "notask"
        card = r.get("card") if r.get("decided") else None  # a decided row keeps the card it was decided on
        kept = None
        if card and r.get("card_task"):
            kept = db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (r["card_task"], m["site_id"])).fetchone()
        if card == "yellow" or (not card and pv and pv["tag"] == "yellow"):
            base.update(kind="yellow", title="סעיף צהוב", question="המערכת לא קראה את השורה בוודאות ("
                        + ", ".join(r.get("flags") or []) + "). תקנו אותה ברשימה המלאה, או החליטו:",
                        choices=[("release", "השורה נכונה, לפרסם אותה", "", True), ("notask", "לא משימה, לא לפרסם", "", False)])
        elif card == "changed" or (not card and pv and pv["tag"] == "changed"):
            t = kept or pv["task"]
            if t is None:
                continue
            base.update(kind="changed", title="השתנה", other=t,
                        question=f"הסעיף ממשיך את משימה {task_label(t)}, אבל משהו בו השתנה. מה נכון?",
                        choices=[(f"task:{t['id']}", "אותה משימה: לעדכן למה שכתוב עכשיו", "", True),
                                 (f"keepold:{t['id']}", "אותה משימה: להשאיר כמו שהייתה", "", False),
                                 ("new", "משימה חדשה", "", False), ("notask", "לא משימה", "", False)])
        elif card == "doubt" or (not card and x["doubt"]):
            t = kept or (pv["parent"] if pv["tag"] == "sub" and pv["parent"] is not None else (x["options"][0]["task"] if x["options"] else None))
            share = next((o["share"] for o in x["options"] if t is not None and o["task"]["id"] == t["id"]), None)
            choices = []
            if t is not None:
                choices += [(f"task:{t['id']}", f"אותה משימה: {task_label(t)} ממשיכה", "", False),
                            (f"sub:{t['id']}", f"חלק מ-{task_label(t)} (תת-משימה)", "", pv["tag"] == "sub")]
            choices += [("new", "משימה חדשה", "", pv["tag"] == "new"), ("notask", "לא משימה (כותרת, הערה)", "", False)]
            for o in x["options"]:
                if t is None or o["task"]["id"] != t["id"]:
                    choices.insert(-2, (f"task:{o['task']['id']}", f"משימה דומה אחרת: {task_label(o['task'])}"
                                        + (f" ({o['share']}%)" if o["share"] else ""), (o["task"]["text"] or "")[:90], False))
            base.update(kind="doubt", title="צריך הכרעה", other=t, share=share, choices=choices,
                        question="האם זו אותה משימה, חלק ממנה, או משימה חדשה?" if t is not None else "זו משימה חדשה?")
        elif card == "who" or not x["cid"] and not (pv and pv["task"] is not None and pv["task"]["id"] in confirmed) \
                and not r.get("no_contact_ok") and not r.get("skip"):
            base.update(kind="who", title="בלי אחראי", other=pv["task"] if pv else None,
                        question="מי אחראי לסעיף? השם שבפרוטוקול לא נמצא בוודאות באנשי הקשר של האתר.")
        else:
            continue
        named, base["leftover"] = written_people(r.get("assignee"), people, aliases)
        base["sugg"] = [(p["id"], person_label(p)) for p in named]
        if base["other"] is not None:
            base["old_html"], base["new_html"] = word_diff(base["other"]["text"], r.get("task"))
            base["history"] = task_history(base["other"]["id"])
            base["other_line"] = _person_line(base["other"])
        else:
            base["new_html"] = escape(r.get("task") or "")
        cards.append(base)
    for t, sug in gone:
        cards.append({"i": None, "kind": "gone", "title": "לא הופיעה בפרוטוקול", "task": t, "sug": sug,
                      "picked": gone_saved.get(str(t["id"]), ""), "history": task_history(t["id"]), "other_line": _person_line(t),
                      "question": "המשימה הייתה פתוחה ולא הופיעה בפרוטוקול הזה. מה מצבה?"})
    return cards


PROTOCOL_SCREEN_TPL = """
<style>
.pw{max-width:none}.pbox{background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin:0 0 12px}
.pbox h2{margin:0 0 8px;font-size:1.1875rem}.psum{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;font-size:0.9375rem}
.psum div{background:#F3F4F6;border-radius:10px;padding:8px 10px}.psum b{font-size:1.375rem;display:block}.psum .hot{background:#FDECEA}
.pprog{display:flex;align-items:center;gap:8px;font-size:0.875rem;color:var(--gray);margin-top:8px}.pprog span.bar{flex:1;height:8px;background:#E3E6EB;border-radius:4px;overflow:hidden}.pprog span.bar i{display:block;height:100%;width:0;background:#2E7D32;transition:width .3s}
.dcard{background:#fff;border:2px solid #C62828;border-radius:14px;overflow:hidden;margin:0 0 12px}.dcard[hidden]{display:none}
.dcard.k-changed{border-color:#E08A3C}.dcard.k-who{border-color:#7B5CB5}.dcard.k-gone{border-color:#1B4F8C}.dcard.k-yellow{border-color:#C9A800}
.dhead{display:flex;gap:8px;align-items:center;padding:10px 14px;background:#FDECEA;flex-wrap:wrap}.k-changed .dhead{background:#FFF1E3}.k-who .dhead{background:#F1EBFA}.k-gone .dhead{background:#E7F0FB}.k-yellow .dhead{background:#FFF9C4}
.dhead .dn{font-size:0.8125rem;font-weight:700;color:var(--gray)}.dhead .dt{margin-inline-start:auto;border-radius:12px;padding:2px 10px;font-size:0.8125rem;font-weight:700;background:#fff}
.dbody{padding:12px 14px;display:flex;flex-direction:column;gap:12px}.dq{margin:0;font-size:0.9375rem;color:#3A404C}
.dtext{background:#F7F8FA;border-radius:10px;padding:10px 12px}.dtext small{display:block;font-weight:700;color:var(--gray);font-size:0.8125rem;margin-bottom:4px}
.dtext p{margin:0;font-size:1.0625rem;line-height:1.6;white-space:pre-wrap}.dtext .dmeta{margin-top:6px;font-size:0.875rem;color:var(--gray)}
.dtext del{background:#FDE2E1;color:#8E1B1B}.dtext ins{background:#DFF5E3;color:#1D6B33;text-decoration:none}
.dhist{font-size:0.875rem}.dhist summary{cursor:pointer;color:#1B4F8C}.dhist ol{margin:6px 0 0;padding-inline-start:20px;line-height:1.7}
.dchoices{display:flex;flex-direction:column;gap:6px}.dchoices label{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--gray-line);border-radius:10px;padding:11px 12px;min-height:44px;box-sizing:border-box;cursor:pointer;font-size:1rem}
.dchoices label.sug{border-color:#2E7D32}.dchoices label.sug::after{content:"מוצע";margin-inline-start:auto;font-size:0.8125rem;color:#2E7D32;font-weight:700}
.dchoices input{width:22px;height:22px;margin:0;flex:none}.dchoices label:has(input:checked){background:#E8F5E9;border-color:#2E7D32;font-weight:700}
.dchoices small{display:block;font-weight:400;color:var(--gray);font-size:0.8125rem}
.dwho{display:flex;flex-direction:column;gap:8px;font-size:0.875rem;font-weight:700}
.pk-chosen{display:flex;gap:8px;align-items:center;background:#E8F5E9;border:1px solid #2E7D32;border-radius:10px;padding:8px 12px;font-size:1rem}.pk-chosen[hidden],.pk-open[hidden],.pk-new[hidden]{display:none}.pk-chosen button{margin-inline-start:auto;min-height:40px}
.pk-open{display:flex;flex-direction:column;gap:8px;font-weight:400}.pk-sugg{display:flex;flex-direction:column;gap:6px}.pk-sugg small{color:var(--gray)}
.pk-opt{display:block;width:100%;text-align:start;min-height:44px;background:#fff;color:var(--ink);border:1px solid var(--gray-line);border-radius:10px;padding:8px 12px;font-size:1rem}
.pk-opt:hover{background:var(--gray-light)}.pk-opt.sug{border-color:#2E7D32}.pk-opt.pk-add{border-style:dashed;color:#1B4F8C}
.pk input[type=search]{min-height:44px;font-size:1rem;width:100%}.pk-list{display:flex;flex-direction:column;gap:4px;max-height:260px;overflow-y:auto}
.pk-new{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px;background:#F7F8FA;border-radius:10px;padding:10px}.pk-new label{display:flex;flex-direction:column;gap:3px;font-size:0.8125rem;font-weight:700}.pk-new input,.pk-new select{min-height:44px;font-size:1rem}.pk-new button{grid-column:1/-1;min-height:46px}.pk-new small,.pk-new [data-err]{grid-column:1/-1}.pk-new [hidden]{display:none}
.dnav{display:flex;gap:8px;padding:10px 14px;border-top:1px solid #EEF0F3}.dnav button{flex:1;min-height:46px}
.pdone{text-align:center}.pdone button.primary{width:100%;min-height:52px;font-size:1.125rem}.pdone button:disabled{opacity:.45;cursor:not-allowed}
.pall td input:not([type=checkbox]),.pall td textarea,.pall td select{width:100%;box-sizing:border-box}.pall td.t{min-width:240px}
</style>
<script type="application/json" id="people-json">{{ people_json|tojson }}</script>
<div class="pw">
{% if not draft %}<p class="flash">הפרוטוקול כבר פורסם{% if m['approved_by'] %} (אושר על ידי {{ m['approved_by'] }}){% endif %}. אפשר לצפות בו, לא לשנות אותו כאן.</p>{% endif %}
{% for o in same_day %}<p class="flash" style="background:#FFF3E0;color:#8A4B00">יש כבר פרוטוקול לאותו תאריך: <a href="{{ url_for('meeting_review', meeting_id=o['id']) if o['status'] != 'published' else url_for('meeting_view', meeting_id=o['id']) }}">{{ protocol_title(o) }}</a> ({{ 'פורסם' if o['status'] == 'published' else 'טיוטה' }}). אם זה אותו פרוטוקול, מחקו את הטיוטה הזו.</p>{% endfor %}
<p><a href="{{ url_for('protocol_desk', site_id=m['site_id']) }}">חזרה למסך הפרוטוקולים</a>{% if has_pdf %} · <a href="{{ url_for('meeting_original', meeting_id=m['id']) }}" target="_blank">הקובץ המקורי (PDF)</a>{% else %} · <span class="note">הקובץ המקורי כבר לא שמור בשרת (נשמר שנה)</span>{% endif %}</p>
{% if new_people and can_approve %}<details class="pbox" open style="border-color:#F0C98A;background:#FFF8EE"><summary><b>{{ new_people|length }} אנשים בפרוטוקול הזה לא נמצאים באנשי הקשר</b></summary>
<p class="note">כדאי להוסיף אותם עכשיו, פעם אחת: המשימות שלהם ישויכו אליהם, והכרטיסים בהמשך יציעו אותם. אפשר לתקן שם ולהשלים ארגון.</p>
<form method="post" action="{{ url_for('missing_people_view', site_id=m['site_id']) }}"><input type="hidden" name="next" value="{{ url_for('meeting_review', meeting_id=m['id']) }}">
<div class="allbar" style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;background:#fff;border:1px solid #DADDE3;border-radius:10px;padding:10px;margin:8px 0">
<b style="width:100%">לכל המסומנים</b>
<input name="org_all" placeholder="ארגון, למשל שם הקבלן" aria-label="ארגון לכל המסומנים" style="width:170px">{{ role_pick('role_all', roles, label='תחום לכל המסומנים') }}
<span class="note" style="width:100%">אפשר לשנות לאדם מסוים בשורה שלו. שורה שנשארת "כמו למעלה" מקבלת את מה שנבחר כאן.</span></div>
{% for f in new_people %}{% set k = loop.index0 %}<div style="display:flex;flex-wrap:wrap;gap:6px 10px;align-items:center;padding:6px 0;border-top:1px solid #F3E2C8">
<input type="checkbox" name="pick" value="{{ k }}" checked aria-label="להוסיף את {{ f.first }}">
<input type="hidden" name="written_{{ k }}" value="{{ (f.first ~ ' ' ~ f.last)|trim }}"><input name="first_{{ k }}" value="{{ f.first }}" aria-label="שם פרטי" style="width:110px"><input name="last_{{ k }}" value="{{ f.last }}" placeholder="שם משפחה" aria-label="שם משפחה" style="width:110px">
<input name="org_{{ k }}" placeholder="ארגון: כמו למעלה" aria-label="ארגון" style="width:150px">{{ role_pick('role_' ~ k, roles, empty='תחום: כמו למעלה') }}
<label class="note" style="display:inline-flex;gap:6px;align-items:center">או אותו אדם כמו {{ same_pick(k, same_people, new_people) }}</label>
<span class="note">{{ f.tasks }} סעיפים</span></div>{% endfor %}
<p><button class="primary">הוספה לאנשי הקשר</button></p></form>{{ ROLE_PICK_JS }}</details>{% endif %}
<form method="post" id="pcform">
<section class="pbox"><h2>{{ protocol_title(m) }}</h2>
<div style="display:flex;flex-wrap:wrap;gap:10px 16px;align-items:end">
<label style="display:flex;flex-direction:column;font-weight:600;gap:4px">תאריך<input name="meeting_date" value="{{ day_txt }}" placeholder="dd/mm/yy" style="width:110px"></label>
<label style="display:flex;flex-direction:column;font-weight:600;gap:4px;flex:1;min-width:220px">שורת נושא<input name="title" value="{{ protocol_title(m) }}"></label>
<span class="note">סוג: {{ m['kind'] }}</span></div>
{% if history_only %}<p class="flash" style="background:#FFF3E0;color:#8A4B00">פרוטוקול ישן: יש פרוטוקול מאוחר יותר שכבר פורסם, ולכן האישור יוסיף רק היסטוריה ולא ישנה משימות קיימות.</p>{% endif %}
{% if draft %}<div class="psum" style="margin-top:12px">
<div><b>{{ summary.plain }}</b>ברורים, יאושרו כמו שהם</div>
<div class="hot"><b>{{ cards|length }}</b>צריכים את ההכרעה שלך</div>
</div>
{% if cards %}<div class="pprog"><span class="bar"><i id="pbar"></i></span><span id="pcount">0 מתוך {{ cards|length }} הוכרעו</span></div>{% endif %}{% endif %}
</section>
{% if draft %}
{% for c in cards %}{% set n = loop.index %}
<section class="dcard k-{{ c.kind }}" data-card {% if not loop.first %}hidden{% endif %}>
<div class="dhead"><span class="dn">{{ n }} מתוך {{ cards|length }}</span>
<b>{% if c.i is not none %}סעיף {{ c.row['number'] }}{% if c.row['topic'] %} · {{ c.row['topic'] }}{% endif %}{% else %}{{ c.task|pubno }}{% if c.task['topic'] %} · {{ c.task['topic'] }}{% endif %}{% endif %}</b>
<span class="dt">{{ c.title }}</span></div>
<div class="dbody">
<p class="dq">{{ c.question }}</p>
{% if c.kind == 'gone' %}
<div class="dtext"><small>המשימה הפתוחה</small><p>{{ c.task['text'] }}</p><div class="dmeta">{{ c.other_line }}</div></div>
{% else %}
<div class="dtext"><small>בפרוטוקול הזה</small><p>{{ c.new_html }}</p>
<div class="dmeta">לטיפול: {{ c.row['assignee'] or '—' }} · יעד: {{ c.row['target'] or '—' }}</div></div>
{% if c.other is not none %}<div class="dtext"><small>{{ 'המשימה הקיימת' if c.kind != 'doubt' else 'המשימה הדומה ביותר' }} · {{ c.other|pubno }}{% if c.share %} · דמיון {{ c.share }}%{% endif %}</small><p>{{ c.old_html }}</p><div class="dmeta">{{ c.other_line }}</div></div>{% endif %}
{% endif %}
{% if c.history %}<details class="dhist"><summary>היסטוריה: הופיעה {{ 'בפרוטוקול אחד' if c.history|length == 1 else 'ב-' ~ c.history|length ~ ' פרוטוקולים' }}</summary><ol>{% for d, tg in c.history %}<li>{{ d }}{% if tg %} · יעד: {{ tg }}{% endif %}</li>{% endfor %}</ol></details>{% endif %}
{% if c.kind == 'gone' %}<div class="dchoices">{% for a, lbl in gone_actions.items() %}<label class="{{ 'sug' if a == c.sug }}"><input type="radio" name="gone_{{ c.task['id'] }}" value="{{ a }}" {% if c.picked == a %}checked{% endif %}> {{ lbl }}</label>{% endfor %}</div>
{% elif c.choices %}<input type="hidden" name="card_{{ c.i }}" value="{{ c.kind }}"><input type="hidden" name="cardtask_{{ c.i }}" value="{{ c.other['id'] if c.other is not none else '' }}"><div class="dchoices">{% for v, lbl, sub, sug in c.choices %}<label class="{{ 'sug' if sug }}"><input type="radio" name="decide_{{ c.i }}" value="{{ v }}" {% if c.picked == v %}checked{% endif %}><span>{{ lbl }}{% if sub %}<small>{{ sub }}</small>{% endif %}</span></label>{% endfor %}</div>{% endif %}
{% if c.i is not none %}<div class="dwho pk" data-pick>
<span>אחראי מאושר</span>
<input type="hidden" name="contact_{{ c.i }}" value="{{ c.x.cid or '' }}" data-value>
<div class="pk-chosen" data-chosen {% if not c.x.cid %}hidden{% endif %}><span>✓ <b data-chosen-label>{% for p in people if p['id'] == c.x.cid %}{{ p|person }}{% endfor %}</b></span><button type="button" class="secondary" data-clear>החלפה</button></div>
<div class="pk-open" data-open {% if c.x.cid %}hidden{% endif %}>
{% if c.sugg or c.leftover %}<div class="pk-sugg"><small>לפי מה שכתוב בפרוטוקול: "{{ c.row['assignee'] }}"</small>
{% for pid, lbl in c.sugg %}<button type="button" class="pk-opt sug" data-id="{{ pid }}" data-label="{{ lbl }}">{{ lbl }}</button>{% endfor %}
{% if c.leftover %}<button type="button" class="pk-opt pk-add" data-new="{{ c.leftover }}">+ להוסיף את "{{ c.leftover }}" לאנשי הקשר</button>{% endif %}</div>{% endif %}
<input type="search" data-q placeholder="חיפוש לפי שם, ארגון או תפקיד" aria-label="חיפוש איש קשר" autocomplete="off">
<div class="pk-list" data-list></div>
<button type="button" class="secondary pk-newbtn" data-new="">+ איש קשר שלא ברשימה</button>
<div class="pk-new" data-newform hidden>
<label>שם פרטי<input data-f="first_name"></label><label>שם משפחה<input data-f="last_name"></label>
<label>ארגון / חברה<input data-f="org"></label>
<label>תחום<select data-f="role"><option value="">בחרו תחום</option>{% for r in roles %}<option>{{ r }}</option>{% endfor %}<option value="__new__">+ תחום חדש…</option></select></label>
<label data-rolebox hidden>שם התחום החדש<input data-f="role_new" placeholder="למשל קבלן"></label>
<button type="button" class="primary" data-add>הוספה ושיוך</button> <span class="note" data-err></span>
<small class="note">נוסף לאנשי הקשר של האתר בלי דוא"ל. אפשר להשלים דוא"ל וטלפון אחר כך באנשי הקשר.</small>
</div></div>
{% if c.kind == 'who' %}<label style="font-weight:400"><input type="checkbox" name="nobody_{{ c.i }}" {% if c.row.get('no_contact_ok') %}checked{% endif %}> אין צורך באחראי לסעיף הזה</label>{% endif %}</div>{% endif %}
</div>
<div class="dnav"><button type="button" class="secondary" data-prev {% if loop.first %}disabled{% endif %}>→ הקודם</button><button type="button" data-next>{{ 'הבא ←' if not loop.last else 'לסיום ←' }}</button></div>
</section>{% endfor %}
<section class="pbox pdone" id="pdone" {% if cards %}hidden{% endif %}>
<h2>{{ 'הכול הוכרע' if cards else 'אין סעיפים שצריכים הכרעה' }}</h2>
<p class="note">באישור: {{ summary.new }} משימות חדשות, {{ summary.cont }} ממשיכות משימה קיימת, {{ summary.sub }} תתי-משימות{% if summary.gone %}, ו-{{ summary.gone }} משימות שלא הופיעו מקבלות את ההכרעה שלך{% endif %}.</p>
{% if other_site %}<p class="flash" style="background:#FDECEA;color:#A61B1B"><b>שימו לב: שורת הנושא או שם הקובץ מזכירים את האתר {{ other_site['name'] }}.</b> הפרוטוקול נקלט לאתר {{ site_name }}. אם הוא שייך לאתר אחר, אל תאשרו: מחקו את הטיוטה וקלטו אותו לאתר הנכון.<br><label><input type="checkbox" name="site_ok" value="1"> הפרוטוקול באמת שייך לאתר {{ site_name }}</label></p>{% endif %}
{% if can_approve %}<p><button name="action" value="publish" class="primary" id="papprove" {% if cards %}disabled{% endif %} onclick="return confirm('לאשר את הפרוטוקול ואת כל המשימות שלו?')">אשר פרוטוקול ומשימות</button></p>
<p id="pmissing" class="note" {% if not cards %}hidden{% endif %}></p>{% endif %}
{% if cards %}<p><button type="button" class="secondary" data-back>חזרה לכרטיסים</button></p>{% endif %}
</section>
{% endif %}
<details class="pbox"><summary><b>כל הסעיפים ({{ rows|length }})</b> <span class="note">לתיקון נוסח, נושא, יעד או "לא משימה"</span></summary>
<div style="overflow-x:auto"><table class="cards pall"><tr><th>#</th><th>נושא</th><th>משימה</th><th>לטיפול</th><th>יעד</th><th>לא משימה</th>{% if draft %}<th>בפרסום</th>{% endif %}</tr>
{% for r in rows %}{% set i = loop.index0 %}{% set pv = preview[i] if preview else None %}<tr style="{{ 'background:#FFF59D' if r.get('flags') else '' }}">
<td data-label="#"><input name="number_{{i}}" value="{{ r['number'] }}" style="width:52px"></td>
<td data-label="נושא"><input name="topic_{{i}}" value="{{ r['topic'] }}"></td>
<td data-label="משימה" class="t"><textarea name="task_{{i}}" rows="3">{{ r['task'] }}</textarea></td>
<td data-label="לטיפול"><input name="assignee_{{i}}" value="{{ r['assignee'] }}">{% if draft and i not in carded %}<select name="contact_{{ i }}" data-search style="margin-top:4px"><option value="">בלי אחראי מאושר</option>{% for p in people %}<option value="{{ p['id'] }}" {% if p['id'] == extra[i].cid %}selected{% endif %}>{{ p|person }}</option>{% endfor %}</select>{% endif %}</td>
<td data-label="יעד"><input name="target_{{i}}" value="{{ r['target'] }}"></td>
<td data-label="לא משימה"><input type="checkbox" name="skip_{{i}}" {% if r.get('skip') %}checked{% endif %}></td>
{% if draft %}<td data-label="בפרסום">{% if pv %}{{ tag_names[pv.tag] }}{% if pv.task is not none %} · {{ pv.task|pubno }}{% endif %}{% endif %}</td>{% endif %}</tr>{% endfor %}</table></div>
{% if draft and can_approve %}<p><button name="action" value="save" class="secondary">שמירת התיקונים</button></p>{% endif %}
</details>
{% if draft and can_approve %}<p><button name="action" value="save" class="secondary">שמירה והמשך אחר כך</button></p>{% endif %}
</form>
{% if draft and can_approve %}<form method="post" action="{{ url_for('site_drafts_delete', site_id=m['site_id']) }}" onsubmit="return confirm('למחוק את הטיוטה הזו? הפעולה אינה הפיכה.')">
<input type="hidden" name="ids" value="{{ m['id'] }}"><button style="background:#fff;color:#C62828;border:1px solid #C62828">מחק טיוטה</button></form>{% endif %}
</div>
<script>
(function(){
  var cards = Array.prototype.slice.call(document.querySelectorAll('[data-card]'));
  var done = document.getElementById('pdone'); if (!done) return;
  var cur = 0;
  function decided(c){
    if (c.querySelector('input[type=radio]:checked')) return true;
    if (c.querySelector('input[type=radio]')) return false;
    var sel = c.querySelector('[data-value]'), nb = c.querySelector('input[name^=nobody_]');
    return !!((sel && sel.value) || (nb && nb.checked));
  }
  function refresh(){
    var n = cards.filter(decided).length, total = cards.length;
    var bar = document.getElementById('pbar'), cnt = document.getElementById('pcount');
    if (bar) bar.style.width = (total ? Math.round(100 * n / total) : 100) + '%';
    if (cnt) cnt.textContent = n + ' מתוך ' + total + ' הוכרעו';
    var ok = n === total, btn = document.getElementById('papprove'), miss = document.getElementById('pmissing');
    if (btn) btn.disabled = !ok;
    if (miss) { miss.hidden = ok; miss.textContent = ok ? '' : 'נשארו ' + (total - n) + ' סעיפים בלי הכרעה. האישור ייפתח כשכולם יוכרעו.'; }
  }
  function show(k){
    cur = k;
    cards.forEach(function(c, j){ c.hidden = j !== k; });
    done.hidden = k < cards.length;
    var el = k < cards.length ? cards[k] : done;
    el.scrollIntoView({behavior: 'smooth', block: 'start'});
  }
  document.addEventListener('click', function(e){
    if (e.target.closest('[data-next]')) { var u = cards.findIndex(function(c, j){ return j > cur && !decided(c); }); show(u < 0 ? cards.length : u); }
    if (e.target.closest('[data-prev]')) { show(Math.max(0, cur - 1)); }
    if (e.target.closest('[data-back]')) { var f = cards.findIndex(function(c){ return !decided(c); }); show(f < 0 ? 0 : f); }
  });
  document.addEventListener('change', function(e){
    refresh();
    var c = e.target.closest('[data-card]');
    if (c && e.target.type === 'radio') { setTimeout(function(){ var u = cards.findIndex(function(x, j){ return j > cur && !decided(x); }); show(u < 0 ? (cards.filter(decided).length === cards.length ? cards.length : cards.findIndex(function(x){ return !decided(x); })) : u); }, 250); }
  });
  var people = JSON.parse((document.getElementById('people-json') || {}).textContent || '[]');
  function choose(box, id, label){
    var v = box.querySelector('[data-value]'); v.value = id;
    box.querySelector('[data-chosen-label]').textContent = label;
    box.querySelector('[data-chosen]').hidden = !id; box.querySelector('[data-open]').hidden = !!id;
    v.dispatchEvent(new Event('change', {bubbles: true}));
  }
  function list(box, q){
    var out = box.querySelector('[data-list]'); out.innerHTML = '';
    var words = q.trim().toLowerCase().split(/\\s+/).filter(Boolean);
    if (!words.length) return;
    people.filter(function(p){ var t = p.label.toLowerCase(); return words.every(function(w){ return t.indexOf(w) !== -1; }); })
      .slice(0, 12).forEach(function(p){
        var b = document.createElement('button'); b.type = 'button'; b.className = 'pk-opt';
        b.dataset.id = p.id; b.dataset.label = p.label; b.textContent = p.label; out.appendChild(b);
      });
    if (!out.children.length) { var n = document.createElement('span'); n.className = 'note'; n.textContent = 'לא נמצא. אפשר להוסיף איש קשר חדש.'; out.appendChild(n); }
  }
  document.addEventListener('input', function(e){ var b = e.target.closest('[data-pick]'); if (b && e.target.matches('[data-q]')) list(b, e.target.value); });
  document.addEventListener('click', function(e){
    var box = e.target.closest('[data-pick]'); if (!box) return;
    var opt = e.target.closest('.pk-opt[data-id]');
    if (opt) { choose(box, opt.dataset.id, opt.dataset.label); return; }
    if (e.target.closest('[data-clear]')) { choose(box, '', ''); box.querySelector('[data-q]').focus(); return; }
    var nw = e.target.closest('[data-new]');
    if (nw) {
      var f = box.querySelector('[data-newform]'); f.hidden = false;
      var parts = (nw.dataset.new || box.querySelector('[data-q]').value || '').trim().split(/\\s+/);
      f.querySelector('[data-f=first_name]').value = parts.shift() || '';
      f.querySelector('[data-f=last_name]').value = parts.join(' ');
      f.querySelector('[data-f=first_name]').focus(); return;
    }
    if (e.target.closest('[data-add]')) {
      var form = box.querySelector('[data-newform]'), fd = new FormData();
      form.querySelectorAll('[data-f]').forEach(function(i){ fd.append(i.dataset.f, i.value); });
      var tok = document.querySelector('#pcform input[name=csrf_token]'); if (tok) fd.append('csrf_token', tok.value);
      var err = form.querySelector('[data-err]'); err.textContent = '';
      fetch({{ url_for('contact_quick_add', site_id=m['site_id'])|tojson }}, {method: 'POST', body: fd, credentials: 'same-origin', headers: {'Accept': 'application/json'}})
        .then(function(r){ return r.json(); })
        .then(function(d){
          if (!d.ok) { err.textContent = d.message || 'לא נוסף'; return; }
          people.push({id: d.id, label: d.label}); form.hidden = true; choose(box, String(d.id), d.label);
        })
        .catch(function(){ err.textContent = 'לא נוסף, נסו שוב'; });
    }
  });
  document.addEventListener('change', function(e){
    if (!e.target.matches || !e.target.matches('[data-newform] select[data-f=role]')) return;
    var rb = e.target.closest('[data-newform]').querySelector('[data-rolebox]');
    rb.hidden = e.target.value !== '__new__'; if (!rb.hidden) rb.querySelector('input').focus();
  });
  var first = cards.findIndex(function(c){ return !decided(c); });
  if (cards.length) { cur = first < 0 ? cards.length : first; cards.forEach(function(c, j){ c.hidden = j !== cur; }); done.hidden = cur < cards.length; }
  refresh();
})();
</script>
"""


def _yellow_rows(site_id):
    """Yellow rows of protocols that are not published yet, as (meeting, row index, row)."""
    out = []
    for m in db().execute("SELECT * FROM meetings WHERE site_id=? AND status!='published' ORDER BY id DESC",
                          (site_id,)).fetchall():
        for i, r in enumerate(json.loads(m["staged_rows"] or "[]")):
            if r.get("flags") and not r.get("skip"):
                out.append((m, i, r))
    return out


def _draft_meeting_for_row(meeting_id):
    m = db().execute("SELECT * FROM meetings WHERE id=?", (meeting_id,)).fetchone() or abort(404)
    if m["status"] == "published" or not is_task_manager(current_contact(), m["site_id"]):
        abort(403 if m["status"] != "published" else 404)
    return m


@app.route("/sites/<int:site_id>/yellow")
def yellow_view(site_id):
    """Yellow rows waiting in unpublished protocols: release a row, or delete it."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    # Old screen: yellow rows are decided on the one protocol screen, item by item.
    return redirect(url_for("protocol_desk", site_id=site_id))
    items = _yellow_rows(site_id)
    return page("סעיפים צהובים - " + s["name"], """
<p class="note">סעיף צהוב נשאר בקליטה עד שמתקנים אותו או משחררים את הסימון. סעיף שנשאר צהוב בזמן הפרסום נמחק, והמחיקה נרשמת.</p>
{% if not items %}<p class="note">אין סעיפים צהובים שממתינים לפרסום.</p>{% endif %}
<table class="cards"><tr><th>פרוטוקול</th><th>#</th><th>נושא</th><th>משימה</th><th>סיבה</th><th>פעולה</th></tr>
{% for m, i, r in items %}<tr style="background:#FFF59D"><td data-label="פרוטוקול">{{ m['meeting_date'] or 'לא זוהה' }} · <bdi class="fname">{{ m['source_name'] or '' }}</bdi></td>
<td data-label="#">{{ r['number'] }}</td><td data-label="נושא">{{ r['topic'] or '' }}</td><td data-label="משימה">{{ r['task'] or '' }}</td>
<td data-label="סיבה">{{ r['flags']|join(', ') }}</td>
<td data-label="פעולה"><a href="{{ url_for('meeting_review', meeting_id=m['id']) }}">פתיחה לעריכה</a>
<form method="post" action="{{ url_for('meeting_row_release', meeting_id=m['id'], idx=i) }}" style="display:inline"><button>שחרר צהוב</button></form>
<form method="post" action="{{ url_for('meeting_row_delete', meeting_id=m['id'], idx=i) }}" style="display:inline"><button style="background:#fff;color:#C62828;border:1px solid #C62828">מחק שורה</button></form></td></tr>
{% endfor %}</table>
""", s=s, items=items)


@app.route("/meetings/<int:meeting_id>/rows/<int:idx>/release", methods=["POST"])
def meeting_row_release(meeting_id, idx):
    m = _draft_meeting_for_row(meeting_id)
    rows = json.loads(m["staged_rows"] or "[]")
    if idx >= len(rows):
        abort(404)
    rows[idx]["flags"] = []
    db().execute("UPDATE meetings SET staged_rows=? WHERE id=?", (json.dumps(rows, ensure_ascii=False), meeting_id))
    db().commit()
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/meetings/")
                    else url_for("protocol_desk", site_id=m["site_id"]))


@app.route("/meetings/<int:meeting_id>/rows/<int:idx>/delete", methods=["POST"])
def meeting_row_delete(meeting_id, idx):
    m = _draft_meeting_for_row(meeting_id)
    rows = json.loads(m["staged_rows"] or "[]")
    if idx >= len(rows):
        abort(404)
    row = rows[idx]
    row["skip"] = True
    log_dropped_row(m["site_id"], meeting_id, row, "; ".join(row.get("flags") or []) or "נמחק ידנית", "נמחק ידנית")
    db().execute("UPDATE meetings SET staged_rows=? WHERE id=?", (json.dumps(rows, ensure_ascii=False), meeting_id))
    db().commit()
    return redirect(request.form.get("next") if (request.form.get("next") or "").startswith("/meetings/")
                    else url_for("protocol_desk", site_id=m["site_id"]))


# ---------------------------------------------------------------------------------------------------------------
# לוח בקרה מפקח: the supervisor's own board (option A of the three display alternatives), a page of its own and
# not the site's home. What waits for him, the critical tasks, who holds the ball, and the topics expected to get
# stuck at the next meeting, with a check of how well that forecast did on the site's own past protocols.

BOARD_TOP_TOPICS = 5  # topics forecast for the next meeting
BOARD_CRITICAL_SHOWN = 8  # critical tasks listed on the board
BOARD_BACKTEST_SHOWN = 8  # past protocols shown in the forecast check
BOARD_MIN_HISTORY = 3  # a protocol is forecast only when its series has this many protocols before it


def _root_of(site_id):
    """task_id -> the task it was merged into, at any depth (itself when never merged)."""
    parent = dict(db().execute("SELECT id, merged_into FROM tasks WHERE site_id=?", (site_id,)).fetchall())

    def root(tid):
        seen = set()
        while parent.get(tid) and tid not in seen:
            seen.add(tid)
            tid = parent[tid]
        return tid
    return {tid: root(tid) for tid in parent}


def topic_series(site_id, topic_of):
    """The site's published protocols split by kind (execution, design...), each in date order, and for each protocol
    the tasks it carried: [{"kind", "meetings": [{"id", "date", "rows": {task_id: {"target", "n"}}}]}].
    n = how many protocols of the series the task had appeared in up to and including this one."""
    root = _root_of(site_id)
    meetings = db().execute("SELECT id, kind, meeting_date FROM meetings WHERE site_id=? AND status='published' "
                            "ORDER BY meeting_date, published_at, id", (site_id,)).fetchall()
    rows = {}
    for tid, mid, target in db().execute(
            "SELECT o.task_id, o.meeting_id, o.target FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
            "WHERE m.site_id=? AND m.status='published' ORDER BY o.id", (site_id,)).fetchall():
        r = root.get(tid, tid)
        if r in topic_of:
            rows.setdefault(mid, {})[r] = target or ""
    series = {}
    for m in meetings:
        iso = parse_date(m["meeting_date"]) or (m["meeting_date"] or "")[:10]
        series.setdefault(norm_kind(m["kind"]), []).append({"id": m["id"], "date": iso, "raw": rows.get(m["id"], {})})
    out = []
    for kind, ms in series.items():
        count = Counter()
        for m in ms:
            m["rows"] = {}
            for tid, target in m["raw"].items():
                count[tid] += 1
                m["rows"][tid] = {"target": target, "n": count[tid]}
        out.append({"kind": kind, "meetings": ms})
    return out


def _closed_at_index(meetings, status_of):
    """task_id -> index of the protocol where the task was last seen, for tasks closed today (so closed there)."""
    last = {}
    for i, m in enumerate(meetings):
        for tid in m["rows"]:
            last[tid] = i
    return {tid: i for tid, i in last.items() if status_of.get(tid) in CLOSED_STATUSES + INFO_STATUSES}


def _topic_scores(meetings, i, topic_of, closed_at):
    """How likely each topic is to be stuck at the next protocol, from what protocol i showed: every task still open
    there weighs the number of protocols it has already been carried through, plus 2 if its target moved there and
    1 if its target had passed by that date. Tasks met only once weigh nothing: new is not yet stuck."""
    m, prev = meetings[i], meetings[i - 1] if i else None
    score, why = Counter(), {}
    for tid, r in m["rows"].items():
        if closed_at.get(tid, 10 ** 6) <= i:
            continue
        w = r["n"] if r["n"] >= 2 else 0
        new_t = current_target_date(r["target"])
        old_t = current_target_date(prev["rows"][tid]["target"]) if prev and tid in prev["rows"] else None
        moved = bool(new_t and old_t and new_t > old_t)
        passed = bool(new_t and m["date"] and new_t < m["date"])
        w += 2 * moved + passed
        if w:
            t = topic_of[tid]
            score[t] += w
            d = why.setdefault(t, {"carried": 0, "moved": 0, "passed": 0})
            d["carried"] += r["n"] >= 2
            d["moved"] += moved
            d["passed"] += passed
    return score, why


def _stuck_topics(meetings, i, topic_of, closed_at):
    """The topics that were in fact stuck at protocol i: a task still open there that had already appeared before
    and either has its target moved, a target that passed, or is on its third protocol or more."""
    m, prev = meetings[i], meetings[i - 1]
    out = set()
    for tid, r in m["rows"].items():
        if r["n"] < 2 or closed_at.get(tid, 10 ** 6) <= i:
            continue
        new_t = current_target_date(r["target"])
        old_t = current_target_date(prev["rows"][tid]["target"]) if tid in prev["rows"] else None
        if r["n"] >= 3 or (new_t and old_t and new_t > old_t) or (new_t and m["date"] and new_t < m["date"]):
            out.add(topic_of[tid])
    return out


def topic_forecast(site_id, tasks, topic_of):
    """The topics expected to be stuck at the next protocol of the latest protocol's kind, and a check on the past:
    for each earlier protocol, what the same rule would have forecast from the one before it, against what was
    stuck. The plain count of mentions (the old topic cards) is checked the same way, to compare."""
    status_of = {t["id"]: t["status"] for t in tasks}
    all_series = topic_series(site_id, topic_of)
    checks, hits, picks, base_hits, base_picks = [], 0, 0, 0, 0
    plain_hits, plain_picks = 0, 0
    hist = approved_history(site_id)
    orders = chapter_orders(site_id, hist) if hist else {}
    topic_codes = topic_items(topic_of, tasks, hist) if hist else {}
    cache = {}
    state_at = lambda day: cache.setdefault(day, pay_state(hist, orders, day))
    top = lambda sc: [t for t, _ in sorted(sc.items(), key=lambda x: (-x[1], x[0]))[:BOARD_TOP_TOPICS]]
    for s in all_series:
        ms = s["meetings"]
        closed_at = _closed_at_index(ms, status_of)
        mentions = Counter()
        for i, m in enumerate(ms):
            if i >= BOARD_MIN_HISTORY:
                score, why = _topic_scores(ms, i - 1, topic_of, closed_at)
                plain = top(score)
                guess = top(_add_pay_scores(score, why, ms, i - 1, topic_of, closed_at, topic_codes, state_at))
                base = [t for t, _ in sorted(mentions.items(), key=lambda x: (-x[1], x[0]))[:BOARD_TOP_TOPICS]]
                actual = _stuck_topics(ms, i, topic_of, closed_at)
                if guess and actual:
                    h = [t for t in guess if t in actual]
                    hits, picks = hits + len(h), picks + len(guess)
                    bh = [t for t in base if t in actual]
                    base_hits, base_picks = base_hits + len(bh), base_picks + len(base)
                    plain_hits += sum(t in actual for t in plain)
                    plain_picks += len(plain)
                    checks.append({"kind": s["kind"], "date": m["date"], "date_txt": _ddmmyy(m["date"]),
                                   "guess": [{"name": t, "hit": t in actual} for t in guess],
                                   "missed": sorted(actual - set(guess)), "n_hit": len(h), "n": len(guess),
                                   "base_hit": len(bh)})
            for tid in m["rows"]:
                mentions[topic_of[tid]] += 1
    checks.sort(key=lambda c: c["date"] or "", reverse=True)
    latest = max((s for s in all_series if s["meetings"]), key=lambda s: s["meetings"][-1]["date"] or "", default=None)
    now = []
    if latest:
        ms = latest["meetings"]
        closed_at = _closed_at_index(ms, status_of)
        score, why = _topic_scores(ms, len(ms) - 1, topic_of, closed_at)
        # the invoices as they stand now, not as on the protocol's day
        now_state = pay_state(hist, orders) if hist else {}
        score = _add_pay_scores(score, why, ms[:-1] + [dict(ms[-1], date="9999-12-31")], len(ms) - 1, topic_of,
                                closed_at, topic_codes, lambda _d: now_state)
        for t, v in sorted(score.items(), key=lambda x: (-x[1], x[0]))[:BOARD_TOP_TOPICS]:
            w = why[t]
            reasons = ([("משימה אחת חוזרת" if w["carried"] == 1 else f"{w['carried']} משימות חוזרות")]
                       if w["carried"] else [])
            if w["moved"]:
                reasons.append(f"יעד נדחה ב-{w['moved']}")
            if w["passed"]:
                reasons.append(f"יעד עבר ב-{w['passed']}")
            if w.get("stage"):
                reasons.append(w["stage"])
            now.append({"name": t, "score": v, "reasons": reasons})
    return {"now": now, "kind": latest["kind"] if latest else "", "checks": checks[:BOARD_BACKTEST_SHOWN],
            "n_checks": len(checks),
            "pct": round(100 * hits / picks) if picks else None,
            "base_pct": round(100 * base_hits / base_picks) if base_picks else None,
            "plain_pct": round(100 * plain_hits / plain_picks) if topic_codes and plain_picks else None,
            "topic_codes": topic_codes, "state": pay_state(hist, orders) if hist else {},
            "last_invoice": hist["invoices"][-1] if hist else None}


PAY_LOOKBACK = 3  # invoices looked back to tell work under way from work that stopped
INVOICE_DUE_DAY = 10  # an invoice is always for the previous calendar month, and is due from this day of the month


def _prev_month(day):
    """'YYYY-MM' of the calendar month before day (a date)."""
    first = day.replace(day=1) - dt.timedelta(days=1)
    return first.strftime("%Y-%m")


def invoice_month_known(day):
    """The latest invoice month known on day (ISO date): from the INVOICE_DUE_DAY of a month, the invoice of the
    month before it; earlier in the month, the one of two months back."""
    d = dt.date.fromisoformat(day[:10])
    return _prev_month(d) if d.day >= INVOICE_DUE_DAY else _prev_month(d.replace(day=1) - dt.timedelta(days=1))


def invoice_due(site_id, today=None):
    """'YYYY-MM' of the invoice the supervisor should upload now, or None: from the INVOICE_DUE_DAY of each month the
    invoice of the previous calendar month is due, on sites that take in invoices, until it is uploaded."""
    today = today or dt.date.today()
    if today.day < INVOICE_DUE_DAY:
        return None
    if not db().execute("SELECT 1 FROM invoices WHERE site_id=? LIMIT 1", (site_id,)).fetchone():
        return None
    want = _prev_month(today)
    if db().execute("SELECT 1 FROM invoices WHERE site_id=? AND month>=?", (site_id, want)).fetchone():
        return None
    return want


def send_invoice_reminder(site_id, today=None):
    """Once a month, when the previous month's invoice is due and not uploaded, a message to the site's supervisors
    (and whoever else gets the site's messages by their settings)."""
    today = today or dt.date.today()
    want = invoice_due(site_id, today)
    if not want:
        return False
    key = f"invoice_reminder:{site_id}:{want}"
    if db().execute("SELECT 1 FROM app_settings WHERE key=?", (key,)).fetchone():
        return False
    s = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
    text = (f"תזכורת: יש להעלות את החשבון של {want[5:]}/{want[:4]} באתר {s['name'] if s else ''} "
            f"(לוח בקרה מפקח > חשבונות ולוח זמנים). החשבון משפר את ניבוי המשימות.")
    for contact, mode in recipients_for_event(site_id):
        if contact["site_role"] in SUPERVISOR_ROLES:
            enqueue(site_id, contact, text, mode)
    db().execute("INSERT INTO app_settings(key, value) VALUES (?,?)", (key, today.isoformat()))
    db().commit()
    return True
PAY_WEIGHT_NEXT, PAY_WEIGHT_NOW, PAY_WEIGHT_STALLED = 2, 1, 1
PAY_NEXT_FROM = 50  # the next item in order counts as coming once the one before it is paid this far
PAY_MIN_STEP = 5  # percent paid in the lookback for work to count as under way (2% advances on every floor do not)
_CHAPTER_NOISE = {"עבודות", "עבודת", "תת", "פרק", "התבור", "חלק"}
_TOPIC_SYNONYMS = {"בטון": ("שלד", "בטון", "יציקה", "יציקות", "קונסטרוקציה", "קונסטרוקטור", "קונסטרוקטיבי"), "טייח": ("טיח", "טייח"),
                   "הריסה": ("הריסה", "הריסות"), "דיפון": ("דיפון", "כלונסאות")}


def payment_history(site_id):
    """{"invoices": [(no, month)], "items": {code: {"chapter", "desc", "amount", "pct": {invoice_no: pct}}}} from the
    invoices taken in for the site, oldest first; None when there are none."""
    inv = [(r["invoice_no"], r["month"]) for r in db().execute(
        "SELECT invoice_no, month FROM invoices WHERE site_id=? ORDER BY month, invoice_no", (site_id,))]
    if not inv:
        return None
    items, names = {}, chapter_names(site_id)
    for r in db().execute("SELECT * FROM invoice_items WHERE site_id=? ORDER BY invoice_no", (site_id,)):
        d = items.setdefault(r["code"], {"chapter": r["chapter"] or "", "desc": r["description"] or "", "pct": {},
                                         "amount": r["amount"] or 0})
        d["pct"][r["invoice_no"]] = r["pct"] or 0
        if r["chapter"]:  # a chapter renamed in a later invoice goes by its latest name
            d["chapter"], d["desc"] = r["chapter"], r["description"] or d["desc"]
    for d in items.values():
        d["label"] = names.get(d["chapter"], d["chapter"])
    return {"invoices": inv, "items": items}


def chapter_names(site_id):
    """{chapter as in the invoice: the name the site gave it}: a chapter renamed on one site only."""
    return {r[0]: r[1] for r in db().execute("SELECT chapter, name FROM chapter_names WHERE site_id=?", (site_id,))}


def _building(text):
    m = re.search(r"(?<!\d)(\d{2,3})(?!\d)", text or "")
    return m.group(1) if m else ""


def _floor_key(text):
    """'קומה 2', 'מרתף -2', 'מרתף מינוס 2', 'קרקע', 'רפסודה' as one key, to tie invoice items, schedule activities and
    tasks to the same floor."""
    t = (text or "").replace("מינוס", "-")
    if re.search(r"ק[\"״]ק", t):
        return "g"
    m = re.search(r"(?:ק[\"״]|קומה\s+)([א-ט])(?:['׳]|(?![א-ת]))", t)
    if m:
        return "f" + str("אבגדהוזחט".index(m.group(1)) + 1)
    m = re.search(r"מרתף\s*-?\s*(\d)", t)
    if m:
        return "b" + m.group(1)
    if "רפסודה" in t:
        return "raft"
    m = re.search(r"קומה\s*(\d+)", t)
    if m:
        return "f" + m.group(1)
    if "קרקע" in t:
        return "g"
    if "גג" in t or "טכני" in t:
        return "roof"
    return ""


def chapter_orders(site_id, hist):
    """{chapter: [codes in the order the work is done]} for chapters whose items match the schedule's activities by
    building and floor: the schedule's dates are not kept up to date, so only its order is used. Chapters that do not
    match get no order, and so no 'next' signal."""
    acts = db().execute("SELECT building, name, planned_start FROM schedule_acts WHERE site_id=?", (site_id,)).fetchall()
    if not acts:
        return {}
    start = {}
    for a in acts:
        k = (a["building"], _floor_key(a["name"]))
        if k[1] and (k not in start or (a["planned_start"] or "") < start[k]):
            start[k] = a["planned_start"] or ""
    out = {}
    by_ch = {}
    for code, it in hist["items"].items():
        by_ch.setdefault(it["chapter"], []).append(code)
    for ch, codes in by_ch.items():
        b = _building(ch)
        keyed = [(start.get((b, _floor_key(hist["items"][c]["desc"]))), c) for c in codes]
        if b and sum(1 for k, _ in keyed if k) >= 2:
            out[ch] = [c for k, c in sorted((k, c) for k, c in keyed if k)]
    return out


def pay_state(hist, orders, day=None):
    """{code: {"pct", "delta", "state", "desc", "chapter", "no"}} from the invoices issued by day (ISO; None = all).
    state: done (paid in full), now (PAY_MIN_STEP% or more paid in the last PAY_LOOKBACK invoices), stalled (10% or more
    paid, little change since),
    next (not started, while the item before it in the work order is paid PAY_NEXT_FROM% or more and still being
    paid), or ''."""
    inv = hist["invoices"]
    if day:
        cut = invoice_month_known(day)
        inv = [x for x in inv if x[1] <= cut]
    if not inv:
        return {}
    last, back = inv[-1][0], inv[max(0, len(inv) - 1 - PAY_LOOKBACK)][0]
    out = {}
    for code, it in hist["items"].items():
        seen = [it["pct"][n] for n, _m in inv if n in it["pct"]]
        if not seen:
            continue
        pct = seen[-1]
        delta = pct - it["pct"].get(back, 0) if len(inv) > 1 else pct
        state = "done" if pct >= 100 else "now" if delta >= PAY_MIN_STEP else "stalled" if pct >= 10 else ""
        out[code] = {"pct": pct, "delta": delta, "state": state, "desc": it["desc"], "chapter": it["chapter"],
                     "no": last}
    for codes in orders.values():
        for a, b in zip(codes, codes[1:]):
            # the item before is past PAY_NEXT_FROM and was paid in the last invoices: work moves on to this one
            if a in out and b in out and out[a]["pct"] >= PAY_NEXT_FROM and out[a]["delta"] > 0 \
                    and out[b]["pct"] < 10 and out[b]["state"] != "now":
                out[b]["state"] = "next"
                out[b]["after"] = out[a]["desc"]
    return out


def _chapter_words(chapter):
    words = [w for w in re.split(r"[\s\-–,()\"'״׳]+", chapter or "") if w and w not in _CHAPTER_NOISE and not w.isdigit()]
    out = set()
    for w in words:
        out.update(_TOPIC_SYNONYMS.get(w, (w,)))
    return {w for w in out if len(w) >= 3}


def _topic_words(topic):
    """The words of a topic's name, each also without a leading ה/ו/ב/ל/מ/ש/כ ('השלד' -> 'שלד'), split on any mark
    ('שלד/בטון', 'שלד.', 'שלד-44')."""
    out = set()
    for w in re.findall(r"[0-9A-Za-z֐-׿]+", topic or ""):
        out.add(w)
        if len(w) >= 4 and w[0] in "הובלמשכ":
            out.add(w[1:])
            if len(w) >= 5 and w[1] in "הובלמשכ":
                out.add(w[2:])
    return out


TOPIC_TEXT_MIN = 2  # tasks of a topic whose wording names a chapter, to tie the topic to it by the tasks' text
TOPIC_TEXT_SHARE = 0.25


def topic_items(topic_of, tasks, hist):
    """{topic: [codes]}: the invoice items a topic of the protocols speaks of, found with no choice by hand. A topic is
    tied to a chapter when a word of the chapter (or its usual name in the field: בטון = שלד) is in the topic's name;
    when its name names no chapter, by its tasks' wording: at least TOPIC_TEXT_MIN tasks, and a TOPIC_TEXT_SHARE of
    them, name the chapter. When the chapters are per building, only the chapter of the building that the topic or
    most of its tasks name."""
    chapters = {}
    for code, it in hist["items"].items():
        chapters.setdefault(it["chapter"], []).append(code)
    label = {it["chapter"]: it.get("label", it["chapter"]) for it in hist["items"].values()}
    words = {ch: _chapter_words(label[ch]) | _chapter_words(ch) for ch in chapters}
    by_topic = {}
    for t in tasks:
        if t["id"] in topic_of:
            by_topic.setdefault(topic_of[t["id"]], []).append(t)
    out = {}
    for topic, ts in by_topic.items():
        tw = _topic_words(topic)
        hits = [ch for ch, ws in words.items() if ws & tw]
        if not hits:
            tws = [_topic_words(t["text"]) for t in ts]
            need = max(TOPIC_TEXT_MIN, TOPIC_TEXT_SHARE * len(ts))
            hits = [ch for ch, ws in words.items() if ws and sum(1 for w in tws if ws & w) >= need]
        if not hits:
            continue
        b = _building(topic) or Counter(_building(t["text"]) for t in ts if _building(t["text"])).most_common(1)
        b = b if isinstance(b, str) else (b[0][0] if b else "")
        per_b = [ch for ch in hits if _building(ch)]
        if b and per_b:
            hits = [ch for ch in hits if not _building(ch) or _building(ch) == b] or hits
        out[topic] = [c for ch in hits for c in chapters[ch]]
    return out


def approved_chapters(site_id):
    return {r[0] for r in db().execute("SELECT chapter FROM invoice_chapters WHERE site_id=?", (site_id,))}


def pending_chapters(site_id):
    """The main chapters read from the invoices that the supervisor has not yet confirmed (all of them, after the
    site's first invoice; later, only a chapter that a new invoice brought)."""
    names = {r[0] or "" for r in db().execute("SELECT DISTINCT chapter FROM invoice_items WHERE site_id=?", (site_id,))}
    return names - approved_chapters(site_id)


def approved_history(site_id):
    """payment_history with only the confirmed chapters: the forecast uses an invoice's chapters only after the
    supervisor confirmed that they were read right."""
    hist = payment_history(site_id)
    if not hist:
        return None
    ok = approved_chapters(site_id)
    items = {c: it for c, it in hist["items"].items() if it["chapter"] in ok}
    return dict(hist, items=items) if items else None


PAY_STATE_LABEL = {"now": "בביצוע", "next": "הבא בתור", "stalled": "נעצר", "done": "שולם במלואו"}


def invoice_chapter_table(site_id):
    """The chapters as the latest invoice has them, in its order: items, contract amount, cumulative paid, percent
    paid and this month's amount (against the invoice before)."""
    inv = db().execute("SELECT invoice_no FROM invoices WHERE site_id=? ORDER BY month DESC, invoice_no DESC LIMIT 2",
                       (site_id,)).fetchall()
    if not inv:
        return []
    last, prev = inv[0][0], (inv[1][0] if len(inv) > 1 else None)
    rows, names, items = {}, chapter_names(site_id), {}
    for r in db().execute("SELECT invoice_no, code, chapter, description, amount, pct, cum FROM invoice_items WHERE site_id=? "
                          "AND invoice_no IN (?,?)", (site_id, last, prev if prev is not None else last)):
        d = rows.setdefault(r["chapter"] or "", {"name": r["chapter"] or "", "first": r["code"], "n": 0, "amount": 0.0,
                                                 "cum": None, "prev": None})
        cum = r["cum"] if r["cum"] is not None else (r["amount"] or 0) * (r["pct"] or 0) / 100
        it = items.setdefault(r["code"], {"code": r["code"], "chapter": r["chapter"] or "", "prev": None})
        if r["invoice_no"] == last:
            it.update(desc=r["description"] or "", amount=r["amount"] or 0, pct=r["pct"] or 0, cum=cum)
        else:
            it["prev"] = cum
        if r["invoice_no"] == last:
            d["first"] = min(d["first"], r["code"])
            d["n"] += 1
            d["amount"] += r["amount"] or 0
            cum = r["cum"] if r["cum"] is not None else (r["amount"] or 0) * (r["pct"] or 0) / 100
            d["cum"] = (d["cum"] or 0) + cum
        else:
            cum = r["cum"] if r["cum"] is not None else (r["amount"] or 0) * (r["pct"] or 0) / 100
            d["prev"] = (d["prev"] or 0) + cum
    out = [d for d in rows.values() if d["n"]]
    for d in out:
        d["label"] = names.get(d["name"], d["name"])
        d["pct"] = round(100 * d["cum"] / d["amount"]) if d["amount"] else 0
        d["month"] = d["cum"] - (d["prev"] or 0) if prev is not None else None
        d["items"] = sorted((dict(it, month=it["cum"] - (it["prev"] or 0) if prev is not None else None)
                             for it in items.values() if it["chapter"] == d["name"] and "cum" in it),
                            key=lambda it: it["code"])
    return sorted(out, key=lambda d: d["first"])


def topic_pay_signal(codes, state):
    """(weight, reason) for a topic from its items: the next item in the work order is coming, work under way, or
    work that stopped being paid."""
    rows = [state[c] for c in codes if c in state]
    for kind, w in (("next", PAY_WEIGHT_NEXT), ("now", PAY_WEIGHT_NOW), ("stalled", PAY_WEIGHT_STALLED)):
        r = next((r for r in sorted(rows, key=lambda r: -r["delta"]) if r["state"] == kind), None)
        if r:
            txt = {"next": f"הבא בתור לפי החשבונות: {r['desc']} (אחרי {r.get('after', '')})",
                   "now": f"בביצוע לפי חשבון {r['no']}: {r['desc']} {round(r['pct'])}%",
                   "stalled": f"לא התקדם {PAY_LOOKBACK} חשבונות: {r['desc']} {round(r['pct'])}%"}[kind]
            return w, txt
    return 0, ""


def _add_pay_scores(score, why, meetings, i, topic_of, closed_at, topic_codes, state_at):
    """Adds the invoices' weight to every topic with a task still open at protocol i, from the invoices issued by then."""
    m = meetings[i]
    if not topic_codes or not m["date"]:
        return score
    score = Counter(score)
    state = state_at(m["date"])
    for t in {topic_of[tid] for tid in m["rows"] if closed_at.get(tid, 10 ** 6) > i}:
        w, reason = topic_pay_signal(topic_codes.get(t, ()), state)
        if w:
            score[t] += w
            why.setdefault(t, {"carried": 0, "moved": 0, "passed": 0})["stage"] = reason
    return score


def _task_item(t, codes, state):
    """The item of a task: the one of its floor when the task names a floor, else None."""
    k = _floor_key(t["text"])
    if not k:
        return None
    return next((c for c in codes if c in state and _floor_key(state[c]["desc"]) == k), None)


def pay_watch(tasks, topic_of, open_ids, gone_ids, topic_codes, state):
    """gone: tasks that dropped off the protocols (waiting for closure approval, or not mentioned for a while) while
    their work is still being paid or not paid in full, so it is likely not done. paid_open: tasks still open whose
    item (by floor) is paid in full, likely done and only not closed."""
    gone, paid_open = [], []
    for t in tasks:
        codes = topic_codes.get(topic_of.get(t["id"]), ())
        if not codes:
            continue
        c = _task_item(t, codes, state)
        rows = [state[c]] if c else [state[x] for x in codes if x in state]
        if not rows:
            continue
        pct = sum(r["pct"] for r in rows) / len(rows)
        row = {"t": t, "item": rows[0]["desc"] if c else rows[0]["chapter"], "pct": round(pct), "no": rows[0]["no"]}
        if t["id"] in gone_ids and pct < 100 and any(r["state"] in ("now", "next") for r in rows):
            gone.append(row)
        elif t["id"] in open_ids and c and state[c]["state"] == "done":
            paid_open.append(row)
    key = lambda r: (r["item"], r["t"]["public_no"] or "", r["t"]["id"])
    return {"gone": sorted(gone, key=key), "paid_open": sorted(paid_open, key=key)}


def invoice_check(site_id):
    """The monthly check of what was taken in: a row per invoice, oldest first, with the sum of its items' cumulative
    amounts against the invoice's own summary, and marks for a missing month, a skipped number, or a percent that
    went down since the invoice before. Plus, per chapter, the percent paid by month (weighted by contract amount)."""
    inv = db().execute("SELECT * FROM invoices WHERE site_id=? ORDER BY month, invoice_no", (site_id,)).fetchall()
    sums = {r["invoice_no"]: (r["n"], r["cum"]) for r in db().execute(
        "SELECT invoice_no, COUNT(*) AS n, SUM(cum) AS cum FROM invoice_items WHERE site_id=? GROUP BY invoice_no",
        (site_id,))}
    pct = {}
    for r in db().execute("SELECT invoice_no, code, chapter, pct, amount FROM invoice_items WHERE site_id=?", (site_id,)):
        pct.setdefault(r["code"], {})[r["invoice_no"]] = r
    rows, prev = [], None
    for r in inv:
        n, cum = sums.get(r["invoice_no"], (0, None))
        issues = []
        if prev:
            y, m = int(prev["month"][:4]), int(prev["month"][5:])
            nxt = f"{y + (m == 12)}-{(m % 12) + 1:02d}"
            if r["month"] == prev["month"]:
                issues.append("שני חשבונות לאותו חודש")
            elif r["month"] != nxt:
                issues.append(f"חסר חשבון לחודש {nxt[5:]}/{nxt[:4]}")
            if r["invoice_no"] != prev["invoice_no"] + 1:
                issues.append(f"מספר החשבון הקודם הוא {prev['invoice_no']}")
            down = [c for c, v in pct.items() if r["invoice_no"] in v and prev["invoice_no"] in v
                    and (v[r["invoice_no"]]["pct"] or 0) < (v[prev["invoice_no"]]["pct"] or 0) - 0.01]
            if down:
                issues.append(f"{len(down)} סעיפים ירדו באחוז")
        match = None
        if cum is not None and r["contract_cum"] is not None:
            # the items include the extra works, which the summary lists apart from the contract items
            want = r["contract_cum"] + (r["extras_cum"] or 0)
            match = abs(cum - want) < 1
            if not match:
                issues.append(f"סכום הסעיפים שונה מסיכום החשבון ב-{cum - want:,.0f} ₪")
        rows.append({"no": r["invoice_no"], "month": f"{r['month'][5:]}/{r['month'][:4]}", "n": n,
                     "month_amount": r["contract_month"], "cum": r["contract_cum"] if r["contract_cum"] is not None else cum,
                     "pay": r["pay_month"], "match": match, "issues": issues})
        prev = r
    chapters = {}
    for code, v in pct.items():
        for no, r in v.items():
            d = chapters.setdefault(r["chapter"] or "", {}).setdefault(no, [0.0, 0.0])
            d[0] += (r["pct"] or 0) * (r["amount"] or 0)
            d[1] += r["amount"] or 0
    nos = [r["invoice_no"] for r in inv]
    names = chapter_names(site_id)
    grid = [{"name": names.get(ch, ch), "cells": [round(d[no][0] / d[no][1]) if no in d and d[no][1] else None for no in nos]}
            for ch, d in sorted(chapters.items(), key=lambda x: x[0])]
    return {"rows": rows, "grid": grid, "heads": [f"{r['month'][5:]}/{r['month'][2:4]}" for r in inv],
            "ok": all(not r["issues"] for r in rows),
            "unchecked": sum(1 for r in rows if r["match"] is None)}


@app.route("/sites/<int:site_id>/payments", methods=["GET", "POST"])
def site_payments(site_id):
    """חשבונות ולוח זמנים: the supervisor drops the monthly invoice (PDF) or the schedule (XML from Project); each file
    is recognised and taken in. After the site's first invoice (and when a later one brings a new chapter) the main
    chapters as read are shown for confirmation; then the chapters and their totals are shown as the invoice has them.
    The forecast ties chapters to the protocols' topics by itself, by the topics' names and their tasks' wording."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    if request.method == "POST":
        if request.form.get("action") == "advances":
            marked, changed = advance_pcts(site_id), []
            desc = {r[0]: r[1] for r in db().execute(
                "SELECT code, description FROM invoice_items WHERE site_id=?", (site_id,))}
            for key, val in request.form.items():
                if not key.startswith("adv:"):
                    continue
                code = key[4:]
                try:
                    pct = min(100.0, max(0.0, float(val or 0)))
                except ValueError:
                    continue
                if pct != advance_pct(marked, code, desc.get(code, "")):
                    db().execute("INSERT OR REPLACE INTO item_advances(site_id, code, pct) VALUES (?,?,?)",
                                 (site_id, code, pct))
                    changed.append(f"{code} {pct:g}%")
            if changed:
                audit(site_id, "סימון מקדמות בסעיפי החשבון", "; ".join(changed))
            db().commit()
            flash("✓ המקדמות נשמרו" if changed else "לא היה שינוי")
            return redirect(url_for("site_payments", site_id=site_id) + "#chapters-h")
        if request.form.get("action") == "rename_chapter":
            ch, name = request.form.get("chapter", ""), (request.form.get("name") or "").strip()
            if name and name != ch:
                db().execute("INSERT OR REPLACE INTO chapter_names(site_id, chapter, name) VALUES (?,?,?)",
                             (site_id, ch, name))
            else:
                db().execute("DELETE FROM chapter_names WHERE site_id=? AND chapter=?", (site_id, ch))
            audit(site_id, "שינוי שם פרק בחשבון", f"{ch or 'ללא פרק'} -> {name or ch or 'ללא פרק'}")
            db().commit()
            flash("✓ שם הפרק נשמר לאתר הזה בלבד")
            return redirect(url_for("site_payments", site_id=site_id) + "#chapters-h")
        if request.form.get("action") == "approve_chapters":
            now = dt.datetime.now().isoformat(timespec="minutes")
            names = sorted(pending_chapters(site_id))
            for ch in names:
                db().execute("INSERT OR REPLACE INTO invoice_chapters(site_id, chapter, approved_at) VALUES (?,?,?)",
                             (site_id, ch, now))
            audit(site_id, "אישור חלוקת החשבון לפרקים", "; ".join(n or "ללא פרק" for n in names))
            db().commit()
            flash("✓ החלוקה לפרקים אושרה. מעכשיו החשבונות משמשים בניבוי")
            return redirect(url_for("site_payments", site_id=site_id))
        done, failed = [], []
        for f in request.files.getlist("files"):
            if not f or not f.filename:
                continue
            data, name = f.read(), f.filename
            try:
                if name.lower().endswith(".xml"):
                    sch = invoice_reader.read_schedule_xml(data, name)
                    if not sch["building"]:
                        raise ValueError("לא נמצא מספר בניין בשם הפרויקט או בשם הקובץ")
                    db().execute("DELETE FROM schedule_acts WHERE site_id=? AND building=?", (site_id, sch["building"]))
                    for a in sch["acts"]:
                        db().execute("INSERT OR IGNORE INTO schedule_acts(site_id, building, name, planned_start, "
                                     "planned_end) VALUES (?,?,?,?,?)",
                                     (site_id, sch["building"], a["name"], a["start"], a["finish"]))
                    done.append(f"לוח זמנים בניין {sch['building']} ({len(sch['acts'])} פעילויות)")
                elif name.lower().endswith(".mpp"):
                    raise ValueError("קובץ Project צריך להישמר קודם בתור XML (שמירה בשם > XML)")
                else:
                    inv = invoice_reader.read_invoice(data)
                    db().execute("DELETE FROM invoice_items WHERE site_id=? AND invoice_no=?", (site_id, inv["no"]))
                    tot = inv.get("totals", {})
                    extras = sum(tot[k]["cum"] for k in invoice_reader.EXTRAS if k in tot)
                    db().execute("INSERT OR REPLACE INTO invoices(site_id, invoice_no, month, file_name, created_at, "
                                 "contract_cum, contract_month, pay_month, extras_cum) VALUES (?,?,?,?,?,?,?,?,?)",
                                 (site_id, inv["no"], inv["month"], name, dt.datetime.now().isoformat(timespec="minutes"),
                                  tot.get("contract", {}).get("cum"), tot.get("contract", {}).get("month"),
                                  tot.get("pay", {}).get("month"), extras))
                    for i in inv["items"]:
                        db().execute("INSERT OR REPLACE INTO invoice_items(site_id, invoice_no, code, chapter, "
                                     "description, pct, amount, cum) VALUES (?,?,?,?,?,?,?,?)",
                                     (site_id, inv["no"], i["code"], i["chapter"], i["description"], i["pct"],
                                      i["amount"], i.get("cum")))
                    done.append(f"חשבון {inv['no']} · {inv['month'][5:]}/{inv['month'][:4]} ({len(inv['items'])} סעיפים)")
            except Exception as e:  # one bad file does not stop the others
                failed.append(f"{name}: {e if isinstance(e, ValueError) else 'הקובץ לא נקרא'}")
        if done:
            audit(site_id, "קליטת חשבונות ולוח זמנים", "; ".join(done))
        db().commit()
        for x in done:
            flash("✓ " + x)
        for x in failed:
            flash("✗ " + x)
        return redirect(url_for("site_payments", site_id=site_id))
    hist = approved_history(site_id)
    invoices = db().execute("SELECT invoice_no, month FROM invoices WHERE site_id=? ORDER BY month DESC, invoice_no DESC",
                            (site_id,)).fetchall()
    buildings = db().execute("SELECT building, COUNT(*) AS n FROM schedule_acts WHERE site_id=? GROUP BY building "
                             "ORDER BY building", (site_id,)).fetchall()
    chapters, counts, pending = invoice_chapter_table(site_id), Counter(), pending_chapters(site_id)
    marked_adv = advance_pcts(site_id)
    first_time = bool(pending) and not approved_chapters(site_id)
    if hist:
        tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
        topic_of = site_topics(site_id, db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall())
        auto = topic_items(topic_of, tasks, hist)
        state = pay_state(hist, chapter_orders(site_id, hist))
        counts = Counter(v["state"] for v in state.values())
        by_ch = {}
        for code, it in hist["items"].items():
            by_ch.setdefault(it["chapter"], []).append(code)
        for c in chapters:
            codes = set(by_ch.get(c["name"], []))
            c["topics"] = sorted(t for t, cs in auto.items() if set(cs) & codes)
            c["moving"] = sum(1 for x in codes if state.get(x, {}).get("state") in ("now", "next"))
            c["pending"] = c["name"] in pending
            for it in c["items"]:
                it["adv"] = advance_pct(marked_adv, it["code"], it["desc"])
                it["code_state"] = state.get(it["code"], {}).get("state") or ""
                it["state"] = PAY_STATE_LABEL.get(it["code_state"], "")
    tot = {k: sum(c[k] or 0 for c in chapters) for k in ("n", "amount", "cum")}
    tot["month"] = sum(c["month"] for c in chapters if c.get("month") is not None) if any(
        c.get("month") is not None for c in chapters) else None
    check = invoice_check(site_id) if invoices else None
    return page("חשבונות ולוח זמנים", """
<style>
.pay{max-width:none}
.pay .grid{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
@media (min-width:1000px){.pay .grid{grid-template-columns:minmax(0,1fr) 18.75rem}}
.pay .side{display:flex;flex-direction:column;gap:10px}
.pay .box{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px}
.pay .box h3{margin:0 0 6px;font-size:1.0625rem}
.pay .drop{display:block;border:2px dashed #1240e0;border-radius:12px;padding:14px;text-align:center;background:#F5F7FF;margin:0 0 8px}
.pay .drop input{font-size:1rem;max-width:100%}
.pay .chips2{display:flex;gap:6px;flex-wrap:wrap;margin:4px 0}
.pay .c2{display:inline-block;padding:2px 9px;border-radius:999px;background:#E8F0FA;color:#1D4E89;font-size:0.8125rem;white-space:nowrap}
.pay .c2.ok{background:#E7F4EC;color:#1E7A46}.pay .c2.hot{background:#FEF0E6;color:#B54708}.pay .c2.mute{background:#F1F2F4;color:#4A5568}
.pay .sum{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.pay .sum div{border:1px solid var(--line);border-radius:10px;padding:6px 10px}.pay .sum b{font-size:1.375rem;display:block;line-height:1.2}.pay .sum small{color:var(--gray)}
.pay .chs{background:#fff;border:1px solid var(--line);border-radius:12px;padding:0 12px}
.pay .ch{border-top:1px solid #EEF0F3}.pay .ch:first-of-type{border-top:0}
.pay .ch>summary,.pay .chead{list-style:none;display:grid;grid-template-columns:minmax(0,1fr) 4.375rem 6.875rem;gap:4px 12px;align-items:center;padding:10px 0;cursor:pointer}
.pay .ch>summary::-webkit-details-marker{display:none}
.pay .chead{cursor:default;font-size:0.8125rem;color:var(--gray);padding:8px 0}
.pay .nm b{font-size:1rem}.pay .nm small{display:block;color:var(--gray);font-size:0.8125rem}
.pay .track{grid-column:1/-1;position:relative;height:12px;background:#E8ECF1;border-radius:6px;overflow:hidden}
.pay .track i{position:absolute;inset-block:0;inset-inline-start:0;background:#5B6B80}.pay .track em{position:absolute;inset-block:0;background:#C62828}
.pay .num{text-align:center;white-space:nowrap;font-variant-numeric:tabular-nums}
.pay .hide{display:none}
@media (min-width:760px){.pay .ch>summary,.pay .chead{grid-template-columns:minmax(0,15rem) minmax(0,1fr) 3.75rem 6.875rem 6.25rem}.pay .track{grid-column:auto}.pay .hide{display:block}}
.pay .legend{display:flex;gap:14px;font-size:0.8125rem;color:var(--gray);margin:0 0 6px}.pay .legend span::before{content:"";display:inline-block;width:10px;height:10px;border-radius:2px;margin-inline-end:5px;background:#5B6B80;vertical-align:middle}.pay .legend span.m::before{background:#C62828}
.pay .sub{padding:0 0 12px}.pay .sub table{width:100%;border-collapse:collapse;font-size:0.8125rem}
.pay .total{display:grid;grid-template-columns:minmax(0,1fr) 4.375rem 6.875rem;gap:12px;padding:10px 0;border-top:2px solid #16202B;font-weight:700}
@media (min-width:760px){.pay .total{grid-template-columns:minmax(0,15rem) minmax(0,1fr) 3.75rem 6.875rem 6.25rem}}
.pay .chs.wait{border-color:#B54708}
.pay .ch>summary:hover{background:#FAFBFC}.pay .ch[open]>summary{background:#F5F7FA;margin:0 -12px;padding-inline:12px}
.pay .sub td{border:0;border-top:1px solid #EEF0F3;padding:6px 8px;font-size:0.875rem!important}.pay .sub th{background:none;border:0;font-size:0.8125rem}
.pay .track.mini{display:block;height:5px;margin-top:4px;max-width:220px}
.pay .st{display:inline-block;padding:1px 9px;border-radius:999px;font-size:0.8125rem;white-space:nowrap;background:#F1F2F4;color:#4A5568}
.pay .st-now{background:#E8F0FA;color:#1D4E89}
@media (max-width:640px){.pay .items thead{display:none}.pay .items,.pay .items tbody{display:block}.pay .items tr{display:grid;grid-template-columns:repeat(3,minmax(0,1fr)) auto;gap:2px 8px;padding:8px 0;border-top:1px solid #EEF0F3}
.pay .items td{display:block;border:0!important;padding:0!important;text-align:start;min-width:0!important;white-space:nowrap}.pay .items td:nth-child(1),.pay .items td:nth-child(3){display:none}
.pay .items td:nth-child(2){grid-column:1/-1;white-space:normal}.pay .items td.num::before{content:attr(data-label);display:block;color:var(--gray);font-size:0.8125rem}}.pay .st-next{background:#E7F4EC;color:#1E7A46}.pay .st-stalled{background:#FEF0E6;color:#B54708}
</style>
<div class="pay">
<p class="note" style="margin:0 0 10px">{{ s['name'] }} · <a href="{{ url_for('supervisor_board', site_id=s['id']) }}">ללוח בקרה מפקח</a>{% if buildings and not pending %} · <a href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}"><b>לוח זמנים מול תשלומים</b></a> · <a href="{{ url_for('building_map_page', site_id=s['id']) }}"><b>מפת בניינים</b></a>{% endif %}</p>
<div class="grid"><div>
{% if pending %}
<h2 id="approve-h" style="margin-top:0">{{ 'אישור החלוקה לפרקים ראשיים' if first_time else 'פרקים חדשים בחשבון לאישור' }}</h2>
<p style="background:#FEF0E6;border-radius:12px;padding:10px 14px;margin:0 0 8px">{% if first_time %}זה החשבון הראשון של האתר. בדקו שהפרקים הראשיים והסכומים נקראו כמו בחשבון.{% else %}בחשבון האחרון יש {{ pending|length }} פרקים שלא היו קודם (מסומנים). בדקו שנקראו נכון.{% endif %} עד האישור החשבונות לא משמשים בניבוי. אם פרק נקרא לא נכון, אל תאשרו ושלחו את החשבון לבדיקה.</p>
<form method="post" style="margin:0 0 10px"><input type="hidden" name="action" value="approve_chapters"><button>{{ 'אשר את החלוקה' if first_time else 'אשר את הפרקים החדשים' }}</button></form>
{% endif %}
{% if chapters %}
{% if not pending %}<h2 id="chapters-h" style="margin-top:0">פרקי החשבון <span class="note" style="font-weight:400">כמו בחשבון {{ invoices[0]['invoice_no'] }} · לחיצה על פרק פותחת את תת הסעיפים</span></h2>{% endif %}
<div class="legend"><span>שולם עד החודש הקודם</span><span class="m">שולם החודש</span></div>
<div class="chs{% if pending %} wait{% endif %}">
<div class="chead"><span>פרק</span><span class="hide">שולם</span><span class="num">%</span><span class="num hide">מצטבר ₪</span><span class="num">החודש ₪</span></div>
{% for c in chapters %}{% set prevc = (c.cum or 0) - (c.month or 0) %}
<details class="ch"><summary{% if c.pending and not first_time %} style="background:#FEF0E6"{% endif %}><span class="nm"><b>{{ c.label or 'ללא פרק' }}</b>{% if c.label != c.name %} <span class="note">(בחשבון: {{ c.name or 'ללא פרק' }})</span>{% endif %}<small>{{ c["items"]|length }} תת סעיפים · חוזה {{ '{:,.0f}'.format(c.amount) }}</small>{% if c.topics or c.moving %}<span class="chips2">{% for t in c.topics %}<span class="c2 ok">{{ t }}</span>{% endfor %}{% if c.moving %}<span class="c2">{{ c.moving }} בתנועה</span>{% endif %}</span>{% endif %}</span>
<span class="track" role="img" aria-label="שולם {{ c.pct }}%">{% if c.amount %}<i style="width:{{ (100 * prevc / c.amount)|round(1) }}%"></i><em style="inset-inline-start:{{ (100 * prevc / c.amount)|round(1) }}%;width:{{ (100 * (c.month or 0) / c.amount)|round(1) }}%"></em>{% endif %}</span>
<b class="num">{{ c.pct }}%</b><span class="num hide">{{ '{:,.0f}'.format(c.cum) if c.cum is not none else '–' }}</span><span class="num">{{ '{:,.0f}'.format(c.month) if c.month else '–' }}</span></summary>
<div class="sub">{% if c["items"] %}<form method="post"><input type="hidden" name="action" value="advances"><div style="overflow-x:auto"><table class="items">
<thead><tr><th>סעיף</th><th style="text-align:start">תיאור</th><th>סכום חוזה</th><th>מצטבר</th><th>שולם</th><th>החודש</th><th>מצב</th><th>מקדמה %</th></tr></thead><tbody>
{% for it in c["items"] %}{% set ip = it.pct or 0 %}{% set im = (100 * (it.month or 0) / it.amount) if it.amount else 0 %}<tr><td data-label="סעיף" style="white-space:nowrap;direction:ltr;color:var(--gray)">{{ it.code }}</td><td data-label="תיאור"><b style="font-weight:600">{{ it.desc }}</b><span class="track mini"><i style="width:{{ (ip - im)|round(1) }}%"></i><em style="inset-inline-start:{{ (ip - im)|round(1) }}%;width:{{ im|round(1) }}%"></em></span></td><td data-label="סכום חוזה" class="num">{{ '{:,.0f}'.format(it.amount) }}</td><td data-label="מצטבר" class="num">{{ '{:,.0f}'.format(it.cum) }}</td><td data-label="שולם" class="num">{{ ip|round|int }}%</td><td data-label="החודש" class="num">{{ '{:,.0f}'.format(it.month) if it.month else '–' }}</td><td data-label="מצב">{% if it.state %}<span class="st st-{{ it.code_state }}">{{ it.state }}</span>{% endif %}</td><td data-label="מקדמה %"><input type="number" name="adv:{{ it.code }}" value="{{ '%g'|format(it.adv) if it.adv else '' }}" min="0" max="100" step="1" placeholder="0" aria-label="אחוז מקדמה בסעיף {{ it.code }}" style="width:72px"></td></tr>{% endfor %}
</tbody></table></div><p style="margin:6px 0 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap"><button>שמור מקדמות</button><span class="note">מקדמה = החלק בסעיף שמשולם לפני העבודה בשטח (כנגד ערבות, הזמנה, שופ דרואינג). 100 = כל הסעיף. החלק הזה לא נספר בהתקדמות מול לוח הזמנים.</span></p></form>{% endif %}
<details style="margin-top:6px"><summary class="note" style="cursor:pointer">שינוי שם הפרק</summary><form method="post" style="display:flex;gap:6px;flex-wrap:wrap;margin:4px 0"><input type="hidden" name="action" value="rename_chapter"><input type="hidden" name="chapter" value="{{ c.name }}"><input name="name" value="{{ c.label }}" aria-label="שם הפרק באתר הזה" style="min-width:180px"><button>שמור</button></form><span class="note">לאתר הזה בלבד. ריק = השם שבחשבון.</span></details></div></details>{% endfor %}
<div class="total"><span>סה"כ · {{ tot.n }} סעיפים · חוזה {{ '{:,.0f}'.format(tot.amount) }}</span><span class="hide"></span><span class="num">{{ (100 * tot.cum / tot.amount)|round|int if tot.amount else 0 }}%</span><span class="num hide">{{ '{:,.0f}'.format(tot.cum) }}</span><span class="num">{{ '{:,.0f}'.format(tot.month) if tot.month is not none else '–' }}</span></div>
</div>
{% if not pending %}<p class="note">הסכומים כפי שהם בחשבון (כולל עבודות חריגות). הנושאים בירוק הם הנושאים בפרוטוקולים שהניבוי קישר לפרק בעצמו, לפי שם הנושא ולפי נוסח המשימות.</p>{% endif %}
{% elif not pending %}<p class="note">עוד לא נקלטו חשבונות. העלו את החשבון הראשון כדי לראות כאן את הפרקים.</p>{% endif %}
</div>
<div class="side">
{% if invoices %}<div class="box"><h3>חשבון {{ invoices[0]['invoice_no'] }} · {{ invoices[0]['month'][5:] }}/{{ invoices[0]['month'][:4] }}</h3><div class="sum">
<div><b>{{ '{:,.0f}'.format(tot.cum) }}</b><small>מצטבר ₪ ({{ (100 * tot.cum / tot.amount)|round|int if tot.amount else 0 }}%)</small></div><div><b>{{ '{:,.0f}'.format(tot.month) if tot.month is not none else '–' }}</b><small>החודש ₪</small></div>
{% if not pending %}<div><b>{{ counts['now'] }}</b><small>סעיפים בביצוע</small></div><div><b>{{ counts['next'] }}</b><small>הבאים בתור</small></div><div><b>{{ counts['stalled'] }}</b><small>נעצרו</small></div><div><b>{{ counts['done'] }}</b><small>שולמו במלואם</small></div>{% endif %}</div></div>{% endif %}
{% if due %}<p style="background:#FEF0E6;border-radius:12px;padding:10px 14px;font-weight:600;margin:0">יש להעלות את החשבון של {{ due[5:] }}/{{ due[:4] }}. החשבון תמיד מתייחס לחודש הקלנדרי הקודם, ומועלה אחרי ה-{{ due_day }} בחודש.</p>{% endif %}
<form method="post" enctype="multipart/form-data">
<label class="drop"><b>חשבון חודשי (PDF) או לוח זמנים (XML)</b><br><span class="note">אפשר כמה קבצים יחד. חשבון שכבר נקלט מתעדכן.</span><br><input type="file" name="files" multiple accept=".pdf,.xml,.mpp" required></label>
<button>קליטה</button></form>
<div class="box"><h3>מה נקלט</h3><div class="chips2">{% if invoices %}<span class="c2 ok">{{ invoices|length }} חשבונות</span>{% else %}<span class="c2 hot">עוד לא נקלטו חשבונות</span>{% endif %}
{% for b in buildings %}<span class="c2 ok">לוח זמנים בניין {{ b['building'] }} · {{ b['n'] }} פעילויות</span>{% else %}<span class="c2 mute">אין לוח זמנים</span>{% endfor %}</div>
{% if check %}<p style="margin:6px 0 0;font-weight:600;color:{{ '#1E7A46' if check.ok else '#B54708' }}">{{ '✓ אין חודש חסר' if check.ok else 'יש חשבונות לבדיקה' }} · <a href="#check-h">בקרת קליטה</a></p>{% endif %}
<p class="note" style="margin:6px 0 0">את לוח הזמנים שומרים מ-Project בתור XML (קובץ > שמירה בשם > XML). משתמשים רק בסדר העבודות שבו, לא בתאריכים.</p></div>
</div></div>
{% if check %}
<h2 id="check-h">בקרת קליטה לפי חודשים</h2>
<p style="margin:0 0 8px;font-weight:600;color:{{ '#1E7A46' if check.ok else '#B54708' }}">{% if check.ok and check.unchecked %}✓ כל {{ check.rows|length }} החשבונות נקלטו ואין חודש חסר. {{ check.unchecked }} מהם נקלטו לפני שנוספה ההשוואה לסיכום: העלו אותם שוב (הם יוחלפו) כדי לראות את הסכומים ואת ההשוואה{% elif check.ok %}✓ כל {{ check.rows|length }} החשבונות נקלטו: אין חודש חסר, וסכום הסעיפים שווה לסיכום של כל חשבון{% else %}יש {{ check.rows|selectattr('issues')|list|length }} חשבונות לבדיקה (מסומנים בכתום){% endif %}</p>
<div style="overflow-x:auto"><table style="width:100%;border-collapse:collapse;font-size:0.875rem;background:#fff;white-space:nowrap">
<thead><tr><th>חודש</th><th>חשבון</th><th>סעיפים</th><th>סעיפי חוזה החודש</th><th>מצטבר</th><th>לתשלום ללא מע"מ</th><th>בדיקה</th></tr></thead><tbody>
{% for r in check.rows|reverse %}<tr style="border-top:1px solid #EEF0F3{% if r.issues %};background:#FEF0E6{% endif %}"><td>{{ r.month }}</td><td>{{ r.no }}</td><td>{{ r.n }}</td><td>{{ '{:,.0f}'.format(r.month_amount) if r.month_amount is not none else '–' }}</td><td>{{ '{:,.0f}'.format(r.cum) if r.cum is not none else '–' }}</td><td>{{ '{:,.0f}'.format(r.pay) if r.pay is not none else '–' }}</td><td>{% if r.issues %}{{ r.issues|join(' · ') }}{% elif r.match %}✓ תואם לסיכום{% else %}✓ להעלות שוב להשוואה{% endif %}</td></tr>{% endfor %}
</tbody></table></div>
<details style="margin:10px 0"><summary>אחוז ששולם לפי פרק וחודש</summary>
<div style="overflow-x:auto"><table style="border-collapse:collapse;font-size:0.8125rem;background:#fff;white-space:nowrap">
<thead><tr><th style="text-align:start;padding:4px 6px">פרק</th>{% for h in check.heads %}<th style="padding:4px 6px">{{ h }}</th>{% endfor %}</tr></thead><tbody>
{% for g in check.grid %}<tr style="border-top:1px solid #EEF0F3"><td style="padding:4px 6px">{{ g.name or 'ללא פרק' }}</td>{% for c in g.cells %}<td style="padding:4px 6px;text-align:center">{{ c if c is not none else '' }}</td>{% endfor %}</tr>{% endfor %}
</tbody></table></div></details>
{% endif %}
</div>""", s=s, invoices=invoices, buildings=buildings, chapters=chapters, counts=counts, tot=tot,
                pending=pending, first_time=first_time, due=invoice_due(site_id), due_day=INVOICE_DUE_DAY, check=check)


# The schedule's activities of a chapter's trade: a chapter of the invoice is tied to the schedule's activities whose
# name has one of these words, and, when the chapter names a building, only to that building's schedule.
_SCHEDULE_TRADES = {
    "בטון": ("טפסנות", "יציקה", "זיון", "קירות ותקרה"), "טייח": ("טיח", "שפכטל"), "טיח": ("טיח", "שפכטל"),
    "צבע": ("צבע",), "מסגרות": ("מסגרות", "משקופי פלדה"), "נגרות": ("נגרות",), "ריצוף": ("ריצוף",),
    "חיפוי": ("חיפוי",), "איטום": ("איטום",), "אינסטלציה": ("אינסטלציה", "אמבטיה", "אסלות", "מקלחונים"),
    "חשמל": ("חשמל", "תאורה"), "אלומיניום": ("אלומיניום", "חלונות"), "מיזוג": ("מיזוג",), "מעליות": ("מעלית",),
    "פיתוח": ("פיתוח",), "חפירה": ("חפירה",), "דיפון": ("דיפון",), "הריסה": ("הריסה",)}


def _month_end(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1)


def _next_month(ym):
    y, m = int(ym[:4]), int(ym[5:7])
    return f"{y + (m == 12)}-{m % 12 + 1:02d}"


def chapter_schedule(site_id, hist):
    """{chapter: [(start, finish) dates]}: each invoice chapter's activities in the schedule, by its trade's words
    (and its building, when it names one). Chapters with no such activity are left out."""
    acts = []
    for a in db().execute("SELECT building, name, planned_start, planned_end FROM schedule_acts WHERE site_id=?",
                          (site_id,)):
        try:
            st = dt.date.fromisoformat((a["planned_start"] or "")[:10])
            fn = dt.date.fromisoformat((a["planned_end"] or a["planned_start"] or "")[:10])
        except ValueError:
            continue
        acts.append((a["building"], a["name"] or "", st, max(st, fn)))
    out = {}
    for ch in {it["chapter"] for it in hist["items"].values()}:
        text = " ".join({ch, next((it.get("label", ch) for it in hist["items"].values() if it["chapter"] == ch), ch)})
        words = [w for k, ws in _SCHEDULE_TRADES.items() if k in text for w in ws]
        if "חרש" in text or "תלית" in text:  # heavy steel to hang the building over the excavation: the dig's stage
            words = ["חפירה", "דיפון"]
        b = _building(text)
        hit = [(st, fn) for bb, name, st, fn in acts if words and any(w in name for w in words) and (not b or bb == b)]
        if hit:
            out[ch] = hit
    return out


# Items paid ahead of the work in the field, as a matter of course (the elevator ordered against a bank guarantee,
# the aluminium shop drawings): left out of the progress against the schedule.
ADVANCE_WORDS = ("כנגד ערבות", "הזמנת", "מקדמה", "שופ", "shop")


def is_advance_item(desc):
    d = (desc or "").replace("-", " ").lower()
    return any(w in d for w in ADVANCE_WORDS)


def advance_pcts(site_id):
    """{code: percent of the item that is an advance} as the supervisor marked it on the payments page."""
    return {r[0]: r[1] for r in db().execute("SELECT code, pct FROM item_advances WHERE site_id=?", (site_id,))}


def advance_pct(marked, code, desc):
    """The advance part of an item: as marked, else all of it for an item that is an advance by its wording."""
    return marked[code] if code in marked else (100.0 if is_advance_item(desc) else 0.0)


def plan_vs_paid(site_id, hist=None):
    """The contract schedule against the invoices, for the chapters tied to the schedule: per month, the amount that
    should have been done by the schedule (each activity weighted by its length) and the amount paid by the invoice
    of that month; and per chapter, the percent planned and paid by the latest invoice. None without both."""
    hist = hist or approved_history(site_id)
    if not hist:
        return None
    sched = chapter_schedule(site_id, hist)
    by_ch, label, advances, adv = {}, {}, {}, {}
    marked = advance_pcts(site_id)
    for code, it in hist["items"].items():
        label[it["chapter"]] = it.get("label", it["chapter"])
        adv[code] = min(100.0, max(0.0, advance_pct(marked, code, it["desc"])))
        if adv[code]:
            advances.setdefault(it["chapter"], []).append(
                it["desc"] + ("" if adv[code] >= 100 else f" ({adv[code]:g}%)"))
        if adv[code] >= 100:
            continue
        by_ch.setdefault(it["chapter"], []).append(code)
    inv = hist["invoices"]
    last_month = inv[-1][1]
    first = min(min(st for st, _ in v) for v in sched.values()).strftime("%Y-%m")
    end = max(max(fn for _, fn in v) for v in sched.values()).strftime("%Y-%m")
    months, ym = [], min(first, inv[0][1])
    while ym <= max(end, last_month):
        months.append(ym)
        ym = _next_month(ym)
    inv_of = {}
    for no, m in inv:
        inv_of[m] = no  # the last invoice of a month counts

    def planned(ch, day):
        tot = sum((fn - st).days + 1 for st, fn in sched[ch])
        done = sum(((fn - st).days + 1) if day >= fn else max(0, (day - st).days + 1) for st, fn in sched[ch])
        return 100 * done / tot if tot else 0

    field = lambda c: hist["items"][c]["amount"] * (100 - adv[c]) / 100  # the part of the item done in the field

    def paid(ch, no):
        codes = by_ch[ch]
        amt = sum(field(c) for c in codes)
        return sum(hist["items"][c]["amount"] * max(0.0, hist["items"][c]["pct"].get(no, 0) - adv[c]) / 100
                   for c in codes) * 100 / amt if amt else 0

    sched = {ch: v for ch, v in sched.items() if ch in by_ch}
    if not sched:
        return None
    amount = {ch: sum(field(c) for c in by_ch[ch]) for ch in sched}
    plan, pay, last_no = [], [], None
    for ym in months:
        day = _month_end(ym)
        plan.append(sum(amount[ch] * planned(ch, day) / 100 for ch in sched))
        last_no = inv_of.get(ym, last_no)
        pay.append(sum(amount[ch] * paid(ch, last_no) / 100 for ch in sched) if ym <= last_month and last_no else None)
    today = _month_end(last_month)

    def months_ahead(reached):
        """Months between the latest invoice and the month the schedule reaches what was paid: + ahead, - behind."""
        i = next((k for k, ym in enumerate(months) if reached(_month_end(ym))), None)
        return None if i is None else i - months.index(last_month)

    rows = []
    for ch in sorted(sched, key=lambda c: min(st for st, _ in sched[c])):
        rows.append({"chapter": ch, "label": label[ch], "amount": amount[ch], "acts": len(sched[ch]),
                     "plan": round(planned(ch, today)), "paid": round(paid(ch, inv[-1][0])),
                     "start": min(st for st, _ in sched[ch]), "advances": advances.get(ch, [])})
        p = rows[-1]["paid"]
        rows[-1]["ahead"] = (months_ahead(lambda day, ch=ch, p=p: planned(ch, day) >= p - 0.5)
                             if 0 < p and not (p >= 99.5 and rows[-1]["plan"] >= 99.5) else None)
    unlinked = sorted(label[ch] or "ללא פרק" for ch in by_ch if ch not in sched)
    i_now = months.index(last_month)
    ahead = next((k for k, v in enumerate(plan) if v >= pay[i_now] - 1), None)
    return {"months": months, "plan": plan, "paid": pay, "rows": rows, "unlinked": unlinked, "now": i_now,
            "month": last_month, "plan_now": plan[i_now], "paid_now": pay[i_now],
            "ahead": None if ahead is None else ahead - i_now, "reach_month": months[ahead] if ahead is not None else None}


PROCESS_SHOWN = 6  # next processes on the page and in the reminder
PROCESS_TASKS = 3  # tasks named per process


def next_processes(site_id, pvp=None, fc=None):
    """What comes next by the payments and the work order, each with the protocols' tasks of its topic that are still
    open (to do, for information, to follow): the next floor (or item) after one being paid, then the chapters of
    the schedule not yet paid, earliest in the contract order first."""
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    if fc is None:
        topic_of = site_topics(site_id, db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall())
        fc = topic_forecast(site_id, tasks, topic_of)
    else:
        topic_of = site_topics(site_id, db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall())
    hist = approved_history(site_id)
    if not hist:
        return []
    pvp = pvp if pvp is not None else plan_vs_paid(site_id, hist)
    state, topic_codes = fc["state"], fc["topic_codes"]
    label = {it["chapter"]: it.get("label", it["chapter"]) for it in hist["items"].values()}
    out = []
    for code, r in sorted(state.items(), key=lambda x: x[0]):
        if r["state"] == "next":
            out.append({"title": f"{label.get(r['chapter'], r['chapter'])}, {r['desc']}",
                        "why": f"הבא בסדר העבודות אחרי {r.get('after', '')}, שמשולם עכשיו", "codes": {code}})
    if pvp:
        rows = pvp["rows"]
        for i, row in enumerate(rows):
            if i and row["paid"] < PAY_MIN_STEP and rows[i - 1]["paid"] >= PAY_MIN_STEP:
                before = rows[i - 1]["label"]
                codes = {c for c, it in hist["items"].items() if it["chapter"] == row["chapter"]}
                late = row["plan"] >= PAY_MIN_STEP
                out.append({"title": row["label"],
                            "why": (f"לפי הלוח היה אמור להתחיל ({row['plan']}% מתוכנן), ועוד לא שולם" if late
                                    else f"הבא בסדר הלוח אחרי {before}"), "codes": codes})
    open_t = [t for t in tasks if t["status"] not in CLOSED_STATUSES]
    for p in out:
        topics = sorted(t for t, cs in topic_codes.items() if set(cs) & p["codes"])
        ts = sorted((t for t in open_t if topic_of.get(t["id"]) in topics), key=lambda t: t["id"])
        p.update(topics=topics, tasks=ts[:PROCESS_TASKS], n_tasks=len(ts))
    return out[:PROCESS_SHOWN]


def send_process_reminder(site_id, today=None):
    """Once a month, from the 10th, when the previous month's invoice is in: a message to the site's supervisors with
    the next processes and how many open tasks each one's topic has, to check them before the work gets there."""
    today = today or dt.date.today()
    if today.day < INVOICE_DUE_DAY or invoice_due(site_id, today):
        return False
    key = f"process_reminder:{site_id}:{today.strftime('%Y-%m')}"
    if db().execute("SELECT 1 FROM app_settings WHERE key=?", (key,)).fetchone():
        return False
    procs = next_processes(site_id)
    if not procs:
        return False
    s = db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()
    lines = [f"- {p['title']}: {p['why']}" + (f" · {p['n_tasks'] if p['n_tasks'] > 1 else 'משימה'} {'משימות פתוחות' if p['n_tasks'] > 1 else 'פתוחה אחת'} בנושא {', '.join(p['topics'])}"
                                              if p["n_tasks"] else "") for p in procs]
    text = (f"התהליכים הבאים באתר {s['name'] if s else ''}, לפי החשבון האחרון וסדר לוח הזמנים. כדאי לעבור על המשימות "
            f"שלהם לפני שהעבודה מגיעה אליהם:\n" + "\n".join(lines) + "\n(לוח בקרה מפקח > לוח זמנים מול תשלומים)")
    for contact, mode in recipients_for_event(site_id):
        if contact["site_role"] in SUPERVISOR_ROLES:
            enqueue(site_id, contact, text, mode)
    db().execute("INSERT INTO app_settings(key, value) VALUES (?,?)", (key, today.isoformat()))
    db().commit()
    return True


# The building map: per building and floor, which trade the invoices show done, under way or next, and the
# decisions and for-information items of each trade's topic, to come back as the work reaches the floor.
FLOOR_ORDER = lambda k: (-10 if k == "raft" else -int(k[1:]) if k.startswith("b") else 0 if k == "g"
                         else int(k[1:]) if k.startswith("f") else 99)
FLOOR_LABEL = lambda k: ("רפסודה" if k == "raft" else f"מרתף \u200e-{k[1:]}" if k.startswith("b") else "קרקע" if k == "g"
                         else f"קומה {k[1:]}" if k.startswith("f") else "גג")
# An item of a trade chapter (no building in its name) belongs to the floors of an area by its wording; an item laid
# in the concrete follows the skeleton floor by floor.
ZONE_WORDS = {"basement": ("מרתף", "מרתפים"), "apartments": ("דירות", "דירתי", "בדירות", "פנים"),
              "ground": ("קרקע", "מסחר"), "roof": ("גג", "גגות")}
IN_POUR_WORDS = ("ביציקה", "ביציקות", "לפי קומות")
RAFT_WORDS = ("רצפה", "ריצפה", "רפסודה")
SKELETON_WORDS = ("בטון", "שלד", "קונסטרוקצי", "ביסוס")
MAP_DONE = 95  # percent paid for a cell to count as done


def _floor_zone(key):
    return "basement" if key == "raft" or key.startswith("b") else "ground" if key == "g" else \
        "apartments" if key.startswith("f") else "roof"


def _item_zone(desc):
    d = desc or ""
    if any(w in d for w in IN_POUR_WORDS):
        return "pour"
    return next((z for z, ws in ZONE_WORDS.items() if any(w in d for w in ws)), "")


def _cell_state(pct):
    return "done" if pct >= MAP_DONE else "now" if pct >= PAY_MIN_STEP else ""


def decision_info_tasks(site_id, tasks=None):
    """The site's decisions and for-information items (by status, or a target that says so), merged ones left out."""
    tasks = tasks if tasks is not None else db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    out = []
    for t in tasks:
        tgt = t["target_text"] or ""
        if t["status"] == "החלטה" or (t["status"] not in ("לידיעה", "בוטלה") and "החלטה" in tgt):
            out.append((t, "החלטה"))
        elif t["status"] == "לידיעה" or (t["status"] != "בוטלה" and "לידיעה" in tgt):
            out.append((t, "לידיעה"))
    return out


def building_map(site_id):
    """{"buildings": [{"name", "floors": [{"key", "label", "cells": {chapter: cell}}]}], "columns": [{chapter, label,
    reminders}], "month"} from the latest approved invoice, or None. The skeleton's cell comes from the building's
    own item for that floor; another trade's from its items for the floor's area (basements, apartments, ground,
    roof), the same for every floor of the area, and from items laid in the concrete by the skeleton of that floor.
    Advances are left out. A cell not started is 'next' when its floor's skeleton is done and the trade is under way
    elsewhere."""
    hist = approved_history(site_id)
    if not hist:
        return None
    last = hist["invoices"][-1][0]
    marked = advance_pcts(site_id)
    pct = {}
    for code, it in hist["items"].items():
        a = min(100.0, max(0.0, advance_pct(marked, code, it["desc"])))
        if a >= 100:
            continue
        pct[code] = max(0.0, it["pct"].get(last, 0) - a) * 100 / (100 - a)
    by_ch = {}
    for code in pct:
        by_ch.setdefault(hist["items"][code]["chapter"], []).append(code)
    label = {it["chapter"]: it.get("label", it["chapter"]) for it in hist["items"].values()}
    fk = {c: _floor_key(hist["items"][c]["desc"]) for c in pct}
    amount = lambda c: hist["items"][c]["amount"] or 0

    def by_floor(codes):
        """{floor: weighted percent} of the items that name a floor."""
        acc = {}
        for c in codes:
            if fk[c]:
                a = acc.setdefault(fk[c], [0.0, 0.0])
                a[0] += amount(c) * pct[c]
                a[1] += amount(c)
        return {k: (w / t if t else 0.0) for k, (w, t) in acc.items()}

    buildings, skel_ch = {}, {}
    for ch, codes in by_ch.items():
        b = _building(label[ch]) or _building(ch)
        floors = by_floor(codes)
        if b and len(floors) >= 3:
            buildings.setdefault(b, {}).update(floors)
            skel_ch.setdefault(b, []).append(ch)
    if not buildings:  # one building: the skeleton chapters name no building number (and may be split in two)
        sk = [ch for ch in by_ch if any(w in label[ch] + " " + ch for w in SKELETON_WORDS)]
        floors = by_floor([c for ch in sk for c in by_ch[ch]])
        if len(floors) < 3:
            return None
        buildings[""] = floors
        skel_ch[""] = [ch for ch in sk if any(fk[c] for c in by_ch[ch])]
    skel_all = {ch for v in skel_ch.values() for ch in v}
    trades = {}
    for ch, codes in by_ch.items():
        if ch in skel_all or _building(label[ch]) or _building(ch) or "מסיר" in label[ch]:
            continue  # a building's own chapter is the skeleton; handovers are not a trade on the floors
        per_floor = by_floor(codes)
        if len(per_floor) >= 2:
            trades[ch] = {"floors": per_floor}
            continue
        zones = {}
        for c in codes:
            z = _item_zone(hist["items"][c]["desc"])
            if z:
                zones.setdefault(z, []).append(c)
        if zones:
            trades[ch] = zones
    pvp_order = {}
    try:
        sched = chapter_schedule(site_id, hist)
        pvp_order = {ch: min(st for st, _ in v) for ch, v in sched.items()}
    except ValueError:
        pass
    first_code = {ch: min(cs) for ch, cs in by_ch.items()}
    cols = sorted(trades, key=lambda ch: (pvp_order.get(ch, dt.date.max), first_code[ch]))

    def trade_pct(ch, key, skel):
        """The trade's percent on the floor; None when no item of it is for the floor. An item that names the
        floor counts as paid. Otherwise by area: work of the area's items counts only on a floor whose skeleton is
        done; an item laid in the concrete counts on its own only while the floor's concrete is being cast."""
        if "floors" in trades[ch]:
            return trades[ch]["floors"].get(key)
        zone_items, pour = trades[ch].get(_floor_zone(key), []), trades[ch].get("pour", [])
        if key == "raft":  # the raft is the floor of the lowest basement: only work on a floor slab is there
            zone_items = [c for c in zone_items if any(w in hist["items"][c]["desc"] for w in RAFT_WORDS)]
            if not zone_items:
                return None
        if not zone_items:
            return None if not pour else (skel if skel < MAP_DONE else 0)
        if skel < MAP_DONE:
            return 0
        parts = [(amount(c), pct[c]) for c in zone_items] + [(amount(c), 100) for c in pour]
        tot = sum(w for w, _ in parts)
        return sum(w * p for w, p in parts) / tot if tot else 0

    out = []
    for b in sorted(buildings):
        floors = []
        for key in sorted(buildings[b], key=FLOOR_ORDER, reverse=True):
            skel = buildings[b][key]
            cells = {"__skel": {"pct": round(skel), "state": _cell_state(skel), "chapter": skel_ch[b][0],
                                "chapters": skel_ch[b]}}
            for ch in cols:
                p = trade_pct(ch, key, skel)
                if p is not None:
                    cells[ch] = {"pct": round(p), "state": _cell_state(p), "chapter": ch}
            floors.append({"key": key, "label": FLOOR_LABEL(key), "cells": cells, "skel": skel})
        out.append({"name": b, "floors": floors, "chapter": skel_ch[b][0]})
    for ch in cols:
        busy = any(f["cells"].get(ch, {}).get("state") == "now" for bb in out for f in bb["floors"])
        for bb in out:
            for f in bb["floors"]:
                c = f["cells"].get(ch)
                if c and not c["state"] and busy and f["skel"] >= MAP_DONE:
                    c["state"] = "next"
    # decisions and for-information items of each chapter's topic
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    topic_of = site_topics(site_id, db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall())
    tcodes = topic_items(topic_of, tasks, hist)
    items_of = {ch: set(cs) for ch, cs in by_ch.items()}
    rem = {}
    for t, kind in decision_info_tasks(site_id, tasks):
        tp = topic_of.get(t["id"])
        for ch, cs in items_of.items():
            if tp in tcodes and cs & set(tcodes[tp]):
                rem.setdefault(ch, []).append({"t": t, "kind": kind, "topic": tp})
    for ch in rem:
        rem[ch].sort(key=lambda r: (r["kind"] != "החלטה", -r["t"]["id"]))
    for bb in out:
        for f in bb["floors"]:
            for c in f["cells"].values():
                rs = [r for ch in c.get("chapters", [c["chapter"]]) for r in rem.get(ch, [])]
                c["pin"] = ("d" if any(r["kind"] == "החלטה" for r in rs) else "i") if rs and c["state"] in ("now", "next") else ""
    columns = [{"chapter": ch, "label": label[ch]} for ch in cols]
    return {"buildings": out, "columns": columns, "reminders": rem, "month": hist["invoices"][-1][1],
            "label": label, "items": {ch: [(hist["items"][c]["desc"], round(pct[c]), _item_zone(hist["items"][c]["desc"]))
                                          for c in sorted(cs)] for ch, cs in by_ch.items()}}


def _curve_svg(pvp, w=1000, h=280, pad=36):
    """Points of the two lines, right to left in time (Hebrew reads right to left)."""
    n = len(pvp["months"])
    top = max(max(pvp["plan"]), max(v for v in pvp["paid"] if v is not None)) or 1
    x = lambda i: w - pad - (w - 2 * pad) * i / max(1, n - 1)
    y = lambda v: h - pad - (h - 2 * pad) * v / top
    pts = lambda vals: " ".join(f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(vals) if v is not None)
    years = [(x(i), m[:4]) for i, m in enumerate(pvp["months"]) if m.endswith("-01")]
    return {"w": w, "h": h, "pad": pad, "plan": pts(pvp["plan"]), "paid": pts(pvp["paid"]), "years": years,
            "now_x": x(pvp["now"]), "top": top, "top_y": y(top)}


@app.route("/sites/<int:site_id>/plan-vs-paid")
def plan_vs_paid_page(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    pvp = plan_vs_paid(site_id)
    procs = next_processes(site_id, pvp) if pvp else []
    curve = _curve_svg(pvp) if pvp else None
    return page("לוח זמנים מול תשלומים", """
<style>
.pvp{max-width:none}
.pvp .kp{display:grid;grid-template-columns:repeat(auto-fit,minmax(10.625rem,1fr));gap:10px;margin:0 0 12px}
.pvp .kp div{background:#fff;border:1px solid var(--line);border-radius:12px;padding:8px 12px}.pvp .kp b{font-size:1.625rem;display:block;line-height:1.2}.pvp .kp small{color:var(--gray)}
.pvp .two{display:grid;grid-template-columns:minmax(0,1fr);gap:16px}
@media (min-width:1000px){.pvp .two{grid-template-columns:minmax(0,1.4fr) minmax(0,1fr)}}
.pvp .box{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px}
.pvp svg{width:100%;height:auto;display:block}
.pvp .legend{display:flex;gap:16px;flex-wrap:wrap;font-size:0.8125rem;color:var(--gray);margin:6px 0}.pvp .legend span::before{content:"";display:inline-block;width:16px;height:4px;margin-inline-end:6px;vertical-align:middle;background:#9AA8BA}.pvp .legend .p::before{background:#1D4E89}.pvp .legend .t::before{background:#C62828;width:2px;height:12px}
.pvp .nx{border-top:1px solid #EEF0F3;padding:10px 0}.pvp .nx:first-of-type{border-top:0}.pvp .nx b{display:block}
.pvp .rem{background:#E8F0FA;border-radius:10px;padding:8px 10px;margin-top:6px;font-size:0.875rem}
.pvp .rem ul{margin:4px 0 0;padding-inline-start:18px}
.pvp .row{display:grid;grid-template-columns:minmax(0,14.375rem) minmax(0,1fr) 7.5rem;gap:4px 14px;align-items:center;padding:8px 0;border-top:1px solid #EEF0F3}
.pvp .bars{display:flex;flex-direction:column;gap:3px}.pvp .bar{height:9px;background:#E8ECF1;border-radius:5px;overflow:hidden}.pvp .bar i{display:block;height:100%}
.pvp .bar.pl i{background:#9AA8BA}.pvp .bar.pd i{background:#1D4E89}
.pvp .c2{display:inline-block;padding:1px 9px;border-radius:999px;font-size:0.8125rem;white-space:nowrap;background:#F1F2F4;color:#4A5568}.pvp .c2.ok{background:#E7F4EC;color:#1E7A46}.pvp .c2.hot{background:#FEF0E6;color:#B54708}
@media (max-width:700px){.pvp .row{grid-template-columns:minmax(0,1fr) 6.875rem}.pvp .bars{grid-column:1/-1}}
</style>
<div class="pvp">
<p class="note" style="margin:0 0 10px">{{ s['name'] }} · <a href="{{ url_for('supervisor_board', site_id=s['id']) }}">ללוח בקרה מפקח</a> · <a href="{{ url_for('building_map_page', site_id=s['id']) }}">מפת בניינים</a> · <a href="{{ url_for('site_payments', site_id=s['id']) }}">חשבונות ולוח זמנים</a></p>
{% if not pvp %}<p class="note">צריך חשבון מאושר ולוח זמנים כדי להשוות. <a href="{{ url_for('site_payments', site_id=s['id']) }}">להעלאה ואישור</a></p>
{% else %}
<div class="kp"><div><b>{{ '{:,.0f}'.format(pvp.plan_now) }}</b><small>מתוכנן לפי הלוח עד {{ pvp.month[5:] }}/{{ pvp.month[:4] }} ₪</small></div>
<div><b>{{ '{:,.0f}'.format(pvp.paid_now) }}</b><small>שולם בפועל ₪</small></div>
{% if pvp.ahead is not none %}<div><b style="color:{{ '#1E7A46' if pvp.ahead >= 0 else '#B54708' }}">{% if pvp.ahead > 0 %}{{ pvp.ahead }} חודשים{% elif pvp.ahead < 0 %}{{ -pvp.ahead }} חודשים{% else %}בזמן{% endif %}</b><small>{% if pvp.ahead > 0 %}הפרויקט מקדים את הלוח: מה ששולם היה אמור להגיע רק ב-{{ pvp.reach_month[5:] }}/{{ pvp.reach_month[:4] }}{% elif pvp.ahead < 0 %}הפרויקט מאחר אחרי הלוח: מה ששולם היה אמור להגיע כבר ב-{{ pvp.reach_month[5:] }}/{{ pvp.reach_month[:4] }}{% else %}לפי הלוח{% endif %}</small></div>{% endif %}
<div><b style="color:{{ '#1E7A46' if pvp.paid_now >= pvp.plan_now else '#B54708' }}">{{ '+' if pvp.paid_now >= pvp.plan_now else '−' }}{{ '{:,.0f}'.format((pvp.paid_now - pvp.plan_now)|abs) }}</b><small>{{ 'התשלום מקדים את הלוח' if pvp.paid_now >= pvp.plan_now else 'התשלום מאחר אחרי הלוח' }} ₪</small></div></div>
<div class="two"><div class="box">
<h2 id="curve-h" style="margin:0 0 6px;font-size:1.125rem">מתוכנן מול שולם, חודש אחרי חודש</h2>
<svg viewBox="0 0 {{ curve.w }} {{ curve.h }}" role="img" aria-label="עקומת מתוכנן מול שולם">
<line x1="{{ curve.pad }}" x2="{{ curve.w - curve.pad }}" y1="{{ curve.h - curve.pad }}" y2="{{ curve.h - curve.pad }}" stroke="#E3E6EB"/>
{% for x, yr in curve.years %}<text x="{{ x }}" y="{{ curve.h - 12 }}" font-size="14" fill="#5B6470" text-anchor="middle">{{ yr }}</text>{% endfor %}
<line x1="{{ curve.now_x }}" x2="{{ curve.now_x }}" y1="{{ curve.pad - 10 }}" y2="{{ curve.h - curve.pad }}" stroke="#C62828" stroke-width="2"/>
<polyline fill="none" stroke="#9AA8BA" stroke-width="3" points="{{ curve.plan }}"/>
<polyline fill="none" stroke="#1D4E89" stroke-width="3" points="{{ curve.paid }}"/>
<text x="{{ curve.w - curve.pad }}" y="{{ curve.top_y - 6 }}" font-size="14" fill="#5B6470" direction="rtl" text-anchor="start">{{ '{:,.0f}'.format(curve.top) }} ₪ מתוכנן בסוף הלוח</text></svg>
<div class="legend"><span>מתוכנן לפי הלוח החוזי</span><span class="p">שולם בפועל</span><span class="t">החשבון האחרון</span></div>
<p class="note" style="margin:4px 0 0">רק פרקים שמחוברים ללוח (לפי המקצוע ולפי הבניין), ובלי סעיפי מקדמה (כנגד ערבות, הזמנה, שופ דרואינג) שמשולמים לפני העבודה בשטח. הלוח החוזי לא מתעדכן, ולכן הפער הוא מדד ולא אזעקה. הניבוי נשען על התשלום ועל סדר העבודות.{% if pvp.unlinked %} לא מחוברים ללוח: {{ pvp.unlinked|join(', ') }}.{% endif %}</p>
</div>
<div class="box"><h2 id="next-h" style="margin:0 0 6px;font-size:1.125rem">התהליכים הבאים</h2>
{% for p in procs %}<div class="nx"><b>{{ p.title }}</b><span class="note">{{ p.why }}</span>
<div class="rem">{% if p.n_tasks %}{{ p.n_tasks ~ ' משימות פתוחות' if p.n_tasks > 1 else 'משימה פתוחה אחת' }} בנושא {{ p.topics|join(', ') }}:<ul>{% for t in p.tasks %}<li>{{ t['text'] }}{% if t['status'] in ('לידיעה', 'למעקב') %} <span class="c2">{{ t['status'] }}</span>{% endif %}</li>{% endfor %}</ul>{% elif p.topics %}אין משימות פתוחות בנושא {{ p.topics|join(', ') }}.{% else %}לא נמצא נושא בפרוטוקולים שמקושר לפרק הזה.{% endif %}</div></div>
{% else %}<p class="note">אין תהליך שמתקרב לפי החשבון האחרון.</p>{% endfor %}
<p class="note" style="margin:8px 0 0">ב-10 בכל חודש, אחרי שהחשבון של החודש הקודם הועלה, הרשימה הזאת נשלחת כתזכורת למפקח.</p></div></div>
<h2 id="rows-h">לפי פרק <span class="note" style="font-weight:400">בסדר הלוח</span></h2>
<div class="box">{% for r in pvp.rows %}<div class="row"><div><b>{{ r.label or 'ללא פרק' }}</b><small class="note" style="display:block">{{ r.acts }} פעילויות בלוח{% if r.advances %} · בלי מקדמות: {{ r.advances|join(', ') }}{% endif %}</small></div>
<div class="bars"><span class="bar pl" title="מתוכנן"><i style="width:{{ r.plan }}%"></i></span><span class="bar pd" title="שולם"><i style="width:{{ r.paid }}%"></i></span><small class="note">מתוכנן {{ r.plan }}% · שולם {{ r.paid }}%</small></div>
<div>{% if r.ahead and r.ahead > 0 %}<span class="c2 ok">מקדים {{ r.ahead }} חודשים</span>{% elif r.ahead and r.ahead < 0 %}<span class="c2 hot">מאחר {{ -r.ahead }} חודשים</span>{% elif r.paid - r.plan >= 5 %}<span class="c2 ok">מקדים {{ r.paid - r.plan }}%</span>{% elif r.plan - r.paid >= 5 %}<span class="c2 hot">מאחר {{ r.plan - r.paid }}%</span>{% else %}<span class="c2">לפי הלוח</span>{% endif %}</div></div>{% endfor %}</div>
{% endif %}
</div>""", s=s, pvp=pvp, procs=procs, curve=curve)


MAP_STATE_LABEL = {"done": "שולם במלואו", "now": "בביצוע לפי החשבון", "next": "הבא בתור", "": "טרם"}
TOWER_LABEL = {"done": "הושלם", "now": "בעבודה", "next": "הבא בתור", "stall": "עומד", "": "טרם"}


def _short_trade(label):
    return re.sub(r"^עבודות\s+", "", label or "").strip() or "ללא פרק"


@app.route("/sites/<int:site_id>/building-map", methods=["GET", "POST"])
def building_map_page(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    bm = building_map(site_id)
    b_sel, f_sel, ch_sel = (request.values.get("b", ""), request.values.get("f", ""), request.values.get("ch", ""))
    if bm and not (b_sel and f_sel and ch_sel):  # start on the first cell under way with something to come back
        first = next(((b["name"], f["key"], k) for b in bm["buildings"] for f in reversed(b["floors"])
                      for k, c in f["cells"].items() if c["pin"] and c["state"] == "now"), None)
        if first:
            b_sel, f_sel, ch_sel = first
    sel = None
    if bm:
        bb = next((b for b in bm["buildings"] if b["name"] == b_sel), None)
        ff = next((f for f in bb["floors"] if f["key"] == f_sel), None) if bb else None
        cell = ff["cells"].get(ch_sel) if ff else None
        if cell:
            ch = cell["chapter"]
            zone = _floor_zone(ff["key"])
            chs = cell.get("chapters", [ch])
            listed = [x for c in chs for x in bm["items"].get(c, [])]
            per_floor = [(d, p) for d, p, _z in listed if _floor_key(d) == ff["key"]]
            items = per_floor if (ch_sel == "__skel" or per_floor) else [(d, p) for d, p, z in listed if z in (zone, "pour")]
            sel = {"b": bb["name"], "floor": ff["label"], "key": ff["key"], "ch": ch_sel, "chapter": ch,
                   "trade": "שלד" if ch_sel == "__skel" else _short_trade(bm["label"].get(ch, ch)),
                   "cell": cell, "items": items, "area": not per_floor and ch_sel != "__skel",
                   "rem": [r for c in chs for r in bm["reminders"].get(c, [])]}
    if request.method == "POST" and request.form.get("action") == "send" and sel and sel["rem"]:
        lines = [f"- {r['kind']}: {r['t']['text']}" for r in sel["rem"][:10]]
        text = (f"תזכורת באתר {s['name']}: {sel['trade']} בבניין {sel['b']}, {sel['floor']} "
                f"({MAP_STATE_LABEL[sel['cell']['state']]}). החלטות ונושאים לידיעה מהפרוטוקולים:\n" + "\n".join(lines))
        n = 0
        for contact, mode in recipients_for_event(site_id):
            if contact["site_role"] in SUPERVISOR_ROLES:
                enqueue(site_id, contact, text, mode)
                n += 1
        audit(site_id, "תזכורת ממפת הבניינים", f"{sel['trade']} {sel['b']} {sel['floor']}")
        db().commit()
        flash(f"התזכורת נשלחה ל-{n} {'נמענים' if n != 1 else 'נמען'}." if n else "אין מפקח באתר לשלוח אליו.")
        return redirect(url_for("building_map_page", site_id=site_id, b=sel["b"], f=sel["key"], ch=sel["ch"]) + "#cell-h")
    cols = [{"key": "__skel", "label": "שלד"}] + [{"key": c["chapter"], "label": _short_trade(c["label"])}
                                                  for c in (bm["columns"] if bm else [])]
    view = "table" if request.values.get("view") == "table" else "led"
    towers = {}  # per building: one small tower per trade, its floors top down, ground line before the basements
    for b in (bm["buildings"] if bm else []):
        row = []
        for c in cols:
            cells = [(f, f["cells"].get(c["key"])) for f in b["floors"]]
            have = [x for _f, x in cells if x]
            if not have:
                continue
            states = {x["state"] for x in have}
            state = ("done" if states == {"done"} else "now" if "now" in states else "next" if "next" in states
                     else "stall" if any(x["pct"] for x in have) else "")
            row.append({"key": c["key"], "label": c["label"], "state": state,
                        "pct": round(sum(x["pct"] for x in have) / len(have)),
                        "cells": [(f, x, f["key"] == next((g["key"] for g in b["floors"] if _floor_zone(g["key"]) == "basement"), None))
                                  for f, x in cells]})
        towers[b["name"]] = row
    return page("מפת בניינים", """
<style>
.bm{max-width:none}
.bm .legend{display:flex;gap:14px;flex-wrap:wrap;font-size:0.8125rem;color:var(--gray);margin:0 0 10px;align-items:center}
.bm .lg{display:inline-block;width:18px;height:12px;border-radius:3px;vertical-align:middle;margin-inline-end:5px;box-sizing:border-box}
.bm .blds{display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start}
.bm .bld{flex:1 1 560px;min-width:0;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;overflow-x:auto;max-width:100%}
.bm .bld h2{margin:0 0 8px;font-size:1.125rem;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}.bm .bld h2 small{font-weight:400;color:var(--gray);font-size:0.8125rem}
.bm table.grid{border-collapse:separate;border-spacing:4px;margin:0;width:100%}
.bm table.grid th{font-size:0.8125rem;font-weight:600;color:#4A5568;padding:0;text-align:center;min-width:50px;line-height:1.2;overflow-wrap:anywhere;vertical-align:bottom}
.bm table.grid th.fl{text-align:start;white-space:nowrap;font-size:0.8125rem;color:#16202B;font-weight:400;padding-inline-end:6px;width:1%;max-width:none;vertical-align:middle}
.bm table.grid td{padding:0}
.bm a.c{position:relative;display:block;min-width:50px;height:32px;border-radius:5px;box-sizing:border-box;text-decoration:none;font-size:0.8125rem;line-height:32px;text-align:center}
.bm .c-done{background:#334155;color:#fff}.bm .c-now{background:#8FA3BF;color:#fff}.bm .c-next{background:#fff;border:2px dashed #334155;color:#334155}.bm .c-{background:#ECECEA;color:#6B7280}
.bm .c-na{display:block;min-width:50px;height:32px;border-radius:5px;background:repeating-linear-gradient(45deg,#F5F5F3,#F5F5F3 4px,#fff 4px,#fff 8px)}
.bm a.c.sel{outline:3px solid #1D4ED8;outline-offset:1px}
.bm .pin{position:absolute;top:-5px;inset-inline-end:-5px;width:13px;height:13px;transform:rotate(45deg);border:2px solid #fff;box-sizing:border-box}
.bm .pin.d{background:#1D4ED8}.bm .pin.i{background:#C2410C}
.bm .panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:14px 16px;margin-top:14px}
.bm .k{display:inline-block;font-size:0.8125rem;font-weight:700;color:#fff;border-radius:6px;padding:2px 8px;margin-inline-end:6px}.bm .k.d{background:#1D4ED8}.bm .k.i{background:#C2410C}
.bm .rem{padding:8px 0;border-top:1px solid #EEF0F3}.bm .rem:first-child{border-top:0}
.bm .led{display:flex;flex-direction:column;gap:14px}
.bm .ledb{background:#0B1424;border-radius:14px;padding:14px 16px;color:#E2E8F0;overflow-x:auto}
.bm .ledb h2{margin:0 0 10px;font-size:1.25rem;color:#F8FAFC}
.bm .twrow{display:flex;gap:8px;align-items:stretch;min-width:max-content}
.bm .fln{display:flex;flex-direction:column;gap:4px;padding:8px 0;flex:none}
.bm .fn{height:1.5rem;line-height:1.5rem;font-size:0.8125rem;color:#A5B4C8;white-space:nowrap}
.bm .tw{flex:1 1 0;min-width:4.75rem;max-width:7.5rem;display:flex;flex-direction:column;gap:4px;padding:8px;border-radius:10px;background:#111B2C}
.bm .tw.t-now{background:#0F2A30;box-shadow:inset 0 0 0 2px #2DD4BF}
.bm .th{height:2.5rem;display:flex;flex-direction:column;line-height:1.15}.bm .th b{font-size:1.125rem;color:#F8FAFC}.bm .th small{font-size:0.75rem;color:#A5B4C8}
.bm .tw.t-now .th b{color:#5EEAD4}
.bm .tn{min-height:2.25rem;font-size:0.8125rem;font-weight:700;text-align:center;color:#E2E8F0;line-height:1.15;padding-top:4px}
.bm .gl{height:3px;background:#8A6A43;margin:3px -8px}
.bm a.w,.bm .w{position:relative;display:block;height:1.5rem;border-radius:4px;box-sizing:border-box;text-decoration:none;font-size:0.75rem;font-weight:700;line-height:1.5rem;text-align:center;color:#FFF8E1;text-shadow:0 0 3px #000}
.bm .w-done{background:#2DD4BF;box-shadow:0 0 10px 1px rgba(45,212,191,.5)}
.bm .w-now{background:linear-gradient(to left,#FBBF24 var(--p),#3A2F12 var(--p));border:1px solid #FBBF24;box-shadow:0 0 10px 1px rgba(251,191,36,.4)}
.bm .w-next{background:#0E1A33;border:2px solid #60A5FA;animation:ledpulse 1.6s ease-in-out infinite}
.bm .w-{background:#1E293B;border:1px solid #2A3A55}
.bm .w-na{border:1px dashed #2A3446}
.bm a.w.sel{outline:2px solid #fff;outline-offset:2px}
.bm .led-pin{position:absolute;top:50%;inset-inline-start:4px;width:8px;height:8px;margin-top:-4px;border-radius:50%}
.bm .led-pin.d{background:#60A5FA;box-shadow:0 0 6px #60A5FA}.bm .led-pin.i{background:#FB923C;box-shadow:0 0 6px #FB923C}
@keyframes ledpulse{0%,100%{box-shadow:0 0 2px rgba(96,165,250,.3)}50%{box-shadow:0 0 12px 3px rgba(96,165,250,.8)}}
@media (prefers-reduced-motion:reduce){.bm .w-next{animation:none;box-shadow:0 0 8px 1px rgba(96,165,250,.6)}}
</style>
<div class="bm">
<p class="note" style="margin:0 0 10px">{{ s['name'] }} · <a href="{{ url_for('supervisor_board', site_id=s['id']) }}">ללוח בקרה מפקח</a> · <a href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}">לוח זמנים מול תשלומים</a> · <a href="{{ url_for('site_payments', site_id=s['id']) }}">חשבונות ולוח זמנים</a></p>
{% if not bm %}<p class="note">צריך חשבון מאושר שמפרט את השלד לפי בניין וקומה. <a href="{{ url_for('site_payments', site_id=s['id']) }}">להעלאה ואישור</a></p>
{% else %}
<p class="note" style="margin:0 0 8px">לפי חשבון {{ bm.month[5:] }}/{{ bm.month[:4] }}, בלי מקדמות. לחיצה על משבצת מציגה את הסעיפים שלה ואת ההחלטות והנושאים לידיעה שיחזרו כשהעבודה תגיע אליה.</p>
<p class="note" style="margin:0 0 8px">{% if view == 'led' %}<a href="{{ url_for('building_map_page', site_id=s['id'], view='table') }}">לתצוגת טבלה</a>{% else %}<a href="{{ url_for('building_map_page', site_id=s['id']) }}">לתצוגת מגדלים מוארים</a>{% endif %}</p>
{% if view == 'led' %}<div class="legend"><span><i class="lg" style="background:#2DD4BF;box-shadow:0 0 6px rgba(45,212,191,.7)"></i>שולם במלואו</span><span><i class="lg" style="background:linear-gradient(to left,#FBBF24 50%,#3A2F12 50%);border:1px solid #FBBF24"></i>בביצוע (מתמלא לפי האחוז)</span><span><i class="lg" style="background:#0E1A33;border:2px solid #60A5FA"></i>הבא בתור</span><span><i class="lg" style="background:#1E293B"></i>טרם</span><span><i class="lg" style="border:1px dashed #94A3B8"></i>אין סעיף לקומה</span><span><i class="lg" style="background:#60A5FA;width:10px;height:10px;border-radius:50%"></i>יש החלטה שתחזור</span><span><i class="lg" style="background:#FB923C;width:10px;height:10px;border-radius:50%"></i>יש נושא לידיעה</span><span><i class="lg" style="border:2px solid #2DD4BF"></i>מקצוע שעובד עכשיו</span></div>
{% else %}<div class="legend"><span><i class="lg c-done"></i>שולם במלואו</span><span><i class="lg c-now"></i>בביצוע לפי החשבון</span><span><i class="lg c-next" style="border:2px dashed #334155"></i>הבא בתור</span><span><i class="lg c-"></i>טרם</span><span><i class="lg" style="background:repeating-linear-gradient(45deg,#ECECEA,#ECECEA 3px,#fff 3px,#fff 6px);border:1px solid #E3E3E0"></i>אין סעיף לקומה</span>
<span><i class="lg" style="background:#1D4ED8;width:11px;height:11px;transform:rotate(45deg)"></i>יש החלטה שתחזור</span><span><i class="lg" style="background:#C2410C;width:11px;height:11px;transform:rotate(45deg)"></i>יש נושא לידיעה</span></div>{% endif %}
{% if view == 'led' %}<div class="led">{% for b in bm.buildings %}<section class="ledb" aria-label="בניין {{ b.name }}"><h2>{% if b.name %}{{ bm.label.get(b.chapter, b.chapter)|replace('עבודות בטון ', '') }}{% else %}הבניין{% endif %}</h2>
<div class="twrow"><div class="fln" aria-hidden="true"><div class="th"></div>{% for f in b.floors %}{% if _floor_zone(f.key) == 'basement' and (loop.first or _floor_zone(loop.previtem.key) != 'basement') %}<div class="gl"></div>{% endif %}<div class="fn">{{ f.label }}</div>{% endfor %}<div class="tn"></div></div>
{% for t in towers[b.name] %}<div class="tw t-{{ t.state }}"><div class="th"><b>{{ t.pct }}%</b><small>{{ tower_label[t.state] }}</small></div>
{% for f, x, gl in t.cells %}{% if gl %}<div class="gl"></div>{% endif %}{% if x %}<a class="w w-{{ x.state }}{{ ' sel' if sel and sel.b == b.name and sel.key == f.key and sel.ch == t.key else '' }}"{% if x.state == 'now' %} style="--p:{{ x.pct }}%"{% endif %} href="{{ url_for('building_map_page', site_id=s['id'], b=b.name, f=f.key, ch=t.key) }}#cell-h" title="{{ t.label }} · {{ f.label }} · {{ state_label[x.state] }} {{ x.pct }}%" aria-label="{{ t.label }}, {{ f.label }}: {{ state_label[x.state] }}">{{ x.pct ~ '%' if x.state == 'now' else '' }}{% if x.pin %}<span class="led-pin {{ x.pin }}" aria-hidden="true"></span>{% endif %}</a>{% else %}<span class="w w-na" aria-hidden="true"></span>{% endif %}{% endfor %}
<div class="tn">{{ t.label }}</div></div>{% endfor %}</div></section>{% endfor %}</div>
{% else %}<div class="blds">{% for b in bm.buildings %}<section class="bld" aria-label="בניין {{ b.name }}"><h2>{% if b.name %}{{ bm.label.get(b.chapter, b.chapter)|replace('עבודות בטון ', '') }}{% else %}הבניין{% endif %}</h2>
<table class="grid"><tr><th class="fl"></th>{% for c in cols %}<th scope="col">{{ c.label }}</th>{% endfor %}</tr>
{% for f in b.floors %}<tr><th class="fl" scope="row">{{ f.label }}</th>{% for c in cols %}{% set x = f.cells.get(c.key) %}<td>{% if x %}<a class="c c-{{ x.state }}{{ ' sel' if sel and sel.b == b.name and sel.key == f.key and sel.ch == c.key else '' }}" href="{{ url_for('building_map_page', site_id=s['id'], b=b.name, f=f.key, ch=c.key, view='table') }}#cell-h" title="{{ c.label }} · {{ f.label }} · {{ state_label[x.state] }} {{ x.pct }}%" aria-label="{{ c.label }}, {{ f.label }}: {{ state_label[x.state] }}">{{ x.pct ~ '%' if x.state in ('now',) else '' }}{% if x.pin %}<span class="pin {{ x.pin }}" aria-hidden="true"></span>{% endif %}</a>{% else %}<span class="c-na" aria-hidden="true"></span>{% endif %}</td>{% endfor %}</tr>{% endfor %}
</table></section>{% endfor %}</div>{% endif %}
<section class="panel" aria-labelledby="cell-h"><h2 id="cell-h" style="margin:0 0 6px;font-size:1.125rem">{% if sel %}{{ sel.b }} · {{ sel.floor }} · {{ sel.trade }} <span class="note" style="font-weight:400">{{ state_label[sel.cell.state] }}{% if sel.cell.pct %} · {{ sel.cell.pct }}%{% endif %}</span>{% else %}בחרו משבצת{% endif %}</h2>
{% if sel %}
{% if sel['items'] %}<p class="note" style="margin:0 0 8px">סעיפי החשבון: {% for d, p in sel['items'] %}{{ d }} {{ p }}%{{ ' · ' if not loop.last }}{% endfor %}{% if sel.area %} (לכל האזור, לא רק לקומה הזאת){% endif %}</p>{% endif %}
{% if sel.rem %}{% for r in sel.rem[:12] %}<div class="rem"><span class="k {{ 'd' if r.kind == 'החלטה' else 'i' }}">{{ r.kind }}</span>{{ r.t['text'] }} <span class="note">· נושא {{ r.topic }}</span></div>{% endfor %}
{% if sel.rem|length > 12 %}<p class="note">ועוד {{ sel.rem|length - 12 }}.</p>{% endif %}
<form method="post" style="margin-top:10px"><input type="hidden" name="b" value="{{ sel.b }}"><input type="hidden" name="f" value="{{ sel.key }}"><input type="hidden" name="ch" value="{{ sel.ch }}"><button name="action" value="send">שלח תזכורת עכשיו למפקח</button></form>
{% else %}<p class="note">אין החלטות או נושאים לידיעה בנושא שמקושר לפרק הזה.</p>{% endif %}
{% else %}<p class="note">משבצת עם יהלום היא מקצוע שהעבודה בו מגיעה לקומה, ויש לו החלטות או נושאים לידיעה מהפרוטוקולים.</p>{% endif %}
</section>
<p class="note">כל משבצת לפי סעיפי החשבון שנוקבים בקומה (קומה 2, ק"ב, מרתף -1, ק"ק). מקצוע שהחשבון מפרט רק לפי אזור (מרתפים, דירות, קרקע, גגות) מקבל אותו אחוז בכל קומות האזור, ורק בקומה שהשלד שלה הושלם; הכנות ביציקה שלא נוקבות בקומה הולכות עם השלד שלה. באתר עם בניין אחד, השלד הוא כל פרקי השלד והבטון יחד. הנושאים מקושרים לפרקים לפי השם, כמו בלוח הבקרה.</p>
{% endif %}
</div>""", s=s, bm=bm, cols=cols, sel=sel, state_label=MAP_STATE_LABEL,
                view=view, towers=towers, tower_label=TOWER_LABEL, _floor_zone=_floor_zone)


# ---------- the supervisor's week and the next meeting (option א of the site structure by role) ----------

AGENDA_GROUPS = ((0, "באיחור או מיידי", "hot"), (1, "חזרו לטיפול", "warm"), (2, "לא טופלו", "warm"),
                 (3, "יעד בשבועיים הקרובים", "cool"), (4, "שאר הפתוחות", ""))


def meeting_agenda(site_id, today=None):
    """Every open task of the site that the next meeting should raise, by topic: first what is late or immediate,
    then what came back from 'לטיפול בהמשך', what no protocol mentioned lately, what is due within two weeks, and
    the rest. Topics with the most pressing items come first. Tasks set aside for later and not yet due stay out."""
    today = today or dt.date.today().isoformat()
    stages = reached_stages(site_id)
    rows = [t for t in db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
            if t["status"] not in CLOSED_STATUSES + INFO_STATUSES]
    rows = [t for t in rows if t["status"] != DEFERRED_STATUS or deferred_due(t, today, stages)]
    sched = task_schedules(site_id, today)
    untreated = untreated_since(site_id, rows)
    who = ball_holders(site_id, rows)
    topics = {}
    for t in rows:
        z = sched.get(t["id"], {})
        days = z.get("days")
        chips = []
        if t["status"] == DEFERRED_STATUS:
            rank = 1
            chips.append(("חזרה לטיפול", "warm"))
        elif priority_of(t, today) <= 1:
            rank = 0
            chips.append((z.get("state") or "באיחור", "hot"))
        elif t["id"] in untreated:
            rank = 2
        elif days is not None and days <= 14:
            rank = 3
            chips.append((z.get("state") if days <= 7 else f"יעד {z.get('current')}", "cool"))
        else:
            rank = 4
        if t["id"] in untreated:
            chips.append((f"לא הוזכרה ב-{untreated[t['id']]} פרוטוקולים", "warm"))
        if z.get("moves", 0) >= 2:
            chips.append((f"נדחתה {z['moves']} פעמים", "warm"))
        h = who.get(t["id"], {})
        topic = clean_topic(t["topic"]) or "בלי נושא"
        topics.setdefault(topic, []).append({
            "t": t, "rank": rank, "days": days if days is not None else 9999, "chips": chips,
            "who": h.get("key") if h.get("key") != BALL_NOONE else "", "name": h.get("name") or "",
            "target": z.get("current") or (t["target_text"] or "")})
    out = []
    for name, items in topics.items():
        items.sort(key=lambda r: (r["rank"], r["days"], r["t"]["public_no"] or ""))
        out.append({"name": name, "items": items, "best": items[0]["rank"],
                    "hot": sum(1 for r in items if r["rank"] == 0)})
    out.sort(key=lambda x: (x["best"], -x["hot"], -len(x["items"]), x["name"]))
    counts = {k: sum(1 for x in out for r in x["items"] if r["rank"] == k) for k, _, _ in AGENDA_GROUPS}
    return out, counts


def week_targets(site_id, today=None):
    """Open tasks whose target falls in the next 7 days (today included), soonest first, with who must act."""
    today = today or dt.date.today().isoformat()
    sched = task_schedules(site_id, today)
    rows = [t for t in db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
            if t["status"] not in CLOSED_STATUSES + INFO_STATUSES and t["status"] != DEFERRED_STATUS
            and sched.get(t["id"], {}).get("days") is not None and 0 <= sched[t["id"]]["days"] <= 7]
    who = ball_holders(site_id, rows)
    rows.sort(key=lambda t: (sched[t["id"]]["days"], t["public_no"] or ""))
    return [{"t": t, "when": sched[t["id"]]["current"], "state": sched[t["id"]]["state"],
             "who": who.get(t["id"], {}).get("key") if who.get(t["id"], {}).get("key") != BALL_NOONE else "",
             "topic": clean_topic(t["topic"]) or ""} for t in rows]


@app.route("/sites/<int:site_id>/next-meeting")
def next_meeting_view(site_id):
    """הכנה לישיבה הבאה: an agenda by topic of what to raise, ready to print."""
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not is_task_manager(current_contact(), site_id):
        abort(403)
    agenda, counts = meeting_agenda(site_id)
    last = db().execute("SELECT MAX(meeting_date) FROM meetings WHERE site_id=? AND status='published'", (site_id,)).fetchone()[0]
    groups = [{"label": lbl, "tone": tone, "n": counts[k]} for k, lbl, tone in AGENDA_GROUPS if k < 4]
    return page("הכנה לישיבה הבאה", """
<p class="note noprint">סדר יום לפי נושא, מהדחוף ביותר: באיחור או מיידי, חזרו לטיפול, לא טופלו, יעד בשבועיים הקרובים, ושאר הפתוחות.{% if last %} הפרוטוקול האחרון שפורסם: {{ last|ddmmyy }}.{% endif %}
<button type="button" class="secondary" onclick="window.print()" style="margin-inline-start:8px">הדפסה</button></p>
<p class="printonly"><b>{{ s['name'] }}</b> · סדר יום לישיבה הבאה · הופק {{ today|ddmmyy }}</p>
<div class="wchips" style="margin:0 0 14px">{% for g in groups %}<span class="wchip {{ g.tone }}">{{ g.label }}: {{ g.n }}</span>{% endfor %}</div>
{% for x in agenda %}<section class="agt"><h2>{{ loop.index }}. {{ x.name }} <small class="note">{{ x['items']|length }} פתוחות{% if x.hot %} · {{ x.hot }} באיחור או מיידי{% endif %}</small></h2>
{% for r in x['items'] %}<div class="agrow{% if r.rank == 0 %} hot{% endif %}"><span class="agno">{{ r.t['public_no']|pubno }}</span><span class="agtext">{{ r.t['text'] }}
{% if r.chips %}<span class="wchips">{% for c in r.chips %}<span class="wchip {{ c[1] }}">{{ c[0] }}</span>{% endfor %}</span>{% endif %}</span>
<span class="agwho">{{ r.who or r.t['assignee_text'] or '—' }}{% if r.name and r.name != r.who %}<small>{{ r.name }}</small>{% endif %}</span><span class="agtgt">{{ r.target or '—' }}</span></div>{% endfor %}
</section>{% else %}<p class="note">אין משימות פתוחות להעלות בישיבה.</p>{% endfor %}
<style>.agt{background:#fff;border:1px solid var(--line);border-radius:12px;padding:6px 14px 10px;margin:0 0 12px;break-inside:avoid-page}
.agt h2{font-size:1.125rem;margin:8px 0 6px}.agrow{display:grid;grid-template-columns:3.5rem minmax(0,1fr) 10.625rem 5.625rem;gap:4px 12px;padding:7px 0;border-top:1px solid #F0F1F3;align-items:start}
.agrow.hot .agtext{font-weight:600}.agno{color:var(--gray);font-size:0.875rem}.agtext{display:flex;flex-direction:column;gap:4px}
.agwho small{display:block;color:var(--gray);font-size:0.8125rem}.agtgt{font-size:0.875rem;color:#36404D}
.printonly{display:none}
@media (max-width:640px){.agrow{grid-template-columns:2.75rem minmax(0,1fr)}.agwho,.agtgt{grid-column:2}}
@media print{header.top,.crumbs,.noprint,nav{display:none!important}.printonly{display:block}main{padding:0;max-width:none}.agt{border:0;padding:0}}
</style>""", s=s, agenda=agenda, groups=groups, last=last, today=dt.date.today().isoformat())


@app.route("/sites/<int:site_id>/supervisor-board")
def supervisor_board(site_id):
    s = db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = current_contact()
    if not is_task_manager(me, site_id):
        abort(403)
    tasks = db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall()
    today = dt.date.today().isoformat()
    open_t = [t for t in tasks if t["status"] not in CLOSED_STATUSES + INFO_STATUSES]
    stages_now = reached_stages(site_id)
    returned_ids = {t["id"] for t in open_t if deferred_due(t, today, stages_now)}
    parked_ids = {t["id"] for t in open_t if t["status"] == DEFERRED_STATUS} - returned_ids
    untreated = {k: v for k, v in untreated_since(site_id, open_t).items() if k not in parked_ids}
    late_ids = {t["id"] for t in open_t if priority_of(t, today) <= 1} - parked_ids
    latest = db().execute("SELECT id, meeting_date FROM meetings WHERE site_id=? AND status='published' "
                          "ORDER BY meeting_date DESC, published_at DESC, id DESC LIMIT 1", (site_id,)).fetchone()
    info_new = 0
    if latest:
        info_new = db().execute(
            "SELECT COUNT(DISTINCT t.id) FROM task_occurrences o JOIN tasks t ON t.id = o.task_id "
            "WHERE o.meeting_id=? AND t.status='לידיעה' AND t.merged_into IS NULL AND NOT EXISTS ("
            "SELECT 1 FROM task_occurrences o2 JOIN meetings m2 ON m2.id = o2.meeting_id "
            "WHERE o2.task_id = t.id AND o2.meeting_id != ? AND m2.status='published')",
            (latest["id"], latest["id"])).fetchone()[0]
    sv = lambda **kw: url_for("site_view", site_id=site_id, **kw) + "#open-h"
    tiles = [
        {"n": len(late_ids), "label": "באיחור", "tone": "hot",
         "sub": f"{round(100 * len(late_ids) / len(open_t))}% מהפתוחות" if open_t else "", "url": sv(f="late")},
        {"n": len(returned_ids), "label": "חוזרים לטיפול", "tone": "warm", "sub": "הגיע התאריך או השלב",
         "url": sv(f="returned")},
        {"n": len(untreated), "label": "לא טופלו", "tone": "hot" if untreated else "",
         "sub": f"לא הוזכרו ב-{untreated_after(site_id)} פרוטוקולים", "url": sv(f="untreated", sort="topic")},
        {"n": info_new, "label": "לידיעה חדש", "tone": "", "sub": "מהפרוטוקול האחרון",
         "url": url_for("recipient_file", site_id=site_id)},
    ]
    seen = task_appearances(site_id)
    holders = ball_holders(site_id, open_t)
    held = ball_days(open_t)
    sched = task_schedules(site_id, today)
    crit = [dict(r, party=c["key"]) for c in ball_critical(site_id, open_t, holders, seen) for r in c["rows"]]
    crit.sort(key=lambda r: (r["since"] or "9999", -r["seen"], -r["merged"], r["t"]["id"]))
    for r in crit:
        r["moves"] = sched.get(r["t"]["id"], {}).get("moves", 0)
        r["days"] = held.get(r["t"]["id"])
    parties = Counter(holders[t["id"]]["key"] for t in open_t)
    party_links = [{"key": k, "n": n, "url": sv(f="all", who=k)}
                   for k, n in sorted(parties.items(), key=lambda x: (x[0] == BALL_NOONE, -x[1], x[0]))]
    topic_of = site_topics(site_id, db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall())
    fc = topic_forecast(site_id, tasks, topic_of)
    for t in fc["now"]:
        t["url"] = sv(f="all", topic=t["name"])
    watch = {"gone": [], "paid_open": []}
    if fc["topic_codes"]:
        pending = {r[0] for r in db().execute(
            "SELECT p.task_id FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id WHERE t.site_id=?",
            (site_id,))}
        watch = pay_watch(tasks, topic_of, {t["id"] for t in open_t} - pending - set(untreated),
                          pending | set(untreated), fc["topic_codes"], fc["state"])
        tiles.append({"n": len(watch["gone"]), "label": "נעלמו לפני תשלום", "tone": "hot" if watch["gone"] else "",
                      "sub": "ירדו מהפרוטוקולים והעבודה עוד משולמת", "url": "#stage-h"})
    awaiting = protocols_waiting(site_id) if can_approve_protocols(me, site_id) else 0
    chapters_wait = bool(pending_chapters(site_id))
    return page("לוח בקרה מפקח", """
<style>
.sb{max-width:none}
.sb h2{font-size:1.125rem;margin:18px 0 8px;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}.sb h2 .note{font-weight:400}
.sb .tiles{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}
.sb .tile{display:flex;flex-direction:column;gap:2px;background:#fff;border:1px solid var(--line);border-radius:12px;padding:10px 12px;color:var(--ink);text-decoration:none;min-height:44px}
.sb .tile b{font-size:1.75rem;line-height:1.1}.sb .tile b.hot{color:#B54708}.sb .tile b.warm{color:#1D4E89}
.sb .tile span{font-weight:600}.sb .tile small{color:var(--gray)}
.sb .panel{background:#fff;border:1px solid var(--line);border-radius:12px;padding:4px 14px}
.sb .crow{display:flex;gap:10px;align-items:flex-start;padding:10px 0;border-top:1px solid #EEF0F3}.sb .crow:first-child{border-top:0}
.sb .crow .ct{flex:1;min-width:0;overflow-wrap:anywhere}.sb .crow .cd{flex:none;font-weight:700;color:#B54708;white-space:nowrap}
.sb .chips2{display:flex;gap:6px;flex-wrap:wrap;margin-top:4px}
.sb .c2{display:inline-block;padding:2px 9px;border-radius:999px;background:#E8F0FA;color:#1D4E89;font-size:0.8125rem;text-decoration:none;white-space:nowrap}
.sb .c2.hot{background:#FEF0E6;color:#B54708}.sb .c2.ok{background:#E7F4EC;color:#1E7A46}.sb .c2.miss{background:#F1F2F4;color:#4A5568}
.sb .score{display:flex;gap:16px;flex-wrap:wrap;margin:4px 0 8px}.sb .score div{background:#fff;border:1px solid var(--line);border-radius:12px;padding:8px 14px}
.sb .score b{font-size:1.5rem;display:block}
@media (min-width:700px){.sb .tiles{grid-template-columns:repeat(4,minmax(0,1fr))}}
</style>
<div class="sb">
<p class="note" style="margin:0 0 10px">{{ s['name'] }} · <a href="{{ url_for('site_view', site_id=s['id']) }}">ללוח הבקרה של האתר</a></p>
{% if awaiting %}<a href="{{ url_for('protocol_desk', site_id=s['id']) }}" style="display:flex;gap:10px;align-items:center;background:#FEF0E6;color:#16202B;border-radius:12px;padding:12px 14px;text-decoration:none;font-weight:600;margin-bottom:10px">{{ 'פרוטוקול חדש ממתין לאישורך' if awaiting == 1 else awaiting ~ ' פרוטוקולים ממתינים לאישורך' }}<span style="margin-inline-start:auto;background:#B54708;color:#fff;border-radius:8px;padding:6px 12px">לאישור</span></a>{% endif %}
{% if chapters_wait %}<a href="{{ url_for('site_payments', site_id=s['id']) }}#approve-h" style="display:flex;gap:10px;align-items:center;background:#FEF0E6;color:#16202B;border-radius:12px;padding:12px 14px;text-decoration:none;font-weight:600;margin-bottom:10px">יש לאשר את החלוקה של החשבון לפרקים, כדי שישמש בניבוי<span style="margin-inline-start:auto;background:#B54708;color:#fff;border-radius:8px;padding:6px 12px">לאישור</span></a>{% endif %}
{% if due %}<a href="{{ url_for('site_payments', site_id=s['id']) }}" style="display:flex;gap:10px;align-items:center;background:#FEF0E6;color:#16202B;border-radius:12px;padding:12px 14px;text-decoration:none;font-weight:600;margin-bottom:10px">יש להעלות את החשבון של {{ due[5:] }}/{{ due[:4] }}<span style="margin-inline-start:auto;background:#B54708;color:#fff;border-radius:8px;padding:6px 12px">להעלאה</span></a>
{% else %}<p class="note" style="margin:0 0 8px"><a href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}">לוח זמנים מול תשלומים</a> · <a href="{{ url_for('building_map_page', site_id=s['id']) }}">מפת בניינים</a> · <a href="{{ url_for('site_payments', site_id=s['id']) }}">חשבונות ולוח זמנים</a> · העלאת החשבון החודשי משפרת את הניבוי</p>{% endif %}
<div class="tiles">{% for x in tiles %}<a class="tile" href="{{ x.url }}"><b class="{{ x.tone }}">{{ x.n }}</b><span>{{ x.label }}</span>{% if x.sub %}<small>{{ x.sub }}</small>{% endif %}</a>{% endfor %}</div>

<h2 id="fc-h">נושאים שצפויים להיתקע בישיבה הבאה <span class="note">{% if fc.kind %}פרוטוקולי {{ fc.kind }}{% endif %}</span></h2>
{% if fc.now %}<div class="panel">{% for t in fc.now %}<div class="crow"><div class="ct"><a href="{{ t.url }}"><b>{{ t.name }}</b></a><div class="chips2">{% for r in t.reasons %}<span class="c2 hot">{{ r }}</span>{% endfor %}</div></div><span class="cd" title="ציון">{{ t.score }}</span></div>{% endfor %}</div>
<p class="note">הציון: כל משימה פתוחה שוקלת את מספר הפרוטוקולים שעברה, ועוד 2 אם היעד שלה נדחה בפרוטוקול האחרון ו-1 אם היעד עבר. משימה חדשה עוד לא נחשבת תקועה.{% if fc.topic_codes %} לפי החשבונות ששולמו: עוד 2 לנושא שהסעיף שלו הבא בתור (לפי סדר לוח הזמנים), ו-1 לנושא שהעבודה בו משולמת עכשיו או שהפסיקה להתקדם. התאריכים של לוח הזמנים לא משמשים, רק הסדר.{% endif %}</p>
{% else %}<p class="note">אין מספיק פרוטוקולים או משימות חוזרות כדי לצפות.</p>{% endif %}

<h2 id="crit-h">הכי קריטי <span class="note">הישן ביותר קודם: הופיעו ב-{{ crit_seen }} פרוטוקולים או יותר, או שאוחדו אליהן {{ crit_merges }} משימות</span></h2>
{% if crit %}<div class="panel">{% for r in crit[:crit_shown] %}<div class="crow"><div class="ct">{{ r.t['text'] }}<div class="chips2"><span class="c2">{{ r.party }}</span>{% if r.t['topic'] %}<span class="c2 miss">{{ r.t['topic']|ctopic }}</span>{% endif %}{% if r.seen %}<span class="c2 hot">{{ r.seen }} פרוטוקולים</span>{% endif %}{% if r.moves >= 2 %}<span class="c2 hot">היעד נדחה {{ r.moves }} פעמים</span>{% endif %}{% if r.merged %}<span class="c2">{{ r.merged }} איחודים</span>{% endif %}</div></div>{% if r.since_txt %}<span class="cd">מ-{{ r.since_txt }}</span>{% endif %}</div>{% endfor %}</div>
{% if crit|length > crit_shown %}<p><a href="{{ url_for('site_view', site_id=s['id']) }}#ball-h">כל {{ crit|length }} הקריטיות, לפי גורם</a></p>{% endif %}
{% else %}<p class="note">אין משימות קריטיות פתוחות.</p>{% endif %}

<h2 id="ball-h">על מי הכדור <span class="note">פתוחות לפי גורם</span></h2>
{% if party_links %}<div class="chips2">{% for p in party_links %}<a class="c2" href="{{ p.url }}">{{ p.key }} · {{ p.n }}</a>{% endfor %}</div>{% else %}<p class="note">אין משימות פתוחות.</p>{% endif %}

{% if fc.topic_codes %}
<h2 id="stage-h">משימות מול החשבונות <span class="note">לפי חשבון {{ fc.last_invoice[0] }} ({{ fc.last_invoice[1][5:] }}/{{ fc.last_invoice[1][:4] }})</span></h2>
{% if watch.gone %}<p class="note" style="margin:0 0 6px">ירדו מהפרוטוקולים (ממתינות לאישור סגירה או לא הוזכרו זמן רב) בזמן שהעבודה שלהן עוד משולמת או לא שולמה במלואה. כנראה שהן לא הסתיימו.</p>
<div class="panel">{% for r in watch.gone %}<div class="crow"><div class="ct">{{ r.t['text'] }}<div class="chips2"><span class="c2">{{ r.item }}</span><span class="c2 hot">שולם {{ r.pct }}%</span></div></div></div>{% endfor %}</div>
{% else %}<p class="note">אין משימות שנעלמו בזמן שהעבודה שלהן עוד משולמת.</p>{% endif %}
{% if watch.paid_open %}<p class="note" style="margin:10px 0 6px">עדיין פתוחות, אבל הסעיף שלהן כבר שולם במלואו. כדאי לבדוק אם אפשר לסגור.</p>
<div class="panel">{% for r in watch.paid_open %}<div class="crow"><div class="ct">{{ r.t['text'] }}<div class="chips2"><span class="c2">{{ r.item }}</span><span class="c2 ok">שולם 100%</span></div></div></div>{% endfor %}</div>{% endif %}
{% endif %}

<h2 id="check-h">בדיקת הניבוי על הפרוטוקולים הקיימים</h2>
{% if fc.checks %}
<p class="note" style="margin:0">לכל פרוטוקול: מה הכלל היה צופה מהפרוטוקול שלפניו, מול הנושאים שבאמת נתקעו בו (משימה שחזרה ונדחה לה היעד, שהיעד שלה עבר, או שמופיעה פרוטוקול שלישי ומעלה).</p>
<div class="score"><div><b>{{ fc.pct }}%</b>מהנושאים שנצפו אכן נתקעו</div>{% if fc.plain_pct is not none %}<div><b>{{ fc.plain_pct }}%</b>בלי החשבונות</div>{% endif %}{% if fc.base_pct is not none %}<div><b>{{ fc.base_pct }}%</b>לפי מספר האזכורים בלבד (כרטיסי הנושאים הישנים)</div>{% endif %}<div><b>{{ fc.n_checks }}</b>פרוטוקולים נבדקו</div></div>
<div class="panel">{% for c in fc.checks %}<div class="crow"><div class="ct"><b>{{ c.date_txt }}</b> <small class="note">{{ c.kind }} · פגע ב-{{ c.n_hit }} מתוך {{ c.n }} (לפי אזכורים: {{ c.base_hit }})</small>
<div class="chips2">{% for g in c.guess %}<span class="c2 {{ 'ok' if g.hit else 'miss' }}">{{ '✓ ' if g.hit else '' }}{{ g.name }}</span>{% endfor %}</div>
{% if c.missed %}<div class="chips2"><small class="note">נתקעו ולא נצפו:</small>{% for t in c.missed[:6] %}<span class="c2 hot">{{ t }}</span>{% endfor %}{% if c.missed|length > 6 %}<small class="note">ועוד {{ c.missed|length - 6 }}</small>{% endif %}</div>{% endif %}</div></div>{% endfor %}</div>
{% else %}<p class="note">צריך לפחות {{ min_hist + 1 }} פרוטוקולים מאותו סוג כדי לבדוק.</p>{% endif %}
</div>""", s=s, tiles=tiles, crit=crit, crit_shown=BOARD_CRITICAL_SHOWN, crit_seen=CRITICAL_SEEN,
                crit_merges=CRITICAL_MERGES, party_links=party_links, fc=fc, awaiting=awaiting, watch=watch, chapters_wait=chapters_wait, due=invoice_due(site_id),
                min_hist=BOARD_MIN_HISTORY)


# Render (gunicorn) imports this module and never runs the __main__ block,
# so the database schema must be created here on the server.
if os.environ.get("RENDER"):
    init_db()


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "set-password":
        set_password_cli(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 2 and sys.argv[1] == "run-reminders":
        init_db()
        with app.app_context():
            for site in db().execute("SELECT id FROM sites").fetchall():
                send_task_reminders(site["id"])
                send_invoice_reminder(site["id"])
                send_process_reminder(site["id"])
            db().commit()
            print("queued:", db().execute("SELECT COUNT(*) FROM outbox WHERE status='queued'").fetchone()[0])
    elif len(sys.argv) == 2 and sys.argv[1] == "deliver-outbox":
        init_db()
        with app.app_context():
            print(deliver_outbox())
    elif len(sys.argv) == 2 and sys.argv[1] == "purge-originals":
        init_db()
        with app.app_context():
            print("removed:", purge_protocol_originals())
    else:
        init_db()
        app.run(debug=False, port=5055)

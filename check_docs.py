"""Check documents (מסמכי בדיקה): what a list and the plans say differently, gathered for whoever has to answer, with cuttings
of the places themselves. A question that opens a task on a plan becomes an item here by itself; the supervisor chooses what
goes out, corrects the words and the cuttings, makes a PDF, marks it as sent and writes down the answers. The application
sends nothing. An item belongs to its plan and to the question's key, never to a task or an edition: those move."""
import datetime as dt
import json
import os
import re
import threading
import time
import uuid
from urllib.parse import quote

from flask import Response, abort, flash, g, has_request_context, jsonify, redirect, render_template_string, request, send_from_directory, url_for
from markupsafe import Markup

import plan_cuts as C
import plan_docs as P
import plan_reader
import plan_rules as R

SCHEMA = """
CREATE TABLE IF NOT EXISTS check_docs (
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, doc_id INTEGER NOT NULL, edition_id INTEGER, to_name TEXT DEFAULT '', created_at TEXT,
  sent_at TEXT, sent_by TEXT, sent_file TEXT
);
CREATE INDEX IF NOT EXISTS ix_check_docs_site ON check_docs(site_id);
CREATE TABLE IF NOT EXISTS check_items (
  id INTEGER PRIMARY KEY, check_id INTEGER NOT NULL, doc_id INTEGER NOT NULL, key TEXT NOT NULL,  -- key = plan_issues.key, 'hand:...' when written by hand
  code TEXT DEFAULT '', title TEXT NOT NULL, facts TEXT DEFAULT '[]', question TEXT DEFAULT '', included INTEGER DEFAULT 1,
  cut_state TEXT DEFAULT 'new', cut_tries INTEGER DEFAULT 0, found TEXT, answer TEXT, answered_at TEXT, answered_by TEXT, UNIQUE(doc_id, key)
);
CREATE INDEX IF NOT EXISTS ix_check_items_check ON check_items(check_id);
CREATE TABLE IF NOT EXISTS check_cuts (
  id INTEGER PRIMARY KEY, item_id INTEGER NOT NULL, edition_id INTEGER, page INTEGER, box TEXT, caption TEXT, file TEXT NOT NULL, w INTEGER, h INTEGER,
  by_hand INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_check_cuts_item ON check_cuts(item_id);
CREATE TABLE IF NOT EXISTS plan_codes (  -- where each code stands in a file, found once
  sha256 TEXT PRIMARY KEY, found TEXT NOT NULL
);
"""
TABS = (("open", "לטיפול"), ("sent", "נשלחו"), ("closed", "נסגרו"))
WAIT_DAYS = 7      # a document that was sent this long ago with no answer is shown on "היום" again
MOST_FLOORS, MOST_PLANS = 40, 8  # plans of floors, and other sheets of the building, that are looked at for one document
FLOOR_PLAN = re.compile(r"\s*(?:תו?כנית\s+)?(?:קומ|מרתף|גג|קרקע|עליית)")
NOTHING = {"plans": [], "n": 0, "looked": 0, "unread": []}
WAY = 2            # changes when items have to be looked for again
MOST_CUTS = 8      # pictures made by themselves for one item
MAX_TRIES = 2
MOST_ITEMS = 6     # items that are cut at once, so that the first are ready soon
QUESTIONS = {"qty": "מה הכמות הנכונה? יש לתקן את הרשימה, או לסמן בתוכנית את הפריטים החסרים.", "size": "מה המידה הקובעת לייצור? יש לתקן את המקום השגוי.",
             "height": "מה הגובה הנכון? יש לתקן את המקום השגוי."}
ANY_QUESTION = "מה הנתון הנכון? יש לתקן במהדורה הבאה."
_lock, _sync_lock = threading.Lock(), threading.Lock()
_running, _first = set(), []  # the document that is cut now, and those a person waits for
_heavy = {}  # file: how many times it needed more memory than was free
TIGHT_TRIES, PAUSE, MOST_PAUSES = 3, 40, 12
FOUND_BY = "2:"     # changes when the way of finding codes does, so that files are looked at again
WHOLE_SHEET = 1700  # points: a page up to this long is read well as one picture


def _folder(site_id):
    return os.path.join(P.core.UPLOAD_DIR, "checks", str(site_id))


# ---------- records ----------

def _code_in(text, items):
    """The list item that a sentence speaks of."""
    hits = [(m.start(), i) for i in items if i["code"] for m in [re.search(rf"(?<![\w.]){re.escape(i['code'])}(?!\.?\w)", text)] if m]
    if hits:
        return min(hits, key=lambda x: x[0])[1]
    code = r"((?:[א-ת][\s\-/.]*)?\d{1,3}(?:\.\d{1,3})?[A-Z]?)"
    m = re.match(rf"\s*פריט(?:ים)?\s+{code}(?![\w.]*\d)", text) or re.match(rf"\s*([א-ת][\s\-/.]*\d{{1,3}}[A-Z]?)\s*:", text)
    if m is None:
        return None
    want = C.norm(m.group(1))  # '5.15' in the reader's words is the 5.15A of the table, when there is one such item
    near = [i for i in items if C.norm(i["code"]) == want or C.norm(i["code"])[:-1] == want and not C.norm(i["code"])[-1:].isdigit()]
    return near[0] if len(near) == 1 else {"code": m.group(1), "description": "", "location": "", "qty": "", "marks": "", "size_table": "", "size_sheet": ""}


def _item_of(issue, f):
    """(code, title, facts, question) of a question, in the words of the list."""
    kind, i = issue["key"].split(":")[0], _code_in(issue["text"], f["items"])
    if i is None:
        return "", issue["text"], [], QUESTIONS.get(kind, ANY_QUESTION)
    title = f"פריט {i['code']}" + (f": {i['description']}" if i["description"] else "")
    facts = [("מיקום לפי הרשימה", i["location"])] if i["location"] else []
    if kind == "qty":
        facts = [("טבלת הסיכום", _units(i["qty"])), ("מפת הפריטים שברשימה", _marks(i["marks"]))] + facts
    elif kind == "size":
        facts = [("טבלת הסיכום", i["size_table"]), ("גיליון הפריט", i["size_sheet"])] + facts
    else:
        facts = [("מה נמצא", issue["text"])] + facts
    return i["code"], title, facts, QUESTIONS.get(kind, ANY_QUESTION)


def _units(n):
    return "יחידה אחת" if str(n) == "1" else f"{n} יחידות"


def _marks(n):
    return "אין סימון" if str(n) == "0" else "סימון אחד" if str(n) == "1" else f"{n} סימונים"


def _add(check_id, issue, f):
    code, title, facts, question = _item_of(issue, f)
    P.db().execute("INSERT OR IGNORE INTO check_items(check_id, doc_id, key, code, title, facts, question, cut_state) VALUES (?,?,?,?,?,?,?,?)",
                   (check_id, issue["doc_id"], issue["key"], code, title, json.dumps(facts, ensure_ascii=False), question, "new"))


def _open_doc(site_id, doc_id, edition):
    """The document of a plan that was not sent yet: a new one when there is none."""
    d = P.db()
    row = d.execute("SELECT * FROM check_docs WHERE doc_id=? AND sent_at IS NULL ORDER BY id DESC LIMIT 1", (doc_id,)).fetchone()
    if row is None:
        name = P._answers_for(site_id, P.edition_fields(edition))[1]
        cid = d.execute("INSERT INTO check_docs(site_id, doc_id, edition_id, to_name, created_at) VALUES (?,?,?,?,?)", (site_id, doc_id, edition["id"], name or "", P._now())).lastrowid
        return cid
    if row["edition_id"] != edition["id"]:
        d.execute("UPDATE check_docs SET edition_id=? WHERE id=?", (edition["id"], row["id"]))
    return row["id"]


def _put_right(site_id):
    """Once for each item that entered before its place was looked for, or whose two sizes are one size written in two ways."""
    d = P.db()
    for r in d.execute("""SELECT c.id, i.key, i.text, e.fields FROM check_items c JOIN check_docs k ON k.id=c.check_id JOIN plan_issues i ON i.doc_id=c.doc_id AND i.key=c.key
                          JOIN plan_editions e ON e.id=i.edition_id WHERE k.site_id=? AND k.sent_at IS NULL AND c.cut_state='none' AND c.key NOT LIKE 'hand:%'""", (site_id,)).fetchall():
        code, title, facts, question = _item_of(r, P.edition_fields(r))
        d.execute("UPDATE check_items SET cut_state='new' WHERE id=?", (r["id"],))
        if code:  # words that a person changed stay
            d.execute("UPDATE check_items SET code=?, title=?, facts=? WHERE id=? AND code='' AND title=?", (code, title, json.dumps(facts, ensure_ascii=False), r["id"], r["text"]))
    for r in d.execute("""SELECT c.id, c.facts FROM check_items c JOIN check_docs k ON k.id=c.check_id WHERE k.site_id=? AND k.sent_at IS NULL AND c.included=1
                          AND c.key LIKE 'size:%' AND c.answer IS NULL AND c.answered_at IS NULL""", (site_id,)).fetchall():
        f = dict(json.loads(r["facts"] or "[]"))
        if f.get("טבלת הסיכום") and f.get("גיליון הפריט") and R._same_size(f["טבלת הסיכום"], f["גיליון הפריט"]):
            d.execute("UPDATE check_items SET included=0, answered_at='same' WHERE id=?", (r["id"],))
    # an item that was cut by an earlier way of looking is cut once more
    d.execute("""UPDATE check_items SET cut_state='new', cut_tries=0 WHERE code<>'' AND cut_state IN ('done','failed') AND COALESCE(found,'') NOT LIKE ?
                 AND check_id IN (SELECT id FROM check_docs WHERE site_id=? AND sent_at IS NULL)""", (f'%"way": {WAY}%', site_id))


def _outside(site_id):
    """[(remark, its edition)]: what was found in the site's plans, still waits, and is in no document. What a supervisor
    approved, what a later edition corrected and what a closed task asked does not wait."""
    d, closed, out = P.db(), P.core.CLOSED_STATUSES, []
    rows = d.execute("""SELECT i.* FROM plan_issues i JOIN plan_docs p ON p.id=i.doc_id WHERE i.site_id=? AND i.status IN ('open','note') AND p.cancelled_at IS NULL
                        AND NOT EXISTS (SELECT 1 FROM check_items c WHERE c.doc_id=i.doc_id AND c.key=i.key) ORDER BY i.id""", (site_id,)).fetchall()
    for r in rows:
        t = P._task_of(r["task_id"]) if r["task_id"] else None
        own = d.execute("SELECT * FROM plan_editions WHERE id=?", (r["edition_id"],)).fetchone()
        if own is not None and (r["status"] == "note" or t is not None and t["status"] not in closed):
            out.append((r, own))
    return out


def sync(site_id, everything=False):
    """Every question about a plan that waits in an open task is in a document. everything = also the remarks on versions and
    those that wait for the supervisor's approval, which a person asks for. How many entered."""
    n = 0
    with _sync_lock:  # a page and the reading of files may both come here
        _put_right(site_id)
        for r, own in _outside(site_id):
            if everything or r["status"] == "open" and not R.about_version(r["key"], r["text"]):
                _add(_open_doc(site_id, r["doc_id"], _edition_now(r["doc_id"]) or own), r, P.edition_fields(own))
                n += 1
        P.db().commit()
    return n


def _edition_now(doc_id):
    return P.db().execute("SELECT * FROM plan_editions WHERE doc_id=? AND state='current' ORDER BY id DESC LIMIT 1", (doc_id,)).fetchone()


def _settled(item):
    """(why an item asks nothing more, or '', the remark that waits for the supervisor's approval, or None). A remark is settled only by
    that approval: the task it once stood in was closed when the remark moved to the plan, and says nothing about it."""
    i = P.db().execute("""SELECT i.*, e.edition FROM plan_issues i LEFT JOIN plan_editions e ON e.id=i.fixed_by WHERE i.doc_id=? AND i.key=? AND i.status<>'same'
                          ORDER BY (i.status IN ('open','note')) DESC, i.id DESC LIMIT 1""", (item["doc_id"], item["key"])).fetchone()
    if i is not None and i["status"] == "note":
        return "", dict(i)
    if i is not None and i["status"] == "fine":
        return ", ".join(x for x in (f"אושר על ידי {i['decided_by'] or 'המפקח'}", R._heb((i["decided_at"] or "")[:10])) if x) + (f" · {i['decision']}" if i["decision"] else ""), None
    if item["answer"]:
        return "נענה", None
    if i is None:
        return "", None
    if i["status"] == "fixed":
        return "לא מופיע יותר" + (f" במהדורה {i['edition']}" if i["edition"] else ""), None
    t = P._task_of(i["task_id"]) if i["task_id"] else None
    return "המשימה נסגרה" if t is not None and t["status"] in P.core.CLOSED_STATUSES else "", None


def _order(item):
    m = re.search(r"\d+(?:\.\d+)?", item["code"])
    return (0, [int(x) for x in m.group(0).split(".")], item["code"], item["id"]) if m else (1, [], "", item["id"])


def _whole(row):
    """A document with its items, cuttings and state."""
    d = P.db()
    p = d.execute("SELECT * FROM plan_docs WHERE id=?", (row["doc_id"],)).fetchone()
    e = d.execute("SELECT * FROM plan_editions WHERE id=?", (row["edition_id"],)).fetchone()
    if p is None or e is None:
        return None
    b = next((x["name"] for x in P.buildings(row["site_id"]) if x["id"] == p["building_id"]), "")
    items = [{**dict(i), "facts": json.loads(i["facts"] or "[]"), "found": json.loads(i["found"] or "null"), "cuts": [], **dict(zip(("settled", "note"), _settled(i)))}
             for i in d.execute("SELECT * FROM check_items WHERE check_id=?", (row["id"],))]
    items.sort(key=_order)
    by_id = {i["id"]: i for i in items}
    for c in d.execute("SELECT c.* FROM check_cuts c JOIN check_items i ON i.id=c.item_id WHERE i.check_id=? ORDER BY c.id", (row["id"],)):
        by_id[c["item_id"]]["cuts"].append(dict(c))
    going = [i for i in items if i["included"]]
    left = [i for i in going if not i["settled"]]
    state = "closed" if not left or p["cancelled_at"] else "sent" if row["sent_at"] else "open"
    title = p["title"] + (f", {b}" if b and R.norm_title(b) not in R.norm_title(p["title"]) else "")
    return {**dict(row), "plan": p, "edition": e, "title": title, "items": items, "going": going, "left": len(left), "asks": sum(not i["note"] for i in left), "state": state,
            "about": " · ".join(x for x in (f"מהדורה {e['edition']}" if e["edition"] else "", R._heb(e["edition_date"] or "")) if x)}


def docs_of(site_id):
    rows = P.db().execute("SELECT * FROM check_docs WHERE site_id=? ORDER BY COALESCE(sent_at, created_at) DESC, id DESC", (site_id,))
    return [x for x in map(_whole, rows) if x and x["items"]]


def today_links(site_id):
    """What the home page says of the documents: those to send, and those sent long ago with no answer."""
    sync(site_id)
    if _manage(site_id):
        kick()
    docs, long_ago = docs_of(site_id), (dt.date.today() - dt.timedelta(days=WAIT_DAYS)).isoformat()
    n = {"open": sum(x["state"] == "open" and x["asks"] > 0 for x in docs), "sent": sum(x["state"] == "sent" and x["sent_at"][:10] <= long_ago for x in docs)}
    return [{"name": name, "n": n[tab], "url": url_for("plans_view", site_id=site_id, show="ask", docs=tab)}
            for tab, name in (("open", "תוכניות עם שאלות לטיפול"), ("sent", "תוכניות ששאלות עליהן נשלחו לפני שבוע ויותר, בלי תשובה")) if n[tab]]


def tasks_in_words(site_id):
    """{task id: {text, url}} of open tasks that hold only questions of one plan, for whoever may read the questions there: the questions
    are read and answered on the plan's page, so the task is one line that leads there. Its own text is not changed: it is
    what everyone else reads. A task in which a person wrote is shown as it is."""
    if not has_request_context() or not sees(site_id):
        return {}
    kept = g.setdefault("plan_task_words", {})
    if site_id in kept:
        return kept[site_id]
    d, out, asked = P.db(), {}, {}
    for r in d.execute("""SELECT i.*, (SELECT COUNT(*) FROM check_items c WHERE c.doc_id=i.doc_id AND c.key=i.key) n, (SELECT COUNT(*) FROM check_items c WHERE c.doc_id=i.doc_id AND c.key=i.key AND c.answer IS NOT NULL) a
                          FROM plan_issues i WHERE i.site_id=? AND i.task_id IS NOT NULL ORDER BY i.id""", (site_id,)):
        asked.setdefault(r["task_id"], []).append(r)
    for tid, rows in asked.items():
        open_, t = [r for r in rows if r["status"] == "open"], d.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
        if t is None or t["merged_into"] or len(open_) < 2 or len({r["doc_id"] for r in rows}) != 1 or not all(r["n"] for r in open_) or not P.said_by_itself(t["text"], rows):
            continue
        done, name = sum(bool(r["a"]) for r in open_), re.match(r'לברר (ב".*?"(?: מהדורה [^:]{1,20})?): ', t["text"]).group(1)
        out[tid] = {"text": f"{len(open_)} שאלות לבירור {name}" + (f", {done} נענו" if done else ""), "url": url_for("plan_doc_view", doc_id=open_[0]["doc_id"])}
    kept[site_id] = out
    return out


def only_in_plans(site_id):
    """Ids of the open tasks that hold only questions about plans. Whoever may read the questions finds them on the plans page,
    so no other page repeats them (the user's rule of 2026-12-26). Everyone else goes on seeing the task: it is all they have.
    A task in which a person wrote, one whose questions are not on the page and one that waits for its closing stay where they were."""
    if not has_request_context() or not sees(site_id):
        return frozenset()
    kept = g.setdefault("only_in_plans", {})
    if site_id not in kept:
        asked = {}
        for r in P.db().execute("""SELECT i.*, t.text AS said, p.id AS plan,
                                     EXISTS(SELECT 1 FROM check_items c WHERE c.doc_id=i.doc_id AND c.key=i.key) AS there
                                   FROM plan_issues i JOIN tasks t ON t.id=i.task_id LEFT JOIN plan_docs p ON p.id=i.doc_id AND p.cancelled_at IS NULL
                                   WHERE i.site_id=? AND t.merged_into IS NULL AND NOT EXISTS (SELECT 1 FROM task_closure_pending w WHERE w.task_id=t.id)
                                   ORDER BY i.id""", (site_id,)):
            asked.setdefault(r["task_id"], []).append(r)
        kept[site_id] = frozenset(t for t, rows in asked.items() if any(r["status"] == "open" for r in rows) and P.said_by_itself(rows[0]["said"], rows)
                                  and all(r["plan"] and (r["there"] or R.about_version(r["key"], r["text"])) for r in rows if r["status"] == "open"))
    return kept[site_id]


def unanswered(site_id):
    """The plans with a question that waits for whoever manages them: not answered, and not sent in the last days."""
    long_ago = (dt.date.today() - dt.timedelta(days=WAIT_DAYS)).isoformat()
    closed = P.core.CLOSED_STATUSES
    return {r[0] for r in P.db().execute(f"""SELECT DISTINCT i.doc_id FROM check_items i JOIN check_docs c ON c.id=i.check_id JOIN plan_docs p ON p.id=i.doc_id
        WHERE c.site_id=? AND p.cancelled_at IS NULL AND i.included=1 AND COALESCE(i.answer,'')='' AND (c.sent_at IS NULL OR substr(c.sent_at,1,10)<=?)
          AND (i.key LIKE 'hand:%' OR EXISTS (SELECT 1 FROM plan_issues q LEFT JOIN tasks t ON t.id=q.task_id WHERE q.doc_id=i.doc_id AND q.key=i.key
               AND q.status='open' AND COALESCE(t.status,'') NOT IN ({','.join('?' * len(closed))})))""", (site_id, long_ago, *closed))}


def left_in_plans(docs):
    """{plan: how many questions about it are not answered yet}; its remarks that wait for the supervisor are counted by themselves"""
    out = {}
    for c in docs:
        if c["state"] != "closed" and c["asks"]:
            out[c["doc_id"]] = out.get(c["doc_id"], 0) + c["asks"]
    return out


# ---------- cutting by itself ----------

def codes_in(e):
    """Where the codes stand in an edition's file: looked for once. None when the file is not here."""
    d = P.db()
    row = d.execute("SELECT found FROM plan_codes WHERE sha256=?", (FOUND_BY + e["sha256"],)).fetchone()
    if row:
        return json.loads(row[0])
    data = P.edition_bytes(e)
    if data is None:
        return None
    found = _patient(e["sha256"], lambda: C.find(data))
    d.execute("INSERT OR REPLACE INTO plan_codes(sha256, found) VALUES (?,?)", (FOUND_BY + e["sha256"], json.dumps(found, ensure_ascii=False)))
    d.commit()
    return found


def _patient(what, work):
    """A file that needs more memory than is free now is left aside, and is given up after a few times."""
    if _heavy.get(what, 0) >= TIGHT_TRIES:
        raise C.NotDone("too heavy for the memory that is free")
    try:
        return work()
    except (C.Tight, C.NotDone) as x:
        _heavy[what] = _heavy.get(what, 0) + 1 if isinstance(x, C.Tight) else TIGHT_TRIES
        raise C.NotDone(str(x)) from None


def _plans_beside(whole):
    """[(edition, name, whether it is a floor's plan)]: the valid plans of the same planner and building, on which the list's
    items may be marked. The floors come first and all of them: sections and elevations show the same doors again."""
    d, p, floors, others = P.db(), whole["plan"], [], []
    for q in d.execute("""SELECT * FROM plan_docs WHERE site_id=? AND kind='תוכנית' AND cancelled_at IS NULL AND COALESCE(discipline,'')=COALESCE(?,'')
                          AND (building_id IS ? OR building_id IS NULL) ORDER BY level, sheet_no, id""", (whole["site_id"], p["discipline"], p["building_id"])).fetchall():
        e = _edition_now(q["id"])
        if e is not None and e["ext"] == ".pdf" and e["sha256"]:
            keys, floor = json.loads(q["floors"] or "[]"), bool(FLOOR_PLAN.match(q["title"]))
            (floors if floor else others).append((e, P.floor_label(keys[0]) if floor and len(keys) == 1 else q["title"], floor))
    return floors[:MOST_FLOORS] + others[:MOST_PLANS]


def _keep(site_id, item_id, e, jobs, data, rows):
    """Cuts pictures of one edition for an item, and adds them to rows. jobs: [(page, box, caption, more)]"""
    os.makedirs(_folder(site_id), exist_ok=True)
    named = [{"name": uuid.uuid4().hex + ".jpg", "page": pg, "box": box, "caption": cap, **more} for pg, box, cap, more in jobs]
    cut = lambda: C.cut(data, named, _folder(site_id))
    sizes = cut() if any(j.get("by_hand") for j in named) else _patient(f"cut {e['sha256']}", cut)  # a person is told, and tries again
    rows += [(item_id, e["id"], j["page"], json.dumps(j["box"]), j["caption"], j["name"], *sizes[j["name"]], int(bool(j.get("by_hand")))) for j in named if j["name"] in sizes]
    return len(sizes)


def _write(rows):
    P.db().executemany("INSERT INTO check_cuts(item_id, edition_id, page, box, caption, file, w, h, by_hand) VALUES (?,?,?,?,?,?,?,?,?)", rows)


def cut_items(check_id, only=None):
    """Finds and cuts what the items of a document need, some items at a time. only = these items again, though they are done.
    Nothing is written while pictures are made: whoever writes holds the database, and every other page waits for it."""
    d = P.db()
    whole = _whole(d.execute("SELECT * FROM check_docs WHERE id=?", (check_id,)).fetchone())
    items = [i for i in whole["items"] if (i["id"] in only if only else i["cut_state"] == "new")][:MOST_ITEMS]
    if not items:
        return
    if not only:
        d.executemany("UPDATE check_items SET cut_tries=cut_tries+1 WHERE id=?", [(i["id"],) for i in items])
        d.executemany("UPDATE check_items SET cut_state='failed', found=? WHERE id=? AND cut_tries>?", [(json.dumps({**NOTHING, "way": WAY}), i["id"], MAX_TRIES) for i in items])
        d.commit()
        items = [i for i in items if i["cut_tries"] < MAX_TRIES]
    lst, rows, read = whole["edition"], [], True
    if lst["ext"] == ".pdf" and lst["sha256"]:
        coded = [i for i in items if i["code"]]
        pages = _try(codes_in, lst) if coded else None
        if pages:
            read = _by_code(whole, coded, lst, pages, rows)
        _by_words(whole, [i for i in items if not any(r[0] == i["id"] for r in rows)], lst, rows)
    old = [x for i in items for x in i["cuts"] if not x["by_hand"] and (any(r[0] == i["id"] for r in rows) or i["code"] and not read)]
    _write(rows)
    d.executemany("DELETE FROM check_cuts WHERE id=?", [(x["id"],) for x in old])  # the new pictures take the place of the old
    for i in items:
        d.execute("UPDATE check_items SET cut_state=?, found=? WHERE id=?",
                  ("done" if d.execute("SELECT 1 FROM check_cuts WHERE item_id=?", (i["id"],)).fetchone() else "failed", json.dumps({**(i["found"] or NOTHING), "way": WAY}, ensure_ascii=False), i["id"]))
    d.commit()
    for x in old:
        _erase(whole["site_id"], x)


def _by_words(whole, items, e, rows):
    """What has no code, or a code that the file does not show, is looked for by the names, numbers and rare words of the
    remark. A small page where none is found is shown whole."""
    texts = {r["key"]: r["text"] for r in P.db().execute("SELECT key, text FROM plan_issues WHERE doc_id=? ORDER BY id", (whole["doc_id"],))}
    data = _try(P.edition_bytes, e) if items else None
    if data is None:
        return
    terms = {i["id"]: C.terms_of(texts.get(i["key"]) or i["title"]) for i in items}
    found = _try(lambda _e: _patient(f"words {e['sha256']}", lambda: C.words(data, sorted({t for a, b in terms.values() for t in a + b}))), e) or {}
    pages = _try(codes_in, e) or []
    for i in items:
        jobs = []
        for term, n, (pg, l, t, r, b) in C.places(found, *terms[i["id"]]) if pages else []:
            page, x, y = pages[pg], (l + r) / 2, (t + b) / 2
            wide = max(240, (r - l) * pages[pg]["w"] * 2.2, (b - t) * pages[pg]["h"] * 14)
            where = "\u200f" + (f", עמוד {pg + 1}" if len(pages) > 1 else "") + (f", מקום אחד מתוך {n}" if n > 1 else "")
            jobs.append((pg, C.around(page, x, y, wide, wide * .75), f"בגיליון כתוב: {term}{where}", {"rings": [[x, y]], "ring": max(min((r - l) * page["w"] * .62, (b - t) * page["h"] * 2.5), (b - t) * page["h"], 12) / page["w"]}))
        if not jobs and pages and len(pages) == 1 and max(pages[0]["w"], pages[0]["h"]) <= WHOLE_SHEET:
            jobs = [(0, [0, 0, 1, 1], "הגיליון כולו", {"trim": True})]
        if jobs:
            _try(lambda _e: _keep(whole["site_id"], i["id"], e, jobs, data, rows), e)


def _by_code(whole, items, lst, pages, rows):
    """Items of a list: the row of the table, the item's sheet, and the marks on the plans. False when the list's own file does
    not show its codes (a scan, or text that cannot be read): its items are then not looked for on the plans by a guess."""
    for i in items:
        i["found"] = None
    wants = {i["id"]: C.full(pages, C.norm(i["code"])) for i in items}
    letter = next((x for x in (C.letter_of(i["code"]) for i in items) if x), "") or C.letter_in(pages, {C.norm(x["code"]) for x in P.edition_fields(lst)["items"]} | set(wants.values()))
    if whole["plan"]["kind"] == "רשימה" and not any(C.table_row(pages, w) or letter and C.item_sheet(pages, w, letter) is not None for w in {C.norm(x["code"]) for x in P.edition_fields(lst)["items"]} | set(wants.values())):
        return False
    plans, unread, missed = [], [], []
    for e, name, floor in _plans_beside(whole) if letter else []:
        found = _try(codes_in, e)
        if found is None:
            unread.append(name)
            missed += [name] * floor
        elif any(k[1] == letter for p in found for k in p["codes"]):
            plans.append((e, name, found, floor))
    jobs = {}  # edition id: (edition, {item id: jobs})
    for i in items:
        want, mine = wants[i["id"]], []
        row, sheet = C.table_row(pages, want), C.item_sheet(pages, want, letter) if letter else None
        if row:
            mine.append((row[0], row[1], f"טבלת הסיכום, עמוד {row[0] + 1} ברשימה", {"head": row[2]}))
        if sheet is not None:
            mine.append((sheet, [0, 0, 1, 1], f"גיליון הפריט, עמוד {sheet + 1} ברשימה", {"trim": True}))
        jobs.setdefault(lst["id"], (lst, {}))[1][i["id"]] = mine
        count, shown, wide = [], 0, not i["key"].startswith("size:")
        floors = any(x[3] for x in plans)
        for e, name, found, floor in plans:
            spots = C.marks(found, want, letter)
            if not spots:
                continue
            name += "\u200f"  # 'מרתף -1' ends in a number of its own, which must not join the count after it
            shown += 1
            if floor or not floors:  # a section shows a door that its floor has already shown
                count.append({"name": name, "n": len(spots)})
            if len(mine) + shown > MOST_CUTS or not wide and shown > 1:
                continue
            page = spots[0][0]
            if wide and len(spots) > 1:
                here = [(x, y) for pg, x, y in spots if pg == page]
                job = (page, C.region(found[page], letter, here), f"{name}: {_marks(len(spots))}", {"rings": here, "ring": 42 / found[page]["w"]})
            else:
                job = (page, C.around(found[page], *spots[0][1:]), f"{name}: " + (_marks(1) if len(spots) == 1 else f"סימון אחד מתוך {len(spots)}"),
                       {"rings": [spots[0][1:]], "ring": 15 / found[page]["w"]})
            jobs.setdefault(e["id"], (e, {}))[1].setdefault(i["id"], []).append(job)
        i["found"] = {"plans": count, "n": sum(x["n"] for x in count), "looked": sum(x[3] for x in plans) or len(plans), "unread": unread, "missed": missed} if letter and (plans or unread) else None
    for e, of_items in jobs.values():
        if not any(of_items.values()):
            continue
        data = _try(P.edition_bytes, e)
        for item_id, list_ in of_items.items():
            if data is not None and list_:
                _try(lambda _e: _keep(whole["site_id"], item_id, e, list_, data, rows), e)


def _try(work, e):
    """None when one file fails, so the rest go on. A server without memory is another matter: all of it is tried again."""
    try:
        return work(e)
    except plan_reader.ServerBusy:
        raise
    except Exception:
        P.core.app.logger.exception("check document: edition %s was not cut", e["id"])
        return None


def _again(check_id):
    """What a busy server cut short starts clean, and does not count as a try."""
    d = P.db()
    d.rollback()
    d.execute("UPDATE check_items SET cut_tries=MAX(cut_tries-1,0) WHERE check_id=? AND cut_state='new'", (check_id,))
    d.commit()


def waiting():
    """The documents with something still to cut, the one that a person waits for first."""
    ids = [r[0] for r in P.db().execute("""SELECT DISTINCT c.id FROM check_docs c JOIN check_items i ON i.check_id=c.id
                                           WHERE c.sent_at IS NULL AND i.cut_state='new' ORDER BY c.id""")]
    return sorted(ids, key=lambda n: (_first.index(n) if n in _first else len(_first), n))


def _unread():
    """[(document, its items, plans)]: plans that were left aside for lack of memory and may still be tried."""
    d, out = P.db(), []
    for r in d.execute("SELECT DISTINCT c.* FROM check_docs c JOIN check_items i ON i.check_id=c.id WHERE c.sent_at IS NULL AND i.found LIKE '%\"unread\": [\"%' ORDER BY c.id").fetchall():
        whole = _whole(r)
        plans = [e for e, *_ in _plans_beside(whole) if _heavy.get(e["sha256"], 0) < TIGHT_TRIES] if whole else []
        plans = [e for e in plans if not d.execute("SELECT 1 FROM plan_codes WHERE sha256=?", (FOUND_BY + e["sha256"],)).fetchone()]
        if plans:
            out.append((r["id"], [i["id"] for i in whole["items"] if i["found"] and i["found"]["unread"]], plans))
    return out


def cut_waiting(sleep=time.sleep):
    """Cuts all the documents, one after the other, and then tries again the plans that were too heavy. A busy server is
    waited for, and not without end."""
    pauses, broken = 0, set()
    while pauses <= MOST_PAUSES:
        rest = 1  # the site itself comes first
        with P.core.app.app_context():
            left = [n for n in waiting() if n not in broken]
            aside = [] if left else [x for x in _unread() if x[0] not in broken]
            if not left and not aside:
                return
            now = left[0] if left else aside[0][0]
            try:
                if left:
                    cut_items(now)
                else:
                    if any([_try(codes_in, e) is not None for e in aside[0][2]]):
                        for n in range(0, len(aside[0][1]), MOST_ITEMS):
                            cut_items(now, only=aside[0][1][n:n + MOST_ITEMS])
                    pauses, rest = pauses + 1, PAUSE
            except plan_reader.ServerBusy:
                if left:
                    _again(now)
                pauses, rest = pauses + 1, PAUSE
            except Exception:
                P.db().rollback()
                P.core.app.logger.exception("check document %s was not cut", now)
                broken.add(now)
        sleep(rest)


def kick(check_id=None):
    """Starts the cutting of what waits, beginning with the document that a person looks at."""
    if check_id:
        _first[:] = [check_id] + [n for n in _first if n != check_id][:5]
    if P.core.app.config.get("TESTING"):
        while check_id in waiting():
            cut_items(check_id)
        return
    if _running or not waiting() and not _unread():
        return
    with _lock:
        if _running:
            return
        _running.add(1)

    def work():
        try:
            cut_waiting()
        except Exception:
            P.core.app.logger.exception("the check documents were not cut")
        finally:
            with _lock:
                _running.clear()
    threading.Thread(target=work, name="check-cuts", daemon=True).start()


def prepare():
    """Called when files were read and by the scheduled check: what was found enters the documents and is cut, so that it is
    ready before anyone opens them."""
    try:
        for r in P.db().execute("SELECT DISTINCT site_id FROM plan_issues").fetchall():
            sync(r[0])
        kick()
    except Exception:  # never in the way of the reading or of the mail
        P.db().rollback()
        P.core.app.logger.exception("check documents were not prepared")


# ---------- screens ----------

CSS = """<style>
.ck{max-width:60rem;margin:0 auto}.ck-seg{display:flex;flex-wrap:wrap;gap:.5rem;margin:0 0 1rem}.ck-seg a{padding:.5rem 1.1rem;min-height:44px;box-sizing:border-box;border:1px solid var(--gray-line);border-radius:99px;background:#fff;color:var(--ink);text-decoration:none}
.ck-seg a[aria-current]{background:var(--graphite);color:#fff}.ck-box{background:#fff;border:1px solid var(--line);border-radius:14px;padding:1rem 1.2rem;margin-bottom:1rem;overflow-wrap:anywhere}.ck-box h2,.ck-box h3{margin:.3rem 0;font-size:1.1rem}
.ck .pill.open{background:#FFF0DC;color:#6E3900}.ck .pill.sent{background:#E1EFF9;color:#0F4A75}.ck .pill.closed{background:#DDF3E4;color:#0D5A2C}
.ck-acts{display:flex;flex-wrap:wrap;gap:.6rem;align-items:center;margin-top:.8rem}.ck-acts form{margin:0}.ck-item.off{opacity:.65;background:#F4F6F8}
.ck-facts{display:grid;grid-template-columns:minmax(6rem,36%) minmax(0,1fr);gap:.3rem 1rem;margin:.6rem 0}.ck-facts dt{color:#4A5260}.ck-facts dd{margin:0;font-weight:600}
.ck-bar{height:.6rem;border-radius:99px;background:#E3E8EE;overflow:hidden;margin:.8rem 0 .3rem}.ck-bar i{display:block;height:100%;background:#2F8F4E}
.ck-ask{background:#FFF6E5;border-radius:10px;padding:.6rem .8rem;margin:.6rem 0}.ck-ok{background:#E9F6EE;color:#0D4A26;border-radius:10px;padding:.6rem .8rem;margin:.6rem 0}
.ck-cuts{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,16rem),1fr));gap:.8rem;margin-top:.8rem}.ck-cuts figure{margin:0;border:1px solid var(--line);border-radius:10px;padding:.5rem;display:flex;flex-direction:column;gap:.4rem}
.ck-cuts img{width:100%;height:auto;max-height:15rem;object-fit:contain;background:#fff}.ck-cuts figcaption{font-size:.875rem;color:#33485A;flex:1}.ck-cuts .ck-acts{margin:0;font-size:.875rem}
.ck label{display:flex;flex-direction:column;gap:.25rem}.ck label.pick{flex-direction:row;align-items:center;gap:.6rem;min-height:44px;font-weight:600;font-size:1.1rem}.ck label.pick input{width:1.4rem;height:1.4rem;flex:none}
.ck textarea,.ck input:not([type=checkbox]),.ck select{width:100%;box-sizing:border-box;min-height:44px}.ck details summary{cursor:pointer;min-height:44px;display:flex;align-items:center;font-weight:600}.ck details form{display:grid;gap:.7rem}.ck .ck-acts>details>summary{padding:0 1.1rem;border-radius:999px;background:var(--brand-light);color:var(--graphite);width:fit-content}.ck .ck-acts>details[open]{flex-basis:100%}
</style>"""

LIST_TPL = CSS + """<div class="ck"><h2>שאלות לבירור בתוכניות וברשימות</h2><p class="note">מה שלא תואם, מרוכז לפי תוכנית או רשימה, לשליחה לאחראי. האפליקציה לא שולחת דבר לבד.</p>
<nav class="ck-seg" aria-label="מצב הטיפול">{% for key, name in tabs %}<a href="{{ url_for('plans_view', site_id=s['id'], show='ask', docs=key, b=b or None, d=trade or None) }}"{% if key == show %} aria-current="page"{% endif %}>{{ name }} <small>{{ counts[key] }}</small></a>{% endfor %}</nav>
{% if manage and more and show == 'open' %}<form class="ck-box" method="post" action="{{ url_for('checks_gather', site_id=s['id']) }}"><b>{{ 'הערה אחת נוספת עוד לא במסמך' if more == 1 else more ~ ' הערות נוספות עוד לא במסמכים' }}{% if more_docs > 1 %}, ב-{{ more_docs }} תוכניות ורשימות{% endif %}</b>
<p class="note">הערות על תוכן השרטוט ועל מהדורות ותאריכים. אפשר להכניס את כולן, ואז להוציא מכל מסמך מה שלא צריך לשלוח. ההערות עצמן נשארות על התוכניות.</p><button class="primary">להכניס את כולן למסמכים</button></form>{% endif %}
{% for c in docs if c.state == show %}<section class="ck-box"><span class="pill {{ c.state }}">{{ said[c.state] }}</span><h2>{{ c.title }}</h2>
<p class="note">{{ [c.about, 'סעיף אחד' if c.going|length == 1 else c.going|length ~ ' סעיפים', 'אחראי: ' ~ c.to_name if c.to_name else 'אחראי לא ידוע', 'נשלח ' ~ c.sent_at[:10]|ddmmyy if c.sent_at]|select|join(' · ') }}{% if c.state == 'sent' and c.left < c.going|length %} · נותרו {{ c.left }} בלי תשובה{% endif %}</p>
<div class="ck-acts"><a class="btn primary" href="{{ url_for('plan_doc_view', doc_id=c.doc_id, check=c.id) }}">{{ 'רישום תשובה' if c.state == 'sent' and manage else 'פתיחה' }}</a>{% if c.going %}<a class="btn" href="{{ url_for('check_pdf', site_id=s['id'], check_id=c.id) }}" target="_blank" rel="noopener">{{ 'ה-PDF שנשלח' if c.sent_file else 'הפקת PDF' }}</a>{% endif %}</div></section>
{% else %}<p class="ck-box">{{ {'open': 'אין שאלות לטיפול.', 'sent': 'אין שאלות שמחכות לתשובה.', 'closed': 'עוד אין תוכנית שכל השאלות שלה נסגרו.'}[show] }}</p>{% endfor %}</div>"""

DOC_TPL = CSS + """<div class="ck">
<section class="ck-box"><span class="pill {{ c.state }}">{{ said[c.state] }}</span>
{% if c.going %}{% set done = c.going|length - c.left %}<div class="ck-bar" role="img" aria-label="{{ done }} מתוך {{ c.going|length }} נסגרו"><i style="width:{{ (100 * done / c.going|length)|round|int }}%"></i></div><p><b>{{ done }} מתוך {{ c.going|length }}</b> {{ 'השאלות' if c.going|length > 1 else 'שאלה' }} נסגרו</p>{% endif %}
<p class="note">{{ [c.about, 'נמען: ' ~ c.to_name if c.to_name, 'סומן כנשלח ב-' ~ c.sent_at[:10]|ddmmyy ~ (' על ידי ' ~ c.sent_by if c.sent_by else '') if c.sent_at]|select|join(' · ') }} · <a href="{{ url_for('plan_open', edition_id=c.edition['id']) }}">הורדת הקובץ המלא</a></p>
{% if working %}<p class="ck-ask" role="status">מחפשים את הפריטים בקבצים וגוזרים. הדף יתעדכן לבד.</p>
<script>(function(){function t(){fetch({{ url_for('check_state', site_id=s['id'], check_id=c.id)|tojson }},{credentials:'same-origin'}).then(function(r){return r.json()}).then(function(j){if(!j.left&&!document.querySelector('details[open]'))location.reload();else setTimeout(t,4000)}).catch(function(){setTimeout(t,15000)})}setTimeout(t,3000)})()</script>{% endif %}
<div class="ck-acts">{% if c.going %}<a class="btn primary" href="{{ url_for('check_pdf', site_id=s['id'], check_id=c.id) }}" target="_blank" rel="noopener">{{ 'ה-PDF שנשלח' if c.sent_file else 'הפקת PDF למשלוח' }}</a>{% endif %}
{% if edit and c.going %}<details><summary>סימון כנשלח</summary><form method="post" action="{{ act }}"><p class="note">האפליקציה לא שולחת את המסמך. כאן רק נרשם שהוא נשלח, וה-PDF נשמר כמו שהוא.</p><label>נמען<input name="to_name" maxlength="120" required value="{{ c.to_name }}"></label><label>תאריך השליחה<input type="date" name="day" required value="{{ today }}" max="{{ today }}"></label><button class="primary" name="action" value="sent">נשלח</button></form></details>
{% elif manage and c.sent_at and c.state == 'sent' %}<form method="post" action="{{ act }}"><button class="secondary" name="action" value="unsent">ביטול הסימון "נשלח"</button></form>{% endif %}</div>
{% if others %}<p class="note">{{ 'עוד קבוצת שאלות על התוכנית הזאת' if others|length == 1 else 'עוד קבוצות שאלות על התוכנית הזאת' }}: {% for o in others %}<a href="{{ url_for('plan_doc_view', doc_id=c.doc_id, check=o.id) }}">{{ [said[o.state], 'נשלחה ' ~ o.sent_at[:10]|ddmmyy if o.sent_at]|select|join(', ') }}</a>{{ ' · ' if not loop.last }}{% endfor %}</p>{% endif %}</section>
{% for i in c['items'] if manage or i.included %}<section class="ck-box ck-item{{ ' off' if not i.included }}" id="i{{ i.id }}">
{% if edit %}<form method="post" action="{{ act }}"><input type="hidden" name="item" value="{{ i.id }}"><input type="hidden" name="action" value="{{ 'leave' if i.included else 'take' }}"><label class="pick"><input type="checkbox"{{ ' checked' if i.included }} onchange="this.form.submit()" aria-label="נכלל במסמך">{{ i.title }}</label><noscript><button>{{ 'להוציא מהמסמך' if i.included else 'להכניס למסמך' }}</button></noscript></form>
{% else %}<h2>{{ i.title }}</h2>{% if not i.included %}<p class="note">לא נכלל במסמך</p>{% endif %}{% endif %}
<dl class="ck-facts">{% for k, x in i.facts if x %}<dt>{{ k }}</dt><dd>{{ x }}</dd>{% endfor %}{% if counted(i) %}<dt>סימונים בתוכניות</dt><dd>{{ counted(i) }}</dd>{% endif %}</dl>
{% if equal(i) %}<p class="ck-ok">בתוכניות יש אותו מספר סימונים כמו בטבלה. ייתכן שאין כאן סתירה, ורק מפת הפריטים שברשימה חסרה.{% if edit and i.included %} אפשר להוריד את הסימון מהסעיף.{% endif %}</p>{% endif %}
{% if i.found and i.found.unread %}<p class="note">לא נבדקו, כי הקובץ לא נפתח: {{ i.found.unread|join(', ') }}</p>{% endif %}
{% if i.question %}<p class="ck-ask"><b>לבירור:</b> {{ i.question }}</p>{% endif %}
{% if i.answer %}<p class="ck-ok"><b>תשובה:</b> {{ i.answer }}<br><small>נרשמה {{ i.answered_at[:10]|ddmmyy }}{{ ' על ידי ' ~ i.answered_by if i.answered_by }}</small></p>{% endif %}{% if i.settled and (not i.answer or i.settled != 'נענה') %}<p class="ck-ok">{{ i.settled }}</p>{% endif %}
{% if i.note %}<p class="ck-ask">ההערה מחכה לאישור המפקח. אחרי האישור היא יורדת מ"לטיפול" ונשארת רשומה כאן.</p>{% if manage %}<form class="ck-acts" method="post" action="{{ url_for('plan_note_approve', edition_id=i.note['edition_id'], issue_id=i.note['id']) }}"><input type="hidden" name="back" value="{{ c.id }}-{{ i.id }}"><input name="decision" maxlength="300" style="flex:1 1 14rem" aria-label="מה הוחלט" placeholder="מה הוחלט (לא חובה)" value="{{ i.answer or '' }}"><button class="primary">אישור ההערה</button></form>{% endif %}{% endif %}
{% if i.cuts %}<div class="ck-cuts">{% for x in i.cuts %}<figure><a href="{{ url_for('check_cut_image', site_id=s['id'], check_id=c.id, cut_id=x.id) }}" target="_blank" rel="noopener"><img loading="lazy" src="{{ url_for('check_cut_image', site_id=s['id'], check_id=c.id, cut_id=x.id) }}" alt="{{ x.caption }}"></a><figcaption>{{ x.caption }}</figcaption>
{% if edit %}<div class="ck-acts"><a href="{{ url_for('check_frame', site_id=s['id'], check_id=c.id, item_id=i.id, cut=x.id) }}">שינוי הגזירה</a><form method="post" action="{{ act }}"><input type="hidden" name="item" value="{{ i.id }}"><input type="hidden" name="cut" value="{{ x.id }}"><button class="secondary" name="action" value="drop_cut">הסרה</button></form></div>{% endif %}</figure>{% endfor %}</div>
{% elif i.cut_state == 'failed' %}<p class="note">המקום לא נמצא לבד בקובץ. אפשר לסמן אותו ביד.</p>{% endif %}
{% if manage and i.included and not i.note and (c.sent_at or not i.settled or i.answer) %}<details{{ ' open' if c.sent_at and not i.settled }}><summary>{{ 'תיקון התשובה' if i.answer else 'רישום תשובה' }}</summary><form method="post" action="{{ act }}"><input type="hidden" name="item" value="{{ i.id }}"><label>מה נענה<textarea name="answer" rows="2" maxlength="1000">{{ i.answer or '' }}</textarea></label><button class="primary" name="action" value="answer">שמירת התשובה</button></form></details>{% endif %}
{% if edit %}<div class="ck-acts"><a class="btn" href="{{ url_for('check_frame', site_id=s['id'], check_id=c.id, item_id=i.id) }}">הוספת גזירה</a>{% if i.key[:5] != 'hand:' and (i.cut_state == 'failed' or i.found and i.found.unread) %}<form method="post" action="{{ act }}"><input type="hidden" name="item" value="{{ i.id }}"><button class="secondary" name="action" value="again">לחפש שוב</button></form>{% endif %}</div>
<details><summary>עריכת הנוסח</summary><form method="post" action="{{ act }}"><input type="hidden" name="item" value="{{ i.id }}"><label>כותרת הסעיף<input name="title" maxlength="300" required value="{{ i.title }}"></label><label>מה לברר<textarea name="question" rows="3" maxlength="1000">{{ i.question }}</textarea></label><button class="primary" name="action" value="words">שמירה</button></form></details>{% endif %}</section>{% endfor %}
{% if edit %}<section class="ck-box"><h2>הוספת סעיף</h2>
{% if notes %}<p class="note">הערות שנמצאו בתוכן הקובץ ולא נכנסו למסמך:</p>{% for n in notes %}<form class="ck-acts" method="post" action="{{ act }}"><input type="hidden" name="issue" value="{{ n['id'] }}"><span style="flex:1 1 14rem">{{ n['text'] }}</span><button name="action" value="add_note">להוסיף</button></form>{% endfor %}{% endif %}
<details><summary>סעיף במילים שלי</summary><form method="post" action="{{ act }}"><label>כותרת הסעיף<input name="title" maxlength="300" required></label><label>מה לברר<textarea name="question" rows="3" maxlength="1000"></textarea></label><button class="primary" name="action" value="add">הוספה</button></form></details></section>{% endif %}</div>"""

WAIT_TPL = CSS + """<div class="ck"><p><a href="{{ url_for('plan_doc_view', doc_id=c.doc_id, check=c.id) }}">→ לדף התוכנית</a></p>
<section class="ck-box"><p class="ck-ask" role="status">מכינים את התגזירים מהתוכניות (<span id="n">{{ left }}</span> סעיפים). ה-PDF ייפתח כאן לבד כשיהיו מוכנים.</p>
<div class="ck-acts"><a class="btn" href="{{ url_for('check_pdf', site_id=s['id'], check_id=c.id, now=1) }}">להפיק עכשיו, בלי התגזירים שחסרים</a></div></section>
<script>(function(){function t(){fetch({{ url_for('check_state', site_id=s['id'], check_id=c.id)|tojson }},{credentials:'same-origin'}).then(function(r){return r.json()}).then(function(j){document.getElementById('n').textContent=j.left;if(!j.left)location.reload();else setTimeout(t,4000)}).catch(function(){setTimeout(t,15000)})}setTimeout(t,3000)})()</script></div>"""

FRAME_TPL = CSS + """<style>.fr{position:relative;height:min(68vh,44rem);border:1px solid var(--line);border-radius:12px;overflow:hidden}.fr iframe{width:100%;height:100%;border:0}
.fr i{position:absolute;inset:18% 12%;border:3px solid #D9730D;box-shadow:0 0 0 200vmax rgba(15,43,64,.35);pointer-events:none;border-radius:4px}</style>
<div class="ck"><p><a href="{{ back }}">→ חזרה למסמך</a></p><p><b>{{ i['title'] }}</b></p>
<form method="get"><label>מאיזה קובץ לגזור<select name="e" onchange="this.form.submit()">{% for x, name in files %}<option value="{{ x['id'] }}"{{ ' selected' if x['id'] == e['id'] }}>{{ name }}</option>{% endfor %}</select></label>{% if cut %}<input type="hidden" name="cut" value="{{ cut['id'] }}">{% endif %}<noscript><button>הצגה</button></noscript></form>
<p class="note">מזיזים ומגדילים את התוכנית עד שהמקום הנכון נמצא בתוך המסגרת.</p>
<div class="fr"><iframe id="sheet" src="{{ url_for('plan_sheet', edition_id=e['id'], bare=2) }}" title="{{ e['title'] }}"></iframe><i id="frame"></i></div>
<form method="post" id="go"><input type="hidden" name="e" value="{{ e['id'] }}"><input type="hidden" name="cut" value="{{ cut['id'] if cut }}">{% for k in 'pltrb' %}<input type="hidden" name="{{ k }}">{% endfor %}
<label>כיתוב מתחת לתמונה<input name="caption" maxlength="200" value="{{ cut['caption'] if cut }}" placeholder="למשל: תוכנית קומת מרתף"></label><div class="ck-acts"><button class="primary">לגזור</button><span id="tell" role="status"></span></div></form>
<script>(function(){var w=document.getElementById('sheet'),fr=document.getElementById('frame'),go=document.getElementById('go'),at={{ at|tojson }},n=0;
function box(){var a=w.getBoundingClientRect(),b=fr.getBoundingClientRect();return [b.left-a.left,b.top-a.top,b.right-a.left,b.bottom-a.top]}
function put(){var f=w.contentWindow;if(f&&f.sheetShow&&f.sheetShow(at,box()))return;if(n++<200)setTimeout(put,300)}if(at)put();
go.addEventListener('submit',function(ev){var f=w.contentWindow,r=f&&f.sheetWhere&&f.sheetWhere(box());if(!r){ev.preventDefault();document.getElementById('tell').textContent='התוכנית עוד לא מוכנה. רגע ולנסות שוב.';return}'pltrb'.split('').forEach(function(k){go.elements[k].value=r[k]})})})()</script></div>"""

SAID = {"open": "לאישור המפקח", "sent": "נשלח, ממתין לתשובה", "closed": "נסגר"}


def counted(i):
    """What was counted on the plans, in words."""
    f = i["found"]
    if not f or not f["looked"]:
        return ""
    return _counted(f) + (". לא נספרו: " + ", ".join(f["missed"]) if f.get("missed") else "")  # a count of some floors only is said to be one


def _counted(f):
    if not f["n"]:
        return "אין סימון"
    return f"{f['n']} ({', '.join(x['name'] + ': ' + str(x['n']) for x in f['plans'])})" if len(f["plans"]) > 1 else f"{_marks(f['n'])}, {f['plans'][0]['name']}"


def equal(i):
    """The plans hold as many marks as the table says, though the list's own key plan does not."""
    return bool(i["key"].startswith("qty:") and i["found"] and i["found"]["looked"] and i["facts"] and i["facts"][0][1] == _units(i["found"]["n"]))


def _doc(site_id, check_id):
    s = P._site(site_id)
    row = P.db().execute("SELECT * FROM check_docs WHERE id=? AND site_id=?", (check_id, site_id)).fetchone()
    return s, (row and _whole(row)) or abort(404)


def _manage(site_id):
    return P.can_manage(P.core.current_contact(), site_id)


def sees(site_id):
    """Whether the person may read the questions: who manages the plans, and a one-hour guest, who changes nothing."""
    return P.core.may_open(P.core.current_contact(), site_id, "check_view")


def checks_view(site_id):
    """The documents had a page of their own; they are a part of the plans page now."""
    P._site(site_id)
    return redirect(url_for("plans_view", site_id=site_id, show="ask", docs=request.args.get("show") if request.args.get("show") in dict(TABS) else None))


def ready(site_id):
    """The site's documents, with what was found since they were last looked at."""
    sync(site_id)
    me = P.core.current_contact()
    if _manage(site_id) and not (me is not None and me["is_guest"]):
        kick()  # a one-hour guest only looks: no reading starts on its visit
    return docs_of(site_id)


def listing(s, docs, b=0, trade=""):
    """The documents of the plans page, by what is to be done with them."""
    show = request.args.get("docs") if request.args.get("docs") in dict(TABS) else "open"
    more = _outside(s["id"])
    return Markup(render_template_string(LIST_TPL, s=s, more=len(more), more_docs=len({r["doc_id"] for r, _ in more}), docs=docs, show=show, tabs=TABS, said=SAID, manage=_manage(s["id"]), b=b, trade=trade,
                                         counts={k: sum(c["state"] == k for c in docs) for k, _ in TABS}))


def checks_gather(site_id):
    """Puts every remark that still waits into the documents, for the supervisor to choose from."""
    P._site(site_id)
    if not _manage(site_id):
        abort(403)
    n = sync(site_id, everything=True)
    if n:
        P.core.audit(site_id, "הערות נכנסו למסמכי בדיקה", f"{n} הערות")
        P.db().commit()
        kick()
    flash("אין הערות נוספות" if not n else "הערה אחת נכנסה למסמך" if n == 1 else f"{n} הערות נכנסו למסמכים")
    return redirect(url_for("plans_view", site_id=site_id, show="ask"))


def check_view(site_id, check_id):
    return redirect(url_for("plan_doc_view", doc_id=_doc(site_id, check_id)[1]["doc_id"], check=check_id))


def of_plan(p):
    """{html, left, keys (of the remarks it shows)}: what is asked about a plan, for its own page: the document asked for, else the last one. None when there is none."""
    site_id, manage = p["site_id"], _manage(p["site_id"])
    if not sees(site_id):
        return None
    sync(site_id)
    every = [x for x in map(_whole, P.db().execute("SELECT * FROM check_docs WHERE site_id=? AND doc_id=? ORDER BY id DESC", (site_id, p["id"])).fetchall()) if x and x["items"]]
    c = next((x for x in every if x["id"] == request.args.get("check", type=int)), next((x for x in every if x["state"] != "closed"), every[0] if every else None))
    if c is None:
        return None
    check_id = c["id"]
    s, c = _doc(site_id, check_id)
    if any(i["cut_state"] == "new" for i in c["items"]) and manage:
        kick(check_id)
        s, c = _doc(site_id, check_id)
    notes = [n for n in P.db().execute("""SELECT * FROM plan_issues i WHERE doc_id=? AND status='note' AND NOT EXISTS (SELECT 1 FROM check_items x WHERE x.doc_id=i.doc_id AND x.key=i.key)
                                          ORDER BY id""", (c["doc_id"],)) if not R.about_version(n["key"], n["text"])] if manage else []
    html = render_template_string(DOC_TPL, s=s, c=c, manage=manage, edit=manage and not c["sent_at"], said=SAID, notes=notes, counted=counted, equal=equal, others=[x for x in every if x["id"] != check_id],
                                  working=any(i["cut_state"] == "new" for i in c["items"]), act=url_for("check_act", site_id=site_id, check_id=check_id), today=dt.date.today().isoformat())
    return {"html": Markup(html), "keys": {i["key"] for i in c["items"] if manage or i["included"]}, "left": sum(x["left"] for x in every if x["state"] != "closed")}


def check_state(site_id, check_id):
    _doc(site_id, check_id)
    if _manage(site_id):
        kick(check_id)
    return jsonify(left=P.db().execute("SELECT COUNT(*) FROM check_items WHERE check_id=? AND cut_state='new'", (check_id,)).fetchone()[0])


def _drop(site_id, cut):
    P.db().execute("DELETE FROM check_cuts WHERE id=?", (cut["id"],))
    _erase(site_id, cut)


def _erase(site_id, cut):
    try:
        os.remove(os.path.join(_folder(site_id), cut["file"]))
    except OSError:
        pass


def check_act(site_id, check_id):
    s, c = _doc(site_id, check_id)
    if not _manage(site_id):
        abort(403)
    d, form, action, at = P.db(), request.form, request.form.get("action"), ""
    i = next((x for x in c["items"] if x["id"] == form.get("item", type=int)), None)
    words = lambda k, most: "\n".join(R.clean(x) for x in (form.get(k) or "").splitlines()).strip()[:most]
    if action in ("leave", "take", "words", "drop_cut", "again", "add", "add_note", "sent") and c["sent_at"]:
        abort(400)  # what was sent stays as it was sent
    if action in ("leave", "take", "words", "drop_cut", "again", "answer") and i is None:
        abort(404)
    if action in ("leave", "take"):
        d.execute("UPDATE check_items SET included=? WHERE id=?", (int(action == "take"), i["id"]))
    elif action == "words":
        d.execute("UPDATE check_items SET title=?, question=? WHERE id=?", (words("title", 300) or i["title"], words("question", 1000), i["id"]))
    elif action == "drop_cut":
        _drop(site_id, next((x for x in i["cuts"] if x["id"] == form.get("cut", type=int)), None) or abort(404))
    elif action == "again":
        d.execute("UPDATE check_items SET cut_state='new', cut_tries=0 WHERE id=?", (i["id"],))
        _heavy.clear()
    elif action == "add":
        title = words("title", 300) or abort(400)
        d.execute("INSERT INTO check_items(check_id, doc_id, key, title, question, cut_state) VALUES (?,?,?,?,?,'none')", (check_id, c["doc_id"], "hand:" + uuid.uuid4().hex[:12], title, words("question", 1000)))
    elif action == "add_note":
        n = d.execute("SELECT * FROM plan_issues WHERE id=? AND doc_id=? AND status='note'", (form.get("issue", type=int), c["doc_id"])).fetchone() or abort(404)
        _add(check_id, n, P.edition_fields(d.execute("SELECT * FROM plan_editions WHERE id=?", (n["edition_id"],)).fetchone()))
    elif action == "sent":
        to, day = words("to_name", 120), form.get("day") or ""
        if not to or not re.fullmatch(r"\d{4}-\d\d-\d\d", day) or not c["going"]:
            abort(400)
        d.execute("UPDATE check_docs SET to_name=? WHERE id=?", (to, check_id))
        data, name = _pdf(s, _doc(site_id, check_id)[1], day), uuid.uuid4().hex + ".pdf"
        os.makedirs(_folder(site_id), exist_ok=True)
        with open(os.path.join(_folder(site_id), name), "wb") as fh:
            fh.write(data)
        d.execute("UPDATE check_docs SET sent_at=?, sent_by=?, sent_file=? WHERE id=?", (day, P._who(P.core.current_contact()), name, check_id))
        P.core.audit(site_id, "מסמך בדיקה סומן כנשלח", f"{c['title']}, אל {to}")
        flash("נרשם שהמסמך נשלח. הוא מחכה עכשיו לתשובות")
    elif action == "unsent":
        if not c["sent_at"]:
            abort(400)
        d.execute("UPDATE check_docs SET sent_at=NULL, sent_by=NULL, sent_file=NULL WHERE id=?", (check_id,))
        P.core.audit(site_id, "בוטל סימון שליחה של מסמך בדיקה", c["title"])
    elif action == "answer":
        text = words("answer", 1000)
        d.execute("UPDATE check_items SET answer=?, answered_at=?, answered_by=? WHERE id=?", (text or None, P._now() if text else None, P._who(P.core.current_contact()) if text else None, i["id"]))
        issue = d.execute("SELECT task_id FROM plan_issues WHERE doc_id=? AND key=? AND task_id IS NOT NULL ORDER BY id DESC LIMIT 1", (c["doc_id"], i["key"])).fetchone()
        t = P._task_of(issue[0]) if issue and text else None
        if t is not None:
            P.core.log_task_status(t["id"], "נרשמה תשובה בדף התוכנית", f"{i['title']}: {text}")
        note = i["note"] and text  # an answer to a remark that waits for the supervisor is the supervisor's decision on it
        if note:
            P.approve_note(i["note"], text[:300])
        _all_answered(c["doc_id"])
        P.core.audit(site_id, "תשובה במסמך בדיקה", f"{c['title']}, {i['title']}: {text or 'נמחקה'}")
    else:
        abort(400)
    d.commit()
    if i is not None:
        at = f"#i{i['id']}"
    return redirect(url_for("plan_doc_view", doc_id=c["doc_id"], check=check_id) + at)


def _all_answered(doc_id):
    """The task of a plan whose questions were all answered waits for a person to approve its closing; it is not closed by itself."""
    d, open_ = P.db(), {}
    for r in d.execute("""SELECT i.task_id, EXISTS (SELECT 1 FROM check_items c WHERE c.doc_id=i.doc_id AND c.key=i.key AND c.answer IS NOT NULL) a FROM plan_issues i
                          WHERE i.task_id IN (SELECT task_id FROM plan_issues WHERE doc_id=?) AND i.status='open'""", (doc_id,)):
        t = P._task_of(r["task_id"])
        if t is not None and t["status"] not in P.core.CLOSED_STATUSES:
            open_[t["id"]] = open_.get(t["id"], True) and bool(r["a"])
    for tid, done in open_.items():
        if done:
            d.execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,NULL,?)", (tid, P._now()))
        else:
            d.execute("DELETE FROM task_closure_pending WHERE task_id=? AND meeting_id IS NULL", (tid,))


def check_cut_image(site_id, check_id, cut_id):
    P._site(site_id)
    x = P.db().execute("""SELECT x.file FROM check_cuts x JOIN check_items i ON i.id=x.item_id JOIN check_docs c ON c.id=i.check_id
                          WHERE x.id=? AND c.id=? AND c.site_id=?""", (cut_id, check_id, site_id)).fetchone() or abort(404)
    resp = send_from_directory(_folder(site_id), x[0], mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


def _pdf(s, c, day=""):
    import check_pdf as printed
    asked = c["going"] if c["sent_at"] else [i for i in c["going"] if not i["settled"]] or c["going"]  # what was answered before it is sent is not asked
    against = P.db().execute(f"""SELECT DISTINCT e.id, p.title, e.edition, e.edition_date FROM check_cuts x JOIN plan_editions e ON e.id=x.edition_id JOIN plan_docs p ON p.id=e.doc_id
                                 WHERE e.doc_id<>? AND x.item_id IN ({','.join('?' * len(asked))}) ORDER BY p.level, e.id""", (c["doc_id"], *[i["id"] for i in asked])).fetchall()
    items = [{"title": i["title"], "facts": [x for x in i["facts"] if x[1]] + ([("סימונים בתוכניות", counted(i))] if counted(i) else []), "question": i["question"],
              "cuts": [(os.path.join(_folder(s["id"]), x["file"]), x["w"], x["h"], x["caption"]) for x in i["cuts"]]} for i in asked]
    return printed.build(c["title"], s["name"], c["to_name"], c["title"] + (f", {c['about']}" if c["about"] else ""),
                         [t["title"] + "".join(f", {x}" for x in (f"מהדורה {t['edition']}" if t["edition"] else "", R._heb(t["edition_date"] or "")) if x) for t in against],
                         items, R._heb(day or dt.date.today().isoformat()), draft=not day)


def check_pdf(site_id, check_id):
    s, c = _doc(site_id, check_id)
    if not c["going"]:
        abort(404)
    name = f"מסמך בדיקה - {c['title']}.pdf"
    path = os.path.join(_folder(site_id), c["sent_file"]) if c["sent_file"] else ""
    if path and os.path.exists(path):
        with open(path, "rb") as fh:
            data = fh.read()
    elif not c["sent_at"] and not request.args.get("now") and _manage(site_id) and any(i["cut_state"] == "new" for i in c["going"]):
        kick(check_id)
        s, c = _doc(site_id, check_id)
        if any(i["cut_state"] == "new" for i in c["going"]):
            return P.core.page("מסמך בדיקה: " + c["title"], WAIT_TPL, s=s, c=c, left=sum(i["cut_state"] == "new" for i in c["items"]))
        data = _pdf(s, c)
    else:
        data = _pdf(s, c, (c["sent_at"] or "")[:10])
    resp = Response(data, mimetype="application/pdf")
    resp.headers["Content-Disposition"] = f"inline; filename*=UTF-8''{quote(name, safe='')}"
    return resp


def check_frame(site_id, check_id, item_id):
    """A cutting by hand: the plan moves under a frame, and what is inside the frame is cut."""
    s, c = _doc(site_id, check_id)
    if not _manage(site_id):
        abort(403)
    i = next((x for x in c["items"] if x["id"] == item_id), None) or abort(404)
    if c["sent_at"]:
        abort(400)
    d, src = P.db(), request.form if request.method == "POST" else request.args
    cut = next((x for x in i["cuts"] if x["id"] == src.get("cut", type=int)), None)
    files = [(c["edition"], f"{c['plan']['kind'] or 'הקובץ'} עצמה: {c['title']}" if c["plan"]["kind"] == "רשימה" else c["title"])] if c["edition"]["ext"] == ".pdf" and c["edition"]["sha256"] else []
    names = {b["id"]: b["name"] for b in P.buildings(site_id)}
    for p in d.execute("SELECT * FROM plan_docs WHERE site_id=? AND cancelled_at IS NULL AND id<>? ORDER BY (building_id IS ?) DESC, (discipline IS ?) DESC, level, title",
                       (site_id, c["doc_id"], c["plan"]["building_id"], c["plan"]["discipline"])):
        e = _edition_now(p["id"])
        if e is not None and e["ext"] == ".pdf" and e["sha256"]:
            files.append((e, " · ".join(x for x in (p["title"], names.get(p["building_id"], "") if len(names) > 1 else "", p["discipline"]) if x)))
    want = src.get("e", type=int) or (cut and cut["edition_id"])
    if cut and cut["edition_id"] not in {x["id"] for x, _ in files}:
        old = d.execute("SELECT * FROM plan_editions WHERE id=? AND site_id=?", (cut["edition_id"], site_id)).fetchone()
        files += [(old, f"{old['title']}, מהדורה קודמת")] if old else []
    if not files:
        flash("אין כאן קובץ PDF שאפשר לגזור ממנו")
        return redirect(url_for("plan_doc_view", doc_id=c["doc_id"], check=check_id))
    e, name = next((x for x in files if x[0]["id"] == want), files[0])
    back = url_for("plan_doc_view", doc_id=c["doc_id"], check=check_id) + f"#i{item_id}"
    if request.method == "POST":
        page, box = src.get("p", type=int), [src.get(k, type=float) for k in "ltrb"]
        if want != e["id"] or page is None or not 0 <= page < 500 or any(x is None or x != x for x in box):
            abort(400)
        box = [min(max(x, 0), 1) for x in box]
        said = R.clean(src.get("caption"))[:200] or name[:200]
        rows = []
        try:
            if box[2] - box[0] < .001 or box[3] - box[1] < .001:
                raise C.NotDone("nothing in the frame")
            data = P.edition_bytes(e)
            if data is None or not _keep(site_id, item_id, e, [(page, box, said, {"by_hand": True})], data, rows):
                raise C.NotDone("no picture")
            _write(rows)
            if cut:
                _drop(site_id, cut)
            d.commit()
            return redirect(back)
        except plan_reader.ServerBusy:
            flash("השרת עסוק עכשיו. אפשר לנסות שוב בעוד רגע")
        except Exception:
            d.rollback()
            P.core.app.logger.exception("a frame of edition %s was not cut", e["id"])
            flash("הגזירה לא הצליחה. כדאי לבדוק שהמסגרת מעל התוכנית ולנסות שוב")
        return redirect(url_for("check_frame", site_id=site_id, check_id=check_id, item_id=item_id, e=e["id"], cut=cut and cut["id"]))
    at = {"p": cut["page"], "box": json.loads(cut["box"])} if cut and cut["edition_id"] == e["id"] else None
    return P.core.page("שינוי הגזירה" if cut else "הוספת גזירה", FRAME_TPL, s=s, c=c, i=i, cut=cut, files=files, e=e, at=at, back=back)


def add_routes(app):
    base = "/sites/<int:site_id>/checks"
    for rule, view, methods in ((base, checks_view, ["GET"]), (base + "/gather", checks_gather, ["POST"]), (base + "/<int:check_id>", check_view, ["GET"]), (base + "/<int:check_id>/act", check_act, ["POST"]),
                                (base + "/<int:check_id>/state", check_state, ["GET"]), (base + "/<int:check_id>/file.pdf", check_pdf, ["GET"]),
                                (base + "/<int:check_id>/cuts/<int:cut_id>", check_cut_image, ["GET"]), (base + "/<int:check_id>/items/<int:item_id>/frame", check_frame, ["GET", "POST"])):
        app.add_url_rule(rule, view.__name__, view, methods=methods)

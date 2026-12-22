"""The decision inbox: every decision about a site's open tasks, in three groups, each row with a suggestion.

Pure functions over the database connection, so the page, 'accept all' and the tests share one reading.
The functions of app.py it needs (the queue reader, the heading finder) are passed in."""
import re

from protocol_parser import looks_like_heading

OPEN_EXCLUDED = ("בוצע", "לידיעה", "בוטלה", "החלטה")  # a decision is a closed record, it needs no one responsible
# a row that reports something already approved or decided ('אושר חריג', 'הקונסטרוקטור אישר'), with a prefix letter
_APPROVAL = re.compile(r"(?<![א-ת])[ושהכלב]?(אושר|אושרה|אושרו|אישר|אישרה|אישרו|מאושר|מאושרת|מאושרים|מאושרות|נדחה|נדחתה|נדחו|הוחלט)(?![א-ת])")


def record_kind(text, target):
    """'decision' or 'info' when the row records rather than asks for work, else None."""
    target = target or ""
    if "לידיעה" in target:
        return "info"
    if "החלטה" in target or _APPROVAL.search(text or ""):
        return "decision"
    return None
GONE_KEEP_STATUSES = ("מעקב", "שוטף", "לטיפול בהמשך")  # as app.GONE_KEEP_STATUSES


def _ddmmyy(iso):
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", iso or "")
    return f"{m.group(3)}.{m.group(2)}.{m.group(1)[2:]}" if m else ""


def _name(c):
    return f"{(c['first_name'] or '').strip()} {(c['last_name'] or '').strip()}".strip()


def match_contact(db, site_id, raw_name):
    """The one contact of the site the written name points to, or None when none or several fit.
    Full name first; then first name with the last name's initial ('מאיר ק...'); then a first name that only one person has."""
    raw = " ".join(re.sub(r"[.…]+", " ", raw_name or "").split())
    if not raw:
        return None
    people = db.execute(
        """SELECT DISTINCT c.id, c.first_name, c.last_name FROM memberships m JOIN contacts c ON c.id = m.contact_id
           WHERE m.site_id=? AND COALESCE(c.is_guest, 0)=0""", (site_id,)).fetchall()
    full = [c["id"] for c in people if _name(c) and _name(c) in raw]
    if full:
        return full[0] if len(set(full)) == 1 else None
    words = raw.split()
    firsts = [c for c in people if (c["first_name"] or "").strip() == words[0]]
    if len(words) > 1:
        firsts = [c for c in firsts if (c["last_name"] or "").strip().startswith(words[1][:1])]
    return firsts[0]["id"] if len(firsts) == 1 else None


def _all_rows(db, site_id, queue_items, heading_tasks):
    """Every open decision of the site, each row with the meeting it came from (for the filter)."""
    meeting_of_queue = {r["id"]: r["meeting_id"] for r in db.execute(
        "SELECT id, meeting_id FROM admin_queue WHERE site_id=? AND status='פתוח'", (site_id,)).fetchall()}
    dates = {r["id"]: r["meeting_date"] for r in db.execute(
        "SELECT id, meeting_date FROM meetings WHERE site_id=?", (site_id,)).fetchall()}
    new, gone, who = [], [], []
    for q in queue_items(site_id):
        f = q["found"]
        kind = record_kind(q["task"], q.get("target"))
        if looks_like_heading(q["task"]):
            s = {"action": "drop", "label": "לא משימה", "value": None}
            hint = "נראית ככותרת של פרק"
        elif kind:
            s = {"action": kind, "label": "החלטה" if kind == "decision" else "לידיעה", "value": None}
            hint = ("מתעדת אישור או החלטה שכבר ניתנו" if kind == "decision" else "כתוב בה לידיעה") + ": תישמר סגורה תחת הנושא"
        elif f and f["sure"]:
            s = {"action": "same", "label": "זו הקיימת", "value": f["task_id"]}
            hint = f'דומה ל־{_ddmmyy(f["day"]) or f["public_no"]} "{f["text"][:70]}" ({f["share"]}%)'
        else:
            s = {"action": "new", "label": "משימה חדשה", "value": None}
            hint = (f'דומה בחלקו ל"{f["text"][:70]}" ({f["share"]}%)' if f else "לא נמצאה משימה דומה")
        mid = meeting_of_queue.get(q["id"])
        new.append({"kind": "queue", "id": q["id"], "task_id": None, "date": _ddmmyy(dates.get(mid)),
                    "topic": q["topic"], "text": q["task"], "hint": hint, "suggest": s, "tags": [],
                    "raw_name": "", "meeting_id": mid})
    heads = {h["id"] for h in heading_tasks(site_id)}
    tasks = {t["id"]: t for t in db.execute(
        f"""SELECT * FROM tasks WHERE site_id=? AND status NOT IN ({",".join("?" * len(OPEN_EXCLUDED))})""",
        (site_id, *OPEN_EXCLUDED)).fetchall()}
    confirmed = {r[0] for r in db.execute(
        "SELECT DISTINCT a.task_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id WHERE t.site_id=? AND a.confirmed=1",
        (site_id,)).fetchall()}
    pending = {}
    for r in db.execute("""SELECT a.task_id, a.contact_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id
                           WHERE t.site_id=? AND a.confirmed=0""", (site_id,)).fetchall():
        pending.setdefault(r["task_id"], []).append(r["contact_id"])
    names = {r["id"]: _name(r) for r in db.execute("SELECT id, first_name, last_name FROM contacts").fetchall()}

    def task_row(t, kind, suggest, hint, tags, meeting_id):
        return {"kind": kind, "id": t["id"], "task_id": t["id"], "date": _ddmmyy(t["public_no"]),
                "topic": t["topic"] or "", "text": t["text"] or "", "hint": hint, "suggest": suggest, "tags": tags,
                "raw_name": t["assignee_text"] or "", "meeting_id": meeting_id}

    for tid in sorted(heads & set(tasks)):
        new.append(task_row(tasks[tid], "heading", {"action": "heading", "label": "לא משימה", "value": None},
                            "נראית ככותרת של פרק", [], tasks[tid]["last_meeting_id"]))
    gone_ids = set()
    for r in db.execute("""SELECT p.task_id, p.meeting_id FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id
                           WHERE t.site_id=? ORDER BY t.public_no""", (site_id,)).fetchall():
        t = tasks.get(r["task_id"])
        if t is None or t["id"] in heads:
            continue
        gone_ids.add(t["id"])
        tags = ["נעלמה"] + ([] if t["id"] in confirmed else ["בלי אחראי"])
        ongoing = t["status"] in GONE_KEEP_STATUSES  # follow-up / ongoing / deferred: dropping out is not done
        suggest = {"action": "keep", "label": "פתוחה", "value": None} if ongoing else {"action": "done", "label": "בוצע", "value": None}
        gone.append(task_row(t, "gone", suggest,
                             "", tags, r["meeting_id"]))  # the group's header already says why
    for t in sorted(tasks.values(), key=lambda t: t["public_no"]):
        if t["id"] in confirmed or t["id"] in heads or t["id"] in gone_ids:
            continue
        cid = match_contact(db, site_id, t["assignee_text"])
        if cid is None and len(pending.get(t["id"], [])) == 1:
            cid = pending[t["id"]][0]
        s = {"action": "assign", "label": names.get(cid, ""), "value": cid} if cid else None
        hint = f'בפרוטוקול: "{t["assignee_text"]}"' if (t["assignee_text"] or "").strip() else "לא נכתב אחראי בפרוטוקול"
        who.append(task_row(t, "who", s, hint, ["בלי אחראי"], t["last_meeting_id"]))
    return new, gone, who, dates


def build_inbox(db, site_id, meeting_id, queue_items, heading_tasks):
    """The three groups, of one meeting (meeting_id) or of all (None), and the meetings that have open rows."""
    new, gone, who, dates = _all_rows(db, site_id, queue_items, heading_tasks)
    counts = {}
    for r in new + gone + who:
        if r["meeting_id"]:
            counts[r["meeting_id"]] = counts.get(r["meeting_id"], 0) + 1
    meetings = sorted(({"id": m, "date": _ddmmyy(dates.get(m)), "open": n} for m, n in counts.items()),
                      key=lambda x: (dates.get(x["id"]) or "", x["id"]), reverse=True)
    pick = (lambda rows: [r for r in rows if r["meeting_id"] == meeting_id]) if meeting_id else (lambda rows: rows)
    new, gone, who = pick(new), pick(gone), pick(who)
    return {"new": new, "gone": gone, "who": who, "meetings": meetings, "meeting_id": meeting_id,
            "total": len(new) + len(gone) + len(who)}


def default_meeting(db, site_id, queue_items=None, heading_tasks=None):
    """The newest meeting of the site that still has open rows, or None."""
    if queue_items is None:
        import app as _app  # the page passes them in; a bare call (tests, scripts) uses the app's own
        queue_items, heading_tasks = _app._queue_items, _app.heading_tasks
    meetings = build_inbox(db, site_id, None, queue_items, heading_tasks)["meetings"]
    return meetings[0]["id"] if meetings else None

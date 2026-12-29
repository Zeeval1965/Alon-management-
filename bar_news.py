"""What is new on each page of the main bar since a person last opened it: the red number on the page's name in the bar, and
the list at the top of the page itself. What a person did themselves is no news to them."""
import datetime as dt
import json

from flask import g, has_request_context, render_template_string, request, url_for

import plan_docs as P

core = None  # the application's module, given by register()

SCHEMA = """
CREATE TABLE IF NOT EXISTS bar_visits (  -- when each person last opened a page of the main bar, and up to where things had come
  site_id INTEGER NOT NULL, contact_id INTEGER NOT NULL, page TEXT NOT NULL, mark TEXT NOT NULL, prev TEXT NOT NULL,
  PRIMARY KEY(site_id, contact_id, page)
);
"""
PAGES = ("site_today", "site_search", "plans_view", "protocol_desk", "recipient_file", "site_payments")
VISIT_MINUTES = 30  # openings within this time are one visit: what was new when it began stays marked
DAYS_AT_FIRST = 7   # whoever never opened the plans since this was added sees what came in the last week
INDEXED = ("החלטה", "לידיעה")  # these are shown in the decisions index, all the rest among the tasks


def register(module):
    global core
    core = module


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _mark_now():
    """Up to where things have come. Tasks and files carry no hour of arrival, so the last number of each table stands for it."""
    last = lambda table: P.db().execute(f"SELECT COALESCE(MAX(id),0) FROM {table}").fetchone()[0]
    return {"at": _now(), **{t: last(t) for t in ("tasks", "task_status_log", "task_comments", "meetings", "mail_review")}}


def _name(me):
    return f"{me['first_name'] or ''} {me['last_name'] or ''}".strip() or me["email"]


def _task_filter(site_id, me):
    """(condition, arguments): those who run the site hear of every task, anyone else of their own only."""
    if core.is_task_manager(me, site_id):
        return "t.site_id=? AND t.merged_into IS NULL", [site_id]
    return "t.site_id=? AND t.merged_into IS NULL AND EXISTS (SELECT 1 FROM task_assignments a WHERE a.task_id=t.id AND a.contact_id=?)", [site_id, me["id"]]


def _task_rows(site_id, me, mark, indexed):
    """New tasks, statuses that someone changed and comments that someone wrote, one line for each task. A task that is done or
    cancelled asks for nothing more and leaves the list, whoever closed it (a rule of the user)."""
    where, args = _task_filter(site_id, me)
    names = INDEXED if indexed else (*INDEXED, *core.CLOSED_STATUSES)
    kind = f"COALESCE(t.status,'') {'IN' if indexed else 'NOT IN'} ({','.join('?' * len(names))})"
    d, mine, out = P.db(), _name(me), {}
    for t in d.execute(f"""SELECT t.*, (SELECT l.changed_by FROM task_status_log l WHERE l.task_id=t.id ORDER BY l.id LIMIT 1) opener
                           FROM tasks t WHERE t.id>? AND {where} AND {kind}""", (mark["tasks"], *args, *names)):
        if t["opener"] != mine:
            out[t["id"]] = (t, "חדש" if indexed else "משימה חדשה")
    for t in d.execute(f"""SELECT t.* FROM tasks t WHERE t.id<=? AND {where} AND {kind} AND EXISTS
                           (SELECT 1 FROM task_status_log l WHERE l.task_id=t.id AND l.id>? AND COALESCE(l.changed_by,'')<>?)""",
                       (mark["tasks"], *args, *names, mark["task_status_log"], mine)):
        out[t["id"]] = (t, t["status"] or "")
    for t in d.execute(f"""SELECT t.* FROM tasks t WHERE {where} AND {kind} AND EXISTS
                           (SELECT 1 FROM task_comments c WHERE c.task_id=t.id AND c.id>? AND c.contact_id IS NOT ?)""",
                       (*args, *names, mark["task_comments"], me["id"])):
        out.setdefault(t["id"], (t, "הערה חדשה"))
    return [_task_row(t, what) for _i, (t, what) in sorted(out.items(), reverse=True) if _i not in P.check_docs.only_in_plans(site_id)]


def _task_row(t, what):
    return {"title": t["text"] or "", "sub": t["topic"] or "", "what": what, "css": "wait", "url": url_for("task_view", task_id=t["id"])}


def _today_rows(site_id, me, mark):
    """Open tasks whose date came since then: the target passed, or the day to look at them again arrived."""
    where, args = _task_filter(site_id, me)
    since, today = mark["at"][:10], dt.date.today().isoformat()
    closed = (*core.CLOSED_STATUSES, "לידיעה")
    rows = P.db().execute(f"""SELECT t.*, (t.target_date>=? AND t.target_date<?) late FROM tasks t WHERE {where}
                              AND COALESCE(t.status,'') NOT IN ({','.join('?' * len(closed))})
                              AND ((t.target_date>=? AND t.target_date<?) OR (t.follow_up_date>? AND t.follow_up_date<=?)) ORDER BY t.id DESC""",
                          (since, today, *args, *closed, since, today, since, today))
    return [_task_row(t, "עבר היעד" if t["late"] else "הגיע מועד התזכורת") for t in core.outside_plans(site_id, rows)]


def _protocol_rows(site_id, me, mark):
    d, url = P.db(), url_for("protocol_desk", site_id=site_id)
    drafts = d.execute("SELECT title, source_name, kind FROM meetings WHERE site_id=? AND id>? AND status!='published' ORDER BY id DESC", (site_id, mark["meetings"])).fetchall()
    held = d.execute("SELECT filename, reason FROM mail_review WHERE site_id=? AND id>? AND status='ממתין' ORDER BY id DESC", (site_id, mark["mail_review"])).fetchall()
    return [{"title": r["title"] or r["source_name"] or "פרוטוקול", "sub": r["kind"] or "", "what": "מחכה לאישור", "css": "wait", "url": url} for r in drafts] \
        + [{"title": r["filename"] or "קובץ", "sub": r["reason"] or "", "what": "חסר משהו", "css": "check", "url": url} for r in held]


def _money_rows(site_id, me, mark):
    return [{"title": f"חשבון {r['invoice_no']}, {r['month'][5:]}/{r['month'][:4]}", "sub": "", "what": "חשבון חדש", "css": "new", "url": url_for("site_payments", site_id=site_id)}
            for r in P.db().execute("SELECT * FROM invoices WHERE site_id=? AND created_at>? ORDER BY invoice_no DESC", (site_id, mark["at"]))]


def _rows(page, site_id, me, mark):
    if page == "plans_view":
        return P.news(site_id, me, mark["at"])
    if page in ("site_search", "recipient_file"):
        joined = page == "site_search" and core.may_open(me, site_id, "recipient_file")
        return _task_rows(site_id, me, mark, page == "recipient_file") + (_task_rows(site_id, me, mark, True) if joined else [])
    return {"site_today": _today_rows, "protocol_desk": _protocol_rows, "site_payments": _money_rows}[page](site_id, me, mark)


def _page_of(endpoint, site_id, me):
    """The decisions index is a tab of the tasks page, so both have one mark; whoever has no tasks page has it alone."""
    return "site_search" if endpoint == "recipient_file" and core.may_open(me, site_id, "site_search") else endpoint


def fresh(page, site_id, me):
    """What is new on a page for a person. The page that is open now counts as seen from this moment, and what was new when
    the visit began is still returned for it. Worked out once in a request."""
    if me is None or me["is_guest"] or page not in PAGES:
        return []
    page = _page_of(page, site_id, me)
    kept = g.setdefault("_bar_news", {})
    if (page, site_id) in kept:
        return kept[page, site_id]
    d, opened = P.db(), request.method == "GET" and _page_of(request.endpoint, site_id, me) == page
    r = d.execute("SELECT mark, prev FROM bar_visits WHERE site_id=? AND contact_id=? AND page=?", (site_id, me["id"], page)).fetchone()
    now = _mark_now() if r is None or opened else None
    if r is None:  # the first time: from here on, and in the plans the last week too
        since = {**now, "at": (dt.datetime.now() - dt.timedelta(days=DAYS_AT_FIRST)).isoformat(timespec="seconds")} if page == "plans_view" else now
    else:
        since, prev = json.loads(r["mark"]), json.loads(r["prev"])
        if opened and since["at"] >= (dt.datetime.now() - dt.timedelta(minutes=VISIT_MINUTES)).isoformat(timespec="seconds"):
            since = prev  # still the same visit
    if r is None or opened:
        d.execute("INSERT OR REPLACE INTO bar_visits(site_id, contact_id, page, mark, prev) VALUES (?,?,?,?,?)",
                  (site_id, me["id"], page, json.dumps(now if opened else since), json.dumps(since)))
        d.commit()
    kept[page, site_id] = _rows(page, site_id, me, since)
    return kept[page, site_id]


def count(page, site_id, me):
    """The number on the page's name in the bar; none on the page that is open now."""
    n = len(fresh(page, site_id, me))
    return 0 if me and _page_of(request.endpoint, site_id, me) == _page_of(page, site_id, me) else n


BOX = """{% macro row(x) %}<li><a href="{{ x.url }}"><b>{{ x.title|truncate(140) }}</b></a> <span class="nw">{{ x.what }}</span>{% if x.sub %}<br><small>{{ x.sub }}</small>{% endif %}{% if x.among %}<br><a class="nwin" href="{{ x.among.url }}">{{ x.among.words }}</a>{% endif %}</li>{% endmacro %}
<section class="newsbox" aria-label="עדכונים חדשים"><h2>חדש מאז הכניסה הקודמת <span class="navcnt news">{{ rows|length }}</span></h2>
<ul>{% for x in rows[:3] %}{{ row(x) }}{% endfor %}</ul>{% if rows|length > 3 %}<details><summary>עוד {{ rows|length - 3 }}</summary><ul>{% for x in rows[3:60] %}{{ row(x) }}{% endfor %}</ul></details>{% endif %}</section>"""


def box():
    """The list at the top of an opened page of the bar, or nothing. A page opened on a filter or a search shows only that."""
    if not has_request_context() or request.method != "GET" or request.endpoint not in PAGES or request.args.to_dict() not in ({}, {"part": "plans"}):
        return ""
    rows = fresh(request.endpoint, (request.view_args or {}).get("site_id"), core.current_contact())
    return render_template_string(BOX, rows=rows) if rows else ""

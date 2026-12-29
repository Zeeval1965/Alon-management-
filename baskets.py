"""Baskets: tasks about one thing (ג'קוזי), written by different people in different protocols, under one main heading
(the user, 2026-12-27). Each task is a branch of its own, with its own responsible, target and state; under a branch
stand its protocol dates and the other tasks with the same wording. A basket stays until every task in it is closed.

Nothing is merged and nothing is stored but a manager's own choice (tasks.basket_set): a name, or "-" for a task that
belongs to no basket. The rest follows from the tasks each time a page is shown:
  - what a task is about: a name from SUBJECTS, or one a manager gave on this site, that its topic or opening words
    mention. A task that mentions two goes with the first one: the next is usually only an item in a list;
  - who is in the basket: the open tasks, and the closed ones that were open together with them.
"""
import re
from collections import Counter

from flask import abort, flash, has_request_context, g, redirect, request, url_for

import task_hygiene

core = None  # app.py, set by register()
NONE = "-"       # a manager took the task out of every basket
OPENING = 14     # the subject is told in the opening words; a word further on is only mentioned in passing
SAME_WORDING = 0.6

# Things, not trades: a trade ("חשמל") gathers half the site. Each name with the ways it is written, without geresh.
SUBJECTS = [
    ("ג'קוזי", ("גקוזי", "גאקוזי", "קוזי")), ("פרגולה", ("פרגולה", "פרגולות")), ("סקילייט", ("סקילייט", "סקיילייט")),
    ("שחרור עשן", ("שחרור עשן", "שיחרור עשן")), ("לוביים", ("לובי", "לוביים", "לובאים", "לובים")),
    ("מעלית", ("מעלית", "מעליות", "מעלון")), ("גנרטור", ("גנרטור",)), ("מפריד שומן", ("מפריד שומן",)),
    ("היתר שינויים", ("היתר שינויים",)), ("נגרות שימור", ("נגרות שימור",)), ("גגונים", ("גגון", "גגונים")),
    ("אינטרקום", ("אינטרקום",)), ("ספרינקלרים", ("ספרינקלר", "ספרינקלרים", "מתזים")), ("בריכה", ("בריכה", "בריכת")),
    ("לוחות חשמל", ("לוח חשמל", "לוחות חשמל")), ("מעקות", ("מעקה", "מעקות")), ("מאגר מים", ("מאגר מים", "מאגרי מים")),
    ("עגורן", ("עגורן",)), ("פיר אשפה", ("פיר אשפה", "חדר אשפה", "דלת אשפה")), ("גוונים", ("גוון", "גוונים", "גווני")),
    ("בטון חשוף", ("בטון חשוף",)), ("חלון לדוגמה", ("חלון לדוגמה", "חלון דוגמה")), ("מלונית", ("מלונית",)),
]


def plain(text):
    """The words alone: no geresh or quotes ("ג'קוזי" and "גקוזי" are one), no punctuation."""
    text = re.sub(r"[\"'`׳״’‘]", "", (text or "").lower())
    return " ".join(re.findall(r"[^\W_]+", text))


def _finder(subjects):
    """The one pattern for every way of writing, longest first, after up to two prefix letters ("ולגקוזי")."""
    names = {plain(w): name for name, words in subjects for w in (*words, name)}
    names.pop("", None)
    alts = "|".join(re.escape(w) for w in sorted(names, key=len, reverse=True))
    return re.compile(rf"(?<!\S)[והבלמשכ]{{0,2}}({alts})(?!\S)"), names


def known_name(name):
    """The name as the basket is called: a typed "גקוזי" is the basket ג'קוזי."""
    name = re.sub(r"\s+", " ", (name or "").strip())
    return _finder(SUBJECTS)[1].get(plain(name), name)


def subjects_of(tasks, skip=lambda t: False):
    """task id -> the subject it goes under, or None. tasks: rows with id, topic, text, basket_set."""
    own = {t["basket_set"] for t in tasks if t["basket_set"] and t["basket_set"] != NONE}
    listed = {n for n, _ in SUBJECTS}
    find, names = _finder(SUBJECTS + [(n, (n,)) for n in sorted(own - listed)])
    told = {}
    for t in tasks:
        if t["basket_set"]:
            told[t["id"]] = None if t["basket_set"] == NONE else t["basket_set"]
        elif skip(t):
            told[t["id"]] = None
        else:
            words = plain(t["topic"]) + " | " + " ".join(plain(t["text"]).split()[:OPENING])
            hit = find.search(words)
            told[t["id"]] = names[hit.group(1)] if hit else None
    n = Counter(told.values())
    return {tid: s if n[s] > 1 else None for tid, s in told.items()}


def together(spans):
    """ids of the tasks that are still kept: the open ones, and each closed one that was open together with a kept one.
    spans: id -> (opened, closed), ISO dates; closed is "" while the task is open."""
    kept = {i for i, (_, closed) in spans.items() if not closed}
    while True:
        more = {i for i, (a, b) in spans.items() if i not in kept and a and b
                and any(spans[k][0] and spans[k][0] < b and (not spans[k][1] or a < spans[k][1]) for k in kept)}
        if not more:
            return kept
        kept |= more


def _place(text):
    return set(re.findall(r"תבור\s*(\d+)", text or "")) | ({"עמודים"} if "בית העמודים" in (text or "") else set())


def same_wording(a, b):
    """The same words but for small changes, about the same building; a "לא" makes it something else."""
    wa, wb = task_hygiene.normalize_text(a), task_hygiene.normalize_text(b)
    if not wa or not wb or _place(a) != _place(b) or bool(wa & task_hygiene.NEGATIONS) != bool(wb & task_hygiene.NEGATIONS):
        return False
    return len(wa & wb) / len(wa | wb) >= SAME_WORDING


def site_baskets(site_id):
    """The site's baskets: [{"name", "branches", "open", "closed"}], and in a branch: "t" (the task that stands for it,
    the open or latest one), "tasks" (all with that wording) and "dates" ([{iso, meeting_id}], latest first)."""
    if has_request_context() and site_id in g.get("_baskets", {}):
        return g._baskets[site_id]
    d, over = core.db(), core.CLOSED_STATUSES + core.INFO_STATUSES
    tasks = [t for t in core.outside_plans(site_id, d.execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND COALESCE(status,'') != 'בוטלה' ORDER BY id", (site_id,)).fetchall())]
    subject = subjects_of(tasks, skip=lambda t: core.is_heading_task(t) or task_hygiene.is_tenant({"topic": t["topic"], "text": t["text"]}))
    groups = {}
    for t in tasks:
        if subject[t["id"]]:
            groups.setdefault(subject[t["id"]], []).append(t)
    groups = {n: ts for n, ts in groups.items() if len(ts) > 1 and any(t["status"] not in over for t in ts)}
    dates, logged = {}, {}
    ids = [t["id"] for ts in groups.values() for t in ts]
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        marks = ",".join("?" * len(part))
        for tid, mid, day in d.execute("SELECT DISTINCT o.task_id, m.id, m.meeting_date FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
                                       f"WHERE m.status='published' AND o.task_id IN ({marks})", part):
            iso = core.parse_date(day) or (day if re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or "") else "")
            if iso:
                dates.setdefault(tid, []).append({"iso": iso, "meeting_id": mid})
        for tid, status, at in d.execute(f"SELECT task_id, status, changed_at FROM task_status_log WHERE task_id IN ({marks}) ORDER BY id", part):
            if status in over:
                logged[tid] = (at or "")[:10]

    def span(t):
        seen = sorted(x["iso"] for x in dates.get(t["id"], []))
        opened = min([x for x in ((t["created_at"] or "")[:10], *seen[:1]) if x], default="")
        # a task kept for information has no closing date: the day it was marked, else its last protocol
        closed = "" if t["status"] not in over else (t["closed_at"] or "")[:10] or logged.get(t["id"]) or (seen[-1] if seen else opened) or "0"
        return opened, closed

    out = []
    for name, ts in groups.items():
        spans = {t["id"]: span(t) for t in ts}
        keep = together(spans)
        ts = [t for t in ts if t["id"] in keep]
        if len(ts) < 2:
            continue
        branches = []
        # the open and the latest first: they stand for their branch, and the older wordings join them
        for t in sorted(ts, key=lambda t: (t["status"] in over, -t["id"])):
            b = next((b for b in branches if same_wording(b["t"]["text"], t["text"])), None)
            if b:
                b["tasks"].append(t)
            else:
                branches.append({"t": t, "tasks": [t]})
        for b in branches:
            days = {x["iso"]: x for t in b["tasks"] for x in dates.get(t["id"], [])}
            b["dates"] = [days[k] for k in sorted(days, reverse=True)]
        n_open = sum(t["status"] not in over for t in ts)
        live = [(b["t"], b) for b in branches if b["t"]["status"] not in over]
        out.append({"name": name, "newest": latest(live), "branches": branches, "open": n_open, "closed": len(ts) - n_open, "n": len(ts),
                    "closed_on": {i: s[1] for i, s in spans.items() if s[1] not in ("", "0")}})
    out.sort(key=lambda b: (-b["open"], b["name"]))
    if has_request_context():
        g.setdefault("_baskets", {})[site_id] = out
    return out


def latest(pairs):
    """The task that came up last, of (task, its branch): by the last protocol its branch stood in, then by number."""
    return max(pairs, key=lambda x: (x[1]["dates"][0]["iso"] if x[1]["dates"] else (x[0]["created_at"] or "")[:10], x[0]["id"]))[0]


def branch_of(site_id):
    """task id -> (basket, branch), for every task of a basket."""
    return {t["id"]: (k, b) for k in site_baskets(site_id) for b in k["branches"] for t in b["tasks"]}


# In these lists of "היום" one row is enough to show its basket; in the others two rows are, as the first ones already did.
SHOWN_ALONE = ("late", "week")
GROUPED = SHOWN_ALONE + ("blocks", "approve", "returned", "untreated")


def pack(group):
    """Puts the rows of one basket next to each other, where its first row stood, and marks where it starts and ends.
    Every row gets "pos": a list cut after n rows keeps a basket whole."""
    where = {}
    if group["key"] in GROUPED:
        for r in group["rows"]:
            sid = r["t"]["site_id"]
            if sid not in where:
                where[sid] = branch_of(sid)
    packs, by_key = [], {}
    for r in group["rows"]:
        k, b = where.get(r["t"]["site_id"], {}).get(r["t"]["id"], (None, None)) if where else (None, None)
        key = (r["t"]["site_id"], k["name"]) if k else None
        if key and key in by_key:
            by_key[key]["rows"].append((r, b))
            continue
        p = {"basket": k, "rows": [(r, b)]}
        packs.append(p)
        if key:
            by_key[key] = p
    rows = []
    for p in packs:
        pos, k = len(rows), p["basket"]
        if k and (len(p["rows"]) > 1 or group["key"] in SHOWN_ALONE):
            order = [id(b) for b in k["branches"]]
            p["rows"].sort(key=lambda x: order.index(id(x[1])))
            here, last = {r["t"]["id"] for r, _ in p["rows"]}, None
            for r, b in p["rows"]:
                r.update(basket=k, branch=b, again=b is last)  # a second task with the same wording stands under the first
                last = b
            for (r, b), nxt in zip(p["rows"], [x[1] for x in p["rows"][1:]] + [None]):
                r["under"] = None if nxt is b else dict(b, others=[t for t in b["tasks"] if t["id"] not in here])
            newest = latest([(r["t"], b) for r, b in p["rows"]])
            p["rows"][0][0]["starts"] = dict(k, here=len(p["rows"]), last=next(r for r, _ in p["rows"] if r["t"] is newest))
            p["rows"][-1][0]["ends"] = dict(p["rows"][0][0]["starts"], others=[b for b in k["branches"] if not any(t["id"] in here for t in b["tasks"])])
        for r, _ in p["rows"]:
            r["pos"] = pos
            rows.append(r)
    group["rows"] = rows


CSS = """<style>
.bk{border:1px solid #9CC9C6;border-radius:12px;margin:10px 0;padding:0 12px 8px;background:#F7FCFB;min-width:0}
.bk{padding-bottom:0}.bk .bh{display:flex;gap:2px 10px;align-items:center;min-height:44px;color:#0B5F5A;cursor:pointer;list-style:none}.bk .bh::-webkit-details-marker{display:none}
.bk .bh>span{min-width:0;flex:1}.bk .op{flex:none;font-size:.9375rem;font-weight:700;border:1px solid #14A39A;border-radius:999px;padding:3px 12px;background:#fff}.bk .op::after{content:"פתח ▾"}.bk details[open]>.bh .op::after{content:"סגור ▴"}
.bk .last{display:block;color:var(--ink);text-decoration:none;padding:0 0 10px;overflow-wrap:anywhere}.bk details[open]+.last{display:none}
.bk .last span{font-weight:600;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.bk .last small{display:block;color:#4A5260;font-size:.875rem}.bk .last .hot{color:#A61B1B;font-weight:600}
.bk .all{display:flex;align-items:center;min-height:44px;font-size:.9375rem}
.bk .bh b{font-size:1.125rem}.bk .bh small{color:#4A5260;font-size:.875rem}
.bk .bl{border-inline-start:3px solid #14A39A;margin-inline-start:5px}
.bk .br{position:relative;padding-inline-start:16px;min-width:0}
.bk .br::before{content:"";position:absolute;inset-inline-start:-8px;top:15px;width:13px;height:13px;box-sizing:border-box;border-radius:50%;background:#14A39A;border:2px solid #F7FCFB}
.bk .br.off::before{background:#fff;border-color:#14A39A}.bk .br.again{margin-inline-start:16px}.bk .br.again::before{display:none}
.bk .br .tr{border-top:0}.bk .br+.br:not(.again){border-top:1px solid #E1EEEC}
.bk .same summary{cursor:pointer;min-height:44px;display:flex;align-items:center;color:#0B5F5A;font-size:.9375rem}
.bk .same summary::after{content:"▾";margin-inline-start:8px}.bk .same[open] summary::after{content:"▴"}
.bk .same ul{list-style:none;margin:0 0 8px;padding:0}.bk .same li{padding:3px 0;font-size:.9375rem;overflow-wrap:anywhere}.bk .same li small{color:#4A5260}
.bk .oth{display:block;padding:9px 0;color:var(--ink);text-decoration:none;overflow-wrap:anywhere}.bk .oth small{display:block;color:#4A5260;font-size:.875rem}
.bk .oth span{display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
</style>"""

# go(url, t): the address, through the site switch when the list is of several sites. state(t, k): "פתוחה" or "נסגרה 27.12.26".
MACROS = """
{% macro bk_n(k) %}{{ 'פתוחה אחת' if k.open == 1 else k.open ~ ' פתוחות' }}{% if k.closed %} · {{ 'נסגרה אחת' if k.closed == 1 else k.closed ~ ' נסגרו' }}{% endif %}{% endmacro %}
{% macro bk_head(k, late=0) %}<summary class="bh"><span><b>{{ k.name }}</b> <small>{% if late > 1 %}{{ late }} באיחור · {% endif %}{{ bk_n(k) }}</small></span><i class="op" style="font-style:normal"></i></summary>{% endmacro %}
{% macro bk_last(t, url, who, note='', hot=false) %}<a class="last" href="{{ url }}"><span>{{ t['text'] }}</span><small>אחרונה · {{ t|pubno }}{% if note %} · <span class="{{ 'hot' if hot }}" style="display:inline;white-space:nowrap">{{ note }}</span>{% endif %}{% if who %} · <bdi>{{ who }}</bdi>{% endif %}</small></a>{% endmacro %}
{% macro bk_state(t, k) %}{% if t['status'] in over %}{{ 'לידיעה' if t['status'] == 'לידיעה' else 'נסגרה' }}{% if k.closed_on.get(t['id']) %} {{ k.closed_on[t['id']]|ddmmyy }}{% endif %}{% else %}{{ t['status'] }}{% endif %}{% endmacro %}
{% macro bk_same(b, k, others, multi, open=false) %}{% if b.dates|length > 1 or others %}<details class="same"{% if open %} open{% endif %}><summary>{% if b.dates %}{{ 'פרוטוקול אחד, ' if b.dates|length == 1 else b.dates|length ~ ' פרוטוקולים, האחרון ' }}{{ b.dates[0].iso|ddmmyy }}{% endif %}{% if others %}{% if b.dates %} · {% endif %}{{ 'עוד משימה באותו נוסח' if others|length == 1 else 'עוד ' ~ others|length ~ ' משימות באותו נוסח' }}{% endif %}</summary>
<ul>{% for t in others %}<li><a href="{{ bk_go(url_for('task_view', task_id=t['id']), t, multi) }}">{{ t|pubno }}</a> <small>{{ bk_state(t, k) }}</small> · {{ t['text']|truncate(90) }}</li>{% endfor %}
{% for x in b.dates %}<li>{% if not multi and bk_opens(b.t['site_id']) %}<a href="{{ url_for('meeting_view', meeting_id=x.meeting_id) }}">{{ x.iso|ddmmyy }}</a>{% else %}{{ x.iso|ddmmyy }}{% endif %} <small>{{ 'תאריך אחרון' if loop.first else 'תאריך קודם' }}</small></li>{% endfor %}</ul></details>{% endif %}{% endmacro %}
{% macro bk_other(b, k, multi) %}<div class="br{{ ' off' if b.t['status'] in over }}"><a class="oth" href="{{ bk_go(url_for('task_view', task_id=b.t['id']), b.t, multi) }}"><span>{{ b.t['text'] }}</span><small>{{ b.t|pubno }} · {{ bk_state(b.t, k) }}{% if b.t['assignee_text'] %} · <bdi>{{ b.t['assignee_text'] }}</bdi>{% endif %}</small></a></div>{% endmacro %}
{% macro bk_list(found, one=false) %}{% for k in found %}<section class="bk" id="b{{ loop.index }}"><details{% if one %} open{% endif %}>{{ bk_head(k) }}<div class="bl">
{% for b in k.branches %}{{ bk_other(b, k, false) }}{% if b.dates|length > 1 or b.tasks|length > 1 %}<div class="br again">{{ bk_same(b, k, b.tasks[1:], false, one) }}</div>{% endif %}{% endfor %}</div></details>{{ bk_last(k.newest, url_for('task_view', task_id=k.newest['id']), k.newest['assignee_text']) }}</section>{% endfor %}{% endmacro %}
"""

# On the decisions index: the site's baskets, folded in one line above the topics (the user, 2026-12-28).
INDEX_TPL = CSS + MACROS + """<style>#baskets .bk{margin:10px 14px}#baskets>.note{margin:0;padding:0 14px}</style>
{% set index_baskets %}{% if bk_found %}<details class="tp-g" id="baskets"><summary><b>סלי משימות</b><span>{{ bk_found|length }}</span></summary>
<p class="note">משימות באותו נושא, פתוחות וסגורות, מכל הצדדים. הן לא נספרות ברשימה הזו.</p>{{ bk_list(bk_found) }}</details>{% endif %}{% endset %}"""

PAGE_TPL = CSS + MACROS + """
<p class="note">משימות שעוסקות באותו דבר, תחת כותרת אחת. לכל ענף נשארים האחראי, היעד והסטטוס שלו. הסל נשאר עד שכל המשימות שבו נסגרות.</p>
{{ bk_list(found, one) }}
{% if not found %}<p class="note">{{ 'אין כרגע סל בשם הזה: כל המשימות שלו נסגרו.' if one else 'אין כרגע סלים. סל נפתח כששתי משימות מזכירות אותו דבר.' }}</p>{% endif %}
{% if one %}<p><a href="{{ url_for('baskets_view', site_id=s['id']) }}">כל הסלים באתר</a></p>{% endif %}
{% if manage %}<p class="note">משימה בסל הלא נכון, או סל חדש: בכרטיס המשימה, תחת "סל".</p>{% endif %}
"""

CARD_TPL = """{% if manage or bk %}<section class="tk-box"><h2 class="tk-h">סל</h2>
{% if bk %}<p><a href="{{ url_for('baskets_view', site_id=t['site_id'], name=bk.name) }}"><b>{{ bk.name }}</b></a> <small class="note">{{ bk.open }} פתוחות{% if bk.closed %} · {{ bk.closed }} נסגרו{% endif %}</small></p>
<ul class="tk-list">{% for b in bk.branches %}{% for x in b.tasks if x['id'] != t['id'] %}<li><a href="{{ url_for('task_view', task_id=x['id']) }}">{{ x['text']|truncate(110) }}</a> <span class="pill {{ sclass.get(x['status'], '') }}">{{ x['status'] }}</span></li>{% endfor %}{% endfor %}</ul>{% endif %}
{% if manage %}<form method="post" class="tk-row" action="{{ url_for('task_basket', task_id=t['id']) }}"><input type="hidden" name="next" value="{{ here }}">
<input name="name" aria-label="שם הסל" list="bk-names" maxlength="40" placeholder="שם הסל, למשל ג'קוזי" value="{{ bk.name if bk else (t['basket_set'] if t['basket_set'] and t['basket_set'] != '-' else '') }}"><datalist id="bk-names">{% for n in bk_names %}<option value="{{ n }}">{% endfor %}</datalist>
<button class="secondary" name="do" value="set">שמירה</button>{% if bk %}<button class="secondary" name="do" value="out">לא שייכת לסל</button>{% endif %}{% if t['basket_set'] %}<button class="secondary" name="do" value="auto">לפי הנוסח</button>{% endif %}</form>
<p class="note">גם משימות אחרות שפותחות בשם הזה יצטרפו לסל.</p>{% endif %}</section>{% endif %}"""


def baskets_view(site_id):
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me, one = core.current_contact(), request.args.get("name", "")
    if not core.sees_home(me, site_id):
        return redirect(url_for("site_view", site_id=site_id))
    found = [k for k in site_baskets(site_id) if not one or k["name"] == one]
    return core.page(f"סל: {one}" if one else "סלי משימות", PAGE_TPL, s=s, found=found, one=bool(one),
                     manage=core.is_task_manager(me, site_id) and not me["is_guest"])


def for_index(site_id, me):
    """The baskets the decisions index lists: for whoever may open the page of baskets."""
    return site_baskets(site_id) if core.sees_home(me, site_id) else []


def task_basket(task_id):
    """A manager's choice for one task: the basket it belongs to, none, or back to what its wording says."""
    site_id = core._guard_task(task_id)["site_id"]
    d, do = core.db(), request.form.get("do")
    t = d.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    name = known_name(request.form.get("name"))[:40]
    if do not in ("set", "out", "auto"):
        abort(400)
    if do == "set" and len(plain(name)) < 3:
        flash("כתבו שם לסל, לפחות שלוש אותיות.")
    else:
        d.execute("UPDATE tasks SET basket_set=? WHERE id=?", ({"set": name, "out": NONE, "auto": None}[do], task_id))
        what = {"set": f"סל {name}", "out": "לא שייכת לסל", "auto": "סל לפי הנוסח"}[do]
        core.audit(site_id, "סל משימות", f"משימה {t['public_no']}: {what}")
        d.commit()
        g.pop("_baskets", None)
        alone = do == "set" and task_id not in branch_of(site_id)
        flash(f"נשמר: {what}." + (" הסל יוצג כשתהיה בו עוד משימה." if alone else ""))
    return redirect(core._safe_next(request.form.get("next"), url_for("task_view", task_id=task_id)))


def card_context(t, me):
    """What the task card needs for its basket."""
    if not core.sees_home(me, t["site_id"]):
        return {"bk": None, "bk_names": []}
    names = [n for n, _ in SUBJECTS] + [r[0] for r in core.db().execute(
        "SELECT DISTINCT basket_set FROM tasks WHERE site_id=? AND basket_set IS NOT NULL AND basket_set != ?", (t["site_id"], NONE))]
    return {"bk": branch_of(t["site_id"]).get(t["id"], (None,))[0], "bk_names": sorted(set(names))}


def register(app, module):
    global core
    core = module
    app.add_url_rule("/sites/<int:site_id>/baskets", "baskets_view", baskets_view)
    app.add_url_rule("/tasks/<int:task_id>/basket", "task_basket", task_basket, methods=["POST"])
    app.jinja_env.globals.update(
        over=core.CLOSED_STATUSES + core.INFO_STATUSES,
        bk_go=lambda url, t, multi: url_for("switch_site", to=t["site_id"], next=url) if multi else url,
        bk_opens=lambda site_id: core.may_open(core.current_contact(), site_id, "meeting_view"))

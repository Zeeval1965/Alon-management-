"""לפני השלב הבא: the decisions and for-information items of the work that is under way or comes next (the user's pick of
1.1.2027, option א): a line for each building on the home page opens the one index there is, "החלטות ולידיעה", filtered to
the stage. Each item is dealt with there: handled, a task opened from it, or moved to another stage. The item itself never
changes and stays in the index; only what was said about its stage is kept (stage_marks). Nothing is sent to anyone.

The stage is read from the invoices: the skeleton by floor (core.site_floors), the other trades by the building map and by
the order of the schedule (core.next_processes)."""
import datetime as dt
import re

from flask import abort, flash, g, has_request_context, redirect, request, url_for

core = None  # app.py, set by register()

SCHEMA = """
CREATE TABLE IF NOT EXISTS stage_marks (  -- what was said about the stage of a decision or a for-information item
  task_id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL,
  state TEXT NOT NULL DEFAULT '',           -- '' = waits for its stage, 'handled', 'task' (one was opened), 'never' (no stage)
  building TEXT, trade TEXT, floor TEXT,    -- the stage chosen by hand; NULL trade = by the wording
  new_task_id INTEGER, by_name TEXT, at TEXT);
"""
SKELETON = "שלד ובטון"
# finishing works: the schedule's order alone does not make them next while no floor of apartments has its skeleton
FINISHES = {"ריצוף וחיפוי", "טיח, צבע וגבס", "נגרות ודלתות", "מסגרות ומעקות", "אלומיניום", "מעליות"}
NOT_WORK = {"לוחות זמנים והתארגנות", "חריגים ותשלומים", "היתרים ורשויות", "שינויי דיירים"}  # never a stage of their own
MORE_WORDS = {"טייח": "טיח, צבע וגבס", "מתועשות": "טיח, צבע וגבס", "סינטרי": "אינסטלציה"}  # a chapter's word -> its trade
NONE = "none"  # the building of an item that names none, in the address
WHEN = {"now": "לפני ביצוע", "unset": "בלי שלב", "done": "טופלו"}
STATE_WORDS = {"handled": "טופל", "task": "נפתחה משימה", "never": "לא שייך לשלב"}


def register(app, module):
    global core
    core = module
    app.add_url_rule("/tasks/<int:task_id>/stage", "task_stage", task_stage, methods=["POST"])


def chapter_trades(label):
    """The trades an invoice chapter pays for, by its name: 'עבודות מסגרות ונגרות' is two."""
    if "חרש" in label or "תלית" in label:  # steel that hangs the building over the dig
        return {SKELETON}
    out = {name for name, words in core.MAIN_TOPICS if core._topic_hits(label, words)}
    return (out | {t for w, t in MORE_WORDS.items() if w in label}) - NOT_WORK


def trade_states(site_id):
    """({(building, trade): "now" | "next"}, {(building, floor, trade): the same, or "done"}, trades with a chapter in the invoices)."""
    c, hist, floors = core, core.approved_history(site_id), core.site_floors(site_id)
    bm = c.building_map(site_id) if hist else None
    if not floors or not bm:
        return {}, {}, set()
    trades = {}
    for it in hist["items"].values():
        trades.setdefault(it["chapter"], chapter_trades(f"{it.get('label', '')} {it['chapter']}"))
    by_trade, by_floor = {}, {}

    def add(where, key, state):
        if state == "now" or where.get(key) in (None, "done"):
            where[key] = state
    for b in bm["buildings"]:
        for f in b["floors"]:
            for ch, cell in f["cells"].items():
                if ch != "__skel" and cell["state"]:
                    for t in trades.get(ch, ()):
                        if cell["state"] != "done":
                            add(by_trade, (b["name"], t), cell["state"])
                        add(by_floor, (b["name"], f["key"], t), cell["state"])
    ready = any(p >= c.MAP_DONE and c._floor_zone(k) == "apartments" for x in floors.values() for k, p in x["floors"])
    state = {"state": c.pay_state(hist, c.chapter_orders(site_id, hist)), "topic_codes": {}}
    on_floors = {ch for b in bm["buildings"] for f in b["floors"] for ch in f["cells"]}
    net = c.skeleton_floors(hist, marked=c.advance_pcts(site_id))[2]  # without the advances
    for ch in {r["chapter"] for code, r in state["state"].items() if r["state"] == "now" and net.get(code, 0) > 0} - on_floors:
        for t in trades[ch] - {SKELETON}:  # paid now, and its items name no part of the building
            for b in ([c._building(ch)] if c._building(ch) in floors else floors):
                add(by_trade, (b, t), "now")
    for p in c.next_processes(site_id, fc=state, shown=None):
        for ch in {hist["items"][code]["chapter"] for code in p["codes"]}:
            only = c._building(ch)
            for t in trades[ch]:
                if t not in FINISHES or ready:
                    for b in ([only] if only in floors else floors):
                        add(by_trade, (b, t), "next")
    return by_trade, by_floor, {t for ts in trades.values() for t in ts}


def building_of(t, place, floors, site_name):
    """(building, guessed). A number in the wording wins. On a site with one existing building kept over the dig, its wording
    names it without a number: 'שימור', 'גרעין', or the site's own name."""
    if place["building"] or place["by"] == "manual" or len(floors) < 2:
        return place["building"], False
    kept = [b for b, x in floors.items() if x["kept"]]
    words = ["שימור", "גרעין"] + ([site_name] if site_name else [])
    if len(kept) == 1 and any(w in f"{t['text'] or ''} {t['topic'] or ''}" for w in words):
        return kept[0], True
    return "", False


def floor_comes(b, k, trade, floors, by_trade, by_floor):
    """Whether the trade's work on this floor is under way or next: the floor itself is being cast or is the next one (what goes
    into the concrete), or its skeleton stands and the trade has come to the building and is not finished there."""
    if k in floors[b]["near"] or by_floor.get((b, k, trade)) in ("now", "next"):
        return True
    return (b, trade) in by_trade and trade != SKELETON and dict(floors[b]["floors"]).get(k, 0) >= core.MAP_DONE and (b, k, trade) not in by_floor


def items(site_id, me):
    """{task id: {"when", "b", "guess", "trade", "floor", "mark"}} for what this person finds in the index. when: 'now' (its
    stage is under way or next), 'later', 'passed or far' ('other'), 'unset' (nothing tells its stage) or 'done'.
    {} on a site whose invoices do not tell the floors."""
    if has_request_context() and (site_id, me["id"]) in g.get("_before_stage", {}):
        return g._before_stage[site_id, me["id"]]
    c, out = core, {}
    floors = c.site_floors(site_id)
    if floors:
        f = c._index_of(c._index_files(site_id, me), "")
        index = {i["id"]: i for i in f["decisions"] + f["info"]}
        name = c.db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()[0] or ""
        marks = {r["task_id"]: r for r in c.db().execute("SELECT * FROM stage_marks WHERE site_id=?", (site_id,))}
        by_trade, by_floor, known = trade_states(site_id)
        for t in c.db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)):
            if t["id"] not in index:
                continue
            mark, place = marks.get(t["id"]), c.task_place_of(t, floors)
            b, guess = building_of(t, place, floors, name)
            trade, keys = index[t["id"]]["main"], place["floors"]
            if mark and mark["trade"]:
                b, guess, trade, keys = mark["building"] or "", False, mark["trade"], [mark["floor"]] if mark["floor"] else []
            bs = [b] if b in floors else list(floors)
            if mark and mark["state"]:
                when = "done"
            elif any(k in floors[x]["near"] for x in bs for k in keys):  # names the floor being cast or the next one: whatever its trade
                when = "now"
            elif trade not in known | {SKELETON} or (trade == SKELETON and not keys):
                when = "unset"
            elif keys:
                when = "now" if any(floor_comes(x, k, trade, floors, by_trade, by_floor) for x in bs for k in keys) else "other"
            else:
                when = "now" if any((x, trade) in by_trade for x in bs) else "later"
            out[t["id"]] = {"when": when, "b": b, "guess": guess, "trade": trade, "floor": keys[0] if len(keys) == 1 else "", "mark": mark}
    if has_request_context():
        g.setdefault("_before_stage", {})[site_id, me["id"]] = out
    return out


def lines(site_id, me):
    """{building or 'none': {"n", "sub", "url"}}: the home page's lines, for whoever may open the index."""
    if not core.may_open(me, site_id, "recipient_file"):
        return {}
    got, floors, out = {}, core.site_floors(site_id), {}
    for i in items(site_id, me).values():
        if i["when"] == "now":
            got.setdefault(i["b"] if i["b"] or len(floors) == 1 else NONE, []).append(i)
    for b, rows in got.items():
        n = {}
        for i in rows:
            n[i["trade"]] = n.get(i["trade"], 0) + 1
        top = sorted(n.items(), key=lambda x: (-x[1], x[0]))
        sub = " · ".join(f"{t} {k}" for t, k in top[:2]) + (f" · ועוד {sum(k for _, k in top[2:])}" if top[2:] else "")
        out[b] = {"n": len(rows), "sub": sub, "url": url_for("recipient_file", site_id=site_id, stage="now", b=b or None)}
    return out


def choice(site_id, me):
    """What the index's address asks for: None, or {"when", "b", "ids", "info", ...} for its filter and its buttons."""
    when = request.args.get("stage", "")
    floors = core.site_floors(site_id) if when in WHEN else {}
    if not floors:
        return None
    every, b = items(site_id, me), request.args.get("b", "")
    if b not in floors and b != NONE:
        b = ""
    own = {k: i for k, i in every.items() if not b or (i["b"] or NONE) == b}
    ids = {k for k, i in own.items() if i["when"] == when}
    label = "בלי בניין" if b == NONE else core.place_label({"building": b, "floors": []}, floors) if b else ""
    link = lambda w: url_for("recipient_file", site_id=site_id, stage=w, b=(b or None) if w != "unset" else None)
    other = [(w, n, link(w)) for w, n in (("now", sum(i["when"] == "now" for i in own.values())),
                                         ("unset", sum(i["when"] == "unset" for i in every.values())),
                                         ("done", sum(i["when"] == "done" for i in own.values()))) if n and w != when]
    edit = core.is_task_manager(me, site_id) and not me["is_guest"]
    return {"when": when, "b": b, "label": label, "ids": ids, "info": every, "other": other, "edit": edit, "words": STATE_WORDS,
            "buildings": [(k, core.place_label({"building": k, "floors": []}, floors)) for k in floors if k],
            "trades": sorted({SKELETON} | trade_states(site_id)[2]), "floors": [(k, core.FLOOR_LABEL(k)) for k in core.floor_choices(floors)],
            "people": core._linked_people(site_id) if edit else {},
            "everyone": core.db().execute("SELECT DISTINCT c.id, c.first_name, c.last_name FROM contacts c JOIN memberships m ON m.contact_id=c.id "
                                          "WHERE m.site_id=? AND COALESCE(c.is_guest,0)=0 ORDER BY c.first_name, c.last_name", (site_id,)).fetchall() if edit else []}


def link_of(task_id):
    """The other side of a task opened from an item: (words, task id, its number) for the task card, or None."""
    d = core.db()
    r = d.execute("SELECT m.task_id, t.public_no FROM stage_marks m JOIN tasks t ON t.id=m.task_id WHERE m.new_task_id=?", (task_id,)).fetchone()
    if r:
        return "נפתחה מתוך", r["task_id"], r["public_no"]
    r = d.execute("SELECT m.new_task_id, t.public_no FROM stage_marks m JOIN tasks t ON t.id=m.new_task_id WHERE m.task_id=?", (task_id,)).fetchone()
    return ("נפתחה ממנו משימה", r["new_task_id"], r["public_no"]) if r else None


def _new_task(t, me):
    """A task opened from an item: its own wording, responsible and date, under the same topic and place."""
    d, today = core.db(), dt.date.today().isoformat()
    text = (request.form.get("text") or "").strip()[:2000]
    day = request.form.get("date") or ""
    try:
        day = dt.date.fromisoformat(day).isoformat() if day else None
    except ValueError:
        abort(400)
    if not text:
        abort(400)
    who = request.form.get("contact", type=int)
    if who and not d.execute("SELECT 1 FROM memberships WHERE site_id=? AND contact_id=?", (t["site_id"], who)).fetchone():
        abort(400)
    public, n = f"{today}#ש", 2
    while d.execute("SELECT 1 FROM tasks WHERE site_id=? AND public_no=?", (t["site_id"], public)).fetchone():
        public, n = f"{today}#ש{n}", n + 1
    tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, target_date, created_at, main_topic_set, "
                    "place_building, place_floor) VALUES (?,?,?,?,'פתוחה',?,?,?,?,?,?)",
                    (t["site_id"], public, t["topic"], text, core._ddmmyy(day) if day else "", day, today, t["main_topic_set"],
                     t["place_building"], t["place_floor"])).lastrowid
    if who:
        name = " ".join(x for x in d.execute("SELECT first_name, last_name FROM contacts WHERE id=?", (who,)).fetchone() if x)
        d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,?,1,1)", (tid, who, name))
    core.log_task_status(tid, "פתוחה", f"נפתחה לפני השלב מתוך {t['status']} {t['public_no']}")
    return tid


def task_stage(task_id):
    """What the supervisor says about an item before its stage: handled, a task, another stage, no stage, or back."""
    core._guard_task(task_id)
    d, me = core.db(), core.current_contact()
    t = d.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    act, floors = request.form.get("act"), core.site_floors(t["site_id"])
    if t["merged_into"] or not core.decision_info_tasks(t["site_id"], [t]):
        abort(400)
    had = d.execute("SELECT * FROM stage_marks WHERE task_id=?", (task_id,)).fetchone()
    new = {k: had[k] if had else None for k in ("building", "trade", "floor", "new_task_id")}
    if act in ("handled", "never"):
        state, msg = act, "✓ סומן: טופל" if act == "handled" else "✓ סומן: לא שייך לשלב"
    elif act == "task":
        if had and had["state"] == "task":  # a second press opens no second task
            flash("כבר נפתחה משימה מהסעיף הזה.")
            return redirect(url_for("task_view", task_id=had["new_task_id"]))
        new["new_task_id"] = _new_task(t, me)
        state, msg = "task", "✓ נפתחה משימה. הסעיף עצמו נשאר באינדקס"
    elif act == "back":
        state, msg = "", "✓ הסעיף חזר לרשימה"
    elif act == "move":
        b, trade, k = (request.form.get(x, "") for x in ("building", "trade", "floor"))
        if (b and b not in floors) or trade not in core.MAIN_TOPIC_NAMES or (k and k not in core.floor_choices(floors)):
            abort(400)
        if trade == SKELETON and not k:
            flash("לשלד צריך לבחור גם קומה.")
            return redirect(core._safe_next(request.form.get("next"), url_for("recipient_file", site_id=t["site_id"])))
        new.update(building=b, trade=trade, floor=k or None)
        state, msg = "", f"✓ יחזור לפני השלב: {' · '.join(x for x in (trade, core.place_label({'building': b, 'floors': [k] if k else []}, floors)) if x)}"
    else:
        abort(400)
    by = " ".join(x for x in (me["first_name"], me["last_name"]) if x)
    d.execute("INSERT OR REPLACE INTO stage_marks(task_id, site_id, state, building, trade, floor, new_task_id, by_name, at) VALUES (?,?,?,?,?,?,?,?,?)",
              (task_id, t["site_id"], state, new["building"], new["trade"], new["floor"], new["new_task_id"], by, dt.date.today().isoformat()))
    core.audit(t["site_id"], "לפני השלב", f"{t['public_no']}: {msg.lstrip('✓ ')}")
    d.commit()
    flash(msg)
    return redirect(core._safe_next(request.form.get("next"), url_for("recipient_file", site_id=t["site_id"])))


# The buttons under an item of the index, when it is filtered to a stage
ROW_TPL = """
{% macro stage_row(i, x, stg, here) %}{% set m = x.mark %}
{% if stg.when == 'done' %}<div class="bs-r"><span class="bs-n">{{ stg.words[m['state']] }} · {{ m['by_name'] }} · {{ m['at']|ddmmyy }}{% if m['new_task_id'] %} · <a href="{{ url_for('task_view', task_id=m['new_task_id']) }}">למשימה</a>{% endif %}</span>
{% if stg.edit %}<form method="post" action="{{ url_for('task_stage', task_id=i.id) }}"><input type="hidden" name="next" value="{{ here }}"><button class="secondary" name="act" value="back">החזרה לרשימה</button></form>{% endif %}</div>
{% else %}{% if x.guess %}<p class="bs-n bs-g">שויך לבניין {{ x.b }} לפי הנוסח</p>{% endif %}
{% if stg.edit %}<div class="bs-r">{% if stg.when == 'now' %}<form method="post" action="{{ url_for('task_stage', task_id=i.id) }}"><input type="hidden" name="next" value="{{ here }}"><button class="primary" name="act" value="handled">טופל</button></form>
<button type="button" class="secondary" aria-expanded="false" aria-controls="bs-t{{ i.id }}" onclick="bsOpen(this)">לפתוח משימה</button>{% endif %}
<button type="button" class="secondary" aria-expanded="false" aria-controls="bs-m{{ i.id }}" onclick="bsOpen(this)">{{ 'שלב אחר' if stg.when == 'now' else 'לבחור שלב' }}</button>
{% if stg.when == 'unset' %}<form method="post" action="{{ url_for('task_stage', task_id=i.id) }}"><input type="hidden" name="next" value="{{ here }}"><button class="secondary" name="act" value="never">לא שייך לשלב</button></form>{% endif %}</div>
{% if stg.when == 'now' %}<form class="bs-f" id="bs-t{{ i.id }}" hidden method="post" action="{{ url_for('task_stage', task_id=i.id) }}"><input type="hidden" name="next" value="{{ here }}">
<label>מה לעשות<textarea name="text" rows="3" required maxlength="2000">{{ i.text }}</textarea></label>
{% set first = (stg.people.get(i.id) or [{'id': 0}])[0]['id'] %}<label>אחראי<select name="contact"><option value="">בלי אחראי</option>{% for p in stg.everyone %}<option value="{{ p['id'] }}"{% if p['id'] == first %} selected{% endif %}>{{ p['first_name'] or '' }} {{ p['last_name'] or '' }}</option>{% endfor %}</select></label>
<label>תאריך יעד<input type="date" name="date"></label><p class="bs-n">הסעיף נשאר באינדקס, והמשימה מקושרת אליו.</p><button class="primary" name="act" value="task">לפתוח משימה</button></form>{% endif %}
<form class="bs-f" id="bs-m{{ i.id }}" hidden method="post" action="{{ url_for('task_stage', task_id=i.id) }}"><input type="hidden" name="next" value="{{ here }}">
{% if stg.buildings %}<label>בניין<select name="building"><option value="">כל הבניינים</option>{% for k, n in stg.buildings %}<option value="{{ k }}"{% if k == x.b %} selected{% endif %}>{{ n }}</option>{% endfor %}</select></label>{% endif %}
<label>תחום<select name="trade" required><option value="">לבחור תחום</option>{% for n in stg.trades %}<option{% if n == x.trade %} selected{% endif %}>{{ n }}</option>{% endfor %}</select></label>
<label>קומה<select name="floor"><option value="">בלי קומה מסוימת</option>{% for k, n in stg.floors %}<option value="{{ k }}"{% if k == x.floor %} selected{% endif %}>{{ n }}</option>{% endfor %}</select></label>
<p class="bs-n">הסעיף יחזור לכאן לפני השלב שנבחר.</p><div class="bs-r"><button class="primary" name="act" value="move">שמירה</button>{% if stg.when == 'now' %}<button class="secondary" name="act" value="never" formnovalidate>לא שייך לשלב</button>{% endif %}</div></form>{% endif %}{% endif %}{% endmacro %}
{% if stg %}<style>.bs-r{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding:0 14px 12px}.bs-r form{margin:0;display:flex;flex:1}.bs-r button{min-height:44px;margin:0;flex:1;padding:0 10px;white-space:nowrap}
.bs-n{color:var(--gray);font-size:.875rem;margin:0}.bs-g{padding:0 14px 8px}.bs-f:not([hidden]){display:grid;gap:10px;margin:0 14px 14px;padding:12px;background:var(--brand-light);border-radius:12px}.bs-f label{display:block}
.bs-f select,.bs-f input,.bs-f textarea{display:block;width:100%;min-height:44px;margin:4px 0 0;font-size:1rem;box-sizing:border-box}.bs-f .bs-r{padding:0}.bs-o{display:flex;flex-wrap:wrap;gap:4px 18px;margin:0 0 12px}.bs-o a{min-height:44px;display:inline-flex;align-items:center;text-decoration:underline}
@media (min-width:900px){.bs-r{justify-content:flex-start}.bs-r form,.bs-r button{flex:none}.bs-r button{padding:0 20px}.bs-f{max-width:34rem}}</style>
<script>function bsOpen(b){var f=document.getElementById(b.getAttribute("aria-controls")),o=f.hidden;b.closest(".bs-r").querySelectorAll("[aria-controls]").forEach(function(x){x.setAttribute("aria-expanded","false");document.getElementById(x.getAttribute("aria-controls")).hidden=true});f.hidden=!o;b.setAttribute("aria-expanded",o)}
(function(){var k="bs:"+location.pathname+location.search,L=function(){return document.querySelectorAll(".tp-g[data-k]")};
addEventListener("submit",function(e){if(!e.target.closest(".bs-r,.bs-f"))return;var o=[];L().forEach(function(d){if(d.open)o.push(d.dataset.k)});try{sessionStorage.setItem(k,JSON.stringify([scrollY,o]))}catch(x){}});
addEventListener("DOMContentLoaded",function(){try{var v=JSON.parse(sessionStorage.getItem(k)||"null");sessionStorage.removeItem(k);if(!v)return;L().forEach(function(d){d.open=v[1].indexOf(d.dataset.k)>=0});scrollTo(0,v[0])}catch(x){}})})()</script>{% endif %}"""

# The lines of the home page, under the floors of each building
LINE_TPL = """{% macro stage_line(x, loose=False) %}{% if x %}<a class="bs-go{{ ' bs-loose' if loose }}" href="{{ x.url }}"><span><b>{{ he_count(x.n, 'סעיף אחד', 'סעיפים') }} {{ 'בלי בניין, לפני ביצוע' if loose else 'לבדיקה לפני ביצוע' }}</b><small>{{ x.sub }}</small></span><i aria-hidden="true"></i></a>{% endif %}{% endmacro %}
<style>.bs-go{display:flex;justify-content:space-between;align-items:center;gap:10px;min-height:52px;box-sizing:border-box;margin:8px 0;padding:8px 14px;border:1.5px solid var(--brand);border-radius:12px;background:#F4F9FD;color:var(--brand-dark);text-decoration:none}
.bs-loose{margin-top:20px}.bs-go b{display:block}.bs-go small{display:block;color:var(--gray);font-size:.875rem}.bs-go i{flex:none;width:9px;height:9px;border:solid currentColor;border-width:0 0 2px 2px;transform:rotate(45deg)}.bs-go:hover{background:var(--brand-light)}</style>"""

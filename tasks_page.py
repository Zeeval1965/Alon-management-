"""The tasks page of a site ("משימות"): one search field, two lists (open / done), one filter button.
The user's picks of 29.12.2026: a line for each trade (תחום, core.MAIN_TOPICS), and its tasks open under it. The topics
the protocols write are often who handles ("אדריכל", "קבלן") and not what; the trade is the one set on the task card, else
read from the wording. A search looks at
everything at once: tasks, decisions and rows of protocols. A row opens the task card, where every action is."""
import json
import re

from flask import abort, request, url_for

core = None  # app.py, set by register()

NO_TRADE = "תחום לא זוהה"
VIEWS = {"done": "", "open": "", "repeat3": "חזרו 3 פעמים ומעלה", "repeat2": "חזרו פעמיים ומעלה", "aged": "פתוחות מעל 30 יום",
         "info": "לידיעה", "awaiting": "ממתינות לאישור"}
CUT = 90  # a search result opens near the found word when that word stands further in than this many letters
OPEN, DONE, INFO, DECISIONS = "משימות פתוחות", "הושלמו", "לידיעה", "החלטות"  # the headings of a search's results
PROTOCOLS, DRAFTS, PARTLY = "סעיפים בפרוטוקולים", "בפרוטוקולים שעוד לא פורסמו", "מתאים לחלק מהמילים"
FIRST = 20  # results of one kind that show before 'עוד'


def register(module):
    global core
    core = module


def _repeats(site_id):
    return dict(core.db().execute(
        "SELECT g.task_id, COUNT(DISTINCT g.meeting_id) FROM task_targets g JOIN tasks t ON t.id = g.task_id "
        "WHERE t.site_id=? GROUP BY g.task_id", (site_id,)).fetchall())


def _rows(site_id, tasks, topic_of):
    """What a line shows about each task: when it is due, who handles it, its status when it is not simply open."""
    today = core.dt.date.today()
    named = core.MAIN_TOPIC_NAMES
    late = {t["id"] for t in core.late_open(site_id)}
    people, closed = core._linked_people(site_id), set(core.task_status_names("closed"))
    out = []
    for t in tasks:
        day, words = core.target_shown(t)
        is_late, due = t["id"] in late, ""
        if t["status"] not in closed:
            n = (today - core.dt.date.fromisoformat(t["target_date"])).days if t["target_date"] else 0
            if is_late:
                due = ("באיחור יום אחד" if n == 1 else "באיחור יומיים" if n == 2 else f"באיחור {n} ימים") if n > 0 else (words or "באיחור")
            elif t["target_date"] and n <= 0:
                due = core.due_words(t["target_date"], today.isoformat())
            else:
                due = day or words or "בלי תאריך יעד"
        who = ", ".join(p["name"] for p in people.get(t["id"], []) if p["name"]) or (t["assignee_text"] or "").strip()
        out.append({"id": t["id"], "t": t, "text": t["text"] or "", "topic": topic_of.get(t["topic"] or "") or "",
                    "trade": t["main_topic_set"] if t["main_topic_set"] in named else core.main_topic_guess(t["topic"], t["text"]) or NO_TRADE,
                    "late": is_late, "due": due, "who": who, "status": "" if t["status"] == "פתוחה" else t["status"] or ""})
    return out


def _by_trade(rows):
    """[(trade, rows, late)]: trades with late tasks first, then the larger ones; tasks no trade was found for at the end."""
    groups = {}
    for r in rows:
        groups.setdefault(r["trade"], []).append(r)
    out = [(name, sorted(g, key=lambda r: (not r["late"], r["t"]["target_date"] or "9999", r["id"])),
            sum(r["late"] for r in g)) for name, g in groups.items()]
    return sorted(out, key=lambda x: (x[0] == NO_TRADE, -x[2], -len(x[1]), x[0]))


def _found(site_id, me, tasks, q, topic_of):
    """Everything on the site that speaks of what was typed (search_engine.free_search), only what this person may
    see: ([(title, rows)], the search's result). Rows with only some of the words stand last, together."""
    d, se = core.db(), core.search_engine
    words = core.approved_equivalents(site_id, kind="word")
    history = core._task_history(site_id)
    open_names, closed_names = set(core.task_status_names("open")), set(core.task_status_names("closed"))
    seen = {text.strip() for lines in history.values() for _, text in lines}  # a line that a task already shows
    rows, texts = [], []

    def add(row, title, parts):
        rows.append(dict(row, title=title))
        texts.append(se.haystack(parts, words))

    for r in _rows(site_id, tasks, topic_of):
        st = r["t"]["status"]
        add(dict(r, kind="task"), OPEN if st in open_names else DONE if st in closed_names else INFO, core.task_search_parts(r["t"], history))
    for x in d.execute("SELECT * FROM decisions WHERE site_id=? ORDER BY decided_on DESC, id DESC", (site_id,)).fetchall():
        if (x["text"] or "").strip() not in seen:
            add({"kind": "line", "text": x["text"] or "", "url": "", "sub": " · ".join(p for p in (x["topic"], x["decided_on"], x["source"]) if p)},
                DECISIONS, [x[k] for k in ("topic", "text", "source", "decided_on")])
    # rows of published protocols are found by everyone who has this page, as before; a protocol opens only for whoever reads protocols
    drafts, opens = core.sees_drafts(me, site_id), core.may_open(me, site_id, "site_protocol_search")
    for m in d.execute("SELECT * FROM meetings WHERE site_id=? ORDER BY id DESC", (site_id,)).fetchall():
        draft = m["status"] != "published"
        if draft and not drafts:
            continue
        for r in json.loads(m["staged_rows"] or "[]"):
            text = (r.get("task") or "").strip()
            if draft or text not in seen:
                add({"kind": "line", "text": text, "url": url_for("meeting_view", meeting_id=m["id"]) if opens else "",
                     "sub": " · ".join(p for p in (r.get("topic"), core.protocol_title(m), m["meeting_date"]) if p)},
                    DRAFTS if draft else PROTOCOLS, [str(r.get(k) or "") for k in ("number", "topic", "task", "target", "meeting_date", "subject")])
    res = se.free_search(q, texts, words)
    order = lambda i: (-res["found"][i][1], not rows[i].get("late"), (rows[i]["t"]["target_date"] or "9999") if "t" in rows[i] else "9999", i)
    sections = {title: [] for title in (OPEN, DONE, INFO, DECISIONS, PROTOCOLS, DRAFTS, PARTLY)}
    for i in sorted(res["found"], key=order):
        rows[i]["text"] = _from_the_word(rows[i]["text"], res["marks"])
        sections[rows[i]["title"] if res["found"][i][0] else PARTLY].append(rows[i])
    return [x for x in sections.items() if x[1]], res


def _from_the_word(text, marks):
    """A long text from a little before the first found word, so that the three lines a result shows hold it."""
    m = re.search("|".join(re.escape(v) for t in marks for v in core.search_engine.variants(t)) or "$", text, re.I)
    if not m or m.start() <= CUT or m.start() == len(text):
        return text
    start = text.rfind(" ", 0, m.start() - 30) + 1
    return "… " + text[start:]


def view(site_id):
    d = core.db()
    s = d.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = core.current_contact()
    q = (request.args.get("q") or "").strip()[:200]
    show = request.args.get("view") if request.args.get("view") in VIEWS else "open"
    who, nobody = request.args.get("contact", type=int), bool(request.args.get("nobody"))
    topic_of = core.search_topic_groups(site_id)
    topic = topic_of.get(request.args.get("topic") or "", request.args.get("topic") or "")
    every = d.execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL ORDER BY id", (site_id,)).fetchall()
    ctx = dict(s=s, q=q, view=show, who=who, nobody=nobody, topic=topic, hl=core.highlight, first=FIRST,
               here=request.full_path.rstrip("?"), pdf=core.may_open(me, site_id, "site_tasks_pdf"))
    if q:
        found, res = _found(site_id, me, every, q, topic_of)
        return core.page("משימות - " + s["name"], TPL, found=found, terms=res["marks"], res=res, chips=[], groups=[], people=[], filters=0, **ctx)

    # what only asks about a plan is on the plans page; it is still found by its words
    rows = _rows(site_id, core.outside_plans(site_id, every), topic_of)
    open_names, closed_names = set(core.task_status_names("open")), set(core.task_status_names("closed"))
    if who:
        mine = {r[0] for r in d.execute("SELECT task_id FROM task_assignments WHERE contact_id=?", (who,)).fetchall()}
        rows = [r for r in rows if r["id"] in mine]
    if nobody:
        rows = [r for r in rows if not r["who"]]
    if topic:
        rows = [r for r in rows if topic in (r["trade"], r["topic"])]
    if show in ("repeat2", "repeat3"):
        times = _repeats(site_id)
        rows = [r for r in rows if times.get(r["id"], 0) >= int(show[-1])]
    elif show == "aged":
        rows = [r for r in rows if core.aged_over_30(r["t"])]
    lists = {"open": [r for r in rows if r["t"]["status"] in open_names], "done": [r for r in rows if r["t"]["status"] in closed_names],
             "info": [r for r in rows if r["t"]["status"] == "לידיעה"], "awaiting": [r for r in rows if r["t"]["status"] == "ממתינה לאישור"]}
    shown = lists["done" if show == "done" else show if show in ("info", "awaiting") else "open"]
    people = [(c["id"], core.app.jinja_env.filters["person"](c)) for c in core.site_people(site_id)]
    keep = {k: v for k, v in (("view", "" if show == "open" else show), ("contact", who), ("nobody", nobody and 1), ("topic", topic)) if v}

    def without(key):
        return url_for("site_search", site_id=site_id, **{k: v for k, v in keep.items() if k != key})
    chips = [(label, without(key)) for key, label in (
        ("view", VIEWS[show]), ("contact", dict(people).get(who, "") if who else ""), ("nobody", "בלי אחראי" if nobody else ""),
        ("topic", f"נושא: {topic}" if topic else "")) if label]
    tabs = [(label, url_for("site_search", site_id=site_id, **dict({k: v for k, v in keep.items() if k != "view"}, **({"view": "done"} if key == "done" else {}))),
             len(lists[key]), key == ("done" if show == "done" else "" if show in ("info", "awaiting") else "open")) for key, label in (("open", "פתוחות"), ("done", "הושלמו"))]
    return core.page("משימות - " + s["name"], TPL, terms=[], groups=_by_trade(shown), chips=chips, tabs=tabs, people=people, found=[], filters=len(chips), **ctx)


TPL = """
<style>
main>.crumbs{display:none}main>h1{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.tp{max-width:60rem;margin:0 auto}.tp a{text-decoration:none}
.tp-s{display:flex;gap:8px;margin:0 0 12px}.tp-s form{flex:1;display:flex;gap:8px;margin:0;min-width:0}
.tp-s input{flex:1;min-width:0;width:100%;min-height:48px;margin:0;padding:0 14px;font-size:1rem;border:1px solid #8A97A5;border-radius:12px;background:#fff;box-sizing:border-box}
.tp-s button{min-height:48px;margin:0;border-radius:12px;padding:0 16px}
.tp-m{position:relative}.tp-m>summary{list-style:none;cursor:pointer;width:48px;height:48px;box-sizing:border-box;display:grid;place-items:center;border:1px solid #8A97A5;border-radius:12px;background:#fff;font-weight:700}
.tp summary::-webkit-details-marker{display:none}
.tp-m>div{position:absolute;inset-inline-end:0;top:54px;z-index:5;background:#fff;border:1px solid var(--line);border-radius:12px;box-shadow:0 8px 28px #0003;min-width:15rem}
.tp-m a{display:flex;align-items:center;min-height:48px;padding:0 16px;color:var(--ink)}
.tp-b{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}.tp-t{flex:1 1 12rem;display:flex;background:#E3E8ED;border-radius:12px;padding:3px}
.tp-t a{flex:1;min-height:44px;display:flex;align-items:center;justify-content:center;gap:6px;border-radius:9px;color:var(--ink)}.tp-t a.on{background:#fff;color:var(--brand-dark);font-weight:700}
.tp-b>button{min-height:50px;margin:0;padding:0 16px;font-weight:400;font-size:1rem;border:1px solid #8A97A5;border-radius:12px;background:#fff;color:var(--ink)}
.tp-b>button.on{background:var(--brand);border-color:var(--brand);color:#fff}
.tp-f[hidden]{display:none!important}.tp-f{flex:1 0 100%;box-sizing:border-box;margin:0;background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px;display:grid;gap:12px}
.tp-f label{display:flex;align-items:center;gap:10px;min-height:44px}.tp-f label.c{flex-direction:column;align-items:stretch;gap:4px}
.tp-f select{width:100%;min-height:46px;font-size:1rem;margin:0}.tp-f input[type=checkbox]{width:22px;height:22px;margin:0;flex:none}
.tp-c{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}.tp-c a{display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:0 14px;border-radius:99px;background:var(--brand-light);color:var(--brand-dark)}
.tp-l{background:#fff;border:1px solid var(--line);border-radius:14px;overflow:hidden;margin:0 0 16px}
.tp-g+.tp-g{border-top:1px solid var(--line)}.tp-g>summary{list-style:none;cursor:pointer;display:flex;align-items:center;gap:10px;min-height:52px;padding:4px 14px;box-sizing:border-box}
.tp-g>summary b{flex:1;font-size:1.0625rem;overflow-wrap:anywhere}.tp-g>summary span{color:var(--gray);white-space:nowrap}.tp .late{color:#B42318!important;font-weight:700}
.tp-g>summary::after{content:"";width:9px;height:9px;border:solid var(--gray);border-width:0 2px 2px 0;transform:rotate(45deg);margin:-5px 2px 0;flex:none}.tp-g[open]>summary::after{transform:rotate(-135deg);margin-top:5px}
.tp-g[open]>summary{background:var(--brand-light)}
.tp-r{display:block;padding:11px 14px;border-top:1px solid #E9ECEF;color:var(--ink);overflow-wrap:anywhere}.tp-l>.tp-r:first-child{border-top:0}a.tp-r:hover{background:#F4F8FC}
.tp-r b{display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:3;overflow:hidden;font-weight:600;line-height:1.4}.tp-r small{display:block;color:var(--gray);font-size:.875rem;margin-top:3px}
.tp-r .no{white-space:nowrap;unicode-bidi:isolate}.tp-l .mtree{padding:0 14px 10px}.tp h2{font-size:1.0625rem;margin:18px 4px 8px;display:flex;justify-content:space-between}.tp h2 span{font-weight:400;color:var(--gray)}
.tp-x>summary{list-style:none;cursor:pointer;min-height:48px;display:flex;align-items:center;justify-content:center;color:var(--brand-dark);border-top:1px solid #E9ECEF}.tp-x[open]>summary{display:none}
.tp summary:focus-visible,.tp a:focus-visible{outline:3px solid #F0A020;outline-offset:-3px}
@media (min-width:900px){a.tp-r{display:grid;grid-template-columns:minmax(0,1fr) 22rem;gap:16px;align-items:center}a.tp-r small{margin:0}}
</style>
{% macro task(r, topic) %}<a class="tp-r" href="{{ url_for('task_view', task_id=r.id, next=here) }}"><b>{{ hl(r.text, terms) }}</b><small>{% if r.due %}<span{% if r.late %} class="late"{% endif %}>{{ r.due }}</span> · {% endif %}{% if topic and r.topic %}{{ hl(r.topic, terms) }} · {% endif %}{{ hl(r.who, terms) if r.who else 'בלי אחראי' }}{% if r.status %} · {{ r.status }}{% endif %} · <span class="no">{{ r.t['public_no']|pubno }}</span></small></a>{% if terms %}{{ merged_tree(r.id) }}{% endif %}{% endmacro %}
{% macro found_row(r) %}{% if r.kind == 'task' %}{{ task(r, true) }}{% elif r.url %}<a class="tp-r" href="{{ r.url }}"><b>{{ hl(r.text, terms) }}</b><small>{{ hl(r.sub, terms) }}</small></a>{% else %}<div class="tp-r"><b>{{ hl(r.text, terms) }}</b><small>{{ hl(r.sub, terms) }}</small></div>{% endif %}{% endmacro %}
<div class="tp">
<div class="tp-s"><form method="get" action="{{ url_for('site_search', site_id=s['id']) }}" role="search"><input type="search" name="q" value="{{ q }}" maxlength="200" enterkeyhint="search" aria-label="חיפוש במשימות, בהחלטות ובפרוטוקולים" placeholder="חיפוש בכל האתר"><button class="primary">חיפוש</button></form>
{% if pdf %}<details class="tp-m"><summary aria-label="עוד פעולות">⋯</summary><div><a href="{{ url_for('site_tasks_pdf', site_id=s['id']) }}" download>ייצוא כל המשימות ל-PDF</a></div></details>{% endif %}</div>
{% if q %}
<div class="tp-c"><a href="{{ url_for('site_search', site_id=s['id']) }}">ניקוי החיפוש ✕</a></div>
{% for typed, forms in res.guessed.items() %}<p>"{{ typed }}" לא נמצאה באתר. חיפשנו במקומה: {{ forms[:4]|join(', ') }}.</p>{% endfor %}{% if res.missing and found %}<p>לא נמצא באתר: {{ res.missing|join(', ') }}. התוצאות הן לשאר המילים.</p>{% endif %}
{% for title, rows in found %}<h2>{{ title }} <span>{{ rows|length }}</span></h2>
<div class="tp-l">{% for r in rows[:first] %}{{ found_row(r) }}{% endfor %}{% if rows|length > first %}<details class="tp-x"><summary>עוד {{ rows|length - first }}</summary>{% for r in rows[first:] %}{{ found_row(r) }}{% endfor %}</details>{% endif %}</div>
{% else %}<p>לא נמצא דבר על "{{ q }}". אפשר לנסות מילה אחרת.</p>{% endfor %}
{% else %}
<div class="tp-b"><nav class="tp-t" aria-label="רשימות המשימות">{% for label, url, n, on in tabs %}<a href="{{ url }}"{% if on %} class="on" aria-current="page"{% endif %}>{{ label }} <span>{{ n }}</span></a>{% endfor %}</nav>
<button type="button" aria-expanded="false" aria-controls="tp-f"{% if filters %} class="on"{% endif %} onclick="var f=document.getElementById('tp-f');f.hidden=!f.hidden;this.setAttribute('aria-expanded',!f.hidden)">סינון{% if filters %} {{ filters }}{% endif %}</button>
<form method="get" class="tp-f" id="tp-f" hidden action="{{ url_for('site_search', site_id=s['id']) }}">{% if topic %}<input type="hidden" name="topic" value="{{ topic }}">{% endif %}{% if view == 'done' %}<input type="hidden" name="view" value="done">{% endif %}
<label class="c">אחראי<select name="contact"><option value="">כולם</option>{% for id, name in people %}<option value="{{ id }}"{% if id == who %} selected{% endif %}>{{ name }}</option>{% endfor %}</select></label>
<label><input type="checkbox" name="nobody" value="1"{% if nobody %} checked{% endif %}> בלי אחראי</label>
{% if view != 'done' %}<label><input type="checkbox" name="view" value="repeat3"{% if view == 'repeat3' %} checked{% endif %}> חזרו 3 פעמים ומעלה</label>{% endif %}
<button class="primary">הצגה</button></form></div>
{% if chips %}<div class="tp-c">{% for label, url in chips %}<a href="{{ url }}" title="הסרת הסינון">{{ label }} <span aria-hidden="true">✕</span></a>{% endfor %}</div>{% endif %}
{% if groups %}<div class="tp-l">{% for name, rows, late in groups %}<details class="tp-g" data-k="{{ name }}"{% if groups|length == 1 %} open{% endif %}><summary><b>{{ name }}</b>{% if late %}<span class="late">{{ late }} באיחור</span>{% endif %}<span>{{ rows|length }}</span></summary>{% for r in rows %}{{ task(r, false) }}{% endfor %}</details>{% endfor %}</div>
{% else %}<p>אין משימות {{ 'בסינון הזה' if filters else 'ברשימה הזו' }}.</p>{% endif %}
<script>(function(){ // the topics that were open stay open on the way back from a task card
  var key = 'tp-open-{{ s['id'] }}-{{ 'done' if view == 'done' else 'open' }}', all = document.querySelectorAll('.tp-g');
  try {
    var was = JSON.parse(sessionStorage.getItem(key) || '[]');
    all.forEach(function(x){ if (was.indexOf(x.dataset.k) >= 0) { x.open = true; } });
    all.forEach(function(x){ x.addEventListener('toggle', function(){
      sessionStorage.setItem(key, JSON.stringify([].filter.call(all, function(y){ return y.open; }).map(function(y){ return y.dataset.k; })));
    }); });
  } catch (e) {}
})();</script>
{% endif %}
</div>
"""

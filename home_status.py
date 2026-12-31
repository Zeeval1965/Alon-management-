"""What the site's dashboard page showed and the home page did not (the user, 31.12.2026: join them, no duplicates): how much is
done, the month of execution, the building's picture, the urgent tasks that were pinned, and the topics to follow. Whoever
opens the home sees it, the project managers included; nobody gains a page or an action by it."""
import datetime as dt
from collections import Counter

from flask import render_template_string, url_for
from markupsafe import Markup

core = None  # app.py, set by register()
TOPICS = 3  # topics that show before 'עוד'


def register(module):
    global core
    core = module


def topics(site_id):
    """The topics to follow that have something open, worst first: the same cards and order as the full dashboard."""
    c, today = core, dt.date.today().isoformat()
    tasks = c.outside_plans(site_id, c.db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL", (site_id,)).fetchall())
    open_t = [t for t in tasks if t["status"] not in c.CLOSED_STATUSES + c.INFO_STATUSES]
    ids = {t["id"] for t in open_t}
    open_t = [t for t in open_t if t["parent_task_id"] not in ids]
    stages = c.reached_stages(site_id)
    returned = {t["id"] for t in open_t if c.deferred_due(t, today, stages)}
    parked = {t["id"] for t in open_t if t["status"] == c.DEFERRED_STATUS} - returned
    untreated = {k for k in c.untreated_since(site_id, open_t) if k not in parked}
    late = {t["id"] for t in open_t if c.priority_of(t, today) <= 1} - parked
    topic_of = c.site_topics(site_id, tasks)
    seen = dict(c.db().execute("SELECT o.task_id, COUNT(*) FROM task_occurrences o JOIN meetings m ON m.id = o.meeting_id "
                               "WHERE m.site_id=? AND m.status='published' GROUP BY o.task_id", (site_id,)).fetchall())
    mentions = Counter()
    for t in tasks:
        mentions[topic_of[t["id"]]] += seen.get(t["id"], 1)
    cards = [{"name": n, "mentions": k, "url": url_for("site_view", site_id=site_id, f="all", topic=n) + "#open-h"} for n, k in mentions.items()]
    watch, _quiet = c.topic_watch(site_id, tasks, open_t, topic_of, c.task_schedules(site_id, today), late, untreated, returned, cards)
    return [x for x in watch if x["open"]]


def html(s):
    """(the project's state, the topics to follow) for the home page; an empty text for what there is nothing to show of."""
    site_id = s["id"]
    kp = core.site_kpis(site_id)
    total = kp["open"] + kp["closed"]
    month = core.construction_schedule(s)
    image = next((url_for("static", filename=f) for k, f in core.SITE_IMAGES.items() if k in s["name"]), None)
    pinned = core.outside_plans(site_id, core.db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND dash_flag=1 ORDER BY public_no", (site_id,)).fetchall())
    names = core.task_status_names("open")
    pinned = [t for t in pinned if t["status"] in names][:core.DASHBOARD_PIN_LIMIT]
    state = Markup(render_template_string(STATE, s=s, kp=kp, total=total, pct=round(100 * kp["closed"] / total) if total else 0,
                                          strip=core.construction_months_strip(s), month=month[1], end=month[0], image=image)) \
        if total or month[0] or image else ""
    watch = topics(site_id)
    return {"state": state, "pinned": Markup(render_template_string(PINNED, rows=pinned)) if pinned else "",
            "topics": Markup(render_template_string(FOLLOW, cards=watch, first=TOPICS)) if watch else ""}


STATE = """<section class="tg hst" id="g-state"><h2>מצב הפרויקט</h2>{% if image %}<img class="hpic" src="{{ image }}" alt="הדמיית הבניין">{% endif %}
{% if total %}<a class="hl" href="{{ url_for('site_search', site_id=s['id'], view='done') }}"><span>הושלמו <b>{{ kp.closed }}</b> מתוך {{ total }} משימות</span><b>{{ pct }}%</b></a>
<span class="hbar" role="img" aria-label="{{ pct }}% הושלמו"><i style="width:{{ pct }}%"></i></span>
<a class="hl" href="{{ url_for('site_search', site_id=s['id'], view='open') }}"><span>משימות פתוחות</span><b>{{ kp.open }}</b></a>{% endif %}
{% if strip %}<div class="hl"><span style="white-space:nowrap">חודש ביצוע <b>{{ month }}</b></span>{% if end %}<span class="note" title="לפי החוזה">סיום {{ end }}</span>{% endif %}</div>
<span class="hmon" aria-hidden="true">{% for m in strip %}<i class="{{ m }}"></i>{% endfor %}</span>{% endif %}</section>
<style>.hst .hpic{display:block;width:100%;height:130px;object-fit:cover;border-radius:10px;margin:2px 0 8px}
.hst .hl{display:flex;justify-content:space-between;align-items:center;gap:10px;min-height:44px;color:var(--ink);text-decoration:none}.hst a.hl:hover{background:#F7FAFC}
.hst .hbar{display:block;height:8px;background:#E8ECF1;border-radius:4px;overflow:hidden;margin:0 0 6px}.hst .hbar i{display:block;height:100%;background:#1E7A46}
.hst .hmon{display:flex;gap:2px;margin:0 0 6px}.hst .hmon i{flex:1;height:8px;border-radius:2px;background:#DDE3EA}.hst .hmon .done{background:#5B8DB8}.hst .hmon .cur{background:#B4560A}
@media (max-width:640px){.hst .hpic{height:96px}}</style>"""

PINNED = """<section class="tg" id="g-pinned"><h2>סומנו כדחופות <span class="n">{{ rows|length }}</span></h2>
{% for t in rows %}<a class="fcr" href="{{ url_for('task_view', task_id=t['id']) }}"><span class="ln">{{ task_line(t) }}</span></a>{% endfor %}</section>"""

FOLLOW = """{% macro line(c) %}<a class="fcr" href="{{ c.url }}"><span class="hd"><b>{{ c.name }}</b><span>{{ he_count(c.open, 'פתוחה אחת', 'פתוחות') }}</span></span>
{% if c.chips %}<span class="wchips">{% for ch in c.chips %}<span class="wchip {{ ch.tone }}">{{ ch.text }}</span>{% endfor %}</span>{% endif %}</a>{% endmacro %}
<section class="tg" id="g-topics"><h2>נושאים למעקב</h2>{% for c in cards[:first] %}{{ line(c) }}{% endfor %}
{% if cards|length > first %}<details class="fold"><summary>עוד {{ cards|length - first }} נושאים</summary>{% for c in cards[first:] %}{{ line(c) }}{% endfor %}</details>{% endif %}</section>"""

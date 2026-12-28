"""The same item recorded more than once, closed ones too (the user, 2026-12-28: a decision and an item for information
with the very same wording stood side by side in the decisions index). The other merge rules look at open tasks only.

A screen lists the groups and a manager ticks what to unite; nothing is united by itself:
  - "same":  word for word the same, at least MIN_EXACT_WORDS words. Ticked in advance;
  - "near":  nearly the same words, or one wording that holds the whole other one and adds to it. Not ticked;
  - "short": a heading or a tenant's change that repeats word for word. Not ticked: each may stand for another item.
"""

from flask import abort, flash, redirect, request, url_for

import task_hygiene

core = None  # app.py, set by register()
NEAR = 0.8  # share of the words, of both wordings together, that the two have in common
NOTE = "אותו סעיף נרשם יותר מפעם אחת"


def own_wording(topic, text):
    """Whether the words are enough to tell the item by: not a short heading, and not a tenant's change."""
    return (len(task_hygiene.exact_text(text).split()) >= task_hygiene.MIN_EXACT_WORDS
            and not task_hygiene.is_tenant({"topic": topic, "text": text}))


def is_decision(t):
    """As the decisions index reads it: by the status, or by the target the protocol gave."""
    return t["status"] == "החלטה" or (t["status"] != "לידיעה" and "החלטה" in (t["target_text"] or ""))


def in_index(t):
    return is_decision(t) or t["status"] == "לידיעה" or "לידיעה" in (t["target_text"] or "")


def recorded_twin(site_id, topic, text):
    """The decision or item for information of this site that already says the same, word for word, or None."""
    if not own_wording(topic, text):
        return None
    exact = task_hygiene.exact_text(text)
    return next((t for t in core.db().execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND status IN ('החלטה','לידיעה','בוצע') ORDER BY id DESC", (site_id,))
        if in_index(t) and own_wording(t["topic"], t["text"]) and task_hygiene.exact_text(t["text"]) == exact), None)


def keeper(tasks):
    """The one that stays: an open task before a closed one, a decision (it binds) before the rest, then the latest, then the fuller wording."""
    over = core.CLOSED_STATUSES + core.INFO_STATUSES
    return max(tasks, key=lambda t: (t["status"] not in over, is_decision(t), t["day"], len(t["text"] or ""), t["id"]))


def _could_be(a, b):
    """A quick look at the sets of words, before the texts are compared."""
    small, large = sorted((a["words"], b["words"]), key=len)
    return len(small) >= task_hygiene.GROWN_MIN_SHARE * len(large) and len(small & large) >= NEAR * len(small)


def _alike(a, b):
    if core.other_place(a["text"], b["text"]):
        return False
    if task_hygiene.grown_from(a["text"], b["text"]) or task_hygiene.grown_from(b["text"], a["text"]):
        return True
    wa, wb = a["words"], b["words"]
    if min(len(wa), len(wb)) < NEAR * max(len(wa), len(wb)) or len(wa & wb) < NEAR * len(wa | wb):
        return False
    return bool(wa & task_hygiene.NEGATIONS) == bool(wb & task_hygiene.NEGATIONS)


def groups(site_id):
    """[{"kind", "key", "keep", "rest"}], the sure ones first. key: the ids, so that a group that changed
    after the screen was opened is not united."""
    rows = [dict(t, day=t["meeting_date"] or (t["closed_at"] or t["created_at"] or "")[:10]) for t in core.outside_plans(site_id, core.db().execute(
        "SELECT t.*, m.meeting_date FROM tasks t LEFT JOIN meetings m ON m.id = t.last_meeting_id "
        "WHERE t.site_id=? AND t.merged_into IS NULL AND COALESCE(t.status,'') != 'בוטלה' ORDER BY t.id", (site_id,)).fetchall())]
    by_text = {}
    for t in rows:
        exact = task_hygiene.exact_text(t["text"])
        if exact:
            by_text.setdefault((own_wording(t["topic"], t["text"]), exact), []).append(t)
    found, single = [], []
    for (own, _), ts in by_text.items():
        if len(ts) > 1:
            found.append(("same" if own else "short", ts))
        elif own:
            single.append(dict(ts[0], words=set(task_hygiene.exact_text(ts[0]["text"]).split())))
    while single:
        ts = [single.pop()]
        for t in ts:  # grows while it is read: whoever is like any of the group joins it
            more = [x for x in single if _could_be(t, x) and _alike(t, x)]
            ts += more
            single = [x for x in single if x not in more]
        if len(ts) > 1:
            found.append(("near", ts))
    out = []
    for kind, ts in found:
        keep = keeper(ts)
        rest = sorted((t for t in ts if t is not keep), key=lambda t: (t["day"], t["id"]), reverse=True)
        out.append({"kind": kind, "key": "-".join(str(i) for i in sorted(t["id"] for t in ts)), "keep": keep, "rest": rest})
    order = ("same", "near", "short")
    out.sort(key=lambda g: (order.index(g["kind"]), g["keep"]["topic"] or "", g["keep"]["id"]))
    return out


PAGE_TPL = """
<style>.sg{display:block;background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:0 0 10px}
.sg>label{display:flex;gap:10px;align-items:flex-start;cursor:pointer}.sg input{width:22px;height:22px;min-height:0;margin:2px 0 0;flex:none}
.sg .tx{line-height:1.5;overflow-wrap:anywhere}.sg ul{margin:8px 0 0;padding:0;list-style:none}.sg li{padding:6px 0;border-top:1px solid var(--line)}
.sg li b{color:#1B5E20}.sg .df{margin:4px 0 0;line-height:1.5;color:var(--gray)}</style>
<p class="note">סעיפים שנרשמו יותר מפעם אחת, גם החלטות, לידיעה ומשימות סגורות. שום דבר לא מאוחד לבד: רק מה שמסומן כאן, אחרי לחיצה על הכפתור.
באיחוד נשאר סעיף אחד, וכל התאריכים, ההערות והקבצים של האחרים עוברים אליו.</p>
{% macro line(t) %}<a href="{{ url_for('task_view', task_id=t['id']) }}">{{ t|pubno }}</a> · {{ t['status'] }}{% if t['day'] and t['day']|ddmmyy not in t|pubno %} · {{ t['day']|ddmmyy }}{% endif %}{% if t['assignee_text'] %} · <bdi>{{ t['assignee_text'] }}</bdi>{% endif %}{% endmacro %}
{% if found %}<form method="post">
{% for kind, title, text in kinds %}{% set part = found|selectattr('kind', 'equalto', kind)|list %}{% if part %}
<h2>{{ title }} <span class="note">{{ part|length }}</span></h2><p class="note">{{ text }}</p>
{% for x in part %}<div class="sg"><label><input type="checkbox" name="group" value="{{ x.key }}"{% if kind == 'same' %} checked{% endif %}><span class="tx">{{ x.keep['text'] }}</span></label>
<ul><li><b>נשאר:</b> {{ line(x.keep) }}</li>{% for t in x.rest %}<li>מתאחד אליו: {{ line(t) }}{% if kind == 'near' %}<div class="df">{{ t['text'] }}</div>{% endif %}</li>{% endfor %}</ul></div>{% endfor %}{% endif %}{% endfor %}
<p><button>איחוד מה שסומן</button></p></form>
{% else %}<p>לא נמצאו סעיפים כאלה.</p>{% endif %}
"""
KINDS = [("same", "אותו נוסח בדיוק", "מסומנים מראש. אפשר להוריד סימון."),
         ("near", "נוסח כמעט זהה, או נוסח שנוספו לו מילים", "לא מסומנים. כדאי לקרוא את שני הנוסחים לפני שמסמנים."),
         ("short", "כותרות קצרות ושינויי דיירים", "לא מסומנים. אותה כותרת יכולה לעמוד על עניינים שונים.")]


def same_items_view(site_id):
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not core.is_task_manager(core.current_contact(), site_id):
        abort(403)
    found = groups(site_id)
    if request.method == "POST":
        by_key, picked = {x["key"]: x for x in found}, dict.fromkeys(request.form.getlist("group"))
        done = [by_key[k] for k in picked if k in by_key]
        for x in done:
            core.merge_tasks(x["keep"]["id"], [t["id"] for t in x["rest"]], NOTE)
        core.db().commit()
        n = sum(len(x["rest"]) for x in done)
        flash((f"{core.he_count(n, 'רישום כפול אחד אוחד', 'רישומים כפולים אוחדו')}." if done else "לא סומן דבר, ולא אוחד דבר.")
              + (" חלק מהרשימה השתנה בינתיים ולא אוחד." if len(done) < len(picked) else ""))
        return redirect(url_for("same_items_view", site_id=site_id))
    return core.page("סעיפים זהים - " + s["name"], PAGE_TPL, s=s, found=found, kinds=KINDS)


def index_note(site_id, me):
    """How many entries of the decisions index are recorded more than once in the same or nearly the same words, for whoever may unite them."""
    if not core.may_open(me, site_id, "same_items_view") or me["is_guest"]:
        return 0
    return sum(1 for x in groups(site_id) if x["kind"] != "short"
               and any(in_index(t) for t in [x["keep"], *x["rest"]]))


def register(app, module):
    global core
    core = module
    app.add_url_rule("/sites/<int:site_id>/same-items", "same_items_view", same_items_view, methods=["GET", "POST"])

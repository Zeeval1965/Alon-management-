"""ביצוע וכסף: one opening page that says where the work stands against what was paid and what needs attention, and the
same four tabs on every page of the subject (the user, 1.1.2027: "תסדר שיהיה פלט אפקטיבי"). The numbers are the ones the
three pages under it work with; nothing is calculated here in another way. Who may open it is decided by the "money" switch."""
from flask import abort, render_template_string, url_for
from markupsafe import Markup

import role_caps

core = None  # app.py, set by register()
ROWS = 5  # rows of a list before the rest folds

TABS = (("site_money", "תמונת מצב"), ("site_payments", "חשבונות"), ("plan_vs_paid_page", "מול הלוח"), ("building_map_page", "בניינים"))


def register(module):
    global core
    core = module
    module.app.add_url_rule("/sites/<int:site_id>/money", "site_money", site_money)


def tabs(site_id, on):
    """The four pages in one fixed order, the open one marked: the same row on each of them."""
    return Markup(render_template_string("""<nav class="mtabs" aria-label="דפי ביצוע וכסף">{% for ep, name in tabs %}<a href="{{ url_for(ep, site_id=sid) }}"{% if ep == on %} class="on" aria-current="true"{% endif %}>{{ name }}</a>{% endfor %}</nav>
<style>.mtabs{display:grid;grid-template-columns:repeat(4,auto);background:#E3EBF3;border-radius:14px;padding:4px;gap:2px;margin:0 0 14px}
.mtabs a{display:flex;align-items:center;justify-content:center;min-height:44px;padding:0 4px;border-radius:11px;color:#36404D;text-decoration:none;font-weight:600;font-size:min(1rem,4.1vw);white-space:nowrap}
.mtabs a.on{background:#fff;color:#1D4F7C;font-weight:700;box-shadow:0 1px 3px rgba(20,40,70,.18)}.mtabs a:not(.on):hover{background:#D3DFEB}
@media (min-width:760px){.mtabs{display:inline-grid;grid-template-columns:repeat(4,minmax(8rem,auto))}.mtabs a{font-size:1rem}}@media print{.mtabs{display:none}}</style>""",
                                         tabs=TABS, sid=site_id, on=on))


def millions(n):
    """An amount to read at a glance: '40.8 מיליון', '696 אלף'."""
    return f"{n / 1e6:.1f} מיליון" if abs(n) >= 999_500 else f"{n / 1e3:,.0f} אלף" if abs(n) >= 1000 else f"{n:,.0f}"


def chapters_behind(site_id, pvp):
    """The chapters behind the schedule, in the order of schedule_position (the critical path first), with what was planned and paid."""
    pos = core.schedule_position(site_id)
    if not (pvp and pos):
        return []
    rows = {core._short_trade(r["label"]): r for r in pvp["rows"]}
    return [{"name": name, "words": f"מאחר {core.months_words(n)}" if n else "עוד לא התחיל", "crit": crit,
             "plan": rows[name]["plan"], "paid": rows[name]["paid"]} for name, n, crit in pos["behind"] if name in rows]


def attention(site_id, me, pending, check, buildings):
    """What waits for somebody, each with the page where it is done. Only what this person may do or open."""
    edit, out = role_caps.can(me, "money_edit", site_id) and not me["is_guest"], []
    pay = url_for("site_payments", site_id=site_id)
    he = core.he_count
    if pending and edit:
        out.append({"text": he(len(pending), "פרק אחד בחשבון מחכה לאישור", "פרקים בחשבון מחכים לאישור"), "why": "עד האישור הם לא נספרים", "do": "לאישור", "url": pay + "#approve-h"})
    wait = core.refine_waiting(site_id) if edit else None
    if wait:
        out.append({"text": f"חשבון {wait[0]} מחכה לדיוק", "why": "כמה שאלות קצרות, וההצעה כבר מסומנת", "do": "לדיוק", "url": url_for("invoice_refine", site_id=site_id)})
    bad = [r for r in check["rows"] if r["issues"]] if check else []
    if bad:
        out.append({"text": he(len(bad), "חשבון אחד לא מסתדר", "חשבונות לא מסתדרים"), "why": f"חשבון {bad[-1]['no']}: {bad[-1]['issues'][0]}", "do": "לבדיקה", "url": pay + "#check-h"})
    if not buildings and edit:
        out.append({"text": "אין לוח זמנים לאתר", "why": "בלעדיו אי אפשר לדעת אם מקדימים או מאחרים", "do": "להעלאה", "url": pay + "#upload"})
    if role_caps.can(me, "board", site_id):
        watch, board = core.site_pay_watch(site_id), url_for("supervisor_board", site_id=site_id)
        if watch["gone"]:
            out.append({"text": he(len(watch["gone"]), "משימה אחת ירדה מהפרוטוקול, והעבודה שלה עוד משולמת", "משימות ירדו מהפרוטוקולים, והעבודה שלהן עוד משולמת"), "why": "כנראה לא הסתיימו", "do": "לרשימה", "url": board + "#stage-h"})
        if watch["paid_open"]:
            out.append({"text": he(len(watch["paid_open"]), "משימה פתוחה אחת שהסעיף שלה שולם במלואו", "משימות פתוחות שהסעיף שלהן שולם במלואו"),
                        "why": "כדאי לבדוק אם אפשר לסגור", "do": "לרשימה", "url": board + "#stage-h"})
    return out


def site_money(site_id):
    c = core
    s = c.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me = c.current_contact()
    if not role_caps.can(me, "money", site_id):
        abort(403)
    chapters = c.invoice_chapter_table(site_id)
    check = c.invoice_check(site_id) if chapters else None
    buildings = c.db().execute("SELECT 1 FROM schedule_acts WHERE site_id=? LIMIT 1", (site_id,)).fetchone()
    pvp = c.plan_vs_paid(site_id) if chapters else None
    split = c.paid_split(chapters)  # the percent is of the contract's work; extra works are paid on top of it
    amount, cum = split["amount"], split["cum"]
    last = check["rows"][-1] if check else None
    before = check["rows"][-2] if check and len(check["rows"]) > 1 else None
    moved = sorted((x for x in chapters if (x["month"] or 0) >= 1), key=lambda x: -x["month"])
    for x in moved:
        x["was"] = round(100 * (x["cum"] - x["month"]) / x["amount"]) if x["amount"] else 0
    builds = [{"label": x["label"], "now": [(c.FLOOR_LABEL(k), dict(x["floors"])[k]) for k in reversed(x["now"])], "next": c.FLOOR_LABEL(x["next"]) if x["next"] else ""}
              for x in c.site_floors(site_id).values()] if chapters else []
    headline = c.plan_headline(pvp, c.floor_pace.worst(site_id))
    return c.page("ביצוע וכסף", TPL, s=s, tabs=tabs(site_id, "site_money"), headline=headline, pvp=pvp, slabs=c.floor_pace.brief(site_id) if chapters else [], span=c.floor_pace.span, LATE=c.floor_pace.LATE_DAYS, last=last, before=before, amount=amount, cum=cum, split=split,
                  pct=round(100 * cum / amount) if amount else 0, was=round(100 * (cum - max(0, split["month"])) / amount, 1) if amount else 0,
                  moved=moved, builds=builds, procs=c.next_processes(site_id, pvp) if chapters else [], behind=chapters_behind(site_id, pvp), rows=ROWS, mil=millions,
                  todo=attention(site_id, me, c.pending_chapters(site_id), check, buildings) if chapters else [], has_schedule=bool(buildings),
                  due=c.invoice_banner(site_id, me) if chapters else "", edit=role_caps.can(me, "money_edit", site_id), report=c.dev_report.status(site_id, me) if last or c.dev_report.planning_days(site_id) else "")


TPL = """
<style>
.mn .tg{background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px 14px;min-width:0}
.mn h2{margin:0 0 2px;font-size:1.125rem;display:flex;gap:8px;align-items:baseline;flex-wrap:wrap}.mn h2 a{margin-inline-start:auto;font-size:.875rem;font-weight:400}
.mn .col{display:grid;gap:12px;grid-template-columns:minmax(0,1fr);align-content:start}
@media (max-width:999px){.mn .col{display:contents}.mn .last{order:1}.mn .cwg{gap:12px}}
.mn .fig{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:4px 14px}.mn .fig small{display:block;color:var(--gray);font-size:.875rem}.mn .fig b{font-size:min(1.5rem,6vw);line-height:1.25;white-space:nowrap}
.mn .pb{position:relative;display:block;height:10px;border-radius:5px;background:#E8ECF1;overflow:hidden;margin:10px 0 4px}.mn .pb i,.mn .pb em{position:absolute;inset-block:0}.mn .pb i{inset-inline-start:0;background:#1D4E89}.mn .pb em{background:#E08A2E}
.mn .r{display:block;padding:9px 0;border-top:1px solid #EEF0F3;color:var(--ink);text-decoration:none}.mn a.r:hover{background:#F7FAFC}
.mn h2+.r,.mn h2+p+.r{border-top:0}
.mn .hd{display:flex;justify-content:space-between;gap:10px;align-items:baseline}.mn .hd>:last-child{white-space:nowrap;text-align:end}.mn .r small{display:block;color:var(--gray);font-size:.875rem}
.mn .bad{color:#B3261E;font-weight:700}.mn .k{display:inline-block;border-radius:999px;padding:0 8px;font-size:.8125rem;background:#FCE8E6;color:#B3261E;font-weight:600;white-space:nowrap}
.mn .go{display:flex;gap:12px;align-items:center;min-height:44px}.mn .go>span:first-child{flex:1;min-width:0}.mn .go b{display:block}.mn .go .do{flex:none;border-radius:999px;background:var(--brand);color:#fff;font-weight:600;padding:7px 16px}
.mn details>summary{min-height:44px;display:flex;align-items:center;cursor:pointer;color:var(--brand);font-weight:600;border-top:1px solid #EEF0F3}
.mn .b2{position:relative;display:block;height:8px;border-radius:4px;background:#E8ECF1;margin:5px 0 3px}.mn .b2 i{position:absolute;inset-block:0;inset-inline-start:0;border-radius:4px;background:#1D4E89}.mn .b2 em{position:absolute;inset-block:-3px;width:3px;border-radius:2px;background:#16202B;margin-inline-start:-1px}
.mn .f{display:flex;flex-wrap:wrap;gap:6px;margin-top:4px}.mn .f span{border-radius:9px;padding:3px 10px;font-size:.9375rem;background:#FFE3C2;color:#5A3200}.mn .f .nx{background:#fff;border:1px dashed #1D4E89;color:#1D4E89;padding:2px 9px}
</style>
<div class="mn cw">{{ tabs }}
{% macro rep() %}<section class="tg" id="m-report"><a class="r go" style="border-top:0;padding:0" href="{{ url_for('developer_report', site_id=s['id']) }}"><span><b>דוח חודשי ליזמים</b><small>{{ report }}</small></span><span class="do">לדוח</span></a></section>{% endmacro %}
{% if not last %}{% if report %}<div style="margin-bottom:12px">{{ rep() }}</div>{% endif %}<section class="tg"><h2>עוד לא נקלטו חשבונות</h2><p class="note" style="margin:4px 0 10px">אחרי החשבון הראשון ולוח הזמנים יופיעו כאן: כמה שולם, אם מקדימים או מאחרים, מה בביצוע ומה הבא.</p>{% if edit %}<a class="btn primary" href="{{ url_for('site_payments', site_id=s['id']) }}#upload">העלאת חשבון או לוח זמנים</a>{% endif %}</section>
{% else %}
<div class="cwg side-m"><div class="col">
<section class="tg" id="m-paid"><div class="fig"><div><small>שולם עד היום</small><b>{{ mil(cum + split.extra) }} ₪</b></div>{% if last.month_amount is not none %}<div><small>מזה ב-{{ last.month }}</small><b>{{ mil(last.month_amount) }} ₪</b>{% if before and before.month_amount is not none %}<small>חודש קודם: {{ mil(before.month_amount) }}</small>{% endif %}</div>{% endif %}</div>
<span class="pb" role="img" aria-label="שולם {{ pct }}% מהחוזה"><i style="width:{{ was }}%"></i>{% if moved %}<em style="inset-inline-start:{{ was }}%;width:{{ (100 * cum / amount - was)|round(1) if amount else 0 }}%"></em>{% endif %}</span>
<div class="hd"><span><b>{{ pct }}%</b> מהחוזה ({{ mil(amount) }} ₪)</span></div>
{% if split.extra >= 1 %}<div class="r" id="m-extra" style="margin-top:8px"><div class="hd"><b>מזה עבודות נוספות</b><b>{{ mil(split.extra) }} ₪</b></div><small>מעבר לחוזה, ולא נספרות באחוז או מול הלוח</small></div>{% endif %}
<p class="note" style="margin:6px 0 0">לפי חשבון {{ last.no }}, כולל מקדמות ובלי הצמדות{{ '. מול הלוח סופרים בלי המקדמות' if pvp }}</p>{{ due }}</section>
{% if todo %}<section class="tg" id="m-todo"><h2>לטיפול</h2>{% for x in todo %}<a class="r go" href="{{ x.url }}"><span><b>{{ x.text }}</b><small>{{ x.why }}</small></span><span class="do">{{ x.do }}</span></a>{% endfor %}</section>{% endif %}
{% if pvp %}<section class="tg" id="m-behind"><h2>{{ 'מאחרים אחרי הלוח' if behind else 'אין פרק שמאחר אחרי הלוח' }}{% if behind %} <span class="k">{{ behind|length }}</span>{% endif %}<a href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}">כל הפרקים</a></h2>
{% macro late(x) %}<div class="r"><div class="hd"><b>{{ x.name }}{% if x.crit %} <span class="k">נתיב קריטי</span>{% endif %}</b><span class="bad">{{ x.words }}</span></div>
<span class="b2" aria-hidden="true"><i style="width:{{ x.paid }}%"></i><em style="inset-inline-start:{{ x.plan }}%"></em></span><small>שולם {{ x.paid }}% · לפי הלוח {{ x.plan }}% (הקו)</small></div>{% endmacro %}
{% for x in behind[:rows] %}{{ late(x) }}{% endfor %}{% if behind|length > rows %}<details><summary>עוד {{ behind|length - rows }}</summary>{% for x in behind[rows:] %}{{ late(x) }}{% endfor %}</details>{% endif %}</section>{% endif %}
{% if moved %}<section class="tg last" id="m-moved"><h2>על מה שולם ב-{{ last.month }}<a href="{{ url_for('site_payments', site_id=s['id']) }}">כל הפרקים</a></h2>
{% for x in moved[:rows] %}<div class="r hd"><span><b>{{ x.label or 'ללא פרק' }}</b><small>{{ 'מעבר לחוזה' if x.extra and not x.amount else 'התחיל, ' ~ x.pct ~ '%' if not x.was else 'מ-' ~ x.was ~ '% ל-' ~ x.pct ~ '%' if x.was != x.pct else x.pct ~ '%' }}</small></span><b>{{ mil(x.month) }} ₪</b></div>{% endfor %}
{% if moved|length > rows %}<p class="note" style="margin:6px 0 0">ועוד {{ mil(moved[rows:]|sum(attribute='month')) }} ₪ ב{{ 'פרק אחד' if moved|length - rows == 1 else '-' ~ (moved|length - rows) ~ ' פרקים' }}</p>{% endif %}</section>{% endif %}
</div><div class="col">
{% if builds %}<section class="tg" id="m-floors"><h2>איפה השלד עומד<a href="{{ url_for('building_map_page', site_id=s['id']) }}">מפת בניינים</a></h2>
{% for b in builds %}<div class="r"><b>{{ b.label }}</b><div class="f">{% for n, p in b.now %}<span>{{ n }}, {{ p }}%</span>{% endfor %}{% if b.next %}<span class="nx">הבאה: {{ b.next }}</span>{% endif %}</div></div>{% endfor %}</section>{% endif %}
{% if slabs %}<section class="tg" id="m-slabs"><h2>קצב היציקות<a href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}#floors-h">לפי קומות</a></h2>
{% for b in slabs %}<div class="r"><div class="hd"><b>{{ b.label if b.key else 'איחור מצטבר' }}</b><span{% if b.late is not none and b.late >= LATE %} class="bad"{% endif %}>{{ 'אין נתון' if b.late is none else ('מאחר ' if b.late >= LATE else 'מקדים ' if b.late <= -LATE else 'לפי הלוח') ~ (span(b.late) if b.late|abs >= LATE else '') }}</span></div>
<small>מול {{ b.bases[0].name }}{% if b.cur %} · עוד לא נוצקה: {{ b.cur.label }}{% endif %}</small>{% if b.step_late is not none %}<small>השלב הנוכחי: {{ 'באיחור של ' ~ span(b.step_late) if b.step_late > 0 else 'בזמן' }}</small>{% endif %}</div>{% endfor %}</section>{% endif %}
{% if procs %}<section class="tg" id="m-next"><h2>מה מגיע, ומה לסגור לפני</h2>
{% for p in procs %}<a class="r" href="{{ url_for('plan_vs_paid_page', site_id=s['id']) }}#next-{{ loop.index }}"><b>{{ p.title }}</b><small>{% if p.n_tasks or p.n_records %}{{ he_count(p.n_tasks, 'משימה פתוחה אחת', 'משימות פתוחות') if p.n_tasks }}{{ ' · ' if p.n_tasks and p.n_records }}{{ he_count(p.n_records, 'החלטה או פריט לידיעה אחד', 'החלטות ופריטים לידיעה') if p.n_records }}{% else %}אין משימות פתוחות בנושא{% endif %}</small></a>{% endfor %}</section>{% endif %}
{{ rep() }}
</div></div>{% endif %}</div>"""

"""השלד לפי קומות: where the skeleton stands by what was cast, not by money (the user, 1.1.2027: a floor is done only once its
concrete is cast; a slab is three equal parts, formwork, rebar, casting). Two delays, never mixed: the one of the step under way,
counted from the day the slab before it was cast, and the one gathered since the start, against the contract's schedule with the
approved extension when its gap from the uploaded one is known, and against the uploaded one. The schedule gives the days; the invoices give the order and an estimate of the step."""
import datetime as dt
import re

from flask import abort, flash, redirect, render_template_string, request, url_for
from markupsafe import Markup

import role_caps

core = None  # app.py, set by register()
CAST = 95       # percent paid from which a slab counts as cast, as long as nobody recorded its state on site
LATE_DAYS = 7   # fewer days than this are not a delay
STEPS = (("form", "טפסנות בעבודה"), ("rebar", "ברזל בעבודה"), ("cast", "נוצקה"))
STEP_TOP = {"form": 100 / 3, "rebar": 200 / 3}  # the most a slab can be worth while this step is not finished
PARTS = ("טפסנות", "ברזל", "יציקה")


def register(module):
    global core
    core = module
    module.app.add_url_rule("/sites/<int:site_id>/slab", "slab_save", slab_save, methods=["POST"])


def _date(iso):
    try:
        return dt.date.fromisoformat((iso or "")[:10])
    except ValueError:
        return None


def months(days):
    """Days as months, to the nearest half."""
    return int(abs(days) / 30.44 * 2 + 0.5) / 2


def words(n):
    """6 -> '6 חודשים', 6.5 -> '6 חודשים וחצי'."""
    whole = int(n)
    return "חצי חודש" if n == 0.5 else core.months_words(whole) + (" וחצי" if n != whole else "")


def contract_day(site, day):
    """A date of the uploaded schedule as the contract's own schedule has it, with the approved extension added."""
    day -= dt.timedelta(days=site["contract_gap_days"])
    m = day.month - 1 + (site["extension_months"] or 0)
    y, m = day.year + m // 12, m % 12 + 1
    return dt.date(y, m, min(day.day, ((dt.date(y, m, 28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)).day))


def behind(today, cur, prev, on):
    """Days behind a schedule whose dates are on(date): + behind, - ahead. By the slab not cast yet once its day passed, else by
    the last one cast; None when neither has a date."""
    if cur and cur["plan"] and today > on(cur["plan"]):
        return (today - on(cur["plan"])).days
    if prev and prev["plan"] and (prev["cast"] or prev["month"]):
        return ((prev["cast"] or prev["month"]) - on(prev["plan"])).days
    return None


def span(days):
    """'178 ימים, כ-6 חודשים'; only the days when they are less than a month and a half."""
    n = abs(days)
    text = "יום אחד" if n == 1 else f"{n} ימים"
    return text if n < 45 else f"{text}, כ-{words(months(n))}"


def slab_codes(hist, chapters):
    """{floor: [items]} of the slabs, where the invoice lists them apart from the columns and walls ('רצפה ק"א'); {} where it does not."""
    out = {}
    for code, it in hist["items"].items():
        d = it["desc"]
        if it["chapter"] in chapters and re.search("רצפ|ריצפ|יציקת רפסודה", d) and "חפירה" not in d and core._floor_key(d):
            out.setdefault(core._floor_key(d), []).append(code)
    return out if len(out) >= 3 else {}


def planned_casts(acts, order, by_slab):
    """{floor: the day the schedule ends its casting}. by_slab: the slab that carries a floor is the ceiling of the one under it;
    else a floor is its walls and ceiling together, as the invoice pays it."""
    up = sorted(order, key=core.FLOOR_ORDER)
    above, out = lambda k: next((u for u in up if core.FLOOR_ORDER(u) > core.FLOOR_ORDER(k)), None), {}
    for name, end in acts:
        k = core._floor_key(name)
        if not k or not end or re.search("גבס|טפסנות|זיון|איטום|צבע|כלונסאות|חוזק|חפירה למפלס", name):
            continue
        if by_slab:
            # the finishing trades have ceilings too ('תקרה אקוסטית'): only the schedule's structure rows are castings
            k = above(k) if re.search("תקר", name) and re.search("שלד|ביסוס|בטון|יציק", name) else None
        elif not (re.search("קירות", name) or k == "raft"):
            continue
        if k in order:
            out[k] = max(out.get(k, end), end)
    return out


def buildings(site_id, today=None):
    """One entry per building whose skeleton the invoices break down by floor and whose schedule dates it; [] without them."""
    c, today = core, today or dt.date.today()
    floors, hist = c.site_floors(site_id), c.approved_history(site_id)
    if not floors or not hist:
        return []
    marked = c.advance_pcts(site_id)
    _f, skel, pct = c.skeleton_floors(hist, marked=marked)
    last_no = hist["invoices"][-1][0]
    acts = {}
    for r in c.db().execute("SELECT building, name, planned_end FROM schedule_acts WHERE site_id=?", (site_id,)):
        acts.setdefault(r["building"], []).append((r["name"] or "", _date(r["planned_end"])))
    said = {(r["building"], r["floor"]): r for r in c.db().execute("SELECT * FROM slab_state WHERE site_id=?", (site_id,))}
    site = c.db().execute("SELECT delivery_date, contract_gap_days, extension_months FROM sites WHERE id=?", (site_id,)).fetchone()
    out = []
    for b, x in floors.items():
        mine = acts.get(b) if b else next(iter(acts.values()), None) if len(acts) == 1 else None
        if not mine:
            continue
        slabs = slab_codes(hist, set(skel[b]))
        paid = {k: sum(pct.get(i, 0) * hist["items"][i]["amount"] for i in v) / (sum(hist["items"][i]["amount"] for i in v) or 1)
                for k, v in slabs.items()} or {k: p for k, p in x["floors"]}
        order = sorted((k for k in paid if k not in x["kept"] and not (x["up"] is False and c._floor_zone(k) != "basement")),
                       key=c.FLOOR_ORDER, reverse=x["up"] is False)
        plan = planned_casts(mine, order, bool(slabs))
        rows = []
        for k in order:
            s = said.get((b, k))
            step = s["step"] if s else ""
            cast = _date(s["cast_date"]) if step == "cast" else None
            month = None
            if not step and paid[k] >= CAST:  # not recorded: the invoice that paid it in full tells the month, unless it is the first one here
                i = next((i for i, p in enumerate(x["series"].get(k, [])) if p >= CAST), None)
                month = c._month_end(x["months"][i]) if i else None
            rows.append({"k": k, "label": slab_name(k, bool(slabs)), "plan": plan.get(k), "paid": round(paid[k]), "step": step,
                         "cast": cast, "month": month, "done": step == "cast" or (not step and paid[k] >= CAST)})
        # a slab stands on the one before it: whatever is under a cast one is cast too
        top = max((i for i, r in enumerate(rows) if r["done"]), default=-1)
        for r in rows[:top]:
            r["done"] = True
        cur, prev = rows[top + 1] if top + 1 < len(rows) else None, rows[top] if top >= 0 else None
        end, deliver = max(e for _n, e in mine if e), _date(site["delivery_date"])
        update = behind(today, cur, prev, lambda day: day)
        bases = [{"kind": "update", "name": f"הלוח שהועלה, סיום {end.strftime('%d.%m.%Y')}", "late": update, "day": cur and cur["plan"]}]
        if site["contract_gap_days"] is not None:  # the contract's schedule leads, the updated one is shown beside it
            on = lambda day: contract_day(site, day)
            ext = site["extension_months"] or 0
            bases.insert(0, {"kind": "contract", "name": "הלוח החוזי" + (f" ועוד הארכה של {core.months_words(ext)}" if ext else ""),
                             "late": behind(today, cur, prev, on), "day": on(cur["plan"]) if cur and cur["plan"] else None})
        due = prev["cast"] + (cur["plan"] - prev["plan"]) if cur and prev and prev["cast"] and cur["plan"] and prev["plan"] else None
        over = None if not cur or cur["step"] not in STEP_TOP or not slabs else cur["paid"] - STEP_TOP[cur["step"]]
        out.append({"key": b, "label": x["label"], "rows": rows, "cur": cur, "prev": prev, "late": bases[0]["late"], "due": due, "slabs": bool(slabs),
                    "step_days": (cur["plan"] - prev["plan"]).days if due else None, "step_late": (today - due).days if due else None,
                    "end": end, "deliver": deliver, "bases": bases, "on": (lambda day: contract_day(site, day)) if len(bases) > 1 else (lambda day: day),
                    "forecast": end + dt.timedelta(days=update) if cur and (update or 0) >= LATE_DAYS else None,
                    "parts": parts(cur) if cur and slabs else None, "over": over if over and over >= 5 else None, "no": last_no})
    return out


def slab_name(k, by_slab):
    if not by_slab or k == "raft":
        return core.FLOOR_LABEL(k)
    return "רצפת " + ("קומת קרקע" if k == "g" else "הגג" if k == "roof" else core.FLOOR_LABEL(k))


def parts(r):
    """[(name, percent of it)] of a slab's three equal parts: as recorded on site, else by the percent paid."""
    if r["step"] == "form":
        return [(PARTS[0], None), (PARTS[1], 0), (PARTS[2], 0)]  # under way, nobody says how far
    if r["step"] == "rebar":
        return [(PARTS[0], 100), (PARTS[1], None), (PARTS[2], 0)]
    return [(n, round(max(0, min(100, r["paid"] * 3 - 100 * i)))) for i, n in enumerate(PARTS)]


def worst(site_id):
    """The building furthest behind its leading schedule by its slabs, in months; None when none is a month behind."""
    late = [b for b in buildings(site_id) if (b["late"] or 0) >= LATE_DAYS and months(b["late"]) >= 1]
    b = max(late, key=lambda x: x["late"]) if late else None
    return b and {"months": months(b["late"]), "label": b["label"] if b["key"] else "", "base": b["bases"][0]["name"],
                  "short": "הלוח החוזי" if b["bases"][0]["kind"] == "contract" else "הלוח שהועלה"}


def slab_save(site_id):
    c, me = core, core.current_contact()
    c.db().execute("SELECT 1 FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not role_caps.can(me, "money_edit", site_id) or me["is_guest"]:
        abort(403)
    b, k, step = request.form.get("building", ""), request.form.get("floor", ""), request.form.get("step", "")
    row = next((r for x in buildings(site_id) if x["key"] == b for r in x["rows"] if r["k"] == k), None)
    if not row or step not in ("",) + tuple(s for s, _n in STEPS):
        abort(400)
    back = redirect(url_for("plan_vs_paid_page", site_id=site_id) + "#floors-h")
    day = _date(request.form.get("cast_date")) if step == "cast" else None
    if step == "cast" and (not day or day > dt.date.today()):
        flash("צריך תאריך יציקה, ולא תאריך עתידי.")
        return back
    if step:
        c.db().execute("INSERT OR REPLACE INTO slab_state(site_id, building, floor, step, cast_date, set_by, set_at) VALUES (?,?,?,?,?,?,?)",
                       (site_id, b, k, step, day.isoformat() if day else None, me["email"], dt.datetime.now().isoformat(timespec="minutes")))
    else:
        c.db().execute("DELETE FROM slab_state WHERE site_id=? AND building=? AND floor=?", (site_id, b, k))
    c.audit(site_id, "מצב יציקה", f"{row['label']}: " + (dict(STEPS).get(step) or "לפי החשבון") + (f" {day.strftime('%d.%m.%Y')}" if day else ""))
    c.db().commit()
    flash(f"✓ נשמר: {row['label']}")
    return back


def html(site_id, edit, today=None):
    bs = buildings(site_id, today)
    return Markup(render_template_string(TPL, bs=bs, sid=site_id, edit=edit, span=span, STEPS=STEPS, LATE=LATE_DAYS,
                                         today=(today or dt.date.today()).isoformat())) if bs else ""


def brief(site_id):
    """The same finding in two lines, for the opening page."""
    return [b for b in buildings(site_id) if b["late"] is not None or b["step_late"] is not None]


TPL = """<style>
.flp{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;margin:0 0 16px}.flp h2{margin:0;font-size:1.125rem}.flp h3{margin:12px 0 6px;font-size:1rem}
.flp .two{display:grid;gap:10px;grid-template-columns:minmax(0,1fr);margin:10px 0}@media (min-width:760px){.flp .two{grid-template-columns:repeat(2,minmax(0,1fr))}}
.flp .two>div{background:#F5F7FA;border-radius:10px;padding:10px 12px}.flp .two small{display:block;color:var(--gray);font-size:.875rem}.flp .two b{display:block;font-size:1.25rem;line-height:1.35}.flp .hot{color:#B42318}.flp .ok{color:#1E7A46}
.flp .pt{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px;margin:6px 0}.flp .pt span{font-size:.875rem;text-align:center}.flp .pt i{display:block;height:10px;border-radius:5px;background:#E8ECF1;overflow:hidden;margin:0 0 3px}.flp .pt i u{display:block;height:100%;background:#1D4E89}.flp .pt .run{background:repeating-linear-gradient(45deg,#1D4E89 0 5px,#A9C1DA 5px 10px)}
.flp .ln{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:0 12px;padding:8px 0;border-top:1px solid #EEF0F3}.flp .ln small{grid-column:1/-1;color:var(--gray);font-size:.875rem}
.flp .warn{background:#FEF0E6;color:#8A3D05;border-radius:10px;padding:8px 12px;margin:8px 0}
.flp form{display:flex;flex-wrap:wrap;gap:8px;align-items:end;margin:8px 0 0}.flp form label{flex:1 1 9rem;font-size:.875rem;color:var(--gray)}.flp form select,.flp form input{display:block;width:100%;min-height:44px;font-size:1rem}
.flp summary{min-height:44px;display:flex;align-items:center;cursor:pointer;color:var(--brand);font-weight:600}
</style><section class="flp"><h2 id="floors-h">השלד לפי קומות</h2><p class="note" style="margin:2px 0 0">קומה נחשבת גמורה רק אחרי היציקה.</p>
{% macro d(x) %}{{ x.strftime('%d.%m.%Y') }}{% endmacro %}
{% macro state(b, r) %}<form method="post" action="{{ url_for('slab_save', site_id=sid) }}"><input type="hidden" name="building" value="{{ b.key }}"><input type="hidden" name="floor" value="{{ r.k }}">
<label>מצב באתר<select name="step"><option value="">לפי החשבון</option>{% for v, n in STEPS %}<option value="{{ v }}"{% if r.step == v %} selected{% endif %}>{{ n }}</option>{% endfor %}</select></label>
<label>תאריך יציקה<input type="date" name="cast_date" max="{{ today }}" value="{{ r.cast or '' }}" oninput="if(this.value)this.form.step.value='cast'"></label><button>שמירה</button></form>{% endmacro %}
{% for b in bs %}{% if bs|length > 1 %}<h3>{{ b.label }}</h3>{% endif %}
<div class="two"><div><small>איחור מצטבר מול {{ b.bases[0].name }}</small>{% if b.late is none %}<b>אין נתון</b><small>חסר תאריך יציקה או תאריך בלוח</small>{% elif b.late >= LATE %}<b class="hot">{{ span(b.late) }}</b>{% elif b.late <= -LATE %}<b class="ok">מקדים ב-{{ span(b.late) }}</b>{% else %}<b class="ok">לפי הלוח</b>{% endif %}
{% if b.late is not none and b.late >= LATE and b.bases[0].day %}<small>{{ b.cur.label }}: היעד היה {{ d(b.bases[0].day) }}</small>{% endif %}
{% for x in b.bases[1:] if x.late is not none %}<small>מול {{ x.name }}: {{ 'לפי הלוח' if x.late|abs < LATE else ('מקדים ב-' if x.late < 0 else '') ~ span(x.late) }}</small>{% endfor %}</div>
{% if b.cur %}<div><small>השלב הנוכחי: {{ b.cur.label }}</small>{% if b.step_late is none %}<b>אין נתון</b><small>{% if b.prev %}כדי לחשב, רשמו מתי נוצקה {{ b.prev.label }}{% endif %}</small>
{% else %}{% if b.step_late >= LATE %}<b class="hot">{{ span(b.step_late) }} איחור</b>{% elif b.step_late > 0 %}<b>{{ span(b.step_late) }} אחרי היעד</b>{% else %}<b class="ok">בזמן</b>{% endif %}<small>{{ b.prev.label }} נוצקה ב-{{ d(b.prev.cast) }}. הלוח נותן {{ b.step_days }} ימים, עד {{ d(b.due) }}</small>{% endif %}</div>{% endif %}</div>
{% if b.cur %}{% if b.parts %}<h3>{{ b.cur.label }}, שלושה שלבים</h3><div class="pt">{% for n, p in b.parts %}<span><i>{% if p is none %}<u class="run" style="width:100%"></u>{% else %}<u style="width:{{ p }}%"></u>{% endif %}</i>{{ n }}{{ ', בעבודה' if p is none else ' ' ~ p ~ '%' if p else '' }}</span>{% endfor %}</div>
<p class="note" style="margin:0">{% if b.cur.step %}לפי מה שנרשם באתר. בחשבון {{ b.no }} שולמו {{ b.cur.paid }}%.{% else %}הערכה לפי {{ b.cur.paid }}% ששולמו בחשבון {{ b.no }}, לא לפי בדיקה באתר.{% endif %}</p>{% endif %}
{% if b.over %}<p class="warn">שולמו {{ b.cur.paid }}%, יותר מהשלב שנרשם באתר. כדאי לבדוק לפני החשבון הבא.</p>{% endif %}
{% if b.forecast %}<p style="margin:8px 0 0"><b>תחזית:</b> גם אם מכאן הכול יתקדם בקצב של הלוח, הסיום לא יהיה לפני {{ b.forecast.strftime('%m/%Y') }}{% if b.deliver and b.forecast > b.deliver %}. המסירה הרשומה באתר: {{ d(b.deliver) }}{% endif %}.</p>{% endif %}
{% endif %}
{% if edit and (b.cur or b.prev) %}<details><summary>עדכון מצב היציקות</summary>{% for r in [b.prev if b.prev and not b.prev.cast, b.cur] if r %}<h3>{{ r.label }}</h3>{{ state(b, r) }}{% endfor %}</details>{% endif %}
<details><summary>כל הקומות, תכנון מול ביצוע</summary>{% for r in b.rows|reverse %}<div class="ln"><b>{{ r.label }}</b><span>{% if r.cast %}נוצקה {{ d(r.cast) }}{% elif r.done %}נוצקה, לפי החשבון{% elif b.cur and r.k == b.cur.k %}עוד לא נוצקה{% else %}טרם{% endif %}</span>
<small>{% if r.plan %}יעד {{ d(b.on(r.plan)) }}{% if r.cast and (r.cast - b.on(r.plan)).days >= LATE %} · איחור {{ span((r.cast - b.on(r.plan)).days) }}{% endif %}{% else %}אין תאריך בלוח{% endif %}</small>{% if edit and r.done and r.k != (b.prev.k if b.prev and not b.prev.cast else '') %}<details style="grid-column:1/-1"><summary>עדכון תאריך</summary>{{ state(b, r) }}</details>{% endif %}</div>{% endfor %}</details>{% endfor %}</section>"""

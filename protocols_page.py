"""The protocols page of a site ("פרוטוקולים"): one page instead of "מסך הפרוטוקולים" and "מאגר פרוטוקולים" (the user,
31.12.2026: too many repeated links, not clear what to do). First what waits for a person, each item with its one next step;
then the published protocols, newest first, with one filter; every rare action is folded under "עוד פעולות". Both old
addresses open it (/protocol-desk for whoever approves, /protocols for whoever reads), and #held-<id> opens a held file."""
import datetime as dt
import json

from flask import abort, request

core = None  # app.py, set by register()

MONTHS = ("ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר")
FIRST = 10  # published protocols that show before 'עוד'


def register(module):
    global core
    core = module


def month_name(ym):
    """'2026-10' as אוקטובר 2026; no date as בלי תאריך."""
    return f"{MONTHS[int(ym[5:7]) - 1]} {ym[:4]}" if len(ym) == 7 and ym[5:7].isdigit() and 1 <= int(ym[5:7]) <= 12 else "בלי תאריך"


def _count(m):
    try:
        return len([r for r in json.loads(m["staged_rows"] or "[]") if not r.get("skip")])
    except (ValueError, TypeError, AttributeError):
        return 0


def _published(site_id, sort, ym, on, kind):
    """The published protocols after the filter, the months and the kinds there are to choose from, and how many in all."""
    d = core.db()
    pics = dict(d.execute("SELECT meeting_id, COUNT(*) FROM task_images WHERE site_id=? GROUP BY meeting_id", (site_id,)).fetchall())
    every = d.execute("SELECT * FROM meetings WHERE site_id=? AND status='published'", (site_id,)).fetchall()
    months = sorted({(m["meeting_date"] or "")[:7] for m in every if m["meeting_date"]}, reverse=True)
    kinds = sorted({m["kind"] for m in every if m["kind"]})
    out = []
    for m in every:
        day = m["meeting_date"] or ""
        if (on and day != on) or (ym and not day.startswith(ym)) or (kind and m["kind"] != kind):
            continue
        out.append({"m": m, "day": day, "when": core._iso_to_ddmmyy(day) or "בלי תאריך", "month": month_name(day[:7]), "rows": _count(m),
                    "pics": pics.get(m["id"], 0), "published": core._iso_to_ddmmyy(m["published_at"] or "")})
    if sort == "published":
        out.sort(key=lambda i: (i["m"]["published_at"] or "", i["m"]["id"]), reverse=True)
    else:
        out.sort(key=lambda i: (i["day"], i["m"]["published_at"] or ""), reverse=True)
    return out, months, kinds, len(every)


def view(site_id):
    d, me = core.db(), core.current_contact()
    s = d.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    edit, full = core.can_approve_protocols(me, site_id), core.sees_drafts(me, site_id)
    sort, on, kind = request.args.get("sort", "date"), request.args.get("on", ""), request.args.get("kind", "")
    ym = dt.date.today().strftime("%Y-%m") if request.args.get("month") == "current" else request.args.get("ym", "")
    items, months, kinds, total = _published(site_id, sort, ym, on, kind)
    held, drafts, jobs = [], [], []
    if full:
        held = d.execute("SELECT * FROM mail_review WHERE site_id=? AND status='ממתין' ORDER BY id DESC", (site_id,)).fetchall()
        drafts = [{"m": m, "rows": _count(m)} for m in d.execute(
            "SELECT * FROM meetings WHERE site_id=? AND status!='published' ORDER BY meeting_date IS NULL, meeting_date, id", (site_id,)).fetchall()]
        jobs = core.intake_jobs_of(site_id)
        if any(j["status"] in ("waiting", "working") for j in jobs):
            core.kick_intake_worker()  # a queue cut off by a restart goes on
            jobs = core.intake_jobs_of(site_id)
    left = core.inbox_count(site_id) if edit and core.is_task_manager(me, site_id) else 0
    return core.page("פרוטוקולים - " + s["name"], TPL.replace("<!--intake-->", core.INTAKE_QUEUE_TPL), s=s, edit=edit, full=full,
                     items=items, months=months, kinds=kinds, total=total, sort=sort, on=on, ym=ym, kind=kind, held=held, drafts=drafts,
                     jobs=jobs, left=left, incoming=core.desk_incoming(held, drafts), store_kinds=core.PROTOCOL_KINDS, first=FIRST,
                     month_name=month_name, may=lambda ep: core.may_open(me, site_id, ep), is_admin=me["is_admin"],
                     on_text=core._iso_to_ddmmyy(on))


TPL = """
<style>
.pr-top{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:0 0 14px}
.pr-top form{flex:1 1 14rem;min-width:0;display:flex;gap:8px;margin:0}.pr-top input[type=search]{flex:1 1 0;width:0;min-width:0;min-height:44px}.pr-top button{flex:none}
.pr-h{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap;margin:22px 0 8px;font-size:1.25rem}.pr-h b{color:var(--brand)}.pr-h small{font-size:.875rem;font-weight:400;color:var(--gray)}
.desk-item{border:1px solid var(--line);border-radius:14px;padding:12px 14px;margin:8px 0;background:#fff;scroll-margin-top:12px}
.desk-item .t{font-weight:700;line-height:1.4;overflow-wrap:anywhere}
.desk-item .st{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:4px}
.dstate{margin-inline-start:auto;border-radius:12px;padding:2px 10px;font-size:.8125rem;font-weight:700;white-space:nowrap}
.dbtn{display:block;text-align:center;background:var(--brand);color:#fff;border-radius:999px;padding:11px 18px;min-height:44px;box-sizing:border-box;font-weight:700;text-decoration:none;cursor:pointer;list-style:none;margin-top:10px}
.dbtn:hover{color:#fff;background:var(--brand-dark)}.dbtn::-webkit-details-marker{display:none}
details.dact[open]>summary.dbtn{background:var(--brand-light);color:var(--ink)}
@media (min-width:1000px){.dbtn{width:fit-content;min-width:11rem;padding:9px 18px;margin-inline-start:auto}}
.hform{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px}
.pr-f{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin:0 0 10px}.pr-f select{min-height:44px;flex:1 1 0;min-width:0;max-width:14rem}
.pr-l{list-style:none;margin:0;padding:0;background:#fff;border-radius:14px;box-shadow:var(--shadow);overflow:hidden}
.pr-l li{border-top:1px solid var(--line)}.pr-l li:first-child{border-top:0}
.pr-l li.mon{background:var(--gray-light);padding:6px 14px;font-size:.875rem;font-weight:700;color:var(--gray)}
.pr-l a{display:flex;align-items:center;gap:4px 14px;padding:11px 14px;min-height:52px;line-height:1.35;color:var(--ink);text-decoration:none;box-sizing:border-box}
.pr-l a:hover{background:var(--brand-light)}.pr-l time{font-weight:700;flex:0 0 5rem;font-variant-numeric:tabular-nums}
.pr-l .k{flex:1;min-width:0;overflow-wrap:anywhere}.pr-l small{display:block;color:var(--gray);font-size:.875rem}
.pr-l a::after{content:"";flex:none;width:.5rem;height:.5rem;border-inline-end:2px solid var(--gray);border-bottom:2px solid var(--gray);transform:rotate(45deg)}
.pr-more>summary{cursor:pointer;padding:12px 14px;min-height:44px;font-weight:700;color:var(--brand-dark)}
.pr-x{margin:22px 0 0;background:#fff;border-radius:14px;box-shadow:var(--shadow);padding:2px 14px}.pr-x>summary{cursor:pointer;padding:12px 0;font-weight:700}
.pr-x h3{font-size:1rem;margin:14px 0 4px}.pr-x .ck{display:flex;gap:8px;align-items:center;padding:2px 0;overflow-wrap:anywhere}
.pr-x .ln a{display:block;padding:10px 0;min-height:44px;line-height:1.5;box-sizing:border-box;border-top:1px solid var(--line)}
</style>
<div class="pr-top">{% if edit %}<a class="btn primary" href="{{ url_for('meeting_upload', site_id=s['id']) }}">+ העלאת פרוטוקול</a>{% endif %}
{% if may('site_protocol_search') and not may('site_search') %}<form action="{{ url_for('site_protocol_search', site_id=s['id']) }}"><input type="search" name="q" placeholder="חיפוש בתוך הפרוטוקולים" aria-label="חיפוש בתוך הפרוטוקולים"><button class="secondary">חיפוש</button></form>{% endif %}</div>
{% if full %}<!--intake-->{% endif %}
{% if incoming %}<section id="waiting"><h2 class="pr-h">מחכים {{ 'לך' if edit else 'לאישור' }} <b>{{ incoming|length }}</b> <small>{{ held|length }} קבצים שנעצרו · {{ drafts|length }} טיוטות שעוד לא פורסמו</small></h2>
{% if edit %}{% set nd = no_date_count(held) %}{% if nd > 1 or (nd and incoming|length > 1) %}<form method="post" action="{{ url_for('site_held_retry_dates', site_id=s['id']) }}" style="margin:0 0 8px"><button class="secondary">נסה שוב לזהות תאריך ({{ nd }} קבצים)</button></form>{% endif %}{% endif %}
<div id="incoming">
{% for it in incoming %}{% set r = it.r %}
<div class="desk-item"{% if it.kind == 'held' %} id="held-{{ r['id'] }}"{% endif %} data-kind="{{ it.kind }}">
{% if it.kind == 'held' %}
<div class="t"><bdi class="fname">{{ r['filename'] }}</bdi></div>
<div class="st"><span class="note">קובץ{% if r['received'] %} · הועלה {{ it.when }}{% endif %}{% if r['subject'] %} · {{ r['subject'] }}{% endif %}</span>
<span class="dstate" style="background:#FDE2E1;color:#8E1B1B">נעצר: {{ it.state }}</span></div>
{% if review_file_missing(r) %}<p style="color:#B71C1C;font-weight:600;margin:4px 0">הקובץ כבר לא שמור בשרת (נמחק בעדכון גרסה). יש להעלות אותו שוב וללחוץ "התעלם" כאן.</p>{% endif %}
{% if edit %}<details class="dact"{% if incoming|length == 1 %} open{% endif %}><summary class="dbtn">{{ it.action }}</summary>
<div class="note" style="margin:8px 0 4px">{{ r['reason'] }}</div>
<div style="font-weight:600;color:#1B4F8C;margin:4px 0">{{ held_advice(r) }}</div>
<form method="post" action="{{ url_for('mail_review_ingest', review_id=r['id']) }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}"><input type="hidden" name="site_id" value="{{ s['id'] }}"><input type="hidden" name="next" value="{{ request.path }}">
<div class="hform">{{ review_date_field(r) }}
<label>סוג <select name="kind">{% for k in store_kinds %}<option {% if (r['kind'] or 'ביצוע') in ([k, 'שבועית'] if k == 'ביצוע' else [k]) %}selected{% endif %}>{{ k }}</option>{% endfor %}</select></label></div>
<div class="hform">{% if needs_mapping(r) %}<a href="{{ url_for('review_columns', review_id=r['id']) }}" class="btn primary">מיפוי עמודות</a> {% endif %}<button name="mode" value="open" class="{{ 'secondary' if needs_mapping(r) else 'primary' }}">פתח ובדוק</button>
<button formaction="{{ url_for('mail_review_dismiss', review_id=r['id']) }}" formnovalidate class="secondary">התעלם</button></div>
<details style="margin-top:8px"{% if it.same_day %} open{% endif %}><summary class="note" style="cursor:pointer;padding:8px 0">עוד אפשרויות</summary>
<p style="margin:6px 0"><button name="mode" value="keep_both" class="secondary">קלוט</button> <span class="note">שמירה כטיוטה בלי לפתוח אותה</span></p>
<p style="margin:6px 0"><button name="mode" value="replace" class="secondary">קלוט והחלף טיוטה קיימת</button> <span class="note">גרסה מתוקנת: מחליפה טיוטה קודמת של אותו תאריך</span></p></details>
</form></details>{% endif %}
{% else %}
<div class="t">{{ protocol_title(r['m']) or r['m']['kind'] }}</div>
<div class="st"><span class="note">טיוטה · {{ r['m']['kind'] }} · {{ it.when or 'תאריך לא זוהה' }} · {{ r['rows'] }} סעיפים</span><span class="dstate" style="{{ it.style }}">{{ it.state }}</span></div>
<a href="{{ url_for('meeting_review', meeting_id=r['m']['id']) }}" class="dbtn">{{ it.action if edit else 'לצפייה בטיוטה' }}</a>
{% endif %}</div>
{% endfor %}</div></section>{% endif %}
{% if left %}<p class="note" id="left"><a href="{{ url_for('site_inbox', site_id=s['id'], meeting='all') }}"><b>החלטות שנשארו מפרוטוקולים קודמים ({{ left }})</b></a>: שורות, משימות ואחראים שלא הוכרעו.</p>{% endif %}
<section id="published"><h2 class="pr-h">פרוטוקולים שפורסמו <b>{{ total }}</b></h2>
{% if total > 5 or ym or kind or on %}<form method="get" class="pr-f">{% if sort == 'published' %}<input type="hidden" name="sort" value="published">{% endif %}
<select name="ym" aria-label="חודש" onchange="this.form.submit()"><option value="">כל החודשים</option>{% for x in months %}<option value="{{ x }}"{% if x == ym %} selected{% endif %}>{{ month_name(x) }}</option>{% endfor %}</select>
{% if kinds|length > 1 or kind %}<select name="kind" aria-label="סוג" onchange="this.form.submit()"><option value="">כל הסוגים</option>{% for x in kinds %}<option{% if x == kind %} selected{% endif %}>{{ x }}</option>{% endfor %}</select>{% endif %}
<noscript><button>הצג</button></noscript>{% if ym or kind or on %}<span>{{ items|length }} נמצאו{% if on %} · {{ on_text }}{% endif %}</span> <a class="btn" href="{{ request.path }}">הצג הכול</a>{% endif %}</form>{% endif %}
{% macro lines(part, before) %}{% set ns = namespace(m=before) %}{% for i in part %}{% if sort != 'published' and i.month != ns.m %}<li class="mon">{{ i.month }}</li>{% set ns.m = i.month %}{% endif %}
<li><a href="{{ url_for('meeting_view', meeting_id=i.m['id']) }}"><time datetime="{{ i.day }}">{{ i.when }}</time><span class="k">{{ i.m['kind'] }} · {{ i.rows }} סעיפים{% if i.pics %} · {{ i.pics }} תמונות{% endif %}{% if sort == 'published' and i.published %} · פורסם {{ i.published }}{% endif %}<small>{{ protocol_title(i.m) }}</small></span></a></li>{% endfor %}{% endmacro %}
{% if items %}<ul class="pr-l">{{ lines(items[:first], '') }}</ul>
{% if items|length > first %}<details class="pr-more"><summary>עוד {{ items|length - first }} פרוטוקולים קודמים</summary><ul class="pr-l">{{ lines(items[first:], items[first - 1].month) }}</ul></details>{% endif %}
{% else %}<p class="note">{{ 'אין פרוטוקולים שמתאימים לבחירה.' if total else 'עוד אין פרוטוקולים שפורסמו.' }}</p>{% endif %}</section>
<details class="pr-x"><summary>עוד פעולות</summary>
{% if edit and incoming|length > 1 %}<h3>טיפול בכמה יחד</h3><div class="ln"><a href="{{ url_for('catch_up', site_id=s['id']) }}">קליטה מרוכזת של כל הממתינים</a><a href="{{ url_for('catch_up_check', site_id=s['id']) }}">בדיקה בלבד, בלי לקלוט</a></div>{% endif %}
{% if edit and held|length > 1 %}<h3>להתעלם מכמה קבצים</h3><form method="post" id="heldbulk" action="{{ url_for('site_held_dismiss', site_id=s['id']) }}" onsubmit="return confirm('להתעלם מכל הקבצים שסומנו? הם יורדו מהרשימה ולא ייקלטו.')"></form>
{% for r in held %}<label class="ck"><input type="checkbox" name="ids" value="{{ r['id'] }}" form="heldbulk"> <bdi class="fname">{{ r['filename'] }}</bdi></label>{% endfor %}<p><button form="heldbulk" class="secondary">התעלם מהמסומנים</button> <span class="note">לקבצים שאינם פרוטוקולים, או שכבר במערכת</span></p>{% endif %}
{% if edit and drafts %}<h3>פרסום או מחיקה של טיוטות, בלי בדיקה</h3><form method="post" id="desk-bulk" action="{{ url_for('site_protocols_publish', site_id=s['id']) }}">
<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">
{% for d in drafts %}<label class="ck"><input type="checkbox" name="ids" value="{{ d['m']['id'] }}"> <span>{{ d['m']['meeting_date'] or 'תאריך לא זוהה' }} · <bdi class="fname">{{ d['m']['source_name'] or protocol_title(d['m']) }}</bdi></span></label>{% endfor %}
<p class="note">פרסום בלי בדיקה מקבל את כל ההצעות של המערכת, ומה שלא הוכרע עובר להחלטות שנשארו.</p>
<p><button class="secondary">פרסם את הנבחרים</button> <button name="all" value="1" class="secondary" onclick="return confirm('לפרסם את כל הטיוטות לפי סדר התאריכים, בלי בדיקה?')">פרסם הכל</button>
<button class="danger" formaction="{{ url_for('site_drafts_delete', site_id=s['id']) }}" onclick="return confirm('למחוק את הטיוטות שסומנו? הפעולה אינה הפיכה.')">מחק את הנבחרים</button></p></form>{% endif %}
<h3>הרשימה</h3><div class="ln"><a href="{{ request.path }}{{ '' if sort == 'published' else '?sort=published' }}">{{ 'מיון לפי תאריך הפרוטוקול' if sort == 'published' else 'מיון לפי זמן הפרסום' }}</a>
{% if may('meetings_index') %}<a href="{{ url_for('meetings_index', site_id=s['id']) }}">משתתפים ומכותבים בכל פרוטוקול</a>{% endif %}
{% if edit %}<a href="{{ url_for('protocol_dates', site_id=s['id']) }}">תיקון תאריכים וסוגים</a>{% endif %}
{% if edit and may('site_audit') %}<a href="{{ url_for('site_audit', site_id=s['id']) }}">בדיקת כפילויות ומחיקת פרוטוקול</a>{% endif %}</div>
{% if is_admin %}<h3>מחיקת כל הפרוטוקולים (למנהל בלבד)</h3>
<form method="post" action="{{ url_for('site_protocols_reset', site_id=s['id']) }}" onsubmit="return confirm('למחוק את כל הפרוטוקולים והמשימות של האתר? הפעולה אינה הפיכה.')">
<p class="note">ימחקו כל הפרוטוקולים והטיוטות, המשימות שנוצרו מהם, ההיסטוריה, השיוכים, ההערות והקבצים המקושרים למשימות. אנשי הקשר, האתר, התוכניות והחלטות שנרשמו ידנית נשארים.</p>
<p><input name="confirm" placeholder='כתבו "מחק הכול"'> <button class="danger">מחיקה</button></p></form>{% endif %}
</details>
<script>
(function(){ // arriving from the line on the site's home, or from an upload: the file's form is open and in view
  function open(){var at=location.hash.indexOf('#held-')===0&&document.getElementById(location.hash.slice(1));
    if(at){var det=at.querySelector('details.dact');if(det)det.open=true;at.scrollIntoView({block:'center'});}}
  open();window.addEventListener('hashchange',open);
})();
</script>
"""

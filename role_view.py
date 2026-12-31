"""What each role may see and do, and the switches that change it. Administrator only. The page shows the switches the
application itself asks (role_caps), so it cannot say something else than what happens; a change holds for all the sites."""
from flask import abort, flash, redirect, request, url_for

import role_caps

core = None  # the application module, set by register()

WHO = {
    "מפקח": "מנהל את האתר במערכת: קולט, מאשר ומעדכן.",
    "מנהל פרויקט (יזם)": "מנהל הפרויקט מטעם היזם: רואה את כל מה שהמפקח רואה.",
    "מנהל פרויקט (קבלן)": "מנהל הפרויקט או מהנדס הביצוע של הקבלן.",
    "קבלן": "הקבלן המבצע ואנשיו.",
    "מנהל עבודה": "מנהל העבודה של הקבלן.",
    "יועצים": "אדריכל, קונסטרוקטור ושאר היועצים והמתכננים.",
    "יזם": "נציג היזם.",
    "נציגות": "נציגות הדיירים.",
    "בעלי דירות": "בעלי הדירות.",
}


def first_screen(roles, has):
    """What opens after signing in, for these roles with these switches (as desk_kind and site_home_url decide)."""
    if "tasks_edit" not in has and roles <= core.DESK_CONTRACTOR_ROLES | core.DESK_CONSULTANT_ROLES:
        return "\"שולחן העבודה שלי\""
    return "מסך \"היום\"" if "today" in has else "לוח הבקרה של האתר" if "tasks" in has else "\"הפריטים שלי\""


def _note(cap, has, role):
    if cap == "index" and "tasks_edit" not in has and role != core.PM_DEV:
        return "רק מה שנוגע לתפקיד או לאדם עצמו"
    if cap == "comment" and "tasks_edit" not in has:
        return "רק במשימה שמשויכת לאדם. ההערה נשלחת למפקח"
    if cap == "plans_upload" and "plans_edit" not in has:
        return "רק למי שהוגדר לו מקצוע בהגדרות התוכניות"
    return ""


def abilities(role, site_id):
    """{"first": the first screen, "see": [(switch, label, on, note)], "do": [(switch, label, on, note)]}"""
    has = role_caps.caps_of(role, site_id)
    return {"first": first_screen({role}, has),
            **{kind: [(c, label, c in has, _note(c, has, role)) for c, label in rows] for kind, rows in (("see", role_caps.SEE), ("do", role_caps.DO))}}


def in_short(role, site_id):
    """One role in two lines, beside the role picker of the contacts page."""
    has = role_caps.caps_of(role, site_id)
    short = {"tasks": "משימות", "index": "החלטות", "plans": "תוכניות", "progress": "התקדמות", "protocols": "פרוטוקולים",
             "supervision": "דוחות פיקוח", "money": "חשבונות"}
    return {"see": ", ".join(v for k, v in short.items() if k in has),
            "do": "עורך משימות" if "tasks_edit" in has else "רק הערה על משימה שלו" if "comment" in has else "צפייה בלבד"}


TPL = """
<style>
.rv{max-width:62rem}.rv .pick{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 16px}
.rv .pick a{display:inline-flex;align-items:center;min-height:44px;box-sizing:border-box;padding:6px 14px;border-radius:999px;background:#fff;border:1px solid var(--line);color:var(--ink);text-decoration:none}
.rv .pick a[aria-current]{background:var(--brand);color:#fff;border-color:var(--brand);font-weight:700}
.rv .two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr));gap:14px;align-items:start}
.rv section{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px 16px}.rv section h3{margin:0 0 6px;font-size:1.0625rem}
.rv .sw{display:flex;gap:12px;align-items:center;min-height:44px;padding:4px 0;border-top:1px solid #EEF0F3;cursor:pointer}.rv h3+.sw{border-top:0}
.rv .sw>span{flex:1}.rv .sw small{display:block;color:#8A4B00;font-size:.875rem}.rv .sw.lock{cursor:default;color:#5B6470}
.rv .sw input{appearance:none;-webkit-appearance:none;flex:none;box-sizing:border-box;width:2.75rem;height:1.5rem;min-height:0;margin:0;padding:0;border:2px solid #6B7480;border-radius:999px;background:#fff;position:relative;cursor:pointer}
.rv .sw input::after{content:"";position:absolute;top:50%;inset-inline-start:.1875rem;width:.9375rem;height:.9375rem;border-radius:50%;background:#6B7480;transform:translateY(-50%)}
.rv .sw input:checked{background:#1E7A46;border-color:#1E7A46}.rv .sw input:checked::after{inset-inline-start:auto;inset-inline-end:.1875rem;background:#fff}
.rv .sw input:focus-visible{outline:3px solid #1E6FD9;outline-offset:2px}.rv .sw.ch{background:#FFF6E0;box-shadow:0 0 0 6px #FFF6E0}
.rv .bar{position:sticky;bottom:0;z-index:5;background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px 16px;margin:14px 0;box-shadow:0 -4px 14px rgba(0,0,0,.08);display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}
.rv .bar p{margin:0;flex:1 1 16rem}.rv .bar button{min-height:44px}
@media(max-width:640px){.rv .bar.on{position:fixed;inset-inline:0;bottom:0;margin:0;border-radius:14px 14px 0 0}.rv:has(.bar.on){padding-bottom:9rem}.rv .bar button{width:100%}.rv .bar p{flex-basis:100%;max-height:30vh;overflow:auto}}
.rv table td,.rv table th{text-align:center}.rv table td:first-child,.rv table th:first-child{text-align:right;min-width:11rem}
</style>
<div class="rv">
<p class="note">מה כל תפקיד רואה ובמה הוא יכול לטפל. מנהל המערכת מדליק ומכבה כל שורה, והשינוי חל על התפקיד <b>בכל האתרים</b>. כל אדם נכנס רק לאתרים שנפתחו לו.</p>
<nav class="pick" aria-label="בחירת תפקיד">{% for r, label in roles %}<a href="{{ url_for('role_view', site_id=s['id'], role=r) }}"{% if r == role %} aria-current="true"{% endif %}>{{ label }}</a>{% endfor %}</nav>
<h2 style="margin:0">{{ labels[role] }}</h2>
<p style="margin:4px 0 14px">{{ who }} אחרי הכניסה נפתח: <b>{{ a.first }}</b>.</p>
{% if differs %}<p class="flash">באתרים אחרים נשמרו בעבר הרשאות שונות לתפקיד הזה ({{ differs|join(', ') }}). שמירה כאן תשווה אותן לטבלה הזו.</p>{% endif %}
<form method="post" id="rvf"><input type="hidden" name="role" value="{{ role }}">
<div class="two">
{% for title, items in (('מה רואה', a.see), ('במה יכול לטפל', a.do)) %}<section><h3>{{ title }}</h3>
{% for cap, label, on, note in items %}<label class="sw"><input type="checkbox" role="switch" name="cap" value="{{ cap }}"{% if on %} checked{% endif %}><span><span class="t">{{ label }}</span>{% if note %}<small>{{ note }}</small>{% endif %}</span></label>
{% endfor %}{% if loop.last %}<div class="sw lock"><span>הזמנת אנשים וקביעת הרשאות<small style="color:inherit">מנהל המערכת בלבד</small></span></div>{% endif %}</section>{% endfor %}
</div>
<div class="bar"><p id="rvs" role="status">לא שונה דבר.</p><button class="primary">שמירה לכל האתרים</button></div>
</form>
{% if changed %}<form method="post"><input type="hidden" name="role" value="{{ role }}"><button class="secondary" name="reset" value="1" style="min-height:44px">החזרת {{ labels[role] }} לברירת המחדל</button></form>{% endif %}
<details style="margin-top:16px"><summary style="cursor:pointer;min-height:44px;display:flex;align-items:center"><span><b>ההזמנה שנשלחת לתפקיד הזה</b></span></summary>
<section style="white-space:pre-line;overflow-wrap:anywhere">{{ invitation }}</section></details>
<details style="margin-top:8px"><summary style="cursor:pointer;min-height:44px;display:flex;align-items:center"><span><b>השוואה בין כל התפקידים</b></span></summary>
{% for title, kind in (('מה רואה', 'see'), ('במה יכול לטפל', 'do')) %}<h3>{{ title }}</h3>
<table><tr><th></th>{% for r, label in roles %}<th>{{ label }}</th>{% endfor %}</tr>
{% for i in range(a[kind]|length) %}<tr><td>{{ a[kind][i][1] }}</td>{% for r, _ in roles %}{% set x = every[r][kind][i] %}<td>{{ ('חלקי' if x[3] else '✓') if x[2] else '–' }}</td>{% endfor %}</tr>{% endfor %}</table>{% endfor %}
</details>
<p><a href="{{ url_for('site_contacts', site_id=s['id']) }}">לאנשי הקשר ולהזמנה</a></p></div>
<script>
(function(){var needs={{ needs|tojson }},f=document.getElementById("rvf"),out=document.getElementById("rvs"),box={};
f.querySelectorAll('input[name=cap]').forEach(function(x){box[x.value]=x;});
function on(c){(needs[c]||[]).forEach(function(n){if(!box[n].checked){box[n].checked=true;on(n);}});}
function off(c){Object.keys(needs).forEach(function(k){if(needs[k].indexOf(c)>=0&&box[k].checked){box[k].checked=false;off(k);}});}
function show(){var a=[],z=[];Object.keys(box).forEach(function(c){var x=box[c],l=x.closest("label"),d=x.checked!==x.defaultChecked;
l.classList.toggle("ch",d);if(d)(x.checked?a:z).push(l.querySelector(".t").textContent);});
out.textContent=(a.length?"ייפתח: "+a.join(", ")+". ":"")+(z.length?"ייסגר: "+z.join(", ")+".":"")||"לא שונה דבר.";out.parentNode.classList.toggle("on",a.length+z.length>0);return a.length+z.length;}
f.addEventListener("change",function(e){if(e.target.name==="cap"){(e.target.checked?on:off)(e.target.value);show();}});
var sent=false;f.addEventListener("submit",function(){sent=true;});
addEventListener("pageshow",show);addEventListener("beforeunload",function(e){if(!sent&&show())e.preventDefault();});})();
</script>
"""


def role_view(site_id):
    """Administrator only (not in SECTION_OF)."""
    if not core.current_contact()["is_admin"]:
        abort(403)
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    labels = dict(core.SYSTEM_ROLE_LABELS)
    if request.method == "POST":
        role = request.form.get("role")
        if role not in labels:
            abort(400)
        want = {c for c in role_caps.ALL if role_caps.default(role, c)} if request.form.get("reset") else \
            role_caps.settle(role_caps.caps_of(role, site_id), set(request.form.getlist("cap")) & set(role_caps.ALL))
        changed = role_caps.save(role, want)
        words = " ".join(f"{w}: {', '.join(x)}." for w, x in (("נפתח", [n for n, on in changed if on]), ("נסגר", [n for n, on in changed if not on])) if x)
        if changed:
            for (other,) in core.db().execute("SELECT id FROM sites").fetchall():
                core.audit(other, "שינוי הרשאות", f"{labels[role]}, בכל האתרים. {words}")
        core.db().commit()
        flash(f"נשמר ל{labels[role]}, בכל האתרים. {words}" if changed else "לא שונה דבר.")
        return redirect(url_for("role_view", site_id=site_id, role=role))
    role = request.args.get("role")
    role = role if role in labels else core.SYSTEM_ROLE_LABELS[0][0]
    every = {r: abilities(r, site_id) for r in labels}
    here = role_caps.caps_of(role, site_id)
    return core.page("מה כל תפקיד רואה ועושה", TPL, s=s, roles=core.SYSTEM_ROLE_LABELS, labels=labels, role=role,
                     who=WHO[role], a=every[role], every=every, needs=role_caps.NEEDS,
                     differs=[x["name"] for x in core.db().execute("SELECT id, name FROM sites ORDER BY id") if role_caps.caps_of(role, x["id"]) != here],
                     changed=here != {c for c in role_caps.ALL if role_caps.default(role, c)},
                     invitation=core.sample_invitation(role, s["name"]), url_for=url_for)


def register(app, module):
    global core
    core = module
    app.add_url_rule("/sites/<int:site_id>/roles", "role_view", role_view, methods=["GET", "POST"])

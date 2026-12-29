"""What each role may see and do on a site, shown to the administrator before a person is invited. Nothing is written
by hand per role: every line asks the rules that open and refuse the screens themselves (access_decision), with the
site's own permission rules, so the page cannot say something else than what happens."""
from flask import abort, g, request, url_for

core = None  # the application module, set by register()

WHO = {
    "מפקח": "מנהל את האתר במערכת: קולט, מאשר ומעדכן.",
    "מנהל פרויקט (יזם)": "מנהל הפרויקט מטעם היזם.",
    "מנהל פרויקט (קבלן)": "מנהל הפרויקט או מהנדס הביצוע של הקבלן.",
    "קבלן": "הקבלן המבצע ואנשיו.",
    "מנהל עבודה": "מנהל העבודה של הקבלן.",
    "יועצים": "אדריכל, קונסטרוקטור ושאר היועצים והמתכננים.",
    "יזם": "נציג היזם.",
    "נציגות": "נציגות הדיירים.",
    "בעלי דירות": "בעלי הדירות.",
}


def _may(role, site_id, endpoint, method="GET"):
    """The gate's own answer for a person with this one role on this site."""
    fake = -1000 - list(WHO).index(role)
    g.setdefault("_roles", {})[(fake, site_id)] = {role}
    return core.access_decision({"id": fake, "is_admin": 0, "is_guest": 0}, endpoint, {"site_id": site_id}, method) is None


def abilities(role, site_id):
    """{"first": the first screen, "see": [(label, allowed, note)], "do": [(label, allowed, note)]}"""
    def sees(endpoint):
        return _may(role, site_id, endpoint)

    def does(endpoint):
        return _may(role, site_id, endpoint, "POST")
    manager, lead = does("task_status"), role in core.SITE_LEAD_ROLES
    home = manager or role == core.PM_DEV  # as in sees_home
    desk = not manager and role in core.DESK_CONTRACTOR_ROLES | core.DESK_CONSULTANT_ROLES
    plans = sees("plans_view")
    see = [
        ("כל המשימות של האתר, כולל של אחרים", sees("site_search"), ""),
        ("אינדקס ההחלטות", sees("recipient_file"), "" if manager else "רק מה שנוגע אליו"),
        ("סיכומי נושא", sees("topic_summaries_view"), ""),
        ("רישום ההחלטות לפי נושא", sees("decisions_view"), ""),
        ("תוכניות", plans, ""),
        ("התקדמות לפי קומה ושלב", sees("progress_view"), ""),
        ("פרוטוקולים", sees("site_protocols"), "" if does("meeting_review") else "כולל כאלה שעוד לא אושרו"),
        ("דוחות פיקוח", sees("supervision_view"), ""),
        ("מסך \"היום\"", home, ""),
        ("חשבונות, לוח זמנים ומפת בניינים", sees("site_payments"), ""),
        ("לוח בקרה מפקח", sees("supervisor_board"), ""),
        ("שמות אנשי הקשר והתפקידים שלהם", sees("site_contacts"), ""),
        ("כתובות המייל של אנשי הקשר", role in core.EMAIL_ROLES, ""),
        ("מספרי הטלפון של אנשי הקשר", lead, ""),
    ]
    do = [
        ("הוספת הערה למשימה", True, "" if manager else "רק במשימה שמשויכת אליו. ההערה נשלחת למפקח"),
        ("שינוי סטטוס, יעד ואחראי של משימה", manager, ""),
        ("סגירה ומחיקה של משימות", does("closure_bulk"), ""),
        ("קליטה ואישור של פרוטוקולים", does("meeting_review"), ""),
        ("רישום החלטות", does("decisions_view"), ""),
        ("העלאת תוכניות", does("plan_decide") or plans, "" if does("plan_decide") else "רק אם הוגדר לו מקצוע בהגדרות התוכניות"),
        ("אישור תוכניות והכרעה בשאלות עליהן", does("plan_decide"), ""),
        ("העלאת דוחות פיקוח", does("supervision_view"), ""),
        ("עדכון התקדמות", does("progress_view"), ""),
        ("העלאת חשבונות", does("site_payments"), ""),
        ("תזכורות לאחראים", does("remind_opened"), ""),
        ("עריכת אנשי קשר", lead, ""),
        ("הזמנת אנשים וקביעת הרשאות", False, ""),
    ]
    return {"first": "שולחן העבודה שלי" if desk else "מסך \"היום\"" if home else "לוח הבקרה של האתר", "see": see, "do": do}


def in_short(role, site_id):
    """One role in two lines, beside the role picker of the contacts page."""
    a = abilities(role, site_id)
    short = {"כל המשימות של האתר, כולל של אחרים": "משימות", "אינדקס ההחלטות": "החלטות", "תוכניות": "תוכניות",
             "התקדמות לפי קומה ושלב": "התקדמות", "פרוטוקולים": "פרוטוקולים", "דוחות פיקוח": "דוחות פיקוח",
             "חשבונות, לוח זמנים ומפת בניינים": "חשבונות"}
    manager = dict((x[0], x[1]) for x in a["do"])["שינוי סטטוס, יעד ואחראי של משימה"]
    return {"see": ", ".join(short[x[0]] for x in a["see"] if x[1] and x[0] in short),
            "do": "עורך משימות" if manager else "רק הערה על משימה שלו"}


TPL = """
<style>
.rv{max-width:62rem}.rv .pick{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 16px}
.rv .pick a{display:inline-flex;align-items:center;min-height:44px;box-sizing:border-box;padding:6px 14px;border-radius:999px;background:#fff;border:1px solid var(--line);color:var(--ink);text-decoration:none}
.rv .pick a[aria-current]{background:var(--brand);color:#fff;border-color:var(--brand);font-weight:700}
.rv .two{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,19rem),1fr));gap:14px;align-items:start}
.rv section{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px 16px}.rv section h3{margin:0 0 6px;font-size:1.0625rem}
.rv ul{list-style:none;margin:0;padding:0}.rv li{display:flex;gap:10px;padding:8px 0;border-top:1px solid #EEF0F3}.rv li:first-child{border-top:0}
.rv li>b{flex:none;width:1.25rem;text-align:center}.rv .y>b{color:#1B5E20}.rv .n{color:#5B6470}.rv .n>b{color:#9B1C1C}.rv li small{display:block;color:#8A4B00;font-size:.875rem}
.rv table td,.rv table th{text-align:center}.rv table td:first-child,.rv table th:first-child{text-align:right;min-width:11rem}
</style>
<div class="rv">
<p class="note">כך ההרשאות פועלות עכשיו באתר {{ s['name'] }}. כל אדם מקבל אותן רק באתרים שנפתחו לו.</p>
<nav class="pick" aria-label="בחירת תפקיד">{% for r, label in roles %}<a href="{{ url_for('role_view', site_id=s['id'], role=r) }}"{% if r == role %} aria-current="true"{% endif %}>{{ label }}</a>{% endfor %}</nav>
<h2 style="margin:0">{{ labels[role] }}</h2>
<p style="margin:4px 0 14px">{{ who }} אחרי הכניסה נפתח לו: <b>{{ a.first }}</b>.</p>
<div class="two">
{% for title, items in (('מה רואה', a.see), ('במה יכול לטפל', a.do)) %}<section><h3>{{ title }}</h3><ul>
{% for label, ok, note in items|sort(attribute='1', reverse=True) %}<li class="{{ 'y' if ok else 'n' }}"><b aria-label="{{ 'כן' if ok else 'לא' }}">{{ '✓' if ok else '✕' }}</b><span>{{ label }}{% if ok and note %}<small>{{ note }}</small>{% endif %}</span></li>{% endfor %}</ul></section>{% endfor %}
</div>
<details style="margin-top:16px"><summary style="cursor:pointer;min-height:44px;display:flex;align-items:center"><span><b>ההזמנה שנשלחת לתפקיד הזה</b></span></summary>
<section style="white-space:pre-line;overflow-wrap:anywhere">{{ invitation }}</section></details>
<details style="margin-top:8px"><summary style="cursor:pointer;min-height:44px;display:flex;align-items:center"><span><b>השוואה בין כל התפקידים</b></span></summary>
{% for title, kind in (('מה רואה', 'see'), ('במה יכול לטפל', 'do')) %}<h3>{{ title }}</h3>
<table><tr><th></th>{% for r, label in roles %}<th>{{ label }}</th>{% endfor %}</tr>
{% for i in range(a[kind]|length) %}<tr><td>{{ a[kind][i][0] }}</td>{% for r, _ in roles %}{% set x = every[r][kind][i] %}<td>{{ ('חלקי' if x[2] and i != skip.get(kind) else '✓') if x[1] else '–' }}</td>{% endfor %}</tr>{% endfor %}</table>{% endfor %}
</details>
<p class="note" style="margin-top:14px">מנהל המערכת רואה ומטפל בהכול, בכל האתרים. לשינוי מה שתפקיד רואה באתר הזה: <a href="{{ url_for('site_role_permissions', site_id=s['id']) }}">הרשאות לפי תפקיד</a>.</p>
<p><a href="{{ url_for('site_contacts', site_id=s['id']) }}">לאנשי הקשר ולהזמנה</a></p></div>
"""


def role_view(site_id):
    """Administrator only (not in SECTION_OF)."""
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    labels = dict(core.SYSTEM_ROLE_LABELS)
    role = request.args.get("role")
    role = role if role in labels else core.SYSTEM_ROLE_LABELS[0][0]
    every = {r: abilities(r, site_id) for r in labels}
    # a note that only adds to a full ✓ (protocols that wait for approval are seen as well) is not "partly"
    skip = {"see": [x[0] for x in every[role]["see"]].index("פרוטוקולים")}
    return core.page("מה כל תפקיד רואה ועושה - " + s["name"], TPL, s=s, roles=core.SYSTEM_ROLE_LABELS, labels=labels, role=role,
                     who=WHO[role], a=every[role], every=every, skip=skip, invitation=core.sample_invitation(role, s["name"]), url_for=url_for)


def register(app, module):
    global core
    core = module
    app.add_url_rule("/sites/<int:site_id>/roles", "role_view", role_view)

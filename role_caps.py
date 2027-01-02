"""What each site role may see and do, one switch for each line of the roles page. The administrator changes the switches
there (role_view.py), for all the sites together; the gate (app.access_decision) and every screen ask here.

Order: a switch the administrator set, else a site's older rule (app_settings 'perm:<site>'), else the default in the code."""
import json

from flask import g, has_request_context

core = None  # the application module, set by register()
KEY = "role_caps"

SEE = [
    ("tasks", "כל המשימות של האתר, כולל של אחרים"),
    ("index", "אינדקס ההחלטות"),
    ("summaries", "סיכומי נושא"),
    ("decisions", "רישום ההחלטות לפי נושא"),
    ("plans", "תוכניות"),
    ("progress", "התקדמות לפי קומה ושלב"),
    ("protocols", "פרוטוקולים שאושרו"),
    ("drafts", "פרוטוקולים שעוד לא אושרו"),
    ("supervision", "דוחות פיקוח"),
    ("today", "מסך \"היום\""),
    ("money", "חשבונות, לוח זמנים ומפת בניינים"),
    ("board", "לוח בקרה מפקח"),
    ("contacts", "שמות אנשי הקשר והתפקידים שלהם"),
    ("emails", "כתובות המייל של אנשי הקשר"),
    ("phones", "מספרי הטלפון של אנשי הקשר"),
]
DO = [
    ("comment", "הוספת הערה למשימה"),
    ("tasks_edit", "שינוי סטטוס, יעד ואחראי של משימה"),
    ("tasks_close", "סגירה ומחיקה של משימות"),
    ("protocols_edit", "קליטה ואישור של פרוטוקולים"),
    ("decisions_edit", "רישום החלטות"),
    ("plans_upload", "העלאת תוכניות"),
    ("plans_edit", "אישור תוכניות והכרעה בשאלות עליהן"),
    ("supervision_edit", "העלאת דוחות פיקוח"),
    ("progress_edit", "עדכון התקדמות"),
    ("money_edit", "העלאת חשבונות"),
    ("remind", "תזכורות לאחראים"),
    ("contacts_edit", "עריכת אנשי קשר"),
]
LABEL = dict(SEE + DO)
ALL = tuple(LABEL)
SEE_CAPS = {c for c, _ in SEE}
# what a switch cannot work without: turning it on turns these on, turning one of these off turns it off
NEEDS = {
    "drafts": ("protocols",), "today": ("tasks",), "board": ("tasks",), "emails": ("contacts",), "phones": ("contacts",),
    "tasks_edit": ("tasks",), "tasks_close": ("tasks", "tasks_edit"), "protocols_edit": ("protocols", "drafts"),
    "decisions_edit": ("decisions",), "plans_upload": ("plans",), "plans_edit": ("plans", "plans_upload"),
    "supervision_edit": ("supervision",), "progress_edit": ("progress",), "money_edit": ("money",),
    "remind": ("tasks",), "contacts_edit": ("contacts",),
}

# Which switch opens a screen or an action. A section's screens go by the section (app.SECTION_OF); these are the exceptions.
READ = {
    "recipient_file": "index", "recipient_file_pdf": "index",
    "topic_summaries_view": "summaries", "topic_summary_view": "summaries", "topic_summary_pdf": "summaries",
    "site_today": "today", "baskets_view": "today", "supervisor_board": "board",
    "site_money": "money", "site_payments": "money", "plan_vs_paid_page": "money", "building_map_page": "money",
    "developer_report": "money", "developer_report_pdf": "money",
    "site_contacts": "contacts", "contact_card": "contacts",
    "meeting_review": "drafts", "intake_status": "drafts",
}
WRITE = {
    "closure_bulk": "tasks_close", "task_closure": "tasks_close", "task_cancel": "tasks_close", "inbox_accept": "tasks_close",
    "site_payments": "money_edit", "invoice_refine": "money_edit", "slab_save": "money_edit", "developer_report": "money_edit", "building_map_page": "remind",  # its only action sends a reminder
    "site_heading_rows": "tasks_close",
    "remind_view": "remind", "remind_opened": "remind", "site_send_links": "remind",
    "missing_people_view": "contacts_edit", "contact_quick_add": "contacts_edit",
}


def cap_of(endpoint, section, write):
    """The switch that opens this screen (or, with write, this action)."""
    if endpoint == "meeting_upload":
        return "protocols_edit"  # the upload form is of no use to someone who may not send it
    return WRITE.get(endpoint, section + "_edit") if write else READ.get(endpoint, section)


def default(role, cap, site_id=None):
    """Before any switch: the site's older rule when one is given and kept, else the code's. The developer's project
    manager sees what the supervisor sees (the user, 31.12.2026); what they may change stays their own."""
    if role == core.PM_DEV and cap in SEE_CAPS:
        role = "מפקח"
    read, write = core.role_sections(role, site_id=site_id), core.role_sections(role, True, site_id)
    if cap == "comment":
        return True
    if cap in ("index", "summaries", "contacts"):
        return "tasks" in read
    if cap in ("money", "board", "tasks_close", "money_edit", "remind"):
        return "tasks" in write
    if cap == "today":
        return "tasks" in write or role in core.HOME_ROLES
    if cap == "drafts":
        return "protocols" in write
    if cap == "emails":
        return role in core.EMAIL_ROLES
    if cap == "phones":
        return role in core.PHONE_ROLES
    if cap == "contacts_edit":
        return role in core.SITE_LEAD_ROLES
    if cap == "plans_upload":
        return "plans" in read or "plans" in write
    return cap[:-5] in write if cap.endswith("_edit") else cap in read


def switches():
    """{role: {switch: 0 or 1}}: only what the administrator set to something else than the default."""
    if has_request_context() and "_role_caps" in g:
        return g._role_caps
    row = core.db().execute("SELECT value FROM app_settings WHERE key=?", (KEY,)).fetchone()
    try:
        out = json.loads(row[0]) if row else {}
    except (ValueError, TypeError):
        out = {}
    if has_request_context():
        g._role_caps = out
    return out


def role_can(role, cap, site_id=None):
    mine = switches().get(role) or {}
    return bool(mine[cap]) if cap in mine else default(role, cap, site_id)


def can(contact, cap, site_id):
    """Whether this person may, on this site: by any role they hold there. The administrator always; a one-hour guest
    sees everything on the site and changes nothing."""
    if contact is None:
        return False
    if contact["is_admin"] or core._guest_sees(contact, site_id):
        return True
    return any(role_can(r, cap, site_id) for r in core.roles_on_site(contact, site_id))


def sites_where(contact, cap):
    """The sites on which this person may."""
    return set() if contact["is_guest"] else {s for s in core._sites_of_contact(contact["id"]) if can(contact, cap, s)}


def caps_of(role, site_id=None):
    return {c for c in ALL if role_can(role, c, site_id)}


def may_give_role(contact, role, site_id):
    """Permissions are set by the administrator only: anyone else who edits contacts gives a role that opens nothing
    beyond what is open to them."""
    if contact["is_admin"]:
        return True
    return all(can(contact, c, site_id) for c in caps_of(role, site_id))


def settle(before, want):
    """The switches that go together: what was turned off now takes along what cannot work without it, then what is on
    brings what it needs."""
    want, off = set(want), set(before) - set(want)
    for _ in NEEDS:
        for c, needs in NEEDS.items():
            if c in want and off & set(needs):
                want.discard(c)
                off.add(c)
    for _ in NEEDS:
        for c, needs in NEEDS.items():
            if c in want:
                want |= set(needs)
    return want


def save(role, want):
    """Keeps the role's switches for all the sites. Returns [(label, on)] of what changed on any site."""
    sites = [r[0] for r in core.db().execute("SELECT id FROM sites ORDER BY id")]
    was = {s: caps_of(role, s) for s in sites} | {None: caps_of(role)}
    changed = [(LABEL[c], c in want) for c in ALL if any((c in was[s]) != (c in want) for s in was)]
    # kept only where the code's default, or an older rule of some site, says something else
    mine = {c: int(c in want) for c in ALL if any(default(role, c, s) != (c in want) for s in was)}
    every = {**switches()}
    every.pop(role, None)
    if mine:
        every[role] = mine
    core.db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (KEY, json.dumps(every, ensure_ascii=False)))
    g.pop("_role_caps", None)
    g.pop("_desk_kind", None)
    return changed


def register(module):
    global core
    core = module

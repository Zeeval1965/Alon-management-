"""The fixed bar: the same five places on every page (ראשי, משימות, ביצוע וכסף, תוכניות, תמונות), at the bottom of a
phone and at the side of a computer; every other screen of the menu, the protocols first, stands under "תפריט" (the user, 1.1.2027). Each page of the app belongs to
one item of the bar, so the bar always says where one is. What a person may open is decided by the application, not here."""
from urllib.parse import quote

import plan_docs

# place -> (its name, the screens that may stand for it, first match wins)
TABS = (
    ("home", "ראשי", ("desk", "site_today", "site_view")),
    ("task", "משימות", ("site_search", "my_items")),
    ("money", "ביצוע וכסף", ("site_money",)),
    ("plan", "תוכניות", ("plans_view",)),
    ("pic", "תמונות", ("site_images",)),
)
# a role with fewer than five of these places gets its next screens in the bar, under a short name
FILL = (("recipient_file", "החלטות", "note"), ("progress_view", "קומות", "floors"), ("supervision_view", "פיקוח", "eye"),
        ("site_contacts", "אנשי קשר", "people"))
MORE_ICONS = {"protocol_desk": "prot", "site_protocols": "prot", "site_manage": "gear", "site_contacts": "people", "recipient_file": "note", "site_inbox": "note",
              "supervision_view": "eye", "progress_view": "floors", "sites": "sites", "site_view": "board", "supervisor_board": "board",
              "my_items": "task", "site_today": "home", "admin_overview": "gear"}
# the pages that belong to each item of the bar, beside the item's own page
BELONGS = {
    "site_today": ("supervisor_board", "next_meeting_view", "desk"),
    "site_view": ("supervisor_board", "next_meeting_view"),
    "site_search": ("site_view", "site_protocol_search", "task_view", "task_edit", "recipient_file", "site_inbox", "inbox_queue_complete", "baskets_view", "assignments", "remind_view",
                    "task_desk", "task_reminder", "topic_threads_view", "topic_summaries_view", "topic_summary_view", "topic_model_view",
                    "decisions_view", "site_warnings", "cc_report", "missing_people_view", "same_items_view", "site_duplicates",
                    "repeat_duplicates", "continuity_view", "continuity_tune", "task_hygiene_view", "site_equivalences", "dedupe_hub", "task_split_view", "task_link_view"),
    "protocol_desk": ("site_protocols", "meeting_upload", "meeting_review", "meeting_view", "meetings_index", "protocol_dates", "site_audit",
                      "site_split_repair", "progress_board", "catch_up", "catch_up_check", "review_columns",
                      "yellow_view", "site_gmail_check", "site_heading_rows"),
    "plans_view": plan_docs.ENDPOINTS,
    "site_money": ("site_payments", "plan_vs_paid_page", "building_map_page", "invoice_refine", "progress_view", "developer_report"),
    "sites": ("choose_site",),
}
BELONGS["site_protocols"] = BELONGS["protocol_desk"]
BELONGS["my_items"] = ("site_search", "task_desk") + BELONGS["site_search"]  # whose "משימות" is their own list
BELONGS["site_contacts"] = ("contact_card", "contact_edit", "contacts_import")
BELONGS["progress_view"] = ("site_money", "site_payments")


def arrange(side, endpoint):
    """(the bar's items, the items under "תפריט") from the menu a person has. An item stands in one place only."""
    left, tabs = list(side), []
    for icon, label, endpoints in TABS:
        it = next((x for ep in endpoints for x in left if x["ep"] == ep), None)
        if icon == "home" and left and left[0]["ep"] in endpoints:
            it = left[0]  # the menu's first item is where this person starts
        if it is not None:
            left.remove(it)
            tabs.append({**it, "label": label, "icon": icon})
    for ep, label, icon in FILL:
        it = next((x for x in left if x["ep"] == ep), None)
        if it is not None and len(tabs) < 5:
            left.remove(it)
            tabs.append({**it, "label": label, "icon": icon})
    left.sort(key=lambda x: x["ep"] not in ("protocol_desk", "site_protocols"))  # the protocols first, the rest in the menu's order
    more = [{**x, "icon": MORE_ICONS.get(x["ep"], "dot")} for x in left]
    items = tabs + more
    on = next((x for x in items if x["ep"] == endpoint), None) or next((x for x in items if endpoint in BELONGS.get(x["ep"], ())), None)
    if on is None:
        on = next((x for x in items if x["ep"] == "site_manage"), tabs[0] if tabs else None) if endpoint not in ("change_password",) else None
    for x in items:
        x["on"] = x is on
    return tabs, more


PATHS = {
    "home": "M4 11.5 12 5l8 6.5V20h-5.5v-5h-5v5H4z", "task": "M5 4h14v16H5zM8.5 12l2.5 2.5 4.5-5",
    "prot": "M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6", "plan": "M3 6l6-2 6 2 6-2v14l-6 2-6-2-6 2zM9 4v14M15 6v14",
    "pic": "M3 5h18v14H3zM3 16l5-5 4 4 3-3 6 5M15.5 9.5h.01", "money": "M4 20V10M10 20V4M16 20v-7M21 20H3",
    "people": "M9 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7zM2.5 20c0-3.5 3-5.5 6.5-5.5s6.5 2 6.5 5.5M16 4.5a3.5 3.5 0 0 1 0 6.5M18 14.8c2.2.7 3.5 2.5 3.5 5.2",
    "gear": "M4 7h10M18 7h2M4 17h2M10 17h10M16 4.5v5M8 14.5v5", "note": "M5 4h14v11l-5 5H5zM14 20v-5h5M8.5 9h7M8.5 12.5h4",
    "eye": "M2 12s3.5-6.5 10-6.5S22 12 22 12s-3.5 6.5-10 6.5S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z",
    "floors": "M5 21V4h14v17M5 9.5h14M5 15h14M3 21h18", "sites": "M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z",
    "board": "M4 5h16v14H4zM4 10h16M10 10v9", "menu": "M4 7h16M4 12h16M4 17h16", "out": "M10 4H5v16h5M14 8l-4 4 4 4M10 12h10", "dot": "M5 12h14",
}


def _icon(name):
    svg = (f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 24 24' fill='none' stroke='black' stroke-width='1.8' "
           f"stroke-linecap='round' stroke-linejoin='round'><path d='{PATHS[name]}'/></svg>")
    return f"[data-ic={name}]::before{{--i:url(\"data:image/svg+xml,{quote(svg)}\")}}"


CSS = """
/* THE FIXED BAR (31.12.2026, the user: one language and one bar for the whole app). A phone or a narrow window: five places at
   the bottom, the rest under "תפריט". A computer (1200px and up): the same items in the same order at the side. */
""" + "\n".join(_icon(n) for n in PATHS) + """
[data-ic]::before{content:"";flex:none;width:1.5rem;height:1.5rem;background:currentColor;-webkit-mask:var(--i) center/contain no-repeat;mask:var(--i) center/contain no-repeat}
:root{--tabs:0px}
header.top .menub{display:none}
header.top::after{display:none!important}
header.top nav.side,header.top nav.side .more{margin:0!important;border:0!important}
header.top nav.side a{text-decoration:none;box-sizing:border-box}
nav.side .navcnt{margin:0}
@media (max-width:1199px){
body:has(nav.side){--tabs:calc(4rem + env(safe-area-inset-bottom,0px));padding-bottom:var(--tabs)}
header.top nav.side{display:contents}
nav.side .tabs{position:fixed;inset:auto 0 0 0;z-index:40;height:var(--tabs);box-sizing:border-box;padding:0 4px env(safe-area-inset-bottom,0px);display:flex;justify-content:space-around;align-items:stretch;gap:0;background:#fff;border-top:1px solid var(--line);box-shadow:0 -2px 10px rgba(20,40,70,.10)}
header.top nav.side .tabs a{flex:1 1 0;min-width:0;max-width:9rem;min-height:0!important;margin:4px 1px;padding:3px 0!important;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:1px;position:relative;border-radius:14px;color:#4A5563!important;font-size:clamp(12px,min(.75rem,3.5vw),16px);font-weight:600;line-height:1.25;white-space:nowrap}
header.top nav.side .tabs a.on{background:#E3EEF8!important;color:#1D4F7C!important;font-weight:700}
nav.side .tabs .navcnt{position:absolute;top:0;inset-inline-start:calc(50% + 6px);font-size:12px;min-width:18px;line-height:18px;padding:0 4px}
header.top .menub{display:inline-flex;align-items:center;gap:6px;min-height:44px;padding:0 10px;border:0;background:transparent!important;color:#fff;font-size:.9375rem;order:4;position:relative}
header.top .meout,header.top .fsz,header.top .inst{display:none!important}
header.top nav.side .more{display:none}
html.menu-open{overflow:hidden}
html.menu-open nav.side .more{display:flex;flex-direction:column;gap:2px;position:fixed;inset:0 0 0 auto;inset-inline:auto 0;z-index:60;width:min(20rem,86vw);background:#fff;padding:12px 12px calc(16px + env(safe-area-inset-bottom,0px));overflow:auto;box-sizing:border-box;box-shadow:0 0 0 100vmax rgba(15,30,50,.45)}
header.top nav.side .more a{display:flex;align-items:center;gap:12px;min-height:48px!important;padding:0 12px!important;border-radius:12px;color:var(--ink)!important;font-size:1rem;font-weight:600}
header.top nav.side .more a.on{background:#E3EEF8!important;color:#1D4F7C!important}
.more .navcnt{margin-inline-start:auto!important;background:var(--brand)!important;color:#fff!important}
.more .mhead{display:flex;justify-content:space-between;align-items:center;gap:8px;color:var(--ink);padding:0 12px 8px;border-bottom:1px solid var(--line);margin-bottom:6px}
.more .mhead small{display:block;color:var(--gray)}
.more .mfs{display:flex;align-items:center;gap:8px;padding:8px 12px;color:var(--ink);border-top:1px solid var(--line);margin-top:6px}.more .mfs span{margin-inline-end:auto}
.more .mfs button{min-width:48px;min-height:44px;padding:4px 10px}
#ajax-toast{bottom:calc(var(--tabs) + 12px)!important}
.bulk-bar{bottom:calc(var(--tabs) + 6px)!important}.rv .bar,.rv .bar.on{bottom:var(--tabs)}
/* while typing on a phone the keyboard takes half the screen: the bar steps aside */
}
@media (max-width:640px){body:has(main :is(input:not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=file]),textarea):focus) nav.side .tabs{visibility:hidden;transition:none}
/* it returns a moment after the field is left, or it would slide under the finger that presses a save button there */
nav.side .tabs{transition:visibility 0s .4s}}
@media (max-width:900px){.pside{bottom:var(--tabs)!important}}
@media (min-width:641px) and (max-width:1199px){header.top{display:flex!important;align-items:center}header.top .bar{display:contents}header.top form.switch,header.top .site-name{flex:1}}
@media (min-width:1200px){
body:has(nav.side){padding-inline-start:12.5rem}
header.top{grid-template-rows:minmax(3.5rem,auto)!important;border-radius:0 0 0 22px}
header.top nav.side{position:fixed;inset-block:0;inset-inline:0 auto;z-index:40;width:12.5rem;box-sizing:border-box;display:flex;flex-direction:column;gap:0;align-items:stretch;overflow:auto;padding:14px 10px;background:linear-gradient(180deg,#3A7DB8,#2C6AA0)}
header.top.gen nav.side{background:linear-gradient(180deg,#5E6875,#4B5563)}
nav.side .tabs,nav.side .more{display:flex;flex-direction:column;gap:3px}
header.top nav.side a{display:flex;align-items:center;gap:10px;min-height:46px;padding:4px 12px;border-radius:12px;font-size:1rem;font-weight:600;flex:none;white-space:normal;line-height:1.25}
nav.side .more{border-top:1px solid #ffffff40!important;margin-top:10px!important;padding-top:10px}header.top nav.side .more a{font-size:.9375rem;min-height:42px}
header.top nav.side a:not(.on):hover{background:rgba(255,255,255,.16)!important}
nav.side .navcnt{margin-inline-start:auto}
header.top .meout{grid-area:1/5!important}header.top .fsz{grid-area:1/4!important}
nav.side .mhead,nav.side .mfs,nav.side .mout{display:none!important}
}
@media print{nav.side,.menub{display:none!important}body{padding:0!important}}
"""

ITEM = """{% macro nav_item(it) %}<a data-ic="{{ it['icon'] }}"{% if it['on'] %} class="on" aria-current="page"{% endif %} href="{{ it['url'] }}">{{ it['label'] }}{% if it['count'] %} <span class="navcnt{{ ' news' if it['news'] }}"{% if it['news'] %} role="img" aria-label="יש עדכון, {{ it['count'] }}" title="יש עדכון"{% endif %}>{{ it['count'] if it['count'] < 100 else '99+' }}</span>{% endif %}</a>{% endmacro %}"""

HTML = ITEM + """{% if tabs or more %}<nav class="side" id="side" aria-label="תפריט האתר"><div class="tabs">{% for it in tabs %}{{ nav_item(it) }}{% endfor %}</div>
<div class="more" id="more"><div class="mhead"><span><b>{{ me_name }}</b>{% if me_role %}<small>{{ me_role }}</small>{% endif %}</span><button type="button" class="secondary" data-menu="close">סגירה</button></div>
{% for it in more %}{{ nav_item(it) }}{% endfor %}
<div class="mfs"><span>גודל טקסט</span><button type="button" class="secondary" onclick="fsStep(-1)" aria-label="הקטנת טקסט">א-</button><button type="button" class="secondary" onclick="fsStep(1)" aria-label="הגדלת טקסט">א+</button></div>
<button type="button" class="mout" data-install hidden>התקנת האפליקציה</button>
{% if signed_in %}<a class="mout" data-ic="out" href="{{ url_for('logout') }}">יציאה</a>{% endif %}</div></nav>
<button type="button" class="menub" data-ic="menu" data-menu="open" aria-expanded="false" aria-controls="more">תפריט{% set w = more|selectattr('ep', 'equalto', 'protocol_desk')|map(attribute='count')|sum %}{% if w %} <span class="navcnt" role="img" aria-label="{{ 'פרוטוקול אחד מחכה' if w == 1 else w ~ ' פרוטוקולים מחכים' }}">{{ w if w < 100 else '99+' }}</span>{% elif more|selectattr('count')|list %} <span class="navcnt" aria-label="יש מה לראות בתפריט">●</span>{% endif %}</button>
<script>(function(){var h=document.documentElement,o=document.querySelector('.menub'),m=document.getElementById('more');
function set(on){h.classList.toggle('menu-open',on);o.setAttribute('aria-expanded',on);if(on){var c=m.querySelector('[data-menu=close]');if(c)c.focus();}else o.focus();}
document.addEventListener('click',function(e){var b=e.target.closest&&e.target.closest('[data-menu]');if(b){set(b.dataset.menu==='open');return;}
if(h.classList.contains('menu-open')&&!m.contains(e.target))set(false);});
document.addEventListener('keydown',function(e){if(e.key==='Escape'&&h.classList.contains('menu-open'))set(false);});
addEventListener('pageshow',function(){h.classList.remove('menu-open')});})();</script>{% endif %}"""


def general(side, endpoint):
    """The bar outside any site (the administrator's): all its items, in the menu's order."""
    names = {"sites": "כל האתרים", "my_items": "המשימות שלי", "admin_overview": "ניהול כללי"}
    here = endpoint if endpoint in names else "admin_overview"
    return [{**x, "label": names.get(x["ep"], x["label"]), "icon": MORE_ICONS.get(x["ep"], "dot"), "on": x["ep"] == here} for x in side]

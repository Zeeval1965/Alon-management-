"""דוח חודשי ליזמים: one page a month for each site, with what matters to the developers only (the user approved the sample on
2.1.2027). The figures come from what the app already works out (invoices, schedule, skeleton by floors); the sentences are
proposed from the site's tasks and written by the supervisor, because a protocol's wording is not meant for developers as it is.
The user's rules (2.1.2027): a month's report opens only once its invoice was taken in; it is a draft until the supervisor approves
it, and any change after that makes it a draft again; it can be had in English too. The app sends it to nobody.

A site that is still planned, before its permit, has no invoice: its month opens with the month's planning coordination protocol, and
instead of skeleton and money the page shows the way to the permit and where the consultants' design stands (asked for on 2.1.2027)."""
import datetime as dt
import json
import re
from urllib.parse import quote

from flask import Response, abort, flash, redirect, request, url_for

import dev_report_en as en
import dev_report_pdf
import role_caps

core = None  # app.py, set by register()
SCHEMA = """
CREATE TABLE IF NOT EXISTS dev_reports (  -- the monthly report for the developers: its figures and texts as saved; approved_at: NULL = draft
  site_id INTEGER NOT NULL, month TEXT NOT NULL, data TEXT NOT NULL, saved_by TEXT, saved_at TEXT, approved_by TEXT, approved_at TEXT,
  PRIMARY KEY(site_id, month)
);
"""
MONTHS = ("ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני", "יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר")
ITEMS, NEXT, MORE = 4, 4, 8  # rows of each list on the page; how many more tasks are offered
LIMIT = {"lead": 220, "note": 220, "title": 45, "text": 260, "next": 70, "when": 12, "ask": 300,
         "key_name": 30, "key_value": 24, "key_note": 50, "stage_text": 40, "cons_name": 20, "cons_text": 40}
DEVELOPER_ROLES = ("יזם", "נציגות", "בעלי דירות")
APPROVER = "מפקח"
PLANNING = "תכנון להיתר"  # the kind of protocol that opens the report of a site before its permit
KEYS, CONS = 2, 5  # a planned site: key figures written by hand, and consultants in the strip
STATES = {"now": "בעבודה", "done": "הושלם", "": "עוד לא התחיל"}
MONEY_WORDS = re.compile("₪|ש\"ח|תשלום|תוספת|דריש|תביע|הסכם|חריג|הארכ")


def register(module):
    global core
    core = module
    module.app.add_url_rule("/sites/<int:site_id>/developer-report", "developer_report", view, methods=["GET", "POST"])
    module.app.add_url_rule("/sites/<int:site_id>/developer-report.pdf", "developer_report_pdf", pdf)


def month_name(month):
    return f"{MONTHS[int(month[5:]) - 1]} {month[:4]}"


def next_month(month):
    return (dt.date.fromisoformat(month + "-01") + dt.timedelta(days=32)).strftime("%Y-%m")


def shekels(n):
    return f"{n:,.0f} ₪" if n >= 0 else f"\u200e-{-n:,.0f}\u200f ₪"


def short(text, limit):
    """The text in one line, ended at a word when it is longer than the limit."""
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,.;:-") + "…"


def both(he, english):
    """The same words in the report's two languages; pick() takes one of them."""
    return {"he": he, "en": english}


def pick(x, lang):
    if isinstance(x, dict):
        return x[lang] if set(x) == {"he", "en"} else {k: pick(v, lang) for k, v in x.items()}
    return [pick(v, lang) for v in x] if isinstance(x, list) else x


STAGES = (both("מדידה ותיעוד", "Survey and site record"), both("תיק מידע", "Information file"), both("פתיחת בקשה", "Application opened"),
          both("מכון בקרה", "Control Institute"), both("היתר בנייה", "Building permit"))  # the way to the permit, in order


# ---------- when a report can be made, and by whom ----------

def last_invoice(site_id):
    return core.db().execute("SELECT * FROM invoices WHERE site_id=? ORDER BY month DESC, invoice_no DESC LIMIT 1", (site_id,)).fetchone()


def planning_days(site_id, today=None):
    """The days of the approved planning coordination protocols, oldest first; empty once the site is built: it has an invoice, its
    start date has come, or protocols of execution came after those of the planning."""
    c, today = core, (today or dt.date.today()).isoformat()
    land = c.db().execute("SELECT land_date FROM sites WHERE id=?", (site_id,)).fetchone()[0]
    if last_invoice(site_id) or (land and land[:10] <= today):
        return []
    rows = c.db().execute("SELECT DISTINCT substr(meeting_date,1,10), kind FROM meetings WHERE site_id=? AND status='published' AND meeting_date IS NOT NULL "
                          "AND substr(meeting_date,1,10)<=? ORDER BY 1", (site_id, today)).fetchall()
    days = {k: [r[0] for r in rows if c.norm_kind(r[1]) == k] for k in (PLANNING, "ביצוע")}
    return days[PLANNING] if days[PLANNING] and max(days["ביצוע"], default="") <= days[PLANNING][-1] else []


def gate(site_id):
    """{"month", "no", "open", "why"}: the one month whose report can be made now, that of the last invoice, once its chapters are
    approved, or for a planned site that of its last planning protocol."""
    inv = last_invoice(site_id)
    if not inv:
        days = planning_days(site_id)
        if days:
            return {"month": days[-1][:7], "no": None, "open": True,
                    "why": f"אם יאושר עוד פרוטוקול תיאום של {month_name(days[-1][:7])}, אפשר לעדכן את הדוח. הדוח הבא ייפתח עם פרוטוקול התיאום הראשון של חודש חדש."}
        return {"month": None, "no": None, "open": False,
                "why": f"הדוח נפתח אחרי קליטת החשבון הראשון של האתר. באתר שלפני היתר הוא נפתח אחרי אישור פרוטוקול מסוג \"{PLANNING}\"."}
    wait = bool(core.pending_chapters(site_id))
    return {"month": inv["month"], "no": inv["invoice_no"], "open": not wait,
            "why": f"חשבון {inv['invoice_no']} נקלט, ונשאר לאשר את הפרקים שלו. אחרי האישור ייפתח הדוח של {month_name(inv['month'])}." if wait
            else f"הדוח של {month_name(next_month(inv['month']))} ייפתח אחרי קליטת החשבון שלו."}


def may_write(me, site_id):
    return role_caps.can(me, "money_edit", site_id) and not me["is_guest"]


def may_approve(me, site_id):
    """The supervisor of this site (or the general admin), also where others were given the editing of invoices."""
    return may_write(me, site_id) and bool(me["is_admin"] or APPROVER in core.roles_on_site(me, site_id))


def status(site_id, me):
    """One line for the money page."""
    g, r = gate(site_id), core.db().execute("SELECT month, approved_at FROM dev_reports WHERE site_id=? ORDER BY month DESC LIMIT 1", (site_id,)).fetchone()
    if not may_write(me, site_id):
        r = core.db().execute("SELECT month FROM dev_reports WHERE site_id=? AND approved_at IS NOT NULL ORDER BY month DESC LIMIT 1", (site_id,)).fetchone()
        return f"האחרון: {month_name(r['month'])}" if r else "עוד אין דוח מאושר"
    if r and r["month"] == g["month"]:
        return f"{month_name(r['month'])}: {'אושר' if r['approved_at'] else 'טיוטה, מחכה לאישור מפקח'}"
    return f"אפשר להפיק את הדוח של {month_name(g['month'])}" if g["open"] else g["why"]


# ---------- the figures ----------

def strips(site_id, pace):
    """[{label, note, cells: [{name, text, state}]}]: a building's skeleton in the order it is built."""
    c, out, paced = core, [], {b["key"]: b for b in pace}
    paid = lambda p: both(f"שולם {p}%", f"{p}% paid")
    for key, x in c.site_floors(site_id).items():
        b, cells = paced.get(key), []
        if b:
            for r in b["rows"]:
                cur = b["cur"] is r
                word = {"form": both("טפסנות בעבודה", "Formwork under way"), "rebar": both("ברזל בעבודה", "Rebar under way")}.get(r["step"]) or (
                    both("הרצפה טרם נוצקה", "Slab not cast yet") if b["slabs"] else paid(r["paid"]))
                cells.append((r["k"], word if cur else "", "done" if r["done"] else "now" if cur else ""))
        else:
            rows = [(k, p) for k, p in x["floors"] if k not in x["kept"]]
            for k, p in rows if x["up"] is False else reversed(rows):
                cells.append((k, paid(p) if k in x["now"] else "", "done" if p >= c.MAP_DONE else "now" if k in x["now"] else ""))
        under = lambda k: k == "raft" or c._floor_zone(k) == "basement"
        base = [s for k, _t, s in cells if under(k)]
        if len(base) > 1 and set(base) == {"done"}:  # finished basements say nothing one by one
            cells = [("", "", "done")] + [x for x in cells if not under(x[0])]
        if cells:
            notes = [n for n, on in ((both("נבנה מלמעלה למטה", "built from the top down"), x["up"] is False),
                                     (both("בלי המבנה הקיים", "without the existing building"), x["kept"])) if on]
            out.append({"label": both(x["label"], f"Building {key}" if key else "The building"),
                        "note": both(*(" · ".join(n[i] for n in notes) for i in ("he", "en"))),
                        "cells": [{"name": both(c.FLOOR_LABEL(k) if k else "מרתפים", en.floor(k)), "text": t, "state": s} for k, t, s in cells]})
    return out


def facts(site_id, today=None):
    """What the app knows for the report on the day it is made, in both languages: figures, skeleton, money, and the two
    sentences that follow from them."""
    c, today = core, today or dt.date.today()
    days = planning_days(site_id, today)
    if days:
        return planning_facts(site_id, days, today)
    s = c.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
    pace, chapters, inv = c.floor_pace.buildings(site_id, today), c.invoice_chapter_table(site_id), last_invoice(site_id)
    try:
        pvp = c.plan_vs_paid(site_id)
    except ValueError:  # invoices with no schedule to compare with
        pvp = None
    ahead, months = pvp["ahead"] if pvp else None, c.floor_pace.months
    late = max((b for b in pace if (b["late"] or 0) >= c.floor_pace.LATE_DAYS and months(b["late"]) >= 1), key=lambda b: b["late"], default=None)
    figures, lead, note = [], both("", ""), both("", "")
    if late and months(late["late"]) > -(ahead or 0):  # the same rule as the home page: the worse of the two leads
        n, base = months(late["late"]), late["bases"][0]
        about = both(f"כ-{n:g} חודשים" if n > 2 else f"כ{c.floor_pace.words(n)}", f"about {en.months(n)}")
        of = both(f" של {late['label']}", f" of building {late['key']}") if late["key"] else both("", "")
        figures.append({"name": both("איחור בשלד" + of["he"], "Structure delay" + (f", building {late['key']}" if late["key"] else "")),
                        "value": both(about["he"], f"~{en.months(n)}" if n > 2 else about["en"].capitalize()), "bad": True,
                        "note": both("מול הלוח החוזי" + (" וההארכה" if s["extension_months"] else ""), "against the contract schedule" + (" with the extension" if s["extension_months"] else ""))
                        if base["kind"] == "contract" else both("מול לוח הזמנים", "against the schedule")})
        lead = both(f"השלד{of['he']} מאחר ב{about['he']}.", f"The structure{of['en']} is {about['en']} behind schedule.")
        if late["forecast"]:
            f = late["forecast"]
            i = 0 if f.day <= 10 else 1 if f.day <= 20 else 2
            lead["he"] += f" גם אם העבודה תתקדם מעכשיו בקצב שבלוח, הסיום לא צפוי לפני {('תחילת', 'אמצע', 'סוף')[i]} {MONTHS[f.month - 1]} {f.year}."
            lead["en"] += f" Even if work now keeps to the scheduled pace, completion is not expected before {('early', 'mid', 'late')[i]}{'-' if i == 1 else ' '}{en.MONTHS[f.month - 1]} {f.year}."
        if late["cur"] and base["day"]:
            note = both(f"{late['cur']['label']}{of['he']} הייתה אמורה להסתיים עד {base['day'].strftime('%d.%m.%Y')}.",
                        f"{en.slab(late['cur']['k'], late['slabs'])}{of['en']} was due by {en.day(base['day'])}.")
    elif ahead is not None:
        n = abs(ahead)
        figures.append({"name": both("מול לוח הזמנים", "Against the schedule"), "bad": ahead < 0,
                        "value": both("לפי הלוח", "On schedule") if not n else both(("הקדמה של " if ahead > 0 else "איחור של ") + c.months_words(n),
                                                                                       f"{en.months(n).capitalize()} {'ahead' if ahead > 0 else 'behind'}"),
                        "note": both(f"לפי התשלומים עד {pvp['month'][5:]}/{pvp['month'][:4]}", f"by payments up to {en.month_name(pvp['month'])}")})
        lead = both(c.plan_headline(pvp) + ".", "The project is on schedule." if not n else f"The project is {en.months(n)} {'ahead of' if ahead > 0 else 'behind'} schedule.")
    known = c.construction_months(s)
    if known:
        land, end, total = known
        i = c._full_months(land, today) + 1
        figures.append({"name": both("מועד המסירה", "Delivery date") if end else both("חודש ביצוע", "Construction month"), "bad": False,
                        "value": both(end.strftime("%d.%m.%Y"), en.day(end)) if end else both(f"{i} מתוך {total}", f"{i} of {total}"),
                        "note": both("", "") if not end else both(f"חודש ביצוע {i} מתוך {total}", f"construction month {i} of {total}") if 1 <= i <= total
                        else both(f"{total} חודשי ביצוע", f"{total} construction months")})
    split, mil = c.paid_split(chapters), c.money_pages.millions
    done = inv["contract_cum"] if inv["contract_cum"] is not None else split["cum"]
    extra = inv["extras_cum"] if inv["extras_cum"] is not None else split["extra"]
    row = lambda he, english, n, **more: {"name": both(he, english), "value": both(shekels(n), en.shekels(n)), **more}
    if split["amount"]:
        pct = f"{100 * done / split['amount']:.1f}%".replace(".0%", "%")
        figures.append({"name": both("אושר מהחוזה", "Contract work approved"), "value": pct, "bad": False,
                        "note": both(f"{mil(done).removesuffix(' מיליון') if done >= 999_500 else mil(done)} מתוך {mil(split['amount'])} ₪", f"{en.millions(done)} of {en.millions(split['amount'])}")})
    money = [row("עבודות לפי החוזה", "Contract work", done)]
    if extra >= 1:
        figures.append({"name": both("עבודות נוספות שאושרו", "Extra work approved"), "value": both(f"{mil(extra)} ₪", en.millions(extra)),
                        "note": both("מעבר לחוזה", "on top of the contract"), "bad": False})
        money.append(row("עבודות נוספות", "Extra work", extra))
    if inv["index_cum"]:
        money.append(row("הצמדה למדד", "Index linkage", inv["index_cum"]))
    if inv["pay_cum"] is not None:
        rest = inv["pay_cum"] - done - extra - (inv["index_cum"] or 0)
        if abs(rest) >= 1:
            money.append(row("עיכבון וקיזוזים", "Retention and deductions", rest))
        money.append(row("סך הכול לפני מע״מ", "Total before VAT", inv["pay_cum"], total=True))
    says = [both(f"מזה בחשבון האחרון: {shekels(inv['pay_month'])}.", f"Of this, in the last invoice: {en.shekels(inv['pay_month'])}.")] if inv["pay_month"] is not None else []
    missing = c.invoice_due(site_id, today)
    if missing and missing > inv["month"]:
        says.append(both(f"חשבון {MONTHS[int(missing[5:]) - 1]} טרם התקבל.", f"The {en.MONTHS[int(missing[5:]) - 1]} invoice has not been received yet."))
    plan = c.db().execute("SELECT 1 FROM schedule_acts WHERE site_id=? LIMIT 1", (site_id,)).fetchone()
    last = c.db().execute("SELECT MAX(meeting_date) FROM meetings WHERE site_id=? AND status='published' AND meeting_date<=?", (site_id, today.isoformat())).fetchone()[0]
    src = [x for x, on in ((last and both(f"פרוטוקולים עד {c._dmy(last)}", f"meeting protocols up to {en.day(dt.date.fromisoformat(last[:10]))}"), last),
                           (both(f"חשבון {inv['invoice_no']}", f"invoice no. {inv['invoice_no']}"), True), (both("לוח הזמנים", "the schedule"), plan)) if on]
    join = lambda rows, sep: both(*(sep.join(x[i] for x in rows) for i in ("he", "en")))
    src = join(src, ", ")
    calc = both(" המצב מול הלוח ומועד הסיום הם חישוב ולא התחייבות.", " The position against the schedule and the completion date are calculated, not a commitment.") if lead["he"] else both("", "")
    return {"day": today.isoformat(), "invoice": inv["invoice_no"], "figures": figures, "floors": strips(site_id, pace), "lead": lead, "note": note,
            "money_title": both(f"כסף, עד חשבון {inv['invoice_no']} ({month_name(inv['month'])})", f"Money, up to invoice {inv['invoice_no']} ({en.MONTHS[int(inv['month'][5:]) - 1][:3]} {inv['month'][:4]})"),
            "money": money, "money_note": join(says, " "),
            "sources": both(f"מקורות: {src['he']}.{calc['he']} הסכומים לפני מע״מ.", f"Sources: {src['en']}.{calc['en']} Amounts are before VAT.")}


def planning_facts(site_id, days, today):
    """The facts of a site before its permit, in the shape of facts(): all is as of the last planning protocol, so the page does
    not change from one day to the next."""
    last, month = days[-1], [dt.date.fromisoformat(d) for d in days if d[:7] == days[-1][:7]]
    late = sum(1 for t in open_tasks(site_id) if t["target_date"] and t["target_date"][:10] < last)
    dates = both(" ומ-".join(", ".join(d.strftime("%d.%m.%Y") for d in month).rsplit(", ", 1)), " and ".join(", ".join(en.day(d) for d in month).rsplit(", ", 1)))
    no = both("", "")
    return {"day": today.isoformat(), "planning": last, "invoice": None, "floors": [], "lead": no, "note": no, "money": [], "money_title": no, "money_note": no,
            "figures": [{"name": both("נושאים שהיעד שלהם עבר", "Topics past their target date"), "value": str(late), "bad": late > 0,
                         "note": both("מתוך המשימות הפתוחות", "of the open tasks")}],
            "sources": both(f"מקורות: {'פרוטוקולי' if len(month) > 1 else 'פרוטוקול'} תיאום התכנון מ-{dates['he']}. המועדים הם צפי ולא התחייבות.",
                            f"Sources: planning coordination protocol{'s' if len(month) > 1 else ''} of {dates['en']}. Dates are expected, not a commitment.")}


def same_figures(a, b):
    """Whether two readings of the facts say the same; the day they were read and the last protocol are not figures."""
    strip = lambda f: {k: v for k, v in json.loads(json.dumps(f)).items() if k not in ("day", "sources")}
    return strip(a) == strip(b)


# ---------- the sentences ----------

def open_tasks(site_id):
    c = core
    names = set(c.task_status_names("open"))
    return [t for t in c.outside_plans(site_id, c.db().execute("SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND parent_task_id IS NULL", (site_id,)).fetchall())
            if t["status"] in names and t["status"] != c.DEFERRED_STATUS and (t["text"] or "").strip() and not t["text"].strip().startswith("Executive Summary")]


def planning_start(site_id, month):
    """What a planned site's new report begins with: the key figures, stage and consultants of its report before, which change
    slowly; with none before, only the consultants whose subjects have open tasks."""
    for r in core.db().execute("SELECT data FROM dev_reports WHERE site_id=? AND month<? ORDER BY month DESC", (site_id, month)):
        data = json.loads(r["data"])
        if data["facts"].get("planning"):
            return {k: data["texts"][k] for k in ("key", "stage", "stage_text", "cons")}
    count = {}
    for t in open_tasks(site_id):
        topic = core.clean_topic(t["topic"])
        name = next((he for he, words, _en in en.TRADES if any(w in topic for w in words)), None)
        if name:
            count[name] = count.get(name, 0) + 1
    rows = sorted(count.items(), key=lambda x: -x[1])[:CONS]
    return {"key": [], "stage": None, "stage_text": "", "cons": [{"name": k, "text": "נושא אחד פתוח" if n == 1 else f"{n} נושאים פתוחים", "state": "now"} for k, n in rows]}


def proposals(site_id, today=None):
    """What the open tasks suggest: {"items": the tasks most likely to matter to the developers, "next": targets of the coming
    month, "ask": what waits for the developers themselves}. Only a start for whoever writes the report."""
    c, today = core, today or dt.date.today()
    names, floors = set(c.task_status_names("open")), c.site_floors(site_id)
    tasks = open_tasks(site_id)
    seen = dict(c.db().execute("SELECT o.task_id, COUNT(DISTINCT o.meeting_id) FROM task_occurrences o JOIN meetings m ON m.id=o.meeting_id "
                               "WHERE m.site_id=? AND m.status='published' GROUP BY o.task_id", (site_id,)).fetchall())
    marks = ",".join("?" * len(DEVELOPER_ROLES))
    theirs = {r[0] for r in c.db().execute(f"SELECT a.task_id FROM task_assignments a JOIN tasks t ON t.id=a.task_id JOIN memberships m ON m.contact_id=a.contact_id "
                                           f"AND m.site_id=t.site_id WHERE t.site_id=? AND m.site_role IN ({marks})", (site_id, *DEVELOPER_ROLES))}

    def score(t):
        block = c.block_state(t, c.task_place_of(t, floors), floors, names)
        late = bool(t["target_date"]) and t["target_date"] <= today.isoformat()
        return {"yes": 4, "suggest": 1}.get(block, 0) + 2 * late + 2 * bool(MONEY_WORDS.search(t["text"])) + min(seen.get(t["id"], 0), 6) / 3
    ranked = [t for t in sorted(tasks, key=lambda t: (-score(t), t["id"])) if t["id"] not in theirs]
    until = today + dt.timedelta(days=31)
    coming = [(dt.date.fromisoformat(t["target_date"][:10]), short(t["text"], LIMIT["next"])) for t in tasks
              if t["target_date"] and today.isoformat() < t["target_date"][:10] <= until.isoformat()]
    coming = sorted(coming)[:NEXT - 1]
    inv = last_invoice(site_id)
    month = inv and next_month(inv["month"])
    while month and c.invoice_deadline(month) <= today:
        month = next_month(month)
    if month and c.invoice_deadline(month) <= until:
        coming.append((c.invoice_deadline(month), f"חשבון {MONTHS[int(month[5:]) - 1]} אמור להתקבל"))
    return {"items": [{"title": short(c.clean_topic(t["topic"]), LIMIT["title"]), "text": short(t["text"], LIMIT["text"])} for t in ranked[:ITEMS + MORE]],
            "next": [{"text": text, "when": day.strftime("%d.%m")} for day, text in sorted(coming)],
            "ask": short(" ".join(short(t["text"], 150).rstrip(".") + "." for t in tasks if t["id"] in theirs), LIMIT["ask"])}


def typed(form, planning=False):
    """The texts as sent, each cut to its limit; rows without words are dropped."""
    one = lambda name, limit: " ".join(form.get(name, "").split())[:limit]
    items = [{"title": one(f"title_{i}", LIMIT["title"]), "text": one(f"text_{i}", LIMIT["text"])} for i in range(ITEMS)]
    nxt = [{"text": one(f"next_{i}", LIMIT["next"]), "when": one(f"when_{i}", LIMIT["when"])} for i in range(NEXT)]
    more = {}
    if planning:
        rows = lambda n, **names: [{k: one(f"{f}_{i}", LIMIT[f]) for k, f in names.items()} for i in range(n)]
        cons = [{**x, "state": form.get(f"cons_state_{i}", "")} for i, x in enumerate(rows(CONS, name="cons_name", text="cons_text"))]
        stage = form.get("stage", "")
        more = {"key": [x for x in rows(KEYS, name="key_name", value="key_value", note="key_note") if x["name"] and x["value"]],
                "stage": int(stage) if stage in map(str, range(len(STAGES) + 1)) else None, "stage_text": one("stage_text", LIMIT["stage_text"]),
                "cons": [{**x, "state": x["state"] if x["state"] in STATES else ""} for x in cons if x["name"]]}
    return {**more, "lead": one("lead", LIMIT["lead"]), "note": one("note", LIMIT["note"]), "ask": one("ask", LIMIT["ask"]),
            "items": [x for x in items if x["title"] or x["text"]], "next": [x for x in nxt if x["text"]]}


# ---------- the English: kept by the Hebrew it translates, so a changed sentence never keeps the English of the old one ----------

def slots(site_name, t):
    """[(place, its name, the Hebrew)] of every text that needs an English one."""
    rows = [("site", "שם האתר", site_name), ("lead", "השורה התחתונה", t["lead"]), ("note", "משפט על מצב השלד", t["note"])]
    for i, x in enumerate(t.get("key", [])):
        rows += [(f"key_name_{i}", f"נתון {i + 1}", x["name"]), (f"key_value_{i}", f"ערך {i + 1}", x["value"]), (f"key_note_{i}", f"הסבר {i + 1}", x["note"])]
    rows.append(("stage_text", "מצב השלב הנוכחי", t.get("stage_text", "")))
    for i, x in enumerate(t.get("cons", [])):
        rows += [(f"cons_name_{i}", f"יועץ {i + 1}", x["name"]), (f"cons_text_{i}", f"מצב היועץ {i + 1}", x["text"])]
    for i, x in enumerate(t["items"]):
        rows += [(f"title_{i}", f"נושא {i + 1}", x["title"]), (f"text_{i}", f"פירוט {i + 1}", x["text"])]
    for i, x in enumerate(t["next"]):
        rows += [(f"next_{i}", f"בחודש הקרוב {i + 1}", x["text"]), (f"when_{i}", f"מתי {i + 1}", x["when"])]
    return [r for r in rows + [("ask", "מה נדרש מהיזמים", t["ask"])] if r[2] and en.plain(r[2]) is None]


def known_english(site_id, f):
    """{Hebrew: English} without asking anyone: what was written for this site before, and the sentences the app itself wrote."""
    out = {}
    for r in core.db().execute("SELECT data FROM dev_reports WHERE site_id=? ORDER BY month", (site_id,)):
        out.update(json.loads(r["data"])["en"])
    out.update({f"חשבון {he} אמור להתקבל": f"The {name} invoice is due" for he, name in zip(MONTHS, en.MONTHS)})
    out.update({he: english for he, _w, english in en.TRADES} | {x["he"]: x["en"] for x in STAGES})
    out.update({"נושא אחד פתוח": "1 open topic"} | {f"{n} נושאים פתוחים": f"{n} open topics" for n in range(2, 100)})
    return {**out, f["lead"]["he"]: f["lead"]["en"], f["note"]["he"]: f["note"]["en"]}


def english_ready(site_name, data):
    return all(data["en"].get(he) for _p, _n, he in slots(site_name, data["texts"]))


def document(site, month, data, lang="he"):
    """The saved report as dev_report_pdf draws it, in one language."""
    f, t, he = pick(data["facts"], lang), data["texts"], lang == "he"
    say = (lambda x: x) if he else lambda x: en.plain(x) if en.plain(x) is not None else data["en"].get(x, "")
    name, made, ok = say(site["name"]), dt.date.fromisoformat(f["day"]), data.get("approved_at")
    ok = ok and dt.date.fromisoformat(ok[:10])
    under = (f"{name}. הופק ב-{made.strftime('%d.%m.%Y')}, אחרי קליטת חשבון {f['invoice']}." + (f" אושר ב-{ok.strftime('%d.%m.%Y')}." if ok else "")) if he else (
        f"{name}. Issued {en.day(made)}, after invoice no. {f['invoice']} was received." + (f" Approved {en.day(ok)}." if ok else ""))
    if f.get("planning"):
        at, blank = dt.date.fromisoformat(f["planning"]), both("", "")
        under = (f"{name}. שלב תכנון לפני היתר. נכון לפגישת התיאום של {at.strftime('%d.%m.%Y')}." + (f" אושר ב-{ok.strftime('%d.%m.%Y')}." if ok else "")) if he else (
            f"{name}. Planning stage, before the permit. As of the coordination meeting of {en.day(at)}." + (f" Approved {en.day(ok)}." if ok else ""))
        way = [{"name": x[lang], "text": say(t["stage_text"]) if i == t["stage"] else "", "state": "done" if i < t["stage"] else "now" if i == t["stage"] else ""}
               for i, x in enumerate(STAGES)] if t["stage"] is not None else []
        strip = ((both("הדרך להיתר", "The way to the permit"), way), (both("תכנון היועצים", "Consultants' design"), [{**x, "name": say(x["name"]), "text": say(x["text"])} for x in t["cons"]]))
        f = {**f, "figures": [{k: say(v) for k, v in x.items()} for x in t["key"]] + f["figures"], "floors_title": "איפה עומד התכנון" if he else "Where the planning stands",
             "floors": [{"label": label[lang], "note": blank[lang], "cells": cells} for label, cells in strip if cells]}
    return {**f, "lang": lang, "title": f"דוח חודשי ליזמים, {month_name(month)}" if he else f"Monthly report for the developers, {en.month_name(month)}",
            "site": name, "under": under, "draft": not ok, "lead": say(t["lead"]), "note": say(t["note"]), "ask": say(t["ask"]),
            "items": [{k: say(v) for k, v in x.items()} for x in t["items"]], "next": [{k: say(v) for k, v in x.items()} for x in t["next"]]}


def too_long(site, month, data):
    """The language whose page does not hold the texts, or ''."""
    for lang in ("he", "en") if english_ready(site["name"], data) else ("he",):
        try:
            dev_report_pdf.build(document(site, month, data, lang))
        except dev_report_pdf.TooLong:
            return lang
    return ""


# ---------- the pages ----------

LONG = {"he": "✗ הטקסט נשמר, אבל הוא ארוך מדף אחד. צריך לקצר או למחוק סעיף ולשמור שוב.",
        "en": "✗ האנגלית נשמרה, אבל היא ארוכה מדף אחד. צריך לקצר אותה ולשמור שוב."}


def load(site_id, month):
    r = core.db().execute("SELECT * FROM dev_reports WHERE site_id=? AND month=?", (site_id, month)).fetchone()
    return r and {**json.loads(r["data"]), **{k: r[k] for k in ("saved_at", "saved_by", "approved_at", "approved_by")}}


def _site(site_id):
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    if not role_caps.can(core.current_contact(), "money", site_id):
        abort(403)
    return s


def _save(site_id, month, me, data, what):
    """Keeps the report as a draft: whatever was approved before is not what is written now."""
    core.db().execute("INSERT OR REPLACE INTO dev_reports(site_id, month, data, saved_by, saved_at) VALUES (?,?,?,?,?)",
                      (site_id, month, json.dumps(data, ensure_ascii=False), me["email"], dt.datetime.now().isoformat(timespec="microseconds")))
    core.audit(site_id, "דוח חודשי ליזמים", f"{month_name(month)}: {what}")
    core.db().commit()


def _post(s, month, old, live, me):
    """Carries out the button that was pressed; returns (message, where on the page to go back to)."""
    site_id, do = s["id"], request.form.get("do")
    if do == "draft":
        now = facts(site_id) if live else old["facts"]  # a month that is over keeps the figures it was saved with
        texts, known = typed(request.form, bool(now.get("planning"))), known_english(site_id, now)
        rows = slots(s["name"], texts)
        english = {he: known[he] for _p, _n, he in rows if known.get(he)}
        was = {**old.get("was", {}), **{p: old["en"][he] for p, _n, he in slots(s["name"], old["texts"]) if he in old["en"]}} if old else {}
        data = {"facts": now, "texts": texts, "en": english, "was": {p: was[p] for p, _n, he in rows if p in was and he not in english}}
        if old and old["approved_at"] and texts == old["texts"] and same_figures(now, old["facts"]):
            return "לא היה מה לשמור: הדוח המאושר נשאר כמו שהוא", "done"
        _save(site_id, month, me, data, "טיוטה")
        return LONG.get(too_long(s, month, data)) or ("✓ נשמר. הדוח חזר לטיוטה וצריך אישור מחדש" if old and old["approved_at"] else "✓ הטיוטה נשמרה"), "done"
    if not old:
        abort(400)
    data = {k: old[k] for k in ("facts", "texts", "en")} | {"was": old.get("was", {})}
    rows = slots(s["name"], data["texts"])
    if do in ("english", "translate"):
        sent = {he: " ".join(request.form.get("en_" + p, "").split())[:600] for p, _n, he in rows}
        # an English sentence whose Hebrew changed is shown for reference only, until somebody saves it as it is or changes it
        stale = {he for p, _n, he in rows if do == "translate" and he not in data["en"] and sent[he] == data["was"].get(p)}
        english, failed = {he: x for he, x in sent.items() if x and he not in stale}, False
        if do == "translate":
            try:
                english |= en.translate([he for _p, _n, he in rows if he not in english])
            except en.Unavailable as exc:
                core.app.logger.warning("developer report translation: %s", exc)
                failed = True
        data = {**data, "en": english, "was": {p: data["was"][p] for p, _n, he in rows if p in data["was"] and he not in english}}
        if english != old["en"]:
            _save(site_id, month, me, data, "גרסה באנגלית")
        left = sum(1 for _p, _n, he in rows if he not in english)
        return ("✗ התרגום לא הצליח כרגע. אפשר לנסות שוב, או לכתוב את האנגלית ידנית" if failed else LONG.get(too_long(s, month, data)) or
                (f"נשמר. חסרים עוד {left} משפטים באנגלית" if left > 1 else "נשמר. חסר עוד משפט אחד באנגלית" if left else
                 "✓ תורגם. כדאי לקרוא לפני האישור" if do == "translate" else "✓ האנגלית נשמרה")), "en" if left or failed or do == "translate" else "done"
    if do == "approve":
        if not may_approve(me, site_id):
            abort(403)
        if request.form.get("seen") != old["saved_at"]:
            return "✗ הדוח השתנה מאז שהדף נפתח. יש לקרוא אותו שוב ואז לאשר", "done"
        if live and not same_figures(facts(site_id), old["facts"]):
            return "✗ המספרים השתנו מאז השמירה. יש לשמור שוב, לקרוא ואז לאשר", "done"
        long = too_long(s, month, data)
        if long:
            return LONG[long], "done"
        core.db().execute("UPDATE dev_reports SET approved_by=?, approved_at=? WHERE site_id=? AND month=? AND saved_at=?",
                          (me["email"], dt.datetime.now().isoformat(timespec="minutes"), site_id, month, old["saved_at"]))
        core.audit(site_id, "דוח חודשי ליזמים", f"{month_name(month)}: אושר")
        core.db().commit()
        return "✓ הדוח אושר. אפשר להוריד ולשלוח ליזמים", "done"
    abort(400)


def view(site_id):
    c, s, me = core, _site(site_id), core.current_contact()
    edit, g = may_write(me, site_id), gate(site_id)
    rows = c.db().execute("SELECT month, data, approved_at, saved_at FROM dev_reports WHERE site_id=?" + ("" if edit else " AND approved_at IS NOT NULL") + " ORDER BY month DESC", (site_id,)).fetchall()
    saved = [{"month": r["month"], "name": month_name(r["month"]), "ok": bool(r["approved_at"]), "at": c._ddmmyy_dot((r["approved_at"] or r["saved_at"])[:10]),
              "en": english_ready(s["name"], json.loads(r["data"]))} for r in rows]
    if not edit:
        if request.method == "POST":
            abort(403)
        return c.page("דוח חודשי ליזמים", LIST_TPL, s=s, saved=saved, month=None, g=None, edit=False)
    month = request.values.get("month") or (g["month"] if g["open"] else None)
    live = g["open"] and month == g["month"]
    if month and not live and month not in {x["month"] for x in saved}:
        abort(404)
    if not month:
        if request.method == "POST":
            abort(400)
        return c.page("דוח חודשי ליזמים", LIST_TPL, s=s, saved=saved, month=None, g=g, edit=True)
    old = load(site_id, month)
    if request.method == "POST":
        said, where = _post(s, month, old, live, me)
        flash(said)
        return redirect(url_for("developer_report", site_id=site_id, month=month) + "#" + where)
    now = facts(site_id) if live else old["facts"]
    offer = proposals(site_id) if live else {"items": [], "next": [], "ask": ""}
    if old:
        t = dict(old["texts"])
        for k in ("lead", "note"):  # a sentence nobody touched follows the new figures
            if t[k] == old["facts"][k]["he"]:
                t[k] = now[k]["he"]
        used = {x["text"] for x in t["items"]}
        more = [x for x in offer["items"] if x["text"] not in used][:MORE]
    else:
        t = {"lead": now["lead"]["he"], "note": now["note"]["he"], "items": offer["items"][:ITEMS], "next": offer["next"][:NEXT], "ask": offer["ask"]}
        if now.get("planning"):
            t |= planning_start(site_id, month)
        more = offer["items"][ITEMS:]
    pad = lambda x, n: (x + [{}] * n)[:n]
    return c.page("דוח חודשי ליזמים", TPL, s=s, month=month, name=month_name(month), g=g, edit=True, saved=[x for x in saved if x["month"] != month], old=old, f=pick(now, "he"), t=t,
                  made=dt.date.fromisoformat(now["day"]).strftime("%d.%m.%Y"), items=pad(t["items"], ITEMS), nxt=pad(t["next"], NEXT), key=pad(t.get("key", []), KEYS), cons=pad(t.get("cons", []), CONS), STAGES=[x["he"] for x in STAGES], STATES=STATES,
                  PLAN=now.get("planning") and dt.date.fromisoformat(now["planning"]).strftime("%d.%m.%Y"), more=more, L=LIMIT,
                  moved=bool(old) and not same_figures(now, old["facts"]), approver=may_approve(me, site_id), auto=en.available(),
                  approved=old and old["approved_at"] and c._ddmmyy_dot(old["approved_at"][:10]), en_ok=bool(old) and english_ready(s["name"], old),
                  rows=[{"p": p, "name": n, "he": he, "en": old["en"].get(he) or old["was"].get(p, ""), "stale": he not in old["en"] and p in old["was"]} for p, n, he in slots(s["name"], old["texts"])] if old else [])


def pdf(site_id):
    c, s, me = core, _site(site_id), core.current_contact()
    month, lang = request.args.get("month", ""), "en" if request.args.get("lang") == "en" else "he"
    r = load(site_id, month)
    if not r or not (r["approved_at"] or may_write(me, site_id)) or (lang == "en" and not english_ready(s["name"], r)):
        abort(404)
    try:
        data = dev_report_pdf.build(document(s, month, r, lang))
    except dev_report_pdf.TooLong:
        flash(LONG[lang])
        return redirect(url_for("developer_report", site_id=site_id, month=month))
    name = (f"דוח חודשי ליזמים - {s['name']} - {month_name(month)}{'' if r['approved_at'] else ' - טיוטה'}.pdf" if lang == "he" else
            f"Monthly report - {en.plain(s['name']) or r['en'][s['name']]} - {en.month_name(month)}{'' if r['approved_at'] else ' - draft'}.pdf").replace("/", "-")
    return Response(data, mimetype="application/pdf", headers={"Content-Disposition": f"attachment; filename=\"report-{month}-{lang}.pdf\"; filename*=UTF-8''{quote(name)}"})


GET = """{% macro get(m, has_en) %}<a href="{{ url_for('developer_report_pdf', site_id=s['id'], month=m) }}" download>PDF בעברית</a>{% if has_en %}<a href="{{ url_for('developer_report_pdf', site_id=s['id'], month=m, lang='en') }}" download>PDF באנגלית</a>{% endif %}{% endmacro %}"""
SAVED = """{% if saved %}<section class="tg"><h2>{{ 'דוחות קודמים' if month else 'דוחות' }}</h2>{% for x in saved %}<div class="r"><span><b>{{ x.name }}</b> <small>{{ 'אושר ב-' ~ x.at if x.ok else 'טיוטה, נשמרה ב-' ~ x.at }}</small></span>
<span class="lk">{% if edit %}<a href="{{ url_for('developer_report', site_id=s['id'], month=x.month) }}">פתיחה</a>{% endif %}{{ get(x.month, x.en) }}</span></div>{% endfor %}</section>{% endif %}"""
CSS = """<style>
.dr{display:grid;gap:12px;grid-template-columns:minmax(0,1fr);max-width:52rem}.dr .tg{background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px 14px;min-width:0;scroll-margin-top:80px}
.dr .k3{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:8px}.dr .k3>:last-child{grid-column:1/-1}.dr select{width:100%;min-height:44px;font-size:1rem;margin:0}
.dr h2{margin:0 0 6px;font-size:1.125rem}.dr .tg>.note{margin:0 0 8px}.dr label{display:block;font-weight:600;font-size:.9375rem;margin:8px 0 3px}
.dr input[type=text],.dr textarea{width:100%;box-sizing:border-box;font-size:1rem;min-height:44px;margin:0}.dr textarea{resize:vertical;line-height:1.45;field-sizing:content}
.dr .it{border-top:1px solid #EEF0F3;padding:10px 0 12px;display:grid;gap:6px}.dr .it:first-of-type{border-top:0}
.dr .nx{display:grid;grid-template-columns:minmax(0,1fr) 6.5rem;gap:8px;margin-bottom:8px}
.dr .figs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}@media (min-width:760px){.dr .figs{grid-template-columns:repeat(4,minmax(0,1fr))}}
.dr .figs>div{background:#EEF3F9;border-radius:10px;padding:8px 10px}.dr small{color:var(--gray);font-size:.875rem}.dr .figs small{display:block}.dr .figs b{font-size:1.125rem}.dr .bad{color:#B3261E}
.dr .r{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:4px 10px;padding:8px 0;border-top:1px solid #EEF0F3}.dr .r>:first-child{flex:1 1 12rem;min-width:0}.dr h2+.r{border-top:0}
.dr .lk{display:flex;flex-wrap:wrap;gap:4px 16px}.dr .lk a{min-height:44px;display:inline-flex;align-items:center}
.dr summary{min-height:44px;display:flex;align-items:center;cursor:pointer;color:var(--brand);font-weight:600}.dr .do{display:flex;flex-wrap:wrap;gap:8px}.dr .do>*{flex:1 1 11rem;min-height:48px;margin:0}
.dr .warn{background:#FEF0E6;color:#8A3D05;border-radius:10px;padding:8px 12px;margin:8px 0}.dr .st{display:inline-block;border-radius:999px;padding:1px 12px;font-size:.9375rem;font-weight:700;background:#FEF0E6;color:#8A3D05}.dr .st.ok{background:#E3F4EA;color:#17633A}
.dr .tr{border-top:1px solid #EEF0F3;padding:8px 0 10px}.dr .tr p{margin:0 0 4px}.dr .tr [dir=ltr]{text-align:left}
</style>"""
LIST_TPL = GET + CSS + """<div class="dr">{% if g %}<section class="tg" id="wait"><h2>עוד אי אפשר להפיק דוח</h2><p class="note">{{ g.why }}</p><a class="btn primary" href="{{ url_for('site_payments', site_id=s['id']) }}">לחשבונות</a></section>{% endif %}
""" + SAVED + """{% if not saved and not g %}<section class="tg"><h2>עוד אין דוח מאושר</h2><p class="note">הדוח יופיע כאן אחרי שהמפקח יאשר אותו.</p></section>{% endif %}</div>"""
TPL = GET + CSS + """<div class="dr">
{% if old %}<section class="tg" id="done"><h2>{{ name }} <span class="st{{ ' ok' if approved }}">{{ 'אושר ב-' ~ approved if approved else 'טיוטה' }}</span></h2>
<div class="lk">{{ get(month, en_ok) }}</div>
{% if moved %}<p class="warn">המספרים השתנו מאז השמירה. כדי לעדכן את הדוח, יש לשמור אותו שוב.</p>{% endif %}
{% if approved %}<p class="note" style="margin:0">שינוי בדוח יחזיר אותו לטיוטה, ויהיה צריך לאשר שוב.</p>
{% elif approver %}{% if not moved %}<form method="post"><input type="hidden" name="month" value="{{ month }}"><input type="hidden" name="seen" value="{{ old.saved_at }}">
<p class="note" style="margin:0 0 8px">הדוח לא יוצא ליזמים לפני אישור. כדאי לפתוח את ה-PDF ולקרוא.{% if not en_ok %} כרגע האישור יחול על העברית בלבד.{% endif %}</p><div class="do"><button class="primary" name="do" value="approve">אישור הדוח</button></div></form>{% endif %}
{% else %}<p class="note" style="margin:0">הדוח מחכה לאישור המפקח.</p>{% endif %}</section>{% endif %}
<section class="tg"><h2>המספרים בדוח, {{ name }}</h2><p class="note">מתוך המערכת, נכון ל-{{ made }}, {{ "לפי פרוטוקול התיאום של " ~ PLAN if PLAN else "אחרי קליטת חשבון " ~ f.invoice }}.</p>
<div class="figs">{% for x in f.figures %}<div><small>{{ x.name }}</small><b{% if x.bad %} class="bad"{% endif %}>{{ x.value }}</b><small>{{ x.note }}</small></div>{% endfor %}</div></section>
<form method="post" class="dr" id="dr-f"><input type="hidden" name="month" value="{{ month }}">
<section class="tg"><h2>השורה התחתונה</h2><textarea name="lead" rows="2" maxlength="{{ L.lead }}" aria-label="השורה התחתונה">{{ t.lead }}</textarea>
{% if not PLAN %}<label for="dr-note">משפט על מצב השלד</label><textarea id="dr-note" name="note" rows="2" maxlength="{{ L.note }}">{{ t.note }}</textarea>{% endif %}</section>
{% if PLAN %}<section class="tg"><h2>נתונים מרכזיים</h2><p class="note">עד שניים, בראש הדף. למשל: תיק מידע, 10.01.2027, מועד צפוי.</p>
{% for x in key %}<div class="it k3"><input type="text" name="key_name_{{ loop.index0 }}" value="{{ x.name or '' }}" maxlength="{{ L.key_name }}" placeholder="מה" aria-label="נתון {{ loop.index }}"><input type="text" name="key_value_{{ loop.index0 }}" value="{{ x.value or '' }}" maxlength="{{ L.key_value }}" placeholder="תאריך או מצב" aria-label="ערך {{ loop.index }}">
<input type="text" name="key_note_{{ loop.index0 }}" value="{{ x.note or '' }}" maxlength="{{ L.key_note }}" placeholder="הסבר קצר" aria-label="הסבר {{ loop.index }}"></div>{% endfor %}</section>
<section class="tg"><h2>הדרך להיתר</h2><label for="dr-stage">השלב הנוכחי</label><select id="dr-stage" name="stage"><option value="">לא נבחר, החלק לא יופיע</option>{% for x in STAGES %}<option value="{{ loop.index0 }}"{% if t.stage == loop.index0 %} selected{% endif %}>{{ x }}</option>{% endfor %}<option value="{{ STAGES|length }}"{% if t.stage == STAGES|length %} selected{% endif %}>ההיתר התקבל</option></select>
<label for="dr-st">מה המצב בשלב הזה</label><input type="text" id="dr-st" name="stage_text" value="{{ t.stage_text }}" maxlength="{{ L.stage_text }}" placeholder="למשל: הוגש, ממתינים לעירייה"></section>
<section class="tg"><h2>תכנון היועצים</h2><p class="note">עד חמישה. שורה בלי שם לא תופיע.</p>
{% for x in cons %}<div class="it k3"><input type="text" name="cons_name_{{ loop.index0 }}" value="{{ x.name or '' }}" maxlength="{{ L.cons_name }}" placeholder="תחום" aria-label="תחום {{ loop.index }}"><select name="cons_state_{{ loop.index0 }}" aria-label="מצב {{ loop.index }}">{% for k, v in STATES.items() %}<option value="{{ k }}"{% if x.state == k %} selected{% endif %}>{{ v }}</option>{% endfor %}</select>
<input type="text" name="cons_text_{{ loop.index0 }}" value="{{ x.text or '' }}" maxlength="{{ L.cons_text }}" placeholder="מה המצב, במילים קצרות" aria-label="מה המצב {{ loop.index }}"></div>{% endfor %}</section>{% endif %}
<section class="tg"><h2>מה חשוב לדעת</h2><p class="note">עד ארבעה נושאים.{% if not old %} ההצעות נלקחו מהמשימות הפתוחות, בנוסח הפרוטוקול. כדאי לנסח אותן ליזמים.{% endif %}</p>
{% for x in items %}<div class="it"><input type="text" name="title_{{ loop.index0 }}" value="{{ x.title or '' }}" maxlength="{{ L.title }}" placeholder="נושא" aria-label="נושא {{ loop.index }}">
<textarea name="text_{{ loop.index0 }}" rows="3" maxlength="{{ L.text }}" placeholder="מה היזמים צריכים לדעת" aria-label="פירוט {{ loop.index }}">{{ x.text or '' }}</textarea></div>{% endfor %}
{% if more %}<details><summary>עוד משימות שאפשר להוסיף</summary>{% for x in more %}<div class="r"><span><b>{{ x.title }}</b> <small>{{ x.text }}</small></span><button type="button" class="secondary dr-add" data-t="{{ x.title }}" data-x="{{ x.text }}">הוספה</button></div>{% endfor %}<p class="note" id="dr-full" role="status"></p></details>{% endif %}</section>
<section class="tg"><h2>בחודש הקרוב</h2>{% for x in nxt %}<div class="nx"><textarea name="next_{{ loop.index0 }}" rows="1" maxlength="{{ L.next }}" placeholder="מה צפוי" aria-label="מה צפוי {{ loop.index }}">{{ x.text or '' }}</textarea><input type="text" name="when_{{ loop.index0 }}" value="{{ x.when or '' }}" maxlength="{{ L.when }}" placeholder="מתי" aria-label="מתי {{ loop.index }}"></div>{% endfor %}</section>
<section class="tg"><h2>מה נדרש מהיזמים</h2><textarea name="ask" rows="3" maxlength="{{ L.ask }}" aria-label="מה נדרש מהיזמים">{{ t.ask }}</textarea><p class="note" style="margin:6px 0 0">אם לא נדרש דבר, משאירים ריק והחלק לא יופיע.</p></section>
<div class="do"><button class="{{ 'secondary' if old and not moved else 'primary' }}" name="do" value="draft">שמירה כטיוטה</button></div></form>
{% if old %}<section class="tg" id="en"><h2>הדוח באנגלית{% if en_ok %} <span class="st ok">מוכן</span>{% endif %}</h2>
<p class="note">המספרים והכותרות מתורגמים לבד. {{ 'כאן מתרגמים את מה שנכתב בדוח.' if rows else 'אין בדוח טקסט שצריך לתרגם.' }}</p>
<details{% if not en_ok %} open{% endif %}><summary>{{ 'קריאה ותיקון של האנגלית' if en_ok else 'תרגום הטקסטים' }}</summary><form method="post"><input type="hidden" name="month" value="{{ month }}">
{% if auto and not en_ok %}<div class="do" style="margin:0 0 10px"><button class="primary" name="do" value="translate">תרגום אוטומטי לאנגלית</button></div>{% endif %}
{% for x in rows %}<div class="tr"><p><small>{{ x.name }}:</small> {{ x.he }}</p><textarea name="en_{{ x.p }}" dir="ltr" lang="en" rows="1" maxlength="600" aria-label="{{ x.name }} באנגלית">{{ x.en }}</textarea>{% if x.stale %}<small class="bad">העברית השתנתה. צריך לעדכן גם את האנגלית</small>{% endif %}</div>{% endfor %}
{% if rows %}<div class="do"><button class="secondary" name="do" value="english">שמירת האנגלית</button></div>{% endif %}</form></details></section>{% endif %}
<p class="note" style="margin:0">האפליקציה לא שולחת את הדוח. אחרי האישור מורידים אותו ושולחים. {{ g.why }}</p>
""" + SAVED + """</div>
<script>document.querySelectorAll(".dr-add").forEach(function(b){b.addEventListener("click",function(){var i,t,x,m=document.getElementById("dr-full");
for(i=0;i<4;i++){t=document.querySelector("[name=title_"+i+"]");x=document.querySelector("[name=text_"+i+"]");if(!t.value.trim()&&!x.value.trim()){t.value=b.dataset.t;x.value=b.dataset.x;b.closest(".r").remove();m.textContent="נוסף לנושא "+(i+1);return}}
m.textContent="כל ארבעת המקומות מלאים. רוקנו אחד מהם ונסו שוב."})});
(function(){var dirty=false,a=document.querySelector("[value=approve]");document.querySelectorAll("#dr-f,#en form").forEach(function(f){f.addEventListener("input",function(){dirty=true})});
if(a)a.form.addEventListener("submit",function(e){if(dirty){e.preventDefault();a.form.querySelector(".note").textContent="יש שינויים שלא נשמרו. קודם שומרים, קוראים, ואז מאשרים."}})})()</script>"""

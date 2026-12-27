"""Reminders to the people responsible for late and soon-due tasks. The supervisor picks WhatsApp or email, the message
opens ready in their own WhatsApp or mail, and they press send there: the application itself sends nothing."""
import datetime as dt
import re
from urllib.parse import quote

from flask import abort, request, url_for

core = None  # the application module, set by register()

SCHEMA = """
CREATE TABLE IF NOT EXISTS responsible_reminders (  -- a reminder message that was opened; whether it was sent is not known here
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL, contact_id INTEGER NOT NULL, channel TEXT NOT NULL,
  task_ids TEXT, by_name TEXT, at TEXT
);
CREATE INDEX IF NOT EXISTS responsible_reminders_site ON responsible_reminders(site_id, contact_id, at);
"""
CHANNELS = {"whatsapp": "וואטסאפ", "email": "אימייל"}
DAYS_AHEAD = 7  # the same week as "השבוע" on the home page
PICKED_AT_FIRST = 8  # a longer list is not read on a phone; the rest can be marked by hand
LINE_MAX = 110


def wa_number(*fields):
    """The first mobile number in a contact's fields as WhatsApp wants it (972521234567), or ''. An Israeli number that is
    not a mobile one (an office line) is not taken."""
    for field in fields:
        for part in re.split(r"[/,;|\n]|\s{2,}", field or ""):
            plus = part.strip().startswith("+")
            n = re.sub(r"\D", "", part)
            if n.startswith("00"):
                n, plus = n[2:], True
            if n.startswith("972"):
                n = "0" + n[3:].lstrip("0")
            elif plus and 8 <= len(n) <= 15:
                return n  # a number abroad, written with its country code
            if re.fullmatch(r"5\d{8}", n):
                n = "0" + n  # a spreadsheet dropped the leading zero
            if re.fullmatch(r"05\d{8}", n):
                return "972" + n[1:]
    return ""


def _short(text):
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= LINE_MAX else text[:LINE_MAX].rsplit(" ", 1)[0] + "…"


def _days(n):
    return "יום" if n == 1 else "יומיים" if n == 2 else f"{n} ימים"


def due_tasks(site_id, today):
    """The open tasks to remind about, the oldest target first: [{t, kind, when, pick}]. kind: late / week / check. A task
    whose target may be a slip, or that waits for a decision to close it, is listed and not marked."""
    d, day = core.db(), dt.date.fromisoformat(today)
    end = (day + dt.timedelta(days=DAYS_AHEAD)).isoformat()
    late = core.late_open(site_id, today)
    have = {t["id"] for t in late}
    soon = [t for t in core.outside_plans(site_id, d.execute(
        "SELECT * FROM tasks WHERE site_id=? AND merged_into IS NULL AND target_date BETWEEN ? AND ? ORDER BY target_date, id",
        (site_id, today, end)).fetchall())
        if t["id"] not in have and t["status"] not in core.CLOSED_STATUSES + core.INFO_STATUSES and t["status"] != core.DEFERRED_STATUS]
    closing = {r[0] for r in d.execute("SELECT p.task_id FROM task_closure_pending p JOIN tasks t ON t.id = p.task_id WHERE t.site_id=?", (site_id,))}
    out = []
    for t in late + soon:
        target, shown = t["target_date"], core._ddmmyy(t["target_date"])
        if target and target < (t["created_at"] or "")[:10]:
            kind, when, note = "check", "", "היעד כתוב לפני יום הפתיחה, כדאי לבדוק אותו"
        elif target and target < today:
            kind, when, note = "late", f"היעד היה {shown}, באיחור {_days((day - dt.date.fromisoformat(target)).days)}", ""
        elif target and target <= end:
            kind, when, note = "week", f"היעד היום, {shown}" if target == today else f"היעד {shown}", ""
        else:
            kind, when, note = "late", "לטיפול מיידי", ""
        if t["id"] in closing:
            note = "ירדה מהפרוטוקול ומחכה להחלטה אם לסגור"
        out.append({"t": t, "kind": kind, "when": when, "note": note, "pick": not note})
    return out


def responsible(site_id, task_ids):
    """{task_id: [contact, ...]}: the approved responsible people of each task, else the first approved person on it. A
    suggested link that nobody approved is not used, so no reminder goes to the wrong person."""
    found = {}
    if task_ids:
        for r in core.db().execute(
                f"""SELECT a.task_id, a.is_responsible AS resp, c.* FROM task_assignments a JOIN contacts c ON c.id = a.contact_id
                    WHERE a.task_id IN ({",".join("?" * len(task_ids))}) AND a.confirmed=1 AND COALESCE(a.is_cc, 0)=0
                    ORDER BY a.is_responsible DESC, a.id""", list(task_ids)).fetchall():
            found.setdefault(r["task_id"], []).append(r)
    return {tid: [r for r in rows if r["resp"]] or rows[:1] for tid, rows in found.items()}


def compose(head, lines, tail):
    return "\n".join([head, ""] + [f"{i}. {x}" for i, x in enumerate(lines, 1)] + ["", tail])


def people_to_remind(site, me, today=None, only_task=None):
    """(people, tasks with no one to remind, how many are the viewer's own). With only_task, just the people responsible
    for that task, with it alone marked."""
    today = today or dt.date.today().isoformat()
    items = due_tasks(site["id"], today)
    if only_task is not None and only_task not in {x["t"]["id"] for x in items}:  # reminded about before its time, or with no target
        t = core.db().execute("SELECT * FROM tasks WHERE id=? AND site_id=?", (only_task, site["id"])).fetchone()
        if t and not t["merged_into"] and t["status"] not in core.CLOSED_STATUSES + core.INFO_STATUSES:
            shown = core._ddmmyy(t["target_date"])
            items.insert(0, {"t": t, "kind": "other", "when": f"היעד {shown}" if shown else "", "note": "", "pick": True})
    who = responsible(site["id"], [x["t"]["id"] for x in items])
    roles = dict(core.db().execute("SELECT contact_id, site_role FROM memberships WHERE site_id=? ORDER BY id DESC", (site["id"],)).fetchall())
    last = {r["contact_id"]: r for r in core.db().execute(
        "SELECT contact_id, channel, by_name, MAX(at) AS at FROM responsible_reminders WHERE site_id=? GROUP BY contact_id", (site["id"],))}
    people, noone, own = {}, [], 0
    for x in items:
        contacts = who.get(x["t"]["id"], [])
        if not contacts:
            noone.append(x)
        for c in contacts:
            if c["id"] == me["id"]:
                own += only_task in (None, x["t"]["id"])
                continue
            p = people.setdefault(c["id"], {"c": c, "items": []})
            p["items"].append(dict(x))
    if only_task is not None:
        people = {k: p for k, p in people.items() if any(x["t"]["id"] == only_task for x in p["items"])}
        noone = [x for x in noone if x["t"]["id"] == only_task]
    sender = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip()
    see_email, out = core.can_see_emails(site["id"]), []
    for cid, p in people.items():
        c, picked = p["c"], 0
        for x in p["items"]:
            topic = core.clean_topic(x["t"]["topic"] or "")
            words = _short(x["t"]["text"])
            x["line"] = (f"{topic}: " if topic and topic != "כללי" and topic not in words else "") + words + (f" ({x['when']})" if x["when"] else "")
            x["pick"] = x["t"]["id"] == only_task if only_task is not None else x["pick"] and picked < PICKED_AT_FIRST
            picked += x["pick"]
        name = f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() or c["org"] or "ללא שם"
        email = "" if not see_email or not c["email"] or c["email"].endswith("@contact.invalid") else c["email"]
        head = f"שלום {c['first_name'] or name},\nתזכורת למשימות שלך בפרויקט {site['name']}:"
        tail = "נא לעדכן מה המצב ומתי זה יסתיים.\nתודה" + (f", {sender}" if sender else "")
        text = compose(head, [x["line"] for x in p["items"] if x["pick"]], tail)
        number, subject = wa_number(c["mobile"], c["phone"]), f"תזכורת למשימות - {site['name']}"
        out.append({"id": cid, "name": name, "under": " · ".join(y for y in dict.fromkeys((roles.get(cid) or c["role"] or "", c["org"] or "")) if y and y != name),
                    "items": p["items"], "late": sum(x["kind"] == "late" for x in p["items"]), "week": sum(x["kind"] == "week" for x in p["items"]),
                    "check": sum(x["kind"] == "check" for x in p["items"]), "picked": picked, "head": head, "tail": tail, "text": text, "email": email, "subject": subject,
                    "wa": f"https://wa.me/{number}?text=" if number else "", "mail": f"mailto:{quote(email, safe='@')}?subject={quote(subject)}&body=" if email else "",
                    "body": quote(text), "body_mail": quote(text.replace("\n", "\r\n")), "last": last_words(last.get(cid), today),
                    "edit": url_for("contact_edit", contact_id=cid) if core.can_manage_contact(me, cid) else ""})
    out.sort(key=lambda p: (-p["late"], -p["week"], p["name"]))
    return out, noone, own


def last_words(row, today):
    if not row:
        return ""
    n = (dt.date.fromisoformat(today) - dt.date.fromisoformat(row["at"][:10])).days
    when = "היום" if n <= 0 else "אתמול" if n == 1 else f"לפני {_days(n)}"
    return f"תזכורת אחרונה נפתחה {when}, ב{CHANNELS.get(row['channel'], row['channel'])}" + (f", על ידי {row['by_name']}" if row["by_name"] else "")


TPL = """
<style>
.rmd{display:grid;gap:12px;max-width:60rem}
.rmd .p{background:#fff;border:1px solid var(--line);border-radius:14px;padding:12px 14px;min-width:0}
.rmd .top{display:flex;flex-wrap:wrap;gap:8px 14px;align-items:center}
.rmd .nm{flex:1 1 14rem;min-width:0;overflow-wrap:anywhere}.rmd .nm h2{margin:0;font-size:1.125rem}.rmd .nm small{color:var(--gray);font-size:.875rem}
.rmd .c{display:inline-block;padding:1px 8px;border-radius:999px;font-size:.875rem;background:#FEF0E6;color:#8A3F00}.rmd .c.hot{background:#FDECEC;color:#A61B1B}.rmd .c.g{background:#F1F2F4;color:#4A5568}
.rmd .go{display:flex;gap:8px;flex-wrap:wrap}
.rmd .go a{display:inline-flex;align-items:center;justify-content:center;min-height:44px;min-width:6.5rem;box-sizing:border-box;padding:6px 14px;border-radius:10px;font-weight:700;text-decoration:none;color:#fff;background:#17663A}
.rmd .go a.ml{background:#fff;color:#1D4E89;border:1px solid #1D4E89}.rmd .go a[aria-disabled=true]{opacity:.5}
.rmd .last{margin:6px 0 0;font-size:.875rem;color:#1E6B3C}.rmd .last:empty{display:none}.rmd .miss{font-size:.875rem;color:#8A3F00;margin:6px 0 0}
.rmd details{margin-top:8px}.rmd summary{cursor:pointer;min-height:44px;display:flex;align-items:center;color:#1D4E89}
.rmd label.t{display:flex;gap:10px;align-items:flex-start;padding:9px 0;border-top:1px solid #EEF0F3;min-height:44px;box-sizing:border-box}
.rmd label.t input{flex:none;width:20px;height:20px;margin:2px 0 0}.rmd label.t span{min-width:0;overflow-wrap:anywhere}.rmd label.t small{display:block;color:#8A3F00}
.rmd label.msg{display:block;padding-top:9px;border-top:1px solid #EEF0F3}.rmd textarea{display:block;width:100%;max-width:none;box-sizing:border-box;min-height:13rem;font:inherit;margin-top:6px}
.rmd ul{margin:6px 0 0;padding-inline-start:20px}.rmd li{padding:4px 0;overflow-wrap:anywhere}
@media (max-width:600px){.rmd .go{flex:1 1 100%}.rmd .go a{flex:1}}
</style>
<p class="note">{% if one %}תזכורת על משימה אחת. <a href="{{ url_for('remind_view', site_id=s['id']) }}">לכל האחראים</a>{% else %}משימות שהיעד שלהן עבר, או יחול בשבוע הקרוב.{% endif %}
{% if can_send %}ההודעה נפתחת מוכנה בוואטסאפ או במייל שלך, ונשלחת רק כשלוחצים שם "שליחה".{% endif %}</p>
{% if can_send %}<form method="post" action="{{ url_for('remind_opened', site_id=s['id']) }}" id="rmd-log" hidden></form>{% endif %}
<div class="rmd">
{% for p in people %}<section class="p" data-id="{{ p.id }}" data-head="{{ p.head }}" data-tail="{{ p.tail }}">
<div class="top"><div class="nm"><h2><bdi>{{ p.name }}</bdi></h2>{% if p.under %}<small>{{ p.under }}</small>{% endif %}</div>
<div>{% if p.late %}<span class="c hot">{{ p.late }} באיחור</span> {% endif %}{% if p.week %}<span class="c">{{ p.week }} השבוע</span> {% endif %}{% if p.check %}<span class="c g">{{ p.check }} לבדיקה</span>{% endif %}</div>
{% if can_send and (p.wa or p.mail) %}<div class="go">{% if p.wa %}<a class="wa" data-ch="whatsapp" data-base="{{ p.wa }}" href="{{ p.wa }}{{ p.body }}" target="_blank" rel="noopener noreferrer" aria-label="תזכורת בוואטסאפ אל {{ p.name }}">וואטסאפ</a>{% endif %}
{% if p.mail %}<a class="ml" data-ch="email" data-base="{{ p.mail }}" href="{{ p.mail }}{{ p.body_mail }}" aria-label="תזכורת באימייל אל {{ p.name }}">אימייל</a>{% endif %}</div>{% endif %}</div>
{% if can_send and not (p.wa and p.mail) %}<p class="miss">{{ 'חסרים מספר נייד וכתובת מייל' if not p.wa and not p.mail else 'חסר מספר נייד, אפשר רק אימייל' if not p.wa else 'חסרה כתובת מייל, אפשר רק וואטסאפ' }}{% if p.edit %} · <a href="{{ p.edit }}">השלמה באיש הקשר</a>{% endif %}</p>{% endif %}
<p class="last" role="status">{{ p.last }}</p>
<details{% if one %} open{% endif %}><summary><span>המשימות וההודעה (<span class="cnt">{{ p.picked }}</span> מתוך {{ p['items']|length }} בהודעה)</span></summary>
{% for x in p['items'] %}<label class="t"><input type="checkbox" value="{{ x.t['id'] }}" data-line="{{ x.line }}"{% if x.pick %} checked{% endif %}><span>{{ x.line }}{% if x.note %}<small>{{ x.note }}</small>{% endif %}</span></label>{% endfor %}
{% if can_send %}<label class="msg">ההודעה, אפשר לשנות<textarea dir="rtl">{{ p.text }}</textarea></label>{% endif %}</details></section>
{% else %}<p class="note">{{ 'המשימה הזו באחריותך.' if one and own else 'אין למשימה הזו אחראי מאושר שאפשר להזכיר לו.' if one else 'אין כרגע למי להזכיר.' }}</p>{% endfor %}
{% if own and not one %}<p class="note">{{ 'משימה אחת היא' if own == 1 else own ~ ' משימות הן' }} באחריותך, ולכן אין עליהן תזכורת כאן.</p>{% endif %}
{% if noone %}<section class="p"><h2 style="margin:0;font-size:1.125rem">בלי אחראי מאושר ({{ noone|length }})</h2><p class="note">כדי להזכיר, פותחים את המשימה וקובעים לה אחראי.</p>
<ul>{% for x in noone[:10] %}<li><a href="{{ url_for('task_view', task_id=x.t['id']) }}">{{ x.t['text']|truncate(110) }}</a>{% if x.when %} · {{ x.when }}{% endif %}</li>{% endfor %}</ul>
{% if noone|length > 10 %}<details><summary>עוד {{ noone|length - 10 }}</summary><ul>{% for x in noone[10:] %}<li><a href="{{ url_for('task_view', task_id=x.t['id']) }}">{{ x.t['text']|truncate(110) }}</a>{% if x.when %} · {{ x.when }}{% endif %}</li>{% endfor %}</ul></details>{% endif %}</section>{% endif %}
</div>
{% if can_send %}<script>
(function(){
  var log = document.getElementById('rmd-log'), phone = /Android|iPhone|iPad/i.test(navigator.userAgent);
  document.querySelectorAll('.rmd .p[data-id]').forEach(function(p){
    var box = p.querySelector('textarea'), ticks = [].slice.call(p.querySelectorAll('input[type=checkbox]')), last = p.querySelector('.last');
    function picked(){ return ticks.filter(function(c){ return c.checked; }); }
    function off(){ var none = !picked().length; p.querySelectorAll('.go a').forEach(function(a){ a.setAttribute('aria-disabled', none); }); }
    ticks.forEach(function(c){ c.addEventListener('change', function(){
      box.value = [p.dataset.head, ''].concat(picked().map(function(x, i){ return (i + 1) + '. ' + x.dataset.line; }), ['', p.dataset.tail]).join('\\n');
      p.querySelector('.cnt').textContent = picked().length; off();
    }); });
    off();
    p.querySelectorAll('.go a').forEach(function(a){ a.addEventListener('click', function(e){
      if (!picked().length) { e.preventDefault(); last.textContent = 'לא סומנה אף משימה להודעה'; return; }
      var mail = a.dataset.ch === 'email', text = mail ? box.value.replace(/\\r?\\n/g, '\\r\\n') : box.value, url = a.dataset.base + encodeURIComponent(text), said = '';
      // a mail program on a computer cuts a link this long: the text is copied, to be pasted into the open mail
      if (mail && !phone && url.length > 1900 && navigator.clipboard) {
        navigator.clipboard.writeText(box.value); url = a.dataset.base; said = ' ההודעה ארוכה והועתקה: להדביק אותה בגוף המייל (Ctrl+V).';
      }
      a.href = url;
      var fd = new FormData(log); fd.append('contact_id', p.dataset.id); fd.append('channel', a.dataset.ch);
      picked().forEach(function(c){ fd.append('task_id', c.value); });
      fetch(log.action, {method: 'POST', body: fd, credentials: 'same-origin', keepalive: true}).then(function(r){ if (!r.ok) throw 0; return r.json(); })
        .then(function(j){ last.textContent = j.last + '.' + said; }).catch(function(){ last.textContent = 'ההודעה נפתחה, אבל התזכורת לא נרשמה באפליקציה.' + said; });
    }); });
  });
})();
</script>{% endif %}
"""


def remind_view(site_id):
    s = core.db().execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    me, one = core.current_contact(), request.args.get("task", type=int)
    people, noone, own = people_to_remind(s, me, only_task=one)
    return core.page("להזכיר לאחראים - " + s["name"], TPL, s=s, people=people, noone=noone, own=own, one=one, can_send=True)  # a one-hour guest sees the page as is; its send form comes switched off


def remind_opened(site_id):
    """Writes down that a reminder message was opened: for whom, by which way, and on which tasks."""
    d, me = core.db(), core.current_contact()
    site = d.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone() or abort(404)
    cid, channel = request.form.get("contact_id", type=int), request.form.get("channel")
    ids = set(request.form.getlist("task_id", type=int))
    mine = {r[0] for r in d.execute("SELECT a.task_id FROM task_assignments a JOIN tasks t ON t.id = a.task_id "
                                    "WHERE t.site_id=? AND a.contact_id=? AND a.confirmed=1", (site["id"], cid))}
    if channel not in CHANNELS or not ids or not ids <= mine:
        abort(400)
    c = d.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()
    by = f"{me['first_name'] or ''} {me['last_name'] or ''}".strip()
    now = dt.datetime.now()
    d.execute("INSERT INTO responsible_reminders(site_id, contact_id, channel, task_ids, by_name, at) VALUES (?,?,?,?,?,?)",
              (site_id, cid, channel, ",".join(map(str, sorted(ids))), by, now.isoformat(timespec="minutes")))
    core.audit(site_id, "פתיחת תזכורת לאחראי", f"{c['first_name'] or ''} {c['last_name'] or ''}".strip() + f", ב{CHANNELS[channel]}, {len(ids)} משימות")
    d.commit()
    return {"last": last_words({"at": now.isoformat(timespec="minutes"), "channel": channel, "by_name": by}, now.date().isoformat())}


def register(app, module):
    global core
    core = module
    app.add_url_rule("/sites/<int:site_id>/remind", "remind_view", remind_view)
    app.add_url_rule("/sites/<int:site_id>/remind/opened", "remind_opened", remind_opened, methods=["POST"])

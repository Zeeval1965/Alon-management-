"""The list of the site's plans: trade, name, number, the date of the update as the plan itself writes it, and what the update
is, from the plan's own table of changes. What a plan does not write is said, never filled in from the day its file came in."""
import io
import json
import os

from flask import Response, abort, request, url_for

import plan_docs as P
import plan_rules as R
from plan_screens import CSS, FINE_JS, STATE_CSS

NO_DATE, SHEET_DATE = "אין תאריך עדכון בתוכנית", "תאריך הגיליון. תאריך עדכון לא כתוב"
NO_CHANGE = "מהות השינוי לא כתובה בתוכנית"
TYPES = (("plan", "תוכניות", R.DRAWINGS), ("list", "רשימות", ("רשימה",)), ("spec", "נספחים ומפרטים", ("נספח", "מפרט מיוחד")))
NONE_OF = {"plan": "אין כאן תוכניות.", "list": "אין כאן רשימות (אלומיניום, מסגרות, נגרות ודומות).", "spec": "אין כאן נספחים או מפרטים."}


def type_of(kind):
    return next((key for key, _, kinds in TYPES if kind in kinds), "")


def _table_stops_before(f):
    """The edition is newer than the last row of the plan's table of changes: the table says nothing about it."""
    nos = [int(c["no"]) for c in f["changes"] if c["no"].isdigit()]
    return bool(nos) and f["edition"].isdigit() and int(f["edition"]) > max(nos)


def update_date(e, f):
    """(the date of the update, where it is from): 'plan' = written as the edition's date or in the table of changes; 'sheet' =
    only the date the sheet was issued is written; '' = none. The day the file was uploaded is not a date of the plan."""
    day = f["edition_date"] or ""
    if not day or e["source"] == "legacy":  # the previous screen kept the day of uploading as the date
        return "", ""
    if _table_stops_before(f) and any(c["date"] == day for c in f["changes"]):
        return "", ""  # the date of an earlier edition
    if day != f["doc_date"] or any(c["date"] == day for c in f["changes"]):
        return day, "plan"
    raw = P.plan_reader.read_before(e["sha256"])
    return day, "sheet" if raw is not None and R.iso_date(raw.get("edition_date")) != day else "plan"


def last_change(f):
    """(the rows of the table of changes that are of this edition, the rest, newest first)"""
    rows = sorted((c for c in f["changes"] if c["text"] or c["date"]), key=lambda c: (c["date"], int(c["no"]) if c["no"].isdigit() else 0), reverse=True)
    if not rows or _table_stops_before(f):
        return [], rows
    mine = [c for c in rows if f["edition"] and c["no"].upper() == f["edition"].upper()]
    newest = max(c["date"] for c in rows)
    mine = mine or ([c for c in rows if c["date"] == newest] if newest else rows[:1])
    return mine, [c for c in rows if c not in mine]


def rows_of(site_id, manage):
    """Every plan of the site in its valid edition, or the one that waits when none is valid yet."""
    names, out = {b["id"]: b["name"] for b in P.buildings(site_id)}, []
    for p in P.site_plans(site_id):
        if p["cancelled"] or p["kind"] == R.INDEX or not (manage or p["current"] or p["wait"]):
            continue
        e = p["latest"]
        f = P.edition_fields(e)
        day, where = update_date(e, f)
        now, before = last_change(f)
        out.append({"id": p["id"], "open": e["id"], "trade": p["discipline"], "title": p["title"], "no": p["sheet"], "kind": p["kind"], "edition": e["edition"] or "",
                    "building": names.get(p["building_id"], "כל הבניינים") if len(names) > 1 else "", "building_id": p["building_id"],
                    "date": day, "date_from": where, "warn": (f"אין תאריך למהדורה {f['edition']} בתוכנית" if _table_stops_before(f) else NO_DATE) if not where else SHEET_DATE if where == "sheet" else "",
                    "now": now, "before": before, "what": "; ".join(c["text"] for c in now if c["text"]), "state": e["state"],
                    "asks": P.concerns(e, p["issues"]), "valid": (p["current"]["edition"] or "קודמת") if p["current"] and e["id"] != p["current"]["id"] else "", "drive": P.drive_link(e) if manage else "", "came": P.updated_on(p)})
    out.sort(key=lambda r: (R.trade_order(r["trade"]), r["building"], r["no"] or "\uffff", r["title"]))
    return out


def _kind_by_name(name):
    """What a file that was not read is, as far as its own name says."""
    t = R.clean(name).lower()
    if "מפרט" in t:
        return "מפרט מיוחד"
    return "רשימה" if "רשימ" in t or "list" in t or "lst" in t else ""


def unchecked_rows(site_id):
    """The files whose details a person still has to check: they are in the site's folder and not in the list yet. A plan
    that is in the list because of such a file is not said twice."""
    blds, shown = P.buildings(site_id), {p["show"]["id"] for p in P.site_plans(site_id)}
    names, out = {b["id"]: b["name"] for b in blds}, []
    for e in P.db().execute("SELECT * FROM plan_editions WHERE site_id=? AND state='review' ORDER BY id", (site_id,)):
        if e["id"] in shown:
            continue
        f, hints = P.edition_fields(e), json.loads(e["hints"] or "{}")
        bid = P.file_building(e, f)[0]
        file = os.path.splitext(R.clean(e["original_name"]))[0]
        out.append({"id": e["id"], "title": f["title"] or file, "file": file if f["title"] and R.norm_title(file) != R.norm_title(f["title"]) else "",
                    "trade": f["discipline"] or hints.get("discipline") or hints.get("folder_discipline") or "ללא תחום",
                    "kind": f["kind"] or hints.get("kind") or hints.get("folder_kind") or _kind_by_name(e["original_name"]),
                    "building_id": bid, "building": names.get(bid, "") if len(names) > 1 else "", "edition": e["edition"] or "",
                    "drive": P.drive_link(e), "why": "; ".join(x[1] for x in json.loads(e["reasons"] or "[]"))})
    return out


LIST_TPL = CSS + """<style>
.pt{width:100%;border-collapse:collapse;background:#fff}.pt th{background:var(--graphite);color:#fff;text-align:start;padding:.6rem .7rem;font-size:.875rem;position:static}
.pt td{padding:.6rem .7rem;border-bottom:1px solid var(--line);vertical-align:top;overflow-wrap:anywhere}.pt td small{color:#4A5260}.pt .day{white-space:nowrap}
.pt .no-date{display:inline-block;background:#FFF0DC;color:#6E3900;border-radius:.5rem;padding:.15rem .5rem;font-size:.875rem;white-space:normal}
.pt details summary,.pl-box .pt-show{min-height:44px;font-size:.875rem;font-weight:400;color:var(--brand-dark);text-decoration:underline}.pt-kinds{display:flex;flex-wrap:wrap;gap:.5rem;margin-bottom:1rem}.pt-kinds a{display:inline-flex;align-items:center;gap:.4rem;min-height:44px;box-sizing:border-box;padding:.3rem .9rem;border:1px solid var(--line);border-radius:999px;background:#fff;color:var(--ink);text-decoration:none}.pt-kinds a[aria-current]{background:var(--graphite);border-color:var(--graphite);color:#fff}.pl-find{display:flex;flex-wrap:wrap;gap:.6rem;align-items:end;margin-bottom:1rem}.pl-find label{display:flex;flex-direction:column;gap:.25rem;font-size:.875rem;color:#33485A}.pl-find select{min-height:44px}
@media(max-width:760px){.pt,.pt tbody,.pt tr,.pt td{display:block}.pt{background:none;box-shadow:none}.pt thead{display:none}.pt tr{background:#fff;border:1px solid var(--line);border-radius:14px;margin-bottom:.8rem;padding:.6rem .9rem}.pt td{border:0;padding:.25rem 0}.pt td[data-l]:before{content:attr(data-l) ": ";color:#4A5260;font-size:.875rem}.pt .day{white-space:normal}.pl-find label,.pl-find select{flex:1 1 100%;width:100%}}
@media print{header,.crumbs,.noprint,nav{display:none!important}}
</style><div class="pl" style="max-width:none">
<div class="pl-top noprint"><a href="{{ url_for('plans_view', site_id=s['id'], part='plans') }}">→ לכל התוכניות</a><a class="btn sp" href="{{ url_for('plan_list_file', site_id=s['id'], d=trade or None, b=b or None, t=kind or None, no_date=1 if no_date else None) }}">הורדה ל-Excel</a></div>
<form class="pl-find noprint" method="get">
<label>מקצוע<select name="d" onchange="this.form.submit()"><option value="">כל המקצועות</option>{% for t in trades %}<option{% if t == trade %} selected{% endif %}>{{ t }}</option>{% endfor %}</select></label>
{% if blds|length > 1 %}<label>בניין<select name="b" onchange="this.form.submit()"><option value="">כל הבניינים</option>{% for x in blds %}<option value="{{ x['id'] }}"{% if x['id'] == b %} selected{% endif %}>{{ x['name'] }}</option>{% endfor %}</select></label>{% endif %}
{% if kind %}<input type="hidden" name="t" value="{{ kind }}">{% endif %}{% if no_date %}<input type="hidden" name="no_date" value="1">{% endif %}<noscript><button>הצגה</button></noscript></form>
<nav class="pt-kinds noprint" aria-label="סוג המסמך">{% for key, name, n in types %}<a href="{{ url_for('plan_list', site_id=s['id'], d=trade or None, b=b or None, t=key or None, no_date=1 if no_date else None) }}"{% if key == kind %} aria-current="true"{% endif %}>{{ name }} <b>{{ n }}</b></a>{% endfor %}</nav>
{% if n_warn or no_date %}<div class="pl-do noprint"><a class="wait" href="{{ url_for('plan_list', site_id=s['id'], d=trade or None, b=b or None, t=kind or None, no_date=None if no_date else 1) }}"{% if no_date %} aria-current="true"{% endif %}><strong>{{ n_warn }}</strong>בלי תאריך עדכון בתוכנית</a></div>{% endif %}
{% if rows %}<p class="note">{{ 'מסמך אחד' if rows|length == 1 else rows|length ~ ' מסמכים' }} ברשימה. התאריך ומהות השינוי הם כפי שכתובים בתוכנית.</p>{% endif %}
{% if unchecked %}<section class="pl-box noprint"><h2>{{ 'קובץ אחד מחכה' if unchecked|length == 1 else unchecked|length ~ ' קבצים מחכים' }} לבדיקת פרטים</h2><p class="note">הקבצים האלה נקלטו, אבל עוד לא נכנסו לרשימה. בודקים את הפרטים, והם עוברים לאישור.</p>
<details{% if kind or unchecked|length < 6 %} open{% endif %}><summary class="pt-show">הצגת הקבצים</summary>{% for e in unchecked %}<div class="pl-row"><span class="g"><b>{{ e.title }}</b><br><small class="note">{{ [e.kind, e.trade, e.building, 'קובץ: ' ~ e.file if e.file else '']|select|join(' · ') }}</small>{% if e.why %}<br><small>{{ e.why }}</small>{% endif %}</span><a class="btn" href="{{ url_for('plan_review', edition_id=e.id) }}">בדיקת הפרטים</a></div>{% endfor %}</details></section>{% endif %}
{% if rows %}<table class="pt"><thead><tr><th>מקצוע</th><th>שם תוכנית</th><th>מספר תוכנית</th><th>מהדורה</th><th>תאריך עדכון</th><th>מה בעדכון</th></tr></thead><tbody>
{% for r in rows %}<tr><td data-l="מקצוע">{{ r.trade }}</td>
<td><a href="{{ url_for('plan_open', edition_id=r.open) }}" target="_blank" rel="noopener" title="פתיחת השרטוט"><b>{{ r.title }}</b></a>{% if r.building or r.kind != 'תוכנית' %}<br><small>{{ [r.building, r.kind if r.kind != 'תוכנית' else '']|select|join(' · ') }}</small>{% endif %}{% if r.state != 'current' %}<br><span class="pill {{ css[r.state] }}">{{ labels[r.state] }}</span>{% endif %}{% if r.valid %}<br><small>בתוקף עד האישור: מהדורה {{ r.valid }}</small>{% endif %}<br><a class="noprint" href="{{ url_for('plan_doc_view', doc_id=r.id) }}">פרטים וגרסאות</a>{% if r.drive %} &nbsp; <a class="noprint" href="{{ r.drive }}" target="_blank" rel="noopener">הקובץ בדרייב</a>{% endif %}{% if r.asks %}<details class="mark"><summary><span class="pill check">{{ 'סוגיה אחת לבדיקה' if r.asks|length == 1 else r.asks|length ~ ' סוגיות לבדיקה' }}</span></summary><ul>{% for x in r.asks %}<li>{{ x }}</li>{% endfor %}</ul>{% if manage %}<form class="fine" method="post" action="{{ url_for('plan_decide', edition_id=r.open) }}"><button name="action" value="fine">תקין, להוריד את הסימון</button></form>{% endif %}</details>{% endif %}</td>
<td data-l="מספר">{% if r.no %}<bdi>{{ r.no }}</bdi>{% else %}<small>לא כתוב</small>{% endif %}</td>
<td data-l="מהדורה">{% if r.edition %}<bdi>{{ r.edition }}</bdi>{% else %}<small>לא כתובה</small>{% endif %}{% if r.came %}<br><small>הגרסה עלתה {{ r.came|ddmmyy }}</small>{% endif %}</td>
<td class="day" data-l="תאריך עדכון">{% if r.date %}{{ r.date|ddmmyy }}{% endif %}{% if r.warn %}{% if r.date %}<br>{% endif %}<span class="no-date">{{ r.warn }}</span>{% endif %}</td>
<td data-l="מה בעדכון">{% if r.what %}{{ r.what }}{% else %}<small>{{ no_change }}</small>{% endif %}{% if r.before %}<details><summary>{{ 'שינוי קודם אחד' if r.before|length == 1 else r.before|length ~ ' שינויים קודמים' }}</summary><ul>{% for c in r.before %}<li>{{ c.date|ddmmyy if c.date else 'בלי תאריך' }}{% if c.no %} · <bdi>{{ c.no }}</bdi>{% endif %} · {{ c.text or no_change }}</li>{% endfor %}</ul></details>{% endif %}</td></tr>
{% endfor %}</tbody></table>{% elif not unchecked %}<p class="pl-box">{{ none_of.get(kind, 'אין תוכניות להצגה.') }}</p>{% endif %}</div>""" + FINE_JS


def _asked(site_id):
    """(site, the rows asked for, the files not checked yet that were asked for, what the page needs of the filters)"""
    s, manage = P._site(site_id), P.can_manage(P.core.current_contact(), site_id)
    every, unchecked = rows_of(site_id, manage), unchecked_rows(site_id) if manage else []  # who only looks sees no file before it was checked
    trade, b, no_date, kind = request.args.get("d") or "", request.args.get("b", type=int), request.args.get("no_date") == "1", request.args.get("t") or ""
    if b and b not in {x["id"] for x in P.buildings(site_id)} or kind and kind not in NONE_OF:
        abort(404)
    asked = lambda r: (not trade or r["trade"] == trade) and (not b or r["building_id"] in (b, None))
    rows, files = [r for r in every if asked(r)], [r for r in unchecked if asked(r)]
    types = [("", "הכול", len(rows) + len(files))] + [(key, name, sum(type_of(r["kind"]) == key for r in rows + files)) for key, name, _ in TYPES]
    rows, files = ([r for r in some if not kind or type_of(r["kind"]) == kind] for some in (rows, files))
    n_warn = sum(1 for r in rows if r["warn"])
    return s, [r for r in rows if r["warn"] or not no_date], [] if no_date else files, {
        "trade": trade, "b": b, "no_date": no_date, "kind": kind, "n_warn": n_warn, "types": types,
        "trades": list(dict.fromkeys(r["trade"] for r in every + unchecked))}


def plan_list(site_id):
    s, rows, unchecked, asked = _asked(site_id)
    return P.core.page("רשימת תוכניות - " + s["name"], LIST_TPL, s=s, rows=rows, unchecked=unchecked, blds=P.buildings(site_id), none_of=NONE_OF,
                       css=STATE_CSS, labels=P.STATE_LABEL, no_change=NO_CHANGE, manage=P.can_manage(P.core.current_contact(), site_id), **asked)


def plan_list_file(site_id):
    """The same list as an Excel file."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from urllib.parse import quote
    s, rows, unchecked, _ = _asked(site_id)
    book = openpyxl.Workbook()
    ws = book.active
    ws.title, ws.sheet_view.rightToLeft, ws.freeze_panes = "רשימת תוכניות", True, "A2"
    say = lambda c: f"{R._heb(c['date']) or 'בלי תאריך'}: {c['text'] or NO_CHANGE}"
    table = [["מקצוע", "שם תוכנית", "מספר תוכנית", "בניין", "סוג", "מהדורה", "תאריך עדכון", "הערה לתאריך", "מה בעדכון", "שינויים קודמים", "מצב", "סוגיות לבדיקה", "קישור לדרייב"]] + [
        [r["trade"], r["title"], r["no"], r["building"], r["kind"], r["edition"], R._heb(r["date"]), r["warn"], r["what"] or NO_CHANGE,
         "\n".join(say(c) for c in r["before"]), P.STATE_LABEL[r["state"]] + (f". בתוקף עד האישור: מהדורה {r['valid']}" if r["valid"] else ""), "\n".join(r["asks"]), r["drive"]] for r in rows] + [
        [r["trade"], r["title"], "", r["building"], r["kind"], r["edition"], "", "", "", "", "לבדיקת פרטים: " + (r["why"] or r["file"]), "", r["drive"]] for r in unchecked]
    for i, line in enumerate(table, 1):
        for k, text in enumerate(line, 1):
            cell = ws.cell(i, k, openpyxl.cell.cell.ILLEGAL_CHARACTERS_RE.sub("", text))
            cell.data_type = "s"  # words of a plan are never a formula
            cell.alignment = Alignment(wrap_text=True, vertical="top", horizontal="right")
            if i == 1:
                cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F3A56")
            elif k == 13 and text:
                cell.hyperlink, cell.value, cell.font = text, "פתיחה בדרייב", Font(color="0563C1", underline="single")
            elif k == 8 and text:
                cell.fill = PatternFill("solid", fgColor="FFF0DC")
    for k, width in enumerate((16, 42, 18, 16, 14, 10, 13, 24, 48, 48, 14, 48, 16), 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(k)].width = width
    ws.auto_filter.ref = ws.dimensions
    out = io.BytesIO()
    book.save(out)
    resp = Response(out.getvalue(), mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp.headers["Content-Disposition"] = f"attachment; filename*=UTF-8''{quote('רשימת תוכניות - ' + s['name'] + '.xlsx')}"
    return resp


def add_routes(app):
    app.add_url_rule("/sites/<int:site_id>/plans/list", "plan_list", plan_list)
    app.add_url_rule("/sites/<int:site_id>/plans/list.xlsx", "plan_list_file", plan_list_file)

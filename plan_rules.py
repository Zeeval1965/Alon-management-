"""Rules of the plan register, with no database and no web: reading a level or a date, which plan a file is an edition
of, what does not agree inside one file, and what changed between two editions."""
import datetime as dt
import difflib
import hashlib
import re

SCHEME, DETAIL = "סכמה עקרונית", "פרט מיוחד לאתר"
INDEX = "אינדקס תוכניות"  # a planner's own list of the drawings they issued
KINDS = ("תוכנית", SCHEME, DETAIL, "רשימה", "נספח", "מפרט מיוחד", INDEX)
DRAWINGS = KINDS[:3]
TRACKS = ("ביצוע", "היתר")
STAGES = ("לא מוגדר", "פנימי", "לעיון", "להתייחסות יועצים", "לאישור", "למכרז", "לביצוע")
EXECUTION = "לביצוע"
SAME_FLOOR = 0.35      # two levels closer than this (concrete and finish) are one floor
FILE_DATE_GAP = 30     # days between the date in the file's name and every date inside it, before it is worth asking

_MARKS = re.compile("[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufffd]")
DISCIPLINE_WORDS = (
    ("קונסטרוקטור", ("קונסטרוק", "הנדסת בנין", "הנדסת בניין", "structur", "שלד")), ("אדריכל", ("אדריכל", "architect")),
    ("אלומיניום", ("אלומיניום", "אלומניום")), ("אקוסטיקה", ("אקוסט", "acoust")), ("ניהול בים", ("ניהול בים", "bim", "בים")),
    ("תנועה", ("יועץ תנועה", "תנועה", "traffic")), ("אינסטלציה", ("אינסטלצ", "אנסטלצ", "תברואה", "plumb")),
    ("חשמל", ("חשמל", "electr")), ("מיזוג", ("מיזוג", "hvac")), ("בניה ירוקה", ("בניה ירוקה", "בנייה ירוקה")),
    ("תרמי", ("תרמי", "בידוד תרמי")), ("מעליות", ("מעלי",)), ("בטיחות", ("בטיחות",)), ("איטום", ("איטום",)),
    ("נגישות", ("נגישות",)), ("קרקע", ("ביסוס וקרקע", "יועץ קרקע")), ("פיתוח", ("פיתוח",)), ("תאורה", ("תאורה",)))


NO_TRADE = "ללא תחום"
FIRST_TRADES = ("אדריכל", "קונסטרוקטור", "אינסטלציה", "חשמל", "מיזוג")


def trade_order(name):
    """Sorts trades as they are shown: the architect always first, what has no trade last."""
    return (FIRST_TRADES.index(name) if name in FIRST_TRADES else len(FIRST_TRADES) + (name in ("", None, NO_TRADE)), name or "")


def clean(text):
    return re.sub(r"\s+", " ", _MARKS.sub("", str(text or ""))).strip()


def norm_title(text):
    """A title for comparing: 'תכנית' and 'תוכנית' are one word, no marks and no levels."""
    t = clean(text).lower().replace("תוכנית", "תכנית").replace("–", "-")
    t = re.sub(r"[±+\-]?\s?\d+\.\d+|במפלס|מפלס", " ", t)
    return re.sub(r"[^\w]+", " ", t).strip()


def norm_sheet(text):
    return re.sub(r"[\s.]", "", clean(text)).upper()


def number(value):
    """'+4.50', '-8.25', '4.50-' (a minus that right-to-left text moved), '±0.00' or a number, as a float; else None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return round(float(value), 3)
    t = clean(value).replace("−", "-").replace("–", "-").replace(",", ".")
    m = re.search(r"([+\-±]?)\s*(\d+(?:\.\d+)?)\s*([+\-]?)", t)
    if not m:
        return None
    n = float(m.group(2))
    return round(-n if "-" in (m.group(1), m.group(3)) else n, 3)


def level_text(value):
    """4.5 -> '+4.50', 0 -> '±0.00'."""
    if value is None:
        return ""
    return "±0.00" if abs(value) < 0.005 else f"{value:+.2f}"


_MONTHS = {name: i for i, names in enumerate((("ינואר", "jan"), ("פברואר", "feb"), ("מרץ", "מרס", "mar"), ("אפריל", "apr"), ("מאי", "may"), ("יוני", "jun"), ("יולי", "jul"),
           ("אוגוסט", "aug"), ("ספטמבר", "sep"), ("אוקטובר", "oct"), ("נובמבר", "nov"), ("דצמבר", "dec")), 1) for name in names}
_NAMED_DATE = re.compile(r"(?<!\d)(\d{1,2})[\s\-]*(?:ב|ל)?[\s\-]*(" + "|".join(_MONTHS) + r")[a-z]*\.?[\s,\-]*(\d{4}|(?<=-)\d{2})(?!\d)|(?<![a-z])(" + "|".join(m for m in _MONTHS if m.isascii()) + r")[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?!\d)")


def iso_date(text):
    """dd.mm.yy, dd/mm/yyyy, yyyy-mm-dd or a date with the month's name ('20 יוני 2023') as ISO; '' when it is no date."""
    t = clean(text)
    named = _NAMED_DATE.search(t.lower())
    if named:
        d, m, y, m2, d2, y2 = named.groups()
        t = f"{'20' * (len(y or y2) == 2)}{y or y2}-{_MONTHS[m or m2]}-{d or d2}"
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    parts = (m.group(1), m.group(2), m.group(3)) if m else None
    if not parts:
        m = re.search(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?!\d)", t)
        parts = (m.group(3), m.group(2), m.group(1)) if m else None
    if not parts:
        return ""
    y = int(parts[0])
    try:
        return dt.date(y + 2000 if y < 100 else y, int(parts[1]), int(parts[2])).isoformat()
    except ValueError:
        return ""


def date_at_top(text):
    """A date that stands on a line of its own among the first lines of a document, as at the head of a letter."""
    for line in [x for x in map(clean, (text or "").splitlines()) if x][:8]:
        day = iso_date(line)
        if day and len(re.sub(r"תאריך|date|[\s:.,/\-]", "", line, flags=re.I)) <= 14:
            return day
    return ""


def _slipped(text):
    """The dates a year written with one digit missing may stand for: '17.09.206' -> 2026-09-17 among others."""
    m = re.search(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{3})(?!\d)", clean(text))
    if not m:
        return set()
    y = m.group(3)
    years = {y[:i] + n + y[i:] for i in range(4) for n in "0123456789"}
    return {iso_date(f"{m.group(1)}.{m.group(2)}.{x}") for x in years if "2000" <= x < "2100"} - {""}


def mend_dates(changes, raw_dates, today=None):
    """A row of the table of changes whose year lost a digit gets the one date that fits between the rows around it."""
    for c, text in zip(changes, raw_dates):
        if c["date"] or not c["no"].isdigit():
            continue
        rows = [(int(x["no"]), x["date"]) for x in changes if x["no"].isdigit() and x["date"]]
        after = max((d for n, d in rows if n < int(c["no"])), default="")
        before = min((d for n, d in rows if n > int(c["no"])), default=today or dt.date.today().isoformat())
        fit = [d for d in _slipped(text) if after and after <= d <= before]
        if len(fit) == 1:
            c["date"] = fit[0]


def file_date(name):
    """The date a file's name carries. Only a hint: names are often not updated."""
    m = re.search(r"(?<!\d)(\d{1,2})[._](\d{1,2})[._](\d{4}|\d{2})(?!\d)", clean(name)) \
        or re.search(r"(?<![\d-])(\d{1,2})-(\d{1,2})-(20[23]\d|[23]\d)(?![\d-])", clean(name))  # with dashes a sheet number looks alike: only a year of now
    return iso_date(".".join(m.groups())) if m else ""


def name_of_file(name):
    """The name a file's own name suggests for a plan, without its ending and the number before it: a person decides on it."""
    t = clean(re.sub(r"\.\w{2,4}$", "", clean(name)))
    return re.sub(r"^(?:תו?כנית|גיליון)\s*(?:מס(?:פר|['׳.])*)?\s*[\d ,]+\s*[-–:]\s*", "", t) or t


def discipline_of(text, known=()):
    """The register's name of a trade for what a sheet says ('יועץ תנועה' -> 'תנועה'); '' when nothing fits."""
    t = re.sub(r"(קומ[הת]|קומות|תקרת|רצפת|מפלס)\s+ה?קרקע", " ", clean(text)).strip()  # the ground floor is no soil consultant
    if not t:
        return ""
    if t in known and t not in ("בים", "יועץ תנועה"):
        return t
    low = t.lower()
    for name, words in DISCIPLINE_WORDS:
        if any(re.search(rf"(?<![א-תa-z]){re.escape(w)}", low) for w in words):
            return name
    hit = next((k for k in sorted(known, key=len, reverse=True) if len(k) > 2 and k in t), "")
    if hit:
        return hit
    for word in re.findall(r"[א-ת]{6,}", t):  # a slip of the keyboard: 'אינסטצליה'
        near = difflib.get_close_matches(word, [k for k in known if len(k) >= 6], 1, 0.85)
        if near:
            return near[0]
    return ""


def drawing_kind(kind, title, sheet_no="", discipline="", level=None):
    """Which kind of drawing it is, by its name: a scheme or a principle detail belongs to no floor and is good for
    every building, and a detail issued to the
    site by itself has a name but no sheet number. The engineer's stairs sheet shows typical stairs, so it is a scheme too."""
    t = clean(title)
    if kind and re.search(r"רשימת\s+(?:ה?תוכניות|ה?תכניות|ה?גיליונות)|אינדקס|(?:drawings?|sheets?)[\s_-]+(?:index|list)", t.lower()):
        return INDEX
    if kind != "תוכנית":
        return kind
    if re.search(r"(?<![א-ת])ה?סכי?מ[הות]|עקרוני|schem", t.lower()):
        return SCHEME
    if re.search(r"(?:^|[-:]\s*)פרטי?(?![א-ת])", t):
        return kind if norm_sheet(sheet_no) else DETAIL
    return SCHEME if discipline == "קונסטרוקטור" and level is None and re.search(r"(?<![א-ת])ה?מדרגות", t) else kind


def says_principle(f):
    """Whether a scheme is a principle one by its own name, and so good for every building; the stairs sheet of an engineer is too."""
    return f["kind"] == SCHEME and (drawing_kind("תוכנית", f.get("title_written") or f["title"], f["sheet_no"], f["discipline"]) == SCHEME
                                    or drawing_kind("תוכנית", f["title"], f["sheet_no"], f["discipline"]) == SCHEME)


def folder_kind(name):
    """The kind of document a folder is kept for ('רשימות' -> 'רשימה'); '' when its name does not say."""
    word = (clean(name).split() or [""])[0]
    return {"רשימות": "רשימה", "נספחים": "נספח"}.get(word, "")


def stage_of(stages):
    """One stage out of what is marked: 'for execution' decides when it is among them."""
    known = [s for s in STAGES if s in [clean(x).replace("לאשור", "לאישור") for x in stages or []]]
    return EXECUTION if EXECUTION in known else known[-1] if known else "לא מוגדר"


def table_date(f):
    """The edition's date. The date in a title block often stays the first issue's; when the table of changes has a row for this
    very edition, its date stands for the sheet's own date or for one of another row. A planner who numbers no editions tells
    them apart by the dates of that table alone: the last of them."""
    if not f["edition"]:
        return max(c["date"] for c in [*f["changes"], {"date": f["edition_date"]}])
    own = [c["date"] for c in f["changes"] if f["edition"] and c["no"].upper() == f["edition"].upper() and c["date"]]
    rows = {c["date"] for c in f["changes"] if c["date"]}
    if own:
        return max(own) if f["edition_date"] in rows | {"", f["doc_date"]} else f["edition_date"]
    if f["edition_date"] in rows and any(f["edition"] and c["no"].upper() == f["edition"].upper() for c in f["changes"]):
        return ""  # its own row gives no date that can be read: another edition's date is not this one's
    return f["edition_date"]


def normalize(raw, known_disciplines=()):
    """What a reader returned, in the register's own terms. Unknown stays empty; nothing is guessed here."""
    raw = raw or {}
    stages = [clean(s).replace("לאשור", "לאישור") for s in raw.get("stages") or [] if clean(s)]
    levels = []
    for x in raw.get("levels") or []:
        rel = number(x.get("rel"))
        if rel is not None:
            levels.append({"name": clean(x.get("name")), "rel": rel, "abs": number(x.get("abs")) if clean(x.get("abs")) else None})
    f = {"kind": clean(raw.get("kind")) if clean(raw.get("kind")) in KINDS else "", "title": clean(raw.get("title")),
         "discipline": discipline_of(raw.get("discipline"), known_disciplines) or discipline_of(raw.get("office"), ()),
         "office": clean(raw.get("office")), "project": "" if norm_title(raw.get("project")) in ("שם פרויקט", "שם הפרויקט") else clean(raw.get("project")),
         "job_no": clean(raw.get("job_no")), "address": clean(raw.get("address")), "building": clean(raw.get("building")),
         "track": clean(raw.get("track")) if clean(raw.get("track")) in TRACKS else "",
         "stages": stages, "stage": stage_of(stages), "sheet_no": clean(raw.get("sheet_no")),
         "edition": clean(raw.get("edition")), "edition_date": iso_date(raw.get("edition_date")),
         "doc_date": iso_date(raw.get("doc_date")), "levels": levels, "floors": [clean(x) for x in raw.get("floors") or [] if clean(x)],
         "zero_abs": number(raw.get("zero_abs")) if clean(raw.get("zero_abs")) else None,
         "report_nos": sorted({clean(x) for x in raw.get("report_nos") or [] if clean(x)}),
         "changes": [{"no": clean(x.get("no")), "date": iso_date(x.get("date")), "text": clean(x.get("text"))} for x in raw.get("changes") or []],
         "items": [{k: clean(x.get(k)) for k in ("code", "description", "qty", "size_table", "size_sheet", "location", "marks")}
                   for x in raw.get("items") or [] if clean(x.get("code"))],
         "sheets": [{"no": clean(x.get("no")), "title": clean(x.get("title")), "edition": clean(x.get("edition")), "date": iso_date(x.get("date"))}
                    for x in raw.get("sheets") or [] if clean(x.get("no"))],
         "clauses": [{k: clean(x.get(k)) for k in ("no", "title", "text")} for x in raw.get("clauses") or []],
         "mismatches": [{"text": clean(x.get("text")), "order": bool(x.get("before_order"))} for x in raw.get("mismatches") or [] if clean(x.get("text"))],
         "note": clean(raw.get("note"))}
    mend_dates(f["changes"], [x.get("date") for x in raw.get("changes") or []])
    f["edition_date"] = table_date(f)
    if not f["edition_date"]:
        listed = any(f["edition"] and c["no"].upper() == f["edition"].upper() for c in f["changes"])
        dates = [c["date"] for c in f["changes"] if c["date"] and not listed]
        f["edition_date"] = max(dates) if dates else f["doc_date"]
    return f


def height_of(f, level):
    """The height above sea level a plan gives for its level: written beside it, or the plan's own ±0.00 plus the level.
    None when the plan does not say."""
    if level is None:
        return None
    written = next((x.get("abs") for x in f.get("levels") or [] if x.get("abs") is not None and abs(x["rel"] - level) < 0.005), None)
    if written is not None:
        return round(written, 2)
    return None if f.get("zero_abs") is None else round(f["zero_abs"] + level, 2)


# ---------- what does not agree inside one file ----------

def _dims(text):
    return [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text or "")]


def _same_size(a, b):
    """'190/190' and '190/190/110' agree: the shorter one leaves out the depth. So do '50/220*4' and '4*50/220'."""
    def parts(text):
        m = re.fullmatch(r"(\d)\s*[*xX×]\s*(\d+(?:\.\d+)?\s*[/xX*×]\s*\d+(?:\.\d+)?)", (text or "").strip())  # how many comes first
        return _dims(m.group(2)) + [float(m.group(1))] if m else _dims(text)
    a, b = parts(a), parts(b)
    n = min(len(a), len(b))
    return n == 0 or a[:n] == b[:n]


def _key(kind, *parts):
    return kind + ":" + hashlib.sha1("|".join(clean(p) for p in parts).encode()).hexdigest()[:12]


def _heb(iso):
    return ".".join((iso[8:10], iso[5:7], iso[2:4])) if iso else ""


def about_version(key, text=""):
    """Whether a remark is about the edition, its dates or the table of changes. Only these are shown on a plan (the user's
    rule): whoever needs the rest reads it in the file itself."""
    kind = key.split(":")[0]
    if kind == "read":  # the reader's own words
        return bool(re.search(r"מהדור|גרס|תארי|טבלת ה?(שינוי|עדכו|מהדור)", text)) and not re.search(r"לא (ברור|קרי|ניתן לקרוא)|מטושטש|חתוך", text)
    return kind in ("edition_row", "file_date", "index_no")


def opens_task(key, text="", order=False):
    """Whether a remark is worth a task: what is about the version, one sheet number on two plans, and what was found by
    comparing numbers before an order (a size, a quantity, a height). What the reader noticed in the drawing itself
    is a note on the plan, which the supervisor approves."""
    return about_version(key, text) or key.startswith("sheet:") or bool(order) and not key.startswith("read:")


def find_issues(f, filename=""):
    """[{key, text, order}] to clarify with whoever issued the file. The key stays the same from one reading, and one
    edition, to the next, so a question is asked once. order = to be clarified before anything is ordered."""
    out = []

    def add(kind, text, *parts, order=False):
        out.append({"key": _key(kind, *parts), "text": text, "order": order})

    if f["kind"] in ("תוכנית", SCHEME) and not f["sheet_no"]:
        add("no_sheet", "חסר מספר גיליון בתוכנית")
    marked = [s for s in f["stages"] if s in STAGES]
    if len(set(marked)) > 1:
        add("stages", "מסומנים כמה שלבים יחד: " + ", ".join(dict.fromkeys(marked)), *sorted(set(marked)))
    nos = [int(c["no"]) for c in f["changes"] if c["no"].isdigit()]
    if f["edition"].isdigit() and nos and int(f["edition"]) > max(nos):
        add("edition_row", f"מהדורה {f['edition']} לא רשומה בטבלת השינויים", f["edition"])
    named = file_date(filename)
    inside = [d for d in [f["edition_date"], f["doc_date"]] + [c["date"] for c in f["changes"]] if d]
    if named and inside and min(abs((dt.date.fromisoformat(named) - dt.date.fromisoformat(d)).days) for d in inside) > FILE_DATE_GAP:
        add("file_date", f"התאריך בשם הקובץ ({_heb(named)}) שונה מהתאריך שבתוך הקובץ ({_heb(max(inside))})", named, max(inside))
    if len(f["report_nos"]) > 1:
        add("reports", "כמה מספרי דוח באותו קובץ: " + ", ".join(f["report_nos"]), *f["report_nos"])
    for i in f["items"]:
        if i["size_table"] and i["size_sheet"] and not _same_size(i["size_table"], i["size_sheet"]):
            add("size", f"פריט {i['code']}: בטבלה {i['size_table']}, בגיליון הפריט {i['size_sheet']}", i["code"], i["size_table"], i["size_sheet"], order=True)
        if i["qty"].isdigit() and i["marks"].isdigit() and int(i["qty"]) != int(i["marks"]):
            add("qty", f"פריט {i['code']}: כמות {i['qty']} בטבלה, " + {"0": "אין סימון", "1": "סימון אחד"}.get(i["marks"], f"{i['marks']} סימונים") + " בתוכנית", i["code"], i["qty"], i["marks"], order=True)
    seen_codes = {i["code"] for i in f["items"] if any(x["text"].startswith(f"פריט {i['code']}:") for x in out)}
    for m in f["mismatches"]:
        if not any(c in m["text"] for c in seen_codes):  # the reader's own words for something the tables already gave
            add("read", m["text"], norm_title(m["text"]), order=m["order"])
    return out


# ---------- which plan the file is an edition of ----------

LIST_TRADES = (("אלומיניום", "אלומיניום|alum"), ("נגרות", "נגרות|wood|lst_nag"), ("מסגרות", "מסגרות|lst_mas|steel"), ("זכוכית", "זכוכית|זגגות|glass"), ("תגמירים", "תגמיר|גמרים"))


_ANY_PROJECT = {"בניין", "בנין", "בנייה", "בניה", "מגורים", "פרויקט", "מתחם", "בית", "רחוב", "שימור", "חדש", "ישן", "תל", "אביב", "יפו", "דירות", "קומות"}


def _name_words(text):
    """'התבור44-46' -> {'תבור', '44', '46'}"""
    t = re.sub(r"(?<=[א-תa-z])(?=\d)|(?<=\d)(?=[א-תa-z])", " ", norm_title(text))
    return {w[1:] if len(w) > 3 and w[0] == "ה" else w for w in t.split() if len(w) > 1 or w.isdigit()}


def names_place(text, names):
    """Whether a text names one of these places: all the words of a name with its number, the town after a comma left out.
    Words that any project has ('בניין מגורים') name nothing."""
    words = _name_words(text)
    return any(n <= words and any(not w.isdigit() and w not in _ANY_PROJECT for w in n) for x in names for n in (_name_words(x), _name_words(clean(x).split(",")[0])))


def has_job(f, jobs):
    """Whether the document carries one of these job numbers, as such or at the head of its sheet number."""
    mine = {norm_sheet(x) for x in (f.get("job_no"), *f.get("report_nos", ())) if x}
    return any(j and (j in mine or re.match(re.escape(j) + r"(?!\d)", norm_sheet(f.get("sheet_no")))) for j in map(norm_sheet, jobs))


def same_sheet(a, b):
    """Whether two writings of a sheet number are one: 'SCH-S_44' and 'SCH-S-Bld44', or 'GF-PL-FL' and a file's name
    '1604_44-GF-PL-FL', which only adds the job or the building before it."""
    a, b = sorted((re.sub(r"BLD(?=[\W_]*\d)|[\W_]", "", clean(x).upper()) for x in (a, b)), key=len)
    if not a or a == b:
        return bool(a)
    return len(a) >= 5 and bool(re.search(r"[A-Zא-ת]", a)) and b.endswith(a) and bool(re.fullmatch(r"[A-Z]{0,2}\d+", b[:-len(a)]))


def index_job(sheets):
    """The job's number that opens every number of an index ('5521-1', '5521-2'); '' when none does."""
    heads = {m[1] if m else "" for m in (re.match(r"(\d{3,})[-_/\s]+(?=\w)", x["no"]) for x in sheets)}
    return heads.pop() if len(sheets) > 1 and len(heads) == 1 else ""


def index_keys(sheets):
    """The number of each row of an index as the sheets themselves write it: without the job's number when it opens them all."""
    job = index_job(sheets)
    return [re.sub(rf"^{job}[-_/\s]+", "", x["no"]) if job else x["no"] for x in sheets]


def other_names(titles, key, known):
    """What an index calls a building besides its name: the word that stands before its number ('הנובר 44'), when it is
    written in other rows too."""
    out = set()
    for t in map(norm_title, titles):
        for w in re.findall(rf"(?<![א-ת])([א-ת]{{3,}})\s+{re.escape(key)}(?!\d)", t) if key else ():
            if not _name_words(w) & (_name_words(known) | _ANY_PROJECT | {"קומה", "קומת", "דירה", "מרתף"}) and sum(f" {w} " in f" {norm_title(x)} " for x in titles) > 1:
                out.add(w)
    return out


def check_index(rows, held):
    """Each drawing of an index against the files held: state 'missing', 'old' (the index knows a later edition), 'newer'
    (the file is later than the index) or 'ok'. rows: {no, title, edition, date, building_id}; held: {sheet_no, name,
    building_id, edition, edition_date}. Returns (rows with state and 'file', the held files the index does not list)."""
    out, used = [], set()

    def number(h):  # a sheet with no number on it is known by the one in its file's name: "תוכנית מס' 27 - תאורת חוץ"
        no = re.match(r"\W*(?:תוכנית|תכנית|גיליון|גליון)\s+(?:מס['׳]?|מספר)\s*(\d+)(?!\s*,?\s*\d)", h["name"])
        return h["sheet_no"] or (no[1] if no else h["name"])
    for r in rows:
        mine = [h for h in held if same_sheet(r.get("key") or r["no"], number(h))
                and (not r.get("building_id") or not h.get("building_id") or r["building_id"] == h["building_id"])]
        best = None
        for h in mine:
            used.add(id(h))
            if best is None or edition_order(h, best) == 1:
                best = h
        order = edition_order({"edition": r["edition"], "edition_date": r["date"]}, best) if best else None
        out.append({**r, "file": best, "state": "missing" if best is None else {1: "old", -1: "newer"}.get(order, "ok")})
    return out, [h for h in held if id(h) not in used]


def list_trade(title):
    """What a list is of, by its title: one architect issues the lists of several trades."""
    return next((name for name, words in LIST_TRADES if re.search(words, clean(title).lower())), "")


def _codes(f):
    """The items of a list as (number, letters), however a code is written: 'נ-01B', '01B' and 'B01-נ' are one item."""
    out = set()
    for code in {i["code"] for i in f.get("items") or []}:
        number = re.search(r"\d+", code)
        if number:
            out.add((int(number.group()), frozenset(re.findall(r"[a-zא-ת]", code.lower()))))
    return out


def same_items(a, b):
    """Whether two lists are editions of one list, by the numbers of their items: an architect may keep two lists of one trade
    for one building (new doors, and the old ones that are restored). None when the items do not tell."""
    a, b = sorted((_codes(a), _codes(b)), key=len)
    if len(a) < 3:
        return None
    share = sum(any(n == m and (x <= y or y <= x) for m, y in b) for n, x in a) / len(a)
    return True if share >= 0.5 else False if share <= 0.2 else None


def restored(f):
    """Whether a list is of the old items that are made again as they were."""
    return len(f["items"]) >= 3 and sum(bool(re.search(r"משוחזר|שחזור", i["description"])) for i in f["items"]) * 2 >= len(f["items"])


def one_item(f, filename=""):
    """Whether what looks like a list is the page of one item, issued by itself: a detail, and no edition of the list it is from."""
    return f["kind"] == "רשימה" and bool(norm_sheet(f["sheet_no"])) and (len(f["items"]) == 1 or not f["items"] and bool(re.search(r"(?<![א-ת])פרט(?![א-ת])", clean(filename))))


def one_plan(a, b):
    """Whether two readings that carry one sheet number are of one plan though its name is written another way ('the ceiling
    of the ground floor' and 'ceiling +3.81'). The numbers in the names count: sheets of two flats may share a number."""
    gist = lambda x: " ".join(w for w in norm_title(x["title"]).split() if w != "תכנית")
    digits = lambda x: set(re.findall(r"\d+", norm_title(x["title"])))
    m, n = a.get("level"), b.get("level")
    if not norm_sheet(a.get("sheet_no")) or norm_sheet(a["sheet_no"]) != norm_sheet(b.get("sheet_no")) or digits(a) != digits(b):
        return False
    if m is not None and n is not None and abs(m - n) >= 0.02 or a.get("floors") and b.get("floors") and not set(a["floors"]) & set(b["floors"]):
        return False
    return difflib.SequenceMatcher(None, gist(a), gist(b)).ratio() >= 0.6


def one_history(a, b):
    """Whether two editions of one sheet number are of one plan though its name was changed ('the ceilings of the ground floor
    and floor 1' became 'ceiling +3.81'): the table of changes of the later one lists the earlier one, with its date. A number
    alone does not tell, some offices put one on two sheets, so what the names say must not differ."""
    if not norm_sheet(a.get("sheet_no")) or norm_sheet(a["sheet_no"]) != norm_sheet(b.get("sheet_no")):
        return False
    m, n = a.get("edition") or "", b.get("edition") or ""
    if not (m.isdigit() and n.isdigit()) or int(m) == int(n):
        return False
    old, new = (a, b) if int(m) < int(n) else (b, a)
    row = next((c for c in new.get("changes") or [] if c["no"].isdigit() and int(c["no"]) == int(old["edition"])), None)
    days = {c["date"] for c in old.get("changes") or [] if c["no"].isdigit() and int(c["no"]) == int(old["edition"]) and c["date"]} or {old.get("edition_date") or ""}
    if not row or not row["date"] or row["date"] not in days:
        return False
    names = [norm_title(x["title"]).split("תכנית")[-1].split() for x in (a, b)]  # what stands before the word is the address
    if not all(names) or names[0][0][:3] != names[1][0][:3] or ("דירה" in names[0]) != ("דירה" in names[1]):
        return False
    said = lambda pattern: [set(re.findall(pattern, x)) for x in (clean(a["title"]), clean(b["title"]))]
    levels, digits = said(r"\d+\.\d+"), [{w for w in x if w.isdigit()} for x in names]
    floors = [set(x.get("floors") or ()) for x in (a, b)]
    return not any(x and y and not x & y for x, y in (levels, digits, floors))


def renumbered(a, b):
    """Whether two sheets of one name are editions of one plan though their running numbers differ: an office that split the
    sheet of the lobbies in two calls the new one 1, and what was 1 is 2 from then on. The floors tell which is which."""
    running = lambda x: re.fullmatch(r"\d{1,2}", norm_sheet(x.get("sheet_no")))
    m, n = a.get("edition") or "", b.get("edition") or ""
    return bool(running(a) and running(b) and m.isdigit() and n.isdigit() and m != n and norm_title(a["title"]) == norm_title(b["title"])
                and set(a.get("floors") or ()) & set(b.get("floors") or ()))


def for_work(f):
    """Whether an edition was issued for execution: by the mark on the sheet, or by its own row in the table of changes. An
    office may forget to move the mark."""
    return f["stage"] == EXECUTION or any(f["edition"] and c["no"].upper() == f["edition"].upper() and EXECUTION in c["text"] for c in f["changes"])


def match_doc(f, docs):
    """(verdict, ids, why): 'same' = an edition of that plan, 'new' = a plan not seen yet, 'doubt' = a person decides.
    f and docs carry kind, discipline, building_id, track, title, sheet_no, level, floors (a set of floor keys). f may carry
    'listed', the numbers in the planner's index: two numbers of it are two plans, whatever their names."""
    def side(a, b, k):
        return not a.get(k) or not b.get(k) or a[k] == b[k]

    def family(x):  # an edition read before as a plan may be read now as a scheme or a detail
        return "תוכנית" if x["kind"] in DRAWINGS else x["kind"]

    near = [d for d in docs if family(d) == family(f) and d["discipline"] == f["discipline"]
            and side(d, f, "building_id") and side(d, f, "track")]
    title = norm_title(f["title"])
    same, doubt, why, moved = [], [], "", []
    for d in near:
        dt_, ratio = norm_title(d["title"]), 0
        ratio = difflib.SequenceMatcher(None, title, dt_).ratio()
        if f["kind"] in DRAWINGS:
            sheet = norm_sheet(f["sheet_no"]) and norm_sheet(f["sheet_no"]) == norm_sheet(d["sheet_no"])
            a, b = f.get("level"), d.get("level")
            if (a is None or b is None) and f.get("floors") and d.get("floors") and not set(f["floors"]) & set(d["floors"]):
                continue  # one name, and even one number, on the sheets of two floors
            if not sheet and {norm_sheet(f["sheet_no"]), norm_sheet(d["sheet_no"])} <= (f.get("listed") or set()):
                continue
            level = (a is None and b is None) or (a is not None and b is not None and abs(a - b) < 0.02)
            if sheet and (level and ratio >= 0.6 or title and title == dt_ and (a is None or b is None) or one_plan(f, d) or one_history(f, d)):  # one reading may have missed the level
                same.append(d["id"])
            elif sheet:
                doubt.append(d["id"])
                why = f"מספר הגיליון {f['sheet_no']} כבר שייך לתוכנית \"{d['title']}\""
            elif title and title == dt_ and level:
                if f["sheet_no"] and d["sheet_no"] and f["kind"] == SCHEME:
                    continue  # two schemes of one name, each with its own number
                if f["sheet_no"] and d["sheet_no"] and f.get("edition") and f["edition"] == d.get("edition"):
                    continue  # one set of sheets under one name (stairs ST01, ST02, ST03), issued together
                if renumbered(f, d):
                    moved.append(d["id"])
                    continue
                if f["sheet_no"] and d["sheet_no"]:
                    doubt.append(d["id"])
                    why = f"יש תוכנית באותו שם ומפלס עם מספר גיליון אחר ({d['sheet_no']})"
                else:
                    same.append(d["id"])
        elif f["kind"] == "רשימה":
            if list_trade(f["title"]) and list_trade(d["title"]) and list_trade(f["title"]) != list_trade(d["title"]):
                continue
            items = same_items(f, d)
            if items is False:
                continue  # another list of the same trade
            if items and list_trade(f["title"]) == list_trade(d["title"]):
                same.append(d["id"])
                continue
            a, b = set(f.get("floors") or ()), set(d.get("floors") or ())
            if a and a == b or (not a and not b and title == dt_):
                same.append(d["id"])
            elif a & b or not a or not b:
                doubt.append(d["id"])
                why = f"הקומות שונות מאלה של \"{d['title']}\""
        elif f["kind"] == INDEX or title and ratio >= 0.8:  # a planner's index is one document, whatever date its name carries
            same.append(d["id"])
    same = same or ([] if doubt else moved)
    if len(same) == 1:
        return "same", same, ""
    if same or doubt:
        return "doubt", list(dict.fromkeys(same + doubt + moved)), why or "מתאימה ליותר מתוכנית אחת"
    return "new", [], ""


def edition_order(new, old):
    """1 = new is later than old, -1 = earlier, 0 = the same edition, None = cannot tell. The edition number decides;
    without it on both, the date; and when neither tells them apart, the dates in the files' names."""
    order = _written_order(new, old)
    a, b = new.get("file_date") or "", old.get("file_date") or ""
    return (a > b) - (a < b) if not order and a and b and a != b else order


def is_earlier(new, old):
    """Whether an edition is earlier than another one: it never takes its place, however it came in (a rule of the user). Under
    one edition number the date tells: the same number issued again on an earlier day is earlier too."""
    a, b = new.get("edition_date") or "", old.get("edition_date") or ""
    if _written_order(new, old) == 0 and a and b and a != b:
        return a < b
    return edition_order(new, old) == -1


def _written_order(new, old):
    a, b = new.get("edition") or "", old.get("edition") or ""
    if a.isdigit() and b.isdigit():
        return (int(a) > int(b)) - (int(a) < int(b))
    m, n = (re.fullmatch(r"([A-Za-z]{1,3})[\s\-]*(\d+(?:\.\d+)*)", x) for x in (a, b))
    if m and n and m[1].upper() == n[1].upper():  # 'P1' and 'P3', 'E2.3' and 'E4.1'
        a, b = ([int(i) for i in x[2].split(".")] for x in (m, n))
        return (a > b) - (a < b)
    if len(a) == 1 and len(b) == 1 and a.isalpha() and b.isalpha():
        return (a.upper() > b.upper()) - (a.upper() < b.upper())
    a, b = new.get("edition_date") or "", old.get("edition_date") or ""
    if a and b:
        return (a > b) - (a < b)
    return None


# ---------- what changed between two editions ----------

ITEM_FIELDS = (("qty", "כמות"), ("size_table", "מידה בטבלה"), ("size_sheet", "מידה בגיליון"), ("description", "תיאור"), ("location", "מיקום"))


def compare(new, old):
    """{'changes': rows of the changes table that are new, 'fields', 'added', 'removed', 'changed', 'clauses'}"""
    known = {(c["no"], c["date"], c["text"]) for c in old.get("changes") or []}
    out = {"changes": [c for c in new.get("changes") or [] if (c["no"], c["date"], c["text"]) not in known],
           "fields": [], "added": [], "removed": [], "changed": [], "clauses": []}
    for k, name in (("title", "שם"), ("sheet_no", "מספר גיליון"), ("stage", "שלב"), ("zero_abs", "גובה ±0.00")):
        if (new.get(k) or "") != (old.get(k) or ""):
            out["fields"].append({"name": name, "old": old.get(k) or "", "new": new.get(k) or ""})
    a = {i["code"]: i for i in old.get("items") or []}
    b = {i["code"]: i for i in new.get("items") or []}
    if a and b:
        out["added"] = [b[c] for c in b if c not in a]
        out["removed"] = [a[c] for c in a if c not in b]
        for c in b:
            if c in a:
                diff = [{"name": n, "old": a[c].get(k) or "", "new": b[c].get(k) or ""} for k, n in ITEM_FIELDS
                        if (a[c].get(k) or "") != (b[c].get(k) or "")]
                if diff:
                    out["changed"].append({"code": c, "diff": diff})

    def by_clause(x):
        return {(c["no"] or norm_title(c["title"])): c for c in x.get("clauses") or [] if c["no"] or c["title"]}
    a, b = by_clause(old), by_clause(new)
    if a and b:
        for k, c in b.items():
            if k not in a:
                out["clauses"].append({"what": "נוסף", "no": c["no"], "title": c["title"], "old": "", "new": c["text"]})
            elif c["text"] != a[k]["text"]:
                out["clauses"].append({"what": "השתנה", "no": c["no"], "title": c["title"], "old": a[k]["text"], "new": c["text"]})
        out["clauses"] += [{"what": "ירד", "no": c["no"], "title": c["title"], "old": c["text"], "new": ""} for k, c in a.items() if k not in b]
    out["any"] = any(out.values())
    return out


# ---------- floors of a building from its levels ----------

def floor_rows(levels, named):
    """The floors of one building, top down, from the levels its plans write.
    levels: [float]; named: [{'rel', 'key', 'label'}] (named on a plan of that level, or corrected by the supervisor).
    Each row: {'rel', 'key', 'label', 'all'}. A floor no plan names keeps an empty key: it is never counted by order."""
    rows = []
    for rel in sorted(list(levels) + [n["rel"] for n in named if n.get("rel") is not None]):
        if rows and rel - rows[-1]["all"][0] <= SAME_FLOOR:
            rows[-1]["all"].append(rel)
        else:
            rows.append({"all": [rel], "key": "", "label": ""})
    for r in rows:
        r["rel"] = max(set(r["all"]), key=r["all"].count)
        n = next((n for n in reversed(named)  # the last one wins: set by the supervisor over written on a plan
                  if n.get("rel") is not None and any(abs(n["rel"] - x) < 0.02 for x in r["all"])), None)
        if n:
            r.update(key=n.get("key") or "", label=n.get("label") or "", rel=n["rel"])
    return rows[::-1]

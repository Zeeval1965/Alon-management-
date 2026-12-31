"""Read a contractor's partial invoice (דוח חשבון חלקי, as made by Ramdor and similar) from its PDF.

Each line item carries a code like 02.01.01.006, a description, the contract amount and the cumulative percent paid
up to this invoice. The chapter of an item (e.g. 'עבודות בטון התבור 44') is the subtotal line printed after it.
pdfplumber returns Hebrew in visual order, so each piece of text is turned back with protocol_parser's helper."""
import io
import re

import pdfplumber

from protocol_parser import _fix_line

CODE = re.compile(r"(?:(?:^|(?<=\s))([֐-׿])\s+)?(\d{2}(?:\.\d{1,3}){2,4})\s*$")  # 02.01.01.006, 01.02.1.010; extra works have a lone letter before it: 'ק 01.18.1.010'
NUM = re.compile(r"-?\d[\d,]*\.\d\d")
HEB = re.compile(r"[֐-׿]")
LEADING_NUM = re.compile(r"^\s*[-+=]?\s*-?\d[\d,]*\.\d\d")
ANY_CODE = re.compile(r"\d{2}(?:\.\d{1,3}){2,4}")
EXTRAS = ("חריג במחיר חוזה", "חריגים במחיר קבוע")
HEAD = re.compile(r"מספר\s*(\d+)\s*לתאריך\s*(\d{1,2})/(\d{4})")


def _nums(text):
    return [float(x.replace(",", "")) for x in NUM.findall(text)]


def _label(text):
    """The Hebrew part of a line, after the leading numbers, in logical order."""
    rest = NUM.sub(" ", text)
    rest = re.sub(r"^[\s+=\-]+", "", rest)
    return re.sub(r"\s+", " ", _fix_line(rest)).strip()


def read_invoice(data):
    """{"no", "month" ('YYYY-MM'), "items": [{"code", "chapter", "description", "pct", "prev", "amount", "cum"}],
    "totals": {"contract"|"pay"|"index": {"prev", "cum", "month"}}}. pct is the cumulative percent paid, prev the one of the
    invoice before, cum the cumulative amount; totals are the invoice's own summary (contract items, and the sum to
    pay before VAT), to check the items against. Raises ValueError when the file is not
    such an invoice."""
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        lines = []
        for page in pdf.pages:
            if hasattr(page, "dedupe_chars"):
                page = page.dedupe_chars()  # bold text is drawn twice ('ממעעללייוותת')
            lines += (page.extract_text() or "").splitlines()
    no = month = None
    for l in lines[:12]:
        m = HEAD.search(_fix_line(l))
        if m:
            no, month = int(m.group(1)), f"{m.group(3)}-{int(m.group(2)):02d}"
            break
    if no is None:
        raise ValueError("לא נמצאו מספר חשבון וחודש בראש הקובץ")
    totals = {}
    for l in lines[:40]:
        label = _label(l)
        n = _nums(l)
        # summary page: 'previous cumulative, current cumulative, this invoice' then the label
        keys = {"סעיפי חוזה": "contract", 'סכום לתשלום ללא מע"מ': "pay", "סכום לחישוב התייקרויות": "index_base",
                "סכום כולל התייקרויות": "index_with", **{e: e for e in EXTRAS}}
        if len(n) >= 3 and label in keys:
            key = keys[label]
            totals.setdefault(key, {"prev": n[0], "cum": n[1], "month": n[2]})
    # price-index linkage (הצמדות): the sum with it, less the sum it is computed on; retention and VAT come after
    base, linked = totals.pop("index_base", None), totals.pop("index_with", None)
    if base and linked:
        totals["index"] = {k: round(linked[k] - base[k], 2) for k in base}
    items, pending, seen = [], [], set()
    for l in lines:
        m = CODE.search(l)
        if m:
            n = _nums(l[:m.start()])
            if len(n) < 5 or not LEADING_NUM.match(l):
                continue  # a reference inside a description ('כנגד סעיף קטן 01.18.1.130')
            # extra works carry a letter after the code (ק, ח); the same code can repeat in one invoice
            code = m.group(2) + (m.group(1) or "")
            base, k = code, 2
            while code in seen:
                code, k = f"{base}#{k}", k + 1
            seen.add(code)
            # columns: this invoice, cumulative, % now, % before, contract total, % in contract (some rows lack % before)
            pct, prev, amount = (n[2], n[3], n[4]) if len(n) >= 6 else (n[2], None, n[3])
            pending.append({"code": code, "description": _label(l[:m.start()]), "pct": pct, "prev": prev,
                            "amount": amount, "cum": n[1]})
        elif pending and HEB.search(l) and len(_nums(l)) >= 2 and LEADING_NUM.match(l) \
                and not ANY_CODE.search(l):
            for p in pending:
                p["chapter"] = _label(l)
            items += pending
            pending = []
    for p in pending:
        p["chapter"] = ""
    items += pending
    if not items:
        raise ValueError("לא נמצאו סעיפים בחשבון")
    return {"no": no, "month": month, "items": items, "totals": totals}


def read_schedule_xml(data, file_name=""):
    """Activities from an MS Project schedule saved as XML (File > Save as > XML):
    {"building", "acts": [{"name", "start", "finish", "level", "critical"}]}. building is the number in the project's name
    ('התבור 44' -> '44'), else in the file name. Raises ValueError when the file is not such a schedule."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise ValueError("קובץ XML לא תקין")
    ns = {"p": root.tag[1:root.tag.index("}")]} if root.tag.startswith("{") else {"p": ""}
    q = (lambda tag: f"p:{tag}") if ns["p"] else (lambda tag: tag)
    tasks = root.findall(f"{q('Tasks')}/{q('Task')}", ns if ns["p"] else None)
    if not tasks:
        raise ValueError("לא נמצאו פעילויות בקובץ. יש לשמור מ-Project בתור XML")
    text = lambda t, tag: (t.findtext(q(tag), default="", namespaces=ns if ns["p"] else None) or "").strip()
    acts, title = [], text(root, "Title") or text(root, "Name")
    for t in tasks:
        level = int(text(t, "OutlineLevel") or 0)
        name = text(t, "Name")
        if level == 0:
            title = name or title
            continue
        if name and text(t, "Start"):
            acts.append({"name": name, "start": text(t, "Start")[:10], "finish": text(t, "Finish")[:10],
                         "level": level, "critical": text(t, "Critical") == "1" and text(t, "Summary") != "1"})
    m = re.search(r"(?<!\d)(\d{2,3})(?!\d)", title or "") or re.search(r"(?<!\d)(\d{2,3})(?!\d)", file_name or "")
    return {"building": m.group(1) if m else "", "acts": acts}

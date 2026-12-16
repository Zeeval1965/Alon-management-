"""Read a contractor's partial invoice (דוח חשבון חלקי, as made by Ramdor and similar) from its PDF.

Each line item carries a code like 02.01.01.006, a description, the contract amount and the cumulative percent paid
up to this invoice. The chapter of an item (e.g. 'עבודות בטון התבור 44') is the subtotal line printed after it.
pdfplumber returns Hebrew in visual order, so each piece of text is turned back with protocol_parser's helper."""
import io
import re

import pdfplumber

from protocol_parser import _fix_line

CODE = re.compile(r"(\d{2}\.\d{2}\.\d{2}\.\d{3})\s*$")
NUM = re.compile(r"-?\d[\d,]*\.\d\d")
HEB = re.compile(r"[֐-׿]")
HEAD = re.compile(r"מספר\s*(\d+)\s*לתאריך\s*(\d{1,2})/(\d{4})")


def _nums(text):
    return [float(x.replace(",", "")) for x in NUM.findall(text)]


def _label(text):
    """The Hebrew part of a line, after the leading numbers, in logical order."""
    rest = NUM.sub(" ", text)
    rest = re.sub(r"^[\s+=\-]+", "", rest)
    return re.sub(r"\s+", " ", _fix_line(rest)).strip()


def read_invoice(data):
    """{"no", "month" ('YYYY-MM'), "items": [{"code", "chapter", "description", "pct", "prev", "amount"}]}.
    pct is the cumulative percent paid, prev the one of the invoice before. Raises ValueError when the file is not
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
    items, pending = [], []
    for l in lines:
        m = CODE.search(l)
        if m:
            n = _nums(l[:m.start()])
            if len(n) < 5:
                continue
            # columns: this invoice, cumulative, % now, % before, contract total, % in contract (some rows lack % before)
            pct, prev, amount = (n[2], n[3], n[4]) if len(n) >= 6 else (n[2], None, n[3])
            pending.append({"code": m.group(1), "description": _label(l[:m.start()]), "pct": pct, "prev": prev,
                            "amount": amount})
        elif pending and HEB.search(l) and len(_nums(l)) >= 2:
            for p in pending:
                p["chapter"] = _label(l)
            items += pending
            pending = []
    for p in pending:
        p["chapter"] = ""
    items += pending
    if not items:
        raise ValueError("לא נמצאו סעיפים בחשבון")
    return {"no": no, "month": month, "items": items}

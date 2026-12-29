"""Reading a plan, a trade list, an annex or a special specification: every office draws its sheet differently, so the
fields are searched for by meaning anywhere in the document, never at a fixed place.

A big sheet (A2 and up) is mostly drawing, and its title block is often drawn lines with no text at all: it is sent to
Claude as one small picture of the whole sheet and sharp pictures of its edges, where title blocks are. Smaller pages
go as they are. Without an API key, only what the file's own text says plainly is taken, and a person completes it.
Each file is read once: the result is kept by the file's content."""
import base64
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import zipfile
from xml.etree import ElementTree

import plan_rules as R

MODEL = os.environ.get("PLAN_READER_MODEL", "claude-opus-5-6")
CACHE_DIR = None  # set by the app (a folder on the persistent disk)
VERSION = "1"     # goes up when the prompt or the fields change, so files are read again when asked
BIG_SHEET = 1300  # points on the long side: A2 and up
MAX_PAGES = 60    # of ordinary pages; beyond it the reading says so
MAX_PDF = 8 * 1024 * 1024  # sent as it is up to here: the request holds it several times over in memory
BIG_PICTURE = 1024 * 1024  # a drawing is a small PNG; what comes out bigger is a scan, and goes as JPEG
CHILD_MB = 450    # memory a reading process may take, less when the server has less to give
SPARE_MB = 60     # always left for the site itself
WHOLE_PDF = 20 * 1024 * 1024  # a file too heavy to draw here goes as it is up to this size (a request takes 32MB, and it grows by a third)
LEAST_MB = 170    # with less than this no reading starts
BLOCK_MB = 110    # enough for taking the written text out of a file
WRITTEN = 60000   # letters of a heavy sheet's own text that go with its pictures
CHILD_CPU = 180   # seconds of work, waiting for the answer not counted
CHILD_SECONDS = 900
READABLE = (".pdf", ".dxf", ".xlsx", ".docx")
_pdf_lock = threading.Lock()  # the PDF library is not safe for two threads at once

_TEXT = {"type": "string"}


def _obj(**props):
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def _list(item):
    return {"type": "array", "items": item}


SCHEMA = _obj(
    kind={"type": "string", "enum": ["", *R.KINDS]}, title=_TEXT, discipline=_TEXT, office=_TEXT, project=_TEXT, job_no=_TEXT, address=_TEXT, building=_TEXT,
    track={"type": "string", "enum": ["", *R.TRACKS]}, stages=_list(_TEXT), sheet_no=_TEXT, edition=_TEXT, edition_date=_TEXT,
    doc_date=_TEXT, levels=_list(_obj(name=_TEXT, rel=_TEXT, abs=_TEXT)), floors=_list(_TEXT), zero_abs=_TEXT, report_nos=_list(_TEXT),
    changes=_list(_obj(no=_TEXT, date=_TEXT, text=_TEXT)),
    items=_list(_obj(code=_TEXT, description=_TEXT, qty=_TEXT, size_table=_TEXT, size_sheet=_TEXT, location=_TEXT, marks=_TEXT)),
    sheets=_list(_obj(no=_TEXT, title=_TEXT, edition=_TEXT, date=_TEXT)),
    clauses=_list(_obj(no=_TEXT, title=_TEXT, text=_TEXT)),
    mismatches=_list(_obj(text=_TEXT, before_order={"type": "boolean"})), note=_TEXT)

PROMPT = """This file is one document of a construction project in Israel (Hebrew, right to left): a drawing, a trade list
(doors, aluminium, metalwork), an annex (green building, thermal) or a special specification. Offices lay out their
sheets differently, so look for each field by its meaning anywhere in the document. Copy what is written. A field you
do not find, or cannot read with confidence, stays "" (or an empty list): a person completes it. Never infer a value.

- kind: תוכנית for a drawing, סכמה עקרונית for a drawing of a whole system or of typical work that is of no one floor (a
  riser diagram, a principle scheme, typical stairs), פרט מיוחד לאתר for one detail issued by itself, usually a small page
  with a title and a scale and no title block (a sheet of details with a sheet number is תוכנית),
  רשימה for a list of items with sizes and quantities, נספח for an annex, מפרט מיוחד for a specification, a consultant's
  report or a details booklet, אינדקס תוכניות for a planner's list of the drawings they issued.
- title: the drawing's or document's own name. office: who issued it. discipline: the trade of the issuer, in Hebrew.
- project: the project's name, and job_no: the issuer's own number for the whole job (מס' עבודה, מס' פרויקט), not the sheet's
  number. address: the site's street and number, never the office's own address. Words a template left unfilled (שם פרויקט,
  שם מזמין) are no name. building: the building's name or address, only when the document names one.
- track: היתר when it is a permit drawing, ביצוע when it is a construction drawing, else "".
- stages: every stage actually marked (filled circle, X, stamp), out of: לעיון, להתייחסות יועצים, לאישור, למכרז, לביצוע.
  In a distribution table take only the marks of the last row; the marked stage beside the title decides first.
- sheet_no: the sheet number exactly as written. edition: the current edition or revision (number or letter).
- edition_date: the date of the current edition. doc_date: the date the file was issued or plotted, else the sheet's date.
- levels: the level or levels the drawing is OF (from its title), with the floor's name when written, e.g. rel "+4.50".
  abs is that level's height above sea level, only when it is written as such. Not every level mark inside the drawing. For a section or an elevation: the floor levels marked on its level scale.
- floors: names of the floors the document covers (מרתף -1, קומת קרקע, קומה 3, גג), as written.
- zero_abs: the height above sea level of ±0.00 (it differs from building to building), only when this document writes it,
  often as one of the notes, e.g. for "±0.00=+52.35" return "52.35". When it writes different values, return "" and
  say so in mismatches.
- report_nos: every report or job number that identifies the document itself, if there are several.
- changes: every row of the changes (revisions) table.
- items: for a list only. One entry per item: size_table is the size in the summary table, size_sheet the size on the
  item's own sheet, marks how many times the item is marked on the key plan (a number, "" when there is no key plan).
- sheets: for an אינדקס תוכניות only. One entry per drawing listed: no is its number exactly as written, title its whole name
  in one line with the building and the floor, edition and date as listed for it. Its edition_date is the date the whole
  index is updated to.
- clauses: for a specification or annex only. One entry per numbered clause, with its requirement in short.
- mismatches: places where the document contradicts itself, one short Hebrew sentence each with both values.
  before_order is true when it would change what is ordered or built (a size, a quantity, a material). Do not list
  something that is only missing, and do not list what the fields above already show.
- note: one short Hebrew sentence when part of the document could not be read, else ""."""


LEGEND = "legend"  # asked of read() in place of a file's ending: only the key of an index is read
LEGEND_SCHEMA = _obj(groups=_list(_obj(title=_TEXT, rows=_list(_obj(code=_TEXT, words=_TEXT)))))
LEGEND_PROMPT = """This file is an Israeli planner's index of the drawings they issued (Hebrew, right to left). Somewhere in it, often after
the table, there may be a key that explains the letters used in the drawings' numbers (for example BM - מרתף, S - ביוב).
Copy that key as it is written: one group for each heading of the key (title without its number), and in it one row for
each abbreviation: code is the letters, words is their meaning in Hebrew. Do not list the drawings themselves, and do
not explain letters that the document does not explain. When there is no such key, return no groups."""


class ReaderUnavailable(Exception):
    """The file could not be read now (no key, no connection, or the answer was unusable)."""


class ServiceClosed(ReaderUnavailable):
    """The reading service takes no file at all until a person puts it right. why: 'credit' (the balance of the account
    is used up, or its spending limit reached) or 'key' (the key or the model is refused)."""
    def __init__(self, why, text=""):
        super().__init__(text or why)
        self.why = why


class NoSecondTry(ReaderUnavailable):
    """The reading was done and paid for and gave nothing to use: another one would most likely end the same."""


class ServerBusy(ReaderUnavailable):
    """The server has no memory to spare now."""


class TooHeavy(Exception):
    """Reading the file takes more memory or work than the server can give. Trying again would end the same."""


def available():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


# ---------- the document as Claude gets it ----------

def _picture(image):
    buf = io.BytesIO()
    gray, kind = image.convert("L"), "image/png"
    gray.save(buf, "PNG")
    if buf.tell() > BIG_PICTURE:
        buf, kind = io.BytesIO(), "image/jpeg"
        gray.save(buf, "JPEG", quality=80)
    return {"type": "image", "source": {"type": "base64", "media_type": kind,
                                        "data": base64.standard_b64encode(buf.getvalue()).decode("ascii")}}


SHEET_PICTURES = 7


def sheet_pictures(page):
    """A big sheet as pictures: the whole of it, then its right edge in three parts, its left edge in two and the middle
    of its bottom edge. Gives (what it shows, picture), drawn one at a time."""
    whole, drawn = _whole_sheet(page)
    yield "the whole sheet", whole
    del whole
    for name, *box in _sheet_parts(*page.get_size(), drawn):
        yield name, _draw_part(page, *box)


def _whole_sheet(page):
    """(the whole sheet as a picture, the edges of what is drawn on it)"""
    w, h = page.get_size()
    zoom = 1800 / max(w, h)
    whole = page.render(scale=zoom).to_pil()
    drawn = whole.convert("L").point(lambda v: 255 if v < 200 else 0).getbbox()
    return whole, [v / zoom for v in drawn] if drawn else [0, 0, w, h]


def _sheet_parts(w, h, drawn):
    """[(name, x, y, width, height)] of the parts where a title block, a table of changes or notes may stand."""
    # the edges of what is drawn, not of the page: a title block may stand far from the page's edge, with an empty strip beside it
    x0, y0 = max(drawn[0] - 10, 0), max(drawn[1] - 10, 0)
    x1, y1 = min(drawn[2] + 10, w), min(drawn[3] + 10, h)
    dw, dh = x1 - x0, y1 - y0
    side = min(dw * 0.3, 800)
    third, half, low = dh / 3, dh / 2, min(dh, 500)
    over = 40  # parts overlap a little, so a line of text is never cut in two
    return [("right edge, top", x1 - side, y0, side, third + over), ("right edge, middle", x1 - side, y0 + third - over, side, third + 2 * over),
            ("right edge, bottom", x1 - side, y0 + 2 * third - over, side, third + over),
            ("left edge, top", x0, y0, side, half), ("left edge, bottom", x0, y0 + half, side, half),
            ("bottom edge, middle", x0 + side, y1 - low, dw - 2 * side, low)]


def _draw_part(page, x, y, bw, bh):
    w, h = page.get_size()
    crop = (max(x, 0), max(h - y - bh, 0), max(w - x - bw, 0), max(y, 0))  # what to cut: left, bottom, right, top
    return page.render(scale=min(2.4, 1900 / max(bw, bh)), crop=crop).to_pil()


def _pdf_content(data):
    """(content blocks, a note when not everything was sent)"""
    import pypdfium2 as pdfium
    with _pdf_lock:
        doc = pdfium.PdfDocument(data)
        try:
            n = len(doc)
            big = [i for i in range(n) if max(doc[i].get_size()) > BIG_SHEET]
            if not big and n <= MAX_PAGES and len(data) <= MAX_PDF:
                return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                        "data": base64.standard_b64encode(data).decode("ascii")}}], ""
            blocks, sent = [], 0
            for i in range(n):
                if sent + (SHEET_PICTURES if i in big else 1) > MAX_PAGES:
                    return blocks, f"נקראו רק {i} מתוך {n} העמודים"
                for name, im in sheet_pictures(doc[i]) if i in big else [("page", doc[i].render(scale=1.6).to_pil())]:
                    blocks += [{"type": "text", "text": f"Page {i + 1}, {name}:"}, _picture(im)]
                    sent += 1
            return blocks, ""
        finally:
            doc.close()


def _whole_pdf(data):
    """The file as it is, for a sheet whose parts could not all be drawn here: the reading service draws it, and gets its
    written text too. It draws a long sheet small, so a title block may not be readable in it."""
    return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                            "data": base64.standard_b64encode(data).decode("ascii")}}]


def pdf_text(data, pages=MAX_PAGES):
    import pypdfium2 as pdfium
    with _pdf_lock:
        doc = pdfium.PdfDocument(data)
        try:
            return "\n".join(doc[i].get_textpage().get_text_range() for i in range(min(len(doc), pages)))
        finally:
            doc.close()


BLOCK_LABELS = {"מהדורה": "edition", "רוויזיה": "edition", "תאריך": "edition_date", "נושא": "title", "שם תכנית": "title", "שם תוכנית": "title", "שם הגיליון": "title", "גיליון": "sheet_no", "מס גיליון": "sheet_no",
                "מספר גיליון": "sheet_no", "פרויקט": "project", "שם פרויקט": "project", "מספר פרויקט": "project", "מםפר פרויקט": "project", "קניימ": "", "קנהמ": "", "קנמ": "", "חתימות": "", "קובץ": ""}  # as offices write them, slips too
_DATE = r"\d{1,2}[./]\d{1,2}[./]\d{2,4}"


def _written_lines(page):
    """[(left, bottom, right, top, text)] of what is written on a page, the pieces of one line put together."""
    t = page.get_textpage()
    rows, lines = {}, []
    for x0, y0, x1, y1 in sorted(t.get_rect(i) for i in range(min(t.count_rects(), 30000))):
        middle = (y0 + y1) / 2
        for line in (r for k in (-1, 0, 1) for r in rows.get(int(middle // 10) + k, ())):
            size = max(y1 - y0, line[3] - line[1])
            if abs(middle - (line[1] + line[3]) / 2) < size * 0.5 and x0 - line[2] < size * 0.7:
                line[1:4] = min(y0, line[1]), max(x1, line[2]), max(y1, line[3])
                break
        else:
            line = [x0, y0, x1, y1]
            rows.setdefault(int(middle // 10), []).append(line)
            lines.append(line)
    out = [(*r, R.clean(t.get_text_bounded(r[0] - 0.5, r[1] - 0.5, r[2] + 0.5, r[3] + 0.5))) for r in lines]
    return [r for r in out if r[4]]


def title_block(data):
    """What the title block of a sheet and its table of changes say, when they are written in the file as text: found by the
    names of the boxes and by where things stand, with no picture and no reading service. {} when they are not."""
    import pypdfium2 as pdfium
    with _pdf_lock:
        doc = pdfium.PdfDocument(data)
        try:
            if not len(doc) or max(doc[0].get_size()) <= BIG_SHEET:
                return {}
            lines = _written_lines(doc[0])
        finally:
            doc.close()
    labels = []
    for x0, y0, x1, y1, words in lines:
        key = re.sub(r"[^א-ת ]", "", words).strip()
        if ":" in words and key in BLOCK_LABELS:
            labels.append((x0, y0, x1, y1, BLOCK_LABELS[key]))
    taken = {(r[0], r[1]) for r in labels}
    out = {}
    for x0, y0, x1, y1, field in labels:
        if not field or field in out:
            continue
        size = y1 - y0
        near = [r for r in labels if abs(r[2] - x1) < 400 or abs(r[0] - x0) < 400]
        low = max((r[3] for r in near if r[3] < y0 - size), default=y0 - 12 * size)
        left = max((r[2] for r in near if abs(r[1] - y0) < size and r[2] < x0), default=x1 - 400)
        box = [r for r in lines if (r[0], r[1]) not in taken and low - 1 <= r[1] and r[3] <= y1 + 1 and left < (r[0] + r[2]) / 2 < x1 + size and ":" not in r[4]]
        value = " ".join(r[4] for r in sorted(box, key=lambda r: (-round(r[1] / size), -r[2])))
        if value and len(value) <= 90:
            out[field] = value
    if not re.fullmatch(_DATE, out.get("edition_date", "")):
        out.pop("edition_date", None)
    if not re.fullmatch(r"\d{1,3}|[A-Za-z]{1,2}\d{0,3}", out.get("edition", "")):
        out.pop("edition", None)
    rows = {}
    for x0, y0, x1, y1, words in lines:
        if not re.fullmatch(_DATE, words):
            continue
        size, beside = y1 - y0, [r for r in lines if abs((r[1] + r[3]) - (y0 + y1)) < (y1 - y0) * 1.2]
        no = min((r for r in beside if r[0] >= x1 - 1 and r[0] - x1 < 8 * size and re.fullmatch(r"\d{1,3}|[A-Za-z]\d{0,2}", r[4])), key=lambda r: r[0], default=None)
        text = max((r for r in beside if r[2] <= x0 + 1 and x0 - r[2] < 40 * size and re.search("[א-ת]{2}", r[4])), key=lambda r: r[2], default=None)
        if no and (text or (no[4], words) not in rows):
            rows[no[4], words] = text[4] if text else rows.get((no[4], words), "")
    out["changes"] = [{"no": n, "date": d, "text": t} for (n, d), t in sorted(rows.items(), key=lambda x: (int(re.sub(r"\D", "", x[0][0]) or 0), x[0]))]
    if "title" in out:  # 'קומה2', 'מרתף-3' and '- מרתף1' are how the text of a right-to-left line comes out of a file
        t = re.sub(r"^-\s*(.*[א-ת])\s*(\d+)$", r"\1 -\2", out["title"])
        out["title"] = re.sub(r"([א-ת])(-\d+)$", r"\1 \2", re.sub(r"([א-ת])(\d)", r"\1 \2", t))
    known = [k for k in ("title", "sheet_no", "edition", "edition_date") if out.get(k)]
    if len(known) < 3 or "title" not in known:
        return {}
    project = re.sub(r"([א-ת])(\d)", r"\1 \2", out.pop("project", ""))
    return {**out, **({"project": project, "building": project} if re.search("[א-ת]{2}", project) else {"job_no": project} if project else {}), "kind": "תוכנית"}


def filled(raw, block):
    """What was read, with what the title block says in text wherever the reading left the field empty."""
    if not block or raw.get("kind") not in (None, "", *R.DRAWINGS):
        return raw
    out = {**raw, **{k: v for k, v in block.items() if not raw.get(k) and k not in ("edition", "edition_date", "project", "building", "job_no")}}
    if not raw.get("edition") and not raw.get("edition_date"):
        out.update({k: block[k] for k in ("edition", "edition_date") if k in block})
    if not raw.get("building") and not raw.get("project"):
        out.update({k: block[k] for k in ("project", "building") if k in block})
    return out


def title_block_apart(data):
    """title_block() in a process of its own: it needs little memory, so it also works when there is not enough for a reading."""
    try:
        return _in_child(data, ".pdf", "", {"block": 1}, BLOCK_MB)["block"]
    except ReaderUnavailable:
        return {}
    except TooHeavy:
        return {}


def _dxf_text(data):
    """The texts of a DXF drawing (TEXT, MTEXT and block attributes), in file order. Binary DXF gives ''."""
    raw = data.decode("utf-8", "replace") if b"\0" not in data[:4000] else ""
    if raw.count("\ufffd") > 20:
        raw = data.decode("cp1255", "replace")
    lines, out, entity = raw.splitlines(), [], ""
    for i in range(0, len(lines) - 1, 2):
        code, value = lines[i].strip(), lines[i + 1].strip()
        if code == "0":
            entity = value
        elif code in ("1", "3") and entity in ("TEXT", "MTEXT", "ATTRIB") and value:
            value = re.sub(r"\\U\+([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), value)
            out.append(re.sub(r"\\[A-Za-z][^;\\]*;|[{}]", "", value).replace("\\P", " ").replace("%%p", "±").replace("%%P", "±"))
    return "\n".join(out)


def _xlsx_text(data):
    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        out = []
        for ws in book:
            out.append(f"# {ws.title}")
            for row in ws.iter_rows(values_only=True):
                cells = ["" if v is None else str(v) for v in row]
                if any(cells):
                    out.append(" | ".join(cells))
        return "\n".join(out)
    finally:
        book.close()


def _docx_text(data):
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if z.getinfo("word/document.xml").file_size > 60 * 1024 * 1024:
            raise ValueError("document too large")
        xml = z.read("word/document.xml")
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise ValueError("unexpected document")
    return "\n".join("".join(t.text or "" for t in p.iter(w + "t")) for p in ElementTree.fromstring(xml).iter(w + "p"))


def file_text(data, ext):
    """The file's own text, '' when it has none that can be used."""
    if ext == ".pdf":
        return pdf_text(data)
    return {".dxf": _dxf_text, ".xlsx": _xlsx_text, ".docx": _docx_text}[ext](data)


# ---------- reading ----------

def _cache_path(data):
    return os.path.join(CACHE_DIR, f"{hashlib.sha256(data).hexdigest()}-{VERSION}.json") if CACHE_DIR else None


def read_before(sha):
    """What the file with this content said when it was read, or None. Costs nothing."""
    path = os.path.join(CACHE_DIR, f"{sha}-{VERSION}.json") if CACHE_DIR and sha else ""
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def forget(sha):
    """Drops what was kept of a file, so that the next reading looks at it again."""
    path = os.path.join(CACHE_DIR, f"{sha}-{VERSION}.json") if CACHE_DIR and sha else ""
    if path and os.path.exists(path):
        os.remove(path)


def refusal(status, words):
    """What an error answer of the service means: for every file (ServiceClosed), for this file only, or for now."""
    text = f"error {status}: {words}"
    if status == 402 or (status in (400, 403, 429) and re.search(r"credit balance|billing|usage limit|spend(?:ing)? (?:limit|cap)", words, re.I)):
        return ServiceClosed("credit", text)
    if status in (401, 403, 404):
        return ServiceClosed("key", text)
    if status in (400, 413, 422):
        return NoSecondTry(text)
    return ReaderUnavailable(text)


def _legend_path(sha):
    return os.path.join(CACHE_DIR, f"{sha}-{LEGEND}.json") if CACHE_DIR and sha else ""


def legend_before(sha):
    """The key of an index as it was read, or None when it was not read yet."""
    try:
        with open(_legend_path(sha), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def keep_legend(sha, got):
    if _legend_path(sha):
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(_legend_path(sha), "w", encoding="utf-8") as fh:
            json.dump(got, fh, ensure_ascii=False)


def _read_legend(data):
    try:
        content, _note = _pdf_content(data)
    except Exception as exc:
        raise NoSecondTry(f"unreadable file: {exc}") from exc
    got = ask_claude(content + [{"type": "text", "text": LEGEND_PROMPT}], LEGEND_SCHEMA)
    keep_legend(hashlib.sha256(data).hexdigest(), got)
    return got


def ask_claude(content, schema=SCHEMA):
    """The fields Claude finds in the document (content blocks). Raises ReaderUnavailable when there is no answer to use."""
    import anthropic  # only needed when a file is read
    try:
        with anthropic.Anthropic().beta.messages.stream(
            model=MODEL,
            max_tokens=64000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": schema}},
            messages=[{"role": "user", "content": content}],
        ) as stream:
            message = stream.get_final_message()
    except anthropic.APIConnectionError as exc:
        raise ReaderUnavailable(f"no connection: {exc}") from exc
    except anthropic.APIStatusError as exc:
        raise refusal(exc.status_code, str(exc.message)) from exc
    if message.stop_reason != "end_turn":
        raise NoSecondTry(f"the reading stopped ({message.stop_reason})")
    try:
        return json.loads(next((b.text for b in message.content if b.type == "text"), ""))
    except ValueError as exc:
        raise NoSecondTry("the reading returned no fields") from exc


def plain_fields(text):
    """Without Claude: only what the text says next to its own label. Everything else stays empty."""
    t = R.clean(text)

    def after(label, value):
        m = re.search(rf"(?:{label})\s*[:.\-]?\s*({value})", t)
        return m.group(1) if m else ""
    zero = re.search(r"±\s*0[.,]00\s*=\s*\+?\s*(\d+[.,]\d+)", t)
    return {"sheet_no": after(r"מס['׳]?\s*גיליון|מספר גיליון|sheet no", r"[A-Za-z0-9][\w()\-./]{1,20}"),
            "edition": after(r"מהדורה|רוויזיה|revision", r"\d{1,3}|[A-Z]\b"), "zero_abs": zero.group(1) if zero else ""}


def read(data, ext, hint="", parts=None):
    """(fields as read, how): how = 'claude', 'text' (no key: only labelled text) or '' (this kind of file is not read).
    hint = what a supervisor confirmed for this office's sheets. parts = the pictures of a PDF that is too heavy to draw at
    once, as drawn_apart() gives them; with no parts at all the PDF is sent as it is."""
    if ext == LEGEND:
        return _read_legend(data), "claude"
    if ext not in READABLE:
        return {}, ""
    path = _cache_path(data)
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh), "claude"
    if not available():
        try:
            return plain_fields(file_text(data, ext)), "text"
        except Exception as exc:  # a damaged file: a person completes the fields
            raise ReaderUnavailable(f"unreadable file: {exc}") from exc
    note = ""
    try:
        if parts is not None:
            content = parts["blocks"] + ([] if parts["all"] else _whole_pdf(data))
        elif ext == ".pdf":
            content, note = _pdf_content(data)
        else:
            content = [{"type": "text", "text": "<document>\n" + file_text(data, ext) + "\n</document>"}]
    except Exception as exc:
        raise ReaderUnavailable(f"unreadable file: {exc}") from exc
    out = _ask_and_keep(content, hint, note, path)
    return out, "claude"


def _ask_and_keep(content, hint, note, path):
    out = ask_claude(content + [{"type": "text", "text": PROMPT + (f"\n\nSheets of this office were read before. {hint}" if hint else "")}])
    if note:
        out["note"] = " ".join(x for x in (note, out.get("note")) if x)
    if path:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False)
    return out


# ---------- reading in a process of its own ----------

def memory_left():
    """MB the server can still give, or None when it does not say. Files kept in memory only for speed count as free."""
    try:
        with open("/sys/fs/cgroup/memory.max") as fh:
            most = fh.read().strip()
        if most == "max":
            return None
        with open("/sys/fs/cgroup/memory.current") as fh:
            used = int(fh.read())
        with open("/sys/fs/cgroup/memory.stat") as fh:
            used -= sum(int(x.split()[1]) for x in fh if x.startswith("inactive_file "))
        return (int(most) - used) // 2 ** 20
    except (OSError, ValueError):
        return None


def read_apart(data, ext, hint=""):
    """The same as read(), in a separate process with a ceiling on its memory and work, and behind the site in line for
    the processor: a heavy file ends its own reading and never the site. A PDF too heavy to draw at once is drawn part by
    part, and what cannot be drawn that way either is sent as it is."""
    if ext not in (*READABLE, LEGEND):
        return {}, ""
    try:
        return _read_child(data, ext, hint, None)
    except TooHeavy:
        if ext != ".pdf" or not available():
            raise
    parts = drawn_apart(data)
    if not parts["all"] and parts["blocks"] and title_block_apart(data):  # the text of the sheet says what a missing picture would
        try:
            words = _in_child(data, ".pdf", "", {"text": 1}, BLOCK_MB)["text"]
        except (TooHeavy, ReaderUnavailable):
            words = ""
        if words:
            parts["blocks"].append({"type": "text", "text": f"The text written in the file, in no order of place:\n<text>\n{words}\n</text>"})
            parts["all"] = True
    if not parts["all"] and len(data) > WHOLE_PDF:
        if not any("edge" in b.get("text", "") for b in parts["blocks"]):
            raise TooHeavy("no part of it could be drawn")
        parts["all"] = True  # what was drawn is all there will be
    return _read_child(data, ext, hint, parts)


def drawn_apart(data):
    """{blocks: the pictures of a heavy PDF's first page, all: whether nothing is missing}. Each part is drawn in a process
    of its own: what one part needs (the pictures inside a detail, say) does not add up with what the others need."""
    blocks, drawn, missing = [], None, False
    for n in range(SHEET_PICTURES):
        try:
            got = _in_child(data, ".pdf", "", {"draw": n, "drawn": drawn})
        except TooHeavy:
            missing = True
            continue
        except ReaderUnavailable:
            return {"blocks": blocks, "all": False}
        drawn = got.get("drawn") or drawn
        blocks += got["blocks"]
        missing = missing or got["pages"] > 1
    return {"blocks": blocks, "all": not missing}


def _draw_one(data, n, drawn):
    """One picture of the first page of a PDF, for drawn_apart()."""
    import pypdfium2 as pdfium
    try:
        doc = pdfium.PdfDocument(data)
        page = doc[0]
        if n == 0:
            (im, drawn), name = _whole_sheet(page), "the whole sheet"
        else:
            name, *box = _sheet_parts(*page.get_size(), drawn or [0, 0, *page.get_size()])[n - 1]
            im = _draw_part(page, *box)
        return {"blocks": [{"type": "text", "text": f"Page 1, {name}:"}, _picture(im)], "drawn": drawn, "pages": len(doc)}
    except (MemoryError, ImportError):
        raise
    except Exception as exc:
        raise ReaderUnavailable(f"unreadable file: {exc}") from exc


def _read_child(data, ext, hint, parts):
    got = _in_child(data, ext, hint, {"parts": parts})
    return got["fields"], got["how"]


def _in_child(data, ext, hint, job, least=None):
    """Runs one job in a process of its own: {"parts": ...} reads the file, {"draw": n, "drawn": ...} draws a part of it,
    {"block": 1} and {"text": 1} take out what is written in it."""
    left = memory_left()
    if left is not None and left < (least or LEAST_MB) + SPARE_MB:
        raise ServerBusy(f"only {left}MB free")
    most = CHILD_MB if left is None else min(CHILD_MB, left - SPARE_MB)
    with tempfile.TemporaryDirectory() as folder:
        source, answer, order = (os.path.join(folder, x) for x in ("file", "answer", "job"))
        with open(source, "wb") as fh:
            fh.write(data)
        with open(order, "w", encoding="utf-8") as fh:
            json.dump(job, fh)
        try:
            done = subprocess.run([sys.executable, os.path.abspath(__file__), source, ext, answer, CACHE_DIR or "", str(most), order],
                                  input=hint.encode("utf-8"), timeout=CHILD_SECONDS, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        except subprocess.TimeoutExpired as exc:
            raise NoSecondTry("the reading took too long") from exc
        if done.returncode or not os.path.exists(answer):
            raise TooHeavy(f"the reading process ended ({done.returncode}): {done.stderr[-300:].decode('utf-8', 'replace')}")
        with open(answer, encoding="utf-8") as fh:
            got = json.load(fh)
    if got.get("heavy"):
        raise TooHeavy("out of memory")
    if got.get("closed"):
        raise ServiceClosed(got["closed"], got["trouble"])
    if "trouble" in got:
        raise (NoSecondTry if got.get("last") else ReaderUnavailable)(got["trouble"])
    return got


def limit_process(most, cpu):
    """This process gives way to the site: last for the processor, first to go, and with a ceiling on memory (MB) and work."""
    import resource
    os.nice(15)
    try:
        with open("/proc/self/oom_score_adj", "w") as fh:
            fh.write("1000")  # if the server runs out of memory after all, this process goes and not the site
    except OSError:
        pass
    resource.setrlimit(resource.RLIMIT_DATA, (most * 2 ** 20,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (cpu,) * 2)


def _child(source, ext, answer, cache, most, order):
    global CACHE_DIR
    limit_process(int(most), CHILD_CPU)
    CACHE_DIR = cache or None
    hint = sys.stdin.buffer.read().decode("utf-8")
    with open(source, "rb") as fh:
        data = fh.read()
    with open(order, encoding="utf-8") as fh:
        job = json.load(fh)
    try:
        if "draw" in job:
            out = _draw_one(data, job["draw"], job["drawn"])
        elif "block" in job:
            out = {"block": title_block(data)}
        elif "text" in job:
            out = {"text": pdf_text(data, 1)[:WRITTEN]}
        else:
            fields, how = read(data, ext, hint, job["parts"])
            out = {"fields": fields, "how": how}
    except (MemoryError, ImportError):
        out = {"heavy": True}
    except ReaderUnavailable as exc:
        # a module that cannot be loaded is the ceiling on memory too: outside this process it loads
        out = {"heavy": True} if isinstance(exc.__cause__, (MemoryError, ImportError)) else {"trouble": str(exc), "last": isinstance(exc, NoSecondTry),
                                                                                    "closed": getattr(exc, "why", "")}
    with open(answer, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False)


if __name__ == "__main__":
    _child(*sys.argv[1:])

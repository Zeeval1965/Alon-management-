"""Extract task rows from a Hebrew execution/weekly protocol PDF.

The PDFs store Hebrew in visual order, so each cell is reversed back to
logical order while ASCII/digit runs (dates, numbers, Latin words) keep
their own direction.
"""
import hashlib
import io
import os
import datetime
import re

import pdfplumber

_ASCII_RUN = re.compile(r"[0-9A-Za-z][0-9A-Za-z./:%'\"\-]*")
_MIRROR = str.maketrans({"(": ")", ")": "(", "[": "]", "]": "["})


def _fix_line(line):
    if not re.search(r"[֐-׿]", line):
        return line.strip()
    rev = line[::-1].translate(_MIRROR)
    # restore LTR runs (dates, numbers, Latin) that were reversed
    return _ASCII_RUN.sub(lambda m: m.group(0)[::-1], rev).strip()


def fix_visual(text):
    """pdfplumber returns each cell's characters in visual order. Lines inside a cell
    are already top-to-bottom, so each line is reversed on its own and the line order kept."""
    if not text:
        return ""
    lines = [_fix_line(l) for l in text.split("\n")]
    return re.sub(r"\s+", " ", " ".join(l for l in lines if l)).strip()


TARGET_TYPES = {"שוטף", "מיידי", "למעקב", "מעקב", "לידיעה", "החלטה", "החל מתאריך", "הודעה"}
_DATE_ONLY = re.compile(r"^(\d{1,2}[./]\d{1,2}[./]\d{2,4})(\s+\d{1,2}[./]\d{1,2}[./]\d{2,4})*(\s+(מיידי|שוטף|למעקב|לידיעה|החלטה|הודעה))?$")
_UNTIL = re.compile(r"^עד\s")


def subject_of(task):
    """The subject ('מרתפים', 'בטון חשוף') is written before the first colon of the task."""
    head = task.split(":", 1)[0].strip()
    return head if ":" in task and 0 < len(head) <= 30 else ""


def flags_of(row):
    flags = []
    tgt = row["target"].strip()
    if tgt and not (_DATE_ONLY.match(tgt) or tgt in TARGET_TYPES or _UNTIL.match(tgt)):
        flags.append("יעד לא מזוהה")
    if not row["task"]:
        flags.append("משימה ריקה")
    return flags


_WORD = re.compile(r"[^\s\-–—]+")


def looks_like_heading(task, assignee="", target="", update=""):
    """A section heading written in the task column ('חריגים מאושרים', 'תכנון', 'עבודות נוספות - חריגים'):
    up to four words, no colon and no digits, and nothing to do, no one, no target and no update."""
    task = (task or "").strip()
    if not task or (assignee or "").strip() or (target or "").strip() or (update or "").strip():
        return False
    if ":" in task or re.search(r"\d", task):
        return False
    words = _WORD.findall(task)
    if words and words[0].startswith("ל") and len(words[0]) >= 4 and words[0] not in ("לקוחות", "לוחות", "לובי"):
        return False  # an instruction ('לבצע ניקיון', 'להעביר תוכניות') is a task, however short
    return len(words) <= 4


def _is_header(cells):
    joined = " ".join(c or "" for c in cells)
    return "#" in joined and "משימה" in fix_visual(joined)


_MEETING_LINE = re.compile(r"(\d{2}\.\d{2}\.\d{2})\s*:\s*\S*\s*\S*\s*\S*\s*\S*\s*\S*\s*\S*")


def meeting_date_of_page(page):
    """Each summary starts with its date: 'סיכום פגישת ביצוע dd.mm.yy' (dots) on one kind
    of report, 'תאריך הפגישה: dd/mm/yy' (slashes) on weekly reports. Returns dd.mm.yy."""
    for line in (page.extract_text() or "").splitlines():
        if "השיגפה ךיראת" in line:  # visual order of 'תאריך הפגישה:'
            m = re.search(r"(\d{2})/(\d{2})/(\d{2})", line)
            if m:
                return f"{m.group(1)}.{m.group(2)}.{m.group(3)}"
        if "סיכום פגישת" in fix_visual(line):
            m = re.search(r"(\d{2}\.\d{2}\.\d{2})", line)
            if m:
                return m.group(1)
    return None


_ANY_DATE = re.compile(r"(?<!\d)(\d{1,2})[./](\d{1,2})[./](\d{4}|\d{2})(?!\d)")
NEW_PROTOCOL_TOP = 0.3  # a table that starts this far down the page has a new protocol's opening above it


def header_date_of_page(page, tables, first):
    """A date printed alone at the top of a protocol, above its task table (e.g. MASA: '27/10/25' under the
    title, with no label). Read only above the table, so a target date in the table is never taken.
    first: no date was found on earlier pages. On a later page the area above the table counts only when the
    table starts low on the page (a new protocol in the same file), not for a page header. Returns dd.mm.yy."""
    if not tables:
        return None
    try:
        top = min(t.bbox[1] for t in tables)
        if top <= 1 or (not first and top < NEW_PROTOCOL_TOP * page.height):
            return None
        text = page.crop((0, 0, page.width, top)).extract_text() or ""
    except (AttributeError, TypeError, ValueError):
        return None  # a page without positions: only an extra way to find the date, never a reason to fail
    for m in _ANY_DATE.finditer(text):
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3)[-2:])
        try:
            datetime.date(2000 + year, month, day)
        except ValueError:
            continue
        return f"{day:02d}.{month:02d}.{year:02d}"
    return None


def _row_for_box(placed, box):
    """Index of the protocol row an image belongs to: the row that contains it, else the nearest one."""
    cx, cy = (box["x0"] + box["x1"]) / 2, (box["top"] + box["bottom"]) / 2
    best = None
    for idx, bbox in placed:
        if bbox is None:
            continue
        x0, top, x1, bottom = bbox
        if x0 <= cx <= x1 and top <= cy <= bottom:
            return idx
        dist = min(abs(cy - top), abs(cy - bottom))
        if best is None or dist < best[0]:
            best = (dist, idx)
    return best[1] if best else None


def _save_crop(page, box, image_dir):
    """Render one image area of the page to a PNG file named by its content; returns the file name."""
    bbox = (max(0, box["x0"]), max(0, box["top"]), min(page.width, box["x1"]), min(page.height, box["bottom"]))
    pil = page.crop(bbox).to_image(resolution=120).original
    buf = io.BytesIO()
    pil.save(buf, "PNG")
    data = buf.getvalue()
    name = hashlib.sha1(data).hexdigest()[:16] + ".png"
    os.makedirs(image_dir, exist_ok=True)
    path = os.path.join(image_dir, name)
    if not os.path.exists(path):
        with open(path, "wb") as fh:
            fh.write(data)
    return name


# Column labels as they appear in a table header, and the field each one fills.
_COLUMN_LABELS = [("יעד", "target"), ("עדכון", "update"), ("לטיפול", "assignee"),
                  ("משימה", "task"), ("נושא", "topic"), ("#", "number")]
# The fields a column can be mapped to by hand (the admin's choice, or an empty value to ignore the column).
COLUMN_FIELDS = {"target", "update", "assignee", "task", "topic", "number"}
COLUMN_FIELD_LABELS = {"target": "יעד", "update": "עדכון", "assignee": "לטיפול", "task": "משימה",
                       "topic": "נושא", "number": "#"}
# Used only when a table has no header row: the order of the known layouts, by number of columns.
_LAYOUT_BY_WIDTH = {
    6: ["target", "update", "assignee", "task", "topic", "number"],
    5: ["target", "assignee", "task", "topic", "number"],
}


def _column_map(header):
    """Field -> column index, read from the header labels, so a layout change is read by name."""
    found = {}
    for idx, cell in enumerate(header):
        label = " ".join(fix_visual(cell or "").split())
        for text, field in _COLUMN_LABELS:
            if label == text or (text != "#" and label.startswith(text)):
                found.setdefault(field, idx)
                break
    return found if "number" in found and "task" in found else None


def extract_rows(pdf_path, image_dir=None, layout=None):
    """Return list of dicts: number, topic, task, assignee, update, target, meeting_date.
    With image_dir, each row also gets 'images': file names of the pictures placed in its area.
    layout: the field of each column, left to right, when the admin has mapped the columns by hand."""
    return extract_rows_checked(pdf_path, image_dir, layout)[0]


def extract_rows_checked(pdf_path, image_dir=None, layout=None):
    """Like extract_rows, and also returns the header cells of every table it could not read, so the
    admin can map its columns by hand. Nothing is skipped without being reported."""
    rows = []
    unknown = []  # header cells of tables with no readable column layout
    manual = {field: idx for idx, field in enumerate(layout) if field} if layout else None
    colmap = None  # field -> column index, from the last header row seen (it can be on an earlier page)
    pictures = []  # (row index, file name, page number)
    with pdfplumber.open(pdf_path) as pdf:
        current_date = None
        for page in pdf.pages:
            tables = page.find_tables()
            current_date = (meeting_date_of_page(page) or header_date_of_page(page, tables, current_date is None)
                            or current_date)
            placed = []  # (row index, bbox of the row on this page)
            for table in tables:
                data = table.extract() or []
                for i, cells in enumerate(data):
                    if not cells:
                        continue
                    if _is_header(cells):
                        found = _column_map(cells)
                        if found:
                            colmap = found
                        elif colmap is None and cells not in unknown:
                            unknown.append(cells)
                        continue
                    if manual is not None and len(cells) == len(layout):
                        use = manual  # the admin's mapping wins for tables of that width
                    elif colmap is not None and max(colmap.values()) < len(cells):
                        use = colmap
                    elif _LAYOUT_BY_WIDTH.get(len(cells)):
                        use = {f: idx for idx, f in enumerate(_LAYOUT_BY_WIDTH[len(cells)])}
                    else:
                        if cells not in unknown:
                            unknown.append(cells)
                        continue

                    def cell(name, cells=cells, use=use):
                        idx = use.get(name)
                        return fix_visual(cells[idx]) if idx is not None and idx < len(cells) else ""

                    target, update, assignee, task, topic, number = (
                        cell("target"), cell("update"), cell("assignee"),
                        cell("task"), cell("topic"), cell("number"))
                    if not task and re.match(r"^\d+(\.\d+)?$", number or ""):
                        continue  # sub-heading row without wording (e.g. a topic label)
                    if re.match(r"^\d+(\.\d+)?$", number or "") and looks_like_heading(task, assignee, target, update):
                        continue  # a section heading in the task column, not a task
                    if not re.match(r"^\d+(\.\d+)?$", number or ""):
                        # continuation row or noise: attach to previous row
                        if rows and task:
                            rows[-1]["task"] += " " + task
                        continue
                    row = {
                        "number": number, "topic": topic, "task": task,
                        "assignee": assignee, "update": update, "target": target,
                    }
                    row["meeting_date"] = current_date
                    row["subject"] = subject_of(task)
                    row["flags"] = flags_of(row)
                    rows.append(row)
                    bbox = table.rows[i].bbox if i < len(table.rows) else None
                    placed.append((len(rows) - 1, bbox))
            if image_dir and rows:
                for box in page.images:
                    if box["x1"] - box["x0"] < 60 or box["bottom"] - box["top"] < 60:
                        continue  # logos, stamps and icons are not protocol pictures
                    if box["top"] < 80:
                        continue  # page header
                    # a page with pictures and no new rows continues the last row of the page before
                    idx = _row_for_box(placed, box) if placed else len(rows) - 1
                    if idx is None:
                        continue
                    pictures.append((idx, _save_crop(page, box, image_dir), page.page_number))
    # a picture repeated on several pages is a logo or a template picture, not content
    pages_of = {}
    for _, name, pno in pictures:
        pages_of.setdefault(name, set()).add(pno)
    for idx, name, _ in pictures:
        if len(pages_of[name]) <= 2:
            rows[idx].setdefault("images", [])
            if name not in rows[idx]["images"]:
                rows[idx]["images"].append(name)
    for r in rows:
        r.setdefault("images", [])
    return rows, unknown


if __name__ == "__main__":
    import json, sys
    out = extract_rows(sys.argv[1])
    print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])
    print("rows:", len(out))


# header and footer tokens that share a line with item text
_NOISE = [
    re.compile(r"יום ב׳\s*\d{2}\s*נוב׳\s*[\d\s]+"),
    re.compile(r"\b(Title|Email|Created|Contact|Phone|Location|Doc|Id|No|Items|page|of|Other|reports)\b\s*[:.]?"),
    re.compile(r"[.:]?\s*\b60\.1\b"),
    re.compile(r"\b\d{9,10}\b"),
    re.compile(r"\b\d{1,2}\s+\d{1,2}\s+\d{4}\b|\b\d{1,2}\s+\d{4}\b"),  # header date fragments
    re.compile(r"[\w.]+@[\w.]+"),
    re.compile(r"זאב אלון|הלל הזקן - מרתפים נובמבר \d+"),
    re.compile(r"מושלין סימון אדריכלות וניהול"),
]
_MARK = re.compile(r"^\(\s*(\d+)\s*\)$")
_PHOTO = re.compile(r"^\d+\.jpe?g$", re.I)


def _strip_edges(text):
    """Drop number-only fragments left by the page header at the start and end of an item."""
    text = re.sub(r"[\u0000\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)  # bidi and NUL marks
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"^(?:\d{1,4}\s+)+(?=\D)", "", text)
    text = re.sub(r"\s+(?:\d{1,4}\s*)+$", "", text)
    return text


def extract_supervision_items(pdf_path):
    """Supervision reports are text, not tables: each item is text, then '(n)', then a photo name."""
    items, buf = [], []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            for raw in (page.extract_text() or "").splitlines():
                line = fix_visual(raw)
                for rx in _NOISE:
                    line = rx.sub(" ", line)
                line = re.sub(r"\s+", " ", line).strip(" .:") if line.strip() else ""
                photo = fix_visual(raw) if _PHOTO.match(fix_visual(raw)) else ""
                if photo:
                    if items:
                        items[-1]["photo"] = photo
                    continue
                if not line:
                    continue
                m = _MARK.match(line)
                if m:
                    text = _strip_edges(" ".join(buf))
                    items.append({"item_no": m.group(1), "text": text, "photo": ""})
                    buf = []
                    continue
                buf.append(line)
    return items

"""The monthly report for the developers as one A4 page, in Hebrew or in English (the same page mirrored). Drawn in the sizes of the sample the user
approved (2.1.2027) and made smaller step by step until it fits; a text too long even then is refused, never cut."""
import io

from bidi.algorithm import get_display
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

import tasks_pdf
from tasks_pdf import FONT, FONT_BOLD

W, H = A4
M = 40
RIGHT, LEFT, WIDE = W - M, M, W - 2 * M
NAVY, BLUE, INK, GRAY, LINE = (HexColor(x) for x in ("#173F70", "#1D4F8B", "#1C2733", "#44525F", "#D5DCE4"))
RED, ORANGE, PALE, SAND, IDLE = (HexColor(x) for x in ("#B3261E", "#8A3D00", "#EEF3F9", "#FDF3E7", "#F0F2F4"))
SCALES = (1, .96, .92, .88, .84, .8)
WORDS = {"he": {"draft": "טיוטה", "floors": "איפה עומד השלד", "items": "מה חשוב לדעת", "next": "בחודש הקרוב", "ask": "מה נדרש מכם"},
         "en": {"draft": "Draft", "floors": "Structure progress", "items": "What you should know", "next": "In the coming month",
                "ask": "What we need from you"}}


class TooLong(ValueError):
    """The texts do not fit in one page even in the smallest size that is still easy to read."""


class _Page:
    """Everything is placed as on the Hebrew page, by its distance from the right; an English page is its mirror image."""
    def __init__(self, k, lang):
        self.rtl = lang == "he"
        self.buf, self.k, self.y = io.BytesIO(), k, H - 34
        self.c = canvas.Canvas(self.buf, pagesize=A4)

    def lines(self, text, width, size, bold=False):
        return tasks_pdf._wrap(text, width, FONT_BOLD if bold else FONT, size * self.k)

    def put(self, text, right, y, size, bold=False, color=INK):
        self.c.setFont(FONT_BOLD if bold else FONT, size * self.k)
        self.c.setFillColor(color)
        self._at(right, y, text, self.rtl)

    def end(self, text, left, y, size, bold=False, color=INK):
        """One line at the far side of a row; returns its width."""
        self.c.setFont(FONT_BOLD if bold else FONT, size * self.k)
        self.c.setFillColor(color)
        self._at(left, y, text, not self.rtl)
        return self.c.stringWidth(self.visual(text))

    def _at(self, x, y, text, to_right):
        draw = self.c.drawRightString if to_right else self.c.drawString
        draw(x if self.rtl else W - x, y, self.visual(text))

    def visual(self, text):
        return tasks_pdf.visual(text) if self.rtl else tasks_pdf._INVISIBLE.sub("", get_display(tasks_pdf._clean(text), base_dir="L"))

    def block(self, text, right, y, width, size, bold=False, color=INK, lead=1.36):
        """Draws the text from the top edge y downwards and returns the bottom edge."""
        for ln in self.lines(text, width, size, bold):
            self.put(ln, right, y - size * self.k * .95, size, bold, color)
            y -= size * self.k * lead
        return y

    def height(self, text, width, size, bold=False, lead=1.36):
        return len(self.lines(text, width, size, bold)) * size * self.k * lead

    def box(self, x, top, w, h, fill, stroke=None):
        if fill is not None:
            self.c.setFillColor(fill)
        self.c.setStrokeColor(stroke or fill)
        self.c.roundRect(x if self.rtl else W - x - w, top - h, w, h, 4, fill=int(fill is not None), stroke=1)

    def rule(self, left, right, y, color=LINE, w=.7):
        self.c.setStrokeColor(color)
        self.c.setLineWidth(w)
        if not self.rtl:
            left, right = W - right, W - left
        self.c.line(left, y, right, y)
        self.c.setLineWidth(.7)


def _draw(r, k):
    p, say = _Page(k, r["lang"]), WORDS[r["lang"]]
    p.c.setTitle(f"{r['title']}, {r['site']}")
    p.c.setAuthor("ניהול פרוטוקולים")
    gap = 11 * k
    # heading
    p.put(r["title"], RIGHT, p.y - 18 * k, 19, True, NAVY)
    if r.get("draft"):
        w = p.end(say["draft"], LEFT + 8, p.y - 16 * k, 11, True, ORANGE) + 16
        p.box(LEFT, p.y - 3 * k, w, 18 * k, None, ORANGE)
    small = 10.5
    while small > 7.5 and p.c.stringWidth(r["under"], FONT, small * k) > WIDE:
        small -= .25  # one line, also for a long name in English
    p.put(r["under"], RIGHT, p.y - 34 * k, small, color=GRAY)
    p.y -= 42 * k
    p.rule(LEFT, RIGHT, p.y, BLUE, 1.6)
    p.y = p.block(r["lead"], RIGHT, p.y - 8 * k, WIDE, 13.5, True) - 6 * k if r["lead"] else p.y - gap
    # the figures
    figs, sp = r["figures"], 9
    if figs:
        w = (WIDE - sp * (len(figs) - 1)) / len(figs)
        inner = w - 16
        h = 12 * k + max(p.height(f["name"], inner, 9.5) + p.height(f["value"], inner, 15, True) + p.height(f["note"], inner, 9) for f in figs)
        for i, f in enumerate(figs):
            right = RIGHT - i * (w + sp)
            p.box(right - w, p.y, w, h, PALE)
            y = p.block(f["name"], right - 8, p.y - 5 * k, inner, 9.5, color=GRAY)
            y = p.block(f["value"], right - 8, y, inner, 15, True, RED if f.get("bad") else NAVY)
            p.block(f["note"], right - 8, y, inner, 9, color=GRAY)
        p.y -= h + gap

    def head(text, right=RIGHT, y=None):
        p.put(text, right, (p.y if y is None else y) - 11.5 * k, 12.5, True, NAVY)
        return (p.y if y is None else y) - 17 * k

    # the skeleton
    if r["floors"]:
        p.y = head(r.get("floors_title") or say["floors"])
        for b in r["floors"]:
            if len(r["floors"]) > 1 or b["note"]:
                p.y = p.block(" · ".join(x for x in (b["label"], b["note"]) if x), RIGHT, p.y, WIDE, 9.5, True, GRAY)
            cells, sp = b["cells"], 3
            unit = (WIDE - sp * (len(cells) - 1)) / sum(1.9 if c["text"] else 1 for c in cells)
            size = 9.2 if unit > 44 else 8
            while size > 5 and any(p.c.stringWidth(x, FONT_BOLD, size * k) > unit * (1.9 if c["text"] else 1) - 8 for c in cells for x in c["name"].split()):
                size -= .3  # a word is never broken in the middle
            h = 8 * k + max(p.height(c["name"], unit * (1.9 if c["text"] else 1) - 8, size, True) + p.height(c["text"], unit * 1.9 - 8, size - .4) for c in cells)
            right = RIGHT
            for c in cells:
                w = unit * (1.9 if c["text"] else 1)
                fill, ink = {"done": (BLUE, white), "now": (white, ORANGE)}.get(c["state"], (IDLE, GRAY))
                p.box(right - w, p.y, w, h, fill, ORANGE if c["state"] == "now" else None)
                y = p.block(c["name"], right - 4, p.y - 3 * k, w - 8, size, True, ink)
                p.block(c["text"], right - 4, y, w - 8, size - .4, color=ink)
                right -= w + sp
            p.y -= h + 5 * k
        if r["note"]:
            p.y = p.block(r["note"], RIGHT, p.y, WIDE, 9.5, color=GRAY)
        p.y -= gap - 4 * k
    # what matters
    if r["items"]:
        p.y = head(say["items"])
        side = 108
        for it in r["items"]:
            p.rule(LEFT, RIGHT, p.y)
            top = p.y - 4 * k
            p.y = min(p.block(it["title"], RIGHT, top, side - 8, 10.8, True), p.block(it["text"], RIGHT - side, top, WIDE - side, 10.8)) - 4 * k
        p.y -= gap - 4 * k
    # money beside the month ahead; each takes the whole width when it stands alone
    both = bool(r["money"] and r["next"])
    col, top, ends = (WIDE - 24) / 2 if both else WIDE, p.y, [p.y]
    size = 10.4
    if r["money"]:
        y = head(r["money_title"], y=top)
        for row in r["money"]:
            p.rule(RIGHT - col, RIGHT, y, NAVY if row.get("total") else LINE)
            p.put(row["name"], RIGHT, y - 13 * k, size, bool(row.get("total")))
            p.end(row["value"], RIGHT - col, y - 13 * k, size, bool(row.get("total")))
            y -= 18 * k
        ends.append(p.block(r["money_note"], RIGHT, y - 1, col, 9.2, color=GRAY) if r["money_note"] else y)
    if r["next"]:
        right = LEFT + col
        y = head(say["next"], right, top)
        for row in r["next"]:
            p.rule(right - col, right, y)
            room = p.end(row["when"], right - col, y - 13 * k, size) + 10 if row["when"] else 0
            y = p.block(row["text"], right, y - 3.4 * k, col - room, size) - 1.5 * k
        ends.append(y)
    p.y = min(ends) - (gap if len(ends) > 1 else 0)
    if r["ask"]:
        h = p.height(r["ask"], WIDE - 20, 10.8) + 27 * k
        p.box(LEFT, p.y, WIDE, h, SAND)
        p.put(say["ask"], RIGHT - 10, p.y - 15 * k, 12.5, True, ORANGE)
        p.block(r["ask"], RIGHT - 10, p.y - 20 * k, WIDE - 20, 10.8)
        p.y -= h + gap
    foot = p.height(r["sources"], WIDE, 8.4)
    if p.y < foot + 30:
        return None
    p.rule(LEFT, RIGHT, foot + 28)
    p.block(r["sources"], RIGHT, foot + 24, WIDE, 8.4, color=GRAY)
    p.c.showPage()
    p.c.save()
    return p.buf.getvalue()


def build(r):
    """The page of r (lang "he" or "en", and the texts in it) as PDF bytes; TooLong when the texts do not fit in one page."""
    tasks_pdf._register_fonts()
    for k in SCALES:
        data = _draw(r, k)
        if data:
            return data
    raise TooLong(r["lang"])

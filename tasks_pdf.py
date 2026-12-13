"""A site's tasks as a PDF file (A4 landscape, Hebrew, right to left).

ReportLab draws text left to right and does not reorder Hebrew, so every cell is first broken into lines in
reading order (by the width of the words), and only then is each line put into display order with python-bidi.
Breaking after reordering would put the lines of a long cell in the wrong order.
"""
import io
import os
import re
from xml.sax.saxutils import escape

# the pure-Python algorithm also mirrors brackets: '(2)' stays '(2)' in a Hebrew line, not ')2('
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "fonts")
FONT, FONT_BOLD = "HebSans", "HebSans-Bold"
_fonts_ready = False

# Direction marks and other invisible characters: the font has no glyph for them and the order is set here.
_INVISIBLE = re.compile("[​-‏‪-‮⁦-⁩﻿]")

PAGE = landscape(A4)
MARGIN = 1 * cm
# Columns in reading order (right to left): key, title, width in cm. The widths add up to the page width.
COLUMNS = [("no", "מס'", 2.6), ("topic", "נושא", 3.6), ("text", "משימה", 11.5),
           ("people", "אחראי", 4.2), ("target", "יעד", 3.2), ("status", "סטטוס", 2.6)]
HEAD_BG = colors.HexColor("#5B2C91")
ZEBRA = colors.HexColor("#F4F1F8")
GRID = colors.HexColor("#C9C2D6")


def _register_fonts():
    global _fonts_ready
    if not _fonts_ready:
        pdfmetrics.registerFont(TTFont(FONT, os.path.join(FONT_DIR, "LiberationSans-Regular.ttf")))
        pdfmetrics.registerFont(TTFont(FONT_BOLD, os.path.join(FONT_DIR, "LiberationSans-Bold.ttf")))
        _fonts_ready = True


def _clean(text):
    return str(text or "").replace("\t", " ").replace("\r", "")


def _wrap(text, width, font, size):
    """Lines in reading order that each fit in width points. A word longer than a line is cut."""
    lines = []
    for para in _clean(text).split("\n"):
        words = para.split()
        if not words:
            continue
        line = ""
        for w in words:
            cand = f"{line} {w}" if line else w
            if pdfmetrics.stringWidth(cand, font, size) <= width:
                line = cand
                continue
            if line:
                lines.append(line)
            while pdfmetrics.stringWidth(w, font, size) > width and len(w) > 1:
                cut = len(w)
                while cut > 1 and pdfmetrics.stringWidth(w[:cut], font, size) > width:
                    cut -= 1
                lines.append(w[:cut])
                w = w[cut:]
            line = w
        if line:
            lines.append(line)
    return lines


def visual(text):
    """One line of mixed Hebrew/English/numbers in display order (paragraph direction right to left)."""
    # the marks are read here (a mark before '#12 · 01.11.26' keeps the number and date in order), then dropped
    return _INVISIBLE.sub("", get_display(_clean(text), base_dir="R"))


def _cell(text, width, style):
    lines = _wrap(text, width, style.fontName, style.fontSize)
    return Paragraph("<br/>".join(escape(visual(ln)) for ln in lines) or "&nbsp;", style)


def build_tasks_pdf(site_name, made_on, sections, summary="", doc_heading=None, label="משימות"):
    """sections: [(title, note, rows)], rows: dicts with the COLUMNS keys. Returns the PDF as bytes.
    Columns are laid out right to left, so the first column of COLUMNS is the rightmost one."""
    _register_fonts()
    body = ParagraphStyle("b", fontName=FONT, fontSize=8.5, leading=11, alignment=TA_RIGHT)
    head = ParagraphStyle("h", parent=body, fontName=FONT_BOLD, textColor=colors.white)
    title = ParagraphStyle("t", parent=body, fontName=FONT_BOLD, fontSize=17, leading=22)
    sub = ParagraphStyle("s", parent=body, fontSize=10, leading=14, textColor=colors.HexColor("#555555"))
    sec = ParagraphStyle("sec", parent=body, fontName=FONT_BOLD, fontSize=12.5, leading=16,
                         textColor=HEAD_BG, spaceBefore=10, spaceAfter=4)
    empty = ParagraphStyle("e", parent=body, alignment=TA_CENTER, textColor=colors.HexColor("#777777"))

    cols = list(reversed(COLUMNS))  # drawn left to right
    widths = [w * cm for _, _, w in cols]
    pad = 4

    story = [Paragraph(escape(visual(doc_heading or f"משימות האתר – {site_name}")), title),
             Paragraph(escape(visual(f"הופק {made_on}")), sub)]
    if summary:
        story.append(Paragraph(escape(visual(summary)), sub))
    story.append(Spacer(1, 6))
    for sec_title, note, rows in sections:
        heading = [Paragraph(escape(visual(f"{sec_title} ({len(rows)})")), sec)]
        if note:
            heading.append(Paragraph(escape(visual(note)), sub))
        if not rows:
            story.append(KeepTogether(heading + [Paragraph(escape(visual("אין")), empty)]))
            continue
        data = [[_cell(label, w - 2 * pad, head) for (_, label, _), w in zip(cols, widths)]]
        for r in rows:
            data.append([_cell(r.get(key, ""), w - 2 * pad, body) for (key, _, _), w in zip(cols, widths)])
        table = Table(data, colWidths=widths, repeatRows=1, hAlign="RIGHT")
        style = [("BACKGROUND", (0, 0), (-1, 0), HEAD_BG),
                 ("GRID", (0, 0), (-1, -1), 0.4, GRID),
                 ("VALIGN", (0, 0), (-1, -1), "TOP"),
                 ("LEFTPADDING", (0, 0), (-1, -1), pad), ("RIGHTPADDING", (0, 0), (-1, -1), pad),
                 ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        style += [("BACKGROUND", (0, i), (-1, i), ZEBRA) for i in range(2, len(data), 2)]
        table.setStyle(TableStyle(style))
        story.append(KeepTogether(heading))  # the heading never stays alone at the bottom of a page
        story.append(table)

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 8)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawRightString(PAGE[0] - MARGIN, 0.55 * cm, visual(f"{site_name} · {label} · הופק {made_on}"))
        canvas.drawString(MARGIN, 0.55 * cm, visual(f"עמוד {doc.page}"))
        canvas.restoreState()

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=PAGE, leftMargin=MARGIN, rightMargin=MARGIN,
                            topMargin=MARGIN, bottomMargin=MARGIN, title=doc_heading or f"משימות - {site_name}",
                            author="ניהול פרוטוקולים")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()

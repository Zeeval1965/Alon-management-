"""A check document as an A4 PDF: a table of what does not agree, and for each item what is written where, the cuttings, the
question and a place for the answer. Hebrew lines are broken and turned as in tasks_pdf."""
import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.platypus import CondPageBreak, Image, KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

import tasks_pdf as T

NAVY, LINE, PALE, ASK = (colors.HexColor(x) for x in ("#1F3A4D", "#C9D2D8", "#EEF4F6", "#FFF3CF"))
WIDE = A4[0] - 2.4 * cm - 12
TALL, MANY_TALL = 9 * cm, 4.6 * cm  # the most a picture takes of the page, and when an item has many


def _styles():
    T._register_fonts()
    b = ParagraphStyle("b", fontName=T.FONT, fontSize=9.5, leading=13, alignment=TA_RIGHT)
    s = lambda name, **k: ParagraphStyle(name, parent=b, **k)
    return {"b": b, "small": s("small", fontSize=8, leading=10.5, textColor=colors.HexColor("#51606A")), "strong": s("strong", fontName=T.FONT_BOLD),
            "white": s("white", fontName=T.FONT_BOLD, textColor=colors.white, fontSize=11, leading=15), "h1": s("h1", fontName=T.FONT_BOLD, fontSize=17, leading=23, textColor=NAVY),
            "h2": s("h2", fontName=T.FONT_BOLD, fontSize=12.5, leading=17, textColor=NAVY)}


def _p(text, style, width=WIDE):
    return Paragraph("<br/>".join(escape(T.visual(x)) for x in T._wrap(text, width, style.fontName, style.fontSize)) or "&nbsp;", style)


def _table(rows, widths, st, head=False, tall_last=False):
    """rows in reading order, the first cell on the right."""
    body = [[_p(x, st["white"] if head and n == 0 else st["strong"] if k == 0 and not head else st["b"], w - 12) for k, (x, w) in enumerate(zip(r, widths))][::-1] for n, r in enumerate(rows)]
    t = Table(body, colWidths=widths[::-1], repeatRows=int(head), hAlign="RIGHT")
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), .5, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)] + ([("BACKGROUND", (0, 0), (-1, 0), NAVY)] if head else [("BACKGROUND", (-1, 0), (-1, -1), PALE)])
                          + ([("BOTTOMPADDING", (0, 0), (-1, 0), 22)] if tall_last else [])))
    return t


def _band(text, style, color):
    return Table([[_p(text, style, WIDE - 14)]], colWidths=[WIDE], hAlign="RIGHT", style=[("BACKGROUND", (0, 0), (-1, -1), color), ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)])


def _small(path, wide):
    """The picture at what a printer needs (about 220 dots to an inch), so that a long document can still go by mail."""
    from PIL import Image as Picture
    out = io.BytesIO()
    with Picture.open(path) as im:
        w = min(int(wide / 72 * 220), im.width)
        im.resize((w, max(int(im.height * w / im.width), 1)), Picture.LANCZOS).save(out, "JPEG", quality=68, optimize=True)
    out.seek(0)
    return out


def _pictures(cuts, st):
    """Rows of pictures: a strip, such as a row of a table, takes the whole width, the others stand in twos."""
    import os
    cuts = [c for c in cuts if os.path.exists(c[0]) and c[1] and c[2]]
    strips, rest, out = [c for c in cuts if c[1] > c[2] * 3.2], [c for c in cuts if c[1] <= c[2] * 3.2], []
    tall = TALL if len(rest) <= 2 else MANY_TALL
    for group in [[c] for c in strips] + [rest[k:k + 2] for k in range(0, len(rest), 2)]:
        w = WIDE / len(group)
        cells = []
        for path, pw, ph, caption in group:
            most = WIDE * .62 if group[0] in strips else w - 12
            k = min(most / pw, tall / ph)
            cells.append([Image(_small(path, pw * k), pw * k, ph * k), Spacer(1, 3), _p(caption, st["small"], w - 14)])
        out.append(Table([cells[::-1]], colWidths=[w] * len(group), hAlign="RIGHT", style=[("BOX", (n, 0), (n, 0), .5, LINE) for n in range(len(group))] +
                      [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5)], spaceAfter=5))
    return out


def build(title, site, to, checked, against, items, day, draft=True):
    st = _styles()
    head = [["אתר", site], ["נמען", to or "לא נקבע"], ["המסמך שנבדק", checked]] + ([["מול התוכניות", "\n".join(against)]] if against else []) + [["תאריך", day]] + ([["מצב", "טיוטה. עוד לא סומן כנשלח"]] if draft else [])
    story = [_p("מסמך בדיקה: " + title, st["h1"]), Spacer(1, 6), _table(head, [WIDE * .2, WIDE * .8], st), Spacer(1, 10),
             _p("נמצאו נתונים שאינם תואמים זה לזה. נבקש תשובה לכל סעיף לפני הזמנה וביצוע.", st["b"]), Spacer(1, 8), _p("הסעיפים לבירור", st["h2"]), Spacer(1, 4),
             _table([["מס'", "סעיף", "מה לברר"]] + [[str(n), i["title"], i["question"]] for n, i in enumerate(items, 1)], [WIDE * .08, WIDE * .42, WIDE * .5], st, head=True), Spacer(1, 16)]
    for n, i in enumerate(items, 1):
        top = [_band(f"{n}. {i['title']}", st["white"], NAVY), Spacer(1, 5)]
        if i["facts"]:
            top += [_table([["המקור", "מה כתוב בו"]] + [list(x) for x in i["facts"]], [WIDE * .34, WIDE * .66], st, head=True), Spacer(1, 5)]
        if i["question"]:
            top += [_band("לבירור: " + i["question"], st["strong"], ASK), Spacer(1, 6)]
        pics = _pictures(i["cuts"], st)
        answer = [_table([["תשובה", ""], ["שם ותאריך", ""]], [WIDE * .2, WIDE * .8], st, tall_last=True)]
        answer[0].spaceAfter = 16  # and not a spacer: one that does not fit would leave an empty page
        if len(pics) > 2:  # begins at the top of a page, and its answer is never left on a page of its own
            story += [CondPageBreak(24 * cm), KeepTogether(top + pics[:1]), *pics[1:-1], KeepTogether(pics[-1:] + answer)]
        else:
            story.append(KeepTogether(top + pics + answer))

    def foot(canvas, doc):
        canvas.saveState()
        canvas.setFont(T.FONT, 8)
        canvas.setFillColor(colors.HexColor("#666677"))
        canvas.drawRightString(A4[0] - 1.2 * cm, .7 * cm, T.visual(f"מסמך בדיקה: {title} · {day}"[:110]))
        canvas.drawString(1.2 * cm, .7 * cm, T.visual(f"עמוד {doc.page}"))
        canvas.restoreState()
    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=1.2 * cm, rightMargin=1.2 * cm, topMargin=1.1 * cm, bottomMargin=1.3 * cm, title="מסמך בדיקה: " + title,
                      author=site).build(story, onFirstPage=foot, onLaterPages=foot)
    return out.getvalue()

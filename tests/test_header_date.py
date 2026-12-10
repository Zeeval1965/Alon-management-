"""A protocol whose date is printed alone at the top of its first page (e.g. MASA: '27/10/25' under the title,
with no 'תאריך הפגישה' label) gets that date; target dates inside the table are never taken for it."""
import io
import os
import tempfile
import unittest

import protocol_parser as P


def _pdf(pages):
    """pages: [(header lines above the table, table top from the page top in points, rows)]."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    for header, top, rows in pages:
        y = h - 40
        for line in header:
            c.drawString(60, y, line)
            y -= 18
        t = Table([["target", "assignee", "task", "topic", "#"]] + rows, colWidths=[80, 80, 200, 80, 30])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
        _w, th = t.wrapOn(c, w, h)
        t.drawOn(c, 40, h - top - th)
        c.showPage()
    c.save()
    return buf.getvalue()


class HeaderDateTests(unittest.TestCase):
    def rows(self, pages):
        f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
        f.write(_pdf(pages))
        f.close()
        self.addCleanup(os.remove, f.name)
        return P.extract_rows(f.name)

    def test_date_alone_above_the_table_is_the_meeting_date(self):
        rows = self.rows([(["MASA status report", "27/10/25", "distribution: a, b"], 220,
                           [["15.12.26", "dani", "seal the roof", "roof", "1"]])])
        self.assertEqual([r["meeting_date"] for r in rows], ["27.10.25"])

    def test_dotted_and_long_years_are_read(self):
        rows = self.rows([(["status 03.11.2025"], 200, [["", "dani", "paint", "walls", "1"]])])
        self.assertEqual(rows[0]["meeting_date"], "03.11.25")

    def test_a_target_date_in_the_table_is_not_the_meeting_date(self):
        rows = self.rows([(["MASA status report"], 200, [["15.12.26", "dani", "seal the roof", "roof", "1"]])])
        self.assertIsNone(rows[0]["meeting_date"])

    def test_continuation_page_keeps_the_first_date(self):
        rows = self.rows([(["MASA", "27/10/25"], 220, [["", "dani", "seal the roof", "roof", "1"]]),
                          (["printed 01/01/26"], 30, [["", "yossi", "paint", "walls", "2"]])])
        self.assertEqual([r["meeting_date"] for r in rows], ["27.10.25", "27.10.25"])

    def test_a_second_protocol_in_the_same_file_gets_its_own_date(self):
        rows = self.rows([(["MASA", "27/10/25"], 220, [["", "dani", "seal the roof", "roof", "1"]]),
                          (["MASA", "03/11/25", "distribution"], 300, [["", "yossi", "paint", "walls", "1"]])])
        self.assertEqual([r["meeting_date"] for r in rows], ["27.10.25", "03.11.25"])


if __name__ == "__main__":
    unittest.main()

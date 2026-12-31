"""Pictures of a protocol: a picture on a page with no new rows belongs to the last row of the page before,
and the gallery lists the newest protocol first, with the picture count of each recent protocol."""
import io
import os
import tempfile
import unittest

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py
import protocol_parser as P


def _pdf_with_picture_on_second_page(path):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    from PIL import Image

    c = canvas.Canvas(path, pagesize=A4)
    w, h = A4
    t = Table([["target", "assignee", "task", "topic", "#"], ["15.12.26", "dani", "seal the roof", "roof", "1"]],
              colWidths=[80, 80, 200, 80, 30])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
    t.wrapOn(c, w, h)
    t.drawOn(c, 40, h - 200)
    c.showPage()
    img = Image.new("RGB", (200, 150), (200, 30, 30))
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    c.drawImage(ImageReader(buf), 100, h - 400, width=200, height=150)
    c.showPage()
    c.save()


class PictureOnNextPageTests(unittest.TestCase):
    def test_picture_on_a_page_without_rows_goes_to_the_last_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = os.path.join(tmp, "p.pdf")
            _pdf_with_picture_on_second_page(pdf)
            rows = P.extract_rows(pdf, image_dir=os.path.join(tmp, "img"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0]["images"]), 1)


class GalleryOrderTests(AppTestCase):
    def test_newest_protocol_first_and_counts_per_protocol(self):
        with A.app.app_context():
            d = A.db()
            ids = {}
            for day in ("2026-11-15", "2026-12-06"):
                mid = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                                (day,)).lastrowid
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,'איטום','x','פתוחה')",
                                (day,)).lastrowid
                d.execute("INSERT INTO task_images(task_id, meeting_id, site_id, file, topic) VALUES (?,?,1,?,'איטום')",
                          (tid, mid, ("a" if day.endswith("15") else "b") * 16 + ".png"))
                ids[day] = mid
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-12-13','published')")
            d.commit()
        html = self.login("sup@test").get("/sites/1/images").get_data(as_text=True)
        self.assertLess(html.index("b" * 16), html.index("a" * 16))
        self.assertIn("06.12.26 (1)</option>", html)
        self.assertIn("<bdi>06.12.26</bdi><small><bdi>תמונה אחת</bdi></small>", html)
        # a protocol without pictures takes no place above them: it is in a closed list after the last picture
        self.assertNotIn("13.12.26 (0)", html)
        self.assertIn("פרוטוקולים בלי תמונות שמורות (1)", html)
        self.assertGreater(html.index('<a href="/meetings/3/view">13.12.26</a>'), html.index("a" * 16))
        self.assertIn('id="viewer"', html)
        one = self.login("sup@test").get(f"/sites/1/images?meeting={ids['2026-12-06']}").get_data(as_text=True)
        self.assertIn("b" * 16, one)
        self.assertNotIn("a" * 16, one)
        self.assertIn("לכל התמונות", one)

    def test_site_without_pictures_says_so(self):
        html = self.login("sup@test").get("/sites/1/images").get_data(as_text=True)
        self.assertIn("עוד לא נשמרו תמונות", html)

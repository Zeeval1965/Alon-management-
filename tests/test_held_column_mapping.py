"""Mapping the columns of a held file whose table was not read: scan, guess, preview, take in, remember."""
import io
import os
import tempfile

from test_app import AppTestCase
import app as A
import protocol_parser as P
A.app.config["WTF_CSRF_ENABLED"] = False

ROWS = [["date", "responsible", "description", "area"],
        ["20/12/26", "dani", "seal the roof of building two", "roof"],
        ["", "", "and check the drains after rain", ""],
        ["25/12/26", "avi", "order the main electric board", "power"],
        ["01/01/27", "moshe", "pour the first floor slab", "concrete"]]


def pdf(rows=ROWS, grid=False, text=True):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    if text:
        c.drawString(60, h - 40, "Weekly site meeting")
        c.drawString(60, h - 58, "13/12/26")
        t = Table(rows, colWidths=[80, 80, 220, 80])
        if grid:
            t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
        _w, th = t.wrapOn(c, w, h)
        t.drawOn(c, 40, h - 200 - th)
    else:
        c.rect(50, 50, 300, 300, fill=1)  # a scan: a picture, no text
    c.save()
    return buf.getvalue()


def tmp(data):
    f = tempfile.NamedTemporaryFile(suffix=".pdf", delete=False)
    f.write(data)
    f.close()
    return f.name


class ScanTests(AppTestCase):
    def test_borderless_table_is_found_and_guessed(self):
        path = tmp(pdf())
        try:
            scan = P.scan_tables(path)
            t = scan["tables"][0]
            self.assertEqual(4, t["columns"])
            self.assertEqual(["target", "assignee", "task", ""], t["guess"])
            rows = P.extract_mapped(path, t["guess"], t["strategy"], header=t["sample"][0])
            self.assertEqual(3, len(rows))  # the header skipped, the wrapped line joined to its task
            self.assertIn("check the drains", rows[0]["task"])
            self.assertEqual(["1", "2", "3"], [r["number"] for r in rows])
            self.assertEqual("13.12.26", rows[0]["meeting_date"])
        finally:
            os.unlink(path)

    def test_hebrew_header_labels_are_guessed(self):
        self.assertEqual(["number", "task", "assignee", "target"],
                         P.guess_columns(["מס'", "תיאור", "אחראי", "תאריך"], [["1", "x", "y", "1.1.26"]]))

    def test_number_column_keeps_numbers_and_joins_wrapped_rows(self):
        rows = [["#", "task", "who"], ["1", "first task here", "dani"], ["", "goes on and on to the end", ""], ["2", "second", "avi"]]
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        from reportlab.platypus import Table, TableStyle
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=A4)
        t = Table(rows, colWidths=[30, 200, 80])
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
        t.wrapOn(c, *A4)
        t.drawOn(c, 40, 500)
        c.save()
        path = tmp(buf.getvalue())
        try:
            got = P.extract_mapped(path, ["number", "task", "assignee"], "lines")
            self.assertEqual([("1", "first task here goes on and on to the end", "dani"), ("2", "second", "avi")],
                             [(r["number"], r["task"], r["assignee"]) for r in got])
        finally:
            os.unlink(path)

    def test_scanned_file_has_no_text(self):
        path = tmp(pdf(text=False))
        try:
            self.assertEqual({"has_text": False, "tables": []}, P.scan_tables(path))
        finally:
            os.unlink(path)


class MappingScreenTests(AppTestCase):
    def _held(self, data=None, name="weekly 13.12.26.pdf"):
        with A.app.app_context():
            rid = A._save_review({"subject": "s", "message_id": name}, 1, "ביצוע", "לא נמצאו שורות בקובץ",
                                 name, data or pdf())
            A.db().commit()
        return rid

    def _q(self, sql, *a):
        with A.app.app_context():
            return [tuple(r) for r in A.db().execute(sql, a).fetchall()]

    def test_page_shows_guess_and_preview(self):
        rid = self._held()
        html = self.login("sup@test").get(f"/review/{rid}/columns").get_data(as_text=True)
        self.assertIn("נמצאה טבלה: 4 עמודות", html)
        self.assertIn('value="task" selected', html)
        self.assertIn("seal the roof of building two", html)

    def test_take_in_creates_draft_and_remembers_mapping(self):
        rid = self._held()
        c = self.login("sup@test")
        resp = c.post(f"/review/{rid}/columns", data={"table": "0", "col_0": "target", "col_1": "assignee",
                                                     "col_2": "task", "col_3": "topic", "header": "1",
                                                     "remember": "1", "go": "1"})
        self.assertIn("/meetings/", resp.headers.get("Location", ""))
        self.assertEqual([("טופל",)], self._q("SELECT status FROM mail_review WHERE id=?", rid))
        staged = self._q("SELECT staged_rows FROM meetings WHERE site_id=1 AND status!='published' ORDER BY id DESC LIMIT 1")
        rows = A.json.loads(staged[0][0])
        self.assertEqual(3, len(rows))
        self.assertEqual("roof", rows[0]["topic"])
        self.assertEqual(1, len(self._q("SELECT id FROM column_templates WHERE site_id=1")))
        # the next file of the same shape on this site is read by itself, with no screen
        with A.app.app_context():
            ids = A._ingest_pdf(1, pdf(), "weekly copy.pdf", kind="ביצוע", mode="keep_both")
            A.db().commit()
        self.assertTrue(ids)

    def test_preview_post_does_not_take_in(self):
        rid = self._held()
        before = self._q("SELECT COUNT(*) FROM meetings")
        self.login("sup@test").post(f"/review/{rid}/columns", data={"table": "0", "col_0": "", "col_1": "",
                                                                   "col_2": "task", "col_3": ""})
        self.assertEqual(before, self._q("SELECT COUNT(*) FROM meetings"))
        self.assertEqual([("ממתין",)], self._q("SELECT status FROM mail_review WHERE id=?", rid))

    def test_scanned_file_is_explained(self):
        rid = self._held(pdf(text=False))
        html = self.login("sup@test").get(f"/review/{rid}/columns").get_data(as_text=True)
        self.assertIn("שמור כתמונות", html)

    def test_other_site_supervisor_gets_403(self):
        with A.app.app_context():
            sid = A.db().execute("INSERT INTO sites(name) VALUES ('אחר')").lastrowid
            rid = A._save_review({"subject": "s"}, sid, "ביצוע", "לא נמצאו שורות בקובץ", "x.pdf", pdf())
            A.db().commit()
        c = self.login("sup@test")
        self.assertEqual(403, c.get(f"/review/{rid}/columns").status_code)
        self.assertEqual(403, c.post(f"/review/{rid}/columns", data={"go": "1"}).status_code)

    def test_desk_offers_mapping(self):
        self._held()
        html = self.login("sup@test").get("/sites/1/protocol-desk").get_data(as_text=True)
        self.assertIn("מיפוי עמודות", html)

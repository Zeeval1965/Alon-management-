"""The read-only check before a bulk catch-up: each held file is told apart (identical, updated version,
separate meeting) against the protocols of its date, with what would happen to the tasks, and nothing changes."""
import io

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def pdf(rows):
    """A one-protocol PDF in the layout the reader knows (as test_app.multi_protocol_pdf)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.drawString(60, h - 40, "MASA status report")
    c.drawString(60, h - 58, "27/11/25")
    t = Table([["target", "assignee", "task", "topic", "#"]] + rows, colWidths=[80, 80, 200, 80, 30])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
    _w, th = t.wrapOn(c, w, h)
    t.drawOn(c, 40, h - 300 - th)
    c.save()
    return buf.getvalue()


class CatchUpCheckTests(AppTestCase):
    def _meeting(self, rows, status="published"):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                                 "VALUES (1, 'ביצוע', 'old.pdf', ?, '2025-11-27', ?)",
                                 (A.json.dumps(rows, ensure_ascii=False), status)).lastrowid
            A.db().commit()
        return mid

    def _held(self, name="סיכום 27.11.25.pdf"):
        with A.app.app_context():
            rows = [["01.12.25", "dani", "seal the roof of building two", "roof", "1"], ["05.12.25", "avi", "order the main electric board now", "power", "2"]]
            rid = A._save_review({"subject": "s", "message_id": name}, 1, "ביצוע", "כבר יש סיכום אחר לאותו תאריך (ייתכן עדכון)",
                                 name, pdf(rows))
            A.db().commit()
        return rid

    def _state(self):
        with A.app.app_context():
            d = A.db()
            return [tuple(r) for r in d.execute("SELECT id, status FROM mail_review").fetchall()] + \
                   [tuple(r) for r in d.execute("SELECT id, status, staged_rows FROM meetings").fetchall()] + \
                   [d.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]]

    def test_report_tells_files_apart_and_changes_nothing(self):
        self._meeting([{"task": "תיאום פגישה עם הדיירים", "topic": "דיירים"}])
        self._held()
        before = self._state()
        c = self.login("sup@test")
        html = c.get("/sites/1/catch-up-check").get_data(as_text=True)
        self.assertIn("פגישה נפרדת באותו יום", html)
        self.assertIn("חדשות", html)
        self.assertEqual(before, self._state())

    def test_identical_rows_are_reported_as_already_in(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM meetings")
            A.db().commit()
        rid = self._held()
        with A.app.app_context():
            path = A.upload_file(A.db().execute("SELECT file_path FROM mail_review WHERE id=?", (rid,)).fetchone()[0])
            rows = A.extract_rows(path, image_dir=None)
            for r in rows:
                r["meeting_date"] = "27.11.25"
        self._meeting(rows)
        html = self.login("sup@test").get("/sites/1/catch-up-check").get_data(as_text=True)
        self.assertIn("זהה לסיכום שכבר במערכת", html)

    def test_other_site_supervisor_cannot_open(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אחר')")
            A.db().commit()
        self.assertEqual(403, self.login("sup@test").get("/sites/2/catch-up-check").status_code)

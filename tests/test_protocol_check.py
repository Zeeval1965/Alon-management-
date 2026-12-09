"""'Open and check': one screen to check a protocol draft before publishing (date, title, PDF, per-row tags)."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def one_row(day="01.12.26", task="יציקת תקרה קומה א"):
    return {"number": "1", "topic": "שלד", "task": task, "assignee": "קבלן", "target": "15.12.26", "meeting_date": day}


class IngestStub:
    """Replaces the PDF reader with fixed rows for the duration of a test."""

    def __init__(self, test, rows):
        self.saved = A.extract_rows
        A.extract_rows = lambda *a, **k: [dict(r) for r in rows]
        test.addCleanup(self.restore)

    def restore(self):
        A.extract_rows = self.saved


class ProtocolTitleTests(AppTestCase):
    def _ingest(self, meta):
        IngestStub(self, [one_row()])
        with A.app.app_context():
            ids = A._ingest_pdf(1, b"%PDF-1.4", "a.pdf", meta=meta, mode="keep_both")
            A.db().commit()
        return ids[0]

    def test_mail_subject_becomes_the_title(self):
        mid = self._ingest({"subject": "סיכום פגישה שבועית", "message_id": "m1", "received": "", "sender": ""})
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "סיכום פגישה שבועית")

    def test_without_subject_the_file_name_is_the_title(self):
        mid = self._ingest(None)
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "a")

    def test_protocols_page_shows_the_title(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, title) "
                           "VALUES (1, 'ביצוע', 'x.pdf', '[]', '2026-12-01', 'כותרת בדיקה')")
            A.db().commit()
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("כותרת בדיקה", html)

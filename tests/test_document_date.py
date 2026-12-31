"""A file whose name says one date and whose document says another: when the document's date is clear the app takes it by
itself, also for a file already waiting (user, 31.12.2026: 'תבחר לו אתה תאריך'). Unclear ones still ask."""
import io
import json
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

NAME = "הלל הזקן 14 - סיכום פגישה שבועית -  22.12.2026.pdf"


class DocumentDateTests(AppTestCase):
    def setUp(self):
        super().setUp()
        class Day(A.dt.date):
            @classmethod
            def today(cls):
                return cls(2026, 12, 31)
        p = mock.patch.object(A.dt, "date", Day)
        p.start()
        self.addCleanup(p.stop)

    def rows(self, *days):
        return mock.patch.object(A, "extract_rows", side_effect=lambda *a, **k: [
            {"number": str(i), "topic": "איטום", "task": "איטום מרתף", "assignee": "", "target": "", "meeting_date": d} for i, d in enumerate(days, 1)])

    def upload(self, *days, name=NAME):
        with self.rows(*days):
            self.login("sup@test").post("/sites/1/meetings/new", data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4"), name)},
                                        content_type="multipart/form-data")

    def q(self, sql, args=()):
        with A.app.app_context():
            out = A.db().execute(sql, args).fetchall()
            A.db().commit()
            return out

    def work(self, *days):
        with self.rows(*days):
            A.run_intake_jobs()

    def test_clear_document_date_is_taken(self):
        self.upload("29.12.26", "29.12.26")
        m = self.q("SELECT meeting_date, status, title, date_confirmed FROM meetings")
        self.assertEqual([tuple(x) for x in m], [("2026-12-29", "draft", NAME[:-4].replace("22.12.2026", "29.12.2026"), 1)])
        self.assertEqual(self.q("SELECT 1 FROM mail_review"), [])

    def test_unclear_dates_still_ask(self):
        self.q("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-12-16','published')")
        for days in (("29.12.26", "24.12.26"), ("05.01.27",), ("01.09.26",), ("16.12.26",)):
            self.q("DELETE FROM mail_review")
            self.upload(*days)
            self.assertEqual(len(self.q("SELECT 1 FROM mail_review WHERE status='ממתין'")), 1, days)
        self.assertEqual(self.q("SELECT 1 FROM meetings WHERE status='draft'"), [])

    def held(self):
        with A.app.app_context():
            A._save_review({}, 1, "ביצוע", "התאריך בשם הקובץ (22.12.26) שונה", NAME, b"%PDF-1.4",
                           date_options=[("22.12.26", "לפי שם הקובץ"), ("29.12.26", "מתוך הקובץ")])
            A.db().commit()

    def test_waiting_file_is_settled_once(self):
        self.held()
        self.held()  # uploaded twice: one draft, and the copy is closed
        self.work("29.12.26")
        self.work("29.12.26")
        self.assertEqual([x[0] for x in self.q("SELECT meeting_date FROM meetings")], ["2026-12-29"])
        self.assertEqual(self.q("SELECT 1 FROM mail_review WHERE status='ממתין'"), [])

    def test_file_the_person_already_chose_for_is_not_doubled(self):
        self.upload("29.12.26")
        self.held()
        self.work("29.12.26")
        self.assertEqual(len(self.q("SELECT 1 FROM meetings")), 1)

    def draft(self, status="draft"):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, title, meeting_date, status, staged_rows) VALUES (1,'ביצוע',?,?,?,?,?)",
                                 (NAME, NAME[:-4], "2026-12-22", status, json.dumps([{"task": "א", "meeting_date": "22.12.26", "decided": True}]))).lastrowid
            A.keep_original_pdf(1, mid, b"%PDF-1.4")
            A.db().commit()

    def test_draft_taken_in_under_the_names_date_moves_and_keeps_its_decisions(self):
        self.draft()
        self.work("29.12.26")
        m = self.q("SELECT * FROM meetings")[0]
        self.assertEqual((m["meeting_date"], json.loads(m["staged_rows"])), ("2026-12-29", [{"task": "א", "meeting_date": "29.12.26", "decided": True}]))
        self.q("UPDATE meetings SET meeting_date='2026-12-22'")  # a later choice of the person stays
        self.work("29.12.26")
        self.assertEqual(self.q("SELECT meeting_date FROM meetings")[0][0], "2026-12-22")

    def test_published_or_truly_of_the_22nd_is_not_touched(self):
        self.draft("published")
        self.work("29.12.26")
        self.q("UPDATE meetings SET status='draft'")
        self.work("22.12.26")
        self.assertEqual(self.q("SELECT meeting_date FROM meetings")[0][0], "2026-12-22")

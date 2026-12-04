"""One set of intake rules for every path: the site's mail keyword decides the site, a mail that matches two
sites is never guessed, a mail from a known site without a PDF is kept for the admin, a manual upload of a
weekly summary is stored as 'ביצוע' like the mail path, and a manual upload of a date already taken goes to
review. The Gmail dry-run page reads the same keywords from the database."""
import io
import os
from unittest import mock

from test_app import AppTestCase
from test_mail_intake_end_to_end import FakeMailbox, _mail, ROW
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class IntakeRulesTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE sites SET mail_keyword='הלל הזקן' WHERE id=1")
            d.execute("INSERT INTO mail_senders(email) VALUES ('supervisor@test')")
            d.commit()
            self.site_name = d.execute("SELECT name FROM sites WHERE id=1").fetchone()["name"]

    def _run(self, messages):
        env = {"GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}
        with mock.patch.dict(os.environ, env), \
             mock.patch("imaplib.IMAP4_SSL", return_value=FakeMailbox(messages)), \
             mock.patch.object(A, "extract_rows", return_value=[dict(ROW)]):
            with A.app.app_context():
                return A.mail_poll_once()

    def _rows(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchall()

    def test_subject_matching_two_sites_goes_to_review_not_guessed(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name, mail_keyword) VALUES ('אתר שני', 'הזקן')")
            A.db().commit()
        result = self._run([_mail("<two@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית")])
        self.assertIn("יותר מאתר אחד", result["items"][0]["status"])
        reasons = [r["reason"] for r in self._rows("SELECT reason FROM mail_review")]
        self.assertEqual(reasons, ["יותר מאתר אחד מתאים לנושא"])
        self.assertEqual(self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1")[0]["n"], 0)

    def test_known_site_mail_without_pdf_is_kept_for_review(self):
        result = self._run([_mail("<nopdf@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית", pdf=False)])
        self.assertIn("נשמר לבדיקה", result["items"][0]["status"])
        rows = self._rows("SELECT reason, site_id, filename FROM mail_review")
        self.assertEqual([r["reason"] for r in rows], ["מייל בלי קובץ PDF מצורף"])
        self.assertEqual(rows[0]["site_id"], 1)

    def test_manual_weekly_upload_is_stored_as_execution_like_the_mail_path(self):
        c = self.login("admin@test")
        with mock.patch.object(A, "extract_rows", return_value=[dict(ROW)]):
            c.post("/sites/1/meetings/new",
                   data={"kind": "שבועית", "file": (io.BytesIO(b"%PDF-1.4 fake"), "protocol.pdf")},
                   content_type="multipart/form-data")
        kinds = [r["kind"] for r in self._rows("SELECT kind FROM meetings WHERE site_id=1 AND source_name='protocol.pdf'")]
        self.assertEqual(kinds, ["ביצוע"])

    def test_manual_upload_of_a_date_already_taken_goes_to_review(self):
        c = self.login("admin@test")
        for _ in range(2):
            with mock.patch.object(A, "extract_rows", return_value=[dict(ROW)]):
                c.post("/sites/1/meetings/new",
                       data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4 fake"), "protocol.pdf")},
                       content_type="multipart/form-data")
        meetings = self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1 AND source_name='protocol.pdf'")
        self.assertEqual(meetings[0]["n"], 1)
        self.assertEqual(len(self._rows("SELECT id FROM mail_review")), 1)

    def test_gmail_page_routes_with_the_site_name_and_keyword_from_the_database(self):
        c = self.login("admin@test")
        with mock.patch("gmail_reader.scan_for_sites", return_value=[]) as scan:
            c.get("/gmail-check")
        phrases = scan.call_args[0][0]
        self.assertEqual(phrases.get(self.site_name), [self.site_name, "הלל הזקן"])

    def test_site_name_in_subject_routes_the_mail_without_a_keyword(self):
        with A.app.app_context():
            A.db().execute("UPDATE sites SET mail_keyword=NULL WHERE id=1")
            A.db().commit()
        result = self._run([_mail("<byname@t>", "supervisor@test", f"{self.site_name} - סיכום פגישה שבועית 01.12.2026")])
        self.assertIn("נקלטו", result["items"][0]["status"])
        self.assertEqual(self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1")[0]["n"], 1)

    def test_dry_run_router_takes_name_or_keyword(self):
        import gmail_reader
        phrases = {"הלל הזקן 14": ["הלל הזקן 14", "הלל הזקן"], "בית העמודים": ["בית העמודים"]}
        self.assertEqual(gmail_reader.route_subject("בית העמודים : סיכום פגישה שבועית", phrases), "בית העמודים")
        self.assertEqual(gmail_reader.route_subject("הלל  הזקן - סיכום", phrases), "הלל הזקן 14")
        self.assertIsNone(gmail_reader.route_subject("נושא אחר", phrases))

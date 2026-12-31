"""Every incoming protocol mail is handled by the rules: sender, site, kind, attachment, and the
original file kept. The mailbox is simulated; the PDF reader is replaced by fixed rows."""
import os
import re
from email import message_from_bytes
from email.message import EmailMessage
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

ROW = {"number": "1", "topic": "חשמל", "task": "להשלים לוח חשמל בקומה 2", "assignee": "",
       "target": "", "meeting_date": "01.12.26"}


def _mail(msg_id, sender, subject, pdf=True):
    m = EmailMessage()
    m["Message-ID"] = msg_id
    m["From"] = sender
    m["To"] = "office@test"
    m["Subject"] = subject
    m.set_content("גוף ההודעה")
    if pdf:
        m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="protocol.pdf")
    return m.as_bytes()


class FakeMailbox:
    def __init__(self, messages):
        self.messages = messages

    def login(self, *_):
        return "OK", [b""]

    def select(self, *_):
        return "OK", [b""]

    def search(self, *_):
        return None, [str(i + 1).encode() for i in range(len(self.messages))]

    def fetch(self, num, what):
        """One section of a message, as an IMAP server gives it: HEADER, n.MIME or n."""
        raw = self.messages[int(num) - 1]
        head, _, _body = raw.partition(b"\n\n")
        path = re.fullmatch(r"\(BODY\.PEEK\[(.+)\]\)", what).group(1)
        if path == "HEADER":
            return "OK", [(None, head + b"\n\n"), b")"]
        msg = message_from_bytes(raw)
        parts = msg.get_payload() if msg.is_multipart() else [msg]
        n = int(path.split(".")[0])
        if n > len(parts):
            return "OK", [b"1 (BODY[%d] NIL)" % n]
        mime, _, body = parts[n - 1].as_bytes().partition(b"\n\n")
        return "OK", [(None, mime + b"\n\n" if path.endswith(".MIME") else body), b")"]

    def store(self, *_):
        return "OK", [b""]

    def logout(self):
        return "BYE", [b""]


class MailIntakeEndToEndTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE sites SET mail_keyword='הלל הזקן' WHERE id=1")
            d.execute("INSERT INTO mail_senders(email) VALUES ('supervisor@test')")
            d.commit()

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

    def test_weekly_protocol_becomes_a_draft_and_keeps_its_original(self):
        result = self._run([_mail("<w1@t>", "supervisor@test", "הלל הזקן 14 - סיכום פגישה שבועית - 01.12.2026")])
        self.assertEqual(result["processed"], 1)
        meetings = self._rows("SELECT kind, status, original_path FROM meetings WHERE site_id=1 AND source_name='protocol.pdf'")
        self.assertEqual(len(meetings), 1)
        self.assertEqual(meetings[0]["kind"], "ביצוע")
        self.assertEqual(meetings[0]["status"], "draft")
        self.assertTrue(os.path.exists(meetings[0]["original_path"]))

    def test_permit_planning_protocol_gets_its_own_kind(self):
        self._run([_mail("<p1@t>", "supervisor@test", "הלל הזקן - סיכום תכנון להיתר - 02.12.26")])
        kinds = [r["kind"] for r in self._rows("SELECT kind FROM meetings WHERE site_id=1 AND source_name='protocol.pdf'")]
        self.assertEqual(kinds, ["תכנון להיתר"])

    def test_unapproved_sender_goes_to_review(self):
        result = self._run([_mail("<s1@t>", "stranger@test", "הלל הזקן - סיכום פגישה שבועית")])
        self.assertIn("שולח לא מאושר", result["items"][0]["status"])
        reasons = [r["reason"] for r in self._rows("SELECT reason FROM mail_review")]
        self.assertEqual(reasons, ["שולח לא מאושר"])
        self.assertEqual(self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1")[0]["n"], 0)

    def test_subject_without_a_known_site_goes_to_review(self):
        result = self._run([_mail("<n1@t>", "supervisor@test", "סיכום פגישה שבועית")])
        self.assertIn("לא זוהה אתר", result["items"][0]["status"])

    def test_unknown_kind_goes_to_review_with_the_site(self):
        self._run([_mail("<k1@t>", "supervisor@test", "הלל הזקן - עדכון כללי")])
        rows = self._rows("SELECT reason, site_id FROM mail_review")
        self.assertEqual(rows[0]["reason"], "סוג הסיכום לא מזוהה לפי הנושא")
        self.assertEqual(rows[0]["site_id"], 1)

    def test_mail_without_pdf_creates_no_draft_but_is_kept_for_review(self):
        result = self._run([_mail("<e1@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית", pdf=False)])
        self.assertEqual(result["items"][0]["status"], "מייל בלי קובץ PDF מצורף: נשמר לבדיקה")
        self.assertEqual(self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1")[0]["n"], 0)
        self.assertEqual(len(self._rows("SELECT id FROM mail_review")), 1)

    def test_the_same_mail_is_never_processed_twice(self):
        msg = _mail("<d1@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית")
        self._run([msg])
        second = self._run([msg])
        self.assertEqual(second["processed"], 0)
        self.assertEqual(self._rows("SELECT COUNT(*) AS n FROM meetings WHERE site_id=1")[0]["n"], 1)

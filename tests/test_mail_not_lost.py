"""A protocol mail is not lost: one whose intake was cut off is tried again, one opened by a person before the check is
still taken in, a mail is marked read only after its result is saved, and only its PDF files are brought. The site's home
says in one line that a protocol arrived and waits (user, 31.12.2026: 'אין חיווי על קליטת פרוטוקול')."""
import json
import os
from email.message import EmailMessage
from unittest import mock

from test_app import AppTestCase
from test_mail_intake_end_to_end import FakeMailbox, _mail, ROW
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

SUBJECT = "הלל הזקן 14 - סיכום פגישה שבועית - 01.12.2026"


class Box(FakeMailbox):
    """A mailbox that remembers what is read and what was asked for."""
    def __init__(self, messages, read=()):
        super().__init__(messages)
        self.read, self.asked, self.fall = set(read), [], None

    def search(self, _charset, what, *_):
        every = [str(i + 1).encode() for i in range(len(self.messages))]
        return "OK", [b" ".join(n for n in every if what == "SINCE" or n not in self.read)]

    def fetch(self, num, what):
        self.asked.append(what)
        if self.fall and self.fall in what:
            raise OSError("connection reset")
        return super().fetch(num, what)

    def store(self, num, *_):
        self.read.add(num)
        return "OK", [b""]


class MailNotLostTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE sites SET mail_keyword='הלל הזקן' WHERE id=1")
            d.execute("INSERT INTO mail_senders(email) VALUES ('supervisor@test')")
            d.commit()

    def poll(self, box, rows=None):
        env = {"GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}
        with mock.patch.dict(os.environ, env), mock.patch("imaplib.IMAP4_SSL", return_value=box), \
                mock.patch.object(A, "extract_rows", return_value=rows if rows is not None else [dict(ROW)]):
            with A.app.app_context():
                return A.mail_poll_once()

    def q(self, sql, args=()):
        with A.app.app_context():
            r = A.db().execute(sql, args).fetchall()
            A.db().commit()
            return r

    def drafts(self):
        return len(self.q("SELECT 1 FROM meetings WHERE source_name='protocol.pdf'"))

    def test_mail_cut_off_in_the_middle_is_taken_in_later(self):
        for read in ((), (b"1",)):  # it may stand as unread or, from the old way of reading, as read
            self.q("DELETE FROM meetings WHERE source_name='protocol.pdf'")
            self.q("INSERT OR REPLACE INTO mail_inbox(message_id, received, status) VALUES ('<w@t>', '2026-01-01T06:30', 'בעיבוד')")
            self.poll(Box([_mail("<w@t>", "supervisor@test", SUBJECT)], read))
            self.assertEqual(self.drafts(), 1)
        self.assertIn("נקלטו", self.q("SELECT status FROM mail_inbox")[0]["status"])

    def test_mail_in_work_now_is_left_alone_and_unread(self):
        self.q("INSERT INTO mail_inbox(message_id, received, status) VALUES ('<w@t>', ?, 'בעיבוד')",
               (A.dt.datetime.now().isoformat(timespec="minutes"),))
        box = Box([_mail("<w@t>", "supervisor@test", SUBJECT)])
        self.poll(box)
        self.assertEqual((self.drafts(), box.read), (0, set()))

    def test_mail_cut_off_again_and_again_is_put_before_a_person(self):
        self.q("INSERT INTO mail_inbox(message_id, received, status, attempts) VALUES ('<w@t>', '2026-01-01T06:30', 'בעיבוד', 3)")
        box = Box([_mail("<w@t>", "supervisor@test", SUBJECT)])
        self.poll(box)
        self.poll(box)
        held = self.q("SELECT site_id, reason FROM mail_review")
        self.assertEqual([h["site_id"] for h in held], [1])
        self.assertIn("הקליטה נקטעה", self.login("sup@test").get("/sites/1/today").get_data(as_text=True))

    def test_mail_opened_before_the_check_is_taken_in_once(self):
        box = Box([_mail("<w@t>", "supervisor@test", SUBJECT)], (b"1",))
        self.poll(box)
        self.poll(box)
        self.assertEqual(self.drafts(), 1)

    def test_late_mail_whose_file_was_uploaded_by_hand_is_not_doubled(self):
        for how in ("INSERT INTO meetings(site_id, kind, source_name, meeting_date) VALUES (1,'ביצוע','protocol.pdf','2026-12-29')",
                    "INSERT INTO mail_review(site_id, filename, status) VALUES (1,'protocol.pdf','ממתין')"):
            for t in ("meetings", "mail_review", "mail_inbox"):
                self.q("DELETE FROM " + t)
            self.q(how)
            self.poll(Box([_mail("<w@t>", "supervisor@test", SUBJECT)], (b"1",)))
            self.assertEqual(len(self.q("SELECT 1 FROM meetings")) + len(self.q("SELECT 1 FROM mail_review")), 1)
            self.assertEqual(self.q("SELECT status FROM mail_inbox")[0]["status"], "הקובץ כבר במערכת")

    def test_other_opened_mail_leaves_no_trace(self):
        self.poll(Box([_mail("<a@t>", "stranger@test", SUBJECT), _mail("<b@t>", "supervisor@test", "שלום"),
                       _mail("<c@t>", "supervisor@test", SUBJECT, pdf=False)], (b"1", b"2", b"3")))
        self.assertEqual((self.drafts(), len(self.q("SELECT 1 FROM mail_review"))), (0, 0))
        self.assertEqual([r["message_id"] for r in self.q("SELECT message_id FROM mail_inbox")], ["<c@t>"])

    def test_a_fallen_connection_leaves_the_mail_for_the_next_check(self):
        box = Box([_mail("<w@t>", "supervisor@test", SUBJECT)])
        box.fall = "2.MIME"
        with self.assertRaises(OSError):
            self.poll(box)
        self.assertEqual((box.read, len(self.q("SELECT 1 FROM mail_inbox"))), (set(), 0))
        box.fall = None
        self.poll(box)
        self.assertEqual((self.drafts(), box.read), (1, {b"1"}))

    def test_photos_are_not_brought(self):
        m = EmailMessage()
        m["Message-ID"], m["From"], m["Subject"] = "<p@t>", "supervisor@test", SUBJECT
        m.set_content("גוף")
        m.add_attachment(b"x" * 5000, maintype="image", subtype="jpeg", filename="a.jpg")
        m.add_attachment(b"%PDF-1.4 fake", maintype="application", subtype="pdf", filename="protocol.pdf")
        box = Box([m.as_bytes()])
        self.poll(box)
        self.assertEqual(self.drafts(), 1)
        self.assertIn("(BODY.PEEK[3])", box.asked)
        self.assertNotIn("(BODY.PEEK[2])", box.asked)

    def test_home_says_a_date_must_be_chosen_and_the_right_one_is_marked(self):
        c = self.login("sup@test")
        self.assertNotIn('class="prot-new"', c.get("/sites/1/today").get_data(as_text=True))
        with A.app.app_context():
            rid = A._save_review({"subject": "Fw: סיכום פגישה שבועית - 29.12.2026"}, 1, "ביצוע",
                                 "התאריך בשם הקובץ (22.12.26) שונה מהתאריך בתוך הקובץ (29.12.26): יש לבחור תאריך", "p 22.12.2026.pdf",
                                 b"%PDF", date_options=[("22.12.26", "לפי שם הקובץ"), ("29.12.26", "מתוך הקובץ")])
            A.db().commit()
        h = c.get("/sites/1/today").get_data(as_text=True)
        self.assertIn("מחכה לבחירת תאריך: 22.12.26 או 29.12.26", h)
        self.assertIn(f"/sites/1/protocol-desk#held-{rid}", h)
        desk = c.get("/sites/1/protocol-desk").get_data(as_text=True)
        self.assertIn(f'id="held-{rid}"', desk)
        self.assertIn('value="29.12.26" checked', desk)
        self.assertNotIn('value="22.12.26" checked', desk)
        self.assertIn("שני תאריכים שונים", desk)

    def test_home_line_for_a_draft_and_only_for_who_approves(self):
        mid = None
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows) VALUES (1,'ביצוע','2026-12-29','draft',?)",
                                 (json.dumps([ROW]),)).lastrowid
            A.db().commit()
            me = A.db().execute("SELECT * FROM contacts WHERE email='sup@test'").fetchone()
        h = self.login("sup@test").get("/sites/1/today").get_data(as_text=True)
        self.assertIn("פרוטוקול 29.12.26 נקלט ומחכה לאישור", h)
        self.assertIn(f"/meetings/{mid}/review", h)
        with A.app.test_request_context(), mock.patch.object(A, "can_approve_protocols", return_value=False):
            self.assertEqual(str(A.protocol_banner(1, me)), "")

    def test_taking_in_from_the_check_page_says_what_happened(self):
        c = self.login("admin@test")
        with mock.patch("gmail_reader.scan_for_sites", return_value=[]):
            self.assertIn('action="/admin/mail/poll-now"', c.get("/gmail-check").get_data(as_text=True))
        env = {"GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}
        box = Box([_mail("<w@t>", "supervisor@test", SUBJECT)])
        with mock.patch.dict(os.environ, env), mock.patch("imaplib.IMAP4_SSL", return_value=box), \
                mock.patch.object(A, "extract_rows", return_value=[dict(ROW)]):
            h = c.post("/admin/mail/poll-now").get_data(as_text=True)
            self.assertIn("נקלטו 1 טיוטות", h)
            self.assertIn("/sites/1/protocol-desk", h)
            self.assertIn("לא נמצא מייל חדש לקליטה", c.post("/admin/mail/poll-now").get_data(as_text=True))

"""Outbox email delivery: sent rows, retries, dry run, missing address, and the test redirect.
No real mail is sent: the Gmail calls are replaced by fakes."""
import base64
import os
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py
import mail_sender


class FakeResponse:
    def __init__(self, payload=None):
        self._payload = payload or {}

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class MailOutboxTests(AppTestCase):
    def _contact(self, email):
        with A.app.app_context():
            db = A.db()
            cur = db.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('בדיקה', ?, ?)",
                             (email or "x", email or ""))
            db.commit()
            return cur.lastrowid

    def _queue(self, contact_id, body="שלום"):
        with A.app.app_context():
            cur = A.db().execute(
                "INSERT INTO outbox(site_id, contact_id, channel, body, mode, created, status) "
                "VALUES (1, ?, 'email', ?, 'מיידי', '2026-12-02', 'queued')", (contact_id, body))
            A.db().commit()
            return cur.lastrowid

    def _run(self):
        with A.app.app_context():
            return A.deliver_outbox()

    def _row(self, oid):
        with A.app.app_context():
            return dict(A.db().execute("SELECT * FROM outbox WHERE id=?", (oid,)).fetchone())

    def test_sent_row_is_marked_sent_with_time(self):
        oid = self._queue(self._contact("a@test"))
        with mock.patch("mail_sender.deliver", return_value=("sent", "m1")):
            counts = self._run()
        self.assertEqual(counts["sent"], 1)
        row = self._row(oid)
        self.assertEqual(row["status"], "sent")
        self.assertTrue(row["sent_at"])

    def test_failed_send_stays_queued_and_counts_attempts(self):
        oid = self._queue(self._contact("b@test"))
        with mock.patch("mail_sender.deliver", side_effect=RuntimeError("רשת")):
            self.assertEqual(self._run()["retry"], 1)
        row = self._row(oid)
        self.assertEqual(row["status"], "queued")
        self.assertEqual(row["attempts"], 1)
        self.assertIn("רשת", row["error"])

    def test_row_fails_for_good_after_max_attempts(self):
        oid = self._queue(self._contact("c@test"))
        with mock.patch("mail_sender.deliver", side_effect=RuntimeError("רשת")):
            for _ in range(A.MAIL_MAX_ATTEMPTS):
                self._run()
        row = self._row(oid)
        self.assertEqual(row["status"], "failed")
        self.assertEqual(row["attempts"], A.MAIL_MAX_ATTEMPTS)

    def test_contact_without_address_fails_at_once(self):
        oid = self._queue(self._contact(""))
        with mock.patch("mail_sender.deliver") as send:
            self._run()
        send.assert_not_called()
        self.assertEqual(self._row(oid)["status"], "failed")

    def test_dry_run_is_not_resent_later(self):
        oid = self._queue(self._contact("d@test"))
        with mock.patch("mail_sender.deliver", return_value=("dry_run", None)):
            self.assertEqual(self._run()["dry_run"], 1)
        self.assertEqual(self._row(oid)["status"], "dry_run")

    def test_without_enable_flag_nothing_is_sent(self):
        env = {k: v for k, v in os.environ.items() if k not in ("APP_MAIL_SEND_ENABLED", "APP_MAIL_TEST_TO")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("requests.post") as post:
            status, msg_id = mail_sender.deliver("x@test", "נושא", "גוף")
        post.assert_not_called()
        self.assertEqual((status, msg_id), ("dry_run", None))

    def test_test_address_redirects_every_message(self):
        env = {"APP_MAIL_SEND_ENABLED": "1", "APP_MAIL_TEST_TO": "dev@test",
               "GMAIL_SEND_CLIENT_ID": "i", "GMAIL_SEND_CLIENT_SECRET": "s", "GMAIL_SEND_REFRESH_TOKEN": "r"}
        responses = [FakeResponse({"access_token": "t"}), FakeResponse({"id": "m9"})]
        with mock.patch.dict(os.environ, env), mock.patch("requests.post", side_effect=responses) as post:
            status, msg_id = mail_sender.deliver("real@contact", "נושא", "גוף")
        self.assertEqual((status, msg_id), ("sent", "m9"))
        raw = post.call_args_list[1].kwargs["json"]["raw"]
        message = base64.urlsafe_b64decode(raw.encode()).decode(errors="replace")
        self.assertIn("To: dev@test", message)
        self.assertNotIn("real@contact", message)

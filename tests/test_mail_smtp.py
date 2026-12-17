import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import mail_sender


class SmtpFallbackTests(unittest.TestCase):
    def test_app_password_used_when_no_send_token(self):
        env = {"APP_MAIL_SEND_ENABLED": "1", "GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            status, mid = mail_sender.deliver("a@b.c", "נושא", "גוף")
        self.assertEqual(status, "sent")
        self.assertTrue(mid)
        conn = smtp.return_value.__enter__.return_value
        conn.login.assert_called_once_with("box@test", "pw")
        sent = conn.send_message.call_args[0][0]
        self.assertEqual(sent["To"], "a@b.c")
        self.assertEqual(sent["From"], "box@test")

    def test_api_preferred_when_send_token_set(self):
        env = {"APP_MAIL_SEND_ENABLED": "1", "GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw",
               "GMAIL_SEND_CLIENT_ID": "i", "GMAIL_SEND_CLIENT_SECRET": "s", "GMAIL_SEND_REFRESH_TOKEN": "r"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp, \
                mock.patch("mail_sender.access_token", return_value="t"), \
                mock.patch("mail_sender.requests.post") as post:
            post.return_value.json.return_value = {"id": "g1"}
            self.assertEqual(mail_sender.deliver("a@b.c", "s", "b"), ("sent", "g1"))
        smtp.assert_not_called()

    def test_dry_run_without_enable(self):
        with mock.patch.dict(os.environ, {"GMAIL_USER": "u", "GMAIL_APP_PASSWORD": "p"}, clear=True), \
                mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            self.assertEqual(mail_sender.deliver("a@b.c", "s", "b"), ("dry_run", None))
        smtp.assert_not_called()


if __name__ == "__main__":
    unittest.main()

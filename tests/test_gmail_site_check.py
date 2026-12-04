"""The Gmail dry-run page: the general admin view shows every routed mail, the site view shows only
the mail that belongs to that site, and only an administrator can open either. Nothing is written."""
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def _row(subject, site):
    return {"date": "Wed, 2 Dec 2026", "subject": subject, "site": site, "to": "a@test", "cc": "",
            "attachments": []}


class GmailSiteCheckTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            self.site_name = A.db().execute("SELECT name FROM sites WHERE id=1").fetchone()["name"]
        self.rows = [_row("סיכום אחד - " + self.site_name, self.site_name),
                     _row("סיכום של אתר אחר", "בית העמודים"),
                     _row("סיכום בלי שיוך", None)]

    def test_admin_general_view_shows_every_mail(self):
        c = self.login("admin@test")
        with mock.patch("gmail_reader.scan_for_sites", return_value=self.rows):
            body = c.get("/gmail-check").get_data(as_text=True)
        self.assertIn("סיכום של אתר אחר", body)
        self.assertIn("סיכום בלי שיוך", body)

    def test_site_view_shows_only_that_sites_mail(self):
        c = self.login("admin@test")
        with mock.patch("gmail_reader.scan_for_sites", return_value=self.rows):
            body = c.get("/sites/1/gmail-check").get_data(as_text=True)
        self.assertIn("סיכום אחד", body)
        self.assertNotIn("סיכום של אתר אחר", body)
        self.assertNotIn("סיכום בלי שיוך", body)

    def test_non_admin_cannot_open_either_view(self):
        c = self.login("sup@test")
        self.assertEqual(c.get("/gmail-check").status_code, 403)
        self.assertEqual(c.get("/sites/1/gmail-check").status_code, 403)

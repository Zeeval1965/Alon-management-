"""The administrator's check over every protocol not yet published: each one is opened on the protocol screen,
on all sites, and the report says whether it opened and what is left to decide. Nothing is published."""
import json
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

ROW = {"number": "1", "topic": "שלד", "task": "בדיקת איטום מרפסות בכל הקומות", "assignee": "קבלן",
       "target": "15.12.26", "meeting_date": "08.12.26"}


class DraftsCheckTests(AppTestCase):
    def _draft(self, site_id=1, rows=(ROW,), title=None):
        with A.app.app_context():
            mid = A.db().execute(
                "INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, title) "
                "VALUES (?, 'ביצוע', 'x.pdf', ?, '2026-12-08', ?)",
                (site_id, json.dumps(list(rows), ensure_ascii=False), title)).lastrowid
            A.db().commit()
        return mid

    def test_lists_every_draft_and_publishes_nothing(self):
        a = self._draft()
        b = self._draft(rows=())
        html = self.login("admin@test").get("/admin/drafts-check").get_data(as_text=True)
        self.assertIn(f"/meetings/{a}/review", html)
        self.assertIn(f"/meetings/{b}/review", html)
        self.assertIn("✓ תקין", html)
        self.assertIn("אין שורות בטיוטה", html)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM meetings WHERE status='published'"), 0)

    def test_a_draft_that_fails_to_open_is_reported_and_the_rest_still_run(self):
        a = self._draft()
        self._draft()
        real = A.meeting_review

        def boom(meeting_id):
            if meeting_id == a:
                raise KeyError("assignee")
            return real(meeting_id)

        with mock.patch.object(A, "meeting_review", boom):
            html = self.login("admin@test").get("/admin/drafts-check").get_data(as_text=True)
        self.assertIn("✗ תקלה", html)
        self.assertIn("KeyError", html)
        self.assertIn("✓ תקין", html)

    def test_administrator_only(self):
        self._draft()
        self.assertEqual(self.login("sup@test").get("/admin/drafts-check").status_code, 403)

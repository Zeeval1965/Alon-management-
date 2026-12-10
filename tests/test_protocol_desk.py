import unittest

from test_app import AppTestCase
import app as A


class ProtocolDeskTests(AppTestCase):
    def test_desk_shows_held_files_and_drafts_on_one_screen(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO mail_review(site_id, filename, reason, status, subject, received, kind) "
                           "VALUES (1, 'held.pdf', 'לא נמצא תאריך פגישה בקובץ', 'ממתין', 'סיכום', '', 'ביצוע')")
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows, source_name) "
                           "VALUES (1, 'ביצוע', '2026-12-05', 'draft', '[]', 'draft.pdf')")
            A.db().commit()
        r = self.login("admin@test").get("/sites/1/protocol-desk")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("held.pdf", html)
        self.assertIn("פתח ובדוק", html)
        self.assertIn("/sites/1/protocols/publish", html)
        self.assertIn("/meetings/", html)

    def test_desk_is_refused_to_non_managers(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/protocol-desk").status_code, 403)


if __name__ == "__main__":
    unittest.main()

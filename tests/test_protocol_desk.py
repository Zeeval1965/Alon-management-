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


class IncomingListTests(AppTestCase):
    def _add(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO mail_review(site_id, filename, reason, status, received, kind) VALUES "
                      "(1, 'newer.pdf', 'כבר יש סיכום אחר לאותו תאריך (ייתכן עדכון)', 'ממתין', '2026-12-09T10:00', 'ביצוע')")
            d.execute("INSERT INTO mail_review(site_id, filename, reason, status, received, kind) VALUES "
                      "(1, 'older.pdf', 'לא נמצא תאריך פגישה בקובץ', 'ממתין', '2026-11-20T10:00', 'ביצוע')")
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows, source_name) VALUES "
                      "(1, 'ביצוע', '2026-12-01', 'draft', ?, 'middle.pdf')",
                      ('[{"text": "a", "decided": "new"}, {"text": "b"}]',))
            d.commit()

    def test_held_files_and_drafts_are_one_list_oldest_first(self):
        self._add()
        html = self.login("sup@test").get("/sites/1/protocol-desk").get_data(as_text=True)
        self.assertLess(html.index("older.pdf"), html.index("middle"))
        self.assertLess(html.index("middle"), html.index("newer.pdf"))
        self.assertIn("3</b>", html)
        self.assertIn("2 קבצים שנעצרו · 1 טיוטות", html)

    def test_each_item_says_what_is_missing_and_the_next_step(self):
        self._add()
        html = self.login("sup@test").get("/sites/1/protocol-desk").get_data(as_text=True)
        self.assertIn("נעצר: חסר תאריך", html)
        self.assertIn("להזין תאריך", html)
        self.assertIn("נעצר: יש כבר סיכום לאותו תאריך", html)
        self.assertIn("קלוט והחלף טיוטה קיימת", html)
        self.assertIn("בטיפול: 1 הכרעות נשמרו", html)
        self.assertIn("להמשיך בטיפול", html)

    def test_same_list_on_any_site(self):
        with A.app.app_context():
            d = A.db()
            sid = d.execute("INSERT INTO sites(name) VALUES ('אתר אחר')").lastrowid
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows, source_name) VALUES "
                      "(?, 'ביצוע', '2026-12-01', 'draft', '[{\"text\": \"a\"}]', 'other.pdf')", (sid,))
            d.commit()
        html = self.login("admin@test").get(f"/sites/{sid}/protocol-desk").get_data(as_text=True)
        self.assertIn("מוכן לבדיקה", html)
        self.assertIn("לבדוק ולאשר", html)


if __name__ == "__main__":
    unittest.main()

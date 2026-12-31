import unittest
from test_app import AppTestCase
import app as A


class IntakeLogSiteTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.other = d.execute("INSERT INTO sites(name) VALUES ('ורשה')").lastrowid
            d.execute("INSERT INTO intake_log(created_at, site_id, event, summary) VALUES ('2026-12-05', 1, 'תיקון תאריך', 'שורה של הלל')")
            d.execute("INSERT INTO intake_log(created_at, site_id, event, summary) VALUES ('2026-12-05', ?, 'קליטה', 'שורה של ורשה')", (self.other,))
            d.commit()

    def test_opens_on_the_site_last_worked_in(self):
        c = self.login("admin@test")
        c.get(f"/sites/{self.other}", follow_redirects=True)
        html = c.get("/admin/intake-log").get_data(as_text=True)
        self.assertIn("שורה של ורשה", html)
        self.assertNotIn("שורה של הלל", html)

    def test_all_sites_and_a_chosen_site(self):
        c = self.login("admin@test")
        html = c.get("/admin/intake-log?site=all").get_data(as_text=True)
        self.assertIn("שורה של ורשה", html)
        self.assertIn("שורה של הלל", html)
        html = c.get("/admin/intake-log?site=1").get_data(as_text=True)
        self.assertIn("שורה של הלל", html)
        self.assertNotIn("שורה של ורשה", html)

    def test_admin_only(self):
        self.assertEqual(self.login("sup@test").get("/admin/intake-log").status_code, 403)


if __name__ == "__main__":
    unittest.main()

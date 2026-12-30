"""ניהול כללי lists the real administrators apart from everyone else who signs in (user, 30.12.2026)."""
import re

from test_app import AppTestCase
import app as A


class AdminListTests(AppTestCase):
    def test_only_real_administrators_are_listed_as_such(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר סגור')")
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role, no_access) SELECT 2, id, 'קבלן', 1 FROM contacts WHERE email='cons@test'")
            d.execute("UPDATE contacts SET must_change_password=1 WHERE email='cons@test'")
            d.commit()
        h = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertNotIn("משתמשים עם גישת מנהל", h)
        admins = h[h.index('id="admins"'):h.index('id="users"')]
        users = h[h.index('id="users"'):h.index("קליטת פרוטוקולים במייל")]
        self.assertEqual(re.findall(r"<bdi>([^<]*)", admins), ["admin@test"])
        self.assertEqual(sorted(re.findall(r"<bdi>([^<]*)", users)), ["cons@test", "owner@test", "sup@test"])
        self.assertIn("הלל הזקן 14 (יועצים)", users)
        self.assertNotIn("אתר סגור", users)  # listed there, but it does not open
        self.assertEqual(users.count("עוד לא נבחרה סיסמה אישית"), 1)

    def test_a_new_login_never_becomes_an_administrator(self):
        with A.app.app_context():
            A.init_db()  # the server starts again after the login was opened
            self.assertEqual([r[0] for r in A.db().execute("SELECT email FROM contacts WHERE is_admin=1")], ["admin@test"])

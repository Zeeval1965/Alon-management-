import datetime as dt
import unittest
from test_app import AppTestCase
import app as A


class SessionEndTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            self.other = A.db().execute("INSERT INTO sites(name) VALUES ('ורשה')").lastrowid
            A.db().commit()

    def test_new_sign_in_starts_from_the_site_choice_without_the_last_site(self):
        c = self.login("admin@test")
        c.get(f"/sites/{self.other}")
        c.get("/logout")
        r = c.post("/login", data={"email": "admin@test", "password": "pw"})
        # the administrator starts on their home (option א of the site structure by role)
        self.assertTrue(r.headers["Location"].endswith("/"))
        with c.session_transaction() as s:
            self.assertNotIn("last_site_id", s)
        html = c.get("/admin").get_data(as_text=True)
        self.assertIn('href="/" aria-label="דף הבית"', html)
        self.assertIn('<option value="" selected disabled>כל האתרים · ניהול כללי</option>', html)
        # the admin screens do not reopen the site of the earlier sign-in
        self.assertIn('<option value="all" selected>', c.get("/admin/intake-log").get_data(as_text=True))

    def test_idle_session_is_ended_by_the_server(self):
        c = self.login("admin@test")
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)
        with c.session_transaction() as s:
            s["seen"] = dt.datetime.now().timestamp() - (A.SESSION_IDLE_HOURS * 3600 + 60)
        r = c.get("/sites/1?full=1")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login?expired=1", r.headers["Location"])
        self.assertIn("הכניסה הקודמת הסתיימה", c.get("/login?expired=1").get_data(as_text=True))
        self.assertEqual(c.get("/sites/1?full=1").status_code, 302)  # stays signed out

    def test_session_has_a_maximum_length_even_when_used(self):
        c = self.login("admin@test")
        with c.session_transaction() as s:
            s["since"] = dt.datetime.now().timestamp() - (A.SESSION_MAX_HOURS * 3600 + 60)
        self.assertIn("/login", c.get("/sites/1?full=1").headers.get("Location", ""))

    def test_active_session_continues(self):
        c = self.login("admin@test")
        with c.session_transaction() as s:
            s["seen"] = dt.datetime.now().timestamp() - 3600
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)

    def test_a_sign_in_from_before_the_rule_ends_once(self):
        """A session without the sign-in time still holds the site of an earlier sign-in: it ends."""
        c = self.login("admin@test")
        with c.session_transaction() as s:
            s.pop("since", None)
            s["last_site_id"] = 1
        self.assertIn("/login?expired=1", c.get("/admin").headers.get("Location", ""))
        r = c.post("/login", data={"email": "admin@test", "password": "pw"})
        self.assertTrue(r.headers["Location"].endswith("/"))
        self.assertIn('href="/" aria-label="דף הבית"', c.get("/admin").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()

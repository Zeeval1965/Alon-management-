"""Opening a login from the site's contacts table: the administrator gives a contact a first password, which is
emailed to them; at the first sign-in they must choose their own."""
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class UserLoginTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('ron@test','רון','אשואל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יועצים')", (cid,))
            nm = d.execute("INSERT INTO contacts(email, first_name) VALUES ('no-email-1@contact.invalid','בלי')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (nm,))
            d.commit()
        self.cid, self.nm = cid, nm

    def open_login(self, sent=("sent", "x")):
        with mock.patch("mail_sender.deliver", return_value=sent) as m:
            r = self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/login")
        return r, m

    def test_button_in_contacts_table(self):
        h = self.login("admin@test").get("/sites/1/contacts").get_data(as_text=True)
        self.assertIn(f"/sites/1/contacts/{self.cid}/login", h)
        self.assertIn("פתיחת כניסה", h)

    def test_open_sends_mail_and_forces_change(self):
        r, m = self.open_login()
        h = r.get_data(as_text=True)
        self.assertIn("נשלחו בדוא\"ל", h)
        to, subject, body = m.call_args[0]
        self.assertEqual(to, "ron@test")
        self.assertIn("ron@test", body)
        self.assertIn("איך מתחילים (יועץ)", body)  # the first explanation of their role
        self.assertIn("שאלות מהשטח", body)
        pw = body.split("סיסמה ראשונה: ")[1].split("\n")[0]
        self.assertIn(pw, h)
        c = A.app.test_client()
        r = c.post("/login", data={"email": "ron@test", "password": pw})
        self.assertTrue(r.headers["Location"].endswith("/change-password"))
        self.assertTrue(c.get("/sites/1").headers["Location"].endswith("/change-password"))
        r = c.post("/change-password", data={"new": "short", "again": "short"})
        self.assertIn("8 תווים", r.get_data(as_text=True))
        c.post("/change-password", data={"new": "my-own-pass", "again": "my-own-pass"})
        self.assertEqual(c.get("/sites/1").status_code, 200)
        r = A.app.test_client().post("/login", data={"email": "ron@test", "password": pw})
        self.assertIn("שגויים", r.get_data(as_text=True))

    def test_not_sent_still_shows_password(self):
        r, _ = self.open_login(sent=("dry_run", None))
        h = r.get_data(as_text=True)
        self.assertIn("הדוא\"ל לא נשלח", h)
        self.assertIn("סיסמה זמנית", h)

    def test_no_email_refused(self):
        with mock.patch("mail_sender.deliver") as m:
            self.login("admin@test").post(f"/sites/1/contacts/{self.nm}/login")
        m.assert_not_called()
        with A.app.app_context():
            self.assertIsNone(A.db().execute("SELECT password_hash FROM contacts WHERE id=?", (self.nm,)).fetchone()[0])

    def test_supervisor_cannot(self):
        self.assertEqual(self.login("sup@test").post(f"/sites/1/contacts/{self.cid}/login").status_code, 403)

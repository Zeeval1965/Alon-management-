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
        self.assertIn("הזמנה למערכת", h)
        self.assertIn("לא הוזמן", h)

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


class LoginSiteAccessTests(AppTestCase):
    """A login opened from one site's contacts list opens that site only, even when the person is listed
    on other sites too (a contacts file imported into every site)."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.s2 = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('ron@test','רון','אשואל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יועצים')", (cid,))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'יועצים')", (self.s2, cid))
            d.commit()
        self.cid = cid

    def sign_in_as_ron(self, pw):
        c = A.app.test_client()
        c.post("/login", data={"email": "ron@test", "password": pw})
        c.post("/change-password", data={"new": "my-own-pass", "again": "my-own-pass"})
        return c

    def test_opened_site_only(self):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            h = self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/login").get_data(as_text=True)
        self.assertIn("אתר שני", h)  # the page says he is listed there without access
        pw = m.call_args[0][2].split("סיסמה ראשונה: ")[1].split("\n")[0]
        c = self.sign_in_as_ron(pw)
        self.assertEqual(c.get("/sites/1").status_code, 200)
        self.assertEqual(c.get(f"/sites/{self.s2}").status_code, 403)
        self.assertNotIn("אתר שני", c.get("/desk").get_data(as_text=True))
        # still listed on the second site, with a button to open it
        admin = self.login("admin@test")
        t = admin.get(f"/sites/{self.s2}/contacts").get_data(as_text=True)
        self.assertIn("רון", t)
        self.assertIn("תן גישה לאתר", t)
        admin.post(f"/sites/{self.s2}/contacts/{self.cid}/access")
        self.assertEqual(c.get(f"/sites/{self.s2}").status_code, 200)
        admin.post(f"/sites/{self.s2}/contacts/{self.cid}/access")
        self.assertEqual(c.get(f"/sites/{self.s2}").status_code, 403)

    def test_access_toggle_admin_only(self):
        self.assertEqual(self.login("sup@test").post(f"/sites/1/contacts/{self.cid}/access").status_code, 403)

    def test_logins_opened_before_the_fix_are_limited(self):
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE contacts SET password_hash='x' WHERE id=?", (self.cid,))
            d.execute("INSERT INTO audit_log(at, site_id, actor, action, detail) VALUES "
                      "('2026-12-17T07:00',1,'a','פתיחת כניסה למערכת','רון אשואל (ron@test)')")
            d.execute("DELETE FROM app_settings WHERE key='login_site_access_fix'")
            d.commit()
            A.limit_opened_logins(d)
            d.commit()
            c = d.execute("SELECT * FROM contacts WHERE id=?", (self.cid,)).fetchone()
            self.assertEqual(A.roles_on_site(c, self.s2), set())
            self.assertEqual(A.roles_on_site(c, 1), {"יועצים"})


class SystemRoleTests(AppTestCase):
    """The administrator chooses the person's system role when opening a login, or later from the same row."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('ron@test','רון','אשואל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'מנהל בים')", (cid,))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'תיאום מערכות')", (cid,))
            d.commit()
        self.cid = cid

    def roles(self):
        with A.app.app_context():
            return {r[0] for r in A.db().execute("SELECT site_role FROM memberships WHERE contact_id=?", (self.cid,))}

    def test_picker_shows_current_free_text(self):
        h = self.login("admin@test").get("/sites/1/contacts").get_data(as_text=True)
        self.assertIn(f'name="sysrole_{self.cid}"', h)
        self.assertIn(f"/sites/1/contacts/{self.cid}/role", h)

    def test_open_with_chosen_role(self):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/login", data={f"sysrole_{self.cid}": "קבלן"})
        self.assertEqual(self.roles(), {"קבלן"})
        self.assertIn("איך מתחילים (קבלן)", m.call_args[0][2])

    def test_change_role_later(self):
        a = self.login("admin@test")
        a.post(f"/sites/1/contacts/{self.cid}/role", data={f"sysrole_{self.cid}": "יועצים"})
        self.assertEqual(self.roles(), {"יועצים"})
        a.post(f"/sites/1/contacts/{self.cid}/role", data={f"sysrole_{self.cid}": "not-a-role"})
        self.assertEqual(self.roles(), {"יועצים"})

    def test_supervisor_cannot_change_role(self):
        r = self.login("sup@test").post(f"/sites/1/contacts/{self.cid}/role", data={f"sysrole_{self.cid}": "מפקח"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.roles(), {"מנהל בים", "תיאום מערכות"})


class InviteTableTests(AppTestCase):
    """Option A of the contacts table: invite status per person, one action, and inviting the marked people."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.a = d.execute("INSERT INTO contacts(email, first_name) VALUES ('a@test','אבי')").lastrowid
            self.b = d.execute("INSERT INTO contacts(email, first_name) VALUES ('b@test','בני')").lastrowid
            self.n = d.execute("INSERT INTO contacts(email, first_name) VALUES ('no-email-2@contact.invalid','נועה')").lastrowid
            for cid in (self.a, self.b, self.n):
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (cid,))
            d.commit()

    def test_bulk_invite(self):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            h = self.login("admin@test").post("/sites/1/contacts/invite", data={
                "ids": [str(self.a), str(self.b), str(self.n), "2"], f"sysrole_{self.b}": "יועצים"}).get_data(as_text=True)
        self.assertEqual(sorted(c[0][0] for c in m.call_args_list), ["a@test", "b@test"])
        self.assertIn("2 הוזמנו", h)
        self.assertIn("אין כתובת דוא", h)      # נועה
        self.assertIn("כבר משתמש במערכת", h)   # sup@test signed in already
        with A.app.app_context():
            roles = {r[0] for r in A.db().execute("SELECT site_role FROM memberships WHERE contact_id=?", (self.b,))}
        self.assertEqual(roles, {"יועצים"})
        t = self.login("admin@test").get("/sites/1/contacts").get_data(as_text=True)
        self.assertIn("הוזמן · טרם נכנס", t)
        self.assertIn("שליחת ההזמנה שוב", t)

    def test_bulk_invite_admin_only(self):
        r = self.login("sup@test").post("/sites/1/contacts/invite", data={"ids": [str(self.a)]})
        self.assertEqual(r.status_code, 403)


class FirstLoginTests(AppTestCase):
    """The first sign-in of an invited person shows in ניהול כללי; people who signed in before are not listed."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('ron@test','רון','אשואל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יועצים')", (self.cid,))
            d.commit()

    def test_first_login_listed(self):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/login")
        pw = m.call_args[0][2].split("סיסמה ראשונה: ")[1].split("\n")[0]
        h = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertIn("הוזמנו וטרם נכנסו (1)", h)
        A.app.test_client().post("/login", data={"email": "ron@test", "password": pw})
        h = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertIn("חדש אחד", h)
        self.assertIn("רון אשואל", h)
        self.assertIn("עוד לא בחר סיסמה משלו", h)
        self.assertNotIn("הוזמנו וטרם נכנסו", h)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM audit_log WHERE action='כניסה ראשונה למערכת'").fetchone()[0], 1)

    def test_regular_sign_in_not_listed(self):
        h = self.login("sup@test").get("/")  # an existing user, no invitation
        h = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertIn("אף משתמש שהוזמן לא נכנס לראשונה", h)

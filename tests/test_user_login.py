"""Opening a login from the site's contacts table: the administrator gives a contact a first password, which is
emailed to them; at the first sign-in they must choose their own."""
import html
import os
import re
import smtplib
from unittest import mock
from urllib.parse import unquote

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
        self.assertTrue(c.get("/sites/1?full=1").headers["Location"].endswith("/change-password"))
        r = c.post("/change-password", data={"new": "short", "again": "short"})
        self.assertIn("8 תווים", r.get_data(as_text=True))
        c.post("/change-password", data={"new": "my-own-pass", "again": "my-own-pass"})
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)
        r = A.app.test_client().post("/login", data={"email": "ron@test", "password": pw})
        self.assertIn("שגויים", r.get_data(as_text=True))

    def test_reset_starts_the_sign_in_over(self):
        def pw_of(m):
            return m.call_args[0][2].split("סיסמה ראשונה: ")[1].split("\n")[0]
        _, m = self.open_login()
        ron = A.app.test_client()
        ron.post("/login", data={"email": "ron@test", "password": pw_of(m)})
        ron.post("/change-password", data={"new": "my-own-pass", "again": "my-own-pass"})
        self.assertEqual(ron.get("/sites/1?full=1").status_code, 200)
        def state():
            with A.app.app_context():
                d = A.db()
                return (d.execute("SELECT first_login_at, last_site_id FROM contacts WHERE id=?", (self.cid,)).fetchone()[:],
                        [tuple(x) for x in d.execute("SELECT site_id, site_role, no_access FROM memberships WHERE contact_id=?", (self.cid,))])
        before = state()
        self.assertIsNotNone(before[0][0])
        admin = self.login("admin@test")
        self.assertIn("איפוס ושליחת הזמנה", admin.get("/sites/1/contacts").get_data(as_text=True))
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            h = admin.post(f"/sites/1/contacts/{self.cid}/login", data={"reset": "1"}).get_data(as_text=True)
        self.assertIn("הכניסה אופסה", h)
        self.assertEqual(m.call_args[0][0], "ron@test")
        self.assertEqual(state(), ((None, None), before[1]))
        self.assertIn("/login", ron.get("/sites/1?full=1").headers["Location"])  # the device that was signed in is out
        self.assertIn("/login", ron.get("/change-password").headers["Location"])
        self.assertIn("שגויים", ron.post("/login", data={"email": "ron@test", "password": "my-own-pass"}).get_data(as_text=True))
        self.assertTrue(ron.post("/login", data={"email": "ron@test", "password": pw_of(m)}).headers["Location"].endswith("/change-password"))
        self.assertIsNotNone(state()[0][0])
        self.assertEqual(self.login("sup@test").post(f"/sites/1/contacts/{self.cid}/login", data={"reset": "1"}).status_code, 403)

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
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)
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

    def test_a_saved_role_is_confirmed_beside_it(self):
        a = self.login("admin@test")
        with mock.patch("mail_sender.deliver") as m:
            h = a.post(f"/sites/1/contacts/{self.cid}/role", data={f"sysrole_{self.cid}": "מפקח"}, follow_redirects=True).get_data(as_text=True)
        m.assert_not_called()
        panel = h[h.index(f'id="pp-{self.cid}"'):]
        self.assertIn("✓ נשמר: מפקח</b> באתר", panel[:panel.index("שמירת תפקיד")])
        self.assertEqual(h.count("✓ נשמר:"), 1)
        self.assertNotIn("✓ נשמר:", a.get("/sites/1/contacts").get_data(as_text=True))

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


class InviteDeliveryTests(AppTestCase):
    """The invitation reaches the person: by mail once the administrator turned it on with a test mail, else passed on
    by hand in WhatsApp or the administrator's own mail."""
    BOX = {"GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}

    def setUp(self):
        super().setUp()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GMAIL_", "APP_MAIL_"))}
        p = mock.patch.dict(os.environ, {**env, **self.BOX}, clear=True)
        p.start()
        self.addCleanup(p.stop)
        with A.app.app_context():
            d = A.db()
            self.ids = []
            for n, mobile in (("אבי", "052-1234567"), ("בני", "")):
                cid = d.execute("INSERT INTO contacts(email, first_name, mobile) VALUES (?,?,?)", (f"p{len(self.ids)}@test", n, mobile)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (cid,))
                self.ids.append(cid)
            d.commit()

    def invite(self):
        return self.login("admin@test").post("/sites/1/contacts/invite", data={"ids": [str(i) for i in self.ids]}).get_data(as_text=True)

    def switch_on(self):
        return self.login("admin@test").post("/sites/1/contacts/invite-mail", follow_redirects=True).get_data(as_text=True)

    def test_off_nothing_sent_and_passed_on_by_hand(self):
        with mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            h = self.invite()
        smtp.assert_not_called()
        self.assertEqual(h.count("https://wa.me/972521234567?text="), 1)
        self.assertIn("אין מספר נייד", h)
        for i in (0, 1):
            link = re.search(rf'href="(mailto:p{i}@test[^"]+)"', h).group(1)
            self.assertLess(len(link), 1900)  # longer is cut by mail programs on a computer
            pw = unquote(link).split("סיסמה ראשונה: ")[1].split("\r\n")[0]
            r = A.app.test_client().post("/login", data={"email": f"p{i}@test", "password": f" {pw} "})  # copied with spaces
            self.assertTrue(r.headers["Location"].endswith("/change-password"))

    def test_switch_on_sends_test_mail_then_invitations(self):
        with mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            h = self.switch_on()
            send = smtp.return_value.__enter__.return_value.send_message
            self.assertEqual([c[0][0]["To"] for c in send.call_args_list], ["admin@test"])
            self.assertIn("ההזמנות נשלחות במייל", h)
            h = self.invite()
            self.assertEqual([c[0][0]["To"] for c in send.call_args_list][1:], ["p0@test", "p1@test"])
        self.assertIn("✓ נשלח", h)
        self.assertNotIn("wa.me", h)

    def test_queued_notices_stay_off(self):
        import mail_sender
        with mock.patch("mail_sender.smtplib.SMTP_SSL"):
            self.switch_on()
            self.assertEqual(mail_sender.deliver("x@test", "s", "b"), ("dry_run", None))

    def test_failed_test_mail_leaves_it_off(self):
        with mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            smtp.return_value.__enter__.return_value.login.side_effect = smtplib.SMTPAuthenticationError(535, b"no")
            h = self.switch_on()
        self.assertIn("סיסמת האפליקציה", h)
        self.assertIn("הפעלת הזמנות במייל", h)
        os.environ.pop("GMAIL_USER")
        self.assertIn("חסרים ב-Render", self.switch_on())

    def test_gmail_unreachable_tried_once(self):
        with mock.patch("mail_sender.smtplib.SMTP_SSL"):
            self.switch_on()
        with mock.patch("mail_sender.smtplib.SMTP_SSL", side_effect=TimeoutError) as smtp:
            h = self.invite()
        self.assertEqual(smtp.call_count, 1)
        self.assertEqual(h.count("לא נשלח: השרת לא הצליח להתחבר"), 2)

    def test_switch_admin_only(self):
        self.assertEqual(self.login("sup@test").post("/sites/1/contacts/invite-mail").status_code, 403)
        self.assertNotIn("invite-mail", self.login("sup@test").get("/sites/1/contacts").get_data(as_text=True))

    def test_job_title_is_not_a_role(self):
        """A job title from a contacts file gives almost no access: a system role is picked before the invitation."""
        cid = self.ids[0]
        with A.app.app_context():
            A.db().execute("UPDATE memberships SET site_role='מהנדס ביצוע' WHERE contact_id=?", (cid,))
            A.db().commit()
        admin = self.login("admin@test")
        h = admin.post("/sites/1/contacts/invite", data={"ids": [str(cid)]}).get_data(as_text=True)
        self.assertIn("לא נבחר תפקיד במערכת", h)
        h = admin.post(f"/sites/1/contacts/{cid}/login", follow_redirects=True).get_data(as_text=True)
        self.assertIn("לא נבחר תפקיד במערכת", h)
        with A.app.app_context():
            self.assertIsNone(A.db().execute("SELECT password_hash FROM contacts WHERE id=?", (cid,)).fetchone()[0])
        h = admin.post(f"/sites/1/contacts/{cid}/login", data={f"sysrole_{cid}": A.PM_CON}).get_data(as_text=True)
        self.assertIn(A.PM_CON, h)
        pw = unquote(re.search(r'href="(mailto:[^"]+)"', h).group(1)).split("סיסמה ראשונה: ")[1].split("\r\n")[0]
        c = A.app.test_client()
        c.post("/login", data={"email": "p0@test", "password": pw})
        c.post("/change-password", data={"new": "my-own-pass", "again": "my-own-pass"})
        self.assertEqual(c.get("/desk").status_code, 200)
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)

    def test_test_mail_and_page_show_the_invitation_that_is_sent(self):
        """The administrator reads the wording first: the test mail and the role's page hold what is really sent."""
        with mock.patch("mail_sender.smtplib.SMTP_SSL") as smtp:
            with A.app.app_context():
                A.db().execute("UPDATE memberships SET site_role=? WHERE contact_id IN (?,?)", (A.PM_CON, *self.ids[:2]))
                A.db().commit()
            self.switch_on()
            send = smtp.return_value.__enter__.return_value.send_message
            self.invite()
            test, real = (send.call_args_list[i][0][0].get_content().replace("\r\n", "\n") for i in (0, 1))
        guide = real[real.index("איך מתחילים (מנהל פרויקט (קבלן))"):].strip()
        page = self.login("admin@test").get("/sites/1/roles", query_string={"role": A.PM_CON}).get_data(as_text=True)
        for said in (test, html.unescape(page)):
            self.assertIn(guide, said)
            self.assertIn("בכניסה הראשונה תתבקש לבחור סיסמה משלך", said)

"""Signing in once without a password, with a code sent to the person's mail."""
import datetime as dt
import re
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class EasyLoginTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.cid = d.execute("INSERT INTO contacts(email, first_name) VALUES ('ron@test','רון')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (self.cid,))
            d.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, 'x')", (A.INVITE_MAIL_KEY,))
            d.commit()
        self.mail = []
        p = mock.patch.object(A, "send_aside", side_effect=lambda to, subject, body: self.mail.append((to, subject, body)))
        p.start()
        self.addCleanup(p.stop)

    def invite(self):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")):
            self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/login")

    def sql(self, q, *a):
        with A.app.app_context():
            A.db().execute(q, a)
            A.db().commit()

    def signed_in(self, c):
        return c.get("/sites/1?full=1").status_code == 200

    def code(self, c=None, email="ron@test"):
        (c or A.app.test_client()).post("/login/code", data={"email": email, "send": "1"})
        return re.search(r"\d{6}", self.mail[-1][1]).group(0)

    def test_code_from_the_mail(self):
        self.invite()
        c = A.app.test_client()
        code = self.code(c, " Ron@Test ")
        self.assertEqual(self.mail[-1][0], "ron@test")
        r = c.post("/login/code", data={"email": "ron@test", "code": f" {code[:3]} {code[3:]} "})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("change-password", r.headers["Location"])  # the first password was never used, and is not in the way
        self.assertIn("פעיל</span>", self.login("admin@test").get("/sites/1/contacts").get_data(as_text=True))
        self.assertTrue(self.signed_in(c))
        again = A.app.test_client()
        again.post("/login/code", data={"email": "ron@test", "code": code})
        self.assertFalse(self.signed_in(again))

    def test_code_tries_time_and_number(self):
        self.invite()
        c = A.app.test_client()
        code = self.code(c)
        wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
        for _ in range(A.CODE_TRIES):
            self.assertIn("הקוד שגוי", c.post("/login/code", data={"email": "ron@test", "code": wrong}).get_data(as_text=True))
        c.post("/login/code", data={"email": "ron@test", "code": code})
        self.assertFalse(self.signed_in(c))  # too many tries: the right one is late
        n = len(self.mail)
        c.post("/login/code", data={"email": "ron@test", "send": "1"})
        self.assertEqual(len(self.mail), n)  # not twice in a minute
        for _ in range(8):
            self.sql("UPDATE login_codes SET sent_at=sent_at-61")
            c.post("/login/code", data={"email": "ron@test", "send": "1"})
        self.assertEqual(len(self.mail), A.CODES_PER_HOUR)
        self.sql("UPDATE login_codes SET sent_at=sent_at-3600")
        code = self.code(c)
        self.sql("UPDATE login_codes SET expires_at=?", dt.datetime.now().timestamp() - 1)
        c.post("/login/code", data={"email": "ron@test", "code": code})
        self.assertFalse(self.signed_in(c))

    def test_code_is_this_persons_only_and_says_nothing(self):
        self.invite()
        code = self.code()
        c = A.app.test_client()
        c.post("/login/code", data={"email": "sup@test", "code": code})
        self.assertFalse(self.signed_in(c))
        n = len(self.mail)
        bare = lambda e, r: r.get_data(as_text=True).replace(e, "")
        a = bare("ron@test", c.post("/login/code", data={"email": "ron@test", "send": "1"}))
        b = bare("nobody@test", c.post("/login/code", data={"email": "nobody@test", "send": "1"}))
        self.assertEqual(a, b)
        self.sql("INSERT INTO contacts(email, first_name) VALUES ('listed@test','רשום')")  # in contacts, never invited
        c.post("/login/code", data={"email": "listed@test", "send": "1"})
        self.assertEqual(len(self.mail), n)

    def test_no_code_while_mail_is_off(self):
        self.sql("DELETE FROM app_settings WHERE key=?", A.INVITE_MAIL_KEY)
        with mock.patch.dict("os.environ", {"APP_MAIL_SEND_ENABLED": ""}):
            self.assertNotIn("חד-פעמית", A.app.test_client().get("/login").get_data(as_text=True))
            self.assertEqual(A.app.test_client().get("/login/code").status_code, 302)

    def test_from_another_site_or_an_old_page(self):
        self.invite()
        before = A.app.config["WTF_CSRF_ENABLED"]
        A.app.config["WTF_CSRF_ENABLED"] = True
        self.addCleanup(A.app.config.__setitem__, "WTF_CSRF_ENABLED", before)
        c, n = A.app.test_client(), len(self.mail)
        for headers in ({"Origin": "https://evil.test"}, {}):
            self.assertEqual(c.post("/login/code", data={"email": "ron@test", "send": "1"}, headers=headers).status_code, 302)
        self.assertEqual(len(self.mail), n)
        here = {"Origin": "http://localhost", "Sec-Fetch-Site": "same-origin"}  # the page's cookie is gone
        c.post("/login/code", data={"email": "ron@test", "send": "1"}, headers=here)
        code = re.search(r"\d{6}", self.mail[-1][1]).group(0)
        c = A.app.test_client()
        r = c.post("/login/code", data={"email": "ron@test", "code": code}, headers=here)
        c.get(r.headers["Location"])
        self.assertTrue(self.signed_in(c))

"""Signing in with the first password of an invitation, however it was copied or typed."""
import re

import app as A
from tests.test_app import AppTestCase
from werkzeug.security import generate_password_hash

PW = "abcde23456"


class LoginInvitedTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.person("new@test", 1)

    def person(self, email, temp, pw=PW):
        with A.app.app_context():
            A.db().execute("INSERT INTO contacts(email, first_name, password_hash, must_change_password) VALUES (?,?,?,?)",
                           (email, "חדש", generate_password_hash(pw) if pw else None, temp))
            A.db().commit()

    def enter(self, email, pw):
        return A.app.test_client().post("/login", data={"email": email, "password": pw})

    def test_first_password_as_people_copy_it(self):
        for pw in (PW, f" {PW}\n", PW.capitalize(), PW.upper(), "\u200f" + PW, f"\u2068{PW}\u2069", PW + "\u200b", "סיסמה ראשונה: " + PW):
            self.assertIn("/change-password", self.enter("new@test", pw).headers.get("Location", ""), repr(pw))
        for email in ("New@Test ", "\u200enew@test\u200f", "mailto:new@test"):
            self.assertEqual(self.enter(email, PW).status_code, 302, repr(email))

    def test_wrong_password_stays_out_and_says_what_to_do(self):
        for pw in ("abcde23457", "", ":", "x" + PW):
            self.assertEqual(self.enter("new@test", pw).status_code, 200, repr(pw))
        page = self.enter("new@test", "nope").get_data(as_text=True)
        self.assertIn("פרטי ההתחברות שגויים", page)
        self.assertIn("בהזמנה האחרונה", page)
        self.assertIn('value="new@test"', page)
        self.assertNotIn("nope", page)
        other = self.enter("nobody@test", "nope").get_data(as_text=True)  # does not tell who has a login
        bare = lambda html: re.sub(r'name="csrf_token" value="[^"]*"|(new|nobody)@test', "", html)
        self.assertEqual(bare(page), bare(other))

    def test_a_chosen_password_is_exact(self):
        self.person("old@test", 0)
        for pw in (PW, PW + " ", "\u200f" + PW):  # what cannot be seen in the field does not count
            self.assertEqual(self.enter("old@test", pw).status_code, 302, repr(pw))
        for pw in (PW.upper(), PW.capitalize(), "סיסמה: " + PW, PW + "x"):
            self.assertEqual(self.enter("old@test", pw).status_code, 200, repr(pw))

    def test_same_address_twice_in_different_case(self):
        self.person("Twice@test", 0, None)
        self.person("twice@test", 1)
        self.assertEqual(self.enter("twice@test", PW).status_code, 302)

    def test_choosing_a_password_keeps_no_unseen_space(self):
        c = A.app.test_client()
        c.post("/login", data={"email": "new@test", "password": PW})
        c.post("/change-password", data={"new": "MyOwnPass1 ", "again": "MyOwnPass1"})
        self.assertEqual(self.enter("new@test", "MyOwnPass1").status_code, 302)
        self.assertEqual(self.enter("new@test", PW).status_code, 200)


class LoginPageLeftOpenTests(AppTestCase):
    """With the form token on, as on the live site: the phone kept the page and dropped its cookie."""
    def setUp(self):
        super().setUp()
        before = A.app.config.get("WTF_CSRF_ENABLED", True)
        A.app.config["WTF_CSRF_ENABLED"] = True
        self.addCleanup(A.app.config.__setitem__, "WTF_CSRF_ENABLED", before)
        self.data = {"email": "admin@test", "password": "pw", "csrf_token": "of-a-page-opened-yesterday"}

    def enter(self, **headers):
        c = A.app.test_client()
        r = c.post("/login", data=self.data, base_url="https://localhost", headers=headers)
        return c, r

    def test_right_password_gets_in(self):
        for headers in ({"Origin": "https://localhost"}, {"Origin": "https://localhost", "Sec-Fetch-Site": "same-origin"}, {"Origin": "null", "Sec-Fetch-Site": "same-origin"}):
            c, r = self.enter(**headers)
            self.assertTrue(r.headers["Location"].endswith("/login?signed=1"), headers)
            self.assertTrue(c.get(r.headers["Location"], base_url="https://localhost").headers["Location"].endswith("/"))
            self.assertEqual(c.get("/admin", base_url="https://localhost").status_code, 200)

    def test_wrong_password_says_so(self):
        self.data["password"] = "nope"
        self.assertIn("פרטי ההתחברות שגויים", self.enter(Origin="https://localhost")[1].get_data(as_text=True))

    def test_another_site_cannot_sign_someone_in(self):
        for headers in ({"Origin": "https://evil.test"}, {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {}):
            c, r = self.enter(**headers)
            self.assertIn("login", r.headers["Location"])
            self.assertEqual(c.get("/admin", base_url="https://localhost").status_code, 302)

    def test_other_forms_still_need_the_token(self):
        c, _ = self.enter(Origin="https://localhost")
        r = c.post("/change-password", data={"current": "pw", "new": "another-pass", "again": "another-pass"}, base_url="https://localhost")
        self.assertEqual(r.status_code, 302)
        self.data["password"] = "another-pass"
        self.assertEqual(self.enter(Origin="https://localhost")[1].status_code, 200)

    def test_a_browser_that_sends_no_referrer(self):
        c = A.app.test_client()
        page = c.get("/login", base_url="https://localhost").get_data(as_text=True)
        self.data["csrf_token"] = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = c.post("/login", data=self.data, base_url="https://localhost")
        self.assertNotIn("login", r.headers["Location"])
        page = c.get("/change-password", base_url="https://localhost").get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = c.post("/change-password", data={"current": "pw", "new": "another-pass", "again": "another-pass", "csrf_token": token}, base_url="https://localhost")
        self.data["password"] = "another-pass"
        self.assertEqual(self.enter(Origin="https://localhost")[1].status_code, 302)

    def test_a_browser_that_keeps_no_cookie_is_told_so(self):
        c = A.app.test_client(use_cookies=False)
        r = c.post("/login", data=self.data, base_url="https://localhost", headers={"Origin": "https://localhost"})
        self.assertIn("Cookies", c.get(r.headers["Location"], base_url="https://localhost").get_data(as_text=True))

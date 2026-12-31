"""Security basics: session key, CSRF on every POST form, no personal details in the code.
Run from the app folder:  python3 -m unittest discover -s tests -p "test_security.py" """
import os
import re
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # each CSRF test below turns it on for itself

TOKEN = re.compile(r'name="csrf_token" value="([^"]+)"')


class SecretKeyTests(unittest.TestCase):
    def test_key_from_environment_wins(self):
        old = os.environ.get("APP_SECRET")
        os.environ["APP_SECRET"] = "from-env"
        try:
            self.assertEqual(A._secret_key(), "from-env")
        finally:
            if old is None:
                del os.environ["APP_SECRET"]
            else:
                os.environ["APP_SECRET"] = old

    def test_without_environment_a_random_key_is_made_once_and_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.pop("APP_SECRET", None)
            os.environ["APP_SECRET_FILE"] = os.path.join(tmp, "key")
            try:
                first, second = A._secret_key(), A._secret_key()
            finally:
                del os.environ["APP_SECRET_FILE"]
                if old is not None:
                    os.environ["APP_SECRET"] = old
        self.assertEqual(first, second)
        self.assertGreaterEqual(len(first), 32)
        self.assertNotEqual(first, "dev-only")

    def test_no_fixed_key_in_the_code(self):
        with open(os.path.join(os.path.dirname(HERE), "app.py"), encoding="utf-8") as fh:
            self.assertNotIn('"dev-only"', fh.read())


class PersonalDetailsTests(unittest.TestCase):
    def test_owner_contact_is_not_written_in_the_code(self):
        with open(os.path.join(os.path.dirname(HERE), "app.py"), encoding="utf-8") as fh:
            src = fh.read()
        self.assertIsNone(re.search(r'"APP_DEV_EMAIL",\s*"[^"]+@', src))
        self.assertIsNone(re.search(r'"APP_DEV_MOBILE",\s*"\d', src))


class CsrfTests(AppTestCase):
    def setUp(self):
        super().setUp()
        A.app.config["WTF_CSRF_ENABLED"] = True

    def tearDown(self):
        A.app.config["WTF_CSRF_ENABLED"] = False
        super().tearDown()

    def test_post_without_token_is_refused_and_returns_to_sign_in(self):
        c = A.app.test_client()
        r = c.post("/login", data={"email": "sup@test", "password": "pw"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])
        with c.session_transaction() as s:
            self.assertNotIn("cid", s)  # not signed in by a refused form
        self.assertIn("יש להיכנס שוב", c.get(r.headers["Location"]).get_data(as_text=True))

    def test_stale_form_of_a_signed_in_person_goes_back_to_its_page(self):
        c = A.app.test_client()
        token = TOKEN.search(c.get("/login").get_data(as_text=True)).group(1)
        c.post("/login", data={"email": "sup@test", "password": "pw", "csrf_token": token})
        r = c.post("/sites/1/held/dismiss", data={"ids": "1", "csrf_token": "old"},
                   headers={"Referer": "http://localhost/sites/1/protocol-desk"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/sites/1/protocol-desk"))
        self.assertIn("בצעו שוב את הפעולה", c.get(r.headers["Location"]).get_data(as_text=True))
        # a referrer on another host is never followed
        r = c.post("/sites/1/held/dismiss", data={"csrf_token": "old"}, headers={"Referer": "https://evil.test/x"})
        self.assertNotIn("evil", r.headers["Location"])

    def test_sign_in_cookie_survives_closing_the_browser(self):
        c = A.app.test_client()
        token = TOKEN.search(c.get("/login").get_data(as_text=True)).group(1)
        r = c.post("/login", data={"email": "sup@test", "password": "pw", "csrf_token": token})
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("Expires=", cookie)

    def test_fetch_post_without_token_gets_json(self):
        r = A.app.test_client().post("/login", data={"email": "sup@test", "password": "pw"},
                                     headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])

    def test_every_post_form_on_a_page_carries_the_token(self):
        c = A.app.test_client()
        html = c.get("/login").get_data(as_text=True)
        forms = re.findall(r"<form\b[^>]*method=[\"']?post[^>]*>", html, re.I)
        self.assertTrue(forms)
        self.assertEqual(len(TOKEN.findall(html)), len(forms))

    def test_login_with_the_page_token_works_and_pages_keep_working(self):
        c = A.app.test_client()
        token = TOKEN.search(c.get("/login").get_data(as_text=True)).group(1)
        r = c.post("/login", data={"email": "sup@test", "password": "pw", "csrf_token": token})
        self.assertEqual(r.status_code, 302)
        page = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)
        posts = re.findall(r"<form\b[^>]*method=[\"']?post[^>]*>", page, re.I)
        self.assertEqual(len(TOKEN.findall(page)), len(posts))

    def test_token_of_another_browser_is_refused(self):
        other = A.app.test_client()
        stolen = TOKEN.search(other.get("/login").get_data(as_text=True)).group(1)
        c = A.app.test_client()
        r = c.post("/login", data={"email": "sup@test", "password": "pw", "csrf_token": stolen})
        self.assertIn("/login", r.headers.get("Location", ""))
        with c.session_transaction() as s:
            self.assertNotIn("cid", s)

    def test_scheduled_runs_are_get_and_not_affected(self):
        for endpoint in ("mail_poll", "tasks_auto_merge_all"):
            rule = next(r for r in A.app.url_map.iter_rules() if r.endpoint == endpoint)
            self.assertNotIn("POST", rule.methods, endpoint)


if __name__ == "__main__":
    unittest.main()

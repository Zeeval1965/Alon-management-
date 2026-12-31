"""The active site: one site per sign-in. Opening a page of another site asks first, and a change sent
from an old tab of another site is not saved."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

NAV = {"Sec-Fetch-Dest": "document"}
FETCH = {"X-Requested-With": "fetch", "Accept": "application/json"}


class ActiveSiteTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('ורשה')")
            sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'מפקח')", (sup,))
            for site, code in ((1, "H1"), (2, "W1")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (?,?,'כללי','משימה','פתוחה','2026-11-01')", (site, code))
            d.commit()
            self.t1 = d.execute("SELECT id FROM tasks WHERE public_no='H1'").fetchone()[0]
            self.t2 = d.execute("SELECT id FROM tasks WHERE public_no='W1'").fetchone()[0]

    def _status(self, tid):
        with A.app.app_context():
            return A.db().execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0]

    def _in_site(self, site):
        c = self.login("sup@test")
        c.get(f"/switch-site?to={site}")
        return c

    def test_opening_a_page_of_another_site_asks_first(self):
        c = self._in_site(1)
        r = c.get("/sites/2?full=1", headers=NAV)
        self.assertEqual(r.status_code, 302)
        self.assertIn("/switch-site?", r.headers["Location"])
        self.assertIn("ask=1", r.headers["Location"])
        html = c.get(r.headers["Location"]).get_data(as_text=True)
        self.assertIn("אתה עובד כרגע באתר", html)
        self.assertIn("מעבר לאתר ורשה", html)
        self.assertIn("הישארות באתר הלל הזקן 14", html)
        with c.session_transaction() as s:
            self.assertEqual(s["last_site_id"], 1)  # asking changes nothing

    def test_confirming_moves_and_goes_on_to_the_page(self):
        c = self._in_site(1)
        r = c.post("/switch-site", data={"to": 2, "next": "/sites/2/protocols"})
        self.assertEqual(r.headers["Location"], "/sites/2/protocols")
        with c.session_transaction() as s:
            self.assertEqual(s["last_site_id"], 2)
        self.assertEqual(c.get("/sites/2?full=1", headers=NAV).status_code, 200)

    def test_next_of_another_site_or_outside_is_not_followed(self):
        c = self._in_site(1)
        self.assertEqual(c.post("/switch-site", data={"to": 2, "next": "/sites/1"}).headers["Location"], "/sites/2/today")
        self.assertEqual(c.post("/switch-site", data={"to": 2, "next": "https://evil.test/"}).headers["Location"], "/sites/2/today")

    def test_same_site_pages_files_and_updates_pass(self):
        c = self._in_site(1)
        self.assertEqual(c.get("/sites/1?full=1", headers=NAV).status_code, 200)
        self.assertEqual(c.get("/sites/2/intake/status", headers={"Sec-Fetch-Dest": "empty"}).status_code, 200)

    def test_from_a_page_of_no_site_the_choice_is_deliberate(self):
        c = self._in_site(1)
        r = c.get("/sites/2?full=1", headers={**NAV, "Referer": "http://localhost/choose-site"})
        self.assertEqual(r.status_code, 200)

    def test_change_from_an_old_tab_is_not_saved(self):
        c = self._in_site(2)  # the person moved to ורשה in another tab; this tab still shows הלל הזקן
        r = c.post(f"/tasks/{self.t1}/status", data={"status": "בוצע"},
                   headers={**FETCH, "Referer": "http://localhost/sites/1"})
        self.assertEqual(r.status_code, 409)
        self.assertIn("השינוי לא נשמר", r.get_json()["message"])
        self.assertEqual(self._status(self.t1), "פתוחה")
        r = c.post(f"/tasks/{self.t1}/status", data={"status": "בוצע"}, headers={"Referer": "http://localhost/sites/1?f=all"})
        self.assertEqual(r.status_code, 303)
        self.assertIn("blocked=1", r.headers["Location"])
        self.assertEqual(self._status(self.t1), "פתוחה")
        html = c.get(r.headers["Location"]).get_data(as_text=True)
        self.assertIn("השינוי לא נשמר", html)

    def test_change_from_the_active_site_is_saved(self):
        c = self._in_site(1)
        r = c.post(f"/tasks/{self.t1}/status", data={"status": "בוצע"},
                   headers={**FETCH, "Referer": "http://localhost/sites/1"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self._status(self.t1), "בוצע")

    def test_cannot_switch_to_a_site_not_ones_own(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('בית כנסת')")
            A.db().commit()
        c = self._in_site(1)
        self.assertEqual(c.get("/switch-site?to=3&ask=1").status_code, 403)
        self.assertEqual(c.post("/switch-site", data={"to": 3}).status_code, 403)

    def test_admin_from_general_administration_is_not_stopped(self):
        c = self.login("admin@test")
        c.get("/switch-site?to=1")
        r = c.get("/sites/2/manage", headers={**NAV, "Referer": "http://localhost/admin"})
        self.assertNotEqual(r.status_code, 302)
        r = c.post("/admin/sites/2/rename", data={"name": "ורשה 2"}, headers={"Referer": "http://localhost/admin"})
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT name FROM sites WHERE id=2").fetchone()[0], "ורשה 2")

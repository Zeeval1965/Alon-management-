"""The switches of the roles page: each one really opens and closes what its line says, in a real sign-in, on every site;
only the administrator sets them."""
import json

from test_app import AppTestCase
import app as A
import role_caps as RC
from werkzeug.security import generate_password_hash

CON, SUP = "קבלן", "מפקח"


class SwitchTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT OR IGNORE INTO sites(id, name) VALUES (2, 'אתר שני')")
            self.ids = {}
            for email, role in (("con@test", CON), ("lead@test", SUP), ("seen@test", "יועצים")):
                c = self.ids[email] = d.execute("INSERT INTO contacts(email, first_name, mobile, password_hash) VALUES (?,?,'052-7654321',?)",
                                                (email, email[:3], generate_password_hash("x"))).lastrowid
                for site in (1, 2):
                    d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)", (site, c, role))
            self.draft, self.task, self.own = {}, {}, {}
            for site in (1, 2):
                rows = json.dumps([{"number": "1", "topic": "שלד", "task": "יציקה"}], ensure_ascii=False)
                self.draft[site] = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, source_name, staged_rows) VALUES "
                                             "(?,'ביצוע','2026-12-08','draft','waiting.pdf',?)", (site, rows)).lastrowid
                for keep, no in ((self.task, 900 + site), (self.own, 950 + site)):
                    keep[site] = d.execute("INSERT INTO tasks(site_id, public_no, text, topic, status) VALUES (?,?,'משימה של אחר','שלד','פתוחה')", (site, no)).lastrowid
                for e in ("con@test", "lead@test"):
                    d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name) VALUES (?,?,'x')", (self.own[site], self.ids[e]))
            d.commit()

    def person(self, email):
        c = A.app.test_client()
        c.post("/login", data={"email": email, "password": "x"})
        return c

    def save(self, role, caps, **more):
        if not more:
            self.login("admin@test").post("/sites/1/roles", data={"role": role})  # from all closed: only what is asked, and what it needs
        return self.login("admin@test").post("/sites/1/roles", data={"role": role, "cap": list(caps), **more}, follow_redirects=True)

    def caps(self, role, site=1):
        with A.app.app_context():
            return RC.caps_of(role, site)

    def may(self, c, cap, site):
        """What really happens to this person when they try what the line says."""
        p = f"/sites/{site}/"
        page = {"tasks": "search", "index": "recipients", "summaries": "summaries", "decisions": "decisions", "plans": "plans",
                "progress": "progress", "protocols": "protocols", "supervision": "supervision", "today": "today", "money": "payments",
                "board": "supervisor-board", "contacts": "contacts", "protocols_edit": "protocol-desk", "plans_edit": "plans/settings",
                "remind": "remind"}
        form = {"decisions_edit": p + "decisions", "supervision_edit": p + "supervision", "money_edit": p + "payments",
                "progress_edit": p + "progress", "comment": f"/tasks/{self.own[site]}/comments"}
        if cap in page:
            return c.get(p + page[cap]).status_code == 200
        elif cap == "drafts":
            code = c.get(f"/meetings/{self.draft[site]}/view").status_code
        elif cap in ("emails", "phones"):
            r = c.get(p + "contacts")
            return r.status_code == 200 and ("seen@test" if cap == "emails" else "7654321") in r.get_data(as_text=True)
        elif cap == "tasks_edit":
            code = c.post(f"/tasks/{self.task[site]}/status", data={"status": "פתוחה"}).status_code
        elif cap == "tasks_close":
            code = c.post(f"/tasks/{self.task[site]}/cancel", data={"next": p}).status_code
        elif cap == "plans_upload":
            with A.app.app_context():
                for e in ("con@test", "lead@test"):
                    A.db().execute("INSERT OR IGNORE INTO plan_people(site_id, contact_id, discipline) VALUES (?,?,'אדריכלות')", (site, self.ids[e]))
                A.db().commit()
            code = c.post(p + "plans/upload", data={"discipline": "אדריכלות"}).status_code
        elif cap == "contacts_edit":
            code = c.get(f"/contacts/{self.ids['seen@test']}/edit").status_code
        else:
            code = c.post(form[cap], data={}).status_code
        self.assertIn(code, (200, 204, 302, 303, 400, 403), (cap, code))
        return code != 403

    def test_each_switch_opens_what_it_says_on_every_site(self):
        for cap in RC.ALL:
            self.save(CON, {cap})
            has = self.caps(CON)
            self.assertIn(cap, has)
            c = self.person("con@test")
            for site in (1, 2):
                c.get(f"/switch-site?to={site}")
                for x in RC.ALL:
                    if x in ("money_edit",) and "money" not in has:
                        continue
                    self.assertEqual(self.may(c, x, site), x in has, (f"only {cap}", x, site))

    def test_each_switch_closes_for_the_supervisor(self):
        for cap in RC.ALL:
            self.save(SUP, set(), reset="1")
            self.save(SUP, set(RC.ALL) - {cap}, keep="1")
            has = self.caps(SUP)
            self.assertNotIn(cap, has)
            c = self.person("lead@test")
            for x in RC.ALL:
                self.assertEqual(self.may(c, x, 2), x in has, (f"without {cap}", x))

    def test_signing_in_never_ends_on_a_refusal(self):
        for role, email in ((CON, "con@test"), (SUP, "lead@test")):
            for caps in (set(), {"plans"}, {"tasks"}, {"today"}, {"tasks_edit"}, {"money"}):
                self.save(role, caps)
                c = self.person(email)
                for path in ("/", "/choose-site", "/desk", "/my-items", "/switch-site?to=1"):
                    r = c.get(path, follow_redirects=True)
                    self.assertEqual(r.status_code, 200, (role, caps, path))
                own = c.get(f"/tasks/{self.own[1]}")
                self.assertEqual(own.status_code, 200, (role, caps))
                self.assertEqual(c.get(f"/tasks/{self.task[1]}").status_code, 200 if "tasks" in self.caps(role) else 403)

    def test_what_goes_together(self):
        self.save(CON, {"tasks_close"})
        self.assertEqual(self.caps(CON), {"tasks", "tasks_edit", "tasks_close"})
        self.login("admin@test").post("/sites/1/roles", data={"role": CON, "cap": ["tasks_edit", "tasks_close"]})  # the reading was turned off: what needs it goes with it
        self.assertEqual(self.caps(CON), set())

    def test_closing_by_status_needs_the_closing_switch(self):
        self.save(CON, {"tasks_edit"})
        c = self.person("con@test")
        c.post(f"/tasks/{self.task[1]}/status", data={"status": "בוצע"})
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (self.task[1],)).fetchone()[0], "פתוחה")
            self.assertIsNotNone(A.db().execute("SELECT 1 FROM task_closure_pending WHERE task_id=?", (self.task[1],)).fetchone())
        r = c.post(f"/tasks/{self.task[1]}/edit", data={"text": "א", "topic": "ב", "status": "בוצע", "target": "", "who": ""})
        self.assertEqual(r.status_code, 403)

    def test_only_the_administrator_sets_them(self):
        lead = self.person("lead@test")
        self.assertEqual(lead.get("/sites/1/roles").status_code, 403)
        self.assertEqual(lead.post("/sites/1/roles", data={"role": SUP, "cap": list(RC.ALL)}).status_code, 403)

    def test_who_edits_contacts_gives_no_more_than_they_have(self):
        self.save(CON, {"contacts_edit"})
        c = self.person("con@test")
        for who in ("con@test", "seen@test"):
            r = c.post(f"/contacts/{self.ids[who]}/roles/add", data={"site_id": 1, "site_role": SUP})
            self.assertEqual(r.status_code, 403)
        self.save(CON, set(), reset="1")

    def test_saved_reset_and_logged(self):
        before = self.caps(CON)
        h = self.save(CON, before | {"money"}, keep="1").get_data(as_text=True)
        self.assertIn("נפתח: חשבונות, לוח זמנים ומפת בניינים", h)
        self.assertIn("פתוח לך גם: חשבונות, לוח זמנים ומפת בניינים.", h)  # the invitation says what is really open
        self.assertIn('href="/sites/1/payments"', self.person("con@test").get("/desk").get_data(as_text=True))
        with A.app.app_context():
            self.assertEqual(json.loads(A.db().execute("SELECT value FROM app_settings WHERE key='role_caps'").fetchone()[0]), {CON: {"money": 1}})
            self.assertEqual({r[0] for r in A.db().execute("SELECT site_id FROM audit_log WHERE action='שינוי הרשאות'")}, {1, 2})
        self.assertIn("נסגר", self.save(CON, set(), reset="1").get_data(as_text=True))
        self.assertEqual(self.caps(CON), before)

    def test_an_older_rule_of_one_site_gives_way(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO app_settings(key, value) VALUES ('perm:2', ?)", (json.dumps({CON: {"read": ["tasks"], "write": []}}, ensure_ascii=False),))
            A.db().commit()
        self.assertNotIn("plans", self.caps(CON, 2))
        self.assertIn("אתר שני", self.login("admin@test").get("/sites/1/roles", query_string={"role": CON}).get_data(as_text=True))
        self.save(CON, self.caps(CON, 1))
        self.assertEqual(self.caps(CON, 1), self.caps(CON, 2))
        self.assertIn("plans", self.caps(CON, 2))

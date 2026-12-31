"""The contractor's project manager reads protocols (published only), supervision reports, "היום" and the contact details
of the site's people (the user's pick, 2026-12-29), and changes nothing."""
import json

from test_app import AppTestCase
import app as A
from werkzeug.security import generate_password_hash


class PmContractorTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for email, role in (("pm@test", A.PM_CON), ("con@test", "קבלן"), ("dev@test", A.PM_DEV)):
                c = d.execute("INSERT INTO contacts(email, first_name, mobile, password_hash) VALUES (?,?,?,?)",
                              (email, "איש", "052-7654321", generate_password_hash("x"))).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (c, role))
            rows = lambda w: json.dumps([{"number": "1", "topic": "שלד", "task": w}], ensure_ascii=False)
            self.pub = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, source_name, staged_rows) VALUES "
                                 "(1,'ביצוע','2026-12-01','published','approved.pdf',?)", (rows("יציקה שאושרה"),)).lastrowid
            self.draft = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, source_name, staged_rows) VALUES "
                                   "(1,'ביצוע','2026-12-08','draft','waiting.pdf',?)", (rows("יציקה שממתינה"),)).lastrowid
            t = d.execute("INSERT INTO tasks(site_id, public_no, text, topic, status) VALUES (1,'900','יציקה','שלד','בביצוע')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text) VALUES (?,?,'1','שלד','יציקה')", (t, self.pub))
            d.commit()

    def person(self, email):
        c = A.app.test_client()
        c.post("/login", data={"email": email, "password": "x"})
        return c

    def test_reads_published_protocols_only(self):
        c = self.person("pm@test")
        for path in ("protocols", "meetings", "protocol-search?q=יציקה"):
            r = c.get(f"/sites/1/{path}")
            self.assertEqual(r.status_code, 200, path)
            h = r.get_data(as_text=True)
            self.assertNotIn("waiting.pdf", h, path)
            self.assertNotIn("שממתינה", h, path)
        h = c.get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("<small>approved</small>", h)
        self.assertNotIn("טיוטות", h)
        h = c.get(f"/meetings/{self.pub}/view").get_data(as_text=True)
        self.assertIn("בביצוע", h)
        self.assertNotIn("<select name=\"status\"", h)
        for path in (f"/meetings/{self.draft}/view", f"/meetings/{self.draft}/original", f"/meetings/{self.draft}/review", "/sites/1/meetings/new"):
            self.assertIn(c.get(path).status_code, (403, 404), path)
        self.assertEqual(c.get(f"/meetings/{self.draft}/view").status_code, 403)
        self.assertIn("waiting.pdf", self.person("dev@test").get("/sites/1/meetings").get_data(as_text=True))

    def test_menu_opens_what_he_may_see(self):
        h = self.person("pm@test").get("/desk").get_data(as_text=True)
        for path in ("today", "protocols", "supervision", "contacts"):
            self.assertIn(f'href="/sites/1/{path}"', h)
        h = self.person("con@test").get("/desk").get_data(as_text=True)
        for path in ("today", "protocols", "supervision"):
            self.assertNotIn(f'href="/sites/1/{path}"', h)

    def test_contacts_and_no_money_or_changes(self):
        c = self.person("pm@test")
        self.assertIn("7654321", c.get("/sites/1/contacts").get_data(as_text=True))
        self.assertNotIn("7654321", self.person("con@test").get("/sites/1/contacts").get_data(as_text=True))
        self.assertEqual(c.get("/sites/1/today").status_code, 200)
        for path in ("payments", "supervisor-board"):
            self.assertEqual(c.get(f"/sites/1/{path}").status_code, 403)
        self.assertEqual(c.post("/sites/1/supervision").status_code, 403)

    def test_saved_site_rules_are_opened_once(self):
        with A.app.app_context():
            d = A.db()
            d.execute("DELETE FROM app_settings WHERE key='pm_con_reading'")
            old = {A.PM_CON: {"read": ["tasks", "plans"], "write": []}, "קבלן": {"read": ["tasks"], "write": []}}
            d.execute("INSERT INTO app_settings(key, value) VALUES ('perm:1', ?)", (json.dumps(old, ensure_ascii=False),))
            A.open_pm_contractor_reading(d)
            self.assertEqual(A.role_sections(A.PM_CON, site_id=1), {"tasks", "plans", "protocols", "supervision"})
            self.assertEqual(A.role_sections("קבלן", site_id=1), {"tasks"})
            d.execute("UPDATE app_settings SET value=? WHERE key='perm:1'", (json.dumps(old, ensure_ascii=False),))
            A.open_pm_contractor_reading(d)  # closed later by the administrator: stays closed
            self.assertEqual(A.role_sections(A.PM_CON, site_id=1), {"tasks", "plans"})

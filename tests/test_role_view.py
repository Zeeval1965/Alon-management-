"""The page of what each role sees and does says exactly what the application lets a person of that role do."""
from test_app import AppTestCase
import app as A
import role_view
from werkzeug.security import generate_password_hash

SEE = {"כל המשימות של האתר, כולל של אחרים": "search", "אינדקס ההחלטות": "recipients", "רישום ההחלטות לפי נושא": "decisions",
       "תוכניות": "plans", "התקדמות לפי קומה ושלב": "progress", "פרוטוקולים שאושרו": "protocols", "דוחות פיקוח": "supervision",
       "חשבונות, לוח זמנים ומפת בניינים": "payments", "לוח בקרה מפקח": "supervisor-board", "מסך \"היום\"": "today"}


class RoleViewTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.roles = [r for r, _ in A.SYSTEM_ROLE_LABELS]
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO contacts(email, first_name, mobile) VALUES ('seen@test','נראה','052-7654321')")
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) SELECT 1, id, 'קבלן' FROM contacts WHERE email='seen@test'")
            self.task = d.execute("INSERT INTO tasks(site_id, public_no, text, topic, status) VALUES (1,'900','משימה של מישהו אחר','שלד','פתוחה')").lastrowid
            for i, r in enumerate(self.roles):
                c = d.execute("INSERT INTO contacts(email, first_name, password_hash) VALUES (?,?,?)",
                              (f"r{i}@test", "איש", generate_password_hash("x"))).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (c, r))
            d.commit()

    def abilities(self, role):
        with A.app.test_request_context():
            a = role_view.abilities(role, 1)
        return {x[1]: x[2] for x in a["see"]}, {x[1]: x[2] for x in a["do"]}, a["first"]

    def check(self, role, i):
        c = A.app.test_client()
        c.post("/login", data={"email": f"r{i}@test", "password": "x"})
        see, do, first = self.abilities(role)
        rules = {str(r): r for r in A.app.url_map.iter_rules()}
        for label, path in SEE.items():
            self.assertIn(f"/sites/<int:site_id>/{path}", rules, path)
            self.assertEqual(c.get(f"/sites/1/{path}").status_code == 200, see[label], (role, label))
        contacts = c.get("/sites/1/contacts").get_data(as_text=True)
        self.assertEqual("seen@test" in contacts, see["כתובות המייל של אנשי הקשר"], role)
        self.assertEqual("7654321" in contacts, see["מספרי הטלפון של אנשי הקשר"], role)
        self.assertTrue("משימה של מישהו אחר" in c.get("/sites/1/search?view=open").get_data(as_text=True), role)
        r = c.post(f"/tasks/{self.task}/status", data={"status": "בביצוע"})
        self.assertEqual(r.status_code != 403, do["שינוי סטטוס, יעד ואחראי של משימה"], role)
        self.assertEqual("שולחן העבודה" in first, bool(c.get("/desk").status_code == 200), role)

    def test_every_role_as_said(self):
        self.assertEqual(set(self.roles), set(role_view.WHO))
        for i, role in enumerate(self.roles):
            with self.subTest(role=role):
                self.check(role, i)

    def test_site_rule_changes_the_page_and_the_access(self):
        i = self.roles.index("קבלן")
        with A.app.app_context():
            A.db().execute("INSERT INTO app_settings(key, value) VALUES ('perm:1', ?)",
                           ('{"קבלן": {"read": ["tasks", "supervision"], "write": ["tasks"]}}',))
            A.db().commit()
        see, do, _ = self.abilities("קבלן")
        self.assertTrue(see["דוחות פיקוח"])
        self.assertFalse(see["תוכניות"])
        self.check("קבלן", i)

    def test_page(self):
        admin = self.login("admin@test")
        for role in self.roles:
            r = admin.get("/sites/1/roles", query_string={"role": role})
            self.assertEqual(r.status_code, 200)
            self.assertIn("במה יכול לטפל", r.get_data(as_text=True))
        self.assertEqual(self.login("sup@test").get("/sites/1/roles").status_code, 403)
        self.assertIn("/sites/1/roles", admin.get("/sites/1/contacts").get_data(as_text=True))

"""Weekly summary (option ג): the last seven days on the site as a short letter: closed this week, coming next
week, new and needing attention, and what waits for the person; one site only."""
import datetime as dt

from werkzeug.security import generate_password_hash

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class WeeklyTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            dev = d.execute("INSERT INTO contacts(email, first_name, password_hash) VALUES ('dev@test','יזם',?)",
                            (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יזם')", (dev,))
            rows = [(1, "w1", "יציקת תקרה קומה 2", "בוצע", None, day(-2), None),
                    (1, "w2", "נסגרה לפני חודש", "בוצע", None, day(-30), None),
                    (1, "w3", "הזמנת חלונות", "פתוחה", day(4), None, None),
                    (1, "w4", "בדיקת איטום", "פתוחה", day(-3), None, None),
                    (1, "w5", "בחירת גוון אלומיניום", "פתוחה", None, None, dev),
                    (2, "o1", "באתר אחר", "בוצע", None, day(-1), None)]
            for site, no, text, status, target, closed, who in rows:
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, closed_at, created_at) "
                                "VALUES (?,?,'כללי',?,?,?,?,?)", (site, no, text, status, target, closed, day(-40))).lastrowid
                if who:
                    d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,'',1,1)", (tid, who))
            d.commit()
        self.c = self.login("dev@test")
        self.html = self.c.get("/sites/1/weekly").get_data(as_text=True)

    def part(self, key):
        h = self.html
        i = h.index(f'id="wk-{key}"')
        return h[i:h.index("</section>", i)]

    def test_parts(self):
        self.assertIn("יציקת תקרה קומה 2", self.part("closed"))
        self.assertNotIn("נסגרה לפני חודש", self.part("closed"))
        self.assertIn("הזמנת חלונות", self.part("coming"))
        self.assertIn("בדיקת איטום", self.part("attention"))
        self.assertIn("עבר היעד השבוע", self.part("attention"))
        self.assertIn("בחירת גוון אלומיניום", self.part("mine"))
        self.assertIn("40 ימים", self.part("mine"))

    def test_one_site_only(self):
        self.assertNotIn("באתר אחר", self.html)

    def test_previous_week_and_menu(self):
        old = self.c.get("/sites/1/weekly?end=" + (dt.date.today() - dt.timedelta(days=28)).isoformat()).get_data(as_text=True)
        self.assertIn("נסגרה לפני חודש", old)
        self.assertIn("סיכום שבועי", self.c.get("/sites/1").get_data(as_text=True))

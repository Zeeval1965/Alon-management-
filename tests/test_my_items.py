"""הפריטים שלי מכל האתרים (option א): one list of the person's own open tasks on all their sites, split into
late, this week and later; only their sites and only their tasks."""
import datetime as dt

from werkzeug.security import generate_password_hash

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class MyItemsTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            d.execute("INSERT INTO sites(name) VALUES ('אתר זר')")
            me = d.execute("INSERT INTO contacts(email, first_name, password_hash) VALUES ('pmc@test','רון',?)",
                           (generate_password_hash("pw"),)).lastrowid
            other = d.execute("INSERT INTO contacts(email, first_name) VALUES ('x@test','אחר')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (me, A.PM_CON))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'קבלן')", (me,))
            rows = [(1, "a1", "הגשת תכנית אינסטלציה", day(-12), me, "פתוחה"),
                    (2, "b1", "דוגמת חיפוי לאישור", day(3), me, "פתוחה"),
                    (1, "a2", "גמר חזית מזרחית", day(40), me, "פתוחה"),
                    (1, "a3", "סגורה כבר", day(-5), me, "בוצע"),
                    (1, "a4", "של מישהו אחר", day(-5), other, "פתוחה"),
                    (3, "c1", "באתר שאינו שלי", day(-5), me, "פתוחה")]
            for site, no, text, target, cid, status in rows:
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date) VALUES (?,?,'כללי',?,?,?)",
                                (site, no, text, status, target)).lastrowid
                d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,'',1,1)",
                          (tid, cid))
            d.commit()
        self.c = self.login("pmc@test")
        self.html = self.c.get("/my-items").get_data(as_text=True)

    def box(self, key):
        h = self.html
        i = h.index(f'id="my-{key}"')
        return h[i:h.index("</section>", i)]

    def test_buckets(self):
        self.assertIn("הגשת תכנית אינסטלציה", self.box("late"))
        self.assertIn("באיחור 12 ימים", self.box("late"))
        self.assertIn("דוגמת חיפוי לאישור", self.box("week"))
        self.assertIn("בית העמודים", self.box("week"))
        self.assertIn("גמר חזית מזרחית", self.box("later"))

    def test_only_mine_open_and_my_sites(self):
        for text in ("סגורה כבר", "של מישהו אחר", "באתר שאינו שלי", "אתר זר"):
            self.assertNotIn(text, self.html)

    def test_menu_link_for_two_sites(self):
        h = self.c.get("/sites/1").get_data(as_text=True)
        # a contractor's person has the short menu of their desk, where "המשימות שלי" is the list over all sites
        self.assertIn('<a href="/my-items">המשימות שלי</a>', h)
        one = self.login("sup@test").get("/sites/1").get_data(as_text=True)
        self.assertNotIn("הפריטים שלי מכל האתרים", one)

    def test_row_opens_its_task_card(self):
        # a row opens the task's own card, after switching to the task's site
        tid = self.db_val("SELECT id FROM tasks WHERE public_no='b1'")
        self.assertIn(f"/switch-site?to=2&amp;next=/tasks/{tid}", self.box("week"))


class ManagedScopeTests(MyItemsTests):
    def test_supervisor_with_nothing_personal_starts_on_managed(self):
        h = self.login("sup@test").get("/my-items").get_data(as_text=True)
        self.assertIn("כל הפתוחות באתרים שאני מנהל", h)
        self.assertIn("הגשת תכנית אינסטלציה", h)  # someone else's task on the site the supervisor manages
        self.assertIn("של מישהו אחר", h)
        self.assertNotIn("דוגמת חיפוי לאישור", h)  # site 2 is not theirs
        self.assertNotIn("סגורה כבר", h)

    def test_supervisor_can_switch_to_mine(self):
        h = self.login("sup@test").get("/my-items?scope=mine").get_data(as_text=True)
        self.assertIn("אין כאן משימות שמשויכות אליך", h)

    def test_worker_has_no_switch(self):
        self.assertNotIn("כל הפתוחות באתרים שאני מנהל", self.html)

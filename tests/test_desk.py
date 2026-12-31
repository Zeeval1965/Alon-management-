"""שולחן העבודה (option א of the site structure by role): the contractor's people and the consultants get a home of
their own over all their sites and a short menu; whoever manages a site keeps today's screens."""
import datetime as dt

from werkzeug.security import generate_password_hash

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class DeskTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            con = d.execute("INSERT INTO contacts(email, first_name, org, password_hash) VALUES ('con2@test','דני','בונה בעמ',?)",
                            (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (con,))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,?)", (con, A.FOREMAN))
            cons = d.execute("SELECT id FROM contacts WHERE email='cons@test'").fetchone()[0]
            ex = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-11-01','published')").lastrowid
            pl = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'תכנון להיתר','2026-10-01','published')").lastrowid
            rows = [(1, "1", "יציקת תקרה קומה 4", day(-10), con, "פתוחה", ex),
                    (2, "1", "גידור פיר מעלית", day(3), con, "פתוחה", None),
                    (1, "2", "התקנת חלונות ממתינה לתוכנית אדריכל", day(20), con, "פתוחה", ex),
                    (1, "3", "פרט חיפוי אבן בחזית", day(10), cons, "פתוחה", ex),
                    (1, "4", "להגיש מפרט איטום לאישור", day(30), cons, "פתוחה", pl),
                    (1, "5", "גוון אלומיניום RAL 7016", None, con, "החלטה", ex)]
            for site, no, text, target, cid, status, mid in rows:
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, last_meeting_id) "
                                "VALUES (?,?,'כללי',?,?,?,?)", (site, no, text, status, target, mid)).lastrowid
                if mid:
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number) VALUES (?,?,?)", (tid, mid, no))
                d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,'',1,1)",
                          (tid, cid))
            d.commit()

    def section(self, html, title):
        i = html.index(title)
        return html[i:html.index("</section>", i)]

    def test_contractor_lands_on_desk(self):
        c = A.app.test_client()
        r = c.post("/login", data={"email": "con2@test", "password": "pw"})
        self.assertTrue(r.headers["Location"].endswith("/desk"))

    def test_contractor_desk(self):
        h = self.login("con2@test").get("/desk").get_data(as_text=True)
        self.assertIn("יציקת תקרה קומה 4", self.section(h, "באיחור אצלי"))
        self.assertIn("גידור פיר מעלית", self.section(h, "השבוע"))
        self.assertIn("בית העמודים", self.section(h, "השבוע"))  # two sites: rows carry their site
        self.assertIn("ממתינה לתוכנית", self.section(h, "מחכה לאחרים"))
        self.assertIn("RAL 7016", self.section(h, "החלטות ולידיעה שנוגעות אליך"))
        self.assertIn("האתרים שלי", h)
        self.assertNotIn("פרט חיפוי אבן", h)  # someone else's

    def test_contractor_short_menu(self):
        h = self.login("con2@test").get("/sites/1?full=1").get_data(as_text=True)
        nav = h[h.index('<nav class="side"'):h.index("</nav>", h.index('<nav class="side"'))]
        for label in ("ראשי", "משימות", "תוכניות", "החלטות", "קומות"):
            self.assertIn(f">{label}</a>", nav)
        self.assertNotIn("משימות וחיפוש", nav)
        self.assertIn('class="brand" href="/desk"', h)

    def test_consultant_desk(self):
        h = self.login("cons@test").get("/desk").get_data(as_text=True)
        self.assertIn("פרט חיפוי אבן בחזית", self.section(h, "שאלות מהשטח שמחכות לך"))
        self.assertIn("להגיש מפרט איטום", self.section(h, "הגשות לאישור"))
        self.assertIn("להגיש מפרט איטום", self.section(h, "מהתכנון"))
        self.assertNotIn("יציקת תקרה", h)

    def test_managers_keep_todays_screens(self):
        for who in ("sup@test", "admin@test"):
            c = self.login(who)
            self.assertEqual(c.get("/desk").status_code, 302)
            h = c.get("/sites/1?full=1").get_data(as_text=True)
            self.assertIn('href="/sites/1/today">ראשי<', h)
            self.assertNotIn('href="/desk"', h)

    def test_owner_keeps_todays_screens(self):
        r = self.login("owner@test").get("/desk")
        self.assertEqual(r.status_code, 302)

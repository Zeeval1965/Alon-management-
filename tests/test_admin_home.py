"""The administrator's home (option א of the site structure by role): what is stuck and needs them, and every site
at a glance; first in the administrator's menu."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class AdminHomeTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO mail_review(sender, filename, status, reason) VALUES ('x@y','a.pdf','ממתין','סיבה')")
            d.execute("INSERT INTO intake_jobs(site_id, filename, path, status) VALUES (1,'b.pdf','/tmp/b.pdf','failed')")
            d.execute("INSERT INTO admin_queue(site_id, item_json, status) VALUES (1,'{}','פתוח')")
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-01-05','published')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date) VALUES (1,'1','כללי','באיחור','פתוחה','2020-01-01')")
            d.commit()

    def test_admin_signs_in_to_home(self):
        r = A.app.test_client().post("/login", data={"email": "admin@test", "password": "pw"})
        self.assertTrue(r.headers["Location"].endswith("/"))

    def test_home_shows_what_is_stuck_and_sites(self):
        h = self.login("admin@test").get("/").get_data(as_text=True)
        for label in ("קבצים שממתינים לבדיקה", "קליטה שנכשלה", "תור מנהל מערכת", "פרוטוקולים באתר הלא נכון", "משתמשים בלי אתר"):
            self.assertIn(label, h)
        self.assertIn("אתרים במבט אחד", h)
        self.assertIn("05.01.26", h)
        self.assertIn('<b style="color:#A61B1B">1</b>', h)  # one late task

    def test_all_sites_is_last_in_the_menu_of_a_site(self):
        h = self.login("admin@test").get("/sites/1?full=1").get_data(as_text=True)
        nav = h[h.index('<nav class="side"'):]
        self.assertLess(nav.index('>ראשי<'), nav.index('href="/">כל האתרים<'))  # one name for a site's home (31.12.2026)

    def test_others_never_reach_it(self):
        r = self.login("sup@test").get("/")
        self.assertEqual(r.status_code, 302)


class SupervisorMenuTests(AppTestCase):
    """Option א, step 3: the supervisor's menu in the order of the chosen structure."""
    def nav(self, who, url="/sites/1"):
        h = self.login(who).get(url, follow_redirects=True).get_data(as_text=True)
        i = h.index('<nav class="side"')
        return h[i:h.index("</nav>", i)]

    def test_supervisor_menu_order(self):
        nav = self.nav("sup@test")
        # the fixed bar (31.12.2026): the same five places for everyone, then the rest
        labels = ["ראשי", "משימות", "ביצוע וכסף", "תוכניות", "תמונות", "פרוטוקולים", "אנשי קשר", "כלים"]
        pos = [nav.index(f">{x}<") for x in labels]
        self.assertEqual(pos, sorted(pos))

    def test_plans_are_in_the_main_bar_and_on_for_all_their_pages(self):
        for who in ("sup@test", "admin@test"):
            for url in ("/sites/1/plans", "/sites/1/plans/list"):
                self.assertIn('class="on" aria-current="page" href="/sites/1/plans">תוכניות', self.nav(who, url), (who, url))

    def test_money_is_on_for_its_pages(self):
        nav = self.nav("sup@test", "/sites/1/building-map")
        self.assertIn('class="on" aria-current="page" href="/sites/1/payments">ביצוע וכסף', nav)

    def test_owner_has_no_money_or_supervision(self):
        nav = self.nav("owner@test")
        self.assertNotIn("ביצוע וכסף", nav)
        self.assertNotIn(">פיקוח<", nav)

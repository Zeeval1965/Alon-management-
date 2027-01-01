"""One home page (31.12.2026): the dashboard's content is on the site's home; the bare old address leads there, its filters stay."""
import app as A
from test_app import AppTestCase


class OneHomeTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE sites SET land_date='2025-05-10', delivery_date='2028-03-10' WHERE id=1")
            for no, topic, st, dash in (("1", "חלונות", "פתוחה", 1), ("2", "חלונות", "בוצע", 0), ("3", "איטום", "פתוחה", 0), ("4", "מעלית", "בוצע", 0)):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, dash_flag) VALUES (1,?,?,?,?,'2026-12-01',?)",
                          (no, topic, f"משימה {no} {topic}", st, dash))
            pw = d.execute("SELECT password_hash FROM contacts WHERE email='sup@test'").fetchone()[0]
            for email, role in (("dev@x.test", A.PM_DEV), ("pmc@x.test", A.PM_CON)):
                cid = d.execute("INSERT INTO contacts(email, first_name, password_hash) VALUES (?,'דב',?)", (email, pw)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (cid, role))
            d.commit()

    def test_everyone_with_a_home_sees_the_projects_state(self):
        for who in ("sup@test", "admin@test", "dev@x.test", "pmc@x.test"):
            h = self.login(who).get("/sites/1", follow_redirects=True).get_data(as_text=True)
            state = h[h.index('id="g-state"'):]
            for x in ("הושלמו", "מתוך"):
                self.assertIn(x, state, (who, x))
            top = h.index('id="g-months"')  # the months and the end date stand first, before what is late (the user, 1.1.2027)
            self.assertLess(top, h.index('id="g-late"'), who)
            self.assertIn("חודש ביצוע", h[top:h.index("</section>", top)], who)
            self.assertIn("03.2028", h[top:h.index("</section>", top)], who)
            self.assertEqual(h.count("חודש ביצוע <b>"), 1, who)
            topics = h[h.index('id="g-topics"'):]
            self.assertIn("חלונות", topics[:topics.index("</section>")], who)
            self.assertIn("משימה 1 חלונות", h[h.index('id="g-pinned"'):], who)

    def test_the_bare_address_leads_home_and_the_rest_stays(self):
        c = self.login("sup@test")
        r = c.get("/sites/1")
        self.assertEqual((r.status_code, r.headers["Location"]), (302, "/sites/1/today"))
        for q in ("?f=late", "?topic=חלונות", "?full=1", "?k=all"):
            self.assertEqual(c.get("/sites/1" + q).status_code, 200, q)
        listed = c.get("/sites/1?f=all").get_data(as_text=True)
        self.assertNotIn('class="sitetop"', listed)  # only the list: the rest is on the home page
        self.assertIn('class="sitetop"', c.get("/sites/1?full=1").get_data(as_text=True))

    def test_who_has_no_home_keeps_the_dashboard(self):
        self.assertEqual(self.login("owner@test").get("/sites/1").status_code, 200)

    def test_the_contractors_manager_starts_on_the_home_and_keeps_the_desk(self):
        c = self.login("pmc@x.test")
        self.assertEqual(c.get("/").headers["Location"], "/sites/1/today")
        h = c.get("/sites/1/today").get_data(as_text=True)
        self.assertIn('href="/sites/1/today">ראשי', h)
        self.assertIn('href="/desk">שולחן העבודה שלי', h)

    def test_an_arrived_protocol_is_said_once(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows) VALUES (1,'ביצוע','2026-12-20','draft','[{\"text\":\"a\"}]')")
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/today").get_data(as_text=True)
        self.assertIn("נקלט ומחכה לאישור", h)
        self.assertNotIn("פרוטוקול חדש ממתין לאישורך", h)

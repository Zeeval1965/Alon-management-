"""The one-hour guest link opens every page of its one site, as the supervisor sees it, read only:
no change is saved, pages of another site and general administration stay closed, and the hour ends it."""
import re
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class GuestFullSiteTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר אחר')")
            c1 = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('k@x', 'אריק', 'קבלן')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (c1,))
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, title, status, meeting_date, staged_rows) "
                            "VALUES (1, 'ביצוע', 'p.pdf', 'פרוטוקול', 'published', '2026-12-01', '[]')").lastrowid
            self.tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, assignee_text, status, created_at) "
                                 "VALUES (1, '2026-12-01#1', 'אלומיניום', 'חלונות', 'אריק', 'פתוחה', '2026-11-01')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)", (self.tid, mid, "אלומיניום", "חלונות"))
            d.execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?, ?)", (self.tid, c1))
            self.other = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                                   "VALUES (2, '2026-12-01#1', 'חשמל', 'OTHERSITE', 'פתוחה', '2026-11-01')").lastrowid
            d.commit()
        html = self.login("admin@test").post("/sites/1/guest-link").get_data(as_text=True)
        self.token = re.search(r"/guest/([\w-]+)", html).group(1)
        self.g = A.app.test_client()
        self.g.get(f"/guest/{self.token}")

    def test_every_page_of_the_site_opens(self):
        for url in ("/sites/1/protocols", "/sites/1/supervision", "/sites/1/supervisor-board", "/sites/1/building-map",
                    "/sites/1/payments", "/sites/1/today", "/sites/1/inbox", "/sites/1/protocol-desk",
                    "/sites/1/warnings", "/sites/1/audit-log", f"/tasks/{self.tid}"):
            self.assertEqual(self.g.get(url).status_code, 200, url)

    def test_nothing_can_be_changed(self):
        for url, data in ((f"/tasks/{self.tid}/status", {"status": "בוצע"}), (f"/tasks/{self.tid}/edit", {"text": "x"}),
                          ("/sites/1/plans", {}), ("/sites/1/progress", {})):
            self.assertEqual(self.g.post(url, data=data).status_code, 403, url)
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.tid,)), "פתוחה")

    def test_looking_saves_nothing(self):
        before = self.db_val("SELECT confirmed FROM task_assignments WHERE task_id=?", (self.tid,))
        self.g.get("/sites/1/warnings")
        self.assertEqual(self.db_val("SELECT confirmed FROM task_assignments WHERE task_id=?", (self.tid,)), before)

    def test_other_site_and_general_administration_stay_closed(self):
        self.assertEqual(self.g.get("/sites/2").status_code, 404)
        self.assertEqual(self.g.get(f"/tasks/{self.other}").status_code, 404)
        self.assertEqual(self.g.get("/admin").status_code, 403)
        self.assertIn("נמצאו 0 משימות", self.g.get("/sites/1/search?q=OTHERSITE&kind=הכל").get_data(as_text=True))

    def test_the_hour_ends_it(self):
        with A.app.app_context():
            A.db().execute("UPDATE contacts SET expires_at='2000-01-01T00:00' WHERE is_guest=1")
            A.db().commit()
        r = self.g.get("/sites/1/protocols")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])

    def test_saving_forms_are_hidden_and_marked_view_only(self):
        html = self.g.get(f"/tasks/{self.tid}").get_data(as_text=True)
        self.assertIn(A.GUEST_VIEW_STRIP, html)
        self.assertNotIn(A.GUEST_VIEW_STRIP, self.login("sup@test").get(f"/tasks/{self.tid}").get_data(as_text=True))


class GuestSeesCardsTests(AppTestCase):
    """The protocol screen's decision cards, and every other form of the site, are shown to the guest switched off."""
    def test_protocol_screen_cards_are_shown_switched_off(self):
        import json
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                            (json.dumps([{"number": "1", "topic": "שלד", "task": "יציקת תקרה קומה א", "assignee": "קבלן",
                                          "target": "15.12.26", "meeting_date": "08.12.26"}], ensure_ascii=False),)).lastrowid
            d.commit()
        sup = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        html = self.login("admin@test").post("/sites/1/guest-link").get_data(as_text=True)
        g = A.app.test_client()
        g.get("/guest/" + re.search(r"/guest/([\w-]+)", html).group(1))
        page = g.get(f"/meetings/{mid}/review").get_data(as_text=True)
        for text in ("צריכים את ההכרעה שלך", "אשר פרוטוקול ומשימות", 'name="contact_0"'):
            self.assertIn(text, sup)
            self.assertIn(text, page)
        self.assertIn('<fieldset class="gv" disabled>', page)
        self.assertEqual(g.post(f"/meetings/{mid}/review", data={"action": "publish"}).status_code, 403)
        self.assertNotEqual(self.db_val("SELECT status FROM meetings WHERE id=?", (mid,)), "published")

    def test_guest_has_the_full_bar_and_the_tools_page(self):
        html = self.login("admin@test").post("/sites/1/guest-link").get_data(as_text=True)
        g = A.app.test_client()
        r = g.get("/guest/" + re.search(r"/guest/([\w-]+)", html).group(1))
        self.assertIn("/sites/1/today", r.headers["Location"])
        page = g.get("/sites/1/manage")
        self.assertEqual(page.status_code, 200)
        self.assertIn('href="/sites/1/protocol-desk"', page.get_data(as_text=True))

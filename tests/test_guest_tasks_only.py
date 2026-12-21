"""The one-hour guest link opens only the tasks of its site, unless the administrator marked the whole site."""
import re

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class GuestTasksOnlyTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר אחר')")
            c1 = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('k@x', 'אריק', 'קבלן')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (c1,))
            self.mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, title, status, meeting_date, staged_rows) "
                                 "VALUES (1, 'ביצוע', 'p.pdf', 'פרוטוקול', 'published', '2026-12-01', '[]')").lastrowid
            self.tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, assignee_text, status, created_at) "
                                 "VALUES (1, '2026-12-01#1', 'אלומיניום', 'חלונות', 'אריק', 'פתוחה', '2026-12-01')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)",
                      (self.tid, self.mid, "אלומיניום", "חלונות"))
            d.execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?, ?)", (self.tid, c1))
            self.other = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                                   "VALUES (2, '2026-12-01#1', 'חשמל', 'OTHERSITE', 'פתוחה', '2026-12-01')").lastrowid
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on, source) VALUES (1,'חשמל','DECISIONTEXT','01.12.26','ידני')")
            d.commit()
        self.g = self.guest({})

    def guest(self, data):
        html = self.login("admin@test").post("/sites/1/guest-link", data=data).get_data(as_text=True)
        g = A.app.test_client()
        self.entered = g.get("/guest/" + re.search(r"/guest/([\w-]+)", html).group(1))
        return g

    def test_enters_at_the_tasks_and_reads_them(self):
        self.assertTrue(self.entered.headers["Location"].endswith("/sites/1/search"))
        html = self.g.get("/sites/1/search").get_data(as_text=True)
        self.assertIn("חלונות", html)
        self.assertIn("אורח · צפייה בלבד במשימות", html)
        card = self.g.get(f"/tasks/{self.tid}")
        self.assertEqual(card.status_code, 200)
        card = card.get_data(as_text=True)
        self.assertIn("פרוטוקול ביצוע 01.12.26", card)  # named, though the protocol itself does not open
        self.assertIn("אריק קבלן", card)
        self.assertNotIn(f"/meetings/{self.mid}/view", card)

    def test_every_other_page_is_refused_by_the_server(self):
        opened = []
        for rule in A.app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.endpoint in A.PUBLIC_ENDPOINTS | A.GUEST_TASK_ENDPOINTS:
                continue
            if rule.arguments == {"site_id"}:
                url = rule.rule.replace("<int:site_id>", "1")
            elif rule.arguments == {"meeting_id"}:
                url = rule.rule.replace("<int:meeting_id>", str(self.mid))
            elif rule.arguments == {"task_id"}:
                url = rule.rule.replace("<int:task_id>", str(self.tid))
            elif not rule.arguments:
                url = rule.rule
            else:
                continue
            r = self.g.get(url)
            if not (r.status_code in (403, 404) or (r.status_code == 302 and r.headers["Location"].endswith("/sites/1/search"))):
                opened.append((url, r.status_code))
        self.assertEqual(opened, [])

    def test_refusal_says_what_the_link_opens(self):
        self.assertIn("פותח רק את המשימות", self.g.get("/sites/1/payments").get_data(as_text=True))

    def test_search_never_shows_decisions(self):
        for q in ("?kind=החלטות", "?kind=הכל", "?q=DECISIONTEXT&kind=הכל", ""):
            html = self.g.get("/sites/1/search" + q).get_data(as_text=True)
            self.assertNotIn(">DECISIONTEXT", html)
            self.assertNotIn("כל ההחלטות", html)

    def test_no_link_on_its_pages_is_refused(self):
        for url in ("/sites/1/search", f"/tasks/{self.tid}"):
            html = self.g.get(url).get_data(as_text=True)
            for link in {x.replace("&amp;", "&") for x in re.findall(r'<a\b[^>]*href="(/[^"#]*)"', html)} - {"/logout"}:
                self.assertIn(self.g.get(link).status_code, (200, 302), link)

    def test_nothing_changes_and_other_sites_stay_closed(self):
        self.assertEqual(self.g.post(f"/tasks/{self.tid}/status", data={"status": "בוצע"}).status_code, 403)
        self.assertEqual(self.g.get("/sites/2/search").status_code, 404)
        self.assertEqual(self.g.get(f"/tasks/{self.other}").status_code, 404)

    def test_marked_link_opens_the_whole_site(self):
        g = self.guest({"full": "1"})
        self.assertTrue(self.entered.headers["Location"].endswith("/sites/1"))
        for url in ("/sites/1/payments", "/sites/1/building-map", f"/meetings/{self.mid}/view"):
            self.assertEqual(g.get(url).status_code, 200, url)

    def test_the_choice_is_beside_the_button(self):
        self.assertIn('name="full"', self.login("admin@test").get("/sites/1/manage").get_data(as_text=True))

"""כרטיס משימה: one page per task with its schedule, people and one timeline (protocols, status changes, comments),
the supervisor's actions on it, and links to it from the lists."""
import datetime as dt
import html
import re

from werkzeug.security import generate_password_hash

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TaskCardTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר זר')")
            m1 = d.execute("INSERT INTO meetings(site_id, meeting_date, kind) VALUES (1,'2026-11-26','ביצוע')").lastrowid
            m2 = d.execute("INSERT INTO meetings(site_id, meeting_date, kind) VALUES (1,'2026-12-17','ביצוע')").lastrowid
            self.tid = d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, target_date, created_at, last_meeting_id) "
                "VALUES (1,'2026-11-26#4','אלומיניום','איטום ספי חלונות קומה 4','פתוחה',?,?,?,?)",
                (day(-3), day(-3), "2026-11-26", m2)).lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text, target) VALUES (?,?,?,?)",
                      (self.tid, m1, "לבצע איטום ספים", "10.12.26"))
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text, target) VALUES (?,?,?,?)",
                      (self.tid, m2, "לסיים איטום עד 20.12", "20.12.26"))
            d.execute("INSERT INTO task_targets(task_id, target_text, meeting_id) VALUES (?,?,?)", (self.tid, "10.12.26", m1))
            d.execute("INSERT INTO task_targets(task_id, target_text, meeting_id) VALUES (?,?,?)", (self.tid, "20.12.26", m2))
            yossi = d.execute("INSERT INTO contacts(email, first_name, last_name, org, password_hash) "
                              "VALUES ('yossi@test','יוסי','כהן','אלומיניום בע\"מ',?)", (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (yossi,))
            d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (?,?,'יוסי',1,1)",
                      (self.tid, yossi))
            d.execute("INSERT INTO task_comments(task_id, contact_id, text, created_at) VALUES (?,?,?,?)",
                      (self.tid, yossi, "החומר הגיע, מתחילים מחר", "2026-12-18T09:00"))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'x2','אלומיניום','דוגמת פרופיל','פתוחה')")
            self.foreign = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                                     "VALUES (2,'z1','כללי','משימה באתר אחר','פתוחה')").lastrowid
            d.commit()

    def card(self, who="sup@test"):
        r = self.login(who).get(f"/tasks/{self.tid}")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def test_card_shows_people_schedule_and_timeline(self):
        h = self.card()
        self.assertIn("איטום ספי חלונות קומה 4", h)
        self.assertIn("יוסי כהן", h)
        self.assertIn("ראשי", h)
        self.assertIn("מקורי 10.12.26", h)  # first target, and it moved
        self.assertIn("לסיים איטום עד 20.12", h)  # the wording of each protocol
        self.assertIn("לבצע איטום ספים", h)
        self.assertIn("החומר הגיע, מתחילים מחר", h)  # comments in the same timeline
        self.assertIn("ב-2 פרוטוקולים", h)
        self.assertIn("דוגמת פרופיל", h)  # other open tasks of the topic
        self.assertIn("סמן בוצע", h)

    def test_status_change_returns_to_card(self):
        c = self.login("sup@test")
        r = c.post(f"/tasks/{self.tid}/status", data={"status": "בוצע", "next": f"/tasks/{self.tid}"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith(f"/tasks/{self.tid}"))
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.tid,)), "בוצע")
        h = c.get(f"/tasks/{self.tid}").get_data(as_text=True)
        self.assertIn("סטטוס: בוצע", h)
        self.assertIn("פתח מחדש", h)

    def _here(self, h):
        """The address the card's own forms return to."""
        return html.unescape(re.search(r'name="next" value="([^"]*)"', h).group(1))

    def test_closing_on_the_card_returns_to_the_list_it_was_opened_from(self):
        c = self.login("sup@test")
        for ref, back in (("/sites/1/today", "/sites/1/today"), ("/sites/1?f=late", "/sites/1?f=late"),
                          ("/login", "/sites/1"), ("https://other.example/sites/1/today", "/sites/1")):
            c.post(f"/tasks/{self.tid}/status", data={"status": "פתוחה"})
            url = ref if ref.startswith("http") else "http://localhost" + ref
            here = self._here(c.get(f"/tasks/{self.tid}", headers={"Referer": url}).get_data(as_text=True))
            r = c.post(f"/tasks/{self.tid}/status", data={"status": "בטיפול", "next": here})
            self.assertEqual(here, r.headers["Location"])  # still open: the person goes on working on the card
            r = c.post(f"/tasks/{self.tid}/status", data={"status": "בוצע", "next": here})
            self.assertEqual(back, r.headers["Location"])
            self.assertIn("וירדה מהמשימות הפתוחות", c.get(back, follow_redirects=True).get_data(as_text=True))

    def test_card_opened_from_another_card_keeps_the_list(self):
        c = self.login("sup@test")
        ref = f"http://localhost/tasks/{self.tid + 1}?next=/sites/1/today"
        h = c.get(f"/tasks/{self.tid}", headers={"Referer": ref}).get_data(as_text=True)
        self.assertIn('<p class="tk-back"><a href="/sites/1/today">', h)

    def test_closing_in_the_edit_form_leaves_the_closure_queue(self):
        c = self.login("sup@test")
        with A.app.app_context():
            A.db().execute("INSERT OR IGNORE INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?, 1, '2026-12-01')", (self.tid,))
            A.db().commit()
        r = c.post(f"/tasks/{self.tid}/edit", data={"text": "לבצע איטום ספים", "status": "בוצע", "target_text": "מיידי",
                                                    "next": f"/tasks/{self.tid}?next=/sites/1/today"})
        self.assertEqual("/sites/1/today", r.headers["Location"])
        self.assertIsNone(self.db_val("SELECT 1 FROM task_closure_pending WHERE task_id=?", (self.tid,)))
        h = c.get(f"/tasks/{self.tid}").get_data(as_text=True)
        self.assertNotIn('<span class="pill s-recheck">מיידי</span>', h)  # a closed task is no longer urgent

    def test_assignee_sees_card_and_may_comment_but_not_act(self):
        h = self.card("yossi@test")
        self.assertIn("הוספת הערה", h)
        self.assertNotIn("סמן בוצע", h)
        self.assertNotIn("שנה סטטוס", h)

    def test_other_site_is_closed(self):
        self.assertNotEqual(self.login("sup@test").get(f"/tasks/{self.foreign}").status_code, 200)

    def test_lists_link_to_card(self):
        c = self.login("sup@test")
        self.assertIn(f'/tasks/{self.tid}"', c.get("/sites/1?full=1").get_data(as_text=True))
        self.assertIn(f'/tasks/{self.tid}"', c.get("/sites/1/search?kind=משימות").get_data(as_text=True))

    def test_merged_task_opens_the_one_it_lives_in(self):
        with A.app.app_context():
            d = A.db()
            old = d.execute("INSERT INTO tasks(site_id, public_no, text, status, merged_into) VALUES (1,'m1','ישנה','פתוחה',?)",
                            (self.tid,)).lastrowid
            d.commit()
        r = self.login("sup@test").get(f"/tasks/{old}")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith(f"/tasks/{self.tid}"))

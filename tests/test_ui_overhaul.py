"""The interface review: numbers that add up, readable labels, one page frame for every screen,
a site page that starts with what is waiting, closing many tasks at once, and a start page per role."""
import re

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

SAME = "לבצע בדיקה והשלמת עבודות בקומה {} לפי התוכנית המאושרת"


class QuickFixTests(AppTestCase):
    def _tasks(self, rows):
        with A.app.app_context():
            d = A.db()
            for no, topic, text, status in rows:
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (1, ?, ?, ?, ?, '2026-11-01')", (no, topic, text, status))
            d.commit()

    def test_continuity_never_shows_fewer_than_zero_left(self):
        # near-identical wording under different topics joins one group; each topic keeps its own count
        self._tasks([(f"T{i}", topic, SAME.format(i), "פתוחה")
                     for i, topic in enumerate(["חשמל", "אינסטלציה", "שלד", "גמר"], 1)])
        with A.app.test_request_context():
            a = A._continuity_analysis_uncached(1)
        for r in a["topic_rows"]:
            self.assertGreaterEqual(r["after"], 0, r)
            self.assertEqual(r["before"] - r["removed"], r["after"])
        self.assertEqual(sum(r["after"] for r in a["topic_rows"]), a["units_after"])

    def test_the_status_label_is_dark_text_on_a_light_background(self):
        self._tasks([("A1", "חשמל", "בדיקת לוח חשמל", "פתוחה")])
        html = self.login("sup@test").get("/sites/1/search?kind=הכל").get_data(as_text=True)
        label = re.search(r'<span style="([^"]*)">סטטוס אחרון', html).group(1)
        self.assertNotIn("color:#fff", label)

    def test_contact_card_names_the_tasks(self):
        self._tasks([("A1", "חשמל", "בדיקת לוח חשמל בקומה 3", "פתוחה")])
        with A.app.app_context():
            d = A.db()
            owner = d.execute("SELECT id FROM contacts WHERE email='owner@test'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) "
                      "SELECT id, ?, 1, 1 FROM tasks WHERE public_no='A1'", (owner,))
            d.commit()
        html = self.login("sup@test").get(f"/sites/1/contacts/{owner}").get_data(as_text=True)
        self.assertIn("בדיקת לוח חשמל בקומה 3", html)

    def test_empty_values_are_blank_not_none(self):
        html = self.login("admin@test").get("/").get_data(as_text=True)
        self.assertNotIn(">None<", html)

    def test_file_names_keep_their_order_in_hebrew_text(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, source_name, status) VALUES (1, 'ביצוע', '30.11.26.pdf', 'draft')")
            A.db().commit()
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn('<bdi class="fname">30.11.26.pdf</bdi>', html)


class PageFrameTests(AppTestCase):
    def test_older_pages_have_the_site_frame(self):
        c = self.login("admin@test")  # the task-rules check is the administrator's
        for path in ("/sites/1/decisions", "/sites/1/supervision", "/sites/1/progress", "/sites/1/task-hygiene"):
            html = c.get(path).get_data(as_text=True)
            self.assertIn('class="side"', html, path)
            self.assertIn("<title>", html, path)
            self.assertIn('<main id="main">', html, path)
            self.assertEqual(html.count("<h1>"), 1, path)

    def test_admin_queue_has_the_frame(self):
        html = self.login("admin@test").get("/admin/queue").get_data(as_text=True)
        self.assertIn('<main id="main">', html)
        self.assertIn("תור מנהל מערכת", html)

    def test_one_top_bar_and_the_current_tab_is_marked(self):
        html = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        self.assertEqual(html.count("<header"), 1)
        self.assertIn('class="on" aria-current="page" href="/sites/1/manage"', html)

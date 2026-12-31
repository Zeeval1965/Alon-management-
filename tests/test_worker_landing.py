"""Someone who only carries out tasks (a contractor, a consultant) opens the site page on their own tasks: the list
comes first, and the picture, topics and general numbers are folded below it. A manager's page is unchanged."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False


class WorkerLandingTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for i, text in enumerate(["איטום מרפסת דירה 3", "התקנת מעקה בקומה 2"]):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,'פתוחה')",
                          (f"2026-11-02#{i}", "שלד", text))
            tid = d.execute("SELECT id FROM tasks WHERE text LIKE 'איטום%'").fetchone()[0]
            cid = d.execute("SELECT id FROM contacts WHERE email='cons@test'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,'c',1)",
                      (tid, cid))
            d.commit()

    def page(self, who, query=""):
        return self.login(who).get("/sites/1" + (query or "?full=1")).get_data(as_text=True)

    def test_worker_sees_own_tasks_first(self):
        html = self.page("cons@test")
        self.assertIn("המשימות שלי", html)
        self.assertIn("איטום מרפסת", html)
        self.assertNotIn("התקנת מעקה", html)  # not theirs
        about = html.index('class="more site-about"')
        self.assertLess(html.index('id="open-h"'), about)
        self.assertLess(about, html.index('id="wait-h"'))  # general numbers are folded below the list

    def test_worker_can_still_open_all_tasks(self):
        html = self.page("cons@test", "?f=all")
        self.assertNotIn("site-about", html)
        self.assertIn("התקנת מעקה", html)

    def test_manager_page_is_unchanged(self):
        html = self.page("sup@test")
        self.assertNotIn("site-about", html)
        self.assertNotIn("המשימות שלי", html)
        self.assertLess(html.index('id="wait-h"'), html.index('id="open-h"'))

    def test_worker_without_tasks_sees_the_regular_page(self):
        html = self.page("owner@test")
        self.assertNotIn("site-about", html)
        self.assertLess(html.index('id="wait-h"'), html.index('id="open-h"'))


if __name__ == "__main__":
    unittest.main()

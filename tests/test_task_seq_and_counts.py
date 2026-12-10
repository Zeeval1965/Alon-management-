"""A running number per site for every task (#1, #2, ...) shown beside the protocol date, and the open/closed
counts that agree between the dashboard and the search page."""
import os
import re
import sqlite3
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False

STATUSES = ["פתוחה", "בטיפול", "בוצע", "בוצע", "בוטלה", "החלטה", "לידיעה", "מעקב"]


def plain(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


class TaskSeqTests(AppTestCase):
    def add(self, site_id, no, text="משימה"):
        with A.app.app_context():
            d = A.db()
            cur = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (?,?,?,?,'פתוחה')",
                            (site_id, no, "חשמל", text))
            d.commit()
            return d.execute("SELECT seq FROM tasks WHERE id=?", (cur.lastrowid,)).fetchone()[0]

    def test_numbers_run_per_site(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(id, name) VALUES (2, 'אתר שני')")
            A.db().commit()
        self.assertEqual([self.add(1, "2026-11-02#1"), self.add(1, "2026-11-02#2")], [1, 2])
        self.assertEqual(self.add(2, "2026-11-02#1"), 1)
        self.assertEqual(self.add(1, "2026-11-09#1"), 3)

    def test_existing_tasks_are_numbered_in_order(self):
        c = sqlite3.connect(A.DB_PATH)
        c.execute("DROP TRIGGER tasks_seq")
        for i in range(3):
            c.execute("INSERT INTO tasks(site_id, public_no, text) VALUES (1, ?, 'x')", (f"2026-11-02#{i}",))
        c.commit()
        A.backfill_task_seq(c)
        self.assertEqual([r[0] for r in c.execute("SELECT seq FROM tasks ORDER BY id")], [1, 2, 3])
        c.close()

    def test_label_shows_number_and_date(self):
        self.add(1, "2026-11-02#5")
        with A.app.test_request_context("/sites/1"):
            self.assertEqual(A.task_label("2026-11-02#5"), "‎#1 · 02.11.26")
            self.assertEqual(A.task_label("no-such"), "no-such")

    def test_search_finds_a_task_by_its_number(self):
        self.add(1, "2026-11-02#1", "ראשונה")
        self.add(1, "2026-11-02#2", "שנייה")
        h = plain(self.login("admin@test").get("/sites/1/search?kind=משימות&q=%232").get_data(as_text=True))
        self.assertIn("שנייה", h)
        self.assertNotIn("ראשונה", h)


class CountsAgreeTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            for i, st in enumerate(STATUSES):
                A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,?)",
                               (f"2026-11-02#{i}", "חשמל", f"משימה {i}", st))
            A.db().commit()

    def test_dashboard_and_search_count_the_same(self):
        c = self.login("admin@test")
        dash = plain(c.get("/sites/1", follow_redirects=True).get_data(as_text=True))
        search = plain(c.get("/sites/1/search?kind=הכל&q=משימה").get_data(as_text=True))
        # 3 open (פתוחה, בטיפול, מעקב); 4 closed (בוצע x2, בוטלה, החלטה); לידיעה is neither
        for h in (dash, search):
            self.assertIn("4 מתוך 7", h)

    def test_done_view_lists_what_the_dashboard_counts(self):
        h = plain(self.login("admin@test").get("/sites/1/search?kind=משימות&view=done").get_data(as_text=True))
        self.assertIn("נמצאו 4 משימות", h)


if __name__ == "__main__":
    unittest.main()

"""Merging keeps every task: the latest task is the head, the tasks merged into it hang under it as branches
(number, date, wording, assignee) and a task merged into one that was merged later is a sub-branch. Only the
head task's status counts."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False


class MergeBranchTests(AppTestCase):
    def add(self, no, text, status="פתוחה", assignee="קבלן"):
        with A.app.app_context():
            cur = A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, assignee_text, status) "
                                 "VALUES (1,?,?,?,?,?)", (no, "חשמל", text, assignee, status))
            A.db().commit()
            return cur.lastrowid

    def merge(self, head, members):
        with A.app.test_request_context():
            A.merge_tasks(head, members, "בדיקה")
            A.db().commit()

    def setUp(self):
        super().setUp()
        self.oldest = self.add("2025-06-01#1", "תיקון לוח חשמל ישן", status="בוצע", assignee="חשמלאי")
        self.old = self.add("2025-07-08#3", "החלפת לוח חשמל בקומה 2", status="בוצע")
        self.head = self.add("2025-07-27#5", "לוח חשמל קומה 2 – החלפה")
        self.merge(self.old, [self.oldest])
        self.merge(self.head, [self.old])

    def site_html(self):
        return self.login("admin@test").get("/sites/1?full=1").get_data(as_text=True)

    def test_head_shows_the_merged_tasks_as_branches_and_sub_branches(self):
        html = self.site_html()
        self.assertIn("אוחדו אליה 2 משימות קודמות", html)
        tree = html[html.index('class="mtree"'):]
        tree = tree[:tree.index("</details>")]
        self.assertIn("החלפת לוח חשמל בקומה 2", tree)
        self.assertIn("08.07.25", tree)
        self.assertIn("תיקון לוח חשמל ישן", tree)
        self.assertIn("חשמלאי", tree)
        # the oldest is a sub-branch of the task it was merged into
        self.assertLess(tree.index("החלפת לוח חשמל בקומה 2"), tree.index("תיקון לוח חשמל ישן"))
        self.assertEqual(tree.count('<ul class="mtree-list">'), 2)
        self.assertNotIn("בוצע", tree)  # a merged task's own status is not shown

    def test_merged_tasks_are_not_rows_of_their_own(self):
        html = self.site_html()
        self.assertEqual(html.count("החלפת לוח חשמל בקומה 2"), 1)  # only inside the head's tree

    def test_only_the_head_counts(self):
        with A.app.test_request_context():
            before = A.site_open_closed(1)
        extra = self.add("2025-08-01#9", "משימה נוספת", status="בוצע")
        with A.app.test_request_context():
            self.assertEqual(A.site_open_closed(1)["closed"], before["closed"] + 1)
        self.merge(self.head, [extra])  # merged: no longer a closed task of its own
        with A.app.test_request_context():
            self.assertEqual(A.site_open_closed(1)["closed"], before["closed"])
        html = self.login("admin@test").get("/sites/1/search?view=done").get_data(as_text=True)
        self.assertNotIn("משימה נוספת", html)

    def test_search_for_an_old_wording_finds_the_head(self):
        html = self.login("admin@test").get("/sites/1/search?q=ישן").get_data(as_text=True)
        self.assertIn("לוח חשמל קומה 2 – החלפה", html)
        self.assertIn('class="mtree"', html)

    def test_a_task_without_merges_has_no_tree(self):
        with A.app.test_request_context():
            self.assertEqual(str(A.merged_tree(self.oldest)), "")


if __name__ == "__main__":
    unittest.main()

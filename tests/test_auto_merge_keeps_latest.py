"""Automatic merge keeps the latest task of a group; the earlier ones are cancelled and their history moves to it."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class AutoMergeKeepsLatestTests(AppTestCase):
    def test_latest_task_stays_and_history_moves_to_it(self):
        with A.app.app_context():
            d = A.db()
            text = "להשלים עבודות איטום בגג הבניין הראשי לפני החורף"
            ids = []
            for code, day in (("AM1", "2026-11-01"), ("AM2", "2026-11-15")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                          "VALUES (1, ?, 'איטום', ?, 'פתוחה', 'גיא פז', ?)", (code, text, day))
                tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                          "VALUES (?, NULL, '1', 'איטום', ?, '', ?)", (tid, text, day))
                ids.append(tid)
            d.commit()
        first, latest = ids
        c = self.login("admin@test")
        self.assertEqual(c.post("/sites/1/task-hygiene/auto-merge").status_code, 200)
        with A.app.app_context():
            d = A.db()
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (first,)).fetchone()[0], "בוטלה")
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (latest,)).fetchone()[0], "פתוחה")
            moved = d.execute("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (latest,)).fetchone()[0]
        self.assertEqual(moved, 2)

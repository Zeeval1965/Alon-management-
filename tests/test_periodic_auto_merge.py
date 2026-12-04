"""The periodic run merges every site with the same rules, keeps the latest task, and needs the token."""
import os
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class PeriodicAutoMergeTests(AppTestCase):
    def _seed(self):
        with A.app.app_context():
            d = A.db()
            text = "להשלים עבודות איטום בגג הבניין הראשי לפני החורף"
            ids = []
            for code, day in (("PM1", "2026-11-01"), ("PM2", "2026-11-15")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                          "VALUES (1, ?, 'איטום', ?, 'פתוחה', 'גיא פז', ?)", (code, text, day))
                tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                          "VALUES (?, NULL, '1', 'איטום', ?, '', ?)", (tid, text, day))
                ids.append(tid)
            d.commit()
        return ids

    def test_token_required(self):
        self._seed()
        with mock.patch.dict(os.environ, {"TASK_AUTOMERGE_TOKEN": "secret-x"}):
            c = self.login("admin@test")
            self.assertEqual(c.get("/tasks/auto-merge/wrong").status_code, 404)

    def test_scheduler_without_login_gets_a_result_not_a_redirect(self):
        first, latest = self._seed()
        with mock.patch.dict(os.environ, {"TASK_AUTOMERGE_TOKEN": "secret-x"}):
            r = self.client.get("/tasks/auto-merge/secret-x")  # no login, as the external scheduler calls it
        self.assertEqual(r.status_code, 200)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (first,)).fetchone()[0], "בוטלה")

    def test_run_merges_and_keeps_latest(self):
        first, latest = self._seed()
        with mock.patch.dict(os.environ, {"TASK_AUTOMERGE_TOKEN": "secret-x"}):
            c = self.login("admin@test")
            r = c.get("/tasks/auto-merge/secret-x")
        self.assertEqual(r.status_code, 200)
        with A.app.app_context():
            d = A.db()
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (first,)).fetchone()[0], "בוטלה")
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (latest,)).fetchone()[0], "פתוחה")

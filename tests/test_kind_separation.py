"""Protocols of different kinds stay apart at task-management level: a planning-for-permit protocol
never links to execution tasks."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class KindSeparationTests(AppTestCase):
    def _meeting(self, d, kind):
        cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                        "VALUES (1, ?, 'x', '[]', '01.12.26', 'published')", (kind,))
        return cur.lastrowid

    def _task(self, d, code, topic, number, meeting_id):
        d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                  "VALUES (1, ?, ?, ?, 'פתוחה', '2026-11-01')", (code, topic, f"טקסט {code}"))
        tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
        d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                  "VALUES (?, ?, ?, ?, 'x', '', '2026-11-01')", (tid, meeting_id, number, topic))
        return tid

    def test_same_kind_task_ids_only_returns_tasks_of_that_kind(self):
        with A.app.app_context():
            d = A.db()
            exe = self._meeting(d, "ביצוע")
            permit = self._meeting(d, "תכנון להיתר")
            a = self._task(d, "K1", "חשמל", "1", exe)
            b = self._task(d, "K2", "חשמל", "1", permit)
            d.commit()
            self.assertEqual(A._same_kind_task_ids(1, "ביצוע"), {a})
            self.assertEqual(A._same_kind_task_ids(1, "תכנון להיתר"), {b})

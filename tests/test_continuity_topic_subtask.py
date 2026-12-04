"""Same topic and kind, but a different matter: the new task becomes a sub-task of the latest task of that topic."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class ContinuityTopicSubtaskTests(AppTestCase):
    def test_different_matter_same_topic_becomes_sub_task_of_latest(self):
        with A.app.app_context():
            d = A.db()
            prev = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                             "VALUES (1, 'ביצוע', 'old.pdf', '[]', '01.11.26', 'published')").lastrowid
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                      "VALUES (1, 'CT1', 'צנרת', 'לתקן דליפה בגג הבניין הראשי', 'פתוחה', '2026-11-01')")
            latest = d.execute("SELECT id FROM tasks WHERE public_no='CT1'").fetchone()[0]
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                      "VALUES (?, ?, '1', 'צנרת', 'לתקן דליפה בגג הבניין הראשי', '', '2026-11-01')", (latest, prev))
            row = {"number": "7", "topic": "צנרת", "task": "להחליף משאבה בחדר המכונות של החניון", "assignee": "",
                   "target": "", "meeting_date": "02.12.26"}
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                            "VALUES (1, 'ביצוע', 'new.pdf', ?, '02.12.26', 'draft')",
                            (json.dumps([row], ensure_ascii=False),)).lastrowid
            d.commit()
            A.publish_meeting(mid)
            new = d.execute("SELECT id, parent_task_id FROM tasks WHERE site_id=1 AND public_no LIKE '02.12.26%' "
                            "ORDER BY id DESC LIMIT 1").fetchone()
        self.assertIsNotNone(new)
        self.assertEqual(new[1], latest)

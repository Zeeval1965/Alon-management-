"""A protocol row that matches several existing tasks becomes its own task, a sub-task of the most similar one."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class MultiMatchSubitemTests(AppTestCase):
    def _existing(self, d, code, text, meeting_id):
        d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                  "VALUES (1, ?, 'צנרת', ?, 'פתוחה', '2026-11-01')", (code, text))
        tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
        d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                  "VALUES (?, ?, '1', 'צנרת', ?, '', '2026-11-01')", (tid, meeting_id, text))
        return tid

    def test_multi_match_becomes_sub_task_of_most_similar(self):
        with A.app.app_context():
            d = A.db()
            prev = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                             "VALUES (1, 'ביצוע', 'old.pdf', '[]', '01.11.26', 'published')").lastrowid
            exact = self._existing(d, "MM1", "להחליף את צנרת הביוב במרתף החניון", prev)
            other = self._existing(d, "MM2", "להחליף את צנרת הביוב במרתף החניון הישן", prev)  # 86% overlap: still the same matter
            row = {"number": "5", "topic": "צנרת", "task": "להחליף את צנרת הביוב במרתף החניון", "assignee": "",
                   "target": "", "meeting_date": "02.12.26"}
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                            "VALUES (1, 'ביצוע', 'new.pdf', ?, '02.12.26', 'draft')",
                            (json.dumps([row], ensure_ascii=False),)).lastrowid
            d.commit()
            A.publish_meeting(mid)
            new = d.execute("SELECT id, parent_task_id FROM tasks WHERE site_id=1 AND public_no LIKE '02.12.26%' "
                            "ORDER BY id DESC LIMIT 1").fetchone()
            queued = d.execute("SELECT COUNT(*) FROM admin_queue WHERE meeting_id=?", (mid,)).fetchone()[0]
        self.assertIsNotNone(new)
        self.assertEqual(new[1], exact)
        self.assertEqual(queued, 0)
        self.assertNotIn(other, [new[0]])

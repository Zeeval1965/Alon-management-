"""Findings of the outside UI test of 19.12.26: a task opened by a protocol without a meeting date showed the
protocol's inner id ('116') as its opening date; sorting by number was undone by the grouping by topic; the
"updated by" time was raw ISO; a site name ending in a space; "1 פרוטוקולים"; the same name shown twice."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import app as A  # noqa: E402
from test_app import AppTestCase  # noqa: E402


class ReportFindingsTests(AppTestCase):
    def _publish(self, rows, date=None):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO meetings(site_id, kind, staged_rows, status, meeting_date) VALUES (1,'ביצוע',?,'draft',?)",
                      (json.dumps(rows, ensure_ascii=False), date))
            d.commit()
            mid = d.execute("SELECT MAX(id) FROM meetings").fetchone()[0]
            A.publish_meeting(mid)
            d.commit()
            return mid

    def test_protocol_without_date_does_not_number_tasks_by_its_id(self):
        mid = self._publish([{"number": "1", "topic": "גג", "task": "איטום הגג", "assignee": "", "target": ""}])
        no = self.db_val("SELECT public_no FROM tasks WHERE text='איטום הגג'")
        self.assertFalse(no.startswith(f"{mid}#"), no)
        self.assertRegex(no, r"^\d{4}-\d{2}-\d{2}#1$")

    def test_old_task_numbered_by_protocol_id_shows_its_opening_day(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, text, status, created_at) "
                      "VALUES (1,'116#3','ישן','פתוחה','2026-12-06')")
            d.commit()
            t = d.execute("SELECT * FROM tasks WHERE public_no='116#3'").fetchone()
            with A.app.test_request_context("/sites/1"):
                label = A.task_label(t, 1)
        self.assertNotIn("116", label)
        self.assertIn("06.12.26", label)

    def test_sort_by_number_is_not_undone_by_topic_grouping(self):
        with A.app.app_context():
            d = A.db()
            for seq, topic in ((3, "אינסטלציה"), (1, "חשמל"), (2, "אינסטלציה")):
                d.execute("INSERT INTO tasks(site_id, public_no, text, topic, status, created_at) "
                          "VALUES (1,?,?,?,'פתוחה','2026-12-01')", (f"2026-12-01#{seq}", f"משימה {seq}", topic))
            d.commit()
            seqs = {r[0]: r[1] for r in d.execute("SELECT text, seq FROM tasks")}
        html = self.login("admin@test").get("/sites/1?sort=number&f=all").get_data(as_text=True)
        order = sorted(seqs, key=lambda txt: html.find(txt))
        self.assertEqual(order, sorted(seqs, key=seqs.get))

    def test_updated_time_is_readable(self):
        self.assertEqual(A._ddmmyy_hm("2026-12-03T18:23"), "03.12.26 18:23")
        self.assertEqual(A._ddmmyy_hm("2026-12-03"), "03.12.26")
        self.assertEqual(A._ddmmyy_hm("אתמול"), "אתמול")

    def test_site_name_space_is_trimmed_on_start(self):
        with A.app.app_context():
            A.db().execute("UPDATE sites SET name='הלל הזקן 14 ' WHERE id=1")
            A.db().commit()
        A.init_db()
        self.assertEqual(self.db_val("SELECT name FROM sites WHERE id=1"), "הלל הזקן 14")

    def test_one_is_said_in_hebrew(self):
        self.assertEqual(A.he_count(1, "פתוחה אחת", "פתוחות"), "פתוחה אחת")
        self.assertEqual(A.he_count(3, "פתוחה אחת", "פתוחות"), "3 פתוחות")

    def test_same_name_twice_is_shown_once(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1,'2026-12-01#9','x','פתוחה')")
            tid = d.execute("SELECT id FROM tasks WHERE public_no='2026-12-01#9'").fetchone()[0]
            for email in ("s1@x", "s2@x"):
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?, 'סאלח', '')",
                                (email,)).lastrowid
                d.execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?,?)", (tid, cid))
            d.commit()
            people = A._linked_people(1)[tid]
        self.assertEqual([p["name"] for p in people], ["סאלח"])


class QueueTaskHistoryTests(AppTestCase):
    """Task #493 on live: completed from the admin queue, it had no protocol entry, so the search card said
    'נמצאה ב-0 פרוטוקולים', protocol '-' and an empty status history."""

    def test_old_queue_task_gets_its_protocol_and_shows_it(self):
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, staged_rows, status, published_at) "
                            "VALUES (1,'ביצוע','[]','published','2026-12-06T10:00')").lastrowid
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, last_meeting_id) "
                      "VALUES (1,?,'אדריכל','הוצגו גווני חזיתות','פתוחה','2026-12-06',?)", (f"{mid}#1", mid))
            d.commit()
            seq = d.execute("SELECT seq FROM tasks WHERE text='הוצגו גווני חזיתות'").fetchone()[0]
        A.init_db()
        A.init_db()  # twice: one entry only
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences"), 1)
        html = self.login("admin@test").get(f"/sites/1/search?kind=הכל&q=%23{seq}").get_data(as_text=True)
        self.assertIn("נמצאה בפרוטוקול אחד", html)
        self.assertIn("נפתחה 06.12.26", html)
        self.assertIn("<td>06.12.26</td>", html)
        self.assertNotIn("נמצאה ב-0 פרוטוקולים", html)

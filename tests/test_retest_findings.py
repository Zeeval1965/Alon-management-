"""Open findings of the outside UI re-test of 19.12.26 (evening): the search's 'פתוחה' filter against the
dashboard's open count; a target before the opening day; topic spelling variants in the search; the target
column mixing words and date formats; an empty print column for viewers; all-red late rows; the guest's
"ניהול אתר"; a logout button for nobody."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import app as A  # noqa: E402
from test_app import AppTestCase  # noqa: E402


class RetestFindingsTests(AppTestCase):
    def _task(self, no, text, topic="", status="פתוחה", target_text=None, target_date=None, created="2026-12-06"):
        with A.app.app_context():
            d = A.db()
            tid = d.execute("INSERT INTO tasks(site_id, public_no, text, topic, status, target_text, target_date, "
                            "created_at) VALUES (1,?,?,?,?,?,?,?)",
                            (no, text, topic, status, target_text, target_date, created)).lastrowid
            d.commit()
            return tid

    def _guest(self):
        c = self.login("admin@test")
        html = c.post("/sites/1/guest-link").get_data(as_text=True)
        token = html.split("/guest/", 1)[1].split('"', 1)[0]
        g = A.app.test_client()
        g.get(f"/guest/{token}")
        return g, token

    # 1
    def test_search_offers_all_open_like_the_dashboard(self):
        self._task("2026-12-01#1", "משימה פתוחה", status="פתוחה")
        self._task("2026-12-01#2", "משימה בטיפול", status="בטיפול")
        c = self.login("sup@test")
        html = c.get("/sites/1/search?status=*open&kind=משימות").get_data(as_text=True)
        self.assertIn("משימה פתוחה", html)
        self.assertIn("משימה בטיפול", html)
        html = c.get("/sites/1/search?status=פתוחה&kind=משימות").get_data(as_text=True)
        self.assertNotIn("משימה בטיפול", html)
        self.assertIn("להצגת כל הפתוחות", html)

    # 2
    def test_target_before_opening_is_checked_not_late(self):
        tid = self._task("2026-12-06#1", "נגרות שמור", target_text="17.06.26", target_date="2026-06-17")
        with A.app.app_context():
            z = A.task_schedules(1, today="2026-12-19")[tid]
            self.assertTrue(z["early"])
            self.assertIsNone(z["days"])
            self.assertIn("יעד לפני הפתיחה", z["state"])
            t = A.db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            self.assertEqual(A.priority_of(t, "2026-12-19"), 1)
        self.assertTrue(A.target_before_day("17.06.26", "2026-12-06"))
        self.assertFalse(A.target_before_day("17.12.26", "2026-12-06"))
        self.assertFalse(A.target_before_day("מיידי", "2026-12-06"))

    def test_protocol_screen_warns_on_target_before_its_date(self):
        import json
        rows = [{"number": "1", "topic": "נגרות", "task": "נגרות שמור", "assignee": "", "target": "17.06.26"},
                {"number": "2", "topic": "נגרות", "task": "דלתות", "assignee": "", "target": "20.12.26"}]
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, staged_rows, status, meeting_date) "
                            "VALUES (1,'ביצוע',?,'draft','2026-12-06')", (json.dumps(rows, ensure_ascii=False),)).lastrowid
            d.commit()
        html = self.login("admin@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("בסעיף אחד היעד מוקדם מתאריך הפרוטוקול", html)
        self.assertEqual(html.count("היעד מוקדם מתאריך הפרוטוקול</div>"), 1)

    # 3
    def test_topic_spellings_show_once_and_filter_together(self):
        for i, tp in enumerate(["אינסטלציה", "אינסטלציה", "אינסטלציה", "אנסטלציה", "אינסטצליה", "אינסטלצי ה",
                                "מעלית 1", "מעלית 2", "חשמל"], 1):
            self._task(f"2026-12-01#{i}", f"משימה {i}", topic=tp)
        with A.app.app_context():
            groups = A.search_topic_groups(1)
        for v in ("אנסטלציה", "אינסטצליה", "אינסטלצי ה"):
            self.assertEqual(groups[v], "אינסטלציה")
        self.assertNotEqual(groups["מעלית 1"], groups["מעלית 2"])
        self.assertEqual(groups["חשמל"], "חשמל")
        c = self.login("sup@test")
        html = c.get("/sites/1/search?topic=אינסטלציה&kind=משימות").get_data(as_text=True)
        for i in range(1, 7):
            self.assertIn(f"משימה {i}<", html)
        self.assertNotIn("<option>אנסטלציה</option>", html)
        self.assertNotIn(">אנסטלציה</option>", html)

    # 4
    def test_target_column_is_a_date_and_words_go_beside_status(self):
        tid = self._task("2026-12-01#1", "תיאום", target_text="17.6.26", target_date="2026-06-17", created="2026-01-01")
        tid2 = self._task("2026-12-01#2", "מיידית", target_text="מיידי", created="2026-01-01")
        with A.app.app_context():
            t = A.db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            t2 = A.db().execute("SELECT * FROM tasks WHERE id=?", (tid2,)).fetchone()
            self.assertEqual(A.target_shown(t), ("17.06.26", ""))
            self.assertEqual(A.target_shown(t2), ("", "מיידי"))

    # 5
    def test_print_column_only_for_task_managers(self):
        self._task("2026-12-01#1", "משימה")
        sup = self.login("sup@test").get("/sites/1/search?view=open&kind=משימות").get_data(as_text=True)
        self.assertIn("סמן להדפסה", sup)
        html = self.login("owner@test").get("/sites/1/search?view=open&kind=משימות").get_data(as_text=True)
        self.assertNotIn("הדפסה", html.split("rows-h", 1)[1].split("</tr>", 1)[0])
        self.assertNotIn("סמן להדפסה", html)
        g, _ = self._guest()  # the one-hour guest sees the supervisor's page with every saving form hidden
        self.assertIn(A.GUEST_VIEW_STRIP, g.get("/sites/1/search?view=open").get_data(as_text=True))

    # 6
    def test_late_rows_are_not_all_red(self):
        self.assertNotIn("tr.overdue{background", A.PAGE)

    # 7
    def test_guest_sees_site_management_read_only(self):
        # changed 27.12.2026: the one-hour link shows everything of its site, the tools page too, with nothing to send
        g, _ = self._guest()
        html = g.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("/sites/1/manage", html)
        r = g.get("/sites/1/manage")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(g.post("/sites/1/schedule", data={"digest_time": "09:00"}).status_code, 403)

    # 8
    def test_no_logout_on_expired_link_page(self):
        html = A.app.test_client().get("/guest/nothing-here").get_data(as_text=True)
        self.assertIn("הקישור פג תוקף", html)
        self.assertNotIn(">יציאה<", html)
        self.assertIn(">יציאה<", self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True))


if __name__ == "__main__":
    import unittest
    unittest.main()

"""The six fixes approved on 21.12.2026: opening day from the protocol, the refused page's words, who is signed in,
what each decision count means, how the building map's percent is made, no empty actions column for readers."""
import datetime as dt
import json
import re
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

TEXT = "להשלים לוח חשמל בקומה 2"


class SixFixes(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.m1 = self._meeting(d, "2026-10-04")
            self.m2 = self._meeting(d, "2026-11-01")
            self.cid = d.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('דני', 'לוי', 'dani@test')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (self.cid,))
            d.commit()

    @staticmethod
    def _meeting(d, day):
        return d.execute("INSERT INTO meetings(site_id, kind, source_name, title, status, meeting_date, staged_rows) "
                         "VALUES (1, 'ביצוע', ?, 'פרוטוקול', 'published', ?, '[]')", (day + ".pdf", day)).lastrowid

    def _queue(self, d, mid, day):
        item = {"number": "7", "meeting_date": day, "topic": "חשמל", "task": TEXT, "assignee": "דני לוי", "target": "15.11.26"}
        return d.execute("INSERT INTO admin_queue(site_id, meeting_id, item_json, reason, created, status) "
                         "VALUES (1, ?, ?, 'בדיקה', '2026-12-01', 'פתוח')", (mid, json.dumps(item, ensure_ascii=False))).lastrowid

    def _task(self):
        return A.db().execute("SELECT * FROM tasks WHERE site_id=1 AND text=?", (TEXT,)).fetchone()

    def test_task_from_the_queue_opens_on_its_first_protocol(self):
        with A.app.app_context():
            qid = self._queue(A.db(), self.m2, "01.11.26")
            self._queue(A.db(), self.m1, "04.10.26")  # the same line in an earlier protocol
            A.db().commit()
        r = self.login("admin@test").post(f"/admin/queue/{qid}/complete", data={
            "topic": "חשמל", "text": TEXT, "contact_id": str(self.cid), "status": "פתוחה", "target_date": "2026-11-15",
            "parent_id": ""})
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            t = self._task()
            self.assertEqual(t["created_at"], "2026-10-04")
            z = A.task_schedules(1, "2026-12-21")[t["id"]]
            self.assertEqual((z["early"], z["days"]), (False, -36))  # really late, not "יעד לפני הפתיחה"
            self.assertEqual(A.priority_of(t, "2026-12-21"), 0)

    def test_tasks_already_completed_are_corrected_once(self):
        with A.app.app_context():
            d = A.db()
            add = lambda no, day, mids: [d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) VALUES (1,?,'חשמל',?,'פתוחה',?)",
                (no, no, day)).lastrowid] + list(mids)
            wrong = add("w", "2026-12-20", [self.m1, self.m2])
            right = add("r", "2026-11-01", [self.m1, self.m2])  # opened on a protocol's day: left as it is
            hand = add("h", "2026-09-01", [self.m1])            # added by hand before any protocol
            for tid, *mids in (wrong, right, hand):
                for m in mids:
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text) VALUES (?,?,'x')", (tid, m))
            self.assertEqual(A.fix_opened_days(d), 1)
            self.assertEqual(A.fix_opened_days(d), 0)
            days = [d.execute("SELECT created_at FROM tasks WHERE id=?", (x[0],)).fetchone()[0] for x in (wrong, right, hand)]
            self.assertEqual(days, ["2026-10-04", "2026-11-01", "2026-09-01"])

    def test_refused_page_names_the_page_and_the_role(self):
        r = self.login("cons@test").get("/sites/1/building-map")
        html = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 403)
        self.assertIn('הדף "מפת בניינים" אינו פתוח לתפקיד שלך באתר (יועצים)', html)

    def test_header_says_who_is_signed_in(self):
        who = lambda c, url: re.search(r'<div class="who".*?</div>', c.get(url, follow_redirects=True).get_data(as_text=True), re.S)
        self.assertIn("<small>מפקח</small>", who(self.login("sup@test"), "/sites/1").group(0))
        self.assertIn("<small>מנהל האפליקציה</small>", who(self.login("admin@test"), "/sites/1").group(0))
        self.assertIsNone(who(A.app.test_client(), "/login"))

    def test_actions_column_only_for_those_who_edit(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                           "VALUES (1,'x','חשמל','לבדוק','פתוחה','2026-11-01')")
            A.db().commit()
        self.assertIn("<th>פעולות</th>", self.login("sup@test").get("/sites/1/task-desk").get_data(as_text=True))
        html = self.login("cons@test").get("/sites/1/task-desk").get_data(as_text=True)
        self.assertIn("לבדוק", html)
        self.assertNotIn("פעולות</th>", html)
        self.assertNotIn('data-label="פעולות"', html)

    def test_the_two_decision_pages_say_what_they_count(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                           "VALUES (1,'x','חשמל','הוחלט','החלטה','דני לוי','2026-11-01')")
            A.db().commit()
        c = self.login("sup@test")
        self.assertIn("החלטות ולידיעה <span>1</span>", c.get("/sites/1/recipients").get_data(as_text=True))
        self.assertIn("המספרים בשני הדפים שונים", c.get("/sites/1/decisions").get_data(as_text=True))

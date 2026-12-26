import re
import json
import unittest
from test_app import AppTestCase
import app as A

ROW = "תוכנית עבודה : יציקת גרעין מרתף מינוס 1 תתבצע ביום חמישי 27.08.26 יציקת מחצית תיקרה"


class QueueFindsExistingTasksTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('ורשה')").lastrowid
            mid = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-09-01')").lastrowid
            tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'2026-09-01#4','ביצוע','יציקת גרעין','פתוחה')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text) VALUES (?,?,?)", (tid, mid, ROW + " שנותרה במפלס"))
            # the same words on another site must not count
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (?, 'W1', 'ביצוע', ?, 'פתוחה')", (other, "תפסנות עמודים קומת מינוס 1 חדר טפרו"))
            for text in (ROW, "תפסנות עמודים קומת מינוס 1 חדר טפרו", "שורה אחרת לגמרי על חלונות אלומיניום בחזית"):
                d.execute("INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1, ?, 'יעד לא מזוהה', ?, 'פתוח')",
                          (mid, json.dumps({"task": text, "number": "1"}, ensure_ascii=False)))
            d.commit()

    def test_rows_are_grouped_by_what_was_found_within_their_site(self):
        html = self.login("admin@test").get("/admin/queue?site=1").get_data(as_text=True)
        self.assertIn('id="g-sure">כבר קיימות כמשימה</span><b>1</b>', html)  # found in this site's protocol
        self.assertIn('id="g-none">לא נמצאו</span><b>2</b>', html)  # the other site's task never counts
        self.assertIn("צירוף כל 1 למשימות שנמצאו", html)
        self.assertIn("בפרוטוקול 2026-09-01", html)
        self.assertIn("/sites/1/protocol-search?q=", html)
        self.assertNotIn("W1", re.sub(r'name="csrf_token" value="[^"]*"', "", html))  # a random token may hold these letters

    def test_every_row_has_its_buttons_on_the_list(self):
        c = self.login("admin@test")
        html = c.get("/admin/queue?site=1").get_data(as_text=True)
        self.assertEqual(html.count('class="qbtns qnow"'), 3)
        self.assertEqual(html.count("צרף למשימה"), 2)  # the button of the one row found, and the note on top  # only the row that was found
        self.assertEqual(html.count('value="new">משימה חדשה'), 3)
        qid = self.db_val("SELECT id FROM admin_queue WHERE item_json LIKE ?", ("%גרעין%",))
        r = c.post(f"/admin/queue/{qid}/resolve", data={"action": "same", "next": "/admin/queue?site=1"},
                   headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json()["ok"], True)
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (qid,)), "נסגר: קיימת כמשימה")
        other = self.db_val("SELECT id FROM admin_queue WHERE item_json LIKE ?", ("%חלונות%",))
        r = c.post(f"/admin/queue/{other}/resolve", data={"action": "drop", "next": "/admin/queue?site=1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (other,)), "נסגר בלי יצירה")
        self.assertIn('<b>1</b>', c.get("/admin/queue?site=1").get_data(as_text=True))

    def test_review_one_at_a_time(self):
        c = self.login("admin@test")
        html = c.get("/admin/queue/review?site=1&group=none").get_data(as_text=True)
        self.assertIn("נותרו 2", html)
        first = int(html.split('action="/admin/queue/')[1].split("/review")[0])
        r = c.post(f"/admin/queue/{first}/review", data={"site": "1", "group": "none", "of": "2", "action": "later"})
        self.assertIn("/admin/queue/review?site=1&group=none&of=2", r.headers["Location"])
        html = c.get(r.headers["Location"]).get_data(as_text=True)
        self.assertIn("נותרו 1 · 1 נדחו לאחר כך", html)
        second = int(html.split('action="/admin/queue/')[1].split("/review")[0])
        self.assertNotEqual(first, second)
        c.post(f"/admin/queue/{second}/review", data={"site": "1", "group": "none", "of": "2", "action": "drop"})
        html = c.get("/admin/queue/review?site=1&group=none&of=2").get_data(as_text=True)
        self.assertIn("סיימת את הקבוצה הזו", html)
        self.assertIn("חזרה ל-1 השורות שדחית לאחר כך", html)
        c.post("/admin/queue/review/restart", data={"site": "1", "group": "none"})
        self.assertIn("נותרו 1", c.get("/admin/queue/review?site=1&group=none").get_data(as_text=True))
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (second,)), "נסגר בלי יצירה")

    def test_same_task_closes_and_new_task_comes_back_to_the_review(self):
        c = self.login("admin@test")
        html = c.get("/admin/queue/review?site=1&group=sure").get_data(as_text=True)
        self.assertIn("זו אותה משימה – צרף ל-", html)
        qid = int(html.split('action="/admin/queue/')[1].split("/review")[0])
        r = c.post(f"/admin/queue/{qid}/review", data={"site": "1", "group": "sure", "action": "new"})
        self.assertIn(f"/admin/queue/{qid}/complete?next=", r.headers["Location"])
        c.post(f"/admin/queue/{qid}/review", data={"site": "1", "group": "sure", "action": "same"})
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (qid,)), "נסגר: קיימת כמשימה")

    def test_review_is_admin_only(self):
        c = self.login("sup@test")
        self.assertEqual(c.get("/admin/queue/review?group=none").status_code, 403)
        self.assertEqual(c.post("/admin/queue/1/review", data={"action": "drop"}).status_code, 403)

class QueueAttachTests(AppTestCase):
    """A row closed as an existing task is recorded on that task; the same line from two protocols is one item."""

    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            m1 = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2025-11-02')").lastrowid
            m2 = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2025-11-09')").lastrowid
            self.tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'2025-10-01#6','מסירה',?,'פתוחה')",
                                 ("הקבלן נדרש להפיק תיקי דייר ליחידות המסחריות בהתאמה לסיום טיפול בסעיף 6.1",)).lastrowid
            self.m1, self.m2 = m1, m2
            for mid in (m1, m2):
                d.execute("INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1, ?, 'התאמה מרובה', ?, 'פתוח')",
                          (mid, json.dumps({"task": "הקבלן נדרש להפיק תיקי דייר ליחידות המסחריות בהתאמה לסיום טיפול בסעיף 6.1",
                                            "number": "3", "topic": "מסירה"}, ensure_ascii=False)))
            d.commit()

    def test_same_line_twice_is_one_item_and_attach_records_history(self):
        c = self.login("admin@test")
        html = c.get("/admin/queue?site=1").get_data(as_text=True)
        self.assertIn('id="g-sure">כבר קיימות כמשימה</span><b>1</b>', html)
        self.assertIn("אותה שורה ב-2 פרוטוקולים", html)
        self.assertIn("02.11.2025, 09.11.2025", html)
        qid = self.db_val("SELECT MIN(id) FROM admin_queue")
        r = c.post(f"/admin/queue/{qid}/resolve", data={"action": "same", "next": "/admin/queue?site=1"},
                   headers={"X-Requested-With": "fetch"})
        self.assertIn("2 שורות זהות", r.get_json()["message"])
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM admin_queue WHERE status='פתוח'"), 0)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM admin_queue WHERE task_id=?", (self.tid,)), 2)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE task_id=? AND meeting_id IN (?,?)",
                                     (self.tid, self.m1, self.m2)), 2)
        html = c.get("/admin/queue?site=1").get_data(as_text=True)
        self.assertIn('id="g-done">טופלו</span><b>2</b>', html)
        self.assertIn("צורפה למשימה", html)

    def test_new_task_takes_the_twin_too(self):
        c = self.login("admin@test")
        qid = self.db_val("SELECT MIN(id) FROM admin_queue")
        cid = self.db_val("SELECT contact_id FROM memberships WHERE site_id=1 LIMIT 1")
        c.post(f"/admin/queue/{qid}/complete", data={"topic": "מסירה", "text": "תיקי דייר מסחר", "contact_id": cid,
                                                    "status": "פתוחה"})
        new_id = self.db_val("SELECT task_id FROM admin_queue WHERE id=?", (qid,))
        self.assertTrue(new_id)
        self.assertEqual(self.db_val("SELECT task_id FROM admin_queue WHERE id != ?", (qid,)), new_id)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (new_id,)), 2)


if __name__ == "__main__":
    unittest.main()

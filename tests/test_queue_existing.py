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

    def test_rows_already_recorded_are_marked_within_their_site(self):
        html = self.login("admin@test").get("/admin/queue?site=1").get_data(as_text=True)
        self.assertEqual(html.count('data-sure="1"'), 1)  # only the row found in this site's protocol
        self.assertIn("כבר קיימת כמשימה", html)
        self.assertIn("בפרוטוקול 2026-09-01", html)
        self.assertIn("סימון 1 השורות שכבר קיימות כמשימה", html)
        self.assertIn("/sites/1/protocol-search?q=", html)
        self.assertNotIn("W1", html)  # the other site's task is never offered


if __name__ == "__main__":
    unittest.main()

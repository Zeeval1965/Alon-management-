"""The site's open-task list under a topic: chip counts are of that topic, an empty list says why and how to
see more, and the sub-task tool appears only after tasks are marked."""
import datetime as dt
import re

from test_app import AppTestCase
import app as A


class TopicFilterTests(AppTestCase):
    def setUp(self):
        super().setUp()
        past = (dt.date.today() - dt.timedelta(days=5)).isoformat()
        with A.app.app_context():
            d = A.db()
            for i in range(3):  # late tasks in another topic
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, target_text) "
                          "VALUES (1, ?, 'שלד', 'יציקת תקרה בקומה', 'פתוחה', ?, 'x')", (f"2026-11-01#{i}", past))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text) "
                      "VALUES (1, '2026-11-01#9', 'אדריכלות', 'עדכון תוכניות קומה', 'פתוחה', '')")
            d.commit()

    def _chip(self, html, label):
        return int(re.search(label + r" <b>(\d+)</b>", html).group(1))

    def test_counts_follow_the_topic_and_empty_list_explains(self):
        c = self.login("admin@test")
        html = c.get("/sites/1?f=late&topic=אדריכלות").get_data(as_text=True)
        self.assertEqual(0, self._chip(html, "באיחור ומיידי"))
        self.assertEqual(1, self._chip(html, "כל הפתוחות"))
        self.assertIn('אין משימות "באיחור ומיידי" בנושא אדריכלות', html)
        self.assertIn("הצגת כל הפתוחות בנושא", html)
        self.assertEqual(3, self._chip(c.get("/sites/1?f=late").get_data(as_text=True), "באיחור ומיידי"))

    def test_sub_task_tool_is_hidden_until_marked(self):
        html = self.login("admin@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn('id="subitems-form"', html)
        self.assertRegex(html, r'id="subitems-form"[^>]*hidden')
        self.assertNotIn("סמן משימות בעמודה #", html)

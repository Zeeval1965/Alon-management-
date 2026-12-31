"""The site dashboard shows one rubric per topic, and the tasks of a topic stay together under it."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class TopicRubricTests(AppTestCase):
    def test_each_topic_gets_one_rubric_row_and_its_tasks_stay_together(self):
        with A.app.app_context():
            d = A.db()
            for code, topic, text in (("RB1", "קבלן", "משימה ראשונה לקבלן"),
                                      ("RB2", "ביצוע", "משימה לביצוע אחת"),
                                      ("RB3", "קבלן", "משימה שנייה לקבלן"),
                                      ("RB4", "ביצוע", "משימה לביצוע שתיים")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (1, ?, ?, ?, 'פתוחה', '2026-11-01')", (code, topic, text))
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertEqual(html.count('colspan="8" style="background:#EEEEEE;font-weight:700">קבלן<'), 1)
        self.assertEqual(html.count('colspan="8" style="background:#EEEEEE;font-weight:700">ביצוע<'), 1)
        # tasks of the first rubric come before the second rubric's header
        self.assertLess(html.index("משימה ראשונה לקבלן"), html.index("משימה לביצוע אחת"))
        self.assertLess(html.index("משימה שנייה לקבלן"), html.index("משימה לביצוע אחת"))

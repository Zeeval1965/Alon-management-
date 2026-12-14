"""A topic with no open tasks (from "נושאים בלי פתוחות") shows its closed, decided and for-information tasks."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TopicRestTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for no, text, status in (("a1", "בדיקת אקוסטיקה בחדר מכונות", "בוצע"),
                                     ("a2", "אישור יועץ אקוסטי לתקרה", "לידיעה"),
                                     ("b1", "משימה פתוחה בנושא אחר", "פתוחה")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, closed_at) VALUES (1,?,?,?,?,?)",
                          (no, "אקוסטי" if no[0] == "a" else "חשמל", text, status, "2026-11-01" if status == "בוצע" else None))
            d.commit()

    def test_closed_and_info_tasks_of_the_topic_are_listed(self):
        h = self.login("sup@test").get("/sites/1", query_string={"f": "all", "topic": "אקוסטי"}).get_data(as_text=True)
        self.assertIn('id="topic-rest"', h)
        rest = h[h.index('id="topic-rest"'):]
        self.assertIn("בדיקת אקוסטיקה בחדר מכונות", rest)
        self.assertIn("אישור יועץ אקוסטי לתקרה", rest)
        self.assertNotIn("משימה פתוחה בנושא אחר", rest)
        self.assertIn('href="#topic-rest"', h)

    def test_no_section_without_a_topic(self):
        h = self.login("sup@test").get("/sites/1").get_data(as_text=True)
        self.assertNotIn('id="topic-rest"', h)

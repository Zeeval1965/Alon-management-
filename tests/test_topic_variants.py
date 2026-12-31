"""Two topics that look the same on screen ('אדריכלות' twice) count as one: invisible marks, odd spaces,
quote variants and a trailing colon do not split a topic."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TopicVariantTests(AppTestCase):
    def test_clean_topic(self):
        for raw in ["אדריכלות", "אדריכלות ", "‏אדריכלות", "אדריכלות:", "אדריכלות ", "‫אדריכלות‬."]:
            self.assertEqual(A.clean_topic(raw), "אדריכלות", repr(raw))
        self.assertEqual(A.clean_topic("מ״ע  ראשי"), 'מ"ע ראשי')
        self.assertEqual(A.clean_topic("בניין א'"), "בניין א'")

    def test_dashboard_counts_equal_looking_topics_once(self):
        with A.app.app_context():
            d = A.db()
            for i, topic in enumerate(["אדריכלות", "‏אדריכלות", "אדריכלות:"]):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, ?, ?, ?, 'פתוחה')",
                          (f"n{i}", topic, f"משימה מספר {i} באדריכלות"))
            d.commit()
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertEqual(html.count('<span class="tname">אדריכלות</span>'), 1)
        self.assertIn("3 פתוחות", html)

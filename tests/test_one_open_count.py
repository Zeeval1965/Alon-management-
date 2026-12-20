"""One meaning of "open": the task desk counts the same open tasks as the dashboard; items for information and
decisions are listed apart under their own count (an outside audit found 55 on the desk against 27 elsewhere)."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class OneOpenCountTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for no, text, status in (("a1", "לסגור פתח בגג", "פתוחה"), ("a2", "להגיש מפרט", "בטיפול"),
                                     ("a3", "לידיעת הקבלן: שינוי בלוח", "לידיעה"), ("a4", "הוחלט על חיפוי אבן", "החלטה"),
                                     ("a5", "בוצע כבר", "בוצע")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,'כללי',?,?)", (no, text, status))
            d.commit()

    def test_desk_counts_open_only_and_lists_the_rest_apart(self):
        h = self.login("sup@test").get("/sites/1/task-desk").get_data(as_text=True)
        self.assertIn("2 משימות פתוחות, ועוד 2 לידיעה והחלטות למטה", h)
        top, rest = h.split("לידיעה והחלטות (2)", 1)
        self.assertIn("לסגור פתח בגג", top)
        self.assertIn("להגיש מפרט", top)
        self.assertNotIn("לידיעת הקבלן", top)
        self.assertIn("לידיעת הקבלן", rest)
        self.assertIn("הוחלט על חיפוי אבן", rest)
        self.assertNotIn("בוצע כבר", h)

    def test_same_number_as_dashboard_card(self):
        with A.app.app_context():
            self.assertEqual(A.site_kpis(1)["open"], 2)

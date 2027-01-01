"""The question mark beside what the system worked out (the user, 1.1.2027): short, and the same window everywhere."""
import html
import re
from test_app import AppTestCase
from test_floor_link import two_buildings
import app as A
import explain
A.app.config["WTF_CSRF_ENABLED"] = False


class Explain(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            two_buildings(d)
            d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,'44','קירות ותקרה קומה 1','2026-12-01','2026-12-31')")
            d.commit()

    def marks(self, url):
        h = self.login("sup@test").get(url).get_data(as_text=True)
        self.assertEqual(h.count('d.id="xq-d"'), 1, url)  # the window's script stands once in a page
        return {html.unescape(t): html.unescape(b) for t, b in re.findall(r'class="xq"[^>]*data-t="([^"]*)"[^>]*data-b="([^"]*)"', h)}

    def test_where_the_marks_stand(self):
        home = self.marks("/sites/1/today")
        self.assertEqual(set(home), {"שלבי הביצוע", "המצב מול לוח הזמנים", "צפוי להיתקע בישיבה הבאה"})
        self.assertIn("חשבון 11/2026 ולוח הזמנים", home["שלבי הביצוע"])
        self.assertEqual(set(self.marks("/sites/1/plan-vs-paid")), {"התהליכים הבאים"})

    def test_every_explanation_is_short_and_has_its_parts(self):
        with A.app.test_request_context():
            for key in ("stage", "position", "forecast", "next"):
                t = explain.texts(key, 1)
                self.assertEqual(len(t), 4)
                for part in t:
                    self.assertTrue(part)
                    self.assertLessEqual(len(part), 120, part)
                    self.assertNotIn("₪", part)

    def test_without_a_schedule_it_is_not_named(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM schedule_acts"); A.db().commit()
        with A.app.test_request_context():
            self.assertNotIn("לוח הזמנים", explain.texts("stage", 1)[2])

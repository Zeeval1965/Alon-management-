"""The supervisor's topic cards (option ב): worst topic first, late with average days, untreated, for information,
the five worst shown and the rest under "המשך", quiet topics folded apart, one site only."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TopicCardTests(AppTestCase):
    def setUp(self):
        super().setUp()
        past = lambda d: (dt.date.today() - dt.timedelta(days=d)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            rows = [("קבלן", "הזמנת חלונות לכל הדירות", "פתוחה", past(20)), ("קבלן", "אישורי ציוד לחשמל", "פתוחה", past(40)),
                    ("קבלן", "ניקוי האתר", "פתוחה", None), ("אדריכלות", "פרט מעקה", "פתוחה", None),
                    ("אדריכלות", "עדכון חזיתות", "לידיעה", None), ("כלל נושא", "סעיף כללי שנסגר", "בוצע", None)]
            for i, (topic, text, status, target) in enumerate(rows):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date) VALUES (1,?,?,?,?,?)",
                          (f"n{i}", topic, text, status, target))
            for i in range(7):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?, 'פתוחה')",
                          (f"x{i}", f"נושא {i}", f"משימה {i}"))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date) VALUES (2,'o1','אתר אחר','לא כאן','פתוחה',?)", (past(5),))
            d.commit()
        self.html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)

    def test_worst_topic_first_with_average_days(self):
        h = self.html
        self.assertLess(h.index('<span class="tname">קבלן</span>'), h.index('<span class="tname">אדריכלות</span>'))
        self.assertIn("2 באיחור · ממוצע 30 ימים", h)
        self.assertIn("המאחרת ביותר: אישורי ציוד לחשמל, 40 ימים", h)
        self.assertIn("1 לידיעה", h)

    def test_five_shown_and_the_rest_under_continue(self):
        h = self.html
        head = h.index('class="wcards"')
        more = h.index("המשך: עוד")
        self.assertEqual(h[head:more].count('class="wcard"'), 5)
        self.assertIn("המשך: עוד 4 נושאים עם פתוחות", h)  # 9 topics with open or for-information items

    def test_quiet_topic_is_folded_apart(self):
        self.assertIn("נושאים בלי פתוחות (1)", self.html)
        self.assertNotIn("לא כאן", self.html)

"""A trade (תחום) for every task: proposed from its wording, approved by a manager, and used by the forecast instead of
general topics such as קבלן. The protocol's own topic never changes."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class GuessTests(AppTestCase):
    def test_what_opens_the_task_decides(self):
        text = "ג'קוזי בהתאמה לסעיף 27: יש להעביר מפרטים ליועץ החשמל למיקום לוח חשמל"
        self.assertEqual(A.main_topic_guess("קבלן", text), "אינסטלציה")
        self.assertEqual(A.main_topic_guess("קבלן", "התבור 44 : נדרש להשלים תכנון פרגולה"), "מסגרות ומעקות")

    def test_heading_is_not_a_task(self):
        h = lambda topic, text: A.is_heading_task({"topic": topic, "text": text})
        self.assertTrue(h("", "שינויי דיירים"))
        self.assertTrue(h("", "עבודות נוספות - חריגים"))
        self.assertFalse(h("", "היתר שינויים: להעביר תוכנית"))
        self.assertFalse(h("היתר שינויים", "היתר שינויים"))  # it has a topic of its own
        self.assertFalse(h("", ""))


class TradeTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda d: (dt.date.today() - dt.timedelta(days=d)).isoformat()
        with A.app.app_context():
            d = A.db()
            add = lambda no, topic, text, st="פתוחה", site=1: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (?,?,?,?,?)", (site, no, topic, text, st)).lastrowid
            self.perg = add("p", "קבלן", "פרגולה: להשלים תכנון")
            self.tile = add("r", "ביצוע", "ריצוף לובי לאישור")
            self.blank = add("b", "קבלן", "לתאם פגישה עם הנציג")
            self.tie = add("t", "", "איטום מעלית", "בוצע")
            self.head = add("h", "", "שינויי דיירים", "בוצע")
            self.other = add("o", "קבלן", "פרגולה באתר אחר", site=2)
            for i in range(5):
                m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                              (day(40 - 7 * i),)).lastrowid
                for t in (self.perg, self.tile, self.head):
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,'')", (t, m))
            d.commit()

    def trade(self, tid):
        return self.db_val("SELECT main_topic_set FROM tasks WHERE id=?", (tid,))

    def forecast(self):
        with A.app.test_request_context():
            rows = A.db().execute("SELECT * FROM tasks WHERE site_id=1").fetchall()
            return [x["name"] for x in A.topic_forecast(1, rows, A.site_trades(1, rows))["now"]]

    def test_proposals(self):
        with A.app.test_request_context():
            got = {x["t"]["id"]: (x["trade"], x["sure"]) for x in A.trades_waiting(1)}
        self.assertEqual(got[self.perg], ("מסגרות ומעקות", True))
        self.assertEqual(got[self.blank], ("", False))
        self.assertFalse(got[self.tie][1])
        self.assertNotIn(self.head, got)
        self.assertNotIn(self.other, got)

    def test_nothing_changes_before_approval_and_execution_is_the_contractor(self):
        self.assertEqual(self.forecast(), ["קבלן"])  # ביצוע and קבלן count as one; the repeated heading is left out

    def test_approving_all_clear_ones(self):
        c = self.login("sup@test")
        self.assertIn('id="trades"', c.get("/sites/1/topic-model").get_data(as_text=True))
        c.post("/sites/1/topic-model", data={"action": "sure_trades"})
        self.assertEqual((self.trade(self.perg), self.trade(self.tile)), ("מסגרות ומעקות", "ריצוף וחיפוי"))
        self.assertEqual([self.trade(t) for t in (self.blank, self.tie, self.head, self.other)], [None] * 4)
        self.assertEqual(self.db_val("SELECT topic FROM tasks WHERE id=?", (self.perg,)), "קבלן")
        self.assertEqual(sorted(self.forecast()), ["מסגרות ומעקות", "ריצוף וחיפוי"])

    def test_approving_marked_ones_only(self):
        c = self.login("sup@test")
        c.post("/sites/1/topic-model", data={"action": "set_trades", "task": [str(self.perg), str(self.tile), str(self.other)],
                                             f"trade_{self.perg}": "אלומיניום", f"trade_{self.tile}": "לא קיים",
                                             f"trade_{self.other}": "אלומיניום"})
        self.assertEqual([self.trade(t) for t in (self.perg, self.tile, self.other)], ["אלומיניום", None, None])

    def test_forecast_link_lists_the_trade_tasks(self):
        c = self.login("sup@test")
        c.post("/sites/1/topic-model", data={"action": "sure_trades"})
        for url in ("/sites/1/supervisor-board", "/sites/1/today"):
            self.assertIn("ריצוף וחיפוי", c.get(url).get_data(as_text=True))
        html = c.get("/sites/1", query_string={"f": "all", "topic": "תחום ריצוף וחיפוי"}).get_data(as_text=True)
        self.assertIn(f'data-task="{self.tile}"', html)
        self.assertNotIn(f'data-task="{self.perg}"', html)

    def test_card_shows_and_changes_the_trade(self):
        c = self.login("sup@test")
        self.assertIn(f'action="/tasks/{self.perg}/main-topic"', c.get(f"/tasks/{self.perg}").get_data(as_text=True))
        c.post(f"/tasks/{self.perg}/main-topic", data={"main": "אלומיניום"})
        self.assertEqual(self.trade(self.perg), "אלומיניום")

    def test_managers_only(self):
        self.assertEqual(self.login("owner@test").post("/sites/1/topic-model", data={"action": "sure_trades"}).status_code, 403)
        self.assertIsNone(self.trade(self.perg))

"""What the app is not sure about waits under "לאשר" on "היום" with two buttons (the user's pick, 2026-12-27)."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class UnsureTodayTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            ins = lambda site, no, text, target, status="פתוחה": d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, created_at) "
                "VALUES (?,?,'קבלן',?,?,?,'2026-11-26')", (site, no, text, status, target)).lastrowid
            self.a = ins(1, "2026-11-26#1", "אושר קילוף טיח בחזיתות", "החלטה")
            self.plain = ins(1, "2026-11-26#2", "להזמין דלתות", "מיידי")
            self.done = ins(1, "2026-11-26#3", "גוון שנבחר", "החלטה", "בוצע")
            self.other = ins(2, "2026-11-26#4", "גוון באתר השני", "החלטה")
            d.commit()

    def _today(self, who="sup@test", url="/sites/1/today"):
        return self.login(who).get(url).get_data(as_text=True)

    def _answer(self, value, tid=None, who="sup@test"):
        return self.login(who).post(f"/tasks/{tid or self.a}/unsure", data={"value": value, "next": "/sites/1/today#g-approve"})

    def _status(self, tid):
        return self.db_val("SELECT status FROM tasks WHERE id=?", (tid,))

    def test_only_open_tasks_with_a_decision_target_are_asked(self):
        h = self._today()
        self.assertIn("לא בטוח: 1 לבדיקה שלך", h)
        self.assertIn(f'action="/tasks/{self.a}/unsure"', h)
        for tid in (self.plain, self.done, self.other):
            self.assertNotIn(f'action="/tasks/{tid}/unsure"', h)

    def test_close_keeps_it_as_a_decision(self):
        self.assertEqual(302, self._answer("close").status_code)
        self.assertEqual("החלטה", self._status(self.a))
        self.assertNotIn("לא בטוח:", self._today())

    def test_keep_leaves_it_open_and_does_not_ask_again(self):
        self._answer("keep")
        self.assertEqual("פתוחה", self._status(self.a))
        self.assertNotIn("לא בטוח:", self._today())

    def test_a_second_press_changes_nothing(self):
        self._answer("close")
        self._answer("keep")
        self.assertEqual("החלטה", self._status(self.a))

    def test_others_cannot_answer(self):
        self.assertEqual(403, self._answer("close", who="cons@test").status_code)
        self.assertEqual("פתוחה", self._status(self.a))
        self.assertEqual(400, self._answer("x").status_code)

    def test_the_administrator_sees_every_site(self):
        h = self._today("admin@test", "/")
        self.assertIn("לא בטוח: 2 לבדיקה שלך", h)
        self.assertIn(f'action="/tasks/{self.other}/unsure"', h)

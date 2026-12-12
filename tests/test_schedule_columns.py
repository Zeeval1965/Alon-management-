"""The implementation schedule columns on the site page: opened, first target, current target, how many times
the target moved, and the state against the target. A closed task raises no date flag."""
import datetime as dt

from test_app import AppTestCase
import app as A


def iso(days):
    return (dt.date.today() + dt.timedelta(days=days)).isoformat()


def ddmmyy(iso_day):
    y, m, d = iso_day.split("-")
    return f"{d}.{m}.{y[2:]}"


class ScheduleColumnTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.late = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date, target_text) "
                                  "VALUES (1, '2026-11-01#1', 'שלד', 'איטום מרפסות בכל הקומות', 'פתוחה', ?, ?, ?)",
                                  (iso(-40), iso(-5), ddmmyy(iso(-5)))).lastrowid
            for days in (-20, -10, -5):
                d.execute("INSERT INTO task_targets(task_id, target_text) VALUES (?, ?)", (self.late, ddmmyy(iso(days))))
            self.done = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date, closed_at) "
                                  "VALUES (1, '2026-11-01#2', 'שלד', 'הזמנת חלונות', 'בוצע', ?, ?, ?)",
                                  (iso(-40), iso(-30), iso(-2))).lastrowid
            self.soon = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date) "
                                  "VALUES (1, '2026-11-01#3', 'שלד', 'ריצוף לובי', 'פתוחה', ?, ?)", (iso(-3), iso(3))).lastrowid
            d.commit()

    def test_schedule_from_the_protocols_history(self):
        with A.app.app_context():
            z = A.task_schedules(1)
        self.assertEqual(z[self.late]["first"], ddmmyy(iso(-20)))
        self.assertEqual(z[self.late]["current"], ddmmyy(iso(-5)))
        self.assertEqual(z[self.late]["moves"], 2)
        self.assertEqual(z[self.late]["state"], "באיחור 5 ימים")
        self.assertEqual(z[self.soon]["state"], "השבוע (3 ימים)")

    def test_closed_task_raises_no_date_flag(self):
        with A.app.app_context():
            z = A.task_schedules(1)[self.done]
        self.assertIsNone(z["days"])
        self.assertEqual(z["state"], f"בוצע {ddmmyy(iso(-2))}")

    def test_site_page_shows_columns_sorts_and_filters(self):
        c = self.login("admin@test")
        html = c.get("/sites/1").get_data(as_text=True)
        self.assertIn("<th style=\"min-width:230px\">לוח זמנים</th>", html)
        self.assertIn("באיחור 5 ימים", html)
        html = c.get("/sites/1?f=moved").get_data(as_text=True)
        self.assertIn('style="width:100%">איטום מרפסות', html)
        self.assertNotIn('style="width:100%">ריצוף לובי', html)
        html = c.get("/sites/1?sort=late").get_data(as_text=True)
        self.assertLess(html.index('style="width:100%">איטום מרפסות'), html.index('style="width:100%">ריצוף לובי'))

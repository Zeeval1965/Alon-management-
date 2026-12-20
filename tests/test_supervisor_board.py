"""לוח בקרה מפקח: a page of its own (not the site's home), for task managers only. Tiles, critical tasks, who holds
the ball, the topics forecast to be stuck at the next meeting, and a check of that forecast on past protocols."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class SupervisorBoardTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda d: (dt.date.today() - dt.timedelta(days=d)).isoformat()
        with A.app.app_context():
            d = A.db()
            ms = [d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                            (day(60 - 7 * i),)).lastrowid for i in range(7)]
            elec = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                             "VALUES (1,'e1','חשמל','אישורי ציוד לחשמל','פתוחה',?)", (day(80),)).lastrowid
            alu = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, assignee_text) "
                            "VALUES (1,'a1','אלומיניום','אישור קבלן אלומיניום','פתוחה',?,'יזם')", (day(80),)).lastrowid
            for i, m in enumerate(ms):
                # the electrical target moves every protocol; the aluminium one stays far ahead
                target = (dt.date.today() - dt.timedelta(days=55 - 7 * i)).strftime("%d.%m.%y")
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,?)", (elec, m, target))
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,'31.12.30')", (alu, m))
                # cleaning: a new task every protocol, closed the same day
                t = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                              "VALUES (1,?,'ניקיון','ניקוי קומה','בוצע')", (f"n{i}",)).lastrowid
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,'מיידי')", (t, m))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (2,'x1','זר','לא כאן','פתוחה')")
            d.commit()

    def test_managers_only(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/supervisor-board").status_code, 403)
        self.assertEqual(self.login("cons@test").get("/sites/1/supervisor-board").status_code, 403)
        self.assertEqual(self.login("sup@test").get("/sites/1/supervisor-board").status_code, 200)

    def test_menu_link_for_supervisor_only(self):
        # moved from the menu to "כלים" (the site management page) on 2026-12-20
        self.assertIn("לוח בקרה מפקח", self.login("sup@test").get("/sites/1/manage").get_data(as_text=True))
        self.assertNotIn("לוח בקרה מפקח", self.login("cons@test").get("/sites/1/manage").get_data(as_text=True))

    def test_forecast_names_stuck_topics_not_closed_ones(self):
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        fc = h[h.index('id="fc-h"'):h.index('id="crit-h"')]
        self.assertIn("חשמל", fc)
        self.assertIn("אלומיניום", fc)
        self.assertNotIn("ניקיון", fc)
        self.assertIn("יעד נדחה ב-1", fc)
        self.assertNotIn("לא כאן", h)

    def test_backtest_on_past_protocols(self):
        with A.app.test_request_context():
            tasks = A.db().execute("SELECT * FROM tasks WHERE site_id=1 AND merged_into IS NULL").fetchall()
            topic_of = A.site_topics(1, A.db().execute("SELECT * FROM tasks WHERE site_id=1").fetchall())
            fc = A.topic_forecast(1, tasks, topic_of)
        self.assertEqual(fc["n_checks"], 7 - A.BOARD_MIN_HISTORY)
        self.assertEqual(fc["pct"], 100)
        self.assertLess(fc["base_pct"], 100)  # counting mentions alone also picks the cleaning, never stuck
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        self.assertIn("פרוטוקולים נבדקו", h)

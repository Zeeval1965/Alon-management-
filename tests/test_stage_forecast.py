"""Forecast from the schedule and paid invoices: stage_plan (planned dates per stage) and stage_payments
(cumulative percent paid per stage). Only what was known on a protocol's day counts in the check on the past."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

day = lambda d: (dt.date.today() + dt.timedelta(days=d)).isoformat()


class StageForecastTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            ms = [d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                            (day(-40 + 7 * i),)).lastrowid for i in range(5)]
            add = lambda no, topic, text: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,'פתוחה')",
                (no, topic, text)).lastrowid
            self.skel = add("s1", "שלד", "הזמנת ברזל")
            self.plumb = add("p1", "כללי", "צנרת אינסטלציה בקומה 2")
            self.demo = add("h1", "הריסה", "פינוי פסולת הריסה")
            for i, m in enumerate(ms):
                for t in (self.skel, self.demo) + ((self.plumb,) if i < 2 else ()):
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,'31.12.30')", (t, m))
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,?,?)",
                      (self.plumb, ms[-1], day(0)))
            d.execute("INSERT INTO stage_plan(site_id, stage, planned_start, planned_end) VALUES (1,'שלד',?,?)",
                      (day(20), day(200)))
            d.execute("INSERT INTO stage_plan(site_id, stage, planned_start, planned_end) VALUES (1,'הריסה',?,?)",
                      (day(-90), day(-30)))
            d.execute("INSERT INTO stage_payments(site_id, stage, paid_date, pct) VALUES (1,'הריסה',?,60)", (day(-50),))
            d.execute("INSERT INTO stage_payments(site_id, stage, paid_date, pct) VALUES (1,'הריסה',?,100)", (day(-5),))
            d.execute("INSERT INTO stage_payments(site_id, stage, paid_date, pct) VALUES (1,'אינסטלציה',?,40)", (day(-3),))
            d.commit()

    def test_timeline_sees_only_invoices_known_that_day(self):
        with A.app.app_context():
            self.assertEqual(A.stage_timeline(1)["הריסה"]["pct"], 100)
            self.assertEqual(A.stage_timeline(1, day(-20))["הריסה"]["pct"], 60)
            self.assertEqual(A.stage_timeline(1, day(-60)).get("אינסטלציה"), None)

    def test_topic_to_stage_by_name_or_wording(self):
        with A.app.app_context():
            tasks = A.db().execute("SELECT * FROM tasks WHERE site_id=1").fetchall()
            topic_of = A.site_topics(1, tasks)
            st = A.topic_stages(topic_of, tasks, A.DEFAULT_STAGES)
        self.assertEqual(st[topic_of[self.skel]], "שלד")
        self.assertEqual(st[topic_of[self.demo]], "הריסה")
        self.assertEqual(st[topic_of[self.plumb]], "אינסטלציה")  # topic "כללי", named in the wording

    def test_signal(self):
        line = {"start": day(20), "end": day(200), "pct": 0, "paid": ""}
        self.assertEqual(A.stage_signal("שלד", line, day(0))[0], A.STAGE_WEIGHT_SOON)
        self.assertEqual(A.stage_signal("שלד", line, day(-60))[0], 0)  # too far ahead
        self.assertEqual(A.stage_signal("שלד", line, day(30))[0], A.STAGE_WEIGHT_NOW)
        self.assertEqual(A.stage_signal("שלד", line, day(201))[0], A.STAGE_WEIGHT_LATE)
        self.assertEqual(A.stage_signal("שלד", dict(line, pct=100), day(201))[0], 0)

    def test_board_shows_stage_reason_and_doubtful_tasks(self):
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        fc = h[h.index('id="fc-h"'):h.index('id="crit-h"')]
        self.assertIn("שלב שלד מתחיל ב-", fc)
        sec = h[h.index('id="stage-h"'):h.index('id="check-h"')]
        gone, paid = sec.split("כבר שולם במלואו")[0], sec.split("כבר שולם במלואו")[1]
        self.assertIn("צנרת אינסטלציה", gone)  # dropped off, plumbing paid 40% only
        self.assertIn("שולם 40%", gone)
        self.assertIn("פינוי פסולת הריסה", paid)  # open, demolition paid in full
        self.assertNotIn("הזמנת ברזל", sec)
        self.assertIn("נעלמו לפני תשלום", h)
        self.assertIn("בלי לוח זמנים וחשבונות", h)

    def test_no_data_no_change(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM stage_plan")
            A.db().execute("DELETE FROM stage_payments")
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        self.assertNotIn('id="stage-h"', h)
        self.assertNotIn("נעלמו לפני תשלום", h)

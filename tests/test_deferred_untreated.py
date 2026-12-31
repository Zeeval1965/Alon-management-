"""'לטיפול בהמשך' (a task set aside until a date or a construction stage, whichever first) and untreated tasks
(open, not mentioned in the last N protocols of their kind): both stay open, chained to their topic, and are raised."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class DeferredUntreatedTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            self.meetings = []
            for i, day in enumerate(["2026-10-01", "2026-10-08", "2026-10-15", "2026-10-22", "2026-10-29"]):
                self.meetings.append(d.execute(
                    "INSERT INTO meetings(site_id, kind, meeting_date, status, published_at) VALUES (1, 'ביצוע', ?, 'published', ?)",
                    (day, day)).lastrowid)
            # a planning protocol later on must not count against execution tasks
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, published_at) "
                      "VALUES (1, 'תכנון להיתר', '2026-11-05', 'published', '2026-11-05')")
            self.old = self._task(d, "1", "קונסטרוקציה", "תיקון סטיות במרתף לפי מדידה", self.meetings[0])
            self.recent = self._task(d, "2", "אדריכלות", "הגשת פרט מעקה למרפסות", self.meetings[4])
            self.mid = self._task(d, "3", "קבלן", "הזמנת חלונות לכל הדירות", self.meetings[1])
            # the other site: same shape, must never leak
            m2 = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, published_at) "
                           "VALUES (2, 'ביצוע', '2026-01-01', 'published', '2026-01-01')").lastrowid
            self.other = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                                   "VALUES (2, 'x1', 'חשמל', 'משימה של אתר אחר', 'פתוחה')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (self.other, m2))
            d.commit()

    def _task(self, d, no, topic, text, meeting_id):
        tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, last_meeting_id) "
                        "VALUES (1, ?, ?, ?, 'פתוחה', ?)", (no, topic, text, meeting_id)).lastrowid
        d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, meeting_id))
        return tid

    def _since(self, site_id=1):
        with A.app.app_context():
            tasks = A.db().execute("SELECT * FROM tasks WHERE site_id=?", (site_id,)).fetchall()
            return A.untreated_since(site_id, tasks)

    def test_untreated_after_three_protocols_of_the_same_kind(self):
        since = self._since()
        self.assertEqual(since.get(self.old), 4)  # four execution protocols after its last mention
        self.assertEqual(since.get(self.mid), 3)
        self.assertNotIn(self.recent, since)

    def test_threshold_is_adjustable_per_site(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/schedule", data={"digest_time": "08:00", "weekly_day": "ראשון", "untreated_after": "4"})
        self.assertEqual(r.status_code, 302)
        since = self._since()
        self.assertIn(self.old, since)
        self.assertNotIn(self.mid, since)
        with A.app.app_context():
            self.assertEqual(A.untreated_after(2), 3)  # the other site keeps the default

    def test_untreated_is_never_closed_and_is_raised_on_the_dashboard(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("לא טופלו · 2 נושאים", html)
        self.assertIn("לא טופלה: לא הוזכרה ב-4 הפרוטוקולים האחרונים", html)
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.old,)), "פתוחה")
        self.assertNotIn("משימה של אתר אחר", html)

    def test_untreated_comes_first_in_the_default_order(self):
        html = self.login("sup@test").get("/sites/1?f=all").get_data(as_text=True)
        self.assertLess(html.index("תיקון סטיות במרתף"), html.index("הגשת פרט מעקה"))

    def test_defer_by_date_hides_until_the_date(self):
        c = self.login("sup@test")
        future = (dt.date.today() + dt.timedelta(days=20)).isoformat()
        r = c.post(f"/tasks/{self.old}/defer", data={"defer_until": future})
        self.assertEqual(r.status_code, 302)
        t = self.db_one("SELECT * FROM tasks WHERE id=?", (self.old,))
        self.assertEqual((t["status"], t["defer_until"]), ("לטיפול בהמשך", future))
        self.assertNotIn(self.old, self._untreated_on_page(c))
        with A.app.app_context():
            today = dt.date.today().isoformat()
            self.assertFalse(A.deferred_due(t, today, set()))
            self.assertTrue(A.deferred_due(t, future, set()))

    def test_defer_by_stage_returns_when_the_stage_starts(self):
        c = self.login("sup@test")
        c.post(f"/tasks/{self.recent}/defer", data={"defer_stage": "שלד"})
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("חוזרים לטיפול</span>", html)
        with A.app.app_context():
            A.db().execute("INSERT INTO stage_status(site_id, level, stage, status) VALUES (1, 'קומה 1', 'שלד', 'בביצוע')")
            A.db().commit()
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("חוזרים לטיפול", html)
        self.assertIn("חזרה לטיפול · לטיפול בהמשך: חוזרת בשלב שלד", html)

    def test_date_or_stage_whichever_first(self):
        with A.app.app_context():
            t = {"status": "לטיפול בהמשך", "defer_until": "2027-06-01", "defer_stage": "גמר"}
            self.assertTrue(A.deferred_due(t, "2027-06-01", set()))
            self.assertTrue(A.deferred_due(t, "2027-01-01", {"גמר"}))
            self.assertFalse(A.deferred_due(t, "2027-01-01", {"שלד"}))

    def test_defer_needs_a_date_or_a_stage_and_a_known_stage(self):
        c = self.login("sup@test")
        self.assertEqual(c.post(f"/tasks/{self.old}/defer", data={}).status_code, 400)
        self.assertEqual(c.post(f"/tasks/{self.old}/defer", data={"defer_stage": "לא קיים"}).status_code, 400)

    def test_only_managers_of_that_site_defer(self):
        self.assertEqual(self.login("owner@test").post(f"/tasks/{self.old}/defer", data={"defer_stage": "שלד"}).status_code, 403)
        self.assertEqual(self.login("sup@test").post(f"/tasks/{self.other}/defer", data={"defer_stage": "שלד"}).status_code, 403)

    def test_other_status_clears_the_deferral(self):
        c = self.login("sup@test")
        c.post(f"/tasks/{self.old}/defer", data={"defer_stage": "שלד"})
        c.post(f"/tasks/{self.old}/status", data={"status": "בטיפול"})
        t = self.db_one("SELECT * FROM tasks WHERE id=?", (self.old,))
        self.assertEqual((t["status"], t["defer_stage"]), ("בטיפול", None))

    def test_deferred_is_kept_open_when_it_drops_out_of_a_protocol(self):
        self.assertIn("לטיפול בהמשך", A.GONE_KEEP_STATUSES)

    def _untreated_on_page(self, c):
        html = c.get("/sites/1?f=untreated").get_data(as_text=True)
        return {tid for tid in (self.old, self.mid, self.recent) if f'data-task="{tid}"' in html}

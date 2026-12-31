"""מסך "היום" (option א of the 2026-12-20 review): the supervisor's home on a site groups what to act on (to approve,
late, returned, untreated, forecast, this week), each row opening the task card; the administrator's home shows
the same over all sites; managers get the short menu (היום, משימות, פרוטוקולים, החלטות, ביצוע וכסף, כלים)."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TodayTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            ins = lambda site, no, text, status, target=None: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, target_text, created_at) "
                "VALUES (?,?,?,?,?,?,?,?)", (site, no, "חשמל", text, status, target, target or "", day(-60))).lastrowid
            self.late = ins(1, "2026-11-01#1", "להזמין לוח חשמל ראשי", "פתוחה", day(-10))
            self.week = ins(1, "2026-11-01#2", "לתאם בדיקת מעליות", "פתוחה", day(3))
            self.info = ins(1, "2026-11-01#3", "לידיעה: שינוי בתוכנית", "לידיעה")
            self.back = ins(1, "2026-11-01#4", "פיתוח שטח בחזית", A.DEFERRED_STATUS)
            self.gone = ins(1, "2026-11-01#5", "ניקוי פיר מעלית", "פתוחה")
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,NULL,?)", (self.gone, day(-1)))
            self.other = ins(2, "2026-11-02#1", "איטום גג באתר השני", "פתוחה", day(-4))
            d.commit()

    def test_groups_and_rows_open_task_card(self):
        h = self.login("sup@test").get("/sites/1/today").get_data(as_text=True)
        for title in ("לאשר", "באיחור", "חוזרים לטיפול", "היעד מתקרב"):
            self.assertIn(title, h)
        self.assertIn("להזמין לוח חשמל ראשי", h)
        self.assertIn("באיחור 10 ימים", h)
        self.assertIn(f'href="/tasks/{self.late}"', h)
        self.assertIn("לתאם בדיקת מעליות", h)
        self.assertIn("פיתוח שטח בחזית", h)  # set aside with no date or stage: due again
        self.assertIn("ניקוי פיר מעלית", h)  # dropped from a protocol: to close or keep
        self.assertNotIn("לידיעה: שינוי בתוכנית", h)
        self.assertNotIn("איטום גג באתר השני", h)

    def test_what_has_a_date_comes_first_and_what_has_none_is_counted(self):
        """The user, 27.12.2026: tasks whose date has passed or is near are the most important thing on the page."""
        c = self.login("sup@test")
        h = c.get("/sites/1/today").get_data(as_text=True)
        heads = [h.index(f'<section class="tg {x}" id="g-{k}"') for x, k in (("hot", "late"), ("warm", "week"), ("hot", "approve"))]
        self.assertEqual(heads, sorted(heads))
        self.assertIn("בעוד 3 ימים", h)
        self.assertIn("2 משימות פתוחות בלי תאריך יעד", h)  # self.gone, and self.back that is due again
        page = c.get("/sites/1?f=nodate").get_data(as_text=True)
        self.assertIn(f'data-task="{self.gone}"', page)
        self.assertNotIn(f'data-task="{self.late}"', page)
        page = c.get("/sites/1?f=week").get_data(as_text=True)
        self.assertIn(f'data-task="{self.week}"', page)
        self.assertNotIn(f'data-task="{self.late}"', page)

    def test_words_of_a_coming_date(self):
        self.assertEqual([A.due_words(x, "2026-12-27") for x in ("2026-12-27", "2026-12-28", "2027-01-02")],
                         ["היעד היום (27.12.26)", "היעד מחר (28.12.26)", "בעוד 6 ימים (02.01.27)"])

    def test_non_manager_goes_to_dashboard(self):
        r = self.login("owner@test").get("/sites/1/today")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/sites/1"))

    def test_manager_menu_is_short_and_dashboard_moved_to_tools(self):
        h = self.login("sup@test").get("/sites/1/today").get_data(as_text=True)
        nav = h[h.index('class="side"'):h.index("</nav>")]
        for label in ("ראשי", "משימות", "כלים"):
            self.assertIn(label, nav)
        self.assertNotIn("לוח בקרה מפקח", nav)
        tools = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        self.assertIn("לוח בקרה מפקח", tools)
        self.assertIn('href="/sites/1?full=1"', tools)

    def test_owner_menu_opens_with_their_own_home(self):
        h = self.login("owner@test").get("/sites/1").get_data(as_text=True)
        nav = h[h.index('class="side"'):h.index("</nav>")]
        self.assertIn('href="/sites/1">ראשי<', nav)
        self.assertNotIn("/sites/1/today", nav)

    def test_admin_home_shows_today_over_all_sites(self):
        h = self.login("admin@test").get("/").get_data(as_text=True)
        self.assertIn("קליטה שנכשלה: 0", h)  # nothing stuck: one quiet line, not a card
        self.assertIn("היום בכל האתרים", h)
        self.assertIn("להזמין לוח חשמל ראשי", h)
        self.assertIn("איטום גג באתר השני", h)
        self.assertIn("אתר שני", h)
        self.assertIn("אתרים במבט אחד", h)
        self.assertLess(h.index('<a class="btn" href="/sites/1/today">'), h.index('id="g-late"'))  # one press to a site's main screen


class ToolsTests(AppTestCase):
    """"כלים": what waits now, the weekly screens, and the maintenance screens folded below."""
    def test_tools_layout(self):
        h = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        self.assertIn("מחכה עכשיו", h)
        self.assertIn("בשימוש כל שבוע", h)
        weekly = h[h.index("בשימוש כל שבוע"):h.index('<details class="maint">')]
        self.assertIn("הכנה לישיבה הבאה", weekly)
        self.assertIn("לוח בקרה מפקח", weekly)
        maint = h[h.index('<details class="maint">'):]
        self.assertIn("יומן פעולות", maint)
        self.assertEqual(h.count(">פיקוח<"), 1)  # listed under two jobs, shown once


class StatusAnswersPendingTests(TodayTests):
    """2026-12-21: a status set by hand on a task that dropped out of a protocol takes it out of "לאשר"."""
    def test_open_status_keeps_it_and_leaves_the_queue(self):
        c = self.login("sup@test")
        c.post(f"/tasks/{self.gone}/status", data={"status": "בטיפול"})
        with A.app.app_context():
            d = A.db()
            self.assertIsNone(d.execute("SELECT 1 FROM task_closure_pending WHERE task_id=?", (self.gone,)).fetchone())
            self.assertIsNotNone(d.execute("SELECT 1 FROM closure_kept WHERE task_id=?", (self.gone,)).fetchone())
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (self.gone,)).fetchone()[0], "בטיפול")
        h = c.get("/sites/1/today").get_data(as_text=True)
        self.assertNotIn('id="g-approve"', h)  # nothing left to approve: the group is not shown

    def test_done_leaves_the_queue(self):
        self.login("sup@test").post(f"/tasks/{self.gone}/status", data={"status": "בוצע"})
        with A.app.app_context():
            self.assertIsNone(A.db().execute("SELECT 1 FROM task_closure_pending WHERE task_id=?", (self.gone,)).fetchone())

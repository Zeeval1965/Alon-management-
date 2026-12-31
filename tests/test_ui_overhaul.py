"""The interface review: numbers that add up, readable labels, one page frame for every screen,
a site page that starts with what is waiting, closing many tasks at once, and a start page per role."""
import re

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

SAME = "לבצע בדיקה והשלמת עבודות בקומה {} לפי התוכנית המאושרת"


class QuickFixTests(AppTestCase):
    def _tasks(self, rows):
        with A.app.app_context():
            d = A.db()
            for no, topic, text, status in rows:
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (1, ?, ?, ?, ?, '2026-11-01')", (no, topic, text, status))
            d.commit()

    def test_continuity_never_shows_fewer_than_zero_left(self):
        # near-identical wording under different topics joins one group; each topic keeps its own count
        self._tasks([(f"T{i}", topic, SAME.format(i), "פתוחה")
                     for i, topic in enumerate(["חשמל", "אינסטלציה", "שלד", "גמר"], 1)])
        with A.app.test_request_context():
            a = A._continuity_analysis_uncached(1)
        for r in a["topic_rows"]:
            self.assertGreaterEqual(r["after"], 0, r)
            self.assertEqual(r["before"] - r["removed"], r["after"])
        self.assertEqual(sum(r["after"] for r in a["topic_rows"]), a["units_after"])

    def test_the_status_label_is_dark_text_on_a_light_background(self):
        self._tasks([("A1", "חשמל", "בדיקת לוח חשמל", "פתוחה")])
        html = self.login("sup@test").get("/sites/1/search?kind=הכל").get_data(as_text=True)
        label = re.search(r'<span style="([^"]*)">סטטוס אחרון', html).group(1)
        self.assertNotIn("color:#fff", label)

    def test_contact_card_names_the_tasks(self):
        self._tasks([("A1", "חשמל", "בדיקת לוח חשמל בקומה 3", "פתוחה")])
        with A.app.app_context():
            d = A.db()
            owner = d.execute("SELECT id FROM contacts WHERE email='owner@test'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) "
                      "SELECT id, ?, 1, 1 FROM tasks WHERE public_no='A1'", (owner,))
            d.commit()
        html = self.login("sup@test").get(f"/sites/1/contacts/{owner}").get_data(as_text=True)
        self.assertIn("בדיקת לוח חשמל בקומה 3", html)

    def test_empty_values_are_blank_not_none(self):
        html = self.login("admin@test").get("/").get_data(as_text=True)
        self.assertNotIn(">None<", html)

    def test_file_names_keep_their_order_in_hebrew_text(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, source_name, status) VALUES (1, 'ביצוע', '30.11.26.pdf', 'draft')")
            A.db().commit()
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn('<bdi class="fname">30.11.26.pdf</bdi>', html)


class PageFrameTests(AppTestCase):
    def test_older_pages_have_the_site_frame(self):
        c = self.login("admin@test")  # the task-rules check is the administrator's
        for path in ("/sites/1/decisions", "/sites/1/supervision", "/sites/1/progress", "/sites/1/task-hygiene"):
            html = c.get(path).get_data(as_text=True)
            self.assertIn('class="side"', html, path)
            self.assertIn("<title>", html, path)
            self.assertIn('<main id="main">', html, path)
            self.assertEqual(html.count("<h1>"), 1, path)

    def test_admin_queue_has_the_frame(self):
        html = self.login("admin@test").get("/admin/queue").get_data(as_text=True)
        self.assertIn('<main id="main">', html)
        self.assertIn("תור מנהל מערכת", html)

    def test_one_top_bar_and_the_current_tab_is_marked(self):
        html = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        self.assertEqual(html.count("<header"), 1)
        self.assertIn('class="on" aria-current="page" href="/sites/1/manage"', html)


class SitePageTests(AppTestCase):
    def _open(self, n, target="מיידי"):
        with A.app.app_context():
            d = A.db()
            for i in range(n):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, created_at) "
                          "VALUES (1, ?, 'חשמל', ?, 'פתוחה', ?, '2026-11-01')", (f"N{i:02}", f"משימה מספר {i}", target))
            d.commit()

    def test_the_page_opens_with_what_waits(self):
        self._open(2)
        with A.app.app_context():
            A.db().execute("INSERT INTO task_closure_pending(task_id) SELECT id FROM tasks WHERE public_no='N00'")
            A.db().commit()
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertLess(html.index("מחכה לטיפולך"), html.index('id="open-h"'))
        self.assertIn("ממתינות לאישור סגירה", html)
        self.assertIn("משימות באיחור", html)

    def test_open_tasks_come_in_pages_of_25(self):
        self._open(30)
        c = self.login("sup@test")
        first = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("עמוד 1 מתוך 2", first)
        table = first[first.index("<table class=\"cards ot\"><tr><th>פתיחה"):first.index("</table>", first.index("<table class=\"cards ot\"><tr><th>פתיחה"))]
        self.assertEqual(table.count("משימה מספר "), 25)
        second = c.get("/sites/1?page=2").get_data(as_text=True)
        self.assertIn("עמוד 2 מתוך 2", second)

    def test_filter_by_late(self):
        self._open(1, target="מיידי")
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, created_at) "
                           "VALUES (1, 'L1', 'גמר', 'משימה רחוקה בזמן', 'פתוחה', '01.01.30', '2026-11-01')")
            A.db().commit()
        html = self.login("sup@test").get("/sites/1?f=late").get_data(as_text=True)
        table = html[html.index('<table class="cards ot"><tr><th>פתיחה'):html.index("</main>")]
        self.assertIn("משימה מספר 0", table)
        self.assertNotIn("משימה רחוקה בזמן", table)

    def test_someone_who_carries_out_tasks_starts_on_their_own(self):
        self._open(3)
        with A.app.app_context():
            d = A.db()
            owner = d.execute("SELECT id FROM contacts WHERE email='owner@test'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) "
                      "SELECT id, ?, 1, 1 FROM tasks WHERE public_no='N01'", (owner,))
            d.commit()
        html = self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("משימות פתוחות שלי", html)
        table = html[html.index('id="open-h"'):html.index('class="dash"')]
        self.assertIn("משימה מספר 1", table)
        self.assertNotIn("משימה מספר 0<", table)

    def test_each_row_has_quick_status_buttons_and_a_popup(self):
        self._open(1)
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn('class="seg"', html)  # פתוחה · בוצע · לידיעה in the row, the rest in the popup
        self.assertIn('id="fast-dlg"', html)


class BulkClosureTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for i in range(3):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (1, ?, 'חשמל', 'משימה', 'פתוחה', '2026-11-01')", (f"C{i}",))
            d.execute("INSERT INTO task_closure_pending(task_id) SELECT id FROM tasks")
            d.commit()
            self.ids = [r[0] for r in d.execute("SELECT id FROM tasks ORDER BY id")]

    def test_close_several_at_once(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/closure-bulk", data={"action": "approve", "task_id": [str(i) for i in self.ids[:2]]})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE status='בוצע'"), 2)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 1)
        self.assertIn("2 משימות נסגרו כבוצע", c.get("/sites/1/warnings").get_data(as_text=True))

    def test_keep_and_information(self):
        c = self.login("sup@test")
        c.post("/sites/1/closure-bulk", data={"action": "keep", "task_id": [str(self.ids[0])]})
        c.post("/sites/1/closure-bulk", data={"action": "info", "task_id": [str(self.ids[1])]})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.ids[0],)), "פתוחה")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.ids[1],)), "לידיעה")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 1)

    def test_only_managers(self):
        r = self.login("owner@test").post("/sites/1/closure-bulk", data={"action": "approve", "task_id": [str(self.ids[0])]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 3)

    def test_the_page_offers_select_all(self):
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn('id="bulk-all"', html)
        self.assertEqual(html.count('class="bulk-one"'), 3)


class TaskEditDateTests(AppTestCase):
    def test_a_new_target_updates_the_overdue_date(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, target_date) "
                           "VALUES (1, 'E1', 'חשמל', 'משימה', 'פתוחה', '01.01.26', '2026-01-01')")
            A.db().commit()
            tid = A.db().execute("SELECT id FROM tasks WHERE public_no='E1'").fetchone()[0]
        c = self.login("sup@test")
        c.post(f"/tasks/{tid}/edit", data={"text": "משימה", "status": "פתוחה", "target_text": "01.01.26",
                                            "target_day": "2027-03-15"})
        self.assertEqual(self.db_val("SELECT target_date FROM tasks WHERE id=?", (tid,)), "2027-03-15")
        self.assertEqual(self.db_val("SELECT target_text FROM tasks WHERE id=?", (tid,)), "15.03.27")
        c.post(f"/tasks/{tid}/edit", data={"text": "משימה", "status": "פתוחה", "target_text": "מיידי",
                                            "target_day": "2027-03-15"})
        self.assertEqual(self.db_val("SELECT target_text FROM tasks WHERE id=?", (tid,)), "מיידי")


class TopicCardTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            m1 = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-08-04')").lastrowid
            m2 = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-08-11')").lastrowid
            for no, topic, text, status, meets in [("A", "היתר שינויים", "הגשת היתר", "פתוחה", (m1, m2)),
                                                   ("B", "היתר שינויים", "תשלום אגרה", "בוצע", (m1,)),
                                                   ("C", "מפרטים", "מפרט מטבח", "פתוחה", (m2,))]:
                t = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,?)",
                              (no, topic, text, status)).lastrowid
                for m in meets:
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)", (t, m, topic, text))
            d.commit()

    def test_cards_count_mentions_and_open_tasks(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        cards = html[html.index('id="topic-h"'):html.index('id="open-h"')]
        self.assertIn('<span class="tname">היתר שינויים</span><small>פתוחה אחת · 3 אזכורים</small>', cards)
        self.assertIn('<span class="tname">מפרטים</span><small>פתוחה אחת · אזכור אחד</small>', cards)
        self.assertLess(cards.index("היתר שינויים"), cards.index("מפרטים"))  # same trouble: most mentioned first

    def test_a_card_filters_the_open_list(self):
        html = self.login("sup@test").get("/sites/1?topic=מפרטים").get_data(as_text=True)
        table = html[html.index('<table class="cards ot"><tr><th>פתיחה'):html.index("</main>")]
        self.assertIn("מפרט מטבח", table)
        self.assertNotIn("הגשת היתר", table)
        self.assertIn("הצגת כל הנושאים", html)


class SiteSummaryColumnTests(AppTestCase):
    def test_general_figures_sit_in_the_small_side_column(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        top = html[html.index('class="sitetop"'):]
        aside = top[top.index('<aside class="sitestats"'):top.index("</aside>")]
        self.assertIn("מחכה לטיפולך", aside)
        self.assertIn("נתונים כלליים", aside)
        self.assertIn('data-live="open"', aside)
        self.assertIn('data-live="closed"', aside)
        self.assertNotIn('class="panel prog"', html)


class LatestProtocolLinkTests(AppTestCase):
    def test_link_to_the_latest_protocol_under_waiting(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-11-02')")
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-11-16')").lastrowid
            A.db().commit()
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        at = html.index('class="lastprot"')
        self.assertLess(html.index('id="wait-h"'), at)
        self.assertIn(f'href="/meetings/{mid}/view"><span>פרוטוקול אחרון</span> <b>16.11.2026</b>', html[at:at + 300])

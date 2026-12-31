"""A task's reminder (22.12.2026): set or change its date, or have it come up again when a basket of other tasks,
found by a search ('היתר שינויים'), is closed. It can speak for one task or for its whole topic."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def day(n):
    return (dt.date.today() + dt.timedelta(days=n)).isoformat()


class TaskReminderTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר זר')")
            add = lambda text, topic, status="פתוחה", site=1, **kw: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, follow_up_date) VALUES (?,?,?,?,?,?,?)",
                (site, f"r{text[:12]}", topic, text, status, "2026-11-01", kw.get("follow"))).lastrowid
            self.access = add("לתאם יועץ נגישות ללובי", "נגישות")
            self.permit = add("להגיש היתר שינויים לעירייה", "רישוי")
            self.permit2 = add("מפת מדידה עבור היתר השינויים", "מודד")
            self.permit_done = add("אגרת היתר שינויים", "רישוי", "בוצע")
            self.other = add("ברזים במטבח", "אינסטלציה")
            self.foreign = add("היתר שינויים באתר אחר", "רישוי", site=2)
            d.commit()

    def set(self, tid=None, who="sup@test", **data):
        return self.login(who).post(f"/tasks/{tid or self.access}/reminder", data={"action": "save", **data})

    def close(self, *ids, status="בוצע"):
        with A.app.app_context():
            for i in ids:
                A.db().execute("UPDATE tasks SET status=? WHERE id=?", (status, i))
            A.db().commit()

    def due(self, site=1):
        with A.app.test_request_context():
            return {r["t"]["id"]: r for r in A.due_reminders(site)}

    def page_of(self, url, who="sup@test"):
        r = self.login(who).get(url)
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    # ---- by date ----
    def test_date_can_be_set_changed_and_removed(self):
        self.assertEqual(self.set(remind_on=day(5)).status_code, 302)
        self.assertNotIn(self.access, self.due())
        self.assertIn(A._ddmmyy(day(5)), self.page_of(f"/tasks/{self.access}"))
        self.set(remind_on=day(0))
        self.assertIn(self.access, self.due())
        self.login("sup@test").post(f"/tasks/{self.access}/reminder", data={"action": "clear"})
        self.assertNotIn(self.access, self.due())
        self.assertIsNone(self.db_one("SELECT follow_up_date FROM tasks WHERE id=?", (self.access,))[0])

    def test_date_does_not_touch_target_or_status(self):
        self.set(remind_on=day(5))
        t = self.db_one("SELECT status, target_date FROM tasks WHERE id=?", (self.access,))
        self.assertEqual((t["status"], t["target_date"]), ("פתוחה", None))

    def test_automatic_follow_up_date_can_be_moved(self):
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET follow_up_date=? WHERE id=?", (day(-1), self.other))
            A.db().commit()
        self.assertIn(self.other, self.due())
        self.set(self.other, remind_on=day(20))
        self.assertNotIn(self.other, self.due())

    def test_bad_or_empty_input_is_refused(self):
        self.assertEqual(self.set(remind_on="32.13.26").status_code, 400)
        self.set()  # neither a date nor a basket
        self.assertIsNone(self.db_one("SELECT 1 FROM task_reminders WHERE task_id=?", (self.access,)))

    # ---- by basket ----
    def test_search_builds_the_basket(self):
        h = self.login("sup@test").post(f"/tasks/{self.access}/reminder",
                                        data={"action": "search", "q": "היתר שינויים"}).get_data(as_text=True)
        self.assertIn(f'name="pick" value="{self.permit}" checked', h)
        self.assertIn(f'name="pick" value="{self.permit2}" checked', h)  # 'השינויים' is found too
        for tid in (self.permit_done, self.other, self.foreign, self.access):
            self.assertNotIn(f'name="pick" value="{tid}"', h)
        self.assertIn("משימה אחת כבר סגורה", h)
        self.assertIn('name="grow" value="1" checked', h)  # new related tasks join unless the person says no
        h = self.login("sup@test").post(f"/tasks/{self.access}/reminder", data={
            "action": "search", "q": "ברזים", "pick": [self.permit], "words": "היתר שינויים"}).get_data(as_text=True)
        self.assertNotIn('name="grow" value="1" checked', h)  # said no: a second search keeps that
        self.assertIn(f'name="pick" value="{self.permit}" checked', h)
        self.assertIn(f'name="pick" value="{self.other}" checked', h)

    def test_new_basket_does_not_carry_the_words_of_a_finished_one(self):
        self.set(pick=[self.permit], words="היתר שינויים", grow="1")
        self.close(self.permit, self.permit2)
        self.assertNotIn('name="words"', self.page_of(f"/tasks/{self.access}/reminder"))

    def test_comes_up_only_when_the_whole_basket_is_closed(self):
        self.set(pick=[self.permit, self.permit2], words="היתר שינויים")
        self.close(self.permit)
        self.assertNotIn(self.access, self.due())
        self.close(self.permit2)
        self.assertIn("היתר שינויים", self.due()[self.access]["why"])

    def test_one_other_task(self):
        self.set(pick=[self.other])
        self.assertNotIn(self.access, self.due())
        self.close(self.other)
        self.assertIn(self.access, self.due())

    def test_date_or_basket_whichever_first(self):
        self.set(pick=[self.other], remind_on=day(0))
        self.assertIn(self.access, self.due())

    def test_new_related_task_joins_the_basket_when_asked(self):
        for grow, expected in (("1", False), ("", True)):
            self.close(self.permit, self.permit2, status="פתוחה")
            self.set(pick=[self.permit, self.permit2], words="היתר שינויים", grow=grow)
            with A.app.app_context():
                new = A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                                     "VALUES (1,?,'רישוי','תיקון להיתר שינויים','פתוחה')", ("n" + grow,)).lastrowid
                A.db().commit()
            self.close(self.permit, self.permit2)
            self.assertEqual(self.access in self.due(), expected)
            self.close(new)
            self.assertIn(self.access, self.due())

    def test_foreign_or_own_task_cannot_join(self):
        for tid in (self.foreign, self.access):
            self.assertEqual(self.set(pick=[tid]).status_code, 400)

    def test_basket_follows_a_merged_task(self):
        self.set(pick=[self.permit])
        with A.app.test_request_context():
            A.merge_tasks(self.permit2, [self.permit], "בדיקה")
            A.db().commit()
        self.assertNotIn(self.access, self.due())
        self.close(self.permit2)
        self.assertIn(self.access, self.due())

    def test_reminder_moves_with_its_merged_task(self):
        self.set(pick=[self.permit])
        with A.app.test_request_context():
            A.merge_tasks(self.other, [self.access], "בדיקה")
            A.db().commit()
        self.close(self.permit)
        self.assertIn(self.other, self.due())

    def test_deleted_basket_task_counts_as_closed(self):
        self.set(pick=[self.permit])
        with A.app.test_request_context():
            A.delete_task_rows(self.permit)
            A.db().commit()
        self.assertIn(self.access, self.due())

    # ---- whom it speaks for ----
    def test_closed_task_is_quiet_but_its_topic_still_comes_up(self):
        self.set(pick=[self.permit])
        self.close(self.permit, self.access)
        self.assertNotIn(self.access, self.due())
        self.set(pick=[self.other], whole_topic="1")
        self.close(self.other)
        self.assertEqual(self.due()[self.access]["topic"], "נגישות")

    # ---- where it is seen ----
    def test_due_reminder_shows_on_today_dashboard_and_admin_home(self):
        self.set(pick=[self.permit], whole_topic="1")
        self.assertNotIn('id="g-reminders"><h2', self.page_of("/sites/1/today").replace("\n", ""))
        self.close(self.permit)
        for url, who in (("/sites/1/today", "sup@test"), ("/", "admin@test")):
            h = self.page_of(url, who)
            block = h[h.index('id="g-reminders"'):]
            self.assertIn("להעלות שוב את הנושא: נגישות", block[:block.index("</section>")])
        self.assertIn("להעלות שוב את הנושא: נגישות", self.page_of("/sites/1?full=1"))

    def test_done_button_on_today_only_for_managers_of_the_site(self):
        self.set(remind_on=day(0))
        self.assertIn(f'action="/tasks/{self.access}/reminder"', self.page_of("/sites/1/today"))

    def test_only_task_managers_change_it(self):
        with A.app.app_context():
            from werkzeug.security import generate_password_hash
            cid = A.db().execute("INSERT INTO contacts(email, first_name, password_hash) VALUES ('k@test','קבלן',?)",
                                 (generate_password_hash("pw"),)).lastrowid
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (cid,))
            A.db().commit()
        self.assertEqual(self.set(who="k@test", remind_on=day(1)).status_code, 403)
        self.assertEqual(self.login("k@test").get(f"/tasks/{self.access}/reminder").status_code, 403)
        self.assertNotIn("/reminder", self.page_of(f"/tasks/{self.access}", "k@test"))

    def test_saved_basket_is_shown_with_its_progress(self):
        self.set(pick=[self.permit, self.permit2], words="היתר שינויים")
        self.close(self.permit)
        h = self.page_of(f"/tasks/{self.access}")
        self.assertIn("נסגרו 1 מתוך 2", h)
        h = self.page_of(f"/tasks/{self.access}/reminder")
        self.assertIn(f'name="pick" value="{self.permit2}" checked', h)

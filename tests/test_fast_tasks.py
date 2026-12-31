"""The site page's quick task handling: three status buttons in each row, everything else in one popup,
the same popup for many picked tasks, and the target and assignee set without leaving the page."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

FETCH = {"X-Requested-With": "fetch", "Accept": "application/json"}


class FastTaskTests(AppTestCase):
    def _task(self, code, target="", assignee="", site=1):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_text, assignee_text) "
                      "VALUES (?, ?, 'כללי', ?, 'פתוחה', '2026-11-01', ?, ?)", (site, code, "משימה " + code, target, assignee))
            tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
            d.commit()
            return tid

    def _val(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchone()[0]

    def _cid(self, email):
        return self._val("SELECT id FROM contacts WHERE email=?", (email,))

    def test_row_has_three_buttons_and_a_popup(self):
        tid = self._task("F1")
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        row = html[html.index(f'data-task="{tid}"'):]
        row = row[:row.index("</tr>")]
        for name in ("פתוחה", "בוצע", "לידיעה"):
            self.assertIn(f'name="status" value="{name}"', row)
        self.assertNotIn('value="בטיפול"', row)  # other statuses are in the popup
        self.assertIn(f'data-more="{tid}"', row)
        self.assertIn('id="fast-dlg"', html)
        dlg = html[html.index('id="fast-dlg"'):html.index("</dialog>", html.index('id="fast-dlg"'))]
        self.assertIn("בטיפול", dlg)
        self.assertIn('id="fd-assign"', dlg)
        self.assertIn('id="fd-target"', dlg)
        self.assertIn('id="bulk-bar"', html)

    def test_viewer_without_the_task_sees_no_buttons(self):
        tid = self._task("F2")
        html = self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True)
        row = html[html.index(f'data-task="{tid}"'):]
        row = row[:row.index("</tr>")]
        self.assertNotIn('name="status"', row)
        self.assertNotIn('id="fd-assign"', html)
        self.assertNotIn('id="bulk-bar"', html)

    def test_done_button_closes_and_undo_reopens(self):
        tid = self._task("F3")
        sup = self.login("sup@test")
        d = sup.post(f"/tasks/{tid}/status", data={"status": "בוצע"}, headers=FETCH).get_json()
        self.assertTrue(d["hide"])
        self.assertEqual(self._val("SELECT status FROM tasks WHERE id=?", (tid,)), "בוצע")
        self.assertIsNotNone(self._val("SELECT closed_at FROM tasks WHERE id=?", (tid,)))
        d = sup.post(f"/tasks/{tid}/status", data={"status": "פתוחה"}, headers=FETCH).get_json()
        self.assertFalse(d["hide"])
        self.assertIsNone(self._val("SELECT closed_at FROM tasks WHERE id=?", (tid,)))

    def test_target_quick_choices(self):
        tid = self._task("F4")
        sup = self.login("sup@test")
        d = sup.post(f"/tasks/{tid}/target", data={"in_days": "7"}, headers=FETCH).get_json()
        week = (dt.date.today() + dt.timedelta(days=7))
        self.assertEqual(d["target"], week.strftime("%d.%m.%y"))
        self.assertFalse(d["hide"])
        self.assertEqual(self._val("SELECT target_date FROM tasks WHERE id=?", (tid,)), week.isoformat())
        d = sup.post(f"/tasks/{tid}/target", data={"target_day": "2027-03-05"}, headers=FETCH).get_json()
        self.assertEqual(d["target"], "05.03.27")
        d = sup.post(f"/tasks/{tid}/target", data={"target_text": "למעקב"}, headers=FETCH).get_json()
        self.assertEqual(d["target"], "למעקב")
        self.assertEqual(sup.post(f"/tasks/{tid}/target", data={}, headers=FETCH).status_code, 400)
        self.assertEqual(sup.post(f"/tasks/{tid}/target", data={"target_day": "x"}, headers=FETCH).status_code, 400)
        # a browser form without the script goes back to the site page
        self.assertEqual(sup.post(f"/tasks/{tid}/target", data={"in_days": "14"}).status_code, 302)

    def test_target_needs_a_task_manager(self):
        tid = self._task("F5")
        self.assertEqual(self.login("owner@test").post(f"/tasks/{tid}/target", data={"in_days": "7"}).status_code, 403)
        self.assertEqual(self._val("SELECT COALESCE(target_text,'') FROM tasks WHERE id=?", (tid,)), "")

    def test_assign_from_the_site_page_stays_in_the_list(self):
        tid = self._task("F6")
        cons = self._cid("cons@test")
        d = self.login("sup@test").post(f"/tasks/{tid}/assign", data={"contact_id": cons, "stay": "1"},
                                        headers=FETCH).get_json()
        self.assertFalse(d["hide"])
        self.assertEqual(d["who"], "cons@test")
        # the warnings page keeps its old behaviour: the handled row leaves the list
        tid2 = self._task("F7")
        d = self.login("sup@test").post(f"/tasks/{tid2}/assign", data={"contact_id": cons}, headers=FETCH).get_json()
        self.assertTrue(d["hide"])

    def test_assign_refuses_a_person_of_another_site(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('ורשה')")
            cur = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('w@test','w','')")
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'יועצים')", (cur.lastrowid,))
            d.commit()
            other = cur.lastrowid
        tid = self._task("F8")
        r = self.login("sup@test").post(f"/tasks/{tid}/assign", data={"contact_id": other, "stay": "1"}, headers=FETCH)
        self.assertEqual(r.status_code, 400)
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        dlg = html[html.index('id="fd-assign"'):html.index("</form>", html.index('id="fd-assign"'))]
        self.assertNotIn(f'value="{other}"', dlg)

    def test_filters_without_assignee_and_without_target(self):
        a = self._task("F9", target="", assignee="")
        b = self._task("F10", target="שבוע", assignee="קבלן")
        sup = self.login("sup@test")
        html = sup.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("בלי אחראי", html)
        self.assertIn("בלי יעד", html)
        noone = sup.get("/sites/1?f=noone").get_data(as_text=True)
        self.assertIn(f'data-task="{a}"', noone)
        self.assertNotIn(f'data-task="{b}"', noone)
        notarget = sup.get("/sites/1?f=notarget").get_data(as_text=True)
        self.assertIn(f'data-task="{a}"', notarget)
        self.assertNotIn(f'data-task="{b}"', notarget)

    def test_assignee_sees_a_comment_box_not_status_buttons(self):
        tid = self._task("F11")
        cons = self._cid("cons@test")
        with A.app.app_context():
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,'',1)",
                           (tid, cons))
            A.db().commit()
        c = self.login("cons@test")
        html = c.get("/sites/1?f=all").get_data(as_text=True)
        row = html[html.index(f'data-task="{tid}"'):]
        row = row[:row.index("</tr>")]
        self.assertNotIn('name="status" value="בוצע"', row)
        self.assertIn(f'action="/tasks/{tid}/comments"', row)
        self.assertEqual(c.post(f"/tasks/{tid}/status", data={"status": "בוצע"}, headers=FETCH).status_code, 403)
        d = c.post(f"/tasks/{tid}/comments", data={"text": "סיימתי"}, headers=FETCH).get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (tid,)), "פתוחה")

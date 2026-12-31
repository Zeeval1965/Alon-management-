"""Who may change tasks: any site role whose permission rule allows editing the tasks section,
and only the supervisor (or administrator) may release a sub-task from its head."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class TaskRoleTests(AppTestCase):
    def _task(self, parent=None, code="RT1"):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, parent_task_id) "
                      "VALUES (1, ?, 'מיזוג', 'טקסט', 'פתוחה', '2026-11-01', ?)", (code, parent))
            tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
            d.commit()
            return tid

    def _grant_tasks_write(self, role):
        with A.app.app_context():
            rules = {role: {"read": ["tasks"], "write": ["tasks"]}}
            A.db().execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES ('perm:1', ?)",
                           (json.dumps(rules, ensure_ascii=False),))
            A.db().commit()

    def test_role_without_tasks_write_cannot_edit(self):
        tid = self._task()
        c = self.login("owner@test")
        self.assertEqual(c.get(f"/tasks/{tid}/edit").status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/cancel", data={"next": "/sites/1"}).status_code, 403)

    def test_a_site_rule_granting_tasks_write_is_ignored_for_now(self):
        tid = self._task()
        self._grant_tasks_write("בעלי דירות")
        c = self.login("owner@test")
        self.assertEqual(c.get(f"/tasks/{tid}/edit").status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/cancel", data={"next": "/sites/1"}).status_code, 403)
        with A.app.app_context():
            self.assertNotEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0], "בוטלה")
        self.assertEqual(self.login("sup@test").post(f"/tasks/{tid}/cancel", data={"next": "/sites/1"}).status_code, 302)

    def test_only_supervisor_can_release_a_sub_task(self):
        head = self._task()
        sub = self._task(parent=head, code="RT2")
        self._grant_tasks_write("בעלי דירות")
        owner = self.login("owner@test")
        self.assertEqual(owner.post(f"/tasks/{sub}/release", data={"next": "/sites/1"}).status_code, 403)
        sup = self.login("sup@test")
        self.assertEqual(sup.post(f"/tasks/{sub}/release", data={"next": "/sites/1"}).status_code, 302)
        with A.app.app_context():
            row = A.db().execute("SELECT parent_task_id, parent_manual FROM tasks WHERE id=?", (sub,)).fetchone()
        self.assertIsNone(row[0])
        self.assertEqual(row[1], 1)

    def test_release_from_the_site_page_stays_in_place(self):
        head = self._task()
        sub = self._task(parent=head, code="RT3")
        sup = self.login("sup@test")
        html = sup.get("/sites/1?full=1").get_data(as_text=True)
        form = html[html.index(f'action="/tasks/{sub}/release"'):][:120]
        self.assertIn("data-ajax", form)
        r = sup.post(f"/tasks/{sub}/release", data={"next": "/sites/1"},
                     headers={"X-Requested-With": "fetch", "Accept": "application/json"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["released"])
        with A.app.app_context():
            self.assertIsNone(A.db().execute("SELECT parent_task_id FROM tasks WHERE id=?", (sub,)).fetchone()[0])

    def test_roles_without_edit_permission_are_refused_on_every_change(self):
        tid = self._task()
        c = self.login("owner@test")
        self.assertEqual(c.post(f"/tasks/{tid}/print-flag", data={"next": "/sites/1"}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/assign", data={"contact_id": "3"}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/triage", data={"action": "info"}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/closure/approve", data={}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/docs", data={"name": "x"}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/assignees/3/confirm", data={}).status_code, 403)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT print_flag FROM tasks WHERE id=?", (tid,)).fetchone()[0] or 0, 0)

    def test_task_desk_lists_open_tasks_and_shows_actions_only_to_editors(self):
        tid = self._task(code="DK1")
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                           "VALUES (1, 'DK2', 'נושא סגור', 'סגורה', 'בוצע', '2026-11-01')")
            A.db().commit()
        owner_html = self.login("owner@test").get("/sites/1/task-desk").get_data(as_text=True)
        self.assertIn("טקסט", owner_html)
        self.assertNotIn(f"/tasks/{tid}/status", owner_html)
        self.assertNotIn("סגורה", owner_html)  # completed tasks are not on the desk
        sup_html = self.login("sup@test").get("/sites/1/task-desk").get_data(as_text=True)
        self.assertIn(f"/tasks/{tid}/status", sup_html)
        self.assertIn(f"/tasks/{tid}/cancel", sup_html)

    def test_status_of_the_rule_no_target_date_needed(self):
        self.assertEqual(A.NEEDS_TARGET_STATUSES, ())

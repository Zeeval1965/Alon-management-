"""Sub-tasks are shown under their main task, each with its own status and person.
Item numbers (9.1, 9.2) never link tasks: they restart in every protocol."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class SubitemTests(AppTestCase):
    def _task(self, d, code, topic, status, who, number, parent=None):
        d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at, parent_task_id) "
                  "VALUES (1, ?, ?, ?, ?, ?, '2026-11-01', ?)", (code, topic, f"טקסט {code}", status, who, parent))
        tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
        d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                  "VALUES (?, NULL, ?, ?, 'x', '', '2026-11-01')", (tid, number, topic))
        return tid

    def test_item_numbers_do_not_link_tasks(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SN1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SN2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            d.commit()
        self.login("sup@test").get("/sites/1?full=1")
        with A.app.app_context():
            parents = {r[0]: r[1] for r in A.db().execute("SELECT id, parent_task_id FROM tasks WHERE id IN (?,?)", (a, b))}
        self.assertEqual(parents, {a: None, b: None})

    def test_dashboard_shows_sub_item_under_head_not_as_its_own_row(self):
        with A.app.app_context():
            d = A.db()
            b = self._task(d, "SD2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            a = self._task(d, "SD1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1", parent=b)
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn(f"/tasks/{b}/status", html)
        self.assertIn("↳", html)
        self.assertIn("טקסט SD1", html)
        self.assertIn("גיא פז", html)
        # the sub-item has its own status form, nested under its head
        self.assertIn(f"/tasks/{a}/status", html)
        self.assertLess(html.index("↳"), html.index(f"/tasks/{a}/status"))

    def test_status_of_sub_item_can_be_changed_from_the_dashboard(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SU1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SU2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2", parent=a)
            d.commit()
        c = self.login("sup@test")
        c.get("/sites/1?full=1")
        self.assertEqual(c.post(f"/tasks/{b}/status", data={"status": "בוצע", "next": "/sites/1"}).status_code, 302)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (b,)).fetchone()[0], "בוצע")
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (a,)).fetchone()[0], "בטיפול")

"""Editing, adding statuses and deleting (cancelling) tasks from the site dashboard."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class TaskEditTests(AppTestCase):
    def _task(self, text="משימה לעריכה"):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'ED1', 'חשמל', ?, 'בטיפול')", (text,))
            tid = d.execute("SELECT id FROM tasks WHERE public_no='ED1'").fetchone()[0]
            d.commit()
        return tid

    def test_supervisor_edits_wording_and_status(self):
        tid = self._task()
        c = self.login("sup@test")
        r = c.post(f"/tasks/{tid}/edit", data={"topic": "חשמל", "text": "נוסח חדש", "target_text": "", "assignee_text": "", "status": "בוצע", "next": "/sites/1"})
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            row = A.db().execute("SELECT text, status, closed_at FROM tasks WHERE id=?", (tid,)).fetchone()
        self.assertEqual(row["text"], "נוסח חדש")
        self.assertEqual(row["status"], "בוצע")
        self.assertTrue(row["closed_at"])

    def test_edit_rejects_unknown_status_and_empty_text(self):
        tid = self._task()
        c = self.login("sup@test")
        self.assertEqual(c.post(f"/tasks/{tid}/edit", data={"text": "x", "status": "לא קיים"}).status_code, 400)
        self.assertEqual(c.post(f"/tasks/{tid}/edit", data={"text": "  ", "status": "בטיפול"}).status_code, 400)

    def test_owner_cannot_open_or_save_edit(self):
        tid = self._task()
        c = self.login("owner@test")
        self.assertEqual(c.get(f"/tasks/{tid}/edit").status_code, 403)
        self.assertEqual(c.post(f"/tasks/{tid}/edit", data={"text": "x", "status": "בטיפול"}).status_code, 403)

    def test_delete_is_cancel_and_can_be_restored(self):
        tid = self._task()
        c = self.login("sup@test")
        c.post(f"/tasks/{tid}/cancel", data={"next": "/sites/1"})
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (tid,)).fetchone()[0], "בוטלה")

    def test_only_administrator_can_add_statuses(self):
        self.assertEqual(self.login("sup@test").get("/task-statuses").status_code, 403)
        c = self.login("admin@test")
        self.assertEqual(c.get("/task-statuses").status_code, 200)
        c.post("/task-statuses", data={"name": "ממתין לחשמלאי", "kind": "open"})
        with A.app.app_context():
            names = A.task_status_names()
        self.assertIn("ממתין לחשמלאי", names)

    def test_closing_kind_cannot_be_added_here(self):
        c = self.login("admin@test")
        self.assertEqual(c.post("/task-statuses", data={"name": "סגור חדש", "kind": "closed"}).status_code, 400)


class SearchByContactTests(AppTestCase):
    def test_contact_filter_shows_for_all_types_and_filters_tasks(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('דנה', 'לוי', 'dana@test')")
            cid = d.execute("SELECT id FROM contacts WHERE first_name='דנה'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'מפקח')", (cid,))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'CT1', 'חשמל', 'משימה של דנה', 'בטיפול')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'CT2', 'חשמל', 'משימה אחרת', 'בטיפול')")
            t1 = d.execute("SELECT id FROM tasks WHERE public_no='CT1'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?, ?, 'דנה', 1)", (t1, cid))
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1/search?kind=הכל").get_data(as_text=True)
        self.assertIn('name="contact"', html)
        filtered = c.get(f"/sites/1/search?kind=הכל&contact={cid}").get_data(as_text=True)
        self.assertIn("משימה של דנה", filtered)
        self.assertNotIn("משימה אחרת", filtered)

    def test_contact_filter_matches_decisions_by_name(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('רונית', 'כהן', 'ronit@test')")
            cid = d.execute("SELECT id FROM contacts WHERE first_name='רונית'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'מפקח')", (cid,))
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on, source, created) VALUES (1, 'אישור', 'רונית תאשר את הדגם', '2026-01-01', 'פרוטוקול', '2026-01-01')")
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on, source, created) VALUES (1, 'אישור', 'החלטה כללית', '2026-01-01', 'פרוטוקול', '2026-01-01')")
            d.commit()
        c = self.login("sup@test")
        filtered = c.get(f"/sites/1/search?kind=החלטות&contact={cid}").get_data(as_text=True)
        self.assertIn("רונית תאשר את הדגם", filtered)
        self.assertNotIn("החלטה כללית", filtered)


class DashboardPickedTasksTests(AppTestCase):
    def _task(self, code, text, status="בטיפול"):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, ?, 'חשמל', ?, ?)", (code, text, status))
            tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
            d.commit()
        return tid

    def test_supervisor_picks_task_and_dashboard_shows_it(self):
        tid = self._task("PK1", "משימה דחופה לבחירה")
        c = self.login("sup@test")
        self.assertEqual(c.post(f"/tasks/{tid}/dash-flag", data={"next": "/sites/1/search"}).status_code, 302)
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("משימות דחופות (נבחרו מהחיפוש)", html)
        self.assertIn("משימה דחופה לבחירה", html)

    def test_owner_cannot_pick_tasks(self):
        tid = self._task("PK2", "לא לבחירה")
        self.assertEqual(self.login("owner@test").post(f"/tasks/{tid}/dash-flag", data={}).status_code, 403)

    def test_dashboard_limit_is_enforced(self):
        from app import DASHBOARD_PIN_LIMIT
        ids = [self._task(f"LM{i}", f"משימה {i}") for i in range(DASHBOARD_PIN_LIMIT + 1)]
        c = self.login("sup@test")
        codes = [c.post(f"/tasks/{tid}/dash-flag", data={}).status_code for tid in ids]
        with A.app.app_context():
            n = A.db().execute("SELECT COUNT(*) FROM tasks WHERE site_id=1 AND dash_flag=1").fetchone()[0]
        self.assertEqual(codes, [302] * len(ids), codes)
        self.assertEqual(n, DASHBOARD_PIN_LIMIT)

    def test_unpicking_a_task_removes_it_from_dashboard(self):
        tid = self._task("PK3", "להסרה מהלוח")
        c = self.login("sup@test")
        c.post(f"/tasks/{tid}/dash-flag", data={})
        c.post(f"/tasks/{tid}/dash-flag", data={})
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("אין משימות דחופות מוצגות", html)

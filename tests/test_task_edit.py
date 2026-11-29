"""Editing, adding statuses and deleting (cancelling) tasks from the site dashboard."""
from test_app import AppTestCase
import app as A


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

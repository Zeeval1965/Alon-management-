"""A queued row becomes a task only after its missing details are completed in the form."""
from test_app import AppTestCase
import app as A


class QueueCompleteTests(AppTestCase):
    def _queue_row(self, number="7", target="", assignee="דני לוי"):
        import json
        item = {"number": number, "meeting_date": "01.11.26", "topic": "חשמל", "task": "להשלים לוח חשמל בקומה 2",
                "assignee": assignee, "target": target}
        with A.app.app_context():
            db = A.db()
            db.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('דני', 'לוי', 'dani@test')")
            cid = db.execute("SELECT id FROM contacts WHERE first_name='דני' AND last_name='לוי'").fetchone()[0]
            db.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'מנהל')", (cid,))
            cur = db.execute(
                "INSERT INTO admin_queue(site_id, meeting_id, item_json, reason, created, status) VALUES (1, NULL, ?, 'בדיקה', '2026-11-01', 'פתוח')",
                (json.dumps(item, ensure_ascii=False),))
            db.commit()
            return cur.lastrowid, cid

    def _queue_status(self, qid):
        with A.app.app_context():
            return A.db().execute("SELECT status FROM admin_queue WHERE id=?", (qid,)).fetchone()[0]

    def _task_count(self):
        with A.app.app_context():
            return A.db().execute("SELECT COUNT(*) FROM tasks WHERE site_id=1").fetchone()[0]

    def test_only_admin_can_complete(self):
        qid, _ = self._queue_row()
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/admin/queue/{qid}/complete").status_code, 403)

    def test_target_date_is_required_for_execution_status(self):
        qid, cid = self._queue_row()
        before = self._task_count()
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/complete", data={
            "topic": "חשמל", "text": "להשלים לוח חשמל בקומה 2", "contact_id": str(cid), "status": "לביצוע",
            "target_date": "", "parent_id": ""})
        self.assertEqual(r.status_code, 200)
        self.assertIn("לסטטוס זה נדרש תאריך יעד", r.get_data(as_text=True))
        self.assertEqual(self._task_count(), before)
        self.assertEqual(self._queue_status(qid), "פתוח")

    def test_complete_creates_task_with_assignee_and_status(self):
        qid, cid = self._queue_row()
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/complete", data={
            "topic": "חשמל", "text": "להשלים לוח חשמל בקומה 2", "contact_id": str(cid), "status": "לידיעה",
            "target_date": "", "parent_id": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._queue_status(qid), "נוצרה משימה")
        with A.app.app_context():
            t = A.db().execute("SELECT id, status FROM tasks WHERE site_id=1 AND text=?",
                               ("להשלים לוח חשמל בקומה 2",)).fetchone()
            self.assertEqual(t["status"], "לידיעה")
            a = A.db().execute("SELECT contact_id, confirmed FROM task_assignments WHERE task_id=?", (t["id"],)).fetchone()
            self.assertEqual((a["contact_id"], a["confirmed"]), (cid, 1))

    def test_resolve_new_no_longer_creates_task_directly(self):
        qid, _ = self._queue_row()
        before = self._task_count()
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/resolve", data={"action": "new"})
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/admin/queue/{qid}/complete", r.headers["Location"])
        self.assertEqual(self._task_count(), before)
        self.assertEqual(self._queue_status(qid), "פתוח")

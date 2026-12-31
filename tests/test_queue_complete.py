"""A queued row becomes a task only after its missing details are completed in the form."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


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

    def test_no_status_requires_a_target_date(self):
        # Decided 3 Dec 2026: a status never requires a target date; the one-month follow-up applies instead.
        qid, cid = self._queue_row()
        before = self._task_count()
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/complete", data={
            "topic": "חשמל", "text": "להשלים לוח חשמל בקומה 2", "contact_id": str(cid), "status": "פתוחה",
            "target_date": "", "parent_id": ""})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._task_count(), before + 1)
        self.assertEqual(self._queue_status(qid), "נוצרה משימה")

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
            import datetime as dt
            expected = (dt.date.today() + dt.timedelta(days=30)).isoformat()
            self.assertEqual(A.db().execute("SELECT follow_up_date FROM tasks WHERE id=?",
                                            (t["id"],)).fetchone()[0], expected)
            a = A.db().execute("SELECT contact_id, confirmed FROM task_assignments WHERE task_id=?", (t["id"],)).fetchone()
            self.assertEqual((a["contact_id"], a["confirmed"]), (cid, 1))

    def test_follow_up_task_appears_on_dashboard_when_due(self):
        import datetime as dt
        with A.app.app_context():
            A.db().execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, follow_up_date) "
                "VALUES (1, 'מעקב-בדיקה', 'חשמל', 'לבדוק חיבור חשמל לתנור', 'פתוחה', '2026-11-01', ?)",
                ((dt.date.today() - dt.timedelta(days=1)).isoformat(),))
            A.db().commit()
        c = self.login("admin@test")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("תזכורות שהגיע זמנן", html)
        self.assertIn("לבדוק חיבור חשמל לתנור", html)

    def test_status_choice_lists_every_existing_status(self):
        # 2026-12-20: chosen right on the page (the popup could not be confirmed on a phone)
        qid, _ = self._queue_row()
        c = self.login("admin@test")
        html = c.get(f"/admin/queue/{qid}/complete").get_data(as_text=True)
        self.assertIn('class="qstat"', html)
        self.assertNotIn('id="status-dlg"', html)
        with A.app.app_context():
            names = [r[0] for r in A.db().execute("SELECT name FROM task_status_options").fetchall()]
        self.assertTrue(names)
        for name in names:
            self.assertIn(f'value="{name}"', html)

    def test_resolve_new_no_longer_creates_task_directly(self):
        qid, _ = self._queue_row()
        before = self._task_count()
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/resolve", data={"action": "new"})
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/admin/queue/{qid}/complete", r.headers["Location"])
        self.assertEqual(self._task_count(), before)
        self.assertEqual(self._queue_status(qid), "פתוח")


class QueueTaskKeepsItsProtocolTests(QueueCompleteTests):
    def test_completed_row_is_recorded_in_its_protocol(self):
        qid, cid = self._queue_row()
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, staged_rows, status, meeting_date) "
                            "VALUES (1,'ביצוע','[]','published','2026-11-01')").lastrowid
            d.execute("UPDATE admin_queue SET meeting_id=? WHERE id=?", (mid, qid))
            d.commit()
        self.login("admin@test").post(f"/admin/queue/{qid}/complete", data={
            "topic": "חשמל", "text": "להשלים לוח חשמל בקומה 2", "contact_id": str(cid), "status": "פתוחה",
            "target_date": "", "parent_id": ""})
        with A.app.app_context():
            row = A.db().execute("SELECT o.meeting_id FROM task_occurrences o JOIN tasks t ON t.id = o.task_id "
                                 "WHERE t.text='להשלים לוח חשמל בקומה 2'").fetchone()
        self.assertEqual(row[0], mid)

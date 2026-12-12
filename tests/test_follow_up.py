"""'מעקב' (TASK_MERGE_RULES §3): an open task with no target becomes a follow-up when published, and a
follow-up task is closed only by the admin or by whoever approved the protocol that last updated it."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def row(task, target=""):
    return {"number": "1", "topic": "שלד", "task": task, "assignee": "קבלן", "target": target, "meeting_date": "08.12.26"}


class FollowUpTests(AppTestCase):
    def _publish(self, rows, approver=None):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) "
                                 "VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')", (json.dumps(rows, ensure_ascii=False),)).lastrowid
            A.db().commit()
            A.publish_meeting(mid)
            if approver:
                A.db().execute("UPDATE meetings SET approved_by=? WHERE id=?", (approver, mid))
                A.db().commit()
        return mid

    def _task(self, start):
        return self.db_one("SELECT * FROM tasks WHERE text LIKE ?", (start + "%",))

    def test_open_task_without_target_becomes_follow_up(self):
        self._publish([row("בדיקת איטום מרפסות בכל הקומות"), row("הזמנת חלונות לכל הדירות בבניין", target="15.12.26")])
        self.assertEqual(self._task("בדיקת איטום")["status"], "מעקב")
        self.assertEqual(self._task("הזמנת חלונות")["status"], "פתוחה")

    def test_supervisor_who_did_not_approve_only_requests_closing(self):
        self._publish([row("בדיקת איטום מרפסות בכל הקומות")], approver="מישהו אחר")
        t = self._task("בדיקת איטום")
        r = self.login("sup@test").post(f"/tasks/{t['id']}/status", data={"status": "בוצע"})
        self.assertIn(r.status_code, (200, 302))
        self.assertEqual(self._task("בדיקת איטום")["status"], "מעקב")
        self.assertIsNotNone(self.db_val("SELECT 1 FROM task_closure_pending WHERE task_id=?", (t["id"],)))

    def test_admin_closes_follow_up(self):
        self._publish([row("בדיקת איטום מרפסות בכל הקומות")], approver="מישהו אחר")
        t = self._task("בדיקת איטום")
        self.login("admin@test").post(f"/tasks/{t['id']}/status", data={"status": "בוצע"})
        self.assertEqual(self._task("בדיקת איטום")["status"], "בוצע")

    def test_protocol_approver_closes_follow_up(self):
        with A.app.app_context():
            sup = A.db().execute("SELECT * FROM contacts WHERE email='sup@test'").fetchone()
            name = f"{sup['first_name'] or ''} {sup['last_name'] or ''}".strip() or sup["email"]
        self._publish([row("בדיקת איטום מרפסות בכל הקומות")], approver=name)
        t = self._task("בדיקת איטום")
        self.login("sup@test").post(f"/tasks/{t['id']}/status", data={"status": "בוצע"})
        self.assertEqual(self._task("בדיקת איטום")["status"], "בוצע")

    def test_other_statuses_close_as_before(self):
        self._publish([row("הזמנת חלונות לכל הדירות בבניין", target="15.12.26")], approver="מישהו אחר")
        t = self._task("הזמנת חלונות")
        self.login("sup@test").post(f"/tasks/{t['id']}/status", data={"status": "בוצע"})
        self.assertEqual(self._task("הזמנת חלונות")["status"], "בוצע")

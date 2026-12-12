"""The audit log: deleting, merging, releasing, publishing and deciding are recorded with who and when,
kept a year, and shown per site to its task managers."""
import datetime as dt
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class AuditLogTests(AppTestCase):
    def _draft(self, site_id=1):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (?, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                                 (site_id, json.dumps([{"number": "1", "topic": "שלד", "task": "בדיקת איטום מרפסות בכל הקומות",
                                                        "assignee": "קבלן", "target": "15.12.26", "meeting_date": "08.12.26"}], ensure_ascii=False))).lastrowid
            A.db().commit()
        return mid

    def test_publish_is_logged_with_who(self):
        mid = self._draft()
        with A.app.test_request_context():
            A.publish_meeting(mid)
        row = self.db_one("SELECT * FROM audit_log WHERE action='פרסום פרוטוקול'")
        self.assertEqual(row["site_id"], 1)
        self.assertIn("1 משימות", row["detail"])

    def test_deleting_drafts_is_logged(self):
        mid = self._draft()
        self.login("sup@test").post("/sites/1/drafts/delete", data={"ids": [str(mid)]})
        row = self.db_one("SELECT * FROM audit_log WHERE action='מחיקת טיוטות'")
        self.assertIsNotNone(row)
        self.assertIn(str(mid), row["detail"])
        self.assertNotEqual(row["actor"], "המערכת")

    def test_refused_actions_are_not_logged(self):
        mid = self._draft()
        self.login("owner@test").post("/sites/1/drafts/delete", data={"ids": [str(mid)]})
        self.assertIsNone(self.db_val("SELECT 1 FROM audit_log"))

    def test_lines_older_than_a_year_are_dropped(self):
        with A.app.app_context():
            old = (dt.datetime.now() - dt.timedelta(days=400)).isoformat(timespec="minutes")
            A.db().execute("INSERT INTO audit_log(at, site_id, actor, action) VALUES (?, 1, 'x', 'ישן')", (old,))
            A.audit(1, "חדש")
            A.db().commit()
        self.assertEqual([r[0] for r in self.db_all_actions()], ["חדש"])

    def db_all_actions(self):
        with A.app.app_context():
            return A.db().execute("SELECT action FROM audit_log").fetchall()

    def test_page_for_managers_only_and_per_site(self):
        with A.app.app_context():
            A.audit(1, "מחיקת פרוטוקול", "אתר אחד")
            A.audit(2, "מחיקת פרוטוקול", "אתר שני")
            A.db().commit()
        html = self.login("sup@test").get("/sites/1/audit-log").get_data(as_text=True)
        self.assertIn("אתר אחד", html)
        self.assertNotIn("אתר שני", html)
        self.assertEqual(self.login("owner@test").get("/sites/1/audit-log").status_code, 403)

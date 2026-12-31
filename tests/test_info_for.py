"""On the warnings page a task can be marked for someone's information: the contractor, the architect, or a
name typed in. The choice is kept on the task and shown on the site page."""
from test_app import AppTestCase
import app as A


class InfoForTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                                 "VALUES (1,'C1','חשמל','משימה לבדיקה','פתוחה')").lastrowid
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,1,'2026-11-01')", (self.tid,))
            d.commit()

    def test_warnings_page_offers_the_choices(self):
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn("לידיעת הקבלן", html)
        self.assertIn("לידיעת האדריכל", html)
        self.assertIn("לידיעת… (הוסף)", html)

    def test_marked_for_the_contractor(self):
        c = self.login("sup@test")
        r = c.post(f"/tasks/{self.tid}/triage", data={"action": "info", "info_for": "הקבלן"},
                   headers={"X-Requested-With": "fetch"})
        d = r.get_json()
        self.assertTrue(d["hide"])
        self.assertEqual(d["message"], "המשימה סומנה לידיעת הקבלן.")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.tid,)), "לידיעה")
        self.assertEqual(self.db_val("SELECT info_for FROM tasks WHERE id=?", (self.tid,)), "הקבלן")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)
        self.assertIn("לידיעת הקבלן", c.get("/sites/1?full=1").get_data(as_text=True))

    def test_a_typed_name_is_offered_next_time(self):
        c = self.login("sup@test")
        c.post(f"/tasks/{self.tid}/triage", data={"action": "info", "info_for": "  היזם "})
        self.assertEqual(self.db_val("SELECT info_for FROM tasks WHERE id=?", (self.tid,)), "היזם")
        with A.app.app_context():
            t2 = A.db().execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1,'C2','אחרת','פתוחה')").lastrowid
            A.db().execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,1,'2026-11-01')", (t2,))
            A.db().commit()
        self.assertIn('value="היזם">לידיעת היזם', c.get("/sites/1/warnings").get_data(as_text=True))

    def test_plain_info_still_works(self):
        self.login("sup@test").post(f"/tasks/{self.tid}/triage", data={"action": "info"})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.tid,)), "לידיעה")
        self.assertIsNone(self.db_val("SELECT info_for FROM tasks WHERE id=?", (self.tid,)))

    def test_bulk_marks_for_the_architect(self):
        self.login("sup@test").post("/sites/1/closure-bulk", data={"action": "info", "info_for": "האדריכל", "task_id": str(self.tid)})
        self.assertEqual(self.db_val("SELECT info_for FROM tasks WHERE id=?", (self.tid,)), "האדריכל")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.tid,)), "לידיעה")

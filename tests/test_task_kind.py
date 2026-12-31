"""Execution or design (PR 7): each task's kind comes from the first protocol it appeared in, can be set by hand,
and a per-site switch on the site page shows only that kind; the choice is kept for the site."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TaskKindTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            ex = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'שבועית','2026-11-01','published')").lastrowid
            pl = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'תכנון להיתר','2026-10-01','published')").lastrowid
            for no, text, mid in [("e1", "יציקת תקרה קומה 2", ex), ("p1", "תיאום פתחי מיזוג", pl), ("n1", "בלי פרוטוקול", None)]:
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, last_meeting_id) VALUES (1,?,'כללי',?,'פתוחה',?)",
                                (no, text, mid)).lastrowid
                if mid:
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, mid))
            d.commit()
        self.c = self.login("sup@test")

    def kinds(self):
        with A.app.app_context():
            k = A.task_work_kinds(1)
            return {no: k[tid] for tid, no in A.db().execute("SELECT id, public_no FROM tasks").fetchall()}

    def rows(self, h):
        i = h.index('<table class="cards ot">')
        return h[i:h.index("</table>", i)]

    def test_kind_by_first_protocol(self):
        self.assertEqual(self.kinds(), {"e1": "ביצוע", "p1": "תכנון", "n1": "ביצוע"})

    def test_switch_filters_and_is_kept(self):
        h = self.c.get("/sites/1?k=תכנון").get_data(as_text=True)
        self.assertIn('aria-label="ביצוע או תכנון"', h)
        self.assertIn("תיאום פתחי מיזוג", self.rows(h))
        self.assertNotIn("יציקת תקרה", self.rows(h))
        again = self.c.get("/sites/1?full=1").get_data(as_text=True)  # kept for the site
        self.assertNotIn("יציקת תקרה", self.rows(again))
        back = self.c.get("/sites/1?k=all").get_data(as_text=True)
        self.assertIn("יציקת תקרה", self.rows(back))

    def test_set_by_hand(self):
        tid = self.db_val("SELECT id FROM tasks WHERE public_no='e1'")
        self.c.post(f"/tasks/{tid}/kind", data={"work_kind": "תכנון"})
        self.assertEqual(self.kinds()["e1"], "תכנון")
        self.c.post(f"/tasks/{tid}/kind", data={"work_kind": ""})
        self.assertEqual(self.kinds()["e1"], "ביצוע")
        self.assertEqual(self.c.post(f"/tasks/{tid}/kind", data={"work_kind": "אחר"}).status_code, 400)

    def test_worker_cannot_set(self):
        tid = self.db_val("SELECT id FROM tasks WHERE public_no='e1'")
        self.assertIn(self.login("owner@test").post(f"/tasks/{tid}/kind", data={"work_kind": "תכנון"}).status_code, (302, 403))
        self.assertEqual(self.kinds()["e1"], "ביצוע")

    def test_no_switch_without_design_tasks(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM tasks WHERE public_no='p1'")
            A.db().commit()
        self.assertNotIn('aria-label="ביצוע או תכנון"', self.c.get("/sites/1?full=1").get_data(as_text=True))

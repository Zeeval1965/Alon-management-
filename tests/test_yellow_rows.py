"""Yellow rows: a row that is still yellow when the protocol is published is removed and logged;
a corrected or released row loses its yellow mark; the tracking page can release or delete a row."""
import json
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


CLEAN = {"number": "3", "meeting_date": "02.11.26", "topic": "חשמל", "task": "להשלים לוח חשמל בקומה שנייה",
         "assignee": "", "target": "", "flags": []}
YELLOW = {"number": "9", "meeting_date": "02.11.26", "topic": "", "task": "לבדוק מערכת מיזוג באולם",
          "assignee": "", "target": "", "flags": ["נושא חסר"]}


class YellowRowTests(AppTestCase):
    def _draft(self, rows):
        with A.app.app_context():
            cur = A.db().execute(
                "INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows, source_name) "
                "VALUES (1, 'ביצוע', '2026-11-02', 'draft', ?, 'test.pdf')",
                (json.dumps(rows, ensure_ascii=False),))
            A.db().commit()
            return cur.lastrowid

    def _staged(self, mid):
        with A.app.app_context():
            return json.loads(A.db().execute("SELECT staged_rows FROM meetings WHERE id=?", (mid,)).fetchone()[0])

    def _form(self, rows, **extra):
        data = {}
        for i, r in enumerate(rows):
            data.update({f"number_{i}": r["number"], f"topic_{i}": r["topic"], f"task_{i}": r["task"],
                         f"assignee_{i}": r["assignee"], f"target_{i}": r["target"]})
        data.update(extra)
        return data

    def test_yellow_row_still_yellow_at_publish_is_removed_and_logged(self):
        mid = self._draft([dict(CLEAN), dict(YELLOW)])
        c = self.login("admin@test")
        r = c.post(f"/meetings/{mid}/review", data=self._form([CLEAN, YELLOW], action="publish"))
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            logged = A.db().execute(
                "SELECT status, reason FROM admin_queue WHERE meeting_id=? AND status='נמחק בפרסום'", (mid,)).fetchall()
            self.assertEqual(len(logged), 1)
            self.assertIn("נושא חסר", logged[0]["reason"])
            self.assertIsNone(A.db().execute("SELECT id FROM tasks WHERE text=?",
                                             ("לבדוק מערכת מיזוג באולם",)).fetchone())

    def test_correcting_a_row_clears_its_yellow_mark(self):
        mid = self._draft([dict(YELLOW)])
        c = self.login("admin@test")
        fixed = dict(YELLOW, topic="מיזוג")
        c.post(f"/meetings/{mid}/review", data=self._form([fixed], action="save"))
        self.assertEqual(self._staged(mid)[0]["flags"], [])

    def test_release_checkbox_clears_yellow_without_editing(self):
        mid = self._draft([dict(YELLOW)])
        c = self.login("admin@test")
        c.post(f"/meetings/{mid}/review", data=self._form([YELLOW], action="save", release_0="on"))
        self.assertEqual(self._staged(mid)[0]["flags"], [])

    def test_tracking_page_lists_and_releases_and_deletes(self):
        mid = self._draft([dict(YELLOW), dict(YELLOW, number="10", task="לבדוק תאורה בחניון")])
        c = self.login("admin@test")
        page = c.get("/sites/1/yellow")  # old screen: yellow rows are decided on the one protocol screen
        self.assertEqual(page.status_code, 302)
        self.assertIn("/sites/1/protocol-desk", page.headers["Location"])
        c.post(f"/meetings/{mid}/rows/0/release")
        self.assertEqual(self._staged(mid)[0]["flags"], [])
        c.post(f"/meetings/{mid}/rows/1/delete")
        staged = self._staged(mid)
        self.assertTrue(staged[1]["skip"])
        with A.app.app_context():
            n = A.db().execute("SELECT COUNT(*) FROM admin_queue WHERE meeting_id=? AND status='נמחק ידנית'",
                               (mid,)).fetchone()[0]
            self.assertEqual(n, 1)

    def test_non_manager_cannot_use_tracking_page(self):
        self._draft([dict(YELLOW)])
        c = self.login("sup@test")
        self.assertEqual(c.get("/sites/2/yellow").status_code in (403, 404), True)

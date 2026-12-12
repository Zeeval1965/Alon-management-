"""The catch-up wizard: sort held files once, take drafts in by date, stop only where a person decides."""
from test_catch_up_check import pdf
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

ROWS = [["01.12.25", "dani", "seal the roof of building two", "roof", "1"],
        ["05.12.25", "avi", "order the main electric board now", "power", "2"]]


class CatchUpWizardTests(AppTestCase):
    def _held(self, name="סיכום 27.11.25.pdf", rows=ROWS):
        with A.app.app_context():
            rid = A._save_review({"subject": "s", "message_id": name}, 1, "ביצוע",
                                 "כבר יש סיכום אחר לאותו תאריך (ייתכן עדכון)", name, pdf(rows))
            A.db().commit()
        return rid

    def _meeting(self, rows, status="published", day="2025-11-27"):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                                 "VALUES (1, 'ביצוע', 'old.pdf', ?, ?, ?)",
                                 (A.json.dumps(rows, ensure_ascii=False), day, status)).lastrowid
            A.db().commit()
        return mid

    def _q(self, sql, *a):
        with A.app.app_context():
            return [tuple(r) for r in A.db().execute(sql, a).fetchall()]

    def _rows(self):
        rid = self._held("rows.pdf")
        with A.app.app_context():
            path = A.upload_file(A.db().execute("SELECT file_path FROM mail_review WHERE id=?", (rid,)).fetchone()[0])
            return A.extract_rows(path, image_dir=None)

    def _clear(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM meetings")
            A.db().commit()

    def test_page_opens_for_approver(self):
        self._held()
        html = self.login("sup@test").get("/sites/1/catch-up").get_data(as_text=True)
        self.assertIn("שלב 1", html)
        self.assertIn("do_", html)

    def test_other_site_supervisor_gets_403(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אחר')")
            A.db().commit()
        c = self.login("sup@test")
        self.assertEqual(403, c.get("/sites/2/catch-up").status_code)
        self.assertEqual(403, c.post("/sites/2/catch-up", data={"action": "run"}).status_code)

    def test_sort_dismiss_marks_file_and_adds_nothing(self):
        self._clear()
        rid = self._held()
        before = self._q("SELECT COUNT(*) FROM meetings")
        self.login("sup@test").post("/sites/1/catch-up", data={"action": "sort", f"do_{rid}": "dismiss"})
        self.assertEqual([("נדחה",)], self._q("SELECT status FROM mail_review WHERE id=?", rid))
        self.assertEqual(before, self._q("SELECT COUNT(*) FROM meetings"))

    def test_sort_both_takes_file_in_as_draft_of_its_date(self):
        self._clear()
        rid = self._held()
        self.login("sup@test").post("/sites/1/catch-up", data={"action": "sort", f"do_{rid}": "both"})
        self.assertEqual([("טופל",)], self._q("SELECT status FROM mail_review WHERE id=?", rid))
        drafts = self._q("SELECT meeting_date, status FROM meetings WHERE site_id=1")
        self.assertTrue(drafts)
        self.assertTrue(all(d[0] == "2025-11-27" and d[1] != "published" for d in drafts))

    def test_sort_leave_keeps_file_waiting(self):
        rid = self._held()
        self.login("sup@test").post("/sites/1/catch-up", data={"action": "sort", f"do_{rid}": "leave"})
        self.assertEqual([("ממתין",)], self._q("SELECT status FROM mail_review WHERE id=?", rid))

    def test_replace_removes_old_draft_but_never_published(self):
        self._clear()
        draft = self._meeting([{"task": "תיאום", "topic": "דיירים"}], status="draft")
        pub = self._meeting([{"task": "פגישה", "topic": "דיירים"}], status="published")
        h1, h2 = self._held(), self._held("b 27.11.25.pdf")
        with A.app.app_context():
            r = A.db().execute("SELECT * FROM mail_review WHERE id=?", (h1,)).fetchone()
            A._catch_up_take(1, r, "ביצוע", "2025-11-27", replace_id=draft)
            r2 = A.db().execute("SELECT * FROM mail_review WHERE id=?", (h2,)).fetchone()
            A._catch_up_take(1, r2, "ביצוע", "2025-11-27", replace_id=pub)
            A.db().commit()
        self.assertEqual([], self._q("SELECT id FROM meetings WHERE id=?", draft))
        self.assertEqual([("published",)], self._q("SELECT status FROM meetings WHERE id=?", pub))

    def test_run_approves_clear_drafts_in_date_order_and_stops_at_decision(self):
        self._clear()
        rows = self._rows()
        a = self._meeting(rows, status="draft", day="2025-11-01")
        b = self._meeting(rows, status="draft", day="2025-11-08")
        calls = []
        orig = A.review_cards
        A.review_cards = lambda m: (calls.append(m["id"]) or (["x"] if m["id"] == b else []))
        try:
            c = self.login("sup@test")
            resp = c.post("/sites/1/catch-up", data={"action": "run"})
        finally:
            A.review_cards = orig
        self.assertEqual([a, b], calls)
        self.assertEqual([("published",)], self._q("SELECT status FROM meetings WHERE id=?", a))
        self.assertNotEqual([("published",)], self._q("SELECT status FROM meetings WHERE id=?", b))
        self.assertIn(f"/{b}", resp.headers["Location"])
        with c.session_transaction() as s:
            self.assertEqual(1, s.get("catch_up_site"))

    def test_run_with_nothing_left_clears_session(self):
        self._clear()
        c = self.login("sup@test")
        with c.session_transaction() as s:
            s["catch_up_site"] = 1
        resp = c.post("/sites/1/catch-up", data={"action": "run"})
        self.assertIn("/sites/1/catch-up", resp.headers["Location"])
        with c.session_transaction() as s:
            self.assertNotIn("catch_up_site", s)

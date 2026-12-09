"""'Open and check': one screen to check a protocol draft before publishing (date, title, PDF, per-row tags)."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def one_row(day="01.12.26", task="יציקת תקרה קומה א"):
    return {"number": "1", "topic": "שלד", "task": task, "assignee": "קבלן", "target": "15.12.26", "meeting_date": day}


class IngestStub:
    """Replaces the PDF reader with fixed rows for the duration of a test."""

    def __init__(self, test, rows):
        self.saved = A.extract_rows
        A.extract_rows = lambda *a, **k: [dict(r) for r in rows]
        test.addCleanup(self.restore)

    def restore(self):
        A.extract_rows = self.saved


class ProtocolTitleTests(AppTestCase):
    def _ingest(self, meta):
        IngestStub(self, [one_row()])
        with A.app.app_context():
            ids = A._ingest_pdf(1, b"%PDF-1.4", "a.pdf", meta=meta, mode="keep_both")
            A.db().commit()
        return ids[0]

    def test_mail_subject_becomes_the_title(self):
        mid = self._ingest({"subject": "סיכום פגישה שבועית", "message_id": "m1", "received": "", "sender": ""})
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "סיכום פגישה שבועית")

    def test_without_subject_the_file_name_is_the_title(self):
        mid = self._ingest(None)
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "a")

    def test_protocols_page_shows_the_title(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, title) "
                           "VALUES (1, 'ביצוע', 'x.pdf', '[]', '2026-12-01', 'כותרת בדיקה')")
            A.db().commit()
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("כותרת בדיקה", html)


class ProtocolCheckScreenTests(AppTestCase):
    def _draft(self, day="2026-12-01", rows=None, title=None):
        rows = rows if rows is not None else [one_row(), one_row(task="איטום גג")]
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, title) "
                            "VALUES (1, 'ביצוע', 'x.pdf', ?, ?, ?)",
                            (json.dumps(rows, ensure_ascii=False), day, title)).lastrowid
            A.keep_original_pdf(1, mid, b"%PDF-1.4 test")
            d.commit()
        return mid

    def _rows_form(self, mid, **extra):
        rows = json.loads(self.db_val("SELECT staged_rows FROM meetings WHERE id=?", (mid,)))
        data = {}
        for i, r in enumerate(rows):
            for f in ("number", "topic", "task", "assignee", "target"):
                data[f"{f}_{i}"] = r[f]
        data.update(extra)
        return data

    def test_screen_has_date_title_and_pdf(self):
        mid = self._draft()
        html = self.login("admin@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn('name="meeting_date"', html)
        self.assertIn('name="title"', html)
        self.assertIn(f"/meetings/{mid}/original", html)

    def test_saving_a_new_date_moves_the_protocol_and_every_row(self):
        mid = self._draft()
        self.login("admin@test").post(f"/meetings/{mid}/review", data=self._rows_form(mid, meeting_date="07/12/26", action="save"))
        m = self.db_one("SELECT meeting_date, date_confirmed, staged_rows FROM meetings WHERE id=?", (mid,))
        self.assertEqual(m["meeting_date"], "2026-12-07")
        self.assertEqual(m["date_confirmed"], 1)
        self.assertEqual({r["meeting_date"] for r in json.loads(m["staged_rows"])}, {"07.12.26"})

    def test_saving_the_title(self):
        mid = self._draft()
        self.login("admin@test").post(f"/meetings/{mid}/review", data=self._rows_form(mid, title="חדש", action="save"))
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "חדש")

    def test_bad_date_saves_nothing(self):
        mid = self._draft()
        r = self.login("admin@test").post(f"/meetings/{mid}/review", follow_redirects=True,
                                          data=self._rows_form(mid, meeting_date="31/02/26", title="לא", action="save"))
        self.assertEqual(self.db_val("SELECT meeting_date FROM meetings WHERE id=?", (mid,)), "2026-12-01")
        self.assertIsNone(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)))
        self.assertIn("תאריך לא תקין", r.get_data(as_text=True))

    def test_original_pdf_is_served_inline(self):
        mid = self._draft()
        r = self.login("admin@test").get(f"/meetings/{mid}/original")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")

    def test_missing_original_is_404_and_page_says_so(self):
        mid = self._draft()
        with A.app.app_context():
            A.db().execute("UPDATE meetings SET original_path=NULL WHERE id=?", (mid,))
            A.db().commit()
        c = self.login("admin@test")
        self.assertEqual(c.get(f"/meetings/{mid}/original").status_code, 404)
        self.assertIn("הקובץ המקורי כבר לא שמור", c.get(f"/meetings/{mid}/review").get_data(as_text=True))

    def test_published_protocol_is_not_changed(self):
        mid = self._draft(title="ישן")
        with A.app.app_context():
            A.db().execute("UPDATE meetings SET status='published' WHERE id=?", (mid,))
            A.db().commit()
        self.login("admin@test").post(f"/meetings/{mid}/review", data=self._rows_form(mid, title="חדש", action="save"))
        self.assertEqual(self.db_val("SELECT title FROM meetings WHERE id=?", (mid,)), "ישן")

    def test_same_date_warning(self):
        mid = self._draft()
        self._draft()
        html = self.login("admin@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("יש כבר פרוטוקול לאותו תאריך", html)

    def test_owner_cannot_open_original(self):
        mid = self._draft()
        self.assertEqual(self.login("owner@test").get(f"/meetings/{mid}/original").status_code, 403)

    def test_delete_draft_button(self):
        mid = self._draft()
        html = self.login("admin@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("/sites/1/drafts/delete", html)
        self.assertIn(f'name="ids" value="{mid}"', html)


class HeldFileOpenTests(AppTestCase):
    def _held(self, date_options=None):
        with A.app.app_context():
            rid = A._save_review({"subject": "סיכום פגישה", "message_id": "m9"}, 1, "ביצוע", "כבר יש סיכום אחר לאותו תאריך",
                                 "held.pdf", b"%PDF-1.4", date_options=date_options)
            A.db().commit()
        return rid

    def test_open_takes_the_file_in_and_lands_on_the_screen(self):
        IngestStub(self, [one_row()])
        rid = self._held()
        r = self.login("admin@test").post(f"/admin/mail-review/{rid}/ingest", data={"mode": "open", "kind": "ביצוע"})
        mid = self.db_val("SELECT MAX(id) FROM meetings")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith(f"/meetings/{mid}/review"))
        self.assertEqual(self.db_val("SELECT status FROM mail_review WHERE id=?", (rid,)), "טופל")

    def test_open_with_date_options_uses_the_chosen_date(self):
        IngestStub(self, [one_row(day="01.12.26")])
        rid = self._held(date_options=[("05.12.26", "לפי שם הקובץ"), ("01.12.26", "מתוך הקובץ")])
        self.login("admin@test").post(f"/admin/mail-review/{rid}/ingest", data={"mode": "open", "kind": "ביצוע", "date": "05.12.26"})
        self.assertEqual(self.db_val("SELECT meeting_date FROM meetings ORDER BY id DESC LIMIT 1"), "2026-12-05")

    def test_held_file_shows_open_button(self):
        self._held()
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn('value="open"', html)

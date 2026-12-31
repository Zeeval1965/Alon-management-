"""Held files ('ממתין לבדיקה'): a line saying what to do, two main buttons, a required date when the file
has none, a date suggested from the file name, and 'ignore' for several files at once."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

NO_DATE = "לא נמצא תאריך פגישה בקובץ או בשם הקובץ"


class HeldFilesTests(AppTestCase):
    def held(self, reason=NO_DATE, filename="קונסטרוקציה 204.11.25.pdf", site_id=1):
        with A.app.app_context():
            rid = A._save_review({"subject": "", "message_id": filename}, site_id, "ביצוע", reason, filename, b"%PDF-1.4")
            A.db().commit()
        return rid

    def page(self, who="admin@test"):
        return self.login(who).get("/sites/1/protocols").get_data(as_text=True)

    def test_buttons_say_klot(self):
        self.held()
        html = self.page()
        self.assertIn(">קלוט<", html)
        self.assertIn(">קלוט והחלף טיוטה קיימת<", html)
        self.assertNotIn("הקלט", html)

    def test_more_options_are_folded(self):
        self.held()
        html = self.page()
        self.assertIn("עוד אפשרויות", html)
        self.assertLess(html.index("עוד אפשרויות"), html.index('value="keep_both"'))

    def test_advice_for_a_missing_date(self):
        self.held()
        self.assertIn("כתבו את תאריך הפגישה ולחצו", self.page())

    def test_advice_for_an_identical_file(self):
        self.held(reason="קובץ זהה כבר נקלט לאותו תאריך", filename="a 01.12.26.pdf")
        self.assertIn("הקובץ כבר במערכת", self.page())

    def test_advice_for_a_file_without_rows(self):
        self.held(reason="לא נמצאו שורות בקובץ", filename="אישור יציקה.pdf")
        html = self.page()
        self.assertIn("מיפוי עמודות", html)  # the table may just be unread: mapping its columns is offered
        self.assertIn("התעלם", html)

    def test_date_is_required_when_the_file_has_none(self):
        self.held()
        html = self.page()
        box = html[html.index('name="date"') - 40: html.index('name="date"') + 120]
        self.assertIn("required", box)

    def test_date_is_suggested_from_the_file_name(self):
        self.assertEqual(A.suggest_day("קונסטרוקציה 204.11.25.pdf"), "04/11/25")
        self.assertEqual(A.suggest_day("סיכום 7.12.2026.pdf"), "07/12/26")
        self.assertEqual(A.suggest_day("תיאום למכרז.pdf"), "")
        self.assertEqual(A.suggest_day("x 31.02.26.pdf"), "")
        self.held()
        self.assertIn('value="04/11/25"', self.page())

    def test_server_refuses_a_missing_date(self):
        rid = self.held()
        r = self.login("admin@test").post(f"/admin/mail-review/{rid}/ingest", follow_redirects=True,
                                          data={"mode": "open", "kind": "ביצוע", "next": "/sites/1/protocols"})
        self.assertEqual(self.db_val("SELECT status FROM mail_review WHERE id=?", (rid,)), "ממתין")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM mail_review"), 1)
        self.assertIn("כתבו את תאריך הפגישה", r.get_data(as_text=True))

    def test_ignore_several_at_once(self):
        a, b, keep = self.held(), self.held(filename="b.pdf"), self.held(filename="c.pdf")
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אחר')")
            A.db().commit()
        other = self.held(filename="d.pdf", site_id=2)
        r = self.login("admin@test").post("/sites/1/held/dismiss", data={"ids": [str(a), str(b), str(other)]})
        self.assertEqual(r.status_code, 302)
        status = lambda i: self.db_val("SELECT status FROM mail_review WHERE id=?", (i,))
        self.assertEqual((status(a), status(b), status(keep), status(other)), ("נדחה", "נדחה", "ממתין", "ממתין"))

    def test_page_has_the_bulk_ignore(self):
        rid = self.held()
        self.assertNotIn("heldbulk", self.page())  # one file has its own button
        self.held(filename="b.pdf")
        html = self.page()
        self.assertIn('action="/sites/1/held/dismiss"', html)
        self.assertIn(f'name="ids" value="{rid}" form="heldbulk"', html)

    def test_owner_cannot_ignore(self):
        a = self.held()
        self.assertEqual(self.login("owner@test").post("/sites/1/held/dismiss", data={"ids": [str(a)]}).status_code, 403)
        self.assertEqual(self.db_val("SELECT status FROM mail_review WHERE id=?", (a,)), "ממתין")

    def test_advice_for_another_summary_on_the_same_date_offers_both(self):
        self.held(reason="כבר יש סיכום אחר לאותו תאריך (ייתכן עדכון)", filename="תיאום 01.12.26.pdf")
        html = self.page()
        self.assertIn("פגישה נוספת באותו יום", html)
        self.assertIn("קלוט והחלף טיוטה קיימת", html)


class WaitingFirstTests(AppTestCase):
    """What waits for a person stands above the published protocols (the user, 31.12.2026)."""
    held, page = HeldFilesTests.held, HeldFilesTests.page

    def test_held_file_and_drafts_are_above_the_list(self):
        rid = self.held()
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, source_name, status, staged_rows) "
                           "VALUES (1,'ביצוע','2026-12-10','draft.pdf','draft','[]')")
            A.db().commit()
        html = self.page()
        self.assertLess(html.index(f'id="held-{rid}"'), html.index("פרוטוקולים שפורסמו"))
        self.assertLess(html.index("לא זוהו סעיפים"), html.index("פרוטוקולים שפורסמו"))

    def test_upload_that_is_held_opens_on_its_card(self):
        import io
        from unittest import mock

        def hold(site_id, *_a, **_k):
            A._save_review({"subject": "", "message_id": "up"}, site_id, "ביצוע", NO_DATE, "x.pdf", b"%PDF-1.4")
            return []
        with mock.patch.object(A, "_ingest_pdf", side_effect=hold):
            r = self.login("admin@test").post("/sites/1/meetings/new", content_type="multipart/form-data",
                                              data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4"), "x.pdf")})
        rid = self.db_val("SELECT MAX(id) FROM mail_review")
        self.assertTrue(r.headers["Location"].endswith(f"/sites/1/protocols#held-{rid}"))
        self.assertNotIn("בתחתית", self.page())

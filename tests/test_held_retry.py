"""'נסה שוב לזהות תאריך': files held only because no date was found are read again through the intake queue,
with today's engine. Other held files are left alone."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

NO_DATE = "לא נמצא תאריך פגישה בקובץ או בשם הקובץ"


class HeldRetryTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.kicked = []
        self.saved_kick = A.kick_intake_worker
        A.kick_intake_worker = lambda: self.kicked.append(1)
        self.addCleanup(lambda: setattr(A, "kick_intake_worker", self.saved_kick))

    def held(self, reason=NO_DATE, filename="a.pdf", site_id=1, kind="ביצוע"):
        with A.app.app_context():
            rid = A._save_review({"subject": "s", "message_id": filename}, site_id, kind, reason, filename, b"%PDF-1.4 x")
            A.db().commit()
        return rid

    def test_files_without_a_date_go_back_to_the_queue(self):
        a, b = self.held(), self.held(filename="b.pdf", kind=None)
        other_reason = self.held(reason="קובץ זהה כבר נקלט לאותו תאריך", filename="c.pdf")
        r = self.login("admin@test").post("/sites/1/held/retry-dates")
        self.assertEqual(r.status_code, 302)
        jobs = self.db_val("SELECT COUNT(*) FROM intake_jobs WHERE site_id=1 AND status='waiting'")
        self.assertEqual(jobs, 2)
        self.assertEqual(self.db_val("SELECT kind FROM intake_jobs WHERE filename='b.pdf'"), "ביצוע")
        status = lambda i: self.db_val("SELECT status FROM mail_review WHERE id=?", (i,))
        self.assertEqual((status(a), status(b), status(other_reason)), ("נשלח לקליטה חוזרת",) * 2 + ("ממתין",))
        self.assertEqual(self.kicked, [1])

    def test_other_sites_are_not_touched(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אחר')")
            A.db().commit()
        other = self.held(site_id=2)
        self.login("admin@test").post("/sites/1/held/retry-dates")
        self.assertEqual(self.db_val("SELECT status FROM mail_review WHERE id=?", (other,)), "ממתין")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM intake_jobs"), 0)

    def test_a_missing_file_stays_held(self):
        rid = self.held()
        with A.app.app_context():
            A.db().execute("UPDATE mail_review SET file_path='gone.pdf' WHERE id=?", (rid,))
            A.db().commit()
        self.login("admin@test").post("/sites/1/held/retry-dates")
        self.assertEqual(self.db_val("SELECT status FROM mail_review WHERE id=?", (rid,)), "ממתין")

    def test_button_shows_how_many(self):
        self.held()
        self.held(filename="b.pdf")
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn('action="/sites/1/held/retry-dates"', html)
        self.assertIn("נסה שוב לזהות תאריך (2 קבצים)", html)

    def test_no_button_without_such_files(self):
        self.held(reason="קובץ זהה כבר נקלט לאותו תאריך")
        self.assertNotIn("retry-dates", self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True))

    def test_owner_cannot_retry(self):
        self.held()
        self.assertEqual(self.login("owner@test").post("/sites/1/held/retry-dates").status_code, 403)

    def test_a_date_alone_at_the_top_now_becomes_a_draft(self):
        from test_header_date import _pdf
        data = _pdf([(["MASA status report", "27/10/25"], 220, [["15.12.26", "dani", "seal the roof", "roof", "1"]])])
        with A.app.app_context():
            rid = A._save_review({"subject": "s", "message_id": "m"}, 1, "ביצוע", NO_DATE, "status.pdf", data)
            A.db().commit()
        self.login("admin@test").post("/sites/1/held/retry-dates")
        A.run_intake_jobs()
        self.assertEqual(self.db_val("SELECT meeting_date FROM meetings WHERE source_name='status.pdf'"), "2025-10-27")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM mail_review WHERE status='ממתין'"), 0)

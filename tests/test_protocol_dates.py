"""The supervisor's table for correcting protocol dates and kinds by hand."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class ProtocolDatesTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.wrong = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date, source_name) VALUES "
                                   "(1,'ביצוע','published','2026-08-18','הלל הזקן 14 - סיכום פגישה שבועית 25.08.26.pdf')").lastrowid
            self.right = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date, source_name) VALUES "
                                   "(1,'ביצוע','published','2026-08-18','הלל הזקן 14 - סיכום פגישה שבועית 18.08.26.pdf')").lastrowid
            d.commit()

    def test_the_table_flags_a_date_that_differs_from_the_file_name(self):
        html = self.login("sup@test").get("/sites/1/protocol-dates?only=1").get_data(as_text=True)
        self.assertIn("שונה משם הקובץ", html)
        self.assertIn(f'name="use_name" value="{self.wrong}"', html)
        self.assertNotIn(f'name="use_name" value="{self.right}"', html)

    def test_take_the_date_from_the_file_name(self):
        c = self.login("sup@test")
        c.post("/sites/1/protocol-dates", data={"use_name": str(self.wrong),
                                                 f"date_{self.wrong}": "2026-08-18", f"kind_{self.wrong}": "ביצוע",
                                                 f"date_{self.right}": "2026-08-18", f"kind_{self.right}": "ביצוע"})
        self.assertEqual(self.db_val("SELECT meeting_date FROM meetings WHERE id=?", (self.wrong,)), "2026-08-25")
        self.assertEqual(self.db_val("SELECT date_confirmed FROM meetings WHERE id=?", (self.wrong,)), 1)
        self.assertIsNone(self.db_val("SELECT date_confirmed FROM meetings WHERE id=?", (self.right,)))  # untouched
        self.assertIn("תיקון ידני של פרוטוקול", str(self.db_val("SELECT GROUP_CONCAT(event) FROM intake_log")))

    def test_a_typed_date_and_kind(self):
        self.login("sup@test").post("/sites/1/protocol-dates", data={
            f"date_{self.wrong}": "2026-08-26", f"kind_{self.wrong}": "שימור",
            f"date_{self.right}": "2026-08-18", f"kind_{self.right}": "ביצוע"})
        row = self.db_one("SELECT meeting_date, kind FROM meetings WHERE id=?", (self.wrong,))
        self.assertEqual((row[0], row[1]), ("2026-08-26", "שימור"))

    def test_only_managers(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/protocol-dates").status_code, 403)
        self.login("owner@test").post("/sites/1/protocol-dates", data={f"date_{self.wrong}": "2026-01-01"})
        self.assertEqual(self.db_val("SELECT meeting_date FROM meetings WHERE id=?", (self.wrong,)), "2026-08-18")

    def test_the_page_is_reachable_from_site_management_and_the_protocol_view(self):
        c = self.login("sup@test")
        self.assertIn('href="/sites/1/protocol-dates"', c.get("/sites/1/manage").get_data(as_text=True))
        self.assertIn('href="/sites/1/protocol-dates"', c.get(f"/meetings/{self.wrong}/view").get_data(as_text=True))

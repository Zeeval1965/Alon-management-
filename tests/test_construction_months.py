"""The construction month of a site: counted by day from the land date, the total from the contract's two dates."""
import datetime as dt
from unittest import mock

from test_app import AppTestCase
import app as A

A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def on(day, land="2025-05-13", delivery="2028-03-13", months=33):
    class Day(dt.date):
        @classmethod
        def today(cls):
            return cls.fromisoformat(day)
    site = {"land_date": land, "delivery_date": delivery, "months_total": months}
    with mock.patch.object(A.dt, "date", Day):
        return A.construction_schedule(site), A.construction_months_strip(site)


class ConstructionMonthsTests(AppTestCase):
    def test_dates_win_over_the_typed_number(self):  # the protocol of 29.12.26 says 20 of 34
        (end, now), strip = on("2026-12-29")
        self.assertEqual((end, now), ("03.2028", "20 מתוך 34"))
        self.assertEqual((len(strip), strip.count("done"), strip[19]), (34, 19, "cur"))

    def test_second_real_site(self):
        self.assertEqual(on("2026-12-06", "2025-11-03", "2029-05-03", 0)[0], ("05.2029", "14 מתוך 42"))

    def test_month_changes_on_the_day_of_the_land_date(self):
        self.assertEqual(on("2027-01-12")[0][1], "20 מתוך 34")
        self.assertEqual(on("2027-01-13")[0][1], "21 מתוך 34")

    def test_first_last_and_outside(self):
        self.assertIn("טרם החל", on("2025-05-12")[0][1])
        self.assertEqual(on("2025-05-13")[0][1], "1 מתוך 34")
        self.assertEqual(on("2028-03-12")[0][1], "34 מתוך 34")
        self.assertIn("הסתיימו 34", on("2028-03-13")[0][1])

    def test_part_of_a_month_counts_and_short_months(self):
        self.assertEqual(on("2025-05-13", delivery="2025-07-01")[0][1], "1 מתוך 2")
        self.assertEqual(on("2026-02-28", "2026-01-31", "2026-07-31")[0][1], "2 מתוך 6")

    def test_typed_number_without_a_delivery_date(self):
        self.assertEqual(on("2026-12-29", delivery=None, months=34)[0], ("03.2028", "20 מתוך 34"))
        self.assertEqual(on("2026-12-29", delivery=None, months=0), ((None, "לא נקבע"), []))
        self.assertEqual(on("2026-12-29", land=None), ((None, "לא נקבע"), []))

    def _dates(self):
        with A.app.app_context():
            return tuple(A.db().execute("SELECT land_date, delivery_date FROM sites WHERE id=1").fetchone())

    def test_admin_sets_the_dates_and_others_cannot(self):
        good = {"land_date": "2025-05-13", "delivery_date": "2028-03-13"}
        before = self._dates()
        sup = self.login("sup@test")
        self.assertEqual(sup.post("/admin/sites/1/dates", data=good).status_code, 403)
        self.assertNotIn("/admin/sites/1/dates", sup.get("/sites/1/manage").get_data(as_text=True))
        c = self.login("admin@test")
        c.post("/admin/sites/1/dates", data={"land_date": "2028-03-13", "delivery_date": "2025-05-13"})
        c.post("/admin/sites/1/dates", data={"land_date": "2025-05-13", "delivery_date": ""})
        self.assertEqual(self._dates(), before)
        c.post("/admin/sites/1/dates", data=good)
        self.assertEqual(self._dates(), ("2025-05-13", "2028-03-13"))
        self.assertIn("מתוך 34", c.get("/sites/1/manage").get_data(as_text=True))

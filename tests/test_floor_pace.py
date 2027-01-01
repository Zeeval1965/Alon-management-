"""The skeleton by floors: cast or not cast, and two delays that are never mixed (the user, 1.1.2027)."""
import datetime as dt

from test_app import A, AppTestCase

P = A.floor_pace
TODAY = dt.date(2027, 1, 1)


class FloorPaceTests(AppTestCase):
    """One building whose invoice lists each slab apart, as in הלל הזקן 14."""
    def setUp(self):
        super().setUp()
        items = (("01.01", "רצפת מרתף -1", 100, 800), ("01.02", "יציקת רצפת קרקע", 100, 800), ("01.03", 'עמודים וקירות ק"ק', 85, 400),
                 ("01.04", 'רצפה ק"א', 50, 600), ("01.05", 'עמודים וקירות ק"א', 0, 400), ("01.06", 'רצפה ק"ב', 0, 600))
        acts = (("חפירה וביסוס מרתף -1: תקרה", "2026-04-26", "2026-05-11"), ("שלד קומת קרקע: תקרת ק.כניסה", "2026-06-11", "2026-07-07"),
                ("שלד קומה א': תקרה", "2026-07-23", "2026-08-05"), ("קומת קרקע: תקרה אקוסטית", "2027-06-01", "2027-06-14"), ("מסירת דירות", "2028-03-23", "2028-04-05"))
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,20,'2026-10')")
            for code, desc, pct, amount in items:
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) VALUES (1,20,?,'שלד מעל הקרקע',?,?,?)", (code, desc, pct, amount))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'שלד מעל הקרקע','x')")
            for name, st, fn in acts:
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,'14',?,?,?)", (name, st, fn))
            d.execute("UPDATE sites SET land_date='2025-05-13', delivery_date='2028-05-13'")
            d.commit()

    def one(self, today=TODAY):
        with A.app.app_context():
            return P.buildings(1, today)[0]

    def save(self, who="sup@test", **form):
        return self.login(who).post("/sites/1/slab", data={"building": "", **form})

    def test_half_paid_is_not_cast(self):
        b = self.one()
        self.assertEqual((b["cur"]["k"], b["prev"]["k"]), ("f1", "g"))
        self.assertEqual(b["parts"], [("טפסנות", 100), ("ברזל", 50), ("יציקה", 0)])
        self.assertEqual(b["cur"]["plan"], dt.date(2026, 7, 7))  # the structure's row, not the acoustic ceiling
        self.assertEqual(b["late"], 178)
        self.assertIsNone(b["step_late"])  # nobody said when the ground slab was cast

    def test_step_is_counted_from_the_last_casting(self):
        self.save(floor="g", step="cast", cast_date="2026-10-14")
        b = self.one()
        self.assertEqual((b["step_days"], b["due"], b["step_late"]), (57, dt.date(2026, 12, 10), 22))
        self.assertEqual(b["late"], 178)

    def test_contract_with_the_extension_leads_and_the_update_stays_beside(self):
        c = self.login("admin@test")
        c.post("/admin/sites/1/dates", data={"land_date": "2025-05-13", "delivery_date": "2028-05-13", "extension_months": "2", "contract_gap_days": "80"})
        b = self.one()
        self.assertEqual([(x["kind"], x["late"]) for x in b["bases"]], [("contract", 197), ("update", 178)])
        self.assertEqual(b["bases"][0]["day"], dt.date(2026, 6, 18))
        self.assertIn("חודשיים", b["bases"][0]["name"])
        self.assertEqual(b["forecast"], dt.date(2028, 9, 30))
        c.post("/admin/sites/1/dates", data={"land_date": "2025-05-13", "delivery_date": "2028-05-13", "extension_months": "-2"})
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT extension_months FROM sites").fetchone()[0], 2)

    def test_casting_moves_to_the_next_floor(self):
        self.save(floor="f1", step="cast", cast_date="2026-12-30")
        b = self.one()
        self.assertEqual(b["cur"]["k"], "f2")
        self.assertEqual(b["late"], (TODAY - dt.date(2026, 8, 5)).days)
        self.save(floor="f1", step="")
        self.assertEqual(self.one()["cur"]["k"], "f1")

    def test_paid_more_than_the_step_on_site(self):
        self.save(floor="f1", step="form")
        b = self.one()
        self.assertEqual(b["parts"][0], ("טפסנות", None))
        self.assertAlmostEqual(b["over"], 50 - 100 / 3)
        self.assertIn("יותר מהשלב שנרשם באתר", self.login("sup@test").get("/sites/1/plan-vs-paid").get_data(as_text=True))

    def test_who_may_record_and_what(self):
        for who in ("cons@test", "owner@test"):
            self.assertEqual(self.save(who, floor="g", step="cast", cast_date="2026-10-14").status_code, 403)
        self.assertEqual(self.save(floor="f9", step="form").status_code, 400)
        self.assertEqual(self.save(floor="g", step="done").status_code, 400)
        self.save(floor="g", step="cast", cast_date="2099-01-01")
        self.save(floor="g", step="cast")
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM slab_state").fetchone()[0], 0)

    def test_the_skeleton_leads_the_headline_when_it_is_worse(self):
        slab = {"months": 6, "label": "", "base": "x"}
        self.assertEqual(A.plan_headline({"ahead": -3}, slab), "השלד מאחר ב-6 חודשים")
        self.assertIn("3 חודשים", A.plan_headline({"ahead": -3}, dict(slab, months=3)))
        self.assertIn("מקדים", A.plan_headline({"ahead": 5}, None))

    def test_no_schedule_no_section(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM schedule_acts")
            A.db().commit()
            self.assertEqual(P.buildings(1, TODAY), [])
        self.assertEqual(self.login("sup@test").get("/sites/1/plan-vs-paid").status_code, 200)

    def test_an_old_answer_does_not_leave_the_skeleton_out(self):
        """'Not in the schedule' was once saved for the skeleton by default (live, 31.12.2026)."""
        with A.app.app_context():
            A.db().execute("INSERT INTO chapter_schedule_links(site_id, chapter, link, invoice_no) VALUES (1,'שלד מעל הקרקע','',20)")
            A.db().commit()
            self.assertIn("שלד מעל הקרקע", A.chapter_activities(1, A.approved_history(1)))

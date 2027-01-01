"""The opening page of ביצוע וכסף: where the work stands, what waits, and the same tabs on its four pages (1.1.2027)."""
import unittest

from test_app import A, AppTestCase
import test_stage_forecast as S

PAGES = ("money", "payments", "plan-vs-paid", "building-map")


class MoneyPageTests(S.PlanVsPaidTests):
    def page(self, path="money", who="sup@test"):
        return self.login(who).get(f"/sites/1/{path}").get_data(as_text=True)

    def test_same_tabs_on_every_page_and_the_open_one_is_marked(self):
        for p in PAGES:
            h = self.page(p)
            nav = h[h.index('<nav class="mtabs"'):h.index("</nav>", h.index('<nav class="mtabs"'))]
            self.assertEqual([nav.index(f'/sites/1/{x}"') for x in PAGES], sorted(nav.index(f'/sites/1/{x}"') for x in PAGES), p)
            self.assertIn(f'href="/sites/1/{p}" class="on"', nav)
            self.assertIn('aria-current="page" href="/sites/1/money">ביצוע וכסף', h, p)

    def test_the_finding_is_the_title_and_the_sums_agree_with_the_invoice(self):
        h = self.page()
        self.assertIn("<h1>הפרויקט מתקדם לפי הלוח</h1>", h)
        self.assertIn("1 אלף ₪", h)  # 1,000 + 0 + 200 + 0 of 4,000
        self.assertIn("<b>30%</b> מהחוזה", h)
        self.assertIn("מ-25% ל-50%", h)  # the concrete chapter, paid this month

    def test_refinement_waits_only_for_who_may_do_it(self):
        self.assertIn("חשבון 2 מחכה לדיוק", self.page())
        with A.app.app_context():
            A.db().execute("UPDATE memberships SET site_role='מנהל פרויקט (יזם)' WHERE contact_id=(SELECT id FROM contacts WHERE email='cons@test')")
            A.db().commit()
        h = self.page(who="cons@test")
        self.assertIn("שולם עד היום", h)
        self.assertNotIn("מחכה לדיוק", h)

    def test_closed_to_who_sees_no_money(self):
        for who in ("cons@test", "owner@test"):
            self.assertEqual(self.login(who).get("/sites/1/money").status_code, 403, who)

    def test_next_processes_lead_to_their_place(self):
        h, plan = self.page(), self.page("plan-vs-paid")
        self.assertIn("/sites/1/plan-vs-paid#next-1", h)
        self.assertIn('id="next-1"', plan)
        self.assertRegex(plan, r'<a href="/tasks/\d+">דוגמת גוון</a>')

    def test_chapters_are_grouped_behind_first(self):
        row = lambda paid, plan, ahead: {"paid": paid, "plan": plan, "ahead": ahead}
        rows = [row(100, 80, 9), row(60, 20, 8), row(0, 2, None), row(0, 40, None), row(20, 80, -3), row(50, 90, -5)]
        g = A.plan_groups({"rows": rows})
        self.assertEqual([x["name"] for x in g], ["מאחרים", "מקדימים או לפי הלוח", "שולמו במלואם", "עוד לא הגיע זמנם"])
        self.assertEqual([r["ahead"] for r in g[0]["rows"]], [-5, -3, None])
        self.assertEqual(sum(len(x["rows"]) for x in g), len(rows))
        self.assertEqual(A.plan_groups(None), [])


class ExtraWorksTests(S.PlanVsPaidTests):
    """עבודות נוספות are paid on top of the contract: shown apart, never progress against the schedule (1.1.2027)."""
    def add(self, *rows, link=None):
        with A.app.app_context():
            d = A.db()
            no = d.execute("SELECT invoice_no FROM invoices ORDER BY month DESC LIMIT 1").fetchone()[0]
            d.execute("UPDATE invoice_items SET cum = amount * pct / 100")
            for code, desc, amt, cum in rows:
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) VALUES (1,?,?,'עבודות נוספות',?,100,?,?)",
                          (no, code, desc, amt, cum))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'עבודות נוספות','x')")
            if link:
                d.execute("INSERT INTO chapter_schedule_links(site_id, chapter, link, invoice_no) VALUES (1,'עבודות נוספות',?,?)", (link, no))
            d.commit()

    def position(self):
        with A.app.app_context():
            p = A.plan_vs_paid(1)
            return p, (p["ahead"], p["plan_now"], p["paid_now"], [(r["chapter"], r["plan"], r["paid"]) for r in p["rows"]])

    def test_extras_never_move_the_position_even_when_linked_to_the_schedule(self):
        before = self.position()[1]
        with A.app.app_context():
            name = A.db().execute("SELECT name FROM schedule_acts LIMIT 1").fetchone()[0]
        # one as Ramdor lists it, with no contract amount, and one with an amount of its own
        self.add(("18.01.01.010ק", "פינוי פסולת", 0, 5000), ("18.01.01.020", "שינוי תכנון", 3000, 3000), link=name)
        p, after = self.position()
        self.assertEqual(after, before)
        self.assertAlmostEqual(p["bridge"]["extra"], 8000)
        self.assertAlmostEqual(p["bridge"]["other"], 0)
        self.assertNotIn("עבודות נוספות", p["unlinked"])
        with A.app.app_context():
            self.assertNotIn("עבודות נוספות", [q["key"] for q in A.refine_questions(1, A.approved_history(1))])

    def test_extras_are_shown_apart_and_not_in_the_percent(self):
        self.add(("18.01.01.010ק", "פינוי פסולת", 0, 5000))
        get = lambda p: self.login("sup@test").get(f"/sites/1/{p}").get_data(as_text=True)
        h = get("money")
        self.assertIn("<b>30%</b> מהחוזה", h)
        self.assertIn('id="m-extra"', h)
        self.assertIn("5 אלף ₪", h)
        h = get("payments")
        self.assertIn("עבודות נוספות, מעבר לחוזה: <b>5,000 ₪</b>", h)
        self.assertIn("(30% מהחוזה)", h)
        self.assertIn("עוד 5,000 ₪ שולמו על עבודות נוספות", get("plan-vs-paid"))

    def test_no_line_without_extras(self):
        self.assertNotIn('id="m-extra"', self.login("sup@test").get("/sites/1/money").get_data(as_text=True))

    def test_what_is_an_extra(self):
        for code, ch, want in (("01.18.1.010ק", "", True), ("01.18.1.130ח#2", "", True), ("19.01.01.001", "עבודות נוספות - חריגים", True),
                               ("02.01.01.006", "עבודות בטון", False), ("02.01.01.006#2", "", False)):
            self.assertEqual(A.is_extra_item(code, ch), want, code)


class NextFloorTests(AppTestCase):
    def test_next_process_is_the_floor_the_home_page_names(self):
        """A building cast downwards: the schedule's order says one floor, what was paid says another. One answer on all pages."""
        with A.app.app_context():
            d = A.db()
            for no, pays in ((1, (100, 20, 0, 0)), (2, (100, 50, 0, 0))):
                d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,?,?)", (no, f"2026-0{no}"))
                for i, (desc, p) in enumerate(zip(("מרתף מינוס 1", "מרתף מינוס 2", "מרתף מינוס 3", "רפסודה"), pays)):
                    d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) VALUES (1,?,?,'עבודות בטון התבור 46',?,?,1000)",
                              (no, f"02.02.01.00{i}", desc, p))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'עבודות בטון התבור 46','x')")
            for name, st in (("קירות ותקרה מרתף -1", "2026-01-01"), ("קירות ותקרה מרתף -2", "2026-02-01"), ("זיון רפסודה", "2026-03-01"), ("קירות ותקרה מרתף -3", "2026-04-01")):
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,'46',?,?,?)", (name, st, st))
            d.commit()
            self.assertEqual(A.site_floors(1)["46"]["next"], "b3")
            codes = [c for p in A.next_processes(1) for c in p["codes"]]
            self.assertEqual(codes, ["02.02.01.002"])
        h = self.login("sup@test").get("/sites/1/money").get_data(as_text=True)
        self.assertIn("הבאה: מרתף", h)


class EmptyMoneyPageTests(AppTestCase):
    def test_no_invoices_yet(self):
        h = self.login("sup@test").get("/sites/1/money").get_data(as_text=True)
        self.assertIn("עוד לא נקלטו חשבונות", h)
        self.assertIn('href="/sites/1/payments#upload"', h)

    def test_invoice_with_no_schedule(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-11')")
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) VALUES (1,1,'01','עבודות שלד','קומה 1',40,1000)")
            d.commit()
        h = self.login("sup@test").get("/sites/1/money").get_data(as_text=True)
        self.assertIn("<h1>ביצוע וכסף</h1>", h)
        self.assertIn("אין לוח זמנים לאתר", h)
        self.assertIn("פרק אחד בחשבון מחכה לאישור", h)


if __name__ == "__main__":
    unittest.main()

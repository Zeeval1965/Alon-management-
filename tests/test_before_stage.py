"""Decisions and information come up one stage before the work, per building, from the home page into the one index
(the user's pick, 1.1.2027)."""
from test_app import AppTestCase
import app as A
import before_stage as B
from test_floor_link import add_task, two_buildings
A.app.config["WTF_CSRF_ENABLED"] = False

URL = "/sites/1/recipients"


class BeforeStage(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            two_buildings(d)
            for n in range(3):  # electricity under way in both buildings, tiling not started
                for code, ch, pct in (("08.01.01.001", "עבודות חשמל", [10, 20, 30]), ("10.01.01.001", "עבודות ריצוף וחיפוי", [0, 0, 0])):
                    d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                              "VALUES (1,?,?,?,'עבודות',?,100,?)", (n + 1, code, ch, pct[n], pct[n]))
            for ch in ("עבודות חשמל", "עבודות ריצוף וחיפוי"):
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            self.near = add_task(d, "ברזל תקרת קומה 2 בבניין 44", "החלטה")
            self.far = add_task(d, "ברזל קומה 6 בבניין 44", "לידיעה")
            self.bare = add_task(d, "סיכום בנושא ברזל ובטון", "לידיעה")
            self.power = add_task(d, "מיקום לוח חשמל בבניין 46", "החלטה", "חשמל")
            self.loose = add_task(d, "סוג שקעים שנבחר", "לידיעה", "חשמל")
            self.open = add_task(d, "להזמין גופי תאורה בבניין 44", "פתוחה", "חשמל")
            d.commit()

    def items(self, who="sup@test"):
        with A.app.test_request_context():
            me = A.db().execute("SELECT * FROM contacts WHERE email=?", (who,)).fetchone()
            return B.items(1, me)

    def post(self, tid, who="sup@test", **data):
        return self.login(who).post(f"/tasks/{tid}/stage", data=dict(data, next=URL + "?stage=now"))

    def page(self, url, who="sup@test"):
        return self.login(who).get(url).get_data(as_text=True)

    def when(self, tid):
        return self.items()[tid]["when"]

    def test_each_item_by_its_building_and_floor(self):
        i = self.items()
        self.assertEqual({k: i[k]["when"] for k in i}, {self.near: "now", self.far: "other", self.bare: "unset",
                                                       self.power: "now", self.loose: "now"})
        self.assertEqual((i[self.near]["b"], i[self.power]["b"], i[self.loose]["b"]), ("44", "46", ""))

    def test_no_invoices_nothing_comes_up(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM invoices"); A.db().execute("DELETE FROM invoice_items"); A.db().commit()
        self.assertEqual(self.items(), {})
        self.assertNotIn("stage=now", self.page("/sites/1/today"))

    def test_home_line_opens_the_filtered_index(self):
        h = self.page("/sites/1/today")
        for b in ("44", "46", "none"):
            self.assertIn(f"{URL}?stage=now&amp;b={b}", h)
        h = self.page(URL + "?stage=now&b=44")
        self.assertIn("ברזל תקרת קומה 2", h)
        for no in ("ברזל קומה 6", "לוח חשמל", "סוג שקעים", "להזמין גופי"):
            self.assertNotIn(no, h)

    def test_the_index_itself_is_unchanged(self):
        h = self.page(URL)
        for t in ("ברזל תקרת קומה 2", "ברזל קומה 6", "לוח חשמל", "סוג שקעים"):
            self.assertIn(t, h)
        self.assertNotIn(f"/tasks/{self.near}/stage", h)

    def test_handled_leaves_the_stage_and_returns(self):
        for act in ("handled", "never"):
            self.post(self.near, act=act)
            self.assertEqual(self.when(self.near), "done")
            self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.near,)), "החלטה")
            self.assertIn("ברזל תקרת קומה 2", self.page(URL))
            self.assertIn("ברזל תקרת קומה 2", self.page(URL + "?stage=done"))
            self.post(self.near, act="back")
            self.assertEqual(self.when(self.near), "now")

    def test_a_task_is_opened_once_and_nobody_is_written_to(self):
        who = self.db_val("SELECT id FROM contacts WHERE email='cons@test'")
        mails = self.db_val("SELECT COUNT(*) FROM outbox")
        n = self.db_val("SELECT COUNT(*) FROM tasks")
        for _ in range(2):
            self.post(self.near, act="task", text="לבדוק ברזל", contact=who, date="2027-01-10")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks"), n + 1)
        new = self.db_val("SELECT new_task_id FROM stage_marks WHERE task_id=?", (self.near,))
        self.assertEqual(self.db_val("SELECT status||target_date FROM tasks WHERE id=?", (new,)), "פתוחה2027-01-10")
        self.assertEqual(self.db_val("SELECT contact_id FROM task_assignments WHERE task_id=?", (new,)), who)
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.near,)), "החלטה")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM outbox"), mails)
        self.assertIn("נפתחה מתוך", self.page(f"/tasks/{new}"))
        self.assertIn("נפתחה ממנו משימה", self.page(f"/tasks/{self.near}"))

    def test_wrong_input_is_refused(self):
        for data in ({"act": "x"}, {"act": "task", "text": ""}, {"act": "task", "text": "א", "date": "מחר"},
                     {"act": "task", "text": "א", "contact": 9999}, {"act": "move", "building": "99", "trade": "שלד ובטון"}):
            self.assertEqual(self.post(self.near, **data).status_code, 400, data)
        self.assertEqual(self.post(self.open, act="handled").status_code, 400)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM stage_marks"), 0)

    def test_moving_to_another_stage(self):
        self.post(self.bare, act="move", building="44", trade="שלד ובטון", floor="")
        self.assertEqual(self.when(self.bare), "unset")  # the skeleton needs a floor
        self.post(self.bare, act="move", building="44", trade="שלד ובטון", floor="f2")
        self.assertEqual(self.when(self.bare), "now")
        self.post(self.bare, act="move", building="44", trade="שלד ובטון", floor="g")
        self.assertEqual(self.when(self.bare), "other")

    def test_only_who_manages_tasks_answers(self):
        for who in ("cons@test", "owner@test"):
            self.assertEqual(self.post(self.near, who, act="handled").status_code, 403, who)
            self.assertNotIn(f"/tasks/{self.near}/stage", self.page(URL + "?stage=now", who))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM stage_marks"), 0)

    def test_finishes_wait_for_an_apartment_floor(self):
        with A.app.app_context():
            t = add_task(A.db(), "גוון אריחים בבניין 44", "החלטה", "ריצוף")
            A.db().commit()
        was = A.next_processes
        self.addCleanup(setattr, A, "next_processes", was)
        A.next_processes = lambda *a, **k: was(*a, **k) + [{"codes": {"10.01.01.001"}}]  # the schedule brings the tiling next
        self.assertEqual(self.when(t), "later")
        with A.app.app_context():
            A.db().execute("UPDATE invoice_items SET pct=100, cum=100 WHERE code='02.01.01.003' AND invoice_no=3"); A.db().commit()
        self.assertEqual(self.when(t), "now")

    def test_a_near_floor_counts_whatever_the_trade(self):
        with A.app.app_context():
            t = add_task(A.db(), "מיקום ארון כיבוי אש קומה 2 בבניין 44", "החלטה", "כיבוי אש")
            A.db().commit()
        self.assertEqual(self.when(t), "now")

    def test_wording_names_the_one_kept_building(self):
        floors = {"44": {"kept": False}, "46": {"kept": True}}
        t, none = {"text": "דלתות בבית העמודים", "topic": ""}, {"building": "", "by": "text", "floors": []}
        self.assertEqual(B.building_of(t, none, floors, "בית העמודים"), ("46", True))
        self.assertEqual(B.building_of(t, dict(none, building="44"), floors, "בית העמודים"), ("44", False))
        self.assertEqual(B.building_of({"text": "דלתות", "topic": ""}, none, floors, "בית העמודים"), ("", False))
        floors["44"]["kept"] = True
        self.assertEqual(B.building_of(t, none, floors, "בית העמודים"), ("", False))

    def test_chapters_that_start_together_have_one_order(self):
        """The order came from a set, so what is 'next' changed from one start of the server to the other."""
        import datetime as dt
        was = A.chapter_schedule
        self.addCleanup(setattr, A, "chapter_schedule", was)
        day = [(dt.date(2026, 9, 1), dt.date(2026, 12, 1))]
        for order in (("עבודות חשמל", "עבודות ריצוף וחיפוי"), ("עבודות ריצוף וחיפוי", "עבודות חשמל")):
            A.chapter_schedule = lambda site, hist: {ch: day for ch in order}
            with A.app.app_context():
                self.assertEqual([r["chapter"] for r in A.plan_vs_paid(1)["rows"]], ["עבודות חשמל", "עבודות ריצוף וחיפוי"])

    def test_an_unpaid_chapter_in_between_does_not_hide_the_next_one(self):
        """Electricity (paid) and HVAC (not paid) start on one day and the doors after them: HVAC and the doors are both next."""
        import datetime as dt
        row = lambda ch, paid, day: {"chapter": ch, "label": ch, "paid": paid, "plan": 0, "start": dt.date(2026, 11, day)}
        with A.app.app_context():
            p = {"rows": [row("חשמל", 30, 1), row("מיזוג", 0, 1), row("דלתות", 0, 9), row("גינון", 0, 20)]}
            fc = {"state": {}, "topic_codes": {}}
            got = [x["title"] for x in A.next_processes(1, pvp=p, fc=fc, shown=None)]
        self.assertEqual([x for x in got if x in ("מיזוג", "דלתות", "גינון")], ["מיזוג", "דלתות"])

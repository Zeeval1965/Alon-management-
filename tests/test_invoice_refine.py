"""After an invoice is taken in: one page with the questions it raises, the suggestion already chosen, beside what
changed since the month before (option ב, approved 21.12.2026)."""
import io
from unittest import mock
import invoice_reader as R
from test_app import AppTestCase
from test_floor_link import two_buildings
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

URL = "/sites/1/payments/refine"
GYPSUM, METAL, LIFT = "עבודות מתועשות", "מסגרות אומן", "מעליות"


def extra_items(d):
    items = {"14.01.01.001": (GYPSUM, "קירות גבס בדירות", [0, 0, 4]), "04.01.01.011": (METAL, "משקופים עיוורים", [0, 0, 20]),
             "17.01.01.001": (LIFT, "מעלית נוסעים", [0, 0, 30]), "18.01.01.001": ("מסירות ואישורים", "טופס 4", [0, 0, 0])}
    for code, (ch, desc, pct) in items.items():
        for n in range(3):
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                      "VALUES (1,?,?,?,?,?,1000,?)", (n + 1, code, ch, desc, pct[n], pct[n] * 10))
    for ch in {v[0] for v in items.values()}:
        d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
    for name, st, fn in (("קירות ותקרה קומה 1", "2026-09-01", "2026-12-31"), ("עבודות גבס תקרות קומה 1", "2027-01-01", "2027-02-01"),
                         ("סגירת תקרת גבס קומה 2", "2027-02-01", "2027-03-01"), ("הרכבת מסגרות קומה 1", "2027-01-01", "2027-03-01"),
                         ("התקנת מעליות", "2027-05-01", "2027-07-01")):
        for b in ("44", "46"):
            d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,?,?,?,?)", (b, name, st, fn))


class InvoiceRefine(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            two_buildings(A.db())
            extra_items(A.db())
            A.db().commit()

    def questions(self):
        with A.app.app_context():
            return {q["key"]: q for q in A.refine_questions(1, A.approved_history(1))}

    def answer(self, client, **by_key):
        """Send the page as it opens (the suggestions), but for the answers given by key."""
        with A.app.app_context():
            qs = A.refine_questions(1, A.approved_history(1))
        data = {"invoice": 3}
        for i, q in enumerate(qs):
            data[f"k{i}"], data[f"q{i}"] = q["key"], by_key.get(q["key"], q["value"])
            if data[f"q{i}"] == "__other":
                data[f"o{i}"] = by_key["other"]
        return client.post(URL, data=data)

    def test_the_questions_and_their_suggestions(self):
        q = self.questions()
        self.assertEqual({k: v["kind"] for k, v in q.items()}, {
            GYPSUM: "link", "02.01.01.003": "jump", "02.02.01.003": "jump", "04.01.01.011": "adv", "17.01.01.001": "adv"})
        self.assertEqual(q[GYPSUM]["value"], "גבס")  # by its items' wording; nothing paid for handovers: not asked
        self.assertEqual((q["02.01.01.003"]["value"], q["04.01.01.011"]["value"]), ("ok", "work"))
        self.assertEqual(q["17.01.01.001"]["value"], "adv")  # elevators are paid an advance

    def test_a_chapter_of_mixed_extras_gets_no_guess(self):
        with A.app.app_context():
            items = [{"desc": "מפריד שומן", "amount": 30}, {"desc": "מסגרות לחריג", "amount": 20}]
            self.assertEqual(A.suggest_schedule_word(1, items), "")
            self.assertEqual(A.suggest_schedule_word(1, items[1:]), "מסגרות")

    def test_approve_all_takes_the_suggestions(self):
        c = self.login("sup@test")
        html = c.get(URL).get_data(as_text=True)
        self.assertIn("5 שאלות לדיוק", html)
        self.assertIn("מה השתנה מהחודש הקודם", html)
        self.assertEqual(html.count(" checked"), 5)
        self.assertIn("מחכה לדיוק", c.get("/sites/1/today").get_data(as_text=True))
        r = self.answer(c)
        self.assertEqual((r.status_code, r.location), (302, "/sites/1/today"))
        with A.app.app_context():
            hist = A.approved_history(1)
            self.assertEqual(len(A.chapter_schedule(1, hist)[GYPSUM]), 4)
            self.assertEqual(A.advance_pcts(1), {"04.01.01.011": 0, "17.01.01.001": 30})
            self.assertIsNone(A.refine_waiting(1))
            self.assertEqual(dict(A.site_floors(1)["44"]["floors"])["f1"], 80)
        self.assertNotIn("מחכה לדיוק", c.get("/sites/1/today").get_data(as_text=True))
        html = c.get(URL).get_data(as_text=True)  # the answers stay, and may be changed
        self.assertIn("אפשר לשנות תשובה", html)
        self.assertEqual(html.count(" checked"), 5)

    def test_other_answers(self):
        c = self.login("sup@test")
        self.answer(c, **{GYPSUM: "", "02.01.01.003": "hold", "17.01.01.001": "work"})
        with A.app.app_context():
            self.assertNotIn(GYPSUM, A.chapter_schedule(1, A.approved_history(1)))
            self.assertEqual(dict(A.site_floors(1)["44"]["floors"])["f1"], 0)
            # the next invoice decides again
            two = A.db().execute("SELECT code, chapter, description, pct, amount, cum FROM invoice_items WHERE invoice_no=3").fetchall()
            A.db().execute("INSERT INTO invoices(site_id, invoice_no, month, file_name, created_at) VALUES (1,4,'2026-12','x','x')")
            for r in two:
                A.db().execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                               "VALUES (1,4,?,?,?,?,?,?)", tuple(r))
            A.db().commit()
            self.assertEqual(dict(A.site_floors(1)["44"]["floors"])["f1"], 80)
            self.assertEqual(A.refine_waiting(1), (4, "12/2026"))
        self.assertEqual(self.questions(), {})  # 'not in the schedule' is not asked again

    def test_another_activity_and_changing_back(self):
        c = self.login("sup@test")
        self.answer(c, **{GYPSUM: "__other", "other": "trade:מסגרות", "02.01.01.003": "hold"})
        with A.app.app_context():
            self.assertEqual(len(A.chapter_schedule(1, A.approved_history(1))[GYPSUM]), 2)
        q = self.questions()
        self.assertTrue(q[GYPSUM]["other"])
        self.assertEqual(q["02.01.01.003"]["value"], "hold")
        self.answer(c, **{GYPSUM: "גבס", "02.01.01.003": "ok"})
        with A.app.app_context():
            self.assertEqual(dict(A.site_floors(1)["44"]["floors"])["f1"], 80)
        self.assertEqual(self.answer(c, **{GYPSUM: "__other", "other": "אין כזה"}).status_code, 400)

    def test_a_skeleton_chapter_follows_the_skeleton_in_the_schedule(self):
        ch = "שלד מעל הקרקע"
        with A.app.app_context():
            d = A.db()
            for n in range(3):
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                          "VALUES (1,?,'01.02.2.030',?,'רצפה ק\"א',?,1000,0)", (n + 1, ch, n * 20))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) "
                      "VALUES (1,'14',?,'2026-07-08','2026-07-22')", ("שלד קומה א': עמודים",))
            d.commit()
            self.assertIn((A.dt.date(2026, 7, 8), A.dt.date(2026, 7, 22)), A.chapter_schedule(1, A.approved_history(1))[ch])
        self.assertNotIn(ch, self.questions())  # linked by its name: nothing to ask
        with A.app.app_context():  # answered 'not in the schedule' before: the skeleton is offered, and can be taken
            A.db().execute("INSERT INTO chapter_schedule_links(site_id, chapter, link, invoice_no) VALUES (1,?,'',3)", (ch,))
            A.db().commit()
        q = self.questions()[ch]
        self.assertEqual((q["opts"][0]["v"], q["value"]), ("trade:שלד", ""))
        self.assertEqual(self.answer(self.login("sup@test"), **{ch: "trade:שלד"}).status_code, 302)
        with A.app.app_context():
            self.assertIn(ch, A.chapter_schedule(1, A.approved_history(1)))

    def test_an_old_page_does_not_answer_a_new_invoice(self):
        c = self.login("sup@test")
        r = c.post(URL, data={"invoice": 2, "k0": GYPSUM, "q0": ""})
        self.assertEqual(r.location, URL)
        with A.app.app_context():
            self.assertEqual(A.refine_waiting(1), (3, "11/2026"))

    def test_the_page_opens_after_the_upload(self):
        def upload(no, month, chapter):
            inv = {"no": no, "month": month, "items": [{"code": "02.01.01.004", "chapter": chapter, "description": "קומה 2",
                                                                "pct": 5, "amount": 100, "cum": 5}]}
            with mock.patch.object(R, "read_invoice", return_value=inv):
                return c.post("/sites/1/payments", data={"files": [(io.BytesIO(b"%PDF x"), "x.pdf")]}, content_type="multipart/form-data")
        c = self.login("sup@test")
        self.assertEqual(upload(4, "2026-12", "עבודות בטון התבור 44").location, URL)
        # a chapter not seen before is approved first, and the page opens after the approval
        self.assertEqual(upload(5, "2027-01", "פרק חדש").location, "/sites/1/payments")
        self.assertEqual(c.post("/sites/1/payments", data={"action": "approve_chapters"}).location, URL)

    def test_only_the_supervisor(self):
        for who in ("cons@test", "owner@test"):
            c = self.login(who)
            self.assertEqual((c.get(URL).status_code, c.post(URL, data={"invoice": 3}).status_code), (403, 403), who)

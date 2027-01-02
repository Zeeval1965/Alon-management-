"""The monthly report for the developers: opens after the month's invoice, a draft until the supervisor approves it, Hebrew and English."""
import datetime as dt
import io
import json
from unittest import mock

from pypdf import PdfReader

from test_app import A
from test_floor_pace import FloorPaceTests as _Base

R = A.dev_report
URL = "/sites/1/developer-report"


class DevReportTests(_Base):
    # only the data of the skeleton tests is wanted here, not the tests themselves
    for _n in [n for n in dir(_Base) if n.startswith("test_")]:
        locals()[_n] = None
    del _n

    def setUp(self):
        super().setUp()
        self.sql("UPDATE invoices SET contract_cum=1320, extras_cum=500, index_cum=100, pay_cum=1800, pay_month=300 WHERE site_id=1")
        self.sup = self.login("sup@test")

    def sql(self, q, *args):
        with A.app.app_context():
            A.db().execute(q, args)
            A.db().commit()

    def page(self, c=None, q=""):
        return (c or self.sup).get(URL + q).get_data(as_text=True)

    def write(self, c=None, **more):
        form = {"month": "2026-10", "do": "draft", "lead": "השלד מאחר.", "title_0": "איטום", "text_0": "האיטום בגג התעכב", "next_0": "יציקת רצפה", "when_0": "20.01", **more}
        return (c or self.sup).post(URL, data=form, follow_redirects=True).get_data(as_text=True)

    def seen(self):
        return self.db_val("SELECT saved_at FROM dev_reports")

    def approve(self, c=None, **more):
        return (c or self.sup).post(URL, data={"month": "2026-10", "do": "approve", "seen": self.seen(), **more}, follow_redirects=True)

    def english(self, **more):
        return self.sup.post(URL, data={"month": "2026-10", "do": "english", "en_site": "Hillel HaZaken 14", "en_lead": "The structure is late.", "en_title_0": "Waterproofing",
                                        "en_text_0": "Roof waterproofing was delayed", "en_next_0": "Slab casting", **more}, follow_redirects=True).get_data(as_text=True)

    def pdf(self, c=None, lang="he"):
        return (c or self.sup).get(f"{URL}.pdf?month=2026-10&lang={lang}")

    def text(self, lang="en"):
        pages = PdfReader(io.BytesIO(self.pdf(lang=lang).data)).pages
        self.assertEqual(len(pages), 1)
        return " ".join(pages[0].extract_text().split())

    def test_opens_only_after_the_invoice(self):
        self.assertIn("דוח", self.page())
        self.assertIn("הדוח של נובמבר 2026 ייפתח אחרי קליטת החשבון שלו", self.page())
        self.assertEqual(self.sup.get(URL + "?month=2026-11").status_code, 404)
        self.assertEqual(self.sup.post(URL, data={"month": "2026-11", "do": "draft"}).status_code, 404)
        self.sql("DELETE FROM invoice_chapters")  # taken in, its chapters not approved yet
        self.assertIn("נשאר לאשר את הפרקים", self.page())
        self.assertEqual(self.sup.post(URL, data={"month": "2026-10", "do": "draft"}).status_code, 404)
        self.sql("DELETE FROM invoice_items")
        self.sql("DELETE FROM invoices")
        self.assertIn("אחרי קליטת החשבון הראשון", self.page())
        self.assertEqual(self.sup.post(URL, data={"do": "draft"}).status_code, 400)

    def test_nobody_else_sees_it_before_the_approval(self):
        self.sql("INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) SELECT 'pm@test','pm','',password_hash,0 FROM contacts WHERE email='sup@test'")
        self.sql("INSERT INTO memberships(site_id, contact_id, site_role) SELECT 1,id,? FROM contacts WHERE email='pm@test'", A.PM_DEV)
        pm = self.login("pm@test")
        self.write()
        self.assertIn("עוד אין דוח מאושר", self.page(pm))
        self.assertEqual(self.pdf(pm).status_code, 404)
        self.assertEqual(self.approve(pm).status_code, 403)
        self.assertEqual(pm.post(URL, data={"month": "2026-10", "do": "draft"}).status_code, 403)
        self.assertIn("אושר", self.approve().get_data(as_text=True))
        self.assertIn("אוקטובר 2026", self.page(pm))
        self.assertEqual(self.pdf(pm).status_code, 200)
        self.assertEqual(self.pdf(pm, "en").status_code, 404)
        for who in ("owner@test", "cons@test"):
            self.assertEqual(self.login(who).get(URL).status_code, 403)
            self.assertEqual(self.pdf(self.login(who)).status_code, 403)

    def test_only_a_supervisor_approves_even_when_others_may_write(self):
        self.sql("INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) SELECT 'pm@test','pm','',password_hash,0 FROM contacts WHERE email='sup@test'")
        self.sql("INSERT INTO memberships(site_id, contact_id, site_role) SELECT 1,id,? FROM contacts WHERE email='pm@test'", A.PM_DEV)
        self.sql("INSERT OR REPLACE INTO app_settings(key, value) VALUES ('role_caps', ?)", json.dumps({A.PM_DEV: {"money_edit": 1, "money": 1}}))
        pm = self.login("pm@test")
        self.assertIn("מחכה לאישור המפקח", self.write(pm))
        self.assertEqual(self.approve(pm).status_code, 403)
        self.assertIsNone(self.db_val("SELECT approved_at FROM dev_reports"))

    def test_a_change_after_the_approval_needs_another(self):
        self.write()
        self.approve()
        self.assertIn("נשאר כמו שהוא", self.write())
        self.assertTrue(self.db_val("SELECT approved_at FROM dev_reports"))
        self.assertIn("צריך אישור מחדש", self.write(text_0="אחר"))
        self.assertIsNone(self.db_val("SELECT approved_at FROM dev_reports"))
        self.approve()
        self.english(en_text_0="Other")
        self.assertIsNone(self.db_val("SELECT approved_at FROM dev_reports"))

    def test_what_is_approved_is_what_was_read(self):
        self.write()
        old = self.seen()
        self.write(text_0="אחר")
        self.assertIn("השתנה מאז שהדף נפתח", self.approve(seen=old).get_data(as_text=True))
        self.sql("UPDATE invoices SET pay_cum=1900")
        self.assertIn("המספרים השתנו", self.approve().get_data(as_text=True))
        self.assertIsNone(self.db_val("SELECT approved_at FROM dev_reports"))

    def test_an_approved_month_stays_as_it_was(self):
        self.write()
        self.approve()
        before = self.text("he")
        self.sql("INSERT INTO invoices(site_id, invoice_no, month, pay_cum) VALUES (1,21,'2026-11',9999)")
        self.sql("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) SELECT 1,21,code,chapter,description,100,amount FROM invoice_items")
        self.assertIn("נובמבר 2026", self.page())
        self.assertEqual(self.text("he"), before)
        self.assertEqual(self.sup.get(URL + "?month=2026-10").status_code, 200)

    def test_open_tasks_are_offered_and_the_developers_own_go_to_the_ask(self):
        for topic, text, status, day in (("איטום", "הקבלן דורש תוספת תשלום על האיטום", "פתוחה", "2020-01-01"), ("חשמל", "להשלים מפרט", "פתוחה", None),
                                         ("גבס", "הושלם מזמן", "הושלמה", None), ("מיזוג", "לבחור יחידות מיזוג", "פתוחה", None),
                                         ("יציקה", "יציקת הרצפה", "פתוחה", (dt.date.today() + dt.timedelta(days=9)).isoformat())):
            self.sql("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date) VALUES (1,?,?,?,?,?)", topic, topic, text, status, day)
        self.sql("INSERT INTO task_assignments(task_id, contact_id) SELECT t.id, c.id FROM tasks t, contacts c WHERE t.topic='מיזוג' AND c.email='owner@test'")
        with A.app.test_request_context():
            p = R.proposals(1)
        self.assertEqual(p["items"][0]["title"], "איטום")  # late and about money
        self.assertNotIn("הושלם מזמן", str(p))
        self.assertIn("יציקת הרצפה", [x["text"] for x in p["next"]])
        self.assertEqual(p["ask"], "לבחור יחידות מיזוג.")
        self.assertIn("הקבלן דורש תוספת תשלום על האיטום", self.page())

    def test_english_page(self):
        self.write()
        self.assertEqual(self.pdf(lang="en").status_code, 404)
        self.assertIn("האנגלית נשמרה", self.english())
        t = self.text()
        for x in ("Hillel HaZaken 14", "Draft", "Waterproofing", "20 Jan", "₪1,800", "after invoice no. 20", "Structure delay", "Delivery date", "13 May 2028", "Floor 1"):
            self.assertIn(x, t)
        self.assertFalse(R.en.HEBREW.search(t), t)
        self.approve()
        self.assertNotIn("Draft", self.text())
        # the Hebrew changed: the English page waits for a new translation, and shows the old one for reference
        self.write(text_0="האיטום בגג הושלם")
        self.assertEqual(self.pdf(lang="en").status_code, 404)
        self.assertIn("העברית השתנתה", self.page())
        self.assertIn("Roof waterproofing was delayed", self.page())

    def test_the_apps_own_sentences_need_no_translation(self):
        with A.app.test_request_context():
            f = R.facts(1, dt.date(2027, 1, 1))
        self.assertEqual(f["lead"]["en"][:46], "The structure is about 6 months behind schedul")
        self.assertIn("Floor 1 slab was due by 7 July 2026", f["note"]["en"])
        self.assertFalse(R.en.HEBREW.search(json.dumps(R.pick(f, "en"), ensure_ascii=False)))

    def test_automatic_translation(self):
        self.write()
        with mock.patch.object(R.en, "translate", side_effect=lambda ts: {t: f"EN {i}" for i, t in enumerate(ts)}) as tr:
            self.sup.post(URL, data={"month": "2026-10", "do": "translate", "en_title_0": "Waterproofing"})
        self.assertNotIn("איטום", tr.call_args[0][0])  # what was typed stays
        self.assertIn("Waterproofing", self.text())
        with mock.patch.object(R.en, "translate", side_effect=R.en.Unavailable("x")):
            self.write(text_0="חדש")
            out = self.sup.post(URL, data={"month": "2026-10", "do": "translate"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("התרגום לא הצליח", out)

    def test_translation_call(self):
        msg = mock.Mock(stop_reason="end_turn", content=[mock.Mock(type="text", text='{"texts":[{"id":0,"english":"Roof"},{"id":7,"english":"x"}]}')])
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "k"}), mock.patch("anthropic.Anthropic") as cl:
            stream = cl.return_value.beta.messages.stream
            stream.return_value.__enter__.return_value.get_final_message.return_value = msg
            self.assertEqual(R.en.translate(["גג"]), {"גג": "Roof"})
            msg.stop_reason = "refusal"
            self.assertRaises(R.en.Unavailable, R.en.translate, ["גג"])
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}):
            self.assertRaises(R.en.Unavailable, R.en.translate, ["גג"])

    def test_one_page_or_refused(self):
        full = {"lead": "מילה " * 44, "note": "מילה " * 44, "ask": "מילה " * 60}
        for i in range(4):
            full |= {f"title_{i}": "כותרת ארוכה מאוד " * 2, f"text_{i}": f"{i} " + "מילה " * 51, f"next_{i}": "משהו צפוי " * 6, f"when_{i}": "20.01"}
        self.write(**full)
        self.text("he")  # the longest texts the form lets in still make one page
        with mock.patch.object(R.dev_report_pdf, "SCALES", ()):
            self.assertIn("ארוך מדף אחד", self.approve().get_data(as_text=True))
        self.assertIsNone(self.db_val("SELECT approved_at FROM dev_reports"))

    def test_money_page_says_where_it_stands(self):
        money = lambda: self.sup.get("/sites/1/money").get_data(as_text=True)
        self.assertIn("אפשר להפיק את הדוח של אוקטובר 2026", money())
        self.write()
        self.assertIn("מחכה לאישור מפקח", money())
        self.approve()
        self.assertIn("אוקטובר 2026: אושר", money())


del _Base

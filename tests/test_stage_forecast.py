"""Forecast from the contractor's monthly paid invoices, with the schedule used only for the order of the work
(the contract schedule is not kept up to date). Only invoices issued by a protocol's day count in the check on the
past."""
import datetime as dt
import unittest
from unittest import mock

from test_app import AppTestCase
import app as A
import invoice_reader as R
A.app.config["WTF_CSRF_ENABLED"] = False

day = lambda d: (dt.date.today() + dt.timedelta(days=d)).isoformat()


class _Page:
    def __init__(self, text):
        self.text = text

    def extract_text(self):
        return self.text


class _PDF:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class InvoiceReaderTests(unittest.TestCase):
    def test_reads_items_chapters_and_header(self):
        v = lambda t: t[::-1]  # the PDF holds Hebrew in visual order
        page = "\n".join([
            "11/2026 " + v("לתאריך") + " 17 " + v("דוח חשבון חלקי מספר"),
            "514,000.00 4,112,000.00 80.00 70.00 5,140,000.00 1.00 " + v("עבודות חפירה") + " 01.01.01.001",
            "514,000.00 4,112,000.00 0.00 5,140,000.00 " + v("עבודות חפירה"),
            "813,148.00 813,148.00 80.00 0.00 1,016,435.00 1.00 1 " + v("קומה") + " 02.01.01.006",
            "0.00 0.00 0.00 0.00 1,016,435.00 1.00 2 " + v("קומה") + " 02.01.01.007",
            "813,148.00 8,327,508.00 0.00 13,504,066.00 44 " + v("עבודות בטון התבור"),
        ])
        with mock.patch.object(R.pdfplumber, "open", return_value=_PDF([_Page(page)])):
            r = R.read_invoice(b"x")
        self.assertEqual((r["no"], r["month"]), (17, "2026-11"))
        self.assertEqual([i["code"] for i in r["items"]], ["01.01.01.001", "02.01.01.006", "02.01.01.007"])
        self.assertEqual(r["items"][1]["description"], "קומה 1")
        self.assertEqual(r["items"][1]["chapter"], "עבודות בטון התבור 44")
        self.assertEqual((r["items"][1]["pct"], r["items"][1]["prev"], r["items"][1]["amount"]), (80, 0, 1016435))

    def test_price_index_linkage_is_read_apart_from_retention(self):
        v = lambda t: t[::-1]
        page = "\n".join([
            "10/2026 " + v("לתאריך") + " 20 " + v("דוח חשבון חלקי מספר"),
            "12,548,021.00 13,294,311.00 746,290.00 " + v("סכום לחישוב התייקרויות"),
            "13,426,883.77 14,245,557.18 818,673.41 " + v("סכום כולל התייקרויות"),
            "13,817,563.58 14,615,770.16 798,206.58 " + v('סכום לתשלום ללא מע"מ'),
            "514,000.00 4,112,000.00 80.00 70.00 5,140,000.00 1.00 " + v("עבודות חפירה") + " 01.01.01.001",
        ])
        with mock.patch.object(R.pdfplumber, "open", return_value=_PDF([_Page(page)])):
            tot = R.read_invoice(b"x")["totals"]
        self.assertEqual(tot["index"], {"prev": 878862.77, "cum": 951246.18, "month": 72383.41})
        self.assertEqual(tot["pay"]["cum"], 14615770.16)

    def test_other_code_shapes_extra_works_and_references(self):
        v = lambda t: t[::-1]
        page = "\n".join([
            "10/2026 " + v("לתאריך") + " 20 " + v("דוח חשבון חלקי מספר"),
            "12,498,710.00 13,195,000.00 + 696,290.00 " + v("סעיפי חוזה"),
            "49,311.00 99,311.00 + 50,000.00 " + v("חריג במחיר חוזה"),
            "0.00 812,000.00 100.00 100.00 812,000.00 2.00 " + v("ביצוע קורת ראש") + " 01.02.1.030",
            "0.00 812,000.00 0.00 812,000.00 " + v("דיפון חפירה"),
            "0.00 49,311.00 100.00 1.00 0.00 49,311.00 " + v("ח תוספת בטון") + " 01.18.1.130",
            "50,000.00 50,000.00 100.00 1.00 0.00 50,000.00 " + v("ח השבת קיזוז") + " 01.18.1.130",
            v("כנגד סעיף קטן") + " 01.18.1.130",
            "01.18.1.130 " + v("כנגד סעיף קטן"),
            "50,000.00 99,311.00 0.00 0.00 " + v("עבודות נוספות"),
        ])
        with mock.patch.object(R.pdfplumber, "open", return_value=_PDF([_Page(page)])):
            r = R.read_invoice(b"x")
        self.assertEqual([i["code"] for i in r["items"]], ["01.02.1.030", "01.18.1.130ח", "01.18.1.130ח#2"])
        self.assertEqual([i["chapter"] for i in r["items"]], ["דיפון חפירה", "עבודות נוספות", "עבודות נוספות"])
        self.assertEqual(r["totals"]["contract"]["cum"] + r["totals"]["חריג במחיר חוזה"]["cum"],
                         sum(i["cum"] for i in r["items"]) + 13195000 - 812000)

    def test_not_an_invoice(self):
        with mock.patch.object(R.pdfplumber, "open", return_value=_PDF([_Page("hello")])):
            with self.assertRaises(ValueError):
                R.read_invoice(b"x")


class PaymentForecastTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            # five monthly invoices, 01/2026 to 05/2026
            pays = {  # code: (chapter, desc, [pct per invoice])
                "02.01.01.005": ("עבודות בטון התבור 44", "קרקע", [0, 40, 100, 100, 100]),
                "02.01.01.006": ("עבודות בטון התבור 44", "קומה 1", [0, 0, 20, 60, 80]),
                "02.01.01.007": ("עבודות בטון התבור 44", "קומה 2", [0, 0, 0, 0, 0]),
                "05.01.01.001": ("אינסטלציה", "צנרת ביציקה", [10, 20, 20, 20, 20]),
                "16.01.01.001": ("הריסה", "הריסת מבנה", [50, 100, 100, 100, 100]),
            }
            for n in range(5):
                d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,?,?)", (n + 1, f"2026-0{n + 1}"))
                for code, (ch, desc, ps) in pays.items():
                    d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                              "VALUES (1,?,?,?,?,?,1000)", (n + 1, code, ch, desc, ps[n]))
            for i, name in enumerate(["קירות ותקרה קומת קרקע", "קירות ותקרה קומה 1", "קירות ותקרה קומה 2"]):
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start) VALUES (1,'44',?,?)",
                          (name, f"2027-0{i + 1}-01"))
            ms = [d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                            (day(-40 + 7 * i),)).lastrowid for i in range(5)]
            add = lambda no, topic, text: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,'פתוחה')",
                (no, topic, text)).lastrowid
            self.skel = add("s1", "שלד", "ממ\"ד קומה 2 התבור 44")
            self.plumb = add("p1", "אינסטלציה", "שרוולים בתקרה")
            self.demo = add("h1", "הריסה", "פינוי פסולת הריסה קומה 1")
            self.ground = add("g1", "שלד", "תיקון סדק בקומת קרקע 44")
            for i, m in enumerate(ms):
                for t in (self.skel, self.ground) + ((self.plumb,) if i < 2 else ()):
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,'31.12.30')", (t, m))
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,?,?)",
                      (self.plumb, ms[-1], day(0)))
            for ch in {v[0] for v in pays.values()}:
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            d.commit()

    def _state(self, when=None):
        with A.app.app_context():
            h = A.payment_history(1)
            return A.pay_state(h, A.chapter_orders(1, h), when)

    def test_state_from_invoices_and_schedule_order(self):
        st = self._state()
        self.assertEqual(st["02.01.01.005"]["state"], "done")
        self.assertEqual(st["02.01.01.006"]["state"], "now")
        self.assertEqual(st["02.01.01.007"]["state"], "next")  # floor 1 paid 80%, floor 2 is next by the schedule
        self.assertEqual(st["05.01.01.001"]["state"], "stalled")  # 20% for three invoices

    def test_only_invoices_issued_by_that_day(self):
        st = self._state("2026-04-20")  # by then only the invoices for 01-03/2026 were issued
        self.assertEqual(st["02.01.01.006"]["pct"], 20)
        self.assertEqual(st["02.01.01.007"]["state"], "")  # floor 1 not yet half paid

    def test_order_ignores_schedule_dates(self):
        # the schedule's dates are long after the invoices: only its order counts
        with A.app.app_context():
            h = A.payment_history(1)
            self.assertEqual(A.chapter_orders(1, h)["עבודות בטון התבור 44"],
                             ["02.01.01.005", "02.01.01.006", "02.01.01.007"])

    def test_topics_tied_to_chapters(self):
        with A.app.app_context():
            tasks = A.db().execute("SELECT * FROM tasks WHERE site_id=1").fetchall()
            topic_of = A.site_topics(1, tasks)
            tc = A.topic_items(topic_of, tasks, A.payment_history(1))
        self.assertIn("02.01.01.006", tc[topic_of[self.skel]])  # שלד = concrete works
        self.assertEqual(tc[topic_of[self.plumb]], ["05.01.01.001"])

    def test_board(self):
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        fc = h[h.index('id="fc-h"'):h.index('id="crit-h"')]
        self.assertIn("הבא בתור לפי החשבונות: קומה 2", fc)
        sec = h[h.index('id="stage-h"'):h.index('id="check-h"')]
        gone, paid = sec.split("כבר שולם במלואו")[0], sec.split("כבר שולם במלואו")[1]
        self.assertNotIn("שרוולים", gone)  # plumbing stalled, not being paid: not flagged as gone
        self.assertIn("תיקון סדק", paid)  # ground floor paid in full, task still open
        self.assertNotIn("ממ\"ד קומה 2", sec)
        self.assertIn("נעלמו לפני תשלום", h)
        self.assertIn("בלי החשבונות", h)

    def test_gone_while_paid(self):
        with A.app.app_context():
            A.db().execute("UPDATE invoice_items SET pct=30 WHERE code='05.01.01.001' AND invoice_no=5")
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        sec = h[h.index('id="stage-h"'):h.index('id="check-h"')]
        self.assertIn("שרוולים", sec.split("כבר שולם במלואו")[0])

    def test_no_invoices_no_change(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM invoices")
            A.db().execute("DELETE FROM invoice_items")
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True)
        self.assertNotIn('id="stage-h"', h)
        self.assertNotIn("נעלמו לפני תשלום", h)


XML = """<?xml version="1.0" encoding="UTF-8"?>
<Project xmlns="http://schemas.microsoft.com/project"><Title>x</Title><Tasks>
<Task><Name>התבור 44</Name><OutlineLevel>0</OutlineLevel><Start>2025-11-03T08:00:00</Start></Task>
<Task><Name>קירות ותקרה קומה 1</Name><OutlineLevel>2</OutlineLevel><Start>2027-05-27T08:00:00</Start><Finish>2027-07-08T17:00:00</Finish></Task>
<Task><Name>קירות ותקרה קומה 2</Name><OutlineLevel>2</OutlineLevel><Start>2027-07-09T08:00:00</Start><Finish>2027-08-20T17:00:00</Finish></Task>
</Tasks></Project>""".encode()


class PaymentsPageTests(AppTestCase):
    def _post(self, files, who="sup@test"):
        import io
        return self.login(who).post("/sites/1/payments", data={"files": [(io.BytesIO(b), n) for n, b in files]},
                                    content_type="multipart/form-data", follow_redirects=True)

    def test_managers_only(self):
        self.assertEqual(self.login("cons@test").get("/sites/1/payments").status_code, 403)
        self.assertEqual(self.login("sup@test").get("/sites/1/payments").status_code, 200)
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertLess(h.index('href="#upload"'), h.index('<form id="upload"'))  # the way to it stands at the top

    def test_done_message_is_green_and_failure_is_red(self):
        c = self.login("sup@test")
        for text, ok in (("✓ נשמר", True), ("לא נשמר", False)):
            with c.session_transaction() as s:
                s["_flashes"] = [("message", text)]
            h = c.get("/sites/1/payments").get_data(as_text=True)
            self.assertIn(f'<p class="flash{" ok" if ok else ""}">{text}</p>', h)

    def test_schedule_xml_and_invoice_taken_in(self):
        inv = {"no": 3, "month": "2026-11", "items": [
            {"code": "02.01.01.006", "chapter": "עבודות בטון התבור 44", "description": "קומה 1", "pct": 80, "amount": 10},
            {"code": "09.01.01.001", "chapter": "צבע", "description": "צבע מרתפים", "pct": 0, "amount": 10}]}
        with mock.patch.object(R, "read_invoice", return_value=inv):
            h = self._post([("44.xml", XML), ("חן 3.pdf", b"%PDF"), ("x.mpp", b"zz")]).get_data(as_text=True)
        self.assertIn("לוח זמנים בניין 44 (2 פעילויות)", h)
        self.assertIn("חשבון 3 · 11/2026 (2 סעיפים)", h)
        self.assertIn("בתור XML", h)  # the .mpp file is refused with how to save it
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM invoice_items WHERE site_id=1").fetchone()[0], 2)
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM schedule_acts WHERE site_id=1 AND building='44'"
                                            ).fetchone()[0], 2)
        with mock.patch.object(R, "read_invoice", return_value=dict(inv, items=inv["items"][:1])):
            self._post([("חן 3.pdf", b"%PDF")])  # the same invoice again replaces it
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM invoice_items WHERE site_id=1").fetchone()[0], 1)

    def test_first_invoice_chapters_wait_for_approval(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-09')")
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,2,'2026-10')")
            for no, pct, cum in ((1, 10, 100), (2, 20, 200)):
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                          "VALUES (1,?,'09.01.01.001','צבע','צבע מרתפים',?,1000,?)", (no, pct, cum))
            d.commit()
            self.assertIsNone(A.approved_history(1))  # not used in the forecast before approval
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn("אישור החלוקה לפרקים ראשיים", h)
        self.assertIn("אשר את החלוקה", h)
        self.assertNotIn("<select", h)  # no topic chosen by hand
        self.assertIn("יש לאשר את החלוקה", self.login("sup@test").get("/sites/1/supervisor-board").get_data(as_text=True))
        self.login("sup@test").post("/sites/1/payments", data={"action": "approve_chapters"})
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertNotIn("אשר את החלוקה", h)
        self.assertIn('id="chapters-h"', h)
        row = h[h.index("<b>צבע</b>"):]
        self.assertIn("1,000", row)  # contract amount
        self.assertIn("200", row)  # cumulative
        self.assertIn("20%", row)
        with A.app.app_context():
            self.assertEqual(list(A.approved_history(1)["items"]), ["09.01.01.001"])
            d = A.db()  # a later invoice brings a new chapter: only it waits
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,3,'2026-11')")
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                      "VALUES (1,3,'10.01.01.001','ריצוף','ריצוף לובי',5,500)")
            d.commit()
            self.assertEqual(A.pending_chapters(1), {"ריצוף"})
        self.assertIn("פרקים חדשים בחשבון לאישור", self.login("sup@test").get("/sites/1/payments").get_data(as_text=True))

    def test_topic_tied_by_its_tasks_wording(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-10')")
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct) "
                      "VALUES (1,1,'09.01.01.001','צבע','צבע מרתפים',20)")
            for i, text in enumerate(["לבחור גוון צבע ללובי", "דוגמת צבע בחדר מדרגות", "להזמין ידיות"]):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,'גמר',?,'פתוחה')",
                          (f"c{i}", text))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                      "VALUES (1,'x1','חשמל','לוח חשמל בצבע אדום','פתוחה')")  # one task only: not enough
            d.commit()
            tasks = d.execute("SELECT * FROM tasks WHERE site_id=1").fetchall()
            topic_of = A.site_topics(1, tasks)
            tc = A.topic_items(topic_of, tasks, A.payment_history(1))
        self.assertEqual(tc.get("גמר"), ["09.01.01.001"])
        self.assertNotIn("חשמל", tc)

    def test_schedule_reader_building_from_file_name(self):
        xml = XML.replace("התבור 44".encode(), "פרויקט".encode())
        self.assertEqual(R.read_schedule_xml(xml, "התבור 46 - לוח.xml")["building"], "46")
        with self.assertRaises(ValueError):
            R.read_schedule_xml(b"<x", "a.xml")


class InvoiceReminderTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            A.db().execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,16,'2026-10')")
            A.db().commit()

    def test_month_known_on_a_day(self):
        self.assertEqual(A.invoice_month_known("2026-12-09"), "2026-10")
        self.assertEqual(A.invoice_month_known("2026-12-10"), "2026-11")
        self.assertEqual(A.invoice_month_known("2027-01-15"), "2026-12")

    def test_late_after_the_5th_of_the_next_month(self):
        with A.app.app_context():
            self.assertIsNone(A.invoice_due(1, dt.date(2026, 12, 5)))  # the 5th itself is still on time
            self.assertIn("הקבלן צריך להגיש חשבון 11/2026 עד 05.12.26", A.invoice_alert(1, dt.date(2026, 12, 5))["title"])
            self.assertEqual(A.invoice_due(1, dt.date(2026, 12, 6)), "2026-11")
            self.assertIn("הקבלן לא הגיש חשבון 11/2026 · איחור של יום אחד", A.invoice_alert(1, dt.date(2026, 12, 6))["title"])
            self.assertIn("25 ימי איחור", A.invoice_alert(1, dt.date(2026, 12, 30))["title"])
            self.assertIsNone(A.invoice_alert(2, dt.date(2026, 12, 30)))  # a site that takes in no invoices
            new_year = A.invoice_alert(1, dt.date(2027, 1, 2))  # a new month does not hide the one still missing
            self.assertEqual([x["month"] for x in new_year["late"]], ["11/2026"])
            self.assertIn("הקבלן לא הגיש 2 חשבונות, 11/2026 עד 12/2026", A.invoice_alert(1, dt.date(2027, 1, 6))["title"])
            A.db().execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,17,'2026-11')")
            self.assertIsNone(A.invoice_alert(1, dt.date(2026, 12, 30)))

    def test_message_once_a_month_to_supervisors(self):
        with A.app.app_context():
            self.assertTrue(A.send_invoice_reminder(1, dt.date(2026, 12, 11)))
            self.assertFalse(A.send_invoice_reminder(1, dt.date(2026, 12, 12)))
            body = A.db().execute("SELECT body FROM outbox ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("החשבון של 11/2026", body)

    def test_banner_where_the_day_starts(self):
        late = {"late": [{"month": "11/2026", "due": "05.12.26"}], "title": "הקבלן לא הגיש חשבון 11/2026 · 25 ימי איחור"}
        with mock.patch.object(A, "invoice_alert", side_effect=lambda site_id, today=None: late if site_id == 1 else None):
            sup = self.login("sup@test")
            for path in ("/sites/1/today", "/sites/1/supervisor-board", "/sites/1?full=1", "/sites/1/payments"):
                self.assertIn("הקבלן לא הגיש חשבון 11/2026", sup.get(path).get_data(as_text=True), path)
            self.assertRegex(self.login("admin@test").get("/").get_data(as_text=True), "הלל הזקן 14: <span[^>]*>הקבלן לא הגיש חשבון 11/2026")
            payments = sup.get("/sites/1/payments").get_data(as_text=True)
            self.assertIn("הקבלן לא הגיש עד 05.12.26</td>", payments)
            self.assertNotIn("✓ אין חודש חסר", payments)
            self.assertNotIn("הקבלן לא הגיש", self.login("cons@test").get("/sites/1?full=1").get_data(as_text=True))

    def test_opening_the_screens_sends_nothing(self):
        n = self.db_val("SELECT COUNT(*) FROM outbox")
        for path in ("/", "/sites/1/today", "/sites/1/payments"):
            self.login("admin@test").get(path)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM outbox"), n)


class InvoiceCheckTests(AppTestCase):
    def _inv(self, no, month, cum, items):
        d = A.db()
        d.execute("INSERT INTO invoices(site_id, invoice_no, month, contract_cum) VALUES (1,?,?,?)", (no, month, cum))
        for code, pct, c in items:
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                      "VALUES (1,?,?,'פרק','סעיף',?,100,?)", (no, code, pct, c))

    def test_all_good(self):
        with A.app.app_context():
            self._inv(1, "2026-10", 30, [("a", 10, 10), ("b", 20, 20)])
            self._inv(2, "2026-11", 50, [("a", 20, 20), ("b", 30, 30)])
            A.db().commit()
            ch = A.invoice_check(1)
        self.assertTrue(ch["ok"])
        self.assertEqual(ch["grid"][0]["cells"], [15, 25])
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn("כל 2 החשבונות נקלטו", h)

    def test_issues_marked(self):
        with A.app.app_context():
            self._inv(1, "2026-09", 30, [("a", 10, 10), ("b", 20, 20)])
            self._inv(3, "2026-11", 99, [("a", 5, 5), ("b", 30, 30)])
            rows = A.invoice_check(1)["rows"]
        txt = " ".join(rows[1]["issues"])
        self.assertIn("חסר חשבון לחודש 10/2026", txt)
        self.assertIn("מספר החשבון הקודם הוא 1", txt)
        self.assertIn("1 סעיפים ירדו באחוז", txt)
        self.assertIn("סכום הסעיפים שונה מסיכום החשבון", txt)

    def test_old_upload_without_totals_asks_to_upload_again(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-10')")
            A.db().execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                           "VALUES (1,1,'a','פרק','סעיף',10,100)")
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn("1 מהם נקלטו לפני שנוספה ההשוואה לסיכום", h)
        self.assertIn("להעלות שוב להשוואה", h)


class TopicWordsTests(unittest.TestCase):
    def test_marks_and_prefixes(self):
        for t in ("השלד", "שלד/בטון", "שלד.", "עבודות שלד - 44", "ושלד"):
            self.assertIn("שלד", A._topic_words(t), t)
        self.assertNotIn("שלד", A._topic_words("שלדים"))


class ChapterRenameTests(AppTestCase):
    def test_rename_on_one_site_only(self):
        with A.app.app_context():
            d = A.db()
            for site in (1, 2):
                d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (?,1,'2026-10')", (site,))
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                          "VALUES (?,1,'19.01.01.001','תת פרק 01','מפריד שומן',10,1000)", (site,))
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (?,'תת פרק 01','x')",
                          (site,))
            d.commit()
        self.login("sup@test").post("/sites/1/payments", data={"action": "rename_chapter", "chapter": "תת פרק 01",
                                                                "name": "עבודות נוספות - חריגים"})
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn("<b>עבודות נוספות - חריגים</b>", h)
        self.assertIn("(בחשבון: תת פרק 01)", h)
        with A.app.app_context():
            self.assertEqual(A.payment_history(1)["items"]["19.01.01.001"]["label"], "עבודות נוספות - חריגים")
            self.assertEqual(A.payment_history(2)["items"]["19.01.01.001"]["label"], "תת פרק 01")
            self.assertEqual(A.pending_chapters(1), set())  # the approval stays
        self.login("sup@test").post("/sites/1/payments", data={"action": "rename_chapter", "chapter": "תת פרק 01",
                                                                "name": ""})
        self.assertIn("<b>תת פרק 01</b>", self.login("sup@test").get("/sites/1/payments").get_data(as_text=True))


class ChapterItemsTests(AppTestCase):
    def test_sub_items_listed_under_chapter(self):
        with A.app.app_context():
            d = A.db()
            for no, pct, cum in ((1, 10, 100), (2, 30, 300)):
                d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,?,?)", (no, f"2026-0{no}"))
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                          "VALUES (1,?,'09.01.01.001','צבע','צבע מרתפים',?,1000,?)", (no, pct, cum))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'צבע','x')")
            d.commit()
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn("1 תת סעיפים", h)
        sub = h[h.index("1 תת סעיפים"):]
        self.assertIn("צבע מרתפים", sub)
        self.assertIn("300", sub)
        self.assertIn("30%", sub)
        self.assertIn("בביצוע", sub)
        self.assertNotIn('c2 hot">1 בתנועה', h)


class PlanVsPaidTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            pays = {"02.01.01.001": ("עבודות בטון התבור 44", "קומה 1", [50, 100]),
                    "02.01.01.002": ("עבודות בטון התבור 44", "קומה 2", [0, 0]),
                    "05.01.01.001": ("אינסטלציה", "צנרת", [10, 20]),
                    "09.01.01.001": ("עבודות צבע", "צבע", [0, 0])}
            for n, month in ((1, "2026-01"), (2, "2026-02")):
                d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,?,?)", (n, month))
                for code, (ch, desc, ps) in pays.items():
                    d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                              "VALUES (1,?,?,?,?,?,1000)", (n, code, ch, desc, ps[n - 1]))
            for ch in {v[0] for v in pays.values()}:
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            for b, name, st, fn in (("44", "קירות ותקרה קומה 1", "2026-01-01", "2026-01-31"),
                                    ("44", "קירות ותקרה קומה 2", "2026-02-01", "2026-03-31"),
                                    ("44", "עבודות אינסטלציה קומה 1", "2026-02-01", "2026-05-31"),
                                    ("44", "צבע סופי קומה 1", "2026-06-01", "2026-06-30")):
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) "
                          "VALUES (1,?,?,?,?)", (b, name, st, fn))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'p1','צבע','דוגמת גוון','פתוחה')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'p2','צבע','גוון סופי','בוצע')")
            d.commit()

    def test_plan_and_paid_by_month(self):
        with A.app.app_context():
            pvp = A.plan_vs_paid(1)
        rows = {r["label"]: r for r in pvp["rows"]}
        self.assertEqual([r["label"] for r in pvp["rows"]], ["עבודות בטון התבור 44", "אינסטלציה", "עבודות צבע"])
        self.assertEqual(rows["עבודות בטון התבור 44"]["paid"], 50)  # floor 1 in full, floor 2 not yet
        self.assertEqual(rows["אינסטלציה"]["paid"], 20)
        self.assertEqual(pvp["month"], "2026-02")
        self.assertAlmostEqual(pvp["paid_now"], 1000 + 200)
        self.assertGreater(pvp["plan_now"], 0)
        self.assertIsNone(pvp["paid"][-1])  # no invoice yet for the months to come

    def test_lift_pit_casting_is_not_lift_work(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                      "SELECT 1, invoice_no, '12.01.01.003', 'מעליות', 'הרכבת התא', 0, 1000, 0 FROM invoices")
            d.execute("INSERT OR REPLACE INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'מעליות','x')")
            add = lambda name, st, fn: d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, "
                                                 "planned_end) VALUES (1,'44',?,?,?)", (name, st, fn))
            add("יציקת רצפה וקירות מעלית ובורות שאיבה", "2026-01-01", "2026-01-10")
            self.assertIn("מעליות", A.plan_vs_paid(1)["unlinked"])
            add("התקנת מעליות", "2027-01-01", "2027-02-01")
            row = {r["label"]: r for r in A.plan_vs_paid(1)["rows"]}["מעליות"]
        self.assertEqual((row["acts"], row["plan"]), (1, 0))

    def test_price_index_linkage_is_shown_and_not_in_the_comparison(self):
        with A.app.app_context():
            before = A.plan_vs_paid(1)["paid_now"]
        c = self.login("sup@test")
        self.assertIn("העלו שוב את החשבון הזה", c.get("/sites/1/payments").get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("UPDATE invoices SET index_cum=2769646.49, index_month=313540.58, pay_cum=43573598.20")
            A.db().commit()
            self.assertEqual(A.plan_vs_paid(1)["paid_now"], before)
        h = c.get("/sites/1/payments").get_data(as_text=True)
        for x in ("2,769,646", "313,541", "43,573,598"):
            self.assertIn(x, h)

    def test_paid_total_is_explained(self):
        """The invoice's cumulative total, less advances and chapters not in the schedule, is what is compared."""
        with A.app.app_context():
            d = A.db()
            no = d.execute("SELECT invoice_no FROM invoices ORDER BY month DESC LIMIT 1").fetchone()[0]
            d.execute("UPDATE invoice_items SET cum = amount * pct / 100")
            for code, ch, desc, amt in (("12.01.01.001", "מעליות", "הזמנת המעלית - כנגד ערבות", 700),
                                        ("15.01.01.001", "עבודות מתועשות", "לוחות", 72)):
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                          "VALUES (1,?,?,?,?,100,?,?)", (no, code, ch, desc, amt, amt))
                d.execute("INSERT OR REPLACE INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            d.commit()
            pvp = A.plan_vs_paid(1)
        b = pvp["bridge"]
        self.assertAlmostEqual(b["advance"], 700)
        self.assertAlmostEqual(b["other"], 72)
        self.assertAlmostEqual(b["total"] - b["advance"] - b["other"], pvp["paid_now"])
        h = self.login("sup@test").get("/sites/1/plan-vs-paid").get_data(as_text=True)
        self.assertIn("פחות מקדמות 700 ₪", h)
        self.assertIn("עבודות מתועשות", h)

    def test_next_processes_and_reminder(self):
        with A.app.app_context():
            procs = A.next_processes(1)
            titles = [p["title"] for p in procs]
            self.assertIn("עבודות צבע", titles)  # after plumbing, which is being paid
            paint = next(p for p in procs if p["title"] == "עבודות צבע")
            self.assertEqual([t["text"] for t in paint["tasks"]], ["דוגמת גוון"])  # closed tasks left out
            self.assertTrue(A.send_process_reminder(1, dt.date(2026, 3, 12)))
            self.assertFalse(A.send_process_reminder(1, dt.date(2026, 3, 20)))  # once a month
            self.assertFalse(A.send_process_reminder(1, dt.date(2026, 4, 5)))  # not before the 10th
        h = self.login("sup@test").get("/sites/1/plan-vs-paid").get_data(as_text=True)
        self.assertIn("התהליכים הבאים", h)
        self.assertIn("דוגמת גוון", h)
        self.assertIn("<polyline", h)
        self.assertIn("לוח זמנים מול תשלומים", self.login("sup@test").get("/sites/1/payments").get_data(as_text=True))
    def test_decisions_come_before_their_stage(self):
        """A decision of the trade (by its protocol topic or its main topic) is named with the next process."""
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, closed_at) "
                      "VALUES (1,'2026-02-01#5','ביצוע','אושר גוון צבע RAL 9010 לחדרי המדרגות','החלטה','2026-02-01')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                      "VALUES (1,'2026-02-01#6','ביצוע','אושר חריג תעליות','החלטה')")
            d.commit()
            paint = next(p for p in A.next_processes(1) if p["title"] == "עבודות צבע")
            texts = [t["text"] for t in paint["records"]]
            self.assertIn("אושר גוון צבע RAL 9010 לחדרי המדרגות", texts)
            self.assertNotIn("אושר חריג תעליות", texts)
            self.assertNotIn("אושר גוון צבע RAL 9010 לחדרי המדרגות", [t["text"] for t in paint["tasks"]])
            self.assertTrue(A.send_process_reminder(1, dt.date(2026, 3, 12)))
            body = " ".join(r[0] for r in d.execute("SELECT body FROM outbox").fetchall())
            self.assertIn("אושר גוון צבע RAL 9010", body)
        h = self.login("sup@test").get("/sites/1/plan-vs-paid").get_data(as_text=True)
        self.assertIn("לפני הביצוע, החלטות ולידיעה", h)
        self.assertIn("אושר גוון צבע RAL 9010", h)


    def test_steel_profile_is_not_aluminium(self):
        """'פרופיל' in a skeleton item or topic must not bring aluminium decisions to a concrete stage."""
        self.assertEqual(A.main_topic_guess("קונסטרוקציה הנחיות קידחים בפרופיל UPN", ""), "שלד ובטון")
        self.assertEqual(A.main_topic_guess("עבודות בטון התבור 44, קידחים בפרופיל UPN 200", ""), "שלד ובטון")
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                      "VALUES (1,'2026-02-01#7','אלומיניום','אושר גוון פרופיל החלונות','החלטה')")
            d.commit()
            paint = next(p for p in A.next_processes(1) if p["title"] == "עבודות צבע")
            self.assertNotIn("אלומיניום", paint["mains"])
            self.assertNotIn("אושר גוון פרופיל החלונות", [t["text"] for t in paint["records"]])


class SkeletonSynonymTests(unittest.TestCase):
    def test_concrete_chapter_matches_structure_words(self):
        ws = A._chapter_words("עבודות בטון התבור 44")
        for topic in ("שלד", "קונסטרוקציה", "קונסטרוקטור", "מתכנן שלד", "הקונסטרוקציה"):
            self.assertTrue(ws & A._topic_words(topic), topic)


class MonthsAheadTests(PlanVsPaidTests):
    def test_months_ahead(self):
        with A.app.app_context():
            pvp = A.plan_vs_paid(1)
        rows = {r["label"]: r for r in pvp["rows"]}
        # concrete: 50% paid by 02/2026; the schedule passes 50% during 02/2026 (34% end of Jan, 66% end of Feb)
        self.assertEqual(rows["עבודות בטון התבור 44"]["ahead"], 0)
        self.assertIsNone(rows["עבודות צבע"]["ahead"])  # nothing paid: no lead to tell
        self.assertIsNotNone(pvp["ahead"])
        h = self.login("sup@test").get("/sites/1/plan-vs-paid").get_data(as_text=True)
        self.assertEqual(pvp["ahead"], 0)
        self.assertIn("<h1>הפרויקט מתקדם לפי הלוח</h1>", h)  # the finding is the page's title
        for n, want in ((5, "מקדים את הלוח ב-5 חודשים"), (-1, "מאחר אחרי הלוח בחודש"), (2, "מקדים את הלוח בחודשיים")):
            self.assertEqual(A.plan_headline({"ahead": n}), "הפרויקט " + want)
        self.assertEqual(A.plan_headline(None), "")


class AdvanceItemsTests(unittest.TestCase):
    def test_advance_items(self):
        for d in ("מעליות נוסעים - הזמנת המעלית - כנגד ערבות", "אישור שופדרווינג", "נגרות שימור חוץ - שופ דראוינגס",
                  "נגרות שימור - תחילת ייצור כנגד ערבות בנקאית"):
            self.assertTrue(A.is_advance_item(d), d)
        for d in ("מעליות נוסעים - הרכבת התא", "קומה 1", "משקופים עיוורים"):
            self.assertFalse(A.is_advance_item(d), d)


class AdvanceMarkTests(PlanVsPaidTests):
    def test_mark_advance_changes_progress(self):
        with A.app.app_context():
            before = {r["label"]: r for r in A.plan_vs_paid(1)["rows"]}["אינסטלציה"]["paid"]
        h = self.login("sup@test").get("/sites/1/payments").get_data(as_text=True)
        self.assertIn('name="adv:05.01.01.001"', h)
        self.login("sup@test").post("/sites/1/payments", data={"action": "advances", "adv:05.01.01.001": "10"})
        with A.app.app_context():
            self.assertEqual(A.advance_pcts(1), {"05.01.01.001": 10.0})
            after = {r["label"]: r for r in A.plan_vs_paid(1)["rows"]}["אינסטלציה"]["paid"]
        self.assertEqual(before, 20)
        self.assertEqual(after, 11)  # 20% paid, the first 10% an advance: 10 of the 90 done in the field


class BuildingMapTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            pays = {"02.01.01.001": ("עבודות בטון התבור 44", "מרתף 1", 100),
                    "02.01.01.002": ("עבודות בטון התבור 44", "קרקע", 100),
                    "02.01.01.003": ("עבודות בטון התבור 44", "קומה 1", 60),
                    "02.01.01.004": ("עבודות בטון התבור 44", "קומה 2", 0),
                    "07.01.01.001": ("עבודות טייח", "טיח מרתפים", 30),
                    "07.01.01.002": ("עבודות טייח", "טיח פנים דירות", 0),
                    "06.01.01.001": ("חשמל", "הכנות ביציקות", 40),
                    "12.01.01.001": ("מעליות", "הזמנת המעלית - כנגד ערבות", 100)}
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-11')")
            for code, (ch, desc, p) in pays.items():
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                          "VALUES (1,1,?,?,?,?,1000)", (code, ch, desc, p))
            for ch in {v[0] for v in pays.values()}:
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'m1','טיח','טיח גבס במכונה','החלטה')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'m2','טיח','לבדוק אנכיות','פתוחה')")
            d.commit()

    def cells(self, bm, floor):
        f = next(f for f in bm["buildings"][0]["floors"] if f["key"] == floor)
        return {(k if k == "__skel" else bm["label"][k]): c for k, c in f["cells"].items()}

    def test_cells_by_floor_and_area(self):
        with A.app.app_context():
            bm = A.building_map(1)
        self.assertEqual([f["key"] for f in bm["buildings"][0]["floors"]], ["f2", "f1", "g", "b1"])
        self.assertNotIn("מעליות", [c["label"] for c in bm["columns"]])  # an advance only: no work on the floors
        b1, f1, f2 = self.cells(bm, "b1"), self.cells(bm, "f1"), self.cells(bm, "f2")
        self.assertEqual(b1["__skel"]["state"], "done")
        self.assertEqual((b1["עבודות טייח"]["pct"], b1["עבודות טייח"]["state"]), (30, "now"))  # basements' item
        self.assertEqual(f1["__skel"]["state"], "now")
        self.assertEqual(f1["חשמל"]["pct"], 60)  # laid in the concrete: goes with the floor's skeleton
        self.assertEqual(f1["עבודות טייח"]["pct"], 0)  # no plaster before the floor's skeleton is done
        self.assertEqual(b1["חשמל"]["state"], "next")  # the floor is ready and the trade is busy elsewhere
        self.assertEqual(f2["חשמל"]["state"], "")

    def test_area_items_count_beside_items_that_name_a_floor(self):
        """Waterproofing names two floors (ground, roof) and has basement items too: those are not dropped."""
        with A.app.app_context():
            d = A.db()
            for code, desc, p in (("03.01.01.002", "איטום קירות מרתף", 55), ("03.01.01.003", "איטום קומת קרקע", 0),
                                  ("03.01.01.004", "איטום גגות ומרפסות", 0)):
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                          "VALUES (1,1,?,'עבודות איטום',?,?,1000)", (code, desc, p))
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'עבודות איטום','x')")
            d.commit()
            bm = A.building_map(1)
        self.assertEqual(self.cells(bm, "b1")["עבודות איטום"]["pct"], 55)
        self.assertEqual(self.cells(bm, "g")["עבודות איטום"]["pct"], 0)
        self.assertNotIn("עבודות איטום", self.cells(bm, "f1"))  # no item for the apartments' floors

    def test_decisions_pinned_and_sent(self):
        with A.app.app_context():
            bm = A.building_map(1)
        self.assertEqual([r["t"]["text"] for r in bm["reminders"]["עבודות טייח"]], ["טיח גבס במכונה"])  # not the open task
        self.assertEqual(self.cells(bm, "b1")["עבודות טייח"]["pin"], "d")
        c = self.login("sup@test")
        h = c.get("/sites/1/building-map").get_data(as_text=True)
        self.assertIn("טיח גבס במכונה", h)  # the first cell under way with a decision is opened
        self.assertIn("שלח תזכורת עכשיו", h)
        r = c.post("/sites/1/building-map", data={"action": "send", "b": "44", "f": "b1", "ch": "עבודות טייח"})
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            self.assertTrue(A.db().execute("SELECT 1 FROM outbox WHERE body LIKE '%טיח גבס במכונה%'").fetchone())


    def test_led_towers_and_table_view(self):
        c = self.login("sup@test")
        h = c.get("/sites/1/building-map").get_data(as_text=True)
        self.assertIn('class="tw t-now"', h)  # a tower per trade, the busy ones lit
        self.assertIn("w-next", h)
        self.assertIn("לתצוגת טבלה", h)
        t = c.get("/sites/1/building-map?view=table").get_data(as_text=True)
        self.assertIn('class="grid"', t)
        self.assertNotIn('class="tw ', t)


class OneBuildingMapTests(AppTestCase):
    def test_invoices_without_a_schedule_open_every_page(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-11')")
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                      "VALUES (1,1,'01.02.1.010','עבודות שלד','קומה 1',40,1000)")
            d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,'עבודות שלד','x')")
            d.commit()
        c = self.login("sup@test")
        for with_schedule in (False, True):  # then a schedule that has nothing of the invoices' chapters
            if with_schedule:
                with A.app.app_context():
                    A.db().execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,'44','גינון','2026-01-01','2026-02-01')")
                    A.db().commit()
            for path in ("plan-vs-paid", "payments", "building-map", "today", "supervisor-board"):
                self.assertEqual(200, c.get(f"/sites/1/{path}").status_code, (path, with_schedule))
            self.assertIn("צריך חשבון מאושר ולוח זמנים", c.get("/sites/1/plan-vs-paid").get_data(as_text=True))
            with A.app.test_request_context():  # what the monthly reminder is written from
                self.assertIsInstance(A.next_processes(1), list)

    def test_skeleton_with_no_building_number(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-11')")
            for code, ch, desc, p in (("01.02.1.010", "עבודות שלד", "מרתף 1", 100), ("01.02.1.020", "עבודות שלד", "קרקע", 100),
                                      ("01.02.1.030", "עבודות שלד", "קומה 1", 40), ("01.07.1.010", "טיח", "טיח מרתפים", 20)):
                d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                          "VALUES (1,1,?,?,?,?,1000)", (code, ch, desc, p))
            for ch in ("עבודות שלד", "טיח"):
                d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (1,?,'x')", (ch,))
            d.commit()
            bm = A.building_map(1)
        self.assertEqual(len(bm["buildings"]), 1)
        self.assertEqual([f["key"] for f in bm["buildings"][0]["floors"]], ["f1", "g", "b1"])
        self.assertIn("הבניין", self.login("sup@test").get("/sites/1/building-map").get_data(as_text=True))


class FloorKeyTests(unittest.TestCase):
    def test_hebrew_letter_floors(self):
        self.assertEqual(A._floor_key('רצפה ק"ב'), "f2")
        self.assertEqual(A._floor_key("איטום מרפסות קומה ג'"), "f3")
        self.assertEqual(A._floor_key('עמודים וקירות ק"ק'), "g")
        self.assertEqual(A._floor_key("רצפת מרתף -2"), "b2")
        self.assertEqual(A._floor_key("קומה 4"), "f4")


class ScheduleSummaryRowTests(AppTestCase):
    def test_summary_row_not_counted_twice(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO invoices(site_id, invoice_no, month) VALUES (1,1,'2026-11')")
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount) "
                      "VALUES (1,1,'02.01.01.001','עבודות בטון התבור 44','קומה 1',50,1000)")
            for b, name, st, fn in (("44", "קירות ותקרה קומה 1", "2026-01-01", "2026-03-31"),
                                    ("44", "טפסנות תיקרה", "2026-01-01", "2026-01-31"),
                                    ("44", "זיון תיקרה ויציקה", "2026-02-01", "2026-03-31")):
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,?,?,?,?)",
                          (b, name, st, fn))
            d.commit()
            sched = A.chapter_schedule(1, A.payment_history(1))
        self.assertEqual(len(sched["עבודות בטון התבור 44"]), 2)  # the summary row over the two is left out

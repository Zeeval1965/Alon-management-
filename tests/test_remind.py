"""Reminders to responsible people (27.12.2026): the supervisor presses WhatsApp or email and the message opens ready;
the application sends nothing by itself."""
import datetime as dt
import re
from urllib.parse import unquote

from test_app import AppTestCase
import app as A
import remind
A.app.config["WTF_CSRF_ENABLED"] = False


class NumberTests(AppTestCase):
    def test_numbers(self):
        for given, want in (("052-123 4567", "972521234567"), ("+972-52-1234567", "972521234567"), ("+972 (0)52 1234567", "972521234567"),
                            ("521234567", "972521234567"), ("00972521234567", "972521234567"), ("03-5551234", ""), ("", ""), (None, ""),
                            ("03-5551234 / 0541234567", "972541234567"), ("+44 7911 123456", "447911123456"), ("1234", "")):
            self.assertEqual(remind.wa_number(given), want, given)
        self.assertEqual(remind.wa_number("03-5551234", "0521234567"), "972521234567")


class RemindTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            person = lambda first, email, mobile: d.execute(
                "INSERT INTO contacts(email, first_name, last_name, mobile, org) VALUES (?,?,?,?,?)", (email, first, "כהן", mobile, "חברה")).lastrowid
            self.dana = person("דנה", "dana@x.test", "052-1234567")
            self.avi = person("אבי", "no-email-1@contact.invalid", "03-5551234")
            self.guess = person("ניחוש", "guess@x.test", "0541111111")
            self.sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            self.n = 0
            self.late = self.task(d, "להזמין לוח חשמל ראשי", self.day(-10), self.dana)
            self.week = self.task(d, "לתאם בדיקת מעליות", self.day(3), self.dana)
            self.far = self.task(d, "גינון בסוף הפרויקט", self.day(90), self.dana)
            self.done = self.task(d, "כבר נעשה", self.day(-5), self.dana, status="בוצע")
            self.slip = self.task(d, "יעד לפני הפתיחה", self.day(-200), self.dana)
            self.avis = self.task(d, "איטום מרתף", self.day(-2), self.avi)
            self.unsure = self.task(d, "שיוך שלא אושר", self.day(-2), self.guess, confirmed=0)
            self.own = self.task(d, "משימה של המפקח", self.day(-2), self.sup)
            self.other = self.task(d, "איטום באתר השני", self.day(-4), self.dana, site=2)
            d.commit()

    def task(self, d, text, target, contact, status="פתוחה", confirmed=1, site=1):
        self.n += 1
        tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, target_text, created_at) VALUES (?,?,?,?,?,?,?,?)",
                        (site, f"2026-11-01#{self.n}", "חשמל", text, status, target, target, self.day(-60))).lastrowid
        d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) VALUES (?,?,?,1)", (tid, contact, confirmed))
        return tid

    def html(self, url="/sites/1/remind", who="sup@test"):
        r = self.login(who).get(url)
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def card(self, h, cid):
        return h[h.index(f'data-id="{cid}"'):].split("</section>")[0]

    def test_one_ready_message_per_person(self):
        card = self.card(self.html(), self.dana)
        self.assertIn("1 באיחור", card)
        self.assertIn("1 השבוע", card)
        text = unquote(re.search(r'href="https://wa\.me/972521234567\?text=([^"]+)"', card).group(1))
        self.assertIn("שלום דנה", text)
        self.assertIn("הלל הזקן 14", text)
        self.assertIn("1. להזמין לוח חשמל ראשי", text)
        self.assertIn("באיחור 10 ימים", text)
        self.assertIn("2. חשמל: לתאם בדיקת מעליות", text)
        for absent in ("גינון", "כבר נעשה", "יעד לפני הפתיחה", "באתר השני"):
            self.assertNotIn(absent, text)
        self.assertIn("יעד לפני הפתיחה", card)  # listed, not marked
        self.assertIn('href="mailto:dana@x.test?subject=', card)

    def test_missing_details_unapproved_and_own(self):
        h = self.html()
        avi = self.card(h, self.avi)
        self.assertNotIn("wa.me", avi)
        self.assertNotIn("mailto:", avi)
        self.assertIn("חסרים מספר נייד וכתובת מייל", avi)
        self.assertNotIn(f'data-id="{self.guess}"', h)
        self.assertIn("בלי אחראי מאושר (1)", h)
        self.assertNotIn(f'data-id="{self.sup}"', h)
        self.assertIn("באחריותך", h)

    def test_single_task_from_its_card(self):
        self.assertIn(f"/sites/1/remind?task={self.far}", self.html(f"/tasks/{self.far}"))
        self.assertNotIn("/sites/1/remind?task=", self.html(f"/tasks/{self.done}"))
        card = self.card(self.html(f"/sites/1/remind?task={self.far}"), self.dana)
        text = unquote(re.search(r'wa\.me/\d+\?text=([^"]+)"', card).group(1))
        self.assertIn("גינון", text)
        self.assertNotIn("לוח חשמל", text)
        self.assertNotIn("באתר השני", self.html(f"/sites/1/remind?task={self.other}"))
        self.assertIn("המשימה הזו באחריותך", self.html(f"/sites/1/remind?task={self.own}"))

    def test_opened_is_written_and_nothing_is_queued(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/remind/opened", data={"contact_id": self.dana, "channel": "whatsapp", "task_id": [self.late, self.week]})
        self.assertIn("תזכורת אחרונה נפתחה היום", r.get_json()["last"])
        self.assertIn("תזכורת אחרונה נפתחה היום", self.card(c.get("/sites/1/remind").get_data(as_text=True), self.dana))
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
            self.assertEqual(A.db().execute("SELECT task_ids FROM responsible_reminders").fetchone()[0], f"{self.late},{self.week}")
        for bad in ({"channel": "sms"}, {"task_id": [self.other]}, {"task_id": []}, {"contact_id": self.guess}):
            data = {"contact_id": self.dana, "channel": "whatsapp", "task_id": [self.late], **bad}
            self.assertEqual(c.post("/sites/1/remind/opened", data=data).status_code, 400, bad)

    def test_managers_only(self):
        for who in ("owner@test", "cons@test"):
            self.assertEqual(self.login(who).get("/sites/1/remind").status_code, 403)
            self.assertEqual(self.login(who).post("/sites/1/remind/opened", data={}).status_code, 403)

    def test_link_on_today(self):
        h = self.html("/sites/1/today")
        late = h[h.index('id="g-late"'):].split("</section>")[0]
        self.assertIn('href="/sites/1/remind"', late)
        self.assertNotIn("/remind", self.html("/", "admin@test"))

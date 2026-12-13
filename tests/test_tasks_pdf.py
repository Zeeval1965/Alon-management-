"""Export of all the site's tasks to a PDF file: every status, decisions, and rows of protocols not yet approved
(those only for whoever takes in protocols). Hebrew must read right to left, also in cells that wrap."""
import io
import json

import pdfplumber

from test_app import AppTestCase
import app as A
import tasks_pdf


def pdf_text(data):
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(p.extract_text() or "" for p in pdf.pages), len(pdf.pages)


def logical(line):
    """pdfplumber gives the drawn (left to right) order; reversed, a Hebrew-only line reads normally again."""
    return line[::-1]


class TasksPdfTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            rows = [("2026-11-01#1", "שלד", "יציקת תקרה בקומה", "פתוחה"),
                    ("2026-11-01#2", "שלד", "הודעה לדיירים", "לידיעה"),
                    ("2026-11-01#3", "אדריכלות", "הוחלט על חיפוי אבן", "החלטה"),
                    ("2026-11-01#4", "אינסטלציה", "התקנת צנרת", "בוצע"),
                    ("2026-11-01#5", "חשמל", "לוח זמני", "בוטלה")]
            for no, topic, text, status in rows:
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, target_text) "
                          "VALUES (1,?,?,?,?,'קבלן ראשי','15.12.26')", (no, topic, text, status))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                      "VALUES (2,'2026-11-01#1','שלד','משימה של אתר אחר','פתוחה')")
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on) VALUES (1,'גינון','נטיעת עצים בחזית','2026-11-02')")
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, source_name, staged_rows) "
                      "VALUES (1,'ביצוע','2026-12-01','draft','פרוטוקול 12.pdf',?)",
                      (json.dumps([{"number": "7", "topic": "פיתוח", "task": "ריצוף שביל כניסה", "assignee": "יזם",
                                    "target": "", "meeting_date": "01.12.26"}], ensure_ascii=False),))
            d.commit()

    def get_pdf(self, email):
        r = self.login(email).get("/sites/1/tasks.pdf")
        self.assertEqual(200, r.status_code)
        self.assertEqual("application/pdf", r.mimetype)
        self.assertIn("attachment", r.headers["Content-Disposition"])
        return pdf_text(r.data)[0]

    def test_all_statuses_decisions_and_drafts_for_admin(self):
        text = self.get_pdf("admin@test")
        lines = [logical(ln) for ln in text.splitlines()]
        joined = "\n".join(lines)
        for words in ("יציקת תקרה בקומה", "הודעה לדיירים", "הוחלט על חיפוי אבן", "התקנת צנרת", "לוח זמני",
                      "נטיעת עצים בחזית", "ריצוף שביל כניסה", "משימות פתוחות", "לידיעה", "החלטות", "בוצעו",
                      "בוטלו", "טרם אושרו לפרסום"):
            self.assertIn(words, joined)
        self.assertNotIn("אתר אחר", joined)

    def test_viewer_gets_tasks_but_no_draft_rows(self):
        joined = "\n".join(logical(ln) for ln in self.get_pdf("owner@test").splitlines())
        self.assertIn("יציקת תקרה בקומה", joined)
        self.assertIn("הוחלט על חיפוי אבן", joined)
        self.assertNotIn("ריצוף שביל כניסה", joined)
        self.assertNotIn("טרם אושרו לפרסום", joined)

    def test_supervisor_sees_draft_rows(self):
        joined = "\n".join(logical(ln) for ln in self.get_pdf("sup@test").splitlines())
        self.assertIn("ריצוף שביל כניסה", joined)

    def test_outsider_and_anonymous_are_refused(self):
        self.assertEqual(302, self.client.get("/sites/1/tasks.pdf").status_code)
        self.assertEqual(403, self.login("owner@test").get("/sites/2/tasks.pdf").status_code)

    def test_link_on_site_page(self):
        html = self.login("owner@test").get("/sites/1").get_data(as_text=True)
        self.assertIn('href="/sites/1/tasks.pdf"', html)


class RtlLayoutTests(AppTestCase):
    def test_long_cell_wraps_in_reading_order(self):
        letters = "אבגדהוזחטיכלמנסעפצקרשת"
        words = [a + b + "ה" for a in letters[:8] for b in letters[:8]]  # 64 different Hebrew words
        long_text = " ".join(words)
        data = tasks_pdf.build_tasks_pdf("אתר", "13.12.2026", [("פתוחות", "", [
            {"no": "#1", "topic": "שלד", "text": long_text, "people": "", "target": "", "status": "פתוחה"}])])
        text, _ = pdf_text(data)
        # the first line shares its height with the other cells of the row: keep only this cell's words
        lines = [" ".join(w for w in logical(ln).split() if w in words) for ln in text.splitlines()]
        lines = [ln for ln in lines if ln]
        self.assertGreater(len(lines), 2)  # it really wrapped
        self.assertEqual(long_text, " ".join(lines))  # line after line, word after word, in the order written

    def test_mixed_numbers_stay_readable(self):
        self.assertEqual(tasks_pdf.visual("קומה 3"), "3 המוק")
        self.assertEqual(tasks_pdf.visual("החלטות (2)"), "(2) תוטלחה")  # brackets are mirrored
        self.assertEqual(tasks_pdf.visual("‎#12 · 01.11.26"), "#12 · 01.11.26")

    def test_many_tasks_make_several_pages(self):
        rows = [{"no": f"#{i}", "topic": "שלד", "text": "משימה " * 20, "people": "x", "target": "", "status": "פתוחה"}
                for i in range(120)]
        _, pages = pdf_text(tasks_pdf.build_tasks_pdf("אתר", "13.12.2026", [("פתוחות", "", rows)]))
        self.assertGreater(pages, 3)

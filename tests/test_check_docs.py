"""Check documents: what a list and the plans say differently, for whoever has to answer."""
import io
import os
import tempfile
from unittest import mock

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

import app as A
import check_docs as K
import plan_cuts as C
import plan_docs as P
import plan_reader
import plan_rules as R
from test_app import AppTestCase

FONT = os.path.join(os.path.dirname(A.__file__), "static", "fonts", "LiberationSans-Regular.ttf")
SIZE = (600, 800)


def drawn(*pages, box=None, turn=0):
    """A PDF with real text. A page is [(text, x, y from the top, size)]."""
    pdfmetrics.registerFont(TTFont("CheckTest", FONT))
    out = io.BytesIO()
    c = canvas.Canvas(out, pagesize=SIZE)
    dx, dy = (box[0], box[1]) if box else (0, 0)
    for page in pages:
        for text, x, y, size in page:
            c.setFont("CheckTest", size)
            c.drawCentredString(x + dx, SIZE[1] - y + dy, text)
        c.showPage()
    c.save()
    data = out.getvalue()
    if turn:
        data = data.replace(b"/Rotate 0", b"/Rotate %d" % turn)
    if box:
        data = data.replace(b"/MediaBox [ 0 0 600 800 ]", b"/MediaBox [ %d %d %d %d ]" % (dx, dy, dx + 600, dy + 800))
    return data


def mark(code, x, y, letter="נ"):
    return [(letter, x, y - 11, 9), (code, x, y, 9)]


TABLE = [(c, 480, 200 + 20 * n, 10) for n, c in enumerate(("01B", "02B", "03B", "4.1B", "05B"))]
LIST = drawn(TABLE, mark("01B", 100, 300) + mark("01B", 200, 300) + mark("05B", 300, 300), mark("01", 540, 60) + [("90/210", 300, 300, 12)], mark("05", 540, 60) + [("100/220", 300, 300, 12)])
PLAN = drawn(mark("01B", 100, 300) + mark("01B", 200, 500) + mark("01B", 300, 300) + mark("05B", 400, 400) + mark("01B", 450, 650, "מ") + [("901", 300, 600, 9), ("15.01B", 90, 700, 9)])


class Cutting(AppTestCase):
    def test_codes_are_found_by_the_letter_of_the_trade(self):
        page = C.find(PLAN)[0]
        self.assertEqual(3, len(C.marks([page], "1B", "נ")))  # not the metalwork's 01B, and not 15.01B
        self.assertEqual([(0, .667, .496)], [(p, round(x, 3), round(y, 3)) for p, x, y in C.marks([page], "5B", "נ")])

    def test_a_page_with_another_origin_or_turned(self):
        want = C.marks(C.find(PLAN), "5B", "נ")[0]
        for more in ({"box": (150, 90)},):
            got = C.marks(C.find(drawn(mark("05B", 400, 400), **more)), "5B", "נ")[0]
            self.assertTrue(all(abs(a - b) < .01 for a, b in zip(want, got)), (want, got))
        page = C.find(drawn(mark("05B", 400, 400), turn=90))[0]
        self.assertEqual((800, 600), (page["w"], page["h"]))  # the text itself lies on its side there: no mark, and no wrong one

    def test_row_and_sheet_of_the_list(self):
        pages = C.find(LIST)
        self.assertEqual("נ", C.letter_in(pages, {"1B", "5B"}))
        self.assertEqual((0, 2, 3, None), (C.table_row(pages, "4.1B")[0], C.item_sheet(pages, "1B", "נ"), C.item_sheet(pages, "5B", "נ"), C.item_sheet(pages, "4.1B", "נ")))
        self.assertIsNone(C.item_sheet(pages, "5J", "נ"))  # a sheet '05' is the 05B that most of the list is of
        self.assertEqual(["4.1B", "4.1B", "5B", ""], [C.norm(x) for x in ("04.1B", "נ-4.1b", "נ/05B", "")])

    def test_a_row_of_an_item_with_no_letter_at_its_end(self):
        """'3.13' looks like a measure; the letter of the trade in its row says that it is an item."""
        row = lambda code, y: [("מ", 520, y, 10), (code, 470, y, 10), ("1", 100, y, 10)]
        pages = C.find(drawn(row("3.11A", 200) + row("3.12A", 220) + row("3.13", 240) + row("4.5A", 260) + row("4.6A", 280) + [("2.50", 300, 500, 10), ("2.60", 300, 520, 10), ("מטר", 340, 520, 10)]))
        self.assertEqual({"3.11A", "3.12A", "3.13", "4.5A", "4.6A"}, {k[0] for k in pages[0]["codes"]})
        self.assertEqual(0, C.table_row(pages, "3.13")[0])
        self.assertEqual(["4.5A", "3.13", "9.9"], [C.full(pages, x) for x in ("4.5", "3.13", "9.9")])

    def test_a_cutting_shows_its_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = C.find(PLAN)[0]
            _, x, y = C.marks([page], "5B", "נ")[0]
            got = C.cut(PLAN, [{"name": "a.jpg", "page": 0, "box": C.around(page, x, y), "rings": [[x, y]], "ring": .02}, {"name": "b.jpg", "page": 9, "box": [0, 0, 1, 1]}], tmp)
            self.assertEqual(["a.jpg"], list(got))
            from PIL import Image
            im = Image.open(os.path.join(tmp, "a.jpg"))
            self.assertLess(im.getpixel((im.width // 2 + 25, im.height // 2 - 5))[2], 150)  # the yellow of the ring

    def test_a_broken_file_is_said(self):
        with self.assertRaises(C.NotDone):
            C.find(b"%PDF-1.4 nothing")


class Documents(AppTestCase):
    def setUp(self):
        super().setUp()
        A.app.config["WTF_CSRF_ENABLED"] = False
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO plan_buildings(id, site_id, key, name) VALUES (1, 1, '46', 'התבור 46')")
            self.items = [{"code": "01B", "description": "דלת פנים", "qty": "3", "marks": "2", "size_table": "90/210", "size_sheet": "90/210", "location": "דירות"},
                          {"code": "05B", "description": "דלת אש", "qty": "1", "marks": "1", "size_table": "100/285", "size_sheet": "100/220", "location": ""}]
            self.lst = self.put(1, "רשימה", "רשימת נגרות", LIST, items=self.items, edition="26", edition_date="2026-07-30")
            self.plan = self.put(2, "תוכנית", "תוכנית קומת מרתף", PLAN, edition="27", levels=[{"name": "", "rel": "-3.00"}])
            P.open_issues(self.lst, R.find_issues(P.edition_fields(d.execute("SELECT * FROM plan_editions WHERE id=?", (self.lst,)).fetchone())))
            d.commit()
        self.c = self.login("sup@test")

    def put(self, doc, kind, title, data, state="current", **f):
        import json
        d, f = A.db(), R.normalize({"kind": kind, "title": title, "discipline": "אדריכל", "office": "משרד פרדו", **f})
        f["building_id"] = 1
        d.execute("INSERT OR IGNORE INTO plan_docs(id, site_id, kind, title, discipline, building_id, floors) VALUES (?,1,?,?,'אדריכל',1,'[]')", (doc, kind, title))
        path = P._store(1, data, ".pdf")
        import hashlib
        return d.execute("""INSERT INTO plan_editions(site_id, doc_id, state, title, edition, edition_date, fields, ext, file_path, sha256, original_name, read_how, uploaded_at)
                            VALUES (1,?,?,?,?,?,?,'.pdf',?,?,'a.pdf','claude','2026-12-26')""",
                         (doc, state, title, f["edition"], f["edition_date"], json.dumps(f, ensure_ascii=False), path, hashlib.sha256(data).hexdigest())).lastrowid

    def html(self, url, c=None):
        r = (c or self.c).get(url, follow_redirects=True)
        self.assertEqual(200, r.status_code, url)
        return r.get_data(as_text=True)

    def act(self, **form):
        return self.c.post("/sites/1/checks/1/act", data=form)

    def ids(self):
        with A.app.app_context():
            return {r["code"]: r["id"] for r in A.db().execute("SELECT * FROM check_items")}

    def test_questions_gather_in_one_document(self):
        page = self.html("/sites/1/checks")
        for x in ("רשימת נגרות, התבור 46", "מהדורה 26", "2 סעיפים", "משרד פרדו", "לאישור המפקח"):
            self.assertIn(x, page)
        self.assertNotIn("שאלות לטיפול", self.html("/sites/1/today"))  # only on the plans page, with a number in the bar
        self.assertRegex(self.html("/sites/1/today"), r'תוכניות <span class="navcnt[^>]*>1<')
        self.html("/sites/1/checks")
        self.assertEqual((1, 2), (self.db_val("SELECT COUNT(*) FROM check_docs"), self.db_val("SELECT COUNT(*) FROM check_items")))

    def test_items_are_cut_and_counted(self):
        page = self.html("/sites/1/checks/1") if self.html("/sites/1/checks") else ""
        self.assertIn("פריט 05B: דלת אש", page)
        self.assertIn("בתוכניות יש אותו מספר סימונים כמו בטבלה", page)  # 3 in the table, 2 on the key plan, 3 on the floor plan
        self.assertEqual({"done"}, {r for r, in self.rows("SELECT cut_state FROM check_items")})
        self.assertEqual(["טבלת הסיכום, עמוד 1 ברשימה", "גיליון הפריט, עמוד 4 ברשימה", "תוכנית קומת מרתף\u200f: סימון אחד"],
                         [r for r, in self.rows("SELECT caption FROM check_cuts x JOIN check_items i ON i.id=x.item_id WHERE i.code='05B' ORDER BY x.id")])
        cut = self.db_val("SELECT id FROM check_cuts")
        self.assertEqual("image/jpeg", self.c.get(f"/sites/1/checks/1/cuts/{cut}").mimetype)

    def rows(self, sql):
        with A.app.app_context():
            return [tuple(r) for r in A.db().execute(sql)]

    def test_from_sending_to_the_last_answer(self):
        self.html("/sites/1/checks"), self.html("/sites/1/checks/1")
        ids = self.ids()
        self.act(action="leave", item=ids["01B"])
        self.act(action="words", item=ids["05B"], title="דלת אש 05B", question="285 או 220?")
        pdf = self.c.get("/sites/1/checks/1/file.pdf")
        self.assertEqual((200, "application/pdf"), (pdf.status_code, pdf.mimetype))
        self.act(action="sent", to_name="האדריכל", day="2026-12-26")
        kept = self.c.get("/sites/1/checks/1/file.pdf").data
        self.assertIn("נשלח, ממתין לתשובה", self.html("/sites/1/checks?show=sent"))
        self.assertEqual(400, self.act(action="words", item=ids["05B"], title="x").status_code)
        self.assertEqual(kept, self.c.get("/sites/1/checks/1/file.pdf").data)
        self.act(action="answer", item=ids["05B"], answer="220 קובע")
        self.assertIn("220 קובע", self.html("/sites/1/checks/1"))
        self.assertIn("רשימת נגרות", self.html("/sites/1/checks?show=closed"))
        self.assertEqual("פתוחה", self.db_val("SELECT status FROM tasks"))  # an answer is not a corrected plan
        self.act(action="answer", item=ids["05B"], answer="")
        self.assertIn("רשימת נגרות", self.html("/sites/1/checks?show=sent"))

    def test_the_plan_page_is_the_one_place(self):
        """The questions, the answers and the editions are on the plan's page, and what else speaks of them leads there."""
        page = self.html("/plan-docs/1")
        for x in ("פריט 05B: דלת אש", "רישום תשובה", "הפקת PDF למשלוח", "0 מתוך 2", 'id="versions"', "מהדורות"):
            self.assertIn(x, page)
        for url in ("/sites/1/checks/1", "/sites/1/checks"):
            self.assertEqual(302, self.c.get(url).status_code)
        self.assertIn("2 שאלות לבירור", self.html("/sites/1/plans?b=1"))
        self.assertIn("רשימת נגרות, התבור 46", self.html("/sites/1/plans?show=ask"))
        words = '2 שאלות לבירור ב&#34;רשימת נגרות&#34; מהדורה 26'
        page = self.html("/tasks/1")
        self.assertIn(words, page)
        self.assertIn("/plan-docs/1", page)
        self.assertIn("בגיליון הפריט", self.db_val("SELECT text FROM tasks"))  # the task itself still says all of it
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET text=text || ' דיברתי עם האדריכל'")
            A.db().commit()
        self.assertIn("דיברתי עם האדריכל", self.html("/tasks/1"))
        self.assertNotIn(words, self.html("/tasks/1"))

    def test_the_plans_page_has_three_parts(self):
        self.html("/plan-docs/1")
        with A.app.app_context():
            self.put(3, "תוכנית", "תוכנית קומה 1", PLAN + b"\n%33", edition="3")
            self.put(3, "תוכנית", "תוכנית קומה 1", PLAN + b"\n%3", state="pending", edition="4")
            self.put(4, "תוכנית", "תוכנית קומה 2", PLAN + b"\n%4", state="review")
            A.db().execute("INSERT INTO plan_issues(site_id, edition_id, doc_id, key, text, status) VALUES (1,?,2,'noticed','דגם שונה בטבלה','note')", (self.plan,))
            A.db().commit()
        page = self.html("/sites/1/plans")  # opens on what is to be treated
        cards = page.split('"pl-box pl-card"')[1:]
        self.assertEqual(4, len(cards))
        self.assertRegex(page, r'לטיפול <span class="navcnt">4<')
        for card, words in zip(cards, ("2 שאלות לבירור", "הערה אחת לאישור", "מהדורה מחכה לאישור", "חסרים פרטים")):
            self.assertIn(words, card)
        self.assertRegex(self.html("/sites/1/today"), r'תוכניות <span class="navcnt[^>]*>4<')  # the bar says the same number
        for x in ("העלאת קבצים", "הגדרות תוכניות", 'id="p-1"'):
            self.assertNotIn(x, page)
        plans, admin = self.html("/sites/1/plans?part=plans"), self.html("/sites/1/plans?part=admin")
        self.assertIn('id="p-1"', plans)
        self.assertNotIn("העלאת קבצים", plans)
        for x in ("העלאת קבצים", "הגדרות תוכניות"):
            self.assertIn(x, admin)
        cons = self.html("/sites/1/plans", self.login("cons@test"))  # who only reads the plans has them alone
        self.assertNotIn("pl-parts\"", cons)
        self.assertIn('id="p-1"', cons)

    def test_the_questions_of_plans_are_on_no_other_page(self):
        """The user's rule of 2026-12-26: whatever is about plans shows only in the plans."""
        self.html("/plan-docs/1")
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET target_date='2026-01-05'")  # late, as a task of the ordinary kind would be
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date) VALUES (1,'z9','ריצוף','לתקן אריח שבור','פתוחה','2026-01-01','2026-01-05')")
            A.db().commit()
        urls = ("/sites/1/today", "/sites/1?f=all", "/sites/1/search", "/sites/1/supervisor-board", "/sites/1/next-meeting", "/my-items")
        for url in urls:
            page = self.html(url)
            self.assertNotIn("רשימת נגרות", page, url)
        for url in urls[:3]:
            self.assertIn("לתקן אריח שבור", self.html(url), url)
        self.assertIn("<mark>05B</mark>: בטבלה", self.html("/sites/1/search?q=05B"))  # looked for by its words, it is found
        self.assertIn("רשימת נגרות", self.html("/sites/1/plans?show=ask"))
        with A.app.app_context():  # a person wrote in it: it is a task like any other
            A.db().execute("UPDATE tasks SET text=text || ' דיברתי עם האדריכל' WHERE public_no<>'z9'")
            A.db().commit()
        self.assertIn("דיברתי עם האדריכל", self.html("/sites/1?f=all"))

    def test_who_does_not_manage_the_plans_reads_the_task_itself(self):
        self.html("/plan-docs/1")
        cons = self.login("cons@test")
        self.assertNotIn("רישום תשובה", self.html("/plan-docs/1", cons))
        with A.app.test_request_context():
            with mock.patch.object(K, "sees", return_value=False):
                self.assertEqual({}, K.tasks_in_words(1))

    def test_a_guest_of_an_hour_reads_the_questions_and_changes_nothing(self):
        self.html("/plan-docs/1")
        token = self.login("admin@test").post("/sites/1/guest-link").get_data(as_text=True).split("/guest/", 1)[1].split('"', 1)[0]
        guest = A.app.test_client()
        guest.get(f"/guest/{token}")
        page = self.html("/plan-docs/1", guest)
        self.assertIn("פריט 05B: דלת אש", page)
        self.assertIn('<fieldset class="gv" disabled>', page)  # the answer form is shown, switched off
        self.assertIn("2 שאלות לבירור", self.html("/sites/1/plans?b=1", guest))
        self.assertIn("רשימת נגרות, התבור 46", self.html("/sites/1/plans?show=ask", guest))
        self.assertIn("2 שאלות לבירור", self.html("/tasks/1", guest))
        self.assertIn(guest.post("/sites/1/checks/1/act", data={"action": "answer", "item": self.ids()["05B"], "answer": "x"}).status_code, (302, 403))
        self.assertEqual(0, self.db_val("SELECT COUNT(*) FROM check_items WHERE answer IS NOT NULL"))
        cons = self.login("cons@test")
        self.assertNotIn("שאלות לבירור", self.html("/sites/1/plans?b=1", cons).replace("תוכניות עם שאלות לבירור", ""))

    def test_when_all_is_answered_the_closing_of_the_task_waits_for_approval(self):
        self.html("/plan-docs/1")
        ids, waits = self.ids(), lambda: self.db_val("SELECT COUNT(*) FROM task_closure_pending")
        self.act(action="answer", item=ids["01B"], answer="3")
        self.assertEqual(0, waits())
        self.assertIn("1 מתוך 2", self.html("/plan-docs/1"))
        self.assertIn(", 1 נענו", self.html("/tasks/1"))
        self.act(action="answer", item=ids["05B"], answer="220")
        self.assertEqual((1, "פתוחה"), (waits(), self.db_val("SELECT status FROM tasks")))
        self.act(action="answer", item=ids["05B"], answer="")
        self.assertEqual(0, waits())

    def test_a_change_while_a_guest_looks_is_the_systems(self):
        with A.app.test_request_context(), mock.patch.object(A, "current_contact", return_value={"first_name": "אורח", "last_name": "", "email": "g", "is_guest": 1}):
            A.log_task_status(1, "x")
            A.db().commit()
        self.assertEqual("מערכת", self.db_val("SELECT changed_by FROM task_status_log ORDER BY id DESC"))

    def test_a_question_after_sending_opens_another_document(self):
        self.html("/sites/1/checks")
        self.act(action="sent", to_name="האדריכל", day="2026-12-26")
        with A.app.app_context():
            P.open_issues(self.lst, [{"key": "size:new", "text": "פריט 01B: בטבלה 90/210, בגיליון הפריט 80/210", "order": True}])
            A.db().commit()
        page = self.html("/sites/1/checks")
        self.assertEqual([1, 1, 2], [r for r, in self.rows("SELECT check_id FROM check_items ORDER BY id")])
        self.assertIn("סעיף אחד", page)

    def test_a_corrected_edition_closes_and_a_question_that_returns_opens(self):
        self.html("/sites/1/checks")
        with A.app.app_context():
            new = self.put(1, "רשימה", "רשימת נגרות", LIST + b"\n", items=[], edition="27", edition_date="2026-12-01")
            A.db().execute("UPDATE plan_issues SET status='fixed', fixed_by=?", (new,))
            A.db().commit()
        self.assertIn("רשימת נגרות", self.html("/sites/1/checks?show=closed"))
        self.assertIn("לא מופיע יותר במהדורה 27", self.html("/sites/1/checks/1"))
        with A.app.app_context():
            A.db().execute("UPDATE plan_issues SET status='open', fixed_by=NULL")
            A.db().commit()
        self.assertIn("רשימת נגרות", self.html("/sites/1/checks?show=open"))

    def test_remarks_on_versions_and_closed_tasks_stay_out(self):
        with A.app.app_context():
            P.open_issues(self.lst, [{"key": "edition_row:1", "text": "מהדורה 26 לא רשומה בטבלת השינויים", "order": False}, {"key": "read:1", "text": "פריט 05B: כתוב עץ וגם פלדה", "order": True}])
            A.db().execute("UPDATE tasks SET status='בוצע' WHERE id=1")
            A.db().commit()
        self.assertIn("אין שאלות לטיפול", self.html("/sites/1/checks"))
        self.assertEqual(0, self.db_val("SELECT COUNT(*) FROM check_items"))

    def test_a_remark_whose_task_was_closed_by_the_system_is_not_closed(self):
        """The task was closed when the remark moved to the plan; the remark waits for the supervisor, beside its cuttings and only there."""
        self.html("/plan-docs/1")
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE plan_issues SET status='note'")
            d.execute("UPDATE tasks SET status='בוצע' WHERE id=1")
            d.commit()
            ids = [r[0] for r in d.execute("SELECT id FROM plan_issues ORDER BY id")]
        self.assertEqual(2, len(ids))
        page = self.html("/plan-docs/1")
        self.assertNotIn("המשימה נסגרה", page)
        self.assertNotIn("הערות בתוכנית", page)  # said once
        self.assertIn("<b>0 מתוך 2</b>", page)
        self.assertRegex(page, r"שאלות <small>2<")
        self.assertEqual(2, page.count(">אישור ההערה<"))
        self.assertNotIn(">אישור ההערה<", self.html("/plan-docs/1", self.login("cons@test")))
        card = self.html("/sites/1/plans").split('"pl-box pl-card"')[1]
        self.assertIn("2 הערות לאישור", card)
        self.assertNotIn("לבירור", card)  # counted once

        item = self.ids()["01B"]
        note = self.db_val(f"SELECT q.id FROM plan_issues q JOIN check_items i ON i.key=q.key AND i.doc_id=q.doc_id WHERE i.id={item}")
        r = self.c.post(f"/plan-editions/{self.lst}/notes/{note}", data={"back": f"1-{item}", "decision": "לפי הטבלה"})
        self.assertEqual(302, r.status_code, r.get_data(as_text=True)[-300:])
        self.assertTrue(r.headers["Location"].endswith(f"/plan-docs/1?check=1#i{item}"), r.headers["Location"])
        page = self.html("/plan-docs/1")
        self.assertIn("<b>1 מתוך 2</b>", page)
        self.assertRegex(page, r"אושר על ידי [^<]+, \d\d\.\d\d\.\d\d · לפי הטבלה")
        self.act(action="answer", item=self.ids()["05B"], answer="המידה 100/285")  # an answer decides too
        self.assertEqual([("fine",), ("fine",)], self.rows("SELECT status FROM plan_issues"))
        self.assertNotIn('"pl-box pl-card"', self.html("/sites/1/plans"))
        self.assertEqual(0, self.db_val("SELECT COUNT(*) FROM task_closure_pending"))

    def test_every_remark_that_waits_is_gathered_on_request(self):
        with A.app.app_context():
            d = A.db()
            P.open_issues(self.lst, R.find_issues(P.edition_fields(d.execute("SELECT * FROM plan_editions WHERE id=?", (self.lst,)).fetchone())) + [{"key": "edition_row:1", "text": "מהדורה 26 לא רשומה בטבלת השינויים", "order": False}])
            P.open_issues(self.plan, [{"key": f"read:{n}", "text": f"הערה {n} בשרטוט", "order": True} for n in (1, 2, 3)])
            d.execute("UPDATE plan_issues SET status='fine', decided_at='2026-12-26' WHERE key='read:2'")
            d.execute("UPDATE plan_issues SET status='fixed' WHERE key='read:3'")
            d.commit()
        self.assertIn("2 הערות נוספות עוד לא במסמכים, ב-2 תוכניות ורשימות", self.html("/sites/1/checks"))
        self.assertEqual(403, self.login("cons@test").post("/sites/1/checks/gather").status_code)
        for _ in range(2):  # a second press adds nothing
            self.assertEqual(302, self.c.post("/sites/1/checks/gather").status_code)
            self.assertEqual({"מהדורה 26 לא רשומה בטבלת השינויים", "הערה 1 בשרטוט"}, {t for t, in self.rows("SELECT title FROM check_items WHERE code=''")})
        page = self.html("/sites/1/checks")
        self.assertIn("תוכנית קומת מרתף", page)
        self.assertNotIn("עוד לא במסמכים", page)
        self.assertEqual([("note",)], self.rows("SELECT status FROM plan_issues WHERE key='read:1'"))  # it still waits for the supervisor on the plan
        self.assertEqual(200, self.c.get("/sites/1/checks/2/file.pdf").status_code)

    def test_the_item_a_sentence_speaks_of(self):
        items = [{"code": c, "description": "", "location": ""} for c in ("5.15A", "05B", "6A", "6B")]
        for text, want in (("פריט 5.15: אין חתך", "5.15A"), ("פריט 5.15A: אין חתך", "5.15A"), ("פריט 5.16: לא בטבלה", "5.16"), ("פריט 6: שניים כאלה", "6"),
                           ("פריט 05B דומה לפריט 5.15A", "05B"), ("ד-04: הכמות היא 3", "ד-04"), ("ב-5 קומות אין מידה", None), ("המהדורה מ-12.03.26", None)):
            got = K._code_in(text, items)
            self.assertEqual(want, got and got["code"], text)

    def test_one_size_in_two_orders(self):
        for a, b, same in (("50/220*4", "4*50/220", True), ("50/100*2", "2*50x100", True), ("50/220*4", "3*50/220", False), ("40/80", "80/40", False),
                           ("190/190", "190/190/110", True), ("100/285", "100/220", False), ("2*50", "50", False)):
            self.assertEqual(same, R._same_size(a, b), (a, b))

    def test_a_remark_with_no_code_is_cut_by_its_words(self):
        """The letters of Hebrew may stand in the file in the order they are seen."""
        sheet = drawn([("ST13", 300, 200, 12), ("ST12", 100, 300, 12), ("ST12", 100, 500, 12), ("10פ", 400, 600, 12), ("הדלפה הקעמ", 200, 700, 12), ("1550", 500, 700, 12)])
        found = C.words(sheet, ["ST13", "ST12", "פ10", "מעקה הפלדה", "155", "T13"])
        self.assertEqual([1, 2, 1, 1, 0, 0], [found[t][0] for t in ("ST13", "ST12", "פ10", "מעקה הפלדה", "155", "T13")])
        page, l, t, r, b = found["ST13"][1][0]
        self.assertTrue(page == 0 and l < .5 < r and t < .25 < b + .01, (l, t, r, b))
        sure, maybe = C.terms_of('בחתך ב-ב רשום 0310 נירלט ליד ST12_מרתף, וכתוב "עבור תכניות למכרז" בפריסה פ10')
        self.assertEqual({"עבור תכניות למכרז", "חתך ב-ב", "ST12", "פ10", "0310"}, set(sure))
        self.assertTrue({"נירלט"} <= set(maybe) and "רשום" not in maybe)
        self.assertEqual(["ST13", "ST12"], [x[0] for x in C.places(found, ["ST12", "ST13", "155"], ["מעקה"])])
        with A.app.app_context():
            e = self.put(3, "תוכנית", "גיליון מדרגות", sheet)
            P.open_issues(e, [{"key": "read:1", "text": "המדרגות נקראות ST12, אך החתך הוא ST13", "order": True}, {"key": "read:2", "text": "אין מידה לפודסט", "order": True}])
            A.db().commit()
        self.c.post("/sites/1/checks/gather")
        page = self.html("/sites/1/checks/2")
        self.assertIn("בגיליון כתוב: ST13", page)
        self.assertIn("מקום אחד מתוך 2", page)
        self.assertIn("הגיליון כולו", page)  # nothing of the other remark is written there, and the page is small
        self.assertEqual({("done",)}, set(self.rows("SELECT cut_state FROM check_items WHERE check_id=2")))

    def test_items_cut_by_an_earlier_way_are_cut_once_more(self):
        self.html("/sites/1/checks"), self.html("/sites/1/checks/1")
        with A.app.app_context():
            A.db().execute("DELETE FROM check_cuts WHERE caption LIKE 'טבלת הסיכום%'")
            A.db().execute("UPDATE check_items SET found='{\"plans\": [], \"n\": 0, \"looked\": 0, \"unread\": []}'")
            A.db().commit()
        self.html("/sites/1/checks")
        self.assertEqual({("new",)}, set(self.rows("SELECT cut_state FROM check_items")))
        self.html("/sites/1/checks/1")
        self.assertEqual(2, self.db_val("SELECT COUNT(*) FROM check_cuts WHERE caption LIKE 'טבלת הסיכום%'"))
        for _ in range(2):
            self.html("/sites/1/checks")
        self.assertEqual({("done",)}, set(self.rows("SELECT cut_state FROM check_items")))
        with A.app.app_context():  # what was given up is not begun again and again
            A.db().execute("UPDATE check_items SET cut_state='new', cut_tries=5, found=NULL")
            A.db().commit()
            K.cut_items(1)
        self.html("/sites/1/checks")
        self.assertEqual({("failed",)}, set(self.rows("SELECT cut_state FROM check_items")))

    def test_every_floor_is_counted_and_a_section_is_not(self):
        with A.app.app_context():
            for n in range(12):  # many sheets that are not floors stand before the floors in the list of plans
                self.put(10 + n, "תוכנית", f"חתך {n}", PLAN)
            A.db().execute("UPDATE plan_docs SET level=-9 WHERE id>=10")
            for n, name in enumerate(("קומת קרקע", "קומה 1", "גג")):
                self.put(40 + n, "תוכנית", name, PLAN)
            heavy = self.put(50, "תוכנית", "קומה 7", PLAN + b"%heavy")
            A.db().commit()
        real = C.find
        with mock.patch.object(C, "find", lambda data: (_ for _ in ()).throw(C.NotDone("x")) if data.endswith(b"%heavy") else real(data)):
            self.html("/sites/1/checks")
            page = self.html("/sites/1/checks/1")
        self.assertIn("12 (", page)  # 3 marks on each of the 4 floors that were read
        self.assertNotIn("חתך 0\u200f: 3)", page)
        self.assertIn("לא נספרו: קומה 7", page)

    def test_a_list_that_cannot_be_read_gives_no_wrong_marks(self):
        with A.app.app_context():
            e = self.put(3, "רשימה", "רשימת נגרות - שחזור", drawn([("scan", 300, 300, 12)], [("scan", 300, 300, 12)]), items=[{"code": "נ-א01", "description": "חלון"}, {"code": "נ-05", "description": "דלת"}])
            P.open_issues(e, [{"key": "read:1", "text": "נ-05: רשום רוחב 65 וגם 92", "order": True}])
            A.db().commit()
        self.c.post("/sites/1/checks/gather")
        self.html("/sites/1/checks/2")
        self.assertEqual([("failed", 0)], self.rows("SELECT cut_state, (SELECT COUNT(*) FROM check_cuts x WHERE x.item_id=i.id) FROM check_items i WHERE check_id=2"))

    def test_all_documents_are_cut_with_none_opened(self):
        with A.app.app_context():
            P.open_issues(self.plan, [{"key": "read:1", "text": "דלת 901 בלי כיוון", "order": True}])
            A.db().commit()
        self.c.post("/sites/1/checks/gather")
        naps, real = [], K.cut_items

        def busy_once(n, only=None, seen=[]):
            if not seen:
                seen.append(n)
                raise plan_reader.ServerBusy("no memory")
            return real(n)
        with mock.patch.object(K, "cut_items", busy_once):
            K.cut_waiting(naps.append)
        self.assertEqual([K.PAUSE, 1, 1], naps)
        self.assertEqual({("done",)}, set(self.rows("SELECT cut_state FROM check_items")))
        with A.app.app_context(), mock.patch.object(K, "cut_items", side_effect=plan_reader.ServerBusy("no memory")):
            A.db().execute("UPDATE check_items SET cut_state='new', cut_tries=0")
            A.db().commit()
            K.cut_waiting(naps.append)  # it ends though the server stays busy
        self.assertEqual(0, self.db_val("SELECT MAX(cut_tries) FROM check_items"))

    def test_a_heavy_plan_does_not_hold_the_cuttings(self):
        """What can be cut is cut at once; the plan that needs more memory is tried again afterwards."""
        self.addCleanup(K._heavy.clear)
        self.html("/sites/1/checks")
        real, tries, seen = C.find, [], []

        def find(data):
            if data == PLAN:
                tries.append(1)
                if len(tries) < 3:
                    raise C.Tight("out of memory")
            return real(data)

        def nap(_):
            seen.append(self.db_val("SELECT COUNT(*) FROM check_items WHERE cut_state='done' AND found LIKE '%\"unread\": [\"%'"))
        with mock.patch.object(C, "find", find):
            K.cut_waiting(nap)
        self.assertEqual((3, 2), (len(tries), seen[0]))
        self.assertEqual(0, self.db_val("SELECT COUNT(*) FROM check_items WHERE found LIKE '%\"unread\": [\"%'"))
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM check_cuts WHERE caption LIKE 'תוכנית קומת מרתף%' AND item_id=(SELECT id FROM check_items WHERE code='05B')"))
        self.assertEqual(2, self.db_val("SELECT COUNT(*) FROM check_cuts WHERE caption LIKE 'טבלת הסיכום%'"))  # the first pictures were replaced
        with mock.patch.object(plan_reader, "memory_left", return_value=250), mock.patch.object(C.subprocess, "run", return_value=mock.Mock(returncode=-6, stderr=b"")):
            self.assertRaises(C.Tight, C.find, PLAN)

    def test_the_database_is_free_while_pictures_are_cut(self):
        import sqlite3
        self.html("/sites/1/checks")
        real = C.cut

        def cut(*a):
            other = sqlite3.connect(A.DB_PATH, timeout=.2)
            other.execute("UPDATE sites SET name=name")  # raises when the cutting holds the database
            other.commit()
            other.close()
            return real(*a)
        with mock.patch.object(C, "cut", cut):
            self.html("/sites/1/checks/1")
        self.assertEqual({("done",)}, set(self.rows("SELECT cut_state FROM check_items")))
        self.assertEqual({}, {k: v for k, v in K._heavy.items() if k.startswith("cut")})

    def test_documents_are_ready_before_anyone_opens_them(self):
        with A.app.app_context(), mock.patch.object(K, "kick") as kick:
            P.scan_due()
            self.assertEqual(2, A.db().execute("SELECT COUNT(*) FROM check_items").fetchone()[0])
            self.assertTrue(kick.called)
            with mock.patch.object(K, "sync", side_effect=ValueError):
                P.scan_due()  # never in the way of the mail check

    def test_the_pdf_waits_for_the_cuttings(self):
        self.html("/sites/1/checks")
        with mock.patch.object(K, "kick"):
            self.assertIn("מכינים את התגזירים", self.html("/sites/1/checks/1/file.pdf"))
            self.assertEqual("application/pdf", self.c.get("/sites/1/checks/1/file.pdf?now=1").mimetype)
        self.assertEqual("application/pdf", self.c.get("/sites/1/checks/1/file.pdf").mimetype)
        self.assertLess(0, self.db_val("SELECT COUNT(*) FROM check_cuts"))

    def test_what_entered_before_is_put_right(self):
        self.html("/sites/1/checks")
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE check_items SET code='', cut_state='none', facts='[]', title=(SELECT text FROM plan_issues i WHERE i.key=check_items.key AND i.doc_id=1) WHERE key LIKE 'qty:%'")
            d.execute("""UPDATE check_items SET facts='[["טבלת הסיכום", "50/220*4"], ["גיליון הפריט", "4*50/220"]]' WHERE key LIKE 'size:%'""")
            d.commit()
        page = self.html("/sites/1/checks")
        self.assertIn("סעיף אחד", page)
        self.assertEqual([("01B", "new", 1), ("05B", "new", 0)], self.rows("SELECT code, cut_state, included FROM check_items ORDER BY code"))
        self.html("/sites/1/checks/1")
        self.act(action="take", item=self.ids()["05B"])  # a person's choice stays
        self.html("/sites/1/checks")
        self.assertEqual([(1,), (1,)], self.rows("SELECT included FROM check_items"))

    def test_a_remark_and_own_words_are_added(self):
        with A.app.app_context():
            P.open_issues(self.lst, [{"key": "read:1", "text": "פריט 05B: כתוב עץ וגם פלדה", "order": True}])
            A.db().commit()
        self.html("/sites/1/checks")
        self.assertIn("כתוב עץ וגם פלדה", self.html("/sites/1/checks/1"))
        self.act(action="add_note", issue=self.db_val("SELECT id FROM plan_issues WHERE status='note'"))
        self.act(action="add", title="ידיות", question="איזה דגם?")
        self.assertEqual(4, self.db_val("SELECT COUNT(*) FROM check_items"))
        self.assertIn("ידיות", self.html("/sites/1/checks/1"))
        self.assertEqual(200, self.c.get("/sites/1/checks/1/file.pdf").status_code)

    def test_a_frame_by_hand(self):
        self.html("/sites/1/checks"), self.html("/sites/1/checks/1")
        item = self.ids()["05B"]
        cut = self.db_val(f"SELECT id FROM check_cuts WHERE item_id={item} AND edition_id={self.plan}")
        url = f"/sites/1/checks/1/items/{item}/frame"
        self.assertIn("תוכנית קומת מרתף", self.html(url + f"?cut={cut}"))
        self.assertIn('id="sheet"', self.html(f"{url}?e={self.lst}"))
        frame = {"e": self.plan, "cut": cut, "p": 0, "l": .2, "t": .2, "r": .6, "b": .5, "caption": "המסדרון"}
        self.assertEqual(302, self.c.post(url, data=frame).status_code)
        self.assertEqual([("המסדרון", 1)], self.rows(f"SELECT caption, by_hand FROM check_cuts WHERE item_id={item} AND edition_id={self.plan}"))
        for bad in ({"l": "nan"}, {"p": ""}, {"e": 99}):
            self.assertEqual(400, self.c.post(url, data={**frame, "cut": "", **bad}).status_code, bad)
        self.c.post(url, data={**frame, "cut": "", "l": 1.2, "r": 1.6})  # the frame was beside the sheet
        self.assertEqual(1, self.db_val(f"SELECT COUNT(*) FROM check_cuts WHERE item_id={item} AND edition_id={self.plan}"))

    def test_no_page_of_the_pdf_is_empty(self):
        import pypdfium2
        import check_pdf
        with tempfile.TemporaryDirectory() as tmp:
            jobs = [{"name": f"{n}.jpg", "page": 0, "box": [0, 0, 1, .5]} for n in range(12)]
            sizes = C.cut(PLAN, jobs, tmp)
            cuts = [(os.path.join(tmp, k), *v, "קומה") for k, v in sizes.items()]
            for many in (0, 1, 2, 5, 6, 7, 12):
                items = [{"title": f"פריט {n}", "facts": [("טבלה", "1")] * (n + 1), "question": "מה נכון?", "cuts": cuts[:many]} for n in range(6)]
                doc = pypdfium2.PdfDocument(check_pdf.build("רשימה", "אתר", "", "רשימה", [], items, "26.12.26"))
                said = [p.get_textpage().get_text_range() for p in doc][1:]
                self.assertTrue(all("קומה" in x or "המקור" in x for x in said), (many, said))  # a picture or an item, never an answer alone

    def test_a_missing_file_and_a_busy_server(self):
        self.html("/sites/1/checks")
        with A.app.app_context(), mock.patch.object(C, "find", side_effect=plan_reader.ServerBusy("no room")):
            with self.assertRaises(plan_reader.ServerBusy):
                K.cut_items(1)
            K._again(1)
        self.assertEqual([("new", 0)] * 2, self.rows("SELECT cut_state, cut_tries FROM check_items"))
        with A.app.app_context():
            os.remove(os.path.join(A.UPLOAD_DIR, *A.db().execute("SELECT file_path FROM plan_editions WHERE id=?", (self.plan,)).fetchone()[0].split("/")))
        self.assertIn("לא נבדקו, כי הקובץ לא נפתח: תוכנית קומת מרתף", self.html("/sites/1/checks/1"))
        with A.app.app_context():
            os.remove(os.path.join(A.UPLOAD_DIR, *A.db().execute("SELECT file_path FROM plan_editions WHERE id=?", (self.lst,)).fetchone()[0].split("/")))
            A.db().execute("DELETE FROM plan_codes")
            A.db().commit()
        self.act(action="again", item=self.ids()["05B"])
        self.assertEqual(200, self.c.get("/sites/1/checks/1/file.pdf").status_code)

    def test_who_may(self):
        self.html("/sites/1/checks")
        for who, want in (("owner@test", 403), ("cons@test", 403), ("admin@test", 200)):
            c = self.login(who)
            for url in ("/sites/1/checks", "/sites/1/checks/1", "/sites/1/checks/1/file.pdf"):
                self.assertEqual(want, c.get(url, follow_redirects=want == 200).status_code, (who, url))
        self.assertEqual(403, self.login("cons@test").post("/sites/1/checks/1/act", data={"action": "add", "title": "x"}).status_code)
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אחר')")
            A.db().commit()
        self.assertEqual(404, self.login("admin@test").get("/sites/2/checks/1").status_code)

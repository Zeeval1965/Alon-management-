"""The plan register: what an edition is, who decides, what opens a task, and that heights come only from the plans."""
import tempfile
import datetime as dt
import hashlib
import io
import json
import os
import re
import sqlite3
from unittest import mock

import openpyxl

import app as A
import plan_docs as P
import plan_list as L
import plan_reader
import plan_rules as R
from test_app import AppTestCase

OFFICE = "משרד דוגמה הנדסת בנין"


def sheet(title, level="", no="", edition="1", **more):
    """What the reader finds on one structural sheet of the sample plans."""
    return {"kind": "תוכנית", "title": title, "discipline": "קונסטרוקציה", "office": OFFICE, "stages": ["לביצוע"], "sheet_no": no, "edition": edition,
            "levels": [{"name": "", "rel": level, "abs": ""}] if level else [], "zero_abs": "14.70", "project": "הלל הזקן 14, תל אביב", **more}


class Rules(AppTestCase):
    def test_what_is_asked_of_a_heavy_sheet(self):
        asked = []
        with mock.patch.object(plan_reader, "available", return_value=True), mock.patch.object(plan_reader, "CACHE_DIR", None), \
                mock.patch.object(plan_reader, "ask_claude", side_effect=lambda content: asked.append([b["type"] for b in content]) or {"title": "x"}):
            plan_reader.read(b"%PDF", ".pdf", parts={"blocks": [{"type": "text", "text": "a"}], "all": False})
        self.assertEqual([["text", "document", "text"]], asked)

    def test_the_name_a_file_suggests(self):
        for name, want in (("תוכנית מס' 31 - טווי תשתית.pdf", "טווי תשתית"), ("GF-PL-FL.pdf", "GF-PL-FL"), ("תוכנית מס' 12 , 14 - התבור 44.pdf", "התבור 44")):
            self.assertEqual(want, R.name_of_file(name))

    def test_levels_and_dates(self):
        self.assertEqual([4.5, -8.25, -8.25, 0.0, None], [R.number(x) for x in ("+4.50", "-8.25", "8.25-", "±0.00", "")])
        self.assertEqual("±0.00", R.level_text(0))
        self.assertEqual("2026-07-01", R.iso_date("1.7.26"))
        self.assertEqual("", R.iso_date("31.2.26"))
        self.assertEqual(["2023-06-20", "2026-03-01", "2023-06-20", "2023-06-20", ""], [R.iso_date(x) for x in ("20 יוני 2023", "1 במרץ, 2026", "20 June 2023", "June 20, 2023", "יוני 2023")])
        self.assertEqual("2023-06-20", R.date_at_top(" \r\n20 יוני 2023 \r\nסימוכין: התבור 44 רשימת תגמירים"))
        self.assertEqual("", R.date_at_top("הזמנה לפי הצעה של הקבלן מיום 20 יוני 2023"))

    def test_discipline_words(self):
        k = A.PLAN_DISCIPLINES
        self.assertEqual("תנועה", R.discipline_of("יועץ תנועה", k))
        self.assertEqual("ניהול בים", R.discipline_of("בים", k))
        self.assertEqual("קונסטרוקטור", R.discipline_of("הנדסת בנין", k))

    def test_same_sheet_number_on_two_plans_is_a_doubt(self):
        def ident(title, level, no):
            return {"id": 1, "kind": "תוכנית", "discipline": "קונסטרוקטור", "track": "", "building_id": 1, "title": title, "level": level, "sheet_no": no, "floors": set()}
        roof = ident("תכנית תקרה במפלס +14.40", 14.4, "9000F(4)-08")
        self.assertEqual("doubt", R.match_doc(ident("תכנית ביסוס", None, "9000F(4)-08"), [roof])[0])
        self.assertEqual("same", R.match_doc(ident("תוכנית תקרה במפלס +14.40", 14.4, "9000F(4)-08"), [roof])[0])
        # the same words on another level, and the reinforcement of the same level, are other plans
        self.assertEqual("new", R.match_doc(ident("תכנית תקרה במפלס +11.10", 11.1, "9000F(3)-07"), [roof])[0])
        self.assertEqual("new", R.match_doc(ident("תכנית תקרת ברזל במפלס +14.40", 14.4, "9000B(4)-18"), [roof])[0])

    def test_sizes(self):
        f = R.normalize({"kind": "רשימה", "title": "אלומיניום", "items": [
            {"code": "2.10B", "qty": "3", "marks": "3", "size_table": "112x205", "size_sheet": "112/143"},
            {"code": "3.1B", "qty": "4", "marks": "4", "size_table": "190/190", "size_sheet": "190/190/110"},
            {"code": "1.12B", "qty": "2", "marks": "1", "size_table": "", "size_sheet": "209+119/270"}],
            "mismatches": [{"text": "פריט 2.10B מידה שונה", "before_order": True}]})
        got = R.find_issues(f, "29.04.26 רשימה.pdf")
        self.assertEqual(["פריט 2.10B: בטבלה 112x205, בגיליון הפריט 112/143", "פריט 1.12B: כמות 2 בטבלה, סימון אחד בתוכנית"], [i["text"] for i in got])
        self.assertTrue(all(i["order"] for i in got))

    def test_floors_are_never_named_by_order(self):
        rows = R.floor_rows([-4.55, 0.10, 4.5, 7.8], [{"rel": 0.1, "key": "g", "label": ""}])
        self.assertEqual([(7.8, ""), (4.5, ""), (0.1, "g"), (-4.55, "")], [(r["rel"], r["key"]) for r in rows])
        self.assertEqual("roof", R.floor_rows([0.1, 4.5], [{"rel": 4.5, "key": "roof", "label": ""}])[0]["key"])
        self.assertEqual([""], [r["key"] for r in R.floor_rows([7.8], [])])

    def test_compare_lists(self):
        def f(items):
            return R.normalize({"items": items})
        d = R.compare(f([{"code": "1", "qty": "3"}, {"code": "3", "qty": "1"}]), f([{"code": "1", "qty": "2"}, {"code": "2", "qty": "1"}]))
        self.assertEqual((["3"], ["2"], [("1", "2", "3")]),
                         ([i["code"] for i in d["added"]], [i["code"] for i in d["removed"]], [(c["code"], c["diff"][0]["old"], c["diff"][0]["new"]) for c in d["changed"]]))

    def test_readers_of_text_formats(self):
        dxf = "0\nSECTION\n0\nTEXT\n1\nמהדורה 3 ±0.00=+14.70\n0\nLINE\n1\nno\n0\nEOF".encode()
        self.assertEqual({"sheet_no": "", "edition": "3", "zero_abs": "14.70"}, plan_reader.read(dxf, ".dxf")[0])


class Register(AppTestCase):
    def setUp(self):
        super().setUp()
        self.sheets = {}
        waits = mock.patch.object(P, "FIRST_BY_ITSELF", False)  # most tests follow an edition through a person's approval
        waits.start()
        self.addCleanup(waits.stop)
        patch = mock.patch.object(plan_reader, "read", side_effect=lambda data, ext, hint="": (self.sheets[data], "claude") if data in self.sheets else ({}, ""))
        patch.start()
        self.addCleanup(patch.stop)

    def send(self, c, fields, name="p.pdf", site=1, data=None, **form):
        data = data or b"%PDF-1.4 " + json.dumps([fields, name], ensure_ascii=False).encode()
        self.sheets[data] = fields
        return c.post(f"/sites/{site}/plans/upload", data={"file": (io.BytesIO(data), name), **form}, content_type="multipart/form-data", follow_redirects=True)

    def rows(self, sql, *a):
        with A.app.app_context():
            return [tuple(r) for r in A.db().execute(sql, a).fetchall()]

    def confirm(self, c, eid, doc="new", then="approve", **more):
        with A.app.app_context():
            e = A.db().execute("SELECT * FROM plan_editions WHERE id=?", (eid,)).fetchone()
            f = P.edition_fields(e)
            level = R.level_text(P._level_of(f))
        return c.post(f"/plan-editions/{eid}/review", data={"kind": f["kind"], "title": f["title"], "discipline": f["discipline"], "sheet_no": f["sheet_no"],
                      "edition": f["edition"], "edition_date": R._heb(f["edition_date"]), "stage": f["stage"], "track": f["track"], "office": f["office"],
                      "level": level, "floors": ", ".join(f["floors"]), "building_id": f.get("building_id") or "", "doc": doc, "then": then, **more}, follow_redirects=True)

    def states(self):
        return self.rows("SELECT title, edition, state FROM plan_editions ORDER BY id")

    def test_office_is_confirmed_once_and_heights_are_read(self):
        c = self.login("sup@test")
        self.send(c, sheet("תכנית תקרה במפלס +0.10", "+0.10", "9000F(0)-04"), "a.pdf")
        self.send(c, sheet("תכנית תקרה במפלס +4.50", "+4.50", "9000F(1)-05"), "b.pdf")
        self.assertEqual(["review", "review"], [s[2] for s in self.states()])
        self.confirm(c, 1)
        self.assertEqual(["current", "pending"], [s[2] for s in self.states()])  # the second waited only for the office
        self.send(c, sheet("תכנית תקרה במפלס -4.55", "-4.55", "9000F(-1)-03"), "c.pdf")
        self.assertEqual("pending", self.states()[2][2])
        c.post("/sites/1/plans/approve", data={"edition": ["2", "3"]})
        html = c.get("/sites/1/plans").get_data(as_text=True)
        for words in ("+4.50", "19.20", "14.80", "10.15"):
            self.assertIn(words, html)
        for words in ("<b>קומה", "<b>מרתף", "<b>קרקע"):  # no plan names the floors: the level stands for the name
            self.assertNotIn(words, html)

    def test_floor_name_comes_from_the_words_of_a_plan(self):
        c = self.login("sup@test")
        self.send(c, sheet("תכנית תקרה במפלס +4.50", "+4.50", "1"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תכנית קומה 2", "+4.50", "A-1", office="אדריכלי דוגמה", discipline="אדריכל"), "b.pdf")
        self.confirm(c, 2)
        self.assertIn("<b>קומה 2</b>", c.get("/sites/1/plans").get_data(as_text=True))
        self.send(c, sheet("תכנית קומה 3", "+4.50", "E-1", office="חשמל דוגמה", discipline="חשמל"), "c.pdf")
        self.confirm(c, 3)
        html = c.get("/sites/1/plans").get_data(as_text=True)  # two plans disagree: no name is picked
        self.assertNotIn("<b>קומה 2</b>", html)
        self.assertNotIn("<b>קומה 3</b>", html)

    def test_ground_floor_called_just_karka(self):
        floors = lambda title, **more: P.doc_floors({"title": title, **more})
        for title in ("התבור 44 קרקע מערכות ביוב, ניקוז וקווי מים ראשיים", "שרוולים ופטחים עבור צינורים לקומה קרקע", "בניין - קומת קרקע", "קרקע"):
            self.assertEqual(["g"], floors(title), title)
        self.assertEqual(["g"], floors("ביוב", floors=["קרקע"]))
        for title in ("דוח קרקע", "מתווה לאיטום תת קרקע", "סקר קרקע וגז", "עוגני קרקע", "תקרת קרקע", "המלצות יועץ קרקע"):
            self.assertEqual([], floors(title), title)
        self.assertEqual([], floors("קרקע, חוות דעת", discipline="קרקע"))

        c = self.login("sup@test")
        self.send(c, sheet("תכנית קומת קרקע", "+0.00", "A-1", office="אדריכלי דוגמה", discipline="אדריכל"), "a.pdf")
        self.confirm(c, 1)
        pipes = sheet("התבור 44 קרקע מערכות ביוב", "", "GF-PL-FL", "4", discipline="אינסטלציה", edition_date="10.06.2026", floors=["קרקע"])
        self.send(c, pipes, "b.pdf")
        self.confirm(c, 2)

        def on_its_floor():
            html = c.get("/sites/1/plans?part=plans").get_data(as_text=True)
            self.assertIn("מערכות ביוב", html)
            return "<h2>תוכניות נוספות" not in html
        self.assertTrue(on_its_floor())
        with A.app.app_context():  # taken in before this rule: put in its place by itself
            A.db().execute("UPDATE plan_docs SET floors='[]' WHERE sheet_no='GF-PL-FL'")
            A.db().commit()
        self.assertFalse(on_its_floor())
        with A.app.app_context():
            A.db().execute("DELETE FROM app_settings WHERE key='plan_rules'")
            A.db().commit()
            P.again_by_new_rules()
        self.assertTrue(on_its_floor())
        # sent again: the answer says which plan it is and where it stands
        html = self.send(c, pipes, "b.pdf").get_data(as_text=True)
        for words in ("כבר נמצא כאן", "התבור 44 קרקע מערכות ביוב", "קרקע, מהדורה 4", "10.06.26"):
            self.assertIn(words, html)

    def test_height_is_never_carried_over(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +0.10", "+0.10", "1"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "2", zero_abs=""), "b.pdf")
        self.confirm(c, 2)
        html = c.get("/sites/1/plans").get_data(as_text=True)
        self.assertIn("14.80", html)
        self.assertNotIn("19.20", html)
        self.assertIn("לא כתוב בתוכנית", html)

    def test_height_beside_the_level_wins_and_a_conflict_is_asked(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "1"), "a.pdf")
        self.confirm(c, 1)
        other = sheet("רצפת קומה +4.50", "+4.50", "A-1", office="אדריכלי דוגמה", discipline="אדריכל")
        other["levels"] = [{"name": "קומה 1", "rel": "+4.50", "abs": "19.50"}]
        self.send(c, other, "b.pdf")
        self.assertIn("19.50", self.rows("SELECT text FROM tasks")[-1][0])
        self.assertIn("19.20", self.rows("SELECT text FROM tasks")[-1][0])

    def test_new_edition_replaces_only_after_approval_and_can_be_undone(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2"), "a2.pdf")
        self.assertEqual(["current", "pending"], [s[2] for s in self.states()])
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM plan_docs"))
        c.post("/plan-editions/2/decide", data={"action": "approve"})
        self.assertEqual(["replaced", "current"], [s[2] for s in self.states()])
        self.assertIn("מה השתנה", c.get("/plan-docs/1").get_data(as_text=True))
        c.post("/plan-editions/2/decide", data={"action": "undo"})
        self.assertEqual(["current", "pending"], [s[2] for s in self.states()])
        self.assertIn(("אישור מהדורה",), self.rows("SELECT action FROM audit_log"))

    def test_older_same_number_and_identical_files(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2"), "old.pdf")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3", note="x"), "same.pdf")
        self.assertEqual(["current", "replaced", "review"], [s[2] for s in self.states()])  # an old edition goes to the history, never over the valid one
        self.assertIn("כבר נמצא כאן", self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3"), "a.pdf").get_data(as_text=True))
        self.assertEqual("current", self.states()[0][2])

    def test_a_surely_older_edition_goes_to_the_history_by_itself(self):
        c = self.login("sup@test")
        of = lambda no, day, title="תקרה +4.50", **kw: sheet(title, "+4.50", "05", no, edition_date=day, changes=[{"no": no, "date": day, "text": "עדכון"}], **kw)
        self.send(c, of("3", "1.7.26"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, of("2", "1.5.26"), "b.pdf")
        self.send(c, of("2", "1.5.26", "תקרה +4.50 דירה 22"), "flat.pdf")  # another name: a person decides
        self.assertEqual(["current", "replaced", "review"], [s[2] for s in self.states()])
        self.assertEqual([(1, "אוטומטית")], self.rows("SELECT replaced_by, decided_by FROM plan_editions WHERE id=2"))
        self.assertIn("נשמרה בהיסטוריה לבד", c.get("/plan-docs/1").get_data(as_text=True))
        self.assertIn("/review", c.post("/plan-editions/2/decide", data={"action": "not_old"}).headers["Location"])
        self.assertEqual("review", self.states()[1][2])
        with A.app.app_context():
            P.reconsider(1)
            A.db().commit()
        self.assertEqual("review", self.states()[1][2])  # what a person took out is not put back
        c.post("/plan-editions/2/decide", data={"action": "reject"})
        self.send(c, of("4", "1.8.26"), "d.pdf")
        self.send(c, of("5", "1.9.26"), "e.pdf")
        self.assertEqual(["pending", "pending"], [s[2] for s in self.states()[3:]])
        c.post("/sites/1/plans/approve", data={"edition": ["4", "5"]})
        self.assertEqual(["replaced", "replaced", "current"], [self.states()[i][2] for i in (0, 3, 4)])
        c.post("/plan-editions/5/decide", data={"action": "undo"})
        self.assertEqual(["current", "pending", "pending"], [self.states()[i][2] for i in (0, 3, 4)])

    def test_clear_plans_are_approved_together_and_the_rest_apart(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה א", "", "TA44-100"), "TA44-100 R1.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה ב", "", "TA44-101", edition_date="1.7.26"), "TA44-101 תקרה.pdf")
        self.send(c, sheet("תקרה ג", "", "TA44-102", edition_date="1.7.26"), "TA44-103.pdf")
        self.send(c, sheet("תקרה ד", "", "TA44-104", edition_date="", changes=[]), "x.pdf")
        html = c.get("/sites/1/plans?show=wait").get_data(as_text=True)
        self.assertIn("הכול ברור: 1<", html)
        self.assertIn("כדאי לבדוק לפני אישור: 2<", html)
        self.assertIn("בשם הקובץ כתוב TA44-103, ובתוכנית TA44-102", html)
        self.assertIn("לא נמצא תאריך", html)
        self.assertEqual(1, html.count(" checked"))
        self.assertIn("show=wait", c.post("/sites/1/plans/approve", data={"edition": "2"}).headers["Location"])
        with A.app.app_context():
            f = lambda no, name: P.name_clash({"sheet_no": no}, name)
            self.assertEqual(["", "", "", "ST02"], [f("28", "1604 27.pdf"), f("ST01+ST02", "ST01+ST02.pdf"), f("ק-10-02", "ממד ק-10-02.pdf"), f("ST01", "גליון ST02.pdf")])

    def test_a_valid_plan_whose_file_left_the_folder(self):
        content = {k: b"%PDF-1.4 " + k.encode() for k in "abc"}
        for i, k in enumerate("abc"):
            self.sheets[content[k]] = sheet(f"תקרה {k}", "", f"TA44-10{i}")
        tree = [{"id": k, "name": k + ".pdf", "size": "9", "md5Checksum": k, "folders": ["קונסטרוקציה"]} for k in content]
        self.drive(tree, content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        for i in (1, 2, 3):
            self.confirm(c, i)
        told = lambda: self.rows("SELECT COUNT(*) FROM outbox WHERE body LIKE '%כבר לא בתיקייה%'")[0][0]
        self.assertEqual(["current"] * 3, [s[2] for s in self.states()])
        self.assertNotIn("הקובץ ירד מהתיקייה", c.get("/sites/1/plans").get_data(as_text=True))
        whole = list(tree)
        tree[:] = []
        c.post("/sites/1/plans/scan")  # nothing at all in the folder: the link is wrong
        self.assertEqual([(None,)] * 3, self.rows("SELECT gone FROM plan_editions"))
        tree[:] = [{**whole[0], "folders": ["קונסטרוקציה", "OLD"]}, whole[2]]
        c.post("/sites/1/plans/scan")
        c.post("/sites/1/plans/scan")
        self.assertEqual([("old",), ("gone",), (None,)], self.rows("SELECT gone FROM plan_editions ORDER BY id"))
        html = c.get("/sites/1/plans?show=gone").get_data(as_text=True)
        self.assertIn("הקובץ הועבר לתיקיית OLD", html)
        self.assertIn("הקובץ כבר לא בתיקייה בדרייב", html)
        self.assertEqual(1, told())  # said once, not at every scan
        treat = lambda: (re.findall(r'plans">תוכניות <span class="navcnt[^>]*>(\d+)<', c.get("/sites/1/today").get_data(as_text=True)) or ["0"])[0]
        self.assertEqual("2", treat())  # the number beside the page's name in the bar
        c.post("/plan-editions/1/decide", data={"action": "kept"})
        c.post("/plan-docs/2/action", data={"action": "cancel"})
        c.post("/sites/1/plans/scan")
        self.assertEqual("0", treat())
        tree[:] = whole
        c.post("/sites/1/plans/scan")
        self.assertEqual([(None,)] * 3, self.rows("SELECT gone FROM plan_editions"))

    def test_the_menu_says_that_there_is_something_new_in_the_plans(self):
        mark = lambda c, url="/sites/1/today": (re.findall(r'navcnt news"[^>]*>([^<]+)<', c.get(url).get_data(as_text=True).split("</nav>")[0]) or [""])[0]
        c = self.login("sup@test")
        self.assertEqual("", mark(c))
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "a.pdf")  # the upload ends on the plans page
        self.assertEqual("", mark(c))
        self.assertIn("חדש מאז הכניסה הקודמת", c.get("/sites/1/plans").get_data(as_text=True))  # still marked during the visit
        self.confirm(c, 1)

        def long_ago():
            with A.app.app_context():
                A.db().execute("UPDATE bar_visits SET mark=json_set(mark,'$.at','2026-01-02T00:00:00'), prev=json_set(prev,'$.at','2026-01-01T00:00:00')")
                A.db().commit()
        long_ago()
        self.assertEqual("", mark(c))  # approved by the same person
        with A.app.app_context():
            A.db().execute("UPDATE plan_editions SET decided_by='מישהו אחר'")
            A.db().commit()
        self.assertEqual("1", mark(c))
        html = c.get("/sites/1/plans").get_data(as_text=True)
        self.assertIn("תוכנית חדשה בתוקף", html)
        self.assertIn(">חדש<", html)
        self.assertEqual("", mark(c))

    def test_every_page_of_the_bar_says_that_it_has_something_new(self):
        c = self.login("sup@test")
        bar = lambda: dict(re.findall(r'href="/sites/1/([a-z-]+)[^"]*">[^<]*<span class="navcnt news"[^>]*>([^<]+)<', c.get("/sites/1/manage").get_data(as_text=True).split("</nav>")[0]))
        self.assertEqual({}, bar())
        with A.app.app_context():
            d = A.db()
            add = lambda no, status, **kw: d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date) VALUES (1,?,'נושא',?,?,'2026-01-01',?)",
                                                     (no, "משימה " + no, status, kw.get("target"))).lastrowid
            add("n1", "פתוחה")
            add("n2", "החלטה")
            d.execute("INSERT INTO meetings(site_id, kind, title, status, staged_rows) VALUES (1,'ביצוע','פרוטוקול חדש','draft','[]')")
            d.execute("INSERT INTO invoices(site_id, invoice_no, month, created_at) VALUES (1,9,'2026-11','2999-01-01T00:00')")
            d.commit()
        got = bar()
        self.assertEqual({"search": "2", "protocol-desk": "1", "payments": "1"}, got)  # the decisions are a tab of the tasks page
        with A.app.app_context():
            pages = {A.app.view_functions[p]: p for p in A.bar_news.PAGES}
        with A.app.test_request_context():
            urls = {p: A.url_for(p, site_id=1) for p in pages.values()}
        html = c.get(urls["site_search"]).get_data(as_text=True)
        self.assertIn("משימה חדשה", html)
        self.assertNotIn("newsbox", c.get(urls["site_search"] + "?q=x").get_data(as_text=True).split("</header>")[1])
        for p in ("recipient_file", "protocol_desk"):
            self.assertIn('class="newsbox"', c.get(urls[p]).get_data(as_text=True), p)
        self.assertEqual(1, len(bar()))  # only the invoice was not looked at yet

    def test_a_task_that_is_done_leaves_the_list_of_what_is_new(self):
        c = self.login("sup@test")
        with A.app.app_context():
            url = next(r.rule for r in A.app.url_map.iter_rules() if r.endpoint == "site_search").replace("<int:site_id>", "1")
        old = self.task("ישנה")
        c.get(url)
        ids = [self.task(w) for w in ("חדשה שבוצעה", "חדשה שבוטלה", "חדשה פתוחה")]
        with A.app.app_context():
            d = A.db()
            for i, status in ((ids[0], "בוצע"), (ids[1], "בוטלה"), (old, "בוצע")):
                d.execute("UPDATE tasks SET status=? WHERE id=?", (status, i))
                A.log_task_status(i, status, "מישהו אחר")
            d.commit()
        news = c.get(url).get_data(as_text=True).split('class="newsbox"')[1].split("</section>")[0]
        self.assertEqual(["חדשה פתוחה"], re.findall(r"<b>([^<]+)</b>", news))
        self.assertIn('news">1<', news)

    def task(self, text):
        with A.app.app_context():
            i = A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) VALUES (1,?,'נושא',?,'פתוחה','2026-01-01')", (text, text)).lastrowid
            A.db().commit()
            return i

    def test_the_last_edition_is_marked_and_the_link_leads_to_its_file(self):
        content = {"a": b"%PDF-1.4 a", "b": b"%PDF-1.4 b"}
        for no, k in (("1", "a"), ("2", "b")):
            self.sheets[content[k]] = sheet("תקרה +4.50", "+4.50", "05", no, edition_date=f"1.{no}.26")
        file = lambda i, k: {"id": i, "name": "05.pdf", "size": "9", "md5Checksum": k, "folders": ["קונסטרוקציה"], "webViewLink": "https://drive.google.com/file/d/" + i}
        tree, by_id = [file("f1", "a")], {"f1": content["a"]}
        self.drive(tree, by_id)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        self.confirm(c, 1)
        links = lambda: self.rows("SELECT edition, drive_url, drive_live FROM plan_editions ORDER BY id")
        url = "https://drive.google.com/file/d/"
        self.assertEqual([("1", url + "f1", 1)], links())
        tree[:] = [file("f9", "a")]  # the same file, uploaded again
        by_id["f9"] = content["a"]
        c.post("/sites/1/plans/scan")
        self.assertEqual([("1", url + "f9", 1)], links())
        tree[:] = [file("f9", "b")]  # a later edition, in the place of the same file
        by_id["f9"] = content["b"]
        c.post("/sites/1/plans/scan")
        self.assertEqual([("1", url + "f9", 0), ("2", url + "f9", 1)], links())
        lists = c.get("/sites/1/plans/list").get_data(as_text=True)
        self.assertIn("בתוקף עד האישור: מהדורה 1", lists)
        self.assertEqual(1, lists.count("הקובץ בדרייב"))
        self.assertIn(url + "f9", str([[x.hyperlink.target for x in r if x.hyperlink] for r in openpyxl.load_workbook(io.BytesIO(c.get("/sites/1/plans/list.xlsx").data)).active]))
        self.assertIn("זו לא הגרסה האחרונה. מהדורה 2 מחכה לאישור", c.get("/plan-editions/1/sheet").get_data(as_text=True))
        self.assertEqual(1, c.get("/plan-docs/1").get_data(as_text=True).count("הגרסה האחרונה</span>"))
        c.post("/plan-editions/2/decide", data={"action": "approve"})
        self.assertIn("מהדורה 2 בתוקף", c.get("/plan-editions/1/sheet").get_data(as_text=True))
        from urllib.parse import unquote
        said = lambda i: unquote(c.get(f"/plan-editions/{i}/open", follow_redirects=True).headers["Content-Disposition"])
        self.assertTrue(said(2).startswith("attachment"))  # a press on a plan downloads it (the user's rule of 2026-12-27)
        self.assertNotIn("לא הגרסה", said(2))
        self.assertIn("לא הגרסה האחרונה", said(1))  # the name is all that goes along with the file
        self.assertTrue(c.get("/plan-editions/2/file").headers["Content-Disposition"].startswith("inline"))
        self.assertNotIn("זו לא הגרסה", c.get("/plan-editions/2/sheet").get_data(as_text=True))

    def test_the_first_edition_is_valid_by_itself_and_a_replacement_waits(self):
        c = self.login("sup@test")
        with mock.patch.object(P, "FIRST_BY_ITSELF", True):
            self.send(c, sheet("תקרה +0.10", "+0.10", "01", "1"), "a.pdf")
            self.assertEqual("review", self.states()[0][2])  # the office is confirmed once by a person
            self.confirm(c, 1)
            self.send(c, sheet("תקרה +4.50", "+4.50", "07", "3"), "b.pdf")  # no date: valid, and says so
            self.assertEqual(("current", P.FIRST), self.rows("SELECT state, decided_by FROM plan_editions WHERE id=2")[0])
            self.assertIn("לא נמצא תאריך", c.get("/plan-docs/2").get_data(as_text=True))
            self.assertIn("נכנסה לתוקף לבד", c.get("/plan-docs/2").get_data(as_text=True))
            self.assertRegex(c.get("/sites/1/plans").get_data(as_text=True), "יש מה לבדוק|סוגיה אחת לבדיקה")
            self.send(c, sheet("תקרה +0.10", "+0.10", "01", "2"), "a2.pdf")
            self.assertEqual(["current", "current", "pending"], [s[2] for s in self.states()])
            c.post("/plan-editions/3/decide", data={"action": "approve"})
            c.post("/plan-editions/3/decide", data={"action": "undo"})
            self.assertEqual(["current", "current", "pending"], [s[2] for s in self.states()])
            c.post("/plan-editions/2/decide", data={"action": "undo"})
            self.send(c, sheet("תקרה +7.80", "+7.80", "03", "1"), "d.pdf")
            self.assertEqual(["current", "pending", "pending", "current"], [s[2] for s in self.states()])  # taken back by a person: it waits

    def test_of_several_first_editions_the_last_is_taken(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +0.10", "+0.10", "01", "1"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "02", "3"), "b3.pdf")
        self.send(c, sheet("תקרה +4.50", "+4.50", "02", "5"), "b5.pdf")
        self.assertEqual(["current", "pending", "pending"], [s[2] for s in self.states()])
        with mock.patch.object(P, "FIRST_BY_ITSELF", True), A.app.app_context():
            P.first_in_force()
        self.assertEqual("current", self.states()[2][2])
        self.assertNotEqual("current", self.states()[1][2])

    def test_an_older_edition_under_another_name_goes_to_the_history(self):
        c = self.login("sup@test")
        now = sheet("תכנית חיזוקים לתקרה +3.81", "+3.81", "TA46-101", "23")
        self.send(c, now, "a.pdf")
        self.confirm(c, 1)
        old = {**sheet("תכנית חיזוקים לתקרת קומת קרקע", "", "TA46-101", "18", note="x"), "levels": []}
        self.send(c, old, "b.pdf")
        self.assertEqual(["current", "replaced"], [s[2] for s in self.states()])
        self.assertEqual((1, P.BY_ITSELF), self.rows("SELECT replaced_by, decided_by FROM plan_editions WHERE id=2")[0])
        self.send(c, {**old, "edition": "24", "title": "תכנית חיזוקים לתקרת קומת קרקע"}, "c.pdf")  # a later one waits for a person
        self.assertEqual("pending", self.states()[2][2])
        ident = lambda title, floors=(): {"title": title, "sheet_no": "A-1", "level": None, "floors": set(floors)}
        self.assertFalse(R.one_plan(ident("חיזוקים דירה 1"), ident("חיזוקים דירה 2")))
        self.assertFalse(R.one_plan(ident("תכנית ביסוס"), ident("תכנית תקרה")))
        self.assertFalse(R.one_plan(ident("תכנית תקרה", "1"), ident("תכנית תקרה", "2")))

    def test_a_sheet_that_was_renamed_is_known_by_its_table_of_changes(self):
        """TA46-101: editions 15 and 18 are 'the ceilings of the ground floor and floor 1', edition 23 is 'ceiling +3.81'."""
        rows = [{"no": n, "date": day, "text": "לביצוע"} for n, day in (("2", "15/09/25"), ("15", "15/04/26"), ("18", "12/07/26"), ("21", "13/08/26"), ("23", "01/10/26"))]
        of = lambda title, level, no, **kw: {**sheet(title, level or "+3.81", "TA46-101", no, edition_date=next(r["date"] for r in rows if r["no"] == no),
                                                     changes=[r for r in rows if int(r["no"]) <= int(no)], **kw), **({} if level else {"levels": []})}
        both, now = "התבור 46 - תכנית חיזוקים לתקרת קומת קרקע ותקרת קומה 1", "התבור 46 - תכנית חיזוקים לתקרה +3.81"
        c = self.login("sup@test")
        self.send(c, of(now, "+3.81", "23"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, of(both, "", "15"), "15.pdf")
        self.send(c, of(both, "+3.81", "18"), "18.pdf")
        self.send(c, of(both, "+3.96", "18", note="again"), "18b.pdf")
        self.assertEqual(["current"] + ["replaced"] * 3, [s[2] for s in self.states()])
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM plan_docs"))
        plan = lambda title, no="18", floors=(), changes=rows[:3]: {"title": title, "sheet_no": "TA46-101", "edition": no, "edition_date": "", "changes": changes, "floors": set(floors)}
        last = lambda title, floors=(): plan(title, "23", floors, rows)
        self.assertTrue(R.one_history(plan(both), last(now)))
        self.assertTrue(R.one_history(last(now), plan(both)))
        for a, b in ((plan("התבור 46 - תכנית ביסוס"), last("התבור 46 - תכנית תקרה +14.40")), (plan("תקרה +14.40"), last("תקרה +17.73")),
                     (plan("חיזוקים דירה 1"), last("חיזוקים דירה 2")), (plan("חיזוקים דירה 1"), last("חיזוקים")),
                     (plan(both, floors="1"), last(now, "2")), (plan(both, "17"), last(now)), (plan(both, "23"), last(now)),
                     (plan(both, changes=[{"no": "18", "date": "2026-01-01", "text": ""}]), last(now))):
            self.assertFalse(R.one_history(a, b), (a["title"], b["title"]))

    def test_the_number_of_an_edition_decides_and_a_date_against_it_is_marked(self):
        c = self.login("sup@test")
        with mock.patch.object(P, "FIRST_BY_ITSELF", False):
            self.send(c, sheet("תקרה +4.50", "+4.50", "05", "7", edition_date="01.06.26"), "a.pdf")
            self.confirm(c, 1)
            self.send(c, sheet("תקרה +4.50", "+4.50", "05", "5", edition_date="01.09.26"), "b.pdf")
        self.assertEqual(["current", "replaced"], [s[2] for s in self.states()])
        self.assertIn("התאריכים לא מסתדרים: במהדורה 5", c.get("/plan-docs/1").get_data(as_text=True))

    def test_two_versions_in_doubt_are_shown_together(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3", note="x"), "same.pdf")  # the same edition with another content
        self.send(c, sheet("חתך כללי", "+9.00", "05", "1"), "other.pdf")  # the number belongs to another plan
        self.assertEqual(["current", "review", "review"], [s[2] for s in self.states()])
        for i in (2, 3):
            self.assertIn(f"/plan-editions/{i}/beside/1", c.get(f"/plan-editions/{i}/review").get_data(as_text=True))
        html = c.get("/plan-editions/2/beside/1").get_data(as_text=True)
        self.assertEqual(2, html.count("<iframe"))
        self.assertIn('style="display:none"', c.get("/plan-editions/1/sheet?bare=1").get_data(as_text=True))
        self.assertEqual(404, self.login("cons@test").get("/plan-editions/2/beside/1").status_code)  # a file not checked yet

    def test_an_edition_behind_the_planners_index_says_so(self):
        c = self.login("sup@test")
        self.send(c, sheet("קרקע", "", "GF-PL-FL", "4"), "a.pdf")
        self.confirm(c, 1)
        with A.app.app_context(), mock.patch.object(P, "_indexes", return_value=[(9, "קונסטרוקטור", {"sheets": [{"no": "GF-PL-FL", "title": "קרקע", "edition": "5", "date": ""}]})]):
            e = A.db().execute("SELECT * FROM plan_editions WHERE id=1").fetchone()
            self.assertEqual("current", e["state"])
            self.assertIn("באינדקס של היועץ רשומה מהדורה 5, וכאן מהדורה 4", P.concerns(e, []))

    def test_an_edition_with_no_mark_that_its_table_calls_for_execution_replaces(self):
        """ST01+ST02: edition 26 carries no mark of a stage, and its row in the table of changes says 'for execution'."""
        c = self.login("sup@test")
        self.send(c, sheet("גליון מדרגות", "+3.30", "ST01+ST02", "16"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("גליון מדרגות", "+3.30", "ST01+ST02", "26", stages=[], changes=[{"no": "26", "date": "30.07.26", "text": "עדכון תכניות לביצוע"}]), "b.pdf")
        c.post("/plan-editions/2/decide", data={"action": "approve"})
        self.assertEqual(["replaced", "current"], [s[2] for s in self.states()])
        with A.app.app_context():  # as it was approved before
            A.db().execute("UPDATE plan_editions SET state='current', replaced_by=NULL WHERE id=1")
            A.db().execute("DELETE FROM app_settings WHERE key='plan_rules'")
            A.db().commit()
            P.again_by_new_rules()
        self.assertEqual(["replaced", "current"], [s[2] for s in self.states()])
        self.assertEqual([(2,)], self.rows("SELECT replaced_by FROM plan_editions WHERE id=1"))

    def test_for_review_edition_does_not_replace_execution(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "1"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2", stages=["לעיון"]), "b.pdf")
        c.post("/plan-editions/2/decide", data={"action": "approve"})
        self.assertEqual(["current", "current"], [s[2] for s in self.states()])
        with A.app.test_request_context():
            self.assertEqual("1", P.site_plans(1)[0]["current"]["edition"])

    def test_mismatches_open_one_task_and_a_corrected_edition_suggests_closing(self):
        c = self.login("sup@test")
        bad = sheet("תכנית ביסוס", "", "08", "2", changes=[{"no": "1", "date": "10.1.24", "text": "לביצוע"}], stages=["למכרז", "לביצוע"])
        self.send(c, bad, "a.pdf")
        self.assertEqual([("פתוחה", "תוכניות")], self.rows("SELECT status, topic FROM tasks"))
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM task_subitems"))  # two stages marked is not about the version
        self.assertEqual([], self.rows("SELECT * FROM task_assignments"))  # the engineer is not among the contacts: nobody is guessed
        self.assertEqual([(OFFICE,)], self.rows("SELECT assignee_text FROM tasks"))
        self.confirm(c, 1)
        self.assertEqual([], self.rows("SELECT * FROM task_closure_pending"))
        today = c.get("/sites/1/today").get_data(as_text=True)
        self.assertNotIn("g-plans", today)  # whoever manages the plans has it on the plans page only
        self.assertNotIn("מהדורה 2 לא רשומה", today)
        self.assertIn("מהדורה 2 לא רשומה", c.get("/sites/1/plans?show=ask").get_data(as_text=True))
        c.post("/plan-editions/1/decide", data={"action": "undo"})
        c.post("/plan-editions/1/decide", data={"action": "reread"})
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM tasks"))  # read again: not asked again
        c.post("/plan-editions/1/decide", data={"action": "approve"})
        good = sheet("תכנית ביסוס", "", "08", "3", changes=[{"no": "3", "date": "1.7.26", "text": "עדכון"}])
        self.send(c, good, "b.pdf")
        self.assertEqual([(1,)], self.rows("SELECT task_id FROM task_closure_pending"))
        self.assertIn("תוקן בתוכנית חדשה", c.get("/sites/1/today").get_data(as_text=True))
        self.assertEqual(200, c.get("/tasks/1").status_code)

    def person(self, email, role, org, site_role="יועצים", site=1):
        with A.app.app_context():
            cid = A.db().execute("INSERT INTO contacts(email, first_name, last_name, role, org) VALUES (?,?,'',?,?)", (email, email, role, org)).lastrowid
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)", (site, cid, site_role))
            A.db().commit()
        return cid

    def responsible(self):
        return self.rows("SELECT t.assignee_text, c.email FROM tasks t LEFT JOIN task_assignments a ON a.task_id=t.id AND a.is_responsible=1 LEFT JOIN contacts c ON c.id=a.contact_id ORDER BY t.id")

    def test_questions_go_to_the_planner_of_the_sheet(self):
        self.person("arch@test", "אדריכל", "דוגמה אדריכלים")
        self.person("other@test", "קונסטרוקטור", "משרד אחר מהנדסים")  # another office of the same trade
        self.person("lead@test", "קונסטרוקטור", "דוגמה", "מפקח")
        self.person("worker@test", "קונסטרוקטור", "דוגמה מהנדסים")
        self.person("eng@test", "קונסטרוקטור", OFFICE)
        c = self.login("sup@test")
        self.send(c, sheet("תכנית ביסוס", "", "08", "2", changes=[{"no": "1", "date": "10.1.24", "text": "לביצוע"}]), "a.pdf")
        self.assertEqual([("eng@test", "eng@test")], self.responsible())

    def test_tasks_opened_on_the_supervisor_move_to_the_planner(self):
        c = self.login("sup@test")
        for i in (1, 2):
            self.send(c, sheet(f"תכנית ביסוס {i}", "", f"0{i}", "2", changes=[{"no": "1", "date": "10.1.24", "text": "לביצוע"}]), f"{i}.pdf")
        sup = self.rows("SELECT id FROM contacts WHERE email='sup@test'")[0][0]
        with A.app.app_context():  # as they were opened until now; the second was given to the supervisor by hand
            A.db().execute("UPDATE tasks SET assignee_text='sup@test'")
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) VALUES (1,?,'sup@test',1,1),(2,?,'',1,1)", (sup, sup))
            A.db().commit()
        eng = self.person("eng@test", "מהנדס", "")  # the card does not tell: chosen in the settings
        self.person("dup@test", "קונסטרוקטור", OFFICE)
        c.post("/sites/1/plans/settings", data={"action": "person_add", "contact": eng, "discipline": "קונסטרוקטור"})
        self.assertEqual([("eng@test", "eng@test"), ("sup@test", "sup@test")], self.responsible())
        self.assertEqual([(1,)], self.rows("SELECT task_id FROM task_status_log WHERE status='שינוי אחראי'"))
        with A.app.app_context():
            self.assertEqual(0, P.reassign_issue_tasks(1))  # nothing more to change
        self.assertIn("eng@test", c.get("/tasks/1").get_data(as_text=True))

    def test_date_of_an_edition_is_its_row_in_the_table_of_changes(self):
        c = self.login("sup@test")
        rows = [{"no": "1", "date": "22.01.26", "text": "לביצוע"}, {"no": "2", "date": "15.04.26", "text": "לביצוע"}, {"no": "3", "date": "13.08.26", "text": "לביצוע"}]
        self.send(c, sheet("קומה6", "+17.50", "TA44-106", "3", edition_date="22/01/26", doc_date="22/01/26", changes=rows), "a.pdf")
        date = lambda: self.rows("SELECT edition_date FROM plan_editions")
        self.assertEqual([("2026-08-13",)], date())
        self.confirm(c, 1)
        html = c.get("/sites/1/plans/list").get_data(as_text=True)
        self.assertIn("13.08.26</td>", html)
        self.assertIn("2 שינויים קודמים", html)
        self.assertEqual("2026-09-01", R.normalize({"edition": "3", "edition_date": "1.9.26", "changes": rows})["edition_date"])  # a date of its own stays
        with A.app.app_context():  # as it was read until now
            d = A.db()
            f = json.loads(d.execute("SELECT fields FROM plan_editions").fetchone()[0])
            d.execute("UPDATE plan_editions SET edition_date='2026-01-22', fields=?", (json.dumps({**f, "edition_date": "2026-01-22"}),))
            d.execute("DELETE FROM app_settings WHERE key='plan_dates_by_table'")
            d.commit()
        A.init_db()
        self.assertEqual([("2026-08-13",)], date())

    def test_plan_task_opens_the_sheet_and_leads_to_its_approval(self):
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().commit()
        c = self.login("sup@test")
        # as the office writes them: no space before the number, and a number that only stands for a missing one
        plan = sheet("קומה6", "+17.50", "TA44-106", "3", project="התבור44", job_no="9999", changes=[{"no": "1", "date": "10.1.24", "text": "לביצוע"}])
        self.send(c, plan, "קומה 6 התבור 44.pdf")
        self.assertEqual([("44", "f6")], self.rows("SELECT place_building, place_floor FROM tasks"))
        self.assertNotIn("לא זוהתה", self.rows("SELECT reasons FROM plan_editions")[0][0] or "")
        html = c.get("/tasks/1").get_data(as_text=True)
        for words in ('href="/plan-editions/1/open"', "הורדת התוכנית", 'href="/plan-editions/1/review"', "לפי התוכנית"):
            self.assertIn(words, html)
        self.assertEqual(302, c.get("/plan-editions/1/open").status_code)
        self.assertIn('href="/plan-editions/1/open"', c.get("/sites/1/plans?show=check").get_data(as_text=True))
        other = self.login("owner@test").get("/tasks/1").get_data(as_text=True)  # not checked yet: only who approves sees the sheet
        self.assertNotIn("/plan-editions/1/", other)

        def place(floor):
            with A.app.app_context():
                A.db().execute("UPDATE tasks SET place_floor=?", (floor,))
                P.reassign_issue_tasks(1)
                A.db().commit()
            return self.rows("SELECT place_floor FROM tasks")
        self.assertEqual([("f6",)], place(None))  # opened before the floor was kept
        self.assertEqual([("",)], place(""))      # a person chose no floor
        self.confirm(c, 1)
        with A.app.app_context():
            self.assertEqual([], P.site_marks(1)["jobs"])

    def test_changed_architect_plan_flags_the_list_of_its_floor(self):
        c = self.login("sup@test")
        self.send(c, sheet("קומה 1", "+4.50", "A1", office="אדריכלי דוגמה", discipline="אדריכל", floors=["קומה 1"]), "a.pdf")
        self.confirm(c, 1)
        self.send(c, {"kind": "רשימה", "title": "רשימת אלומיניום", "discipline": "אלומיניום", "office": "אדריכלי דוגמה", "edition": "24", "floors": ["קומה 1"], "stages": ["לביצוע"]}, "l.pdf")
        self.confirm(c, 2)
        self.send(c, sheet("קומה 1", "+4.50", "A1", "2", office="אדריכלי דוגמה", discipline="אדריכל", floors=["קומה 1"]), "a2.pdf")
        c.post("/plan-editions/3/decide", data={"action": "approve"})
        self.assertIn("התחלפה", self.rows("SELECT recheck FROM plan_docs WHERE kind='רשימה'")[0][0])
        self.assertIn("לבדוק התאמה", c.get("/sites/1/plans").get_data(as_text=True))
        c.post("/plan-docs/2/action", data={"action": "checked"})
        self.assertEqual([(None,)], self.rows("SELECT recheck FROM plan_docs WHERE kind='רשימה'"))

    def test_a_new_edition_of_a_list_replaces_the_old_and_asks_nothing_of_other_lists(self):
        c = self.login("sup@test")
        def lst(title, no):
            return {"kind": "רשימה", "title": title, "discipline": "אדריכל", "office": "אדריכלי דוגמה", "edition": no, "floors": ["קומה 1"], "stages": ["לביצוע"]}
        for i, f in enumerate((lst("רשימת נגרות", "26"), lst("רשימת אלומיניום", "21"), lst("רשימת אלומיניום", "24")), 1):
            self.send(c, f, f"{i}.pdf")
            self.confirm(c, i) if i < 3 else c.post("/plan-editions/3/decide", data={"action": "approve"})
        self.assertEqual(["current", "replaced", "current"], [s[2] for s in self.states()])
        self.assertEqual([(None,), (None,)], self.rows("SELECT recheck FROM plan_docs"))
        self.send(c, lst("רשימת אלומיניום", "22"), "4.pdf")
        self.assertEqual("replaced", self.states()[3][2])  # an older one goes to the history by itself
        with A.app.app_context():  # a mark from before, and one that a plan put
            A.db().execute("INSERT INTO plan_docs(site_id, kind, discipline, title) VALUES (1,'תוכנית','אדריכל','קומה 1')")
            A.db().execute("UPDATE plan_docs SET recheck='\"רשימת אלומיניום\" התחלפה למהדורה 24' WHERE id=1")
            A.db().execute("UPDATE plan_docs SET recheck='\"קומה 1\" התחלפה למהדורה 2' WHERE id=2")
            A.db().execute("DELETE FROM app_settings WHERE key='plan_rules'")
            A.db().commit()
            P.again_by_new_rules()
        self.assertEqual([None, '"קומה 1" התחלפה למהדורה 2'], [r[0] for r in self.rows("SELECT recheck FROM plan_docs WHERE id<3 ORDER BY id")])

    def test_planner_uploads_only_in_own_discipline_and_approves_nothing(self):
        cons = self.login("cons@test")
        self.assertEqual(403, self.send(cons, sheet("x"), discipline="תרמי").status_code)
        cid = self.db_val("SELECT id FROM contacts WHERE email='cons@test'")
        self.login("sup@test").post("/sites/1/plans/settings", data={"action": "person_add", "contact": cid, "discipline": "תרמי"})
        cons = self.login("cons@test")
        self.assertEqual(403, self.send(cons, sheet("x"), discipline="חשמל").status_code)
        html = self.send(cons, sheet("דוח תרמי", discipline="תרמי"), "t.pdf", discipline="תרמי").get_data(as_text=True)
        self.assertIn("קבצים שהעליתי", html)
        for url in ("/plan-editions/1/decide", "/sites/1/plans/approve", "/sites/1/plans/scan"):
            self.assertEqual(403, cons.post(url, data={"action": "approve"}).status_code)
        self.assertEqual(403, cons.get("/plan-editions/1/review").status_code)
        self.assertEqual(200, cons.get("/plan-editions/1/file").status_code)
        self.assertEqual(404, self.login("owner@test").get("/plan-editions/1/file").status_code)  # not checked yet
        self.assertEqual(403, self.send(self.login("owner@test"), sheet("y"), "y.pdf", discipline="תרמי").status_code)

    def test_other_site_is_closed(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('ZZLEAK')")
            A.db().commit()
        self.send(self.login("admin@test"), sheet("ZZLEAK plan"), "z.pdf", site=2)
        c = self.login("sup@test")
        for url in ("/plan-editions/1/file", "/plan-editions/1/review", "/sites/2/plans"):
            self.assertIn(c.get(url).status_code, (403, 404))
        self.assertNotIn("ZZLEAK", c.get("/sites/1/plans").get_data(as_text=True))
        self.confirm(self.login("admin@test"), 1)
        self.assertIn(self.login("sup@test").get("/plan-docs/1").status_code, (403, 404))
        self.send(self.login("sup@test"), sheet("שלי"), "m.pdf")
        r = self.confirm(self.login("sup@test"), 2, doc="1")  # a plan of the other site is not a choice
        self.assertEqual("review", self.states()[1][2])
        self.assertEqual(200, r.status_code)

    def test_files_that_are_not_what_they_say(self):
        c = self.login("sup@test")
        for name, data in (("a.exe", b"MZ"), ("a.pdf", b"<html>"), ("a.dwg", b"zz")):
            c.post("/sites/1/plans/upload", data={"file": (io.BytesIO(data), name)}, content_type="multipart/form-data")
        self.assertEqual([], self.states())

    def test_drawing_file_joins_its_sheet(self):
        c = self.login("sup@test")
        dwg = {"file": (io.BytesIO(b"AC1032 x"), "k-05.dwg")}
        c.post("/sites/1/plans/upload", data=dwg, content_type="multipart/form-data")
        self.assertEqual("review", self.states()[0][2])  # nobody can read it alone
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "k-05.pdf")
        self.assertEqual(1, len(self.states()))
        self.assertEqual([(".dwg",)], self.rows("SELECT ext FROM plan_files"))
        eid = self.rows("SELECT id FROM plan_editions")[0][0]
        self.assertEqual(b"AC1032 x", c.get(f"/plan-editions/{eid}/file?f=1").data)

    def test_two_buildings_need_a_building(self):
        with A.app.app_context():
            for n, k in (("בית העמודים", ""), ("התבור 44", "44")):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (n, k))
            A.db().commit()
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "1", building="התבור 44", zero_abs="20.00"), "a.pdf")
        self.send(c, sheet("תקרה +4.50", "+4.50", "1", building="בית העמודים", zero_abs="11.00"), "b.pdf")
        self.send(c, sheet("תקרה +7.80", "+7.80", "2"), "c.pdf")
        self.assertIn("לאיזה בניין", self.rows("SELECT reasons FROM plan_editions")[2][0])
        self.confirm(c, 1)
        c.post("/sites/1/plans/approve", data={"edition": ["2"]})
        self.assertEqual([(2,)], self.rows("SELECT COUNT(*) FROM plan_docs"))
        self.assertEqual([], self.rows("SELECT * FROM tasks"))  # another height in another building is normal
        self.assertIn("15.50", c.get("/sites/1/plans?b=1").get_data(as_text=True))
        self.assertIn("24.50", c.get("/sites/1/plans?b=2").get_data(as_text=True))

    def test_one_sheet_number_on_two_plans_is_asked_once(self):
        c = self.login("sup@test")
        self.send(c, sheet("תכנית ביסוס", "", "9000F(4)-08"), "a.pdf")
        self.send(c, sheet("תקרה +14.40", "+14.40", "9000F(4)-08"), "b.pdf")
        self.confirm(c, 1)
        self.assertEqual("review", self.states()[1][2])
        self.confirm(c, 2)
        self.assertEqual(["current", "current"], [s[2] for s in self.states()])
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM tasks"))
        self.assertIn("מופיע גם על", self.rows("SELECT text FROM tasks")[0][0])

    def test_plan_pages_keep_the_site_menu(self):
        c = self.login("sup@test")
        self.send(c, sheet("תכנית ביסוס", "", "9000F(4)-08"), "a.pdf")
        self.assertIn("/sites/1/today", c.get("/plan-editions/1/review").get_data(as_text=True))
        self.confirm(c, 1)
        self.assertIn("/sites/1/today", c.get("/plan-docs/1").get_data(as_text=True))

    def test_reader_down_keeps_the_file(self):
        with mock.patch.object(plan_reader, "read", side_effect=plan_reader.ReaderUnavailable("x")):
            self.send(self.login("sup@test"), sheet("x"), "a.pdf")
        self.assertEqual("review", self.states()[0][2])
        self.assertEqual(200, self.login("sup@test").get("/plan-editions/1/review").status_code)

    def test_previous_screen_moves_in_once_with_history(self):
        os.makedirs(os.path.join(A.UPLOAD_DIR, "1"))
        with open(os.path.join(A.UPLOAD_DIR, "1", "x.pdf"), "wb") as fh:
            fh.write(b"%PDF old")
        c = sqlite3.connect(A.DB_PATH)
        for v, at in (("1", "2026-01-01T10:00"), ("2", "2026-02-01T10:00")):
            c.execute("INSERT INTO plans(site_id, title, version, file_path, original_name, uploaded_at, discipline, stage) VALUES (1,'חתך',?,'1/x.pdf','x.pdf',?,'בים','לביצוע')", (v, at))
        c.commit()
        c.close()
        A.init_db()
        A.init_db()
        self.assertEqual([("חתך", "1", "replaced"), ("חתך", "2", "current")], self.states())
        self.assertEqual([("ניהול בים",)], self.rows("SELECT discipline FROM plan_docs"))
        s = self.login("cons@test")
        self.assertEqual(b"%PDF old", s.get("/plans/1/file").data)
        self.assertIn("חתך", s.get("/sites/1/plans").get_data(as_text=True))

    def test_drive_scan(self):
        content = {"f1": b"%PDF-1.4 one", "f2": b"%PDF-1.4 old"}
        self.sheets[content["f1"]] = sheet("תקרה +4.50", "+4.50", "05", discipline="", office="משרד")
        tree = [{"id": "f1", "name": "k.pdf", "size": "12", "md5Checksum": "m1", "folders": ["קונסטרוקטור", "תכניות", "ביצוע"]},
                {"id": "f2", "name": "o.pdf", "size": "12", "md5Checksum": "m2", "folders": ["קונסטרוקטור", "OLD"]},
                {"id": "f3", "name": "x.zip", "size": "1", "md5Checksum": "m3", "folders": []}]
        c = self.login("sup@test")
        with mock.patch.object(P.drive_storage, "can_read", return_value=True), mock.patch.object(P.drive_storage, "folder_name", return_value="בית"), mock.patch.object(P.drive_storage, "list_tree", return_value=tree), \
                mock.patch.object(P.drive_storage, "download", side_effect=lambda i: content[i]):
            c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "https://drive.google.com/drive/folders/1AbCdEfGhIjKl?usp=sharing"})
            c.post("/sites/1/plans/scan")
            c.post("/sites/1/plans/scan")
            self.assertEqual([("תקרה +4.50", "1", "review")], self.states())
            f = json.loads(self.rows("SELECT fields FROM plan_editions")[0][0])
            self.assertEqual(("קונסטרוקטור", "ביצוע"), (f["discipline"], f["track"]))
            tree[0] = {**tree[0], "md5Checksum": "m9"}
            content["f1"] = b"%PDF-1.4 two"
            self.sheets[content["f1"]] = sheet("תקרה +4.50", "+4.50", "05", "2", office="משרד")
            with A.app.app_context():
                A.db().execute("UPDATE plan_drive SET last_scan='2026-01-01T00:00'")
                A.db().commit()
            with A.app.test_request_context():
                self.assertEqual([1], P.scan_due())
                self.assertEqual([], P.scan_due())  # scanned just now
            self.assertEqual(2, len(self.states()))
            self.assertEqual(200, c.get("/sites/1/plans/settings").status_code)

    def intake(self, site=1):
        with A.app.app_context():
            return P.intake.progress(site)

    def drive(self, tree, content):
        for p in (mock.patch.object(P.drive_storage, "can_read", return_value=True), mock.patch.object(P.drive_storage, "folder_name", return_value="בית"), mock.patch.object(P.drive_storage, "list_tree", side_effect=lambda i: list(tree)),
                  mock.patch.object(P.drive_storage, "download", side_effect=lambda i: content[i])):
            p.start()
            self.addCleanup(p.stop)

    def test_intake_screen_counts_a_drive_batch(self):
        tree = [{"id": f"f{i}", "name": f"{i}.pdf", "size": "9", "md5Checksum": f"m{i}", "folders": ["אדריכל"]} for i in range(4)] \
            + [{"id": "z", "name": "a.zip", "size": "1", "md5Checksum": "z", "folders": []}]
        content = {f"f{i}": b"%PDF-1.4 " + str(i).encode() for i in range(3)}
        content["f3"] = b"not a pdf"
        for i in range(3):
            self.sheets[content[f"f{i}"]] = sheet(f"תוכנית {i}", "", f"A{i}", discipline="אדריכל", office="משרד")
        self.drive(tree, content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        html = c.post("/sites/1/plans/scan", follow_redirects=True).get_data(as_text=True)
        i = self.intake()
        self.assertEqual((4, 4, 0, 100), (i["total"], i["done"], i["left"], i["pct"]))
        self.assertEqual([("3.pdf", "תוכן הקובץ לא מתאים לסיומת שלו")], [(b["name"], b["why"]) for b in i["bad"]])
        self.assertEqual([("סוג שלא נקלט (ZIP)", ["a.zip"])], [(k["why"], k["names"]) for k in i["skipped"]])
        self.assertEqual([("משרד", 3)], [(o["office"], o["n"]) for o in i["offices"]])
        for words in ("הקליטה הסתיימה", "3.pdf", "אישור אחד משחרר", "ניסיון נוסף"):
            self.assertIn(words, html)
        c.post("/sites/1/plans/scan")  # nothing new: the bad file is not fetched again until it is asked for
        self.assertEqual(4, P.drive_storage.download.call_count)
        content["f3"] = b"%PDF-1.4 good"
        c.post("/sites/1/plans/intake/retry")
        self.assertEqual((4, []), (self.intake()["done"], self.intake()["bad"]))
        self.assertEqual(1, self.intake()["batch"])

    def test_folders_of_a_real_site(self):
        """Names as they are in the office's Drive: a slip of the keyboard, spaces, DWG sets with no sheet beside them."""
        self.assertEqual(["אדריכל", "אינסטלציה", "קונסטרוקטור", "", ""],
                         [R.discipline_of(x, A.PLAN_DISCIPLINES) for x in ("אדריכלות ", "אינסטצליה ", "קונסטרוקציה ", "סט לביצועDWG 2026.03.25", "התבור 44 מרתפים 12.07.26")])
        dwg = b"AC1032 x"
        content = {"d1": dwg + b"1", "p": b"%PDF-1.4 p"}
        self.sheets[content["p"]] = sheet("קומה", "", "A1", discipline="", office="משרד")
        self.drive([{"id": i, "name": n, "size": "9", "md5Checksum": i, "folders": ["אינסטצליה ", sub]} for i, n, sub in
                    (("d1", "\u200fנ 33.dwg", "סט"), ("d2", "נ 17.dwg", "סט"), ("p", "נ 33.pdf", "סט"), ("o", "ישן.pdf", "ישן"))], content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        c.post("/sites/1/plans/scan")
        self.assertEqual([("קומה",)], self.rows("SELECT title FROM plan_editions"))
        self.assertEqual([(".dwg",)], self.rows("SELECT ext FROM plan_files"))
        i = self.intake()
        self.assertEqual((2, [("DWG בלי PDF באותו שם", ["נ 17.dwg"])]), (i["total"], [(k["why"], k["names"]) for k in i["skipped"]]))
        self.assertEqual("אינסטלציה", json.loads(self.rows("SELECT fields FROM plan_editions")[0][0])["discipline"])

    def test_a_building_with_two_names(self):
        """בית העמודים is the site and also what the folders call התבור 46."""
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().commit()
            of = lambda *folders, **kw: P.building_of(1, "בית העמודים", folder=P.folder_building(1, folders), **kw)[0]
            self.assertEqual([2, 1, 1, 2, 2, None], [
                of("אדריכלות ", "בית העמודים"), of("אדריכלות ", "התבור 44 "), of("התבור 44", "בית העמודים - תוכניות ממדים"),
                of("התבור 46  תכנית חיזוקים"), of(building="בית העמודים"), of("אינסטצליה ")])
            self.assertEqual(1, of("התבור 44", building="בית העמודים"))  # the project's name in the building field
        c = self.login("sup@test")
        self.assertIn('value="בית העמודים"', c.get("/sites/1/plans/settings").get_data(as_text=True))
        c.post("/sites/1/plans/settings", data={"action": "buildings", "name-1": "התבור 44", "aka-1": "מגדל צפוני", "name-2": "התבור 46", "aka-2": ""})
        self.assertEqual([("מגדל צפוני",), ("",)], self.rows("SELECT aka FROM plan_buildings"))
        with A.app.app_context():
            self.assertEqual(["התבור 44", ""], [P.folder_building(1, [x]) for x in ("מגדל צפוני", "בית העמודים")])

    def test_the_google_key_is_checked(self):
        """A key that was pasted badly says what is wrong on the settings page, and never shows any of itself."""
        from cryptography.hazmat.primitives import serialization as ser
        from cryptography.hazmat.primitives.asymmetric import rsa
        pem = rsa.generate_private_key(65537, 2048).private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption()).decode()
        info = {"type": "service_account", "project_id": "p", "private_key": pem, "client_email": "reader@p.example", "token_uri": "https://oauth2.googleapis.com/token"}
        good = json.dumps(info, indent=2)
        c = self.login("sup@test")

        def shown(value):
            with mock.patch.dict(os.environ, {"GOOGLE_SERVICE_ACCOUNT_JSON": value}):
                page = c.get("/sites/1/plans/settings").get_data(as_text=True)
            self.assertNotIn(pem[40:80], page)
            return page
        for ok in (good, "\ufeff" + good, f"'{good}'", "GOOGLE_SERVICE_ACCOUNT_JSON=" + good, good.replace("\\n", "\n")):
            page = shown(ok)
            self.assertIn("reader@p.example", page)
            self.assertNotIn("לא תקין", page)
        for bad, why in ((good[:300], "הסוף של קובץ המפתח חסר"), (good[5:], "ההתחלה שלו חסרה"), (good.replace('"type"', "“type”"), "פגום"),
                         ('{"web": {"client_id": "x"}}', "OAuth"), ('{"type": "service_account"}', "client_email"),
                         (json.dumps({**info, "private_key": pem[:200]}), "private_key")):
            page = shown(bad)
            self.assertIn("המפתח של גוגל לא תקין", page)
            self.assertIn(why, page)

    def test_the_intake_screen_says_why_nothing_came(self):
        from googleapiclient.errors import HttpError
        c = self.login("sup@test")
        page = lambda: c.get("/sites/1/plans/intake").get_data(as_text=True)
        self.assertIn("לא הוגדרה לאתר תיקייה", page())
        self.drive([], {})

        def answer(status, body):
            return mock.patch.object(P.drive_storage, "folder_name", side_effect=HttpError(mock.Mock(status=status, reason="x"), json.dumps({"error": {"message": body}}).encode()))
        with answer(403, "Google Drive API has not been used in project 5 before or it is disabled."):
            html = c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"}, follow_redirects=True).get_data(as_text=True)
        for words in ("הסריקה נכשלה", "Google Drive API לא מופעל", "console.cloud.google.com/apis/library/drive", "סרוק עכשיו"):
            self.assertIn(words, html)  # saving the link scans at once and leads to the answer
        self.assertIn("להפעלה בגוגל", c.get("/sites/1/plans/settings").get_data(as_text=True))
        with A.app.app_context():  # the server's clock is UTC, the people's is not
            row = {"folder_id": "x", "last_scan": "2026-12-23T21:36", "last_result": "2 קבצים חדשים"}
            with mock.patch.object(P.intake, "_clock", side_effect=lambda w: w + dt.timedelta(hours=2)):
                self.assertEqual({"kind": "done", "words": "2 קבצים חדשים", "at": "23.12.26 23:36"}, P.scan_state(row))
        for status, words in ((404, "אין גישה לתיקייה"), (503, "גוגל לא זמין")):
            with answer(status, "File not found: ."):
                self.assertIn(words, c.post("/sites/1/plans/scan", follow_redirects=True).get_data(as_text=True))
        self.assertNotIn("console.cloud", page())
        self.assertIn("אין קבצים בתיקייה", c.post("/sites/1/plans/scan", follow_redirects=True).get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("UPDATE plan_drive SET last_result=NULL")
            A.db().commit()
        self.assertIn("נקטעה", page())

    def test_a_linked_folder_of_one_discipline(self):
        with A.app.app_context():
            self.assertEqual("קונסטרוקטור", P.path_hints(1, ["בית העמודים ", "קומה 2"], "קונסטרוקציה ")["folder_discipline"])
            self.assertEqual("אדריכל", P.path_hints(1, ["אדריכלות "], "קונסטרוקציה ")["folder_discipline"])

    def test_scans_asked_for_during_a_scan_are_done_after_it(self):
        ran = []
        with A.app.app_context(), mock.patch.dict(A.app.config, TESTING=False), mock.patch.object(P, "kick_reader"), mock.patch.object(P.threading, "Thread"), \
                mock.patch.object(P, "scan_drive", side_effect=lambda i: ran.append(i) or (i == 1 and P.start_scan([2, 2]))):
            P.start_scan([1])
            P._scan_job()
        self.assertEqual(([1, 2], [], False), (ran, P._scan_wanted, P._scan_lock.locked()))

    def test_a_file_is_read_in_a_process_of_its_own(self):
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        page = canvas.Canvas(buf, pagesize=(3370, 2384))
        page.drawString(100, 100, "sheet no: K-12")
        page.save()
        with mock.patch.dict(os.environ):
            os.environ.pop("ANTHROPIC_API_KEY", None)
            self.assertEqual(("K-12", "text"), (lambda got: (got[0]["sheet_no"], got[1]))(plan_reader.read_apart(buf.getvalue(), ".pdf")))
            with self.assertRaises(plan_reader.ReaderUnavailable):
                plan_reader.read_apart(b"%PDF-1.4 broken", ".pdf")
            with mock.patch.object(plan_reader, "CHILD_MB", 1), self.assertRaises(plan_reader.TooHeavy):
                plan_reader.read_apart(buf.getvalue(), ".pdf")
        with mock.patch.object(plan_reader, "memory_left", return_value=100), self.assertRaises(plan_reader.ServerBusy):
            plan_reader.read_apart(buf.getvalue(), ".pdf")

    def test_a_sheet_too_heavy_to_draw_at_once_is_drawn_by_parts(self):
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        page = canvas.Canvas(buf, pagesize=(10488, 2384))
        page.drawString(100, 100, "sheet no: 31")
        page.save()
        heavy, sent, real = {None}, [], plan_reader._in_child

        def child(data, ext, hint, job):
            if job.get("draw", None) in heavy:
                raise plan_reader.TooHeavy("out of memory")
            if "draw" in job:
                return real(data, ext, hint, job)
            sent.append([b.get("text", b["type"]) for b in job["parts"]["blocks"]] + ([] if job["parts"]["all"] else ["file"]))
            return {"fields": {"title": "x"}, "how": "claude"}

        def in_child(data, ext, hint, job, least=None):  # the first try, of the whole file at once, is always too heavy
            if "block" in job or "text" in job:
                return real(data, ext, hint, job, least)
            if job.get("parts", 1) is None:
                raise plan_reader.TooHeavy("out of memory")
            return child(data, ext, hint, job) if "draw" in job or job["parts"] else None
        with mock.patch.object(plan_reader, "_in_child", in_child), mock.patch.object(plan_reader, "available", return_value=True):
            for heavy in (set(), {0, 1}, set(range(7))):
                self.assertEqual(({"title": "x"}, "claude"), plan_reader.read_apart(buf.getvalue(), ".pdf"))
            with mock.patch.object(plan_reader, "WHOLE_PDF", 10), self.assertRaises(plan_reader.TooHeavy):
                plan_reader.read_apart(buf.getvalue(), ".pdf")
            with self.assertRaises(plan_reader.TooHeavy):
                plan_reader.read_apart(b"x", ".docx")
        full, part, none = sent
        self.assertEqual((14, "Page 1, the whole sheet:", "Page 1, left edge, bottom:"), (len(full), full[0], full[10]))
        self.assertEqual((11, "file"), (len(part), part[-1]))  # what could not be drawn is sent as the file is
        self.assertEqual(["file"], none)
        self.assertEqual(["document"], [b["type"] for b in plan_reader._whole_pdf(b"%PDF heavy")])

    def test_heavy_sheets_with_no_name_are_read_again_once(self):
        c = self.login("sup@test")
        with mock.patch.object(plan_reader, "read", side_effect=lambda *a, **k: ({}, "claude")):
            self.send(c, None, "31.pdf")
        self.assertEqual([("review",)], self.rows("SELECT state FROM plan_editions"))
        self.assertIn("הצעה לפי שם הקובץ", c.get("/plan-editions/1/review").get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("DELETE FROM app_settings WHERE key='plan_heavy_by_parts'")
            A.db().commit()
        with mock.patch.object(plan_reader, "forget") as forget:
            A.init_db()
            A.init_db()
        self.assertEqual((1, [("reading",)]), (forget.call_count, self.rows("SELECT state FROM plan_editions")))

    def test_files_that_were_too_heavy_are_read_again_once(self):
        c = self.login("sup@test")
        with mock.patch.object(plan_reader, "read", side_effect=plan_reader.TooHeavy("x")):
            self.send(c, None, "חזית.pdf")
        state = lambda: self.rows("SELECT state FROM plan_editions")
        self.assertEqual([("review",)], state())
        for want in ("reading", "review"):
            with A.app.app_context():
                if want == "reading":
                    A.db().execute("DELETE FROM app_settings WHERE key='plan_heavy_again'")
                else:
                    A.db().execute("UPDATE plan_editions SET state='review'")
                A.db().commit()
            A.init_db()
            self.assertEqual([(want,)], state())

    def test_sheets_of_one_set_share_a_name(self):
        doc = lambda i, no, ed: {"id": i, "kind": "תוכנית", "discipline": "אדריכל", "building_id": 1, "track": "", "title": "גליון מדרגות", "sheet_no": no, "level": None, "edition": ed}
        self.assertEqual("new", R.match_doc(doc(None, "ST01", "22"), [doc(1, "ST03", "22")])[0])
        self.assertEqual("doubt", R.match_doc(doc(None, "ST01", "23"), [doc(1, "ST03", "22")])[0])  # may be the same sheet with a new number
        self.assertEqual(("same", [1]), R.match_doc(doc(None, "ST03", "23"), [doc(1, "ST03", "22"), doc(2, "ST01", "23")])[:2])

    def test_a_year_that_lost_a_digit(self):
        rows = [{"no": "26", "date": "30.07.2026", "text": ""}, {"no": "27", "date": "17.09.206", "text": ""}]
        for own in ("", "30.07.2026"):
            f = R.normalize({"edition": "27", "edition_date": own, "changes": rows})
            self.assertEqual(("2026-09-17", "2026-09-17"), (f["edition_date"], f["changes"][1]["date"]))
        rows[1]["date"] = "?"  # nothing to mend: another edition's date is not taken for it
        self.assertEqual("", R.normalize({"edition": "27", "edition_date": "30.07.2026", "changes": rows})["edition_date"])
        self.assertEqual("", R.normalize({"edition": "27", "changes": rows})["edition_date"])

    def test_every_screen_counts_the_same(self):
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().commit()
        c = self.login("sup@test")
        self.send(c, sheet("קומה 1", "+3.50", "TA44-101", "1", building="התבור 44"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("קומה 2", "+7.00", "TA44-102", "1", building="התבור 44"), "b.pdf")
        self.send(c, sheet("קומה 2", "+7.00", "TA46-102", "1", building="התבור 46", office="משרד חדש"), "c.pdf")
        self.send(c, sheet("קומה 3", "+9.00", "TA44-103", "1", building="התבור 44", office="משרד אחר"), "d.pdf")
        with A.app.app_context():
            ids = [r[0] for r in A.db().execute("SELECT id FROM plan_buildings WHERE site_id=1 AND name LIKE 'התבור 4%' ORDER BY name")]
        self.assertEqual(2, len(self.rows("SELECT 1 FROM plan_editions WHERE state='review'")))
        tile = lambda html: re.search(r"קבצים לבדיקת פרטים <b>(\d+)</b>", html).group(1)
        page = lambda q: c.get("/sites/1/plans?" + q).get_data(as_text=True)
        whole = page("show=check")  # as the intake screen and the home page link to it
        self.assertEqual("2", tile(whole))
        self.assertIn("כל הבניינים</a>", whole)
        for name in ("התבור 44", "התבור 46"):
            self.assertIn(f" · {name}", whole)
        self.assertEqual(["1", "1"], [tile(page(f"show=check&b={i}")) for i in ids])
        for i in ids:  # the plans page and the list say one number
            shown = re.search(r"(\d+) תוכניות, רשימות וקבצים", page(f"b={i}")).group(1)
            listed = re.search(r"הכול <b>(\d+)</b>", c.get(f"/sites/1/plans/list?b={i}").get_data(as_text=True)).group(1)
            self.assertEqual(listed, shown)

    def test_one_number_and_one_name_are_one_plan_when_a_level_was_missed(self):
        doc = lambda i, level, title="תכנית חיזוקים קומת גג": {"id": i, "kind": "תוכנית", "discipline": "קונסטרוקטור", "building_id": 1, "track": "", "title": title, "sheet_no": "TA46-103", "level": level}
        self.assertEqual(("same", [1]), R.match_doc(doc(None, None), [doc(1, 7.5)])[:2])
        self.assertEqual("doubt", R.match_doc(doc(None, 4.5), [doc(1, 7.5)])[0])
        self.assertEqual("doubt", R.match_doc(doc(None, None, "שינויי דיירים"), [doc(1, 7.5)])[0])

    def test_questions_do_not_stop_a_file_and_go_with_the_plan(self):
        c = self.login("sup@test")
        self.send(c, sheet("קומה 1", "+3.50", "K-1", "1"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("ממד B", None, "", "0", edition_date="", doc_date=""), "b.pdf")
        self.assertEqual("pending", self.states()[1][2])  # no number and no date: said, and not held back
        self.assertIn("לא נמצא מספר תוכנית · לא נמצא תאריך", c.get("/sites/1/plans?show=wait").get_data(as_text=True))
        bad = sheet("תכנית ביסוס", "", "08", "2", edition_date="1.7.26", changes=[{"no": "1", "date": "10.1.24", "text": "לביצוע"}], stages=["לביצוע"])
        self.send(c, bad, "c.pdf")
        text = self.rows("SELECT text FROM plan_issues WHERE edition_id=3")[0][0]
        html = c.get("/sites/1/plans?show=wait").get_data(as_text=True)
        self.assertIn("הכול ברור: 1<", html)  # a question does not hold the approval
        self.assertIn(text, html)
        c.post("/sites/1/plans/approve", data={"edition": "3"})
        doc = self.rows("SELECT doc_id FROM plan_editions WHERE id=3")[0][0]
        for url in (f"/plan-docs/{doc}", "/sites/1/plans/list", "/plan-editions/3/sheet"):
            page = c.get(url).get_data(as_text=True)
            self.assertIn("לבדיקה" if "list" in url else "לפני שימוש", page, url)
            self.assertIn(text[:20], page, url)
        self.assertIn('href="/plan-editions/3/sheet"', c.get(f"/plan-docs/{doc}").get_data(as_text=True))  # the viewer says what to check

    def test_a_file_that_takes_the_server_down_is_not_read_forever(self):
        """The server went down in the middle twice: the third time the file goes to a person. A busy server only waits."""
        c = self.login("sup@test")
        with mock.patch.object(P, "kick_reader"):
            self.send(c, sheet("תקרה", "+4.50", "1"), "a.pdf")
        with A.app.app_context():
            d = A.db()
            for n in (1, 2):  # started, and nothing after it
                self.assertEqual(n, P._claim()["read_starts"])
                self.assertIsNone(P._claim())
                d.execute("UPDATE plan_editions SET read_started='2020-01-01T00:00'")
            d.commit()
            row = P._claim()
            with mock.patch.object(plan_reader, "read", side_effect=AssertionError("must not be read")):
                P.read_edition(row)
            self.assertEqual("review", d.execute("SELECT state FROM plan_editions").fetchone()[0])
            self.assertIn("כבד מדי", d.execute("SELECT reasons FROM plan_editions").fetchone()[0])
            d.execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0")
            for _ in range(5):
                with mock.patch.object(plan_reader, "read", side_effect=plan_reader.ServerBusy("x")):
                    self.assertFalse(P.read_edition(P._claim()))
            self.assertEqual(("reading", 0), tuple(d.execute("SELECT state, read_starts FROM plan_editions").fetchone()))

    def test_no_file_stays_in_reading_for_ever(self):
        """No free memory, no answer, or a reading that gave nothing: each ends with a person, and the screens say what it waits for."""
        c = self.login("sup@test")
        with mock.patch.object(P, "kick_reader"):
            self.send(c, sheet("תקרה", "+4.50", "1"), "a.pdf")
        row = lambda: A.db().execute("SELECT state, reasons, wait_since, read_started FROM plan_editions").fetchone()

        def once(trouble):
            with mock.patch.object(plan_reader, "read", side_effect=trouble):
                P.read_edition(P._claim())
            return row()

        def again():
            A.db().execute("UPDATE plan_editions SET state='reading', read_started=NULL, read_starts=0, wait_since=NULL")
            A.db().execute("UPDATE plan_intake SET state='reading', tries=0, done_at=NULL")
            A.db().commit()

        def pages():
            with mock.patch.object(P, "kick_reader"):
                return [c.get(u).get_data(as_text=True) for u in ("/sites/1/plans", "/sites/1/plans/intake")]
        with A.app.app_context():
            self.assertEqual("reading", once(plan_reader.ServerBusy("x"))["state"])
            for html in pages():
                self.assertIn("מחכה לזיכרון פנוי", html)
                self.assertNotIn("נשארו כמה דקות", html)
            A.db().execute("UPDATE plan_editions SET wait_since=?", (P._minutes_ago(P.WAIT_LIMIT_MINUTES + 1),))
            r = once(plan_reader.ServerBusy("x"))
            self.assertEqual(("review", None), (r["state"], r["wait_since"]))
            self.assertIn("זיכרון פנוי", r["reasons"])
            again()  # read once and to no use: not paid for again
            with mock.patch.object(P.intake, "BIG_BATCH", 1):
                self.assertIn("יש למלא את הפרטים ידנית", once(plan_reader.NoSecondTry("x"))["reasons"])
                again()  # no answer: tried again in a few minutes, three times in all
                for n in (2, 3):
                    self.assertEqual("reading", once(plan_reader.ReaderUnavailable("x"))["state"])
                    self.assertIsNone(P._claim())
                    for html in pages():
                        self.assertIn(f"ניסיון {n} מתוך 3", html)
                    A.db().execute("UPDATE plan_editions SET read_started=?", (P._minutes_ago(P.STALE_READ_MINUTES + 1),))
                self.assertEqual("review", once(plan_reader.ReaderUnavailable("x"))["state"])
            again()
            P._claim()
            A.db().execute("UPDATE plan_editions SET read_started=?", (P._minutes_ago(6),))
            A.db().commit()
            self.assertIn("בקריאה מאז", pages()[0])
        with mock.patch.object(P, "kick_reader") as kick:  # the plans page, left open, goes on with the file by itself
            self.assertEqual({"n": 1, "slow": 1}, c.get("/sites/1/plans/reading").get_json())
            kick.assert_called_once()

    def test_the_intake_can_be_stopped(self):
        content = {f"f{i}": b"%PDF-1.4 " + str(i).encode() for i in range(3)}
        for i, x in enumerate(content.values()):
            self.sheets[x] = sheet(f"תוכנית {i}", "", f"A{i}")
        self.drive([{"id": k, "name": k + ".pdf", "size": "9", "md5Checksum": k, "folders": []} for k in content], content)
        c = self.login("sup@test")
        real, seen = P.drive_storage.download, []

        def fetch(i):
            seen.append(i)
            if len(seen) == 1:
                P.set_stopped(True)
            return real(i)
        with mock.patch.object(P.drive_storage, "download", side_effect=fetch):
            html = c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"}, follow_redirects=True).get_data(as_text=True)
            self.assertIn("הקליטה נעצרה", html)
            self.assertEqual((1, 2), (len(seen), self.intake()["found"]))
            with A.app.app_context():
                self.assertEqual([], P.scan_due())
            c.post("/sites/1/plans/intake/stop", data={"on": "0"})
        self.assertEqual((0, 3), (self.intake()["left"], len(seen)))
        with mock.patch.dict(os.environ, PLAN_INTAKE_OFF="1"), A.app.app_context():
            self.assertTrue(P.stopped())

    def test_a_drive_file_goes_through_the_disk(self):
        class Parts:
            def __init__(self, fh, request, chunksize):
                self.fh, self.left = fh, [b"%PDF-1.4 ", b"abc"]

            def next_chunk(self):
                self.fh.write(self.left.pop(0))
                return None, not self.left
        with mock.patch.object(P.drive_storage, "MediaIoBaseDownload", Parts), mock.patch.object(P.drive_storage, "_service"):
            got = P.drive_storage.download("x")
        self.assertEqual((b"%PDF-1.4 abc", ""), (bytes(got), P.file_problem(got, ".pdf")))
        with A.app.app_context():
            self.assertEqual("new", P.ingest(1, got, "a.pdf")[0])

    def test_files_that_waited_are_placed_again_without_reading(self):
        """The construction folder of a real site: the trade is only in the linked folder's name, 'קומת קרקע' is a floor and
        no trade, a small detail names no office, and one office writes its name in two ways."""
        self.assertEqual(["", "קרקע", "אלומיניום"], [R.discipline_of(x, A.PLAN_DISCIPLINES) for x in ("תכנית חיזוקים לתקרת קומת קרקע", "יועץ קרקע", "אלומיניום קומת קרקע")])
        content = {k: b"%PDF-1.4 " + k.encode() for k in "abcd"}
        self.sheets[content["a"]] = sheet("פרט השענה", "", "", discipline="", office="", note="חלק מהכיתוב מטושטש")
        self.sheets[content["b"]] = sheet("תקרת מרתף 1", "-3.00", "TA44-099", discipline="", office='שילר-דוגמה הנדסה בע"מ')
        self.sheets[content["c"]] = sheet("תקרת מרתף 2", "-6.00", "TA44-098", discipline="", office="שילר דוגמה הנדסה")
        self.sheets[content["d"]] = sheet("חיזוקים לתקרה", "+3.81", "TA44-101", discipline="", office="")
        self.drive([{"id": k, "name": k + ".pdf", "size": "9", "md5Checksum": k, "folders": ["חיזוקים לתקרת קומת קרקע"] if k == "d" else ["פרטים"]} for k in content], content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        self.assertEqual(["review"] * 4, [r[0] for r in self.rows("SELECT state FROM plan_editions")])  # nothing says the trade
        with A.app.app_context():  # as it was taken in before: the ground floor taken for the soil consultant
            A.db().execute("UPDATE plan_editions SET hints=json_set(hints,'$.folder_discipline','קרקע'), fields=json_set(fields,'$.discipline','קרקע') WHERE original_name='d.pdf'")
            A.db().commit()
        with mock.patch.object(P.drive_storage, "folder_name", return_value="קונסטרוקציה "), mock.patch.object(plan_reader, "read", side_effect=AssertionError("read again")):
            c.post("/sites/1/plans/scan")
            got = {r[0]: r[1:] for r in self.rows("SELECT original_name, state, json_extract(fields,'$.discipline'), reasons FROM plan_editions")}
            self.assertEqual({"קונסטרוקטור"}, {v[1] for v in got.values()})
            self.assertEqual(["pending", "review", "review", "pending"], [got[k + ".pdf"][0] for k in "abcd"])
            html = c.get("/sites/1/plans?show=wait").get_data(as_text=True)
            self.assertIn("לא כתוב מי הוציא", html)
            self.assertNotIn("חלק מהכיתוב מטושטש", html)  # text that is not clear is read in the file itself
            eid = self.rows("SELECT id FROM plan_editions WHERE original_name='b.pdf'")[0][0]
            self.confirm(c, eid)  # one confirmation of the office lets in its other files
        self.assertEqual([], self.rows("SELECT original_name FROM plan_editions WHERE state='review'"))
        self.assertEqual([(4,)], self.rows("SELECT COUNT(*) FROM plan_docs"))

    def test_the_folders_of_an_architect(self):
        """discipline / building / {OLD, sets, lists, details}: the folder fills only what the sheet does not say."""
        with A.app.app_context():
            hints = {n: P.path_hints(1, ["התבור 44", n], "אדריכלות") for n in ("רשימות", "סט לביצוע 2026", "פרטים דני")}
        self.assertEqual({"אדריכל"}, {h["folder_discipline"] for h in hints.values()})
        self.assertEqual(1, len({h.get("folder_building") for h in hints.values()}))
        self.assertEqual(["רשימה", None, None], [h.get("folder_kind") for h in hints.values()])
        content = {"a": b"%PDF-1.4 a", "b": b"%PDF-1.4 b"}
        self.sheets[content["a"]] = sheet("דלתות פנים", "", "", discipline="", office="", kind="")
        self.sheets[content["b"]] = sheet("הנחיות", "", "", discipline="", office="", kind="נספח")
        self.drive([{"id": k, "name": k + ".pdf", "size": "9", "md5Checksum": k, "folders": ["אדריכלות", "התבור 44", "רשימות"]} for k in content], content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        self.assertEqual([("רשימה", "אדריכל"), ("נספח", "אדריכל")], [tuple(r) for r in self.rows(
            "SELECT json_extract(fields,'$.kind'), json_extract(fields,'$.discipline') FROM plan_editions ORDER BY original_name")])

    def test_each_building_has_its_own_set(self):
        """One site, two buildings: a folder per trade, some with a folder per building, some with the building only in the file's name.
        First only the folder of one trade is linked, then the whole site."""
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().commit()
        files = [("a", "תכנית מרתף 3", ["קונסטרוקציה ", "התבור 44", "קרקע"]), ("b", "תכנית מרתף 3", ["קונסטרוקציה ", "בית העמודים ", "מרתף"]),
                 ("c", "חזית", ["אדריכלות", "התבור 44"]), ("d", "1604_44-46-BM1", ["אינסטצליה "]), ("e", "1604_46-GF", ["אינסטצליה "]),
                 ("f", "1604-SCH-Bld14-16", ["אינסטצליה "]), ("g", "התבור 46 - תכנית עמודים", ["קונסטרוקציה ", "התבור 44"]),
                 ("h", "סכמה עקרונית לניקוז Bld14-16", ["אינסטצליה "]), ("i", "תכנית מדרגות", ["קונסטרוקציה ", "התבור 44"])]
        content = {k: b"%PDF-1.4 " + k.encode() for k, _t, _f in files}
        for k, title, _f in files:
            self.sheets[content[k]] = sheet(title, "", "", discipline="", office="", edition_date="1.7.26", project="בניין חדש (התבור 44) + שימור")
        c = self.login("sup@test")

        def link(folder, part):
            self.drive([{"id": k, "name": t + ".pdf", "size": "9", "md5Checksum": k, "folders": part(f)} for k, t, f in files if part(f) is not None], content)
            with mock.patch.object(P.drive_storage, "folder_name", return_value=folder):
                c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
                c.post("/sites/1/plans/scan")
        link("קונסטרוקציה ", lambda f: f[1:] if f[0].startswith("קונסטרוקציה") else None)
        self.assertIn("מחוברת רק התיקייה", c.get("/sites/1/plans/settings").get_data(as_text=True))
        link("בית העמודים", lambda f: f)
        got = {r[0]: tuple(r[1:]) for r in self.rows("SELECT drive_file_id, state, json_extract(fields,'$.building_id'), json_extract(fields,'$.discipline') FROM plan_editions")}
        self.assertEqual({"a": ("pending", 1, "קונסטרוקטור"), "b": ("pending", 2, "קונסטרוקטור"), "c": ("pending", 1, "אדריכל"), "d": ("pending", None, "אינסטלציה"),
                          "e": ("pending", 2, "אינסטלציה"), "f": ("review", None, "אינסטלציה"), "g": ("review", 1, "קונסטרוקטור"),
                          "h": ("pending", None, "אינסטלציה"), "i": ("pending", None, "קונסטרוקטור")}, got)
        self.assertIn("בקובץ כתוב התבור 46", self.rows("SELECT reasons FROM plan_editions WHERE drive_file_id='g'")[0][0])
        page = lambda **q: c.get("/sites/1/plans", query_string=q).get_data(as_text=True)
        for b, show, there, not_there in ((1, "wait", "חזית", "1604_46-GF"), (2, "wait", "1604_46-GF", "חזית"), (1, "check", "תכנית עמודים", "1604_46-GF"), (2, "check", "Bld14-16", "תכנית עמודים"),
                                        (1, "wait", "סכמה עקרונית לניקוז", "1604_46-GF"), (2, "wait", "סכמה עקרונית לניקוז", "חזית"), (2, "wait", "תכנית מדרגות", "חזית")):
            html = page(b=b, show=show)
            self.assertIn(there, html)
            self.assertNotIn(not_there, html)
        self.assertIn("1604_44-46-BM1", page(b=1, show="wait", d="אינסטלציה"))
        self.assertNotIn("חזית", page(b=1, show="wait", d="אינסטלציה"))
        with A.app.app_context():
            held = {x["name"]: {r["name"]: r["n"] for r in x["rows"]} for x in P.by_building(1)}
        self.assertEqual({"התבור 44": {"אדריכל": 1, "אינסטלציה": 0, "קונסטרוקטור": 2}, "התבור 46": {"אדריכל": 0, "אינסטלציה": 1, "קונסטרוקטור": 1},
                          "משותף לכל הבניינים": {"אינסטלציה": 2, "קונסטרוקטור": 1}, "לא ידוע לאיזה בניין": {"אינסטלציה": 1}}, held)
        self.assertIn("אין קבצים", c.get("/sites/1/plans/intake").get_data(as_text=True))
        c.post("/sites/1/plans/settings", data={"action": "buildings", "name-1": "התבור 44", "aka-1": "", "name-2": "התבור 46", "aka-2": "בית העמודים, Bld14-16"})
        link("בית העמודים", lambda f: f)
        self.assertEqual([("pending", 2)], [tuple(r) for r in self.rows("SELECT state, json_extract(fields,'$.building_id') FROM plan_editions WHERE drive_file_id='f'")])

    def test_lists_of_two_trades_are_two_documents(self):
        doc = lambda i, title: {"id": i, "kind": "רשימה", "discipline": "אדריכל", "track": "", "building_id": 1, "title": title, "level": None, "sheet_no": "", "floors": {"1"}}
        self.assertEqual("new", R.match_doc(doc(None, "רשימת נגרות"), [doc(1, "רשימת אלומיניום")])[0])
        self.assertEqual("same", R.match_doc(doc(None, "Wood list"), [doc(1, "רשימת אלומיניום"), doc(2, "רשימת נגרות")])[0])

    def test_schemes_and_site_details_are_no_plans_of_a_floor(self):
        kind = lambda *a: R.drawing_kind("תוכנית", *a)
        for title in ("סכמה עקרונית לניקוז מי גשם", "סכימת ביוב", "תרשים עקרוני", "פרט עקרוני לאיטום"):
            self.assertEqual(R.SCHEME, kind(title, "SCH-1"), title)
        self.assertEqual([R.SCHEME, "תוכנית", "תוכנית"], [kind("תכנית מדרגות", "ST-1", "קונסטרוקטור"), kind("גליון מדרגות", "ST01", "אדריכל"), kind("תכנית מדרגות", "", "קונסטרוקטור", 4.5)])
        self.assertEqual([R.DETAIL, R.DETAIL, "תוכנית"], [kind("פרט חיבור לרצפה חדשה"), kind("התבור 46 - פרטי חיבור"), kind("פרטי חזית", "67")])
        self.assertEqual(["תוכנית"] * 3, [kind(x) for x in ("תכנית קומה טיפוסית", "תכנית קומה 1 ופרטים", "תכנית מוסכמת")])
        self.assertEqual("רשימה", R.drawing_kind("רשימה", "רשימת פרטי מסגרות"))

        c = self.login("sup@test")
        self.send(c, sheet("תכנית תקרה", "+4.50", "S-1", floors=["קומה 1"]), "a.pdf")
        self.confirm(c, self.rows("SELECT MAX(id) FROM plan_editions")[0][0])
        self.send(c, sheet("סכמה עקרונית לניקוז", "", "S-2", levels=[{"name": "קומה 1", "rel": "+4.50", "abs": ""}]), "b.pdf")
        self.send(c, sheet("פרט חיבור לרצפה חדשה", "", "", "", office="", zero_abs="", stages=[], floors=["קומה 1"]), "פרט חיבור בניין ישן.pdf")
        self.assertEqual([("תוכנית", "current"), (R.SCHEME, "pending"), (R.DETAIL, "pending")],
                         [tuple(r) for r in self.rows("SELECT p.kind, e.state FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id ORDER BY e.id")])
        self.assertEqual([], self.rows("SELECT * FROM plan_issues"))  # a detail has no sheet number, and nobody is asked for one
        html = c.get("/sites/1/plans?b=1").get_data(as_text=True)
        at = [html.index(x) for x in ("תכנית תקרה", "<h2>סכמות ופרטים עקרוניים</h2>", "סכמה עקרונית לניקוז", "<h2>פרטים מיוחדים לאתר</h2>", "פרט חיבור לרצפה חדשה", "קובץ: פרט חיבור בניין ישן")]
        self.assertEqual(sorted(at), at)
        # the next edition of a drawing that was taken in as a plan before there were schemes
        old = {"id": 7, "kind": "תוכנית", "discipline": "אינסטלציה", "track": "", "building_id": 1, "title": "סכמת ביוב", "level": None, "sheet_no": "S-3", "floors": set()}
        self.assertEqual("same", R.match_doc({**old, "id": None, "kind": R.SCHEME}, [old])[0])
        self.assertEqual("new", R.match_doc({**old, "id": None, "kind": R.SCHEME, "sheet_no": "S-4"}, [old])[0])

    def test_sheet_numbers_written_in_two_ways(self):
        for x, y in (("SCH-S_44", "SCH-S-Bld44"), ("GF-PL-FL", "1604_44-GF-PL-FL"), ("BM1_Drl-ST", "BT 44-46 BM1_Drl-ST")):
            self.assertTrue(R.same_sheet(x, y), (x, y))
        for x, y in (("GF-PL-FL", "GF-PL-FL_SD"), ("SCH-S_44", "SCH-S_14-16"), ("RF-PL-FL", "RF_Up-PL-FL"), ("PL-FL", "GF-PL-FL"), ("", ""), ("01", "A01")):
            self.assertFalse(R.same_sheet(x, y), (x, y))

    def test_a_planners_index_says_what_is_missing_and_what_is_old(self):
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().execute("INSERT INTO sites(name) VALUES ('אתר אחר 9')")
            A.db().commit()
        other = "אתר אחר 9"
        c = self.login("sup@test")
        pl = dict(discipline="אינסטלציה", office="", zero_abs="")
        rows = [("GF-PL-FL", "התבור 44 קרקע ביוב", "5", "04.08.2026"), ("GF-PL-FL_SD", "התבור 46 קרקע ביוב", "3", "04.08.2026"), ("L01-PL-FL", "התבור 44 קומה 1 ביוב", "1", "30.05.2025"),
                ("BM1-PL-FL", "התבור 44-46 מרתף 1 ביוב", "2", "10.06.2026"), ("SCH-S_44", "סכמת שופכין", "1", "10.06.2026"), ("DTL-WF", "פרטים סטנדרטים", "", "")]
        index = lambda date, some: sheet("רשימת תכניות אינסטלציה", kind="רשימה", edition="", edition_date=date, sheets=[dict(zip(("no", "title", "edition", "date"), r)) for r in some], **pl)
        self.send(c, index("04.08.2026", rows), "Index_V8.pdf")
        self.assertEqual([(R.INDEX, "pending", None)], self.rows("SELECT p.kind, e.state, p.building_id FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id"))
        self.send(c, index("01.06.2026", rows[:2]), "Index_V6.pdf")  # an earlier index is the same document
        self.assertEqual([(1,)], self.rows("SELECT COUNT(DISTINCT doc_id) FROM plan_editions"))
        self.send(c, sheet("ביוב קרקע", "", "GF-PL-FL", "4", edition_date="10.06.2026", **pl), "a.pdf")  # the building is taken from the index
        self.send(c, sheet("ביוב קרקע", "", "GF-PL-FL_SD", "3", edition_date="04.08.2026", **pl), "b.pdf")
        self.send(c, sheet("ביוב מרתף", "", "BM1-PL-FL", "3", edition_date="01.09.2026", **pl), "c.pdf")
        self.send(c, sheet("סכמת שופכין", "", "SCH-S-Bld44", "1", edition_date="10.06.2026", **pl), "d.pdf")
        self.send(c, sheet("סכמה עקרונית למתזים", "", "DTL-WF", "1", project="פרויקט אתר אחר 9, תל אביב", **pl), "e.pdf")
        self.send(c, sheet("ביוב גינה", "", "X-9", "1", building="התבור 44", **pl), "f.pdf")
        self.assertEqual([("a.pdf", "pending", 1), ("b.pdf", "pending", 2), ("c.pdf", "pending", None), ("d.pdf", "pending", None), ("e.pdf", "review", None), ("f.pdf", "pending", 1)],
                         self.rows("SELECT original_name, state, json_extract(fields,'$.building_id') FROM plan_editions WHERE id>2 ORDER BY id"))
        self.assertIn(other, self.rows("SELECT reasons FROM plan_editions WHERE original_name='e.pdf'")[0][0])
        with A.app.app_context():
            check = P.index_checks(1)[0]
            notes = [P.index_note(check, b) for b in (1, 2)]
        self.assertEqual({"GF-PL-FL": "old", "GF-PL-FL_SD": "ok", "L01-PL-FL": "missing", "BM1-PL-FL": "newer", "SCH-S_44": "ok", "DTL-WF": "missing"}, {r["no"]: r["state"] for r in check["rows"]})
        self.assertEqual(["X-9"], [h["sheet_no"] for h in check["extra"]])
        self.assertEqual([(5, 3, 2, 1), (4, 3, 1, 0)], [(n["n"], n["have"], n["missing"], n["old"]) for n in notes])
        self.assertIn("אינדקס אינסטלציה: 3 מתוך 5", c.get("/sites/1/plans?b=1").get_data(as_text=True))
        html = c.get(f"/plan-docs/{check['doc_id']}").get_data(as_text=True)
        for x in ("חסרות (2)", "יש מהדורה חדשה יותר באינדקס (1)", "נמצאות כאן ולא רשומות באינדקס (1)", "L01-PL-FL"):
            self.assertIn(x, html)

    def test_a_name_of_a_place(self):
        for text, name in (("תבור 44-46", "התבור 44"), ("התבור44 קרקע", "התבור 44"), ('מתחם דוגמה ,ת"א', 'מתחם דוגמה, תל אביב'), ("שיפוץ רחוב הרצל 14", "הרצל 14")):
            self.assertTrue(R.names_place(text, [name]), text)
        for text, name in (("התבור 10", "התבור 44"), ("בניין מגורים, חיפה", "בניין מגורים, הרצל 5"), ("קומה 14", "הרצל 14"), ("", "התבור 44"), ("משהו", "")):
            self.assertFalse(R.names_place(text, [name]), text)

    def test_a_plan_for_execution_must_be_of_the_site(self):
        c = self.login("sup@test")
        with A.app.app_context():
            A.db().execute("UPDATE sites SET address='הרצל 14, תל אביב' WHERE id=1")
            A.db().commit()
        no = dict(office="", project="")
        self.send(c, sheet("תקרה א", "", "A1", address="הרצל 14", **no), "address.pdf")
        self.send(c, sheet("תקרה ב", "", "A2", **no), "nothing.pdf")
        self.send(c, sheet("תקרה ג", "", "A3", stages=["לעיון"], **no), "for-review.pdf")
        self.send(c, sheet("פרט חיבור", "", "", "", **no), "detail.pdf")
        self.send(c, sheet("תקרה ד", "", "A4", office="", project="מתחם דוגמה, חיפה", job_no="1604"), "first.pdf")
        self.send(c, sheet("תקרה ה", "", "A5", job_no="1604", **no), "same-job.pdf")
        self.send(c, sheet("תקרה ו", "", "1604-A6", **no), "job-in-sheet.pdf")
        self.send(c, sheet("תקרה ז", "", "A7", office="", project='מתחם דוגמה ,ת"א'), "same-name.pdf")
        self.send(c, sheet("תקרה ח", "", "A8", job_no="1614", **no), "other-job.pdf")
        states = lambda: dict(self.rows("SELECT original_name, state FROM plan_editions"))
        waits = lambda: {k for k, v in states().items() if v == "review"}
        self.assertEqual({"nothing.pdf", "first.pdf", "same-job.pdf", "job-in-sheet.pdf", "same-name.pdf", "other-job.pdf"}, waits())
        why = dict(self.rows("SELECT original_name, reasons FROM plan_editions"))
        self.assertIn("כתוב בה: פרויקט מתחם דוגמה, חיפה, מספר עבודה 1604", why["first.pdf"])
        self.assertIn("לא כתוב בה אף אחד מהם", why["nothing.pdf"])
        self.confirm(c, self.rows("SELECT id FROM plan_editions WHERE original_name='first.pdf'")[0][0])  # one confirmation teaches the name and the job number
        self.assertEqual({"nothing.pdf", "other-job.pdf"}, waits())
        html = c.get("/sites/1/plans/settings").get_data(as_text=True)
        self.assertIn("מתחם דוגמה, חיפה", html)
        self.assertIn("1604", html)
        c.post("/sites/1/plans/settings", data={"action": "marks", "names": "מתחם דוגמה, חיפה", "jobs": "1604\r\n1614\r\n"})
        self.assertEqual({"nothing.pdf"}, waits())

    def test_a_small_picture_of_a_big_sheet_keeps_its_colours(self):
        import plan_view as V
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        page = canvas.Canvas(buf, pagesize=(5180, 2560))
        page.setFillColorRGB(0, 0.9, 0.9)
        page.rect(500, 1000, 4000, 12, fill=1, stroke=0)
        page.setLineWidth(0.1)
        for y in range(1000, 1013, 3):  # thin lines over a coloured beam
            page.line(500, y, 4500, y)
        page.save()
        sheet_ = V._Sheet(buf.getvalue(), 0, 260)
        band = V._picture(sheet_, 1280, 632, (0, 0, 1280, 632), 4)
        r, g, b = band.getpixel((600, 384))
        self.assertGreater(g, r + 60)
        self.assertEqual((255, 255, 255), band.getpixel((600, 300)))
        whole, draw = band.tobytes(), sheet_._render

        def short(size, box):  # a sheet full of pictures: only narrow parts of it fit in the memory
            if box[2] > 700:
                raise MemoryError
            return draw(size, box)
        with mock.patch.object(sheet_, "_render", side_effect=short), mock.patch.object(V, "_data_mb", return_value=250):
            self.assertEqual(whole, V._picture(sheet_, 1280, 632, (0, 0, 1280, 632), 4).tobytes())

    def test_a_sheet_that_was_not_drawn_is_tried_again_later(self):
        import plan_view as V
        with tempfile.TemporaryDirectory() as root, mock.patch.object(V, "ROOT", root):
            V._failed("ab", 0)
            self.assertTrue(V.finished(V.state("ab", 0)))
            path = os.path.join(V.folder_of("ab", 0), "sheet.json")
            os.utime(path, (1, 1))
            self.assertIsNone(V.state("ab", 0))

    def test_only_what_is_about_the_version_is_shown_on_a_plan(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3", edition_date="01.06.26", note="חלק מהכיתוב לא קריא", mismatches=[
            {"text": "הכיתוב ליד הציר לא ברור", "before_order": False}, {"text": "במהדורה 3 כתובים שני תאריכים", "before_order": False},
            {"text": "רוחב הדלת 80 בתוכנית ו-90 בטבלה", "before_order": True}]), "a.pdf")
        self.confirm(c, 1)
        plan, floors = c.get("/plan-docs/1").get_data(as_text=True), c.get("/sites/1/plans?part=plans").get_data(as_text=True)
        self.assertIn("במהדורה 3 כתובים שני תאריכים", plan)
        self.assertIn("סוגיה אחת לבדיקה", floors)
        for words in ("לא קריא", "ליד הציר"):
            self.assertNotIn(words, plan)
        self.assertIn("רוחב הדלת", plan)  # a note for the supervisor, and no task
        self.assertEqual([("note",), ("open",)], self.rows("SELECT status FROM plan_issues ORDER BY status"))
        self.assertIn('href="/plan-editions/1/open"', floors)  # a press on a plan opens the drawing itself
        self.assertIn('href="/plan-docs/1"', floors)
        self.assertIn('href="/plan-editions/1/open"', c.get("/sites/1/plans/list").get_data(as_text=True))
        self.assertNotIn("הדרייב נסרק", floors)  # no folder is connected
        with A.app.app_context():
            A.db().execute("INSERT INTO plan_drive (site_id,folder_id,last_scan,last_result) VALUES (1,'x','2026-12-25T06:00','2 קבצים חדשים')")
            A.db().commit()
        with mock.patch.object(P.drive_storage, "can_read", return_value=True):
            self.assertRegex(c.get("/sites/1/plans?part=admin").get_data(as_text=True), r"הדרייב נסרק לאחרונה: 25\.12\.26 \d\d:00 · 2 קבצים חדשים")

    def test_a_date_with_a_months_name_is_found_also_in_plans_already_here(self):
        c = self.login("sup@test")
        self.send(c, sheet("רשימת גוונים ותגמירים", "", "", "", kind="רשימה", doc_date="20 יוני 2023"), "a.pdf")
        self.assertEqual([("2023-06-20",)], self.rows("SELECT edition_date FROM plan_editions"))
        with A.app.app_context():
            d = A.db()
            for day in ("raw", "text"):  # what the reader kept says it, or the file itself does
                e = d.execute("SELECT * FROM plan_editions").fetchone()
                f = {**P.edition_fields(e), "edition_date": "", "doc_date": ""}
                d.execute("UPDATE plan_editions SET edition_date='', fields=?, state='current'", (json.dumps(f),))
                d.execute("DELETE FROM app_settings WHERE key='plan_rules'")
                with mock.patch.object(plan_reader, "read_before", return_value={"doc_date": "20 יוני 2023" if day == "raw" else ""}), mock.patch.object(plan_reader, "pdf_text", return_value="\n20 יוני 2023\nסימוכין"):
                    P.again_by_new_rules()
                self.assertEqual("2023-06-20", d.execute("SELECT edition_date FROM plan_editions").fetchone()[0])

    def test_a_mark_found_right_goes_away(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3", edition_date="01.06.26", mismatches=[{"text": "במהדורה 3 כתובים שני תאריכים", "before_order": False}]), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +7.80", "+7.80", "06", "1"), "b.pdf")  # no date in it
        page = lambda url: c.get(url).get_data(as_text=True)
        marked = lambda: [page(u).count("סוגיה אחת לבדיקה") for u in ("/sites/1/plans?part=plans", "/sites/1/plans/list")]
        self.assertEqual([2, 2], marked())
        self.assertEqual({"ok": True}, c.post("/plan-editions/1/decide", data={"action": "fine", "quiet": "1"}).get_json())
        self.assertEqual([1, 1], marked())
        self.assertEqual([("fine", "בוצע")], self.rows("SELECT i.status, t.status FROM plan_issues i JOIN tasks t ON t.id=i.task_id"))
        c.post("/plan-editions/2/decide", data={"action": "fine"})
        self.assertEqual([0, 0], marked())
        self.assertNotIn("לבדוק לפני שימוש", page("/plan-editions/2/sheet"))
        self.assertIn("אושר כתקין", page("/plan-docs/1"))
        c.post("/plan-editions/1/decide", data={"action": "not_fine"})
        self.assertEqual([1, 1], marked())
        self.assertEqual([("open", "פתוחה")], self.rows("SELECT i.status, t.status FROM plan_issues i JOIN tasks t ON t.id=i.task_id"))

    def test_the_key_of_an_index_is_shown_with_its_plans(self):
        c = self.login("sup@test")
        self.send(c, sheet("אינדקס תוכניות", kind=R.INDEX, discipline="אינסטלציה", edition_date="04.08.26", sheets=[{"no": "GF-PL-S", "title": "קומת קרקע", "edition": "3", "date": "04.08.26"}]), "index.pdf")
        self.confirm(c, 1)
        page = lambda url: c.get(url).get_data(as_text=True)
        self.assertNotIn("מקרא", page("/sites/1/plans"))
        key = {"groups": [{"title": "1. ראשי תיבות לקביעת מספר תכנית:", "rows": [{"code": "BM", "words": "מרתף"}, {"code": "", "words": "x"}]}, {"title": "ריק", "rows": []}]}
        with tempfile.TemporaryDirectory() as root, mock.patch.object(plan_reader, "CACHE_DIR", root), mock.patch.object(plan_reader, "available", return_value=True), \
                mock.patch.object(plan_reader, "_pdf_content", return_value=([], "")), mock.patch.object(plan_reader, "ask_claude", return_value=key) as asked, \
                mock.patch.object(plan_reader, "read", side_effect=lambda data, ext, hint="": (plan_reader._read_legend(data), "claude")):
            with A.app.app_context():
                P.read_legends()
                P.read_legends()
            self.assertEqual(1, asked.call_count)
            for url in ("/sites/1/plans", "/plan-docs/1"):
                for words in ("מקרא למספרי התוכניות, אינסטלציה", "מרתף", "ראשי תיבות לקביעת מספר תכנית"):
                    self.assertIn(words, page(url))
            self.assertNotIn("ריק", page("/plan-docs/1"))

    def test_of_every_list_only_the_last_edition_is_kept(self):
        """The real case: a door's page and two restoration lists, each called 'carpentry list' too, and three editions of the list of new doors."""
        new = [{"code": f"נ-{i:02}B", "description": "דלת פנים"} for i in range(1, 30)]
        old = [{"code": x, "description": "חלון משוחזר"} for x in ("ח-01א", "ח-01ב", "ח-02", "ח-03", "ד-01א", "ד-04")]
        c = self.login("sup@test")
        lst = lambda title, edition, day, items, floors=(), no="": sheet(title, "", no, edition, kind="רשימה", edition_date=day, items=items, floors=list(floors))
        door, wood, wood_new = lst("רשימת נגרות", "", "15.07.26", [{"code": "T/04", "description": "דלת"}], ["קומת קרקע"], "T/04"), lst("רשימת נגרות", "", "", old, ["קומה 1"]), lst("רשימת נגרות", "", "", old[:5], ["קומת קרקע"])
        with mock.patch.object(R, "one_item", return_value=False):  # as it was taken in before
            self.send(c, door, "דלת 04 עדכון פרט.pdf")
            self.confirm(c, 1)
            self.send(c, wood, "wood list 16-03-26.pdf")
            self.send(c, lst("רשימות נגרות", "21", "12.03.26", new, ["קומה 2"]), "נגרות שימור.pdf")
        self.send(c, lst("רשימות נגרות", "26", "30.07.26", new + [{"code": "נ-35B", "description": "ארון"}], ["קומה 1"]), "רשימת נגרות.pdf")
        self.send(c, wood_new, "wood list 11-05-26.pdf")
        with A.app.app_context():
            A.db().execute("DELETE FROM app_settings WHERE key='plan_rules'")
            P.again_by_new_rules()
            with mock.patch.object(P, "FIRST_BY_ITSELF", True):
                P.first_in_force()
        self.assertEqual([("דלת 04 עדכון פרט", R.DETAIL, "דלת 04 עדכון פרט.pdf"), ("רשימות נגרות", "רשימה", "רשימת נגרות.pdf"), ("רשימת נגרות - שחזור", "רשימה", "wood list 11-05-26.pdf")],
                         sorted(self.rows("SELECT p.title, p.kind, e.original_name FROM plan_docs p JOIN plan_editions e ON e.doc_id=p.id WHERE e.state='current'")))
        self.assertEqual([("replaced", 2)], self.rows("SELECT state, COUNT(*) FROM plan_editions WHERE state<>'current' GROUP BY state"))
        self.assertEqual("2026-05-11", R.file_date("Rambam 14 wood list 11-05-26.pdf"))
        self.assertEqual("", R.file_date("ST-04-05-06.pdf"))

    def test_the_place_looked_at_is_drawn_first(self):
        import plan_view as V
        level = {"i": 3, "w": 10240, "h": 2632}
        with tempfile.TemporaryDirectory() as root, mock.patch.object(V, "ROOT", root):
            os.makedirs(V.folder_of("ab", 0))
            tiles = V._tiles(level)
            self.assertEqual((30, (9, 2, 1024, 584)), (len(tiles), tiles[-1]))
            self.assertEqual((0, 0), V._nearest(tiles, level, V.folder_of("ab", 0))[:2])
            V.look("ab", 0, .97, .9)
            self.assertEqual((9, 2), V._nearest(tiles, level, V.folder_of("ab", 0))[:2])

    def test_a_plan_as_pictures_on_a_phone(self):
        import plan_view as V
        from PIL import Image
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        page = canvas.Canvas(buf, pagesize=(3370, 2384))
        page.rect(3000, 100, 300, 300, fill=1)  # low on the right
        page.save()
        c = self.login("sup@test")
        self.send(c, sheet("תקרה", "+4.50", "1", edition_date="01.06.26"), "Sheet-\ufffdתקרה.pdf", data=buf.getvalue())
        phone = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Mobile"}
        self.assertTrue(c.get("/plan-editions/1/open", headers=phone).headers["Location"].endswith("/plan-editions/1/file?dl=1"))
        self.assertTrue(c.get("/plan-editions/1/open").headers["Location"].endswith("/plan-editions/1/file?dl=1"))
        self.assertNotIn("\ufffd", c.get("/plan-editions/1/sheet").get_data(as_text=True))
        with mock.patch.object(V, "ROOT", os.path.join(A.UPLOAD_DIR, "pages")), mock.patch.object(V.threading, "Thread", side_effect=lambda target, **k: mock.Mock(start=target)):
            s = c.get("/plan-editions/1/sheet/state").get_json()
            self.assertTrue(s["levels"] and all(x["ready"] for x in s["levels"]))
            wide = s["levels"][0]["w"]
            near = lambda i: Image.open(io.BytesIO(c.get(f"/plan-editions/1/sheet/{i}/{int(3150 / 3370 * s['levels'][i]['w']) // 1024}/{int((2384 - 250) / 2384 * s['levels'][i]['h']) // 1024}").data)).convert("L")
            for i, x in enumerate(s["levels"]):  # the black square is in its place in every size
                self.assertLess(near(i).getpixel((int(3150 / 3370 * x["w"]) % 1024, int((2384 - 250) / 2384 * x["h"]) % 1024)), 40)
            self.assertEqual((1, True), (s["pages"], 1024 < wide <= 1700))
            tile = lambda url: Image.open(io.BytesIO(c.get(url).data)).convert("L")
            whole = tile("/plan-editions/1/sheet/0/1/0")  # the right column of the smallest size
            self.assertEqual(wide - 1024, whole.size[0])
            k = wide / 3370
            self.assertLess(whole.getpixel((int(3150 * k) - 1024, int((2384 - 250) * k))), 40)
            self.assertGreater(whole.getpixel((int(3150 * k) - 1024, 100)), 215)
            self.assertEqual(404, c.get("/plan-editions/1/sheet/0/9/9").status_code)
            self.assertEqual(404, self.login("owner@test").get("/plan-editions/1/sheet/0/0/0").status_code)  # not checked yet
            with mock.patch.object(V, "KEEP", 0):
                V.make_room(None)
            self.assertIsNone(V.state(self.rows("SELECT sha256 FROM plan_editions")[0][0], 0))

    def test_a_full_server_leaves_the_file_in_drive_and_never_opens_another_content(self):
        content = {"f": b"%PDF-1.4 a"}
        self.sheets[content["f"]] = sheet("תקרה", "+4.50", "1")
        self.drive([{"id": "f", "name": "a.pdf", "size": "9", "md5Checksum": "m", "folders": [], "webViewLink": "https://drive.google.com/x"}], content)
        c = self.login("sup@test")
        with mock.patch.object(P, "_store", side_effect=OSError):
            c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        self.assertEqual(1, self.intake()["drive_only"])
        self.assertEqual(b"%PDF-1.4 a", c.get("/plan-editions/1/file").data)
        content["f"] = b"%PDF-1.4 b"
        self.assertNotIn("drive.google.com", c.get("/plan-editions/1/file").headers["Location"])

    def test_reading_service_down_in_a_big_batch_is_tried_again(self):
        c = self.login("sup@test")
        with mock.patch.object(P, "kick_reader"):
            for n in range(P.intake.BIG_BATCH):
                self.send(c, sheet(f"תוכנית {n}", "", f"A{n}"), f"{n}.pdf")
        self.assertEqual((0, 10), (self.intake()["done"], self.intake()["left"]))
        with mock.patch.object(plan_reader, "read", side_effect=plan_reader.ReaderUnavailable("x")):
            with A.app.app_context():
                P.read_waiting()
                self.assertTrue(P.reader_paused_until())
                self.assertEqual([(3,)], self.rows("SELECT COUNT(*) FROM plan_intake WHERE tries=1"))
        with mock.patch.object(P, "kick_reader"):
            self.assertIn("הקריאה בהפסקה", c.get("/sites/1/plans/intake").get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("DELETE FROM app_settings WHERE key=?", (P.PAUSE_KEY,))
            A.db().execute("UPDATE plan_editions SET read_started=NULL")
            A.db().commit()
            P.read_waiting()
        self.assertEqual((10, 0), (self.intake()["done"], len(self.intake()["bad"])))

    def big_batch(self):
        c = self.login("sup@test")
        with mock.patch.object(P, "kick_reader"):
            for n in range(P.intake.BIG_BATCH):
                self.send(c, sheet(f"תוכנית {n}", "", f"A{n}"), f"{n}.pdf")
        return c

    def test_files_that_keep_failing_do_not_hold_up_the_rest(self):
        self.big_batch()
        good = plan_reader.read.side_effect
        bad = [d for d in self.sheets][:3]

        def read(data, ext, hint=""):
            if data in bad:
                raise plan_reader.ReaderUnavailable("x")
            return good(data, ext, hint)
        with mock.patch.object(plan_reader, "read", side_effect=read), A.app.app_context():
            P.read_waiting()  # the three first files fail, and the reading rests
            A.db().execute("UPDATE plan_editions SET read_started='2020-01-01T00:00' WHERE read_started IS NOT NULL")  # their next try is due
            P.end_pause()
            A.db().commit()
            P.read_waiting()
        self.assertEqual((7, 3), (self.intake()["done"], self.intake()["left"]))

    def test_no_credit_stops_the_reading_and_costs_no_file_a_try(self):
        c = self.big_batch()
        page = lambda: c.get("/sites/1/plans/intake").get_data(as_text=True)
        with mock.patch.object(plan_reader, "read", side_effect=plan_reader.ServiceClosed("credit")) as read:
            for _ in range(5):
                with A.app.app_context():
                    P.end_pause()
                    A.db().commit()
                P.read_waiting()
            self.assertEqual(5, read.call_count)  # one question each time, not one for every file
            self.assertEqual([(10,)], self.rows("SELECT COUNT(*) FROM plan_intake WHERE state='reading' AND tries=0"))
            with mock.patch.object(P, "kick_reader"):
                self.assertIn("נגמרה היתרה", page())
        c.post("/sites/1/plans/intake/stop", data={"on": "0"})  # credit was added: goes on at once
        self.assertEqual((10, 0), (self.intake()["done"], self.intake()["left"]))

    def test_what_an_error_of_the_service_means(self):
        kind = lambda status, words="x": (type(plan_reader.refusal(status, words)).__name__, getattr(plan_reader.refusal(status, words), "why", ""))
        for status, words in ((400, "Your credit balance is too low to access the Anthropic API."), (402, "x"), (429, "monthly spend cap"),
                              (400, "You have reached your specified API usage limits.")):
            self.assertEqual(("ServiceClosed", "credit"), kind(status, words))
        self.assertEqual(("ServiceClosed", "key"), kind(401))
        self.assertEqual("NoSecondTry", kind(400, "messages.0: image too large")[0])
        self.assertEqual({"ReaderUnavailable"}, {kind(s)[0] for s in (429, 500, 504, 529)})

    def test_pace_and_time_left(self):
        at = dt.datetime(2026, 12, 23, 12, 0)
        def row(m, state="read"):
            return {"state": state, "found_at": "2026-12-23T11:00:00", "done_at": (at - dt.timedelta(minutes=m)).isoformat()}
        self.assertEqual(40, P.intake.pace([row(m) for m in range(1, 21)] + [row(50)], at))  # 20 in the last half hour
        self.assertIsNone(P.intake.pace([row(1), row(2)], at))
        self.assertEqual(["כמה דקות", "כ-20 דקות", "כשעה", "כשעה וחצי", "כ-5 שעות", "כיומיים"], [P.intake.time_left(m) for m in (3, 21, 60, 88, 301, 2880)])

    def test_planner_uploads_many_one_by_one_and_the_supervisor_hears_once(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO plan_people SELECT 1, id, 'חשמל' FROM contacts WHERE email='cons@test'")
            A.db().commit()
        c = self.login("cons@test")
        with mock.patch.object(P, "tell_supervisor") as tell:
            for n in range(3):
                r = self.send(c, sheet(f"חשמל {n}", "", f"E{n}", discipline="חשמל"), f"{n}.pdf", discipline="חשמל", part="1", **({"sent": "3"} if n == 2 else {}))
                self.assertEqual({"ok": True, "words": []}, r.get_json())
            self.assertEqual(1, tell.call_count)
            self.assertIn("הועלו 3 תוכניות", tell.call_args[0][1])
        self.assertEqual(403, c.get("/sites/1/plans/intake").status_code)

    def test_list_of_plans_says_what_the_plan_writes(self):
        c = self.login("sup@test")
        table = [{"no": "1", "date": "1.2.26", "text": "הוצאה ראשונה"}, {"no": "2", "date": "5.3.26", "text": "=שינוי פתח"}]
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2", changes=table), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +7.80", "+7.80", "06"), "b.pdf")  # no date at all
        self.send(c, sheet("תקרה +11.10", "+11.10", "07", doc_date="7.4.26"), "c.pdf")  # only the sheet's own date
        self.send(c, sheet("מהדורה רגילה +14.40", "+14.40", "08", edition_date="8.4.26", doc_date="8.4.26"), "d.pdf")
        self.send(c, sheet("מהדורה לא רשומה +17.70", "+17.70", "09", "3", changes=table), "e.pdf")  # the table stops at edition 2
        with A.app.app_context():
            real = {e["sha256"]: self.sheets[d] for d in self.sheets for e in A.db().execute("SELECT sha256 FROM plan_editions") if hashlib.sha256(d).hexdigest() == e["sha256"]}
        with mock.patch.object(plan_reader, "read_before", side_effect=real.get):
            with A.app.app_context():
                rows = {r["no"]: r for r in L.rows_of(1, True)}
            html = c.get("/sites/1/plans/list").get_data(as_text=True)
            only = c.get("/sites/1/plans/list?no_date=1").get_data(as_text=True)
            book = openpyxl.load_workbook(io.BytesIO(c.get("/sites/1/plans/list.xlsx").data)).active
        self.assertEqual({"05": ("2026-03-05", ""), "06": ("", L.NO_DATE), "07": ("2026-04-07", L.SHEET_DATE), "08": ("2026-04-08", ""), "09": ("", "אין תאריך למהדורה 3 בתוכנית")},
                         {k: (r["date"], r["warn"]) for k, r in rows.items()})
        self.assertEqual(("=שינוי פתח", ["הוצאה ראשונה"]), (rows["05"]["what"], [x["text"] for x in rows["05"]["before"]]))
        for words in ("05.03.26", "שינוי פתח", "הוצאה ראשונה", L.NO_DATE, L.NO_CHANGE):
            self.assertIn(words, html)
        self.assertNotIn("הגרסה עלתה", html)
        self.assertNotIn("תקרה +4.50", only)
        line = next(r for r in book.iter_rows(min_row=2) if r[2].value == "05")
        self.assertEqual(("=שינוי פתח", "s"), (line[8].value, line[8].data_type))
        self.assertEqual((6, "", 2), (book.max_row, rows["09"]["what"], len(rows["09"]["before"])))
        self.assertEqual(404, c.get("/sites/1/plans/list?b=99").status_code)

    def test_lists_and_files_not_checked_yet_are_found_in_the_list(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("רשימת אלומיניום", "", "", kind="רשימה", discipline="אדריכלות", office="משרד אחר"), "lst.pdf")  # a first file of its office waits for a person
        self.send(c, {}, "מפרט איטום.pdf")  # nothing was read: only its own name says what it is
        get = lambda q="": c.get("/sites/1/plans/list" + q).get_data(as_text=True)
        self.assertIn("2 קבצים מחכים", get())
        lists = get("?t=list")
        self.assertIn("רשימת אלומיניום", lists)
        self.assertIn("קובץ ראשון של משרד אחר", lists)
        self.assertNotIn("תקרה +4.50", lists)
        self.assertNotIn("מפרט איטום", lists)
        self.assertIn("מפרט איטום", get("?t=spec"))
        self.assertNotIn("קובץ אחד מחכה", get("?t=plan"))
        book = openpyxl.load_workbook(io.BytesIO(c.get("/sites/1/plans/list.xlsx?t=list").data)).active
        self.assertEqual([("רשימת אלומיניום", "רשימה")], [(r[1].value, r[4].value) for r in book.iter_rows(min_row=2)])
        self.assertIn("לבדיקת פרטים", book.cell(2, 11).value)
        self.assertEqual(404, c.get("/sites/1/plans/list?t=x").status_code)
        planner = self.login("cons@test").get("/sites/1/plans/list")
        self.assertNotIn("רשימת אלומיניום", planner.get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("UPDATE plan_editions SET state='rejected' WHERE state='review'")
            A.db().commit()
        self.assertIn(L.NONE_OF["list"], self.login("sup@test").get("/sites/1/plans/list?t=list").get_data(as_text=True))

    def test_upload_day_shows_only_when_a_version_is_updated(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", edition_date="1.2.26"), "a.pdf")
        self.confirm(c, 1)
        self.assertNotIn("הגרסה עלתה", c.get("/plan-docs/1").get_data(as_text=True))
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2", edition_date="1.3.26"), "b.pdf")
        c.post("/plan-editions/2/decide", data={"action": "approve"})
        self.assertEqual(1, c.get("/plan-docs/1").get_data(as_text=True).count("הגרסה עלתה"))
        self.assertIn("הגרסה עלתה " + dt.date.today().strftime("%d.%m.%y"), c.get("/sites/1/plans/list").get_data(as_text=True))

    def test_every_role_opens_the_pages(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2"), "b.pdf")
        for who in ("admin@test", "sup@test", "cons@test", "owner@test"):
            c = self.login(who)
            for url in ("/sites/1/plans", "/sites/1/plans?show=wait", "/sites/1/plans?show=check", "/sites/1/plans?show=new", "/sites/1/plans/list", "/sites/1/plans/list.xlsx", "/plan-docs/1", "/plan-editions/1/file"):
                self.assertEqual(200, c.get(url).status_code, (who, url))
        self.assertEqual(200, self.login("cons@test").get("/desk").status_code)


class RealSheet(AppTestCase):
    def test_big_sheet_is_sent_as_sharp_parts(self):
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=(3370, 2384))
        c.rect(100, 100, 3000, 2000)
        c.save()
        blocks, note = plan_reader._pdf_content(buf.getvalue())
        self.assertEqual((7, ""), (sum(b["type"] == "image" for b in blocks), note))
        wide = io.BytesIO()  # a title block far from the page's edge, with an empty strip beside it
        c = canvas.Canvas(wide, pagesize=(9900, 2550))
        c.rect(100, 100, 8800, 2300, fill=0)
        c.setFillGray(0)
        c.rect(8500, 150, 380, 300, fill=1)
        c.save()
        import pypdfium2
        parts = dict(plan_reader.sheet_pictures(pypdfium2.PdfDocument(wide.getvalue())[0]))
        im = parts["right edge, bottom"].convert("L")
        dark = sum(im.histogram()[:100]) / (im.width * im.height)
        self.assertGreater(dark, 0.1)
        small = io.BytesIO()
        c = canvas.Canvas(small, pagesize=(595, 842))
        c.drawString(10, 10, "x")
        c.save()
        self.assertEqual("document", plan_reader._pdf_content(small.getvalue())[0][0]["type"])

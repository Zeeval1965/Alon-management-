"""The plan register: what an edition is, who decides, what opens a task, and that heights come only from the plans."""
import io
import json
import os
import sqlite3
from unittest import mock

import app as A
import plan_docs as P
import plan_reader
import plan_rules as R
from test_app import AppTestCase

OFFICE = "משרד דוגמה הנדסת בנין"


def sheet(title, level="", no="", edition="1", **more):
    """What the reader finds on one structural sheet of the sample plans."""
    return {"kind": "תוכנית", "title": title, "discipline": "קונסטרוקציה", "office": OFFICE, "stages": ["לביצוע"], "sheet_no": no, "edition": edition,
            "levels": [{"name": "", "rel": level, "abs": ""}] if level else [], "zero_abs": "14.70", **more}


class Rules(AppTestCase):
    def test_levels_and_dates(self):
        self.assertEqual([4.5, -8.25, -8.25, 0.0, None], [R.number(x) for x in ("+4.50", "-8.25", "8.25-", "±0.00", "")])
        self.assertEqual("±0.00", R.level_text(0))
        self.assertEqual("2026-07-01", R.iso_date("1.7.26"))
        self.assertEqual("", R.iso_date("31.2.26"))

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
        patch = mock.patch.object(plan_reader, "read", side_effect=lambda data, ext, hint="": (self.sheets[data], "claude") if data in self.sheets else ({}, ""))
        patch.start()
        self.addCleanup(patch.stop)

    def send(self, c, fields, name="p.pdf", site=1, **form):
        data = b"%PDF-1.4 " + json.dumps([fields, name], ensure_ascii=False).encode()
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
        self.assertEqual(["current", "review", "review"], [s[2] for s in self.states()])
        self.assertIn("כבר נמצא כאן", self.send(c, sheet("תקרה +4.50", "+4.50", "05", "3"), "a.pdf").get_data(as_text=True))
        self.confirm(c, 2, doc="1")
        self.assertEqual("replaced", self.states()[1][2])  # an old edition goes to the history, never over the valid one
        self.assertEqual("current", self.states()[0][2])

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
        self.assertEqual([(2,)], self.rows("SELECT COUNT(*) FROM task_subitems"))
        self.assertEqual([("sup@test",)], self.rows("SELECT c.email FROM task_assignments a JOIN contacts c ON c.id=a.contact_id WHERE a.is_responsible=1"))
        self.confirm(c, 1)
        self.assertEqual([], self.rows("SELECT * FROM task_closure_pending"))
        today = c.get("/sites/1/today").get_data(as_text=True)
        self.assertIn("g-plans", today)
        self.assertIn("מהדורה 2 לא רשומה", today)
        c.post("/plan-editions/1/decide", data={"action": "undo"})
        c.post("/plan-editions/1/decide", data={"action": "reread"})
        self.assertEqual([(1,)], self.rows("SELECT COUNT(*) FROM tasks"))  # read again: not asked again
        c.post("/plan-editions/1/decide", data={"action": "approve"})
        good = sheet("תכנית ביסוס", "", "08", "3", changes=[{"no": "3", "date": "1.7.26", "text": "עדכון"}])
        self.send(c, good, "b.pdf")
        self.assertEqual([(1,)], self.rows("SELECT task_id FROM task_closure_pending"))
        self.assertIn("תוקן בתוכנית חדשה", c.get("/sites/1/today").get_data(as_text=True))
        self.assertEqual(200, c.get("/tasks/1").status_code)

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
        with mock.patch.object(P.drive_storage, "can_read", return_value=True), mock.patch.object(P.drive_storage, "list_tree", return_value=tree), \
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

    def test_every_role_opens_the_pages(self):
        c = self.login("sup@test")
        self.send(c, sheet("תקרה +4.50", "+4.50", "05"), "a.pdf")
        self.confirm(c, 1)
        self.send(c, sheet("תקרה +4.50", "+4.50", "05", "2"), "b.pdf")
        for who in ("admin@test", "sup@test", "cons@test", "owner@test"):
            c = self.login(who)
            for url in ("/sites/1/plans", "/sites/1/plans?show=wait", "/sites/1/plans?show=check", "/sites/1/plans?show=new", "/plan-docs/1", "/plan-editions/1/file"):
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
        small = io.BytesIO()
        c = canvas.Canvas(small, pagesize=(595, 842))
        c.drawString(10, 10, "x")
        c.save()
        self.assertEqual("document", plan_reader._pdf_content(small.getvalue())[0][0]["type"])

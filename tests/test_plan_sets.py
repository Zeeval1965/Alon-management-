"""Whole sets of three planners, as they lie in a Drive: which building, floor and edition each file gets."""
import io
import json
import re
from pathlib import Path
from unittest import mock

import app as A
import plan_docs as P
import plan_reader
import plan_rules as R
import test_plan_register as T


def dates(*days):
    return [{"no": "", "date": d, "text": "עדכון רקע"} for d in days]


def power(no, name, *floors, **more):
    """An electricity sheet: no edition number, and the date in its title block stays the first issue's."""
    return {"kind": "תוכנית", "title": more.pop("title", "תכנית חשמל כח ומאור"), "discipline": "חשמל", "office": "משרד חשמל", "stages": ["לביצוע"], "sheet_no": no, "project": name, "building": name,
            "job_no": "5521", "edition_date": "16.5.2022", "doc_date": "16.5.2022", "floors": list(floors), "changes": dates("14.04.25", "31.03.25"), **more}


def air(no, name, edition="P0", **more):
    return {"kind": "תוכנית", "title": name, "discipline": "מיזוג אוויר", "office": "משרד מיזוג", "stages": ["לביצוע"], "sheet_no": no, "project": "בית עמודים", "job_no": "MP-008", "edition": edition,
            "edition_date": "", "doc_date": "01-SEP-22", "floors": [name.split(" - ")[-1]], "building": name.split(" - ")[0],
            "changes": [{"no": n, "date": d, "text": "For Construction"} for n, d in (("P0", "07-MAY-25"), ("P1", "26.07.26"), ("P2", "10.08.2026"), ("P3", "22.11.2026")) if n <= edition], **more}


def pipes(no, building, floor, system, edition="1", date="22.07.2025", **more):
    return {"kind": "תוכנית", "title": f"{building} {floor} {system}", "discipline": "אינסטלציה", "office": "משרד אינסטלציה", "stages": ["לביצוע"], "sheet_no": no, "project": "מתחם בנימין, ת\"א", "job_no": "1604",
            "building": building, "floors": [floor], "edition": edition, "edition_date": date, "doc_date": "23.05.2021", "changes": [{"no": edition, "date": date, "text": ""}], **more}


WATER, SEWAGE = "מערכות מים וכיבוי אש", "מערכות ביוב וניקוז"
POWER_LIST = {"kind": "אינדקס תוכניות", "title": "רשימת תוכניות חשמל", "discipline": "חשמל", "office": "משרד חשמל", "project": "בית העמודים", "sheets": [
    {"no": f"5521-{n}", "title": t, "edition": "", "date": ""} for n, t in (
        ("1", "קומת מרתף 3- בית העמודים"), ("2", "קומת מרתף 2- בית העמודים"), ("9", "קומת מרתף 3- הנובר"), ("12", "תכנית חשמל כח ומאור קרקע הנובר"),
        ("13", "קומה 1 הנובר"), ("14", "קומה 2 הנובר"), ("22", "לוחות חשמל הנובר 44 ציבורי"), ("27", "תאורת חוץ"), ("30", "תוכנית פיתוח בית העמודים התבור 44"))]}


class Sets(T.AppTestCase):
    rows, drive = T.Register.rows, T.Register.drive

    def setUp(self):
        super().setUp()
        self.sheets = {}
        patch = mock.patch.object(plan_reader, "read", side_effect=lambda data, ext, hint="": (self.sheets[data], "claude") if data in self.sheets else ({}, ""))
        patch.start()
        self.addCleanup(patch.stop)

    def take_in(self, files, known=("משרד חשמל", "משרד מיזוג", "משרד אינסטלציה")):
        """files: {(folder, name): what the reader finds}; the offices of 'known' were confirmed before. Returns {name: (building, trade,
        edition, date, state)} and keeps the plan of each file and the reasons that hold it."""
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().execute("UPDATE sites SET name='בית העמודים', address='התבור 44-46, תל אביב' WHERE id=1")
            for o in known:
                A.db().execute("INSERT INTO plan_offices(site_id, office, office_key) VALUES (1,?,?)", (o, P.office_key(o)))
            A.db().commit()
        tree, content = [], {}
        for i, ((folder, name), fields) in enumerate(files.items()):
            content[f"f{i}"] = b"%PDF-1.4 " + str(i).encode()
            self.sheets[content[f"f{i}"]] = fields
            tree.append({"id": f"f{i}", "name": name, "size": "9", "md5Checksum": f"m{i}", "folders": [folder]})
        self.drive(tree, content)
        c = self.login("sup@test")
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": "1AbCdEfGhIjKl"})
        c.post("/sites/1/plans/scan")
        return self.taken()

    def taken(self):
        with A.app.app_context():
            names, self.doc, self.why = {b["id"]: b["name"][-2:] for b in P.buildings(1)}, {}, {}
            out = {}
            for e in A.db().execute("SELECT * FROM plan_editions ORDER BY id"):
                f = json.loads(e["fields"])
                out[e["original_name"]] = (names.get(f.get("building_id"), "all" if f.get("all_buildings") else "?"), f["discipline"], e["edition"], e["edition_date"], e["state"])
                self.doc[e["original_name"]], self.why[e["original_name"]] = e["doc_id"], [r[0] for r in json.loads(e["reasons"] or "[]")]
            return out

    ELECTRIC = {
        "1 בית העמודים.pdf": power("1", "בית העמודים", "קומת מרתף 3-"),
        "2 בית העמודים.pdf": power("2", "בית העמודים", "קומת מרתף 2-"),
        "9 בית העמודים.pdf": power("9", "בית העמודים", "קומת מרתף 3-"),
        "תוכנית מס' 12 - תבור 44.pdf": power("12", "תבור 44", "קומת קרקע"),
        "תוכנית מס' 12 , 14 - התבור 44.pdf": power("12", "תבור 44", "קומה ב'"),
        "22 לוחות.pdf": power("22", "", title="לוחות חשמל ציבורי", changes=[]),
        "27 תאורת חוץ.pdf": power("27", "בית העמודים", title="תאורת חוץ", changes=[]),
        "30 פיתוח.pdf": power("30", "בית העמודים\\תבור 44", title="תכנית פיתוח"),
    }

    def check_electric(self, got):
        day = "2025-04-14"  # the last row of the table of changes; 16.5.2022 in the title block is the first issue's
        want = {"1 בית העמודים.pdf": ("46", day), "2 בית העמודים.pdf": ("46", day), "9 בית העמודים.pdf": ("44", day), "תוכנית מס' 12 - תבור 44.pdf": ("44", day),
                "תוכנית מס' 12 , 14 - התבור 44.pdf": ("44", day), "22 לוחות.pdf": ("44", "2022-05-16"), "27 תאורת חוץ.pdf": ("all", "2022-05-16"), "30 פיתוח.pdf": ("all", day)}
        self.assertEqual({k: (b, "חשמל", "", d, "current") for k, (b, d) in want.items()}, {k: v for k, v in got.items() if k in want})
        self.assertEqual(len(want), len({self.doc[k] for k in want}))  # each sheet is a plan of its own
        with A.app.test_request_context():
            index = P.index_checks(1)[0]
        self.assertEqual(["5521-13"], [r["no"] for r in index["rows"] if r["state"] == "missing"])
        self.assertEqual([], index["extra"])
        self.assertIn(("12", "14"), [(f["sheet_no"], f.get("sheet_by_index")) for f in (json.loads(x) for (x,) in self.rows("SELECT fields FROM plan_editions"))])
        titles = dict(self.rows("SELECT e.original_name, p.title FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id"))
        self.assertEqual("קומת מרתף 3- הנובר", titles["9 בית העמודים.pdf"])  # the planner's index names the plans
        self.assertEqual("תכנית חשמל כח ומאור", titles["תוכנית מס' 12 , 14 - התבור 44.pdf"])  # not by the row of another floor
        self.assertTrue(any("גיליון 12" in t for (t,) in self.rows("SELECT text FROM plan_issues")))

    def test_electricity_with_the_index_first(self):
        self.check_electric(self.take_in({("חשמל ", "רשימת תוכניות.pdf08.09.26.pdf"): POWER_LIST, **{("חשמל ", k): v for k, v in self.ELECTRIC.items()}}))

    def test_electricity_with_the_index_last(self):
        self.check_electric(self.take_in({**{("חשמל ", k): v for k, v in self.ELECTRIC.items()}, ("חשמל ", "רשימת תוכניות.pdf08.09.26.pdf"): POWER_LIST}))

    def test_the_index_gives_name_and_building_and_the_sheet_the_rest(self):
        index = {**POWER_LIST, "sheets": [*POWER_LIST["sheets"], {"no": "5521-31", "title": "תוואי תשתיות תעלות חשמל", "edition": "7", "date": "01.01.26"}]}
        ducts = power("31", "בית העמודים", title="תוואי תשתית תעלות", changes=[], edition_date="07.12.25")
        for name, files in (("first", [("list.pdf", index), ("31.pdf", ducts), ("13.pdf", power("13", "התבור 46", "קומה 1"))]),
                            ("last", [("31.pdf", ducts), ("13.pdf", power("13", "התבור 46", "קומה 1")), ("list.pdf", index)])):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                got = self.take_in({("חשמל", k): v for k, v in files})
                self.assertEqual(("all", "חשמל", "", "2025-12-07", "current"), got["31.pdf"])
                self.assertEqual("44", got["13.pdf"][0])
                f = {n: json.loads(x) for n, x in self.rows("SELECT original_name, fields FROM plan_editions")}["31.pdf"]
                self.assertEqual(("תוואי תשתיות תעלות חשמל", "תוואי תשתית תעלות", "31"), (f["title"], f["title_written"], f["sheet_no"]))

    def test_a_next_edition_finds_its_plan_though_the_index_named_it(self):
        got = self.take_in({("חשמל", "list.pdf"): POWER_LIST, ("חשמל", "a.pdf"): power("9", "תבור 44", "קומת מרתף 3-"), ("חשמל", "b.pdf"): power("9", "תבור 44", "קומת מרתף 3-", changes=dates("02.07.26", "14.04.25"))})
        self.assertEqual(["replaced", "current"], [got[k][4] for k in ("a.pdf", "b.pdf")])
        self.assertEqual(self.doc["a.pdf"], self.doc["b.pdf"])

    def test_a_name_taken_from_the_row_of_another_floor_is_put_back(self):
        self.take_in({("חשמל", "list.pdf"): POWER_LIST, ("חשמל", "תוכנית מס' 12 , 14.pdf"): power("12", "תבור 44", "קומה ב'")})
        with A.app.app_context():
            d = A.db()
            e = d.execute("SELECT * FROM plan_editions WHERE original_name LIKE '%14%'").fetchone()
            f = json.loads(e["fields"])
            self.assertEqual(("תכנית חשמל כח ומאור", "14"), (f["title"], f["sheet_by_index"]))
            f.update(title="תכנית חשמל כח ומאור קרקע הנובר", title_written="תכנית חשמל כח ומאור")
            d.execute("UPDATE plan_editions SET fields=? WHERE id=?", (json.dumps(f, ensure_ascii=False), e["id"]))
            d.execute("UPDATE plan_docs SET title=? WHERE id=?", (f["title"], e["doc_id"]))
            P.settle_by_index(1)
            d.commit()
            self.assertEqual("תכנית חשמל כח ומאור", d.execute("SELECT title FROM plan_docs WHERE id=?", (e["doc_id"],)).fetchone()[0])

    def test_what_the_reader_noticed_in_a_drawing_is_no_task(self):
        noticed = {"text": "דגם היחידה רשום A40 בטבלה ו-A0 במפרט", "before_order": True}
        self.take_in({("חשמל", "a.pdf"): power("15", "תבור 44", "קומה ג'", mismatches=[noticed]), ("חשמל", "b.pdf"): power("16", "תבור 44", "קומה ד'")})
        self.assertEqual([], self.rows("SELECT id FROM tasks WHERE topic='תוכניות'"))
        self.assertEqual([("note", noticed["text"])], self.rows("SELECT status, text FROM plan_issues"))
        c = self.login("sup@test")
        page = lambda url: c.get(url).get_data(as_text=True)
        doc = f"/plan-docs/{self.doc['a.pdf']}"
        self.assertIn("הערה אחת לאישור", page("/sites/1/plans"))
        self.assertIn("הערה לאישור מפקח", page("/sites/1/plans?part=plans"))
        for url in ("/sites/1/plans?show=note", doc):
            self.assertIn(noticed["text"], page(url))
        self.assertEqual(302, c.post("/plan-editions/1/notes/1", data={"decision": "לפי המפרט", "back": "list"}).status_code)
        c.post("/plan-editions/1/notes/1", data={"decision": "אחרת"})  # what was approved stays as it was written
        self.assertEqual([("fine", "לפי המפרט", 1)], self.rows("SELECT status, decision, decided_at IS NOT NULL FROM plan_issues"))
        self.assertRegex(page(doc), "אושר על ידי .+לפי המפרט")
        self.assertNotIn("הערה לאישור מפקח", page("/sites/1/plans"))
        version = "כתובה מהדורה 3 בכותרת ו-4 בטבלת השינויים"
        with A.app.test_request_context():
            d = A.db()
            d.execute("DELETE FROM plan_issues")
            ids = [r[0] for r in d.execute("SELECT id FROM plan_editions ORDER BY id")]
            with mock.patch.object(R, "opens_task", return_value=True):  # as it was
                for eid, asked in zip(ids, ([noticed["text"]], [noticed["text"], version])):
                    P.open_issues(eid, [{"key": R._key("read", x), "text": x, "order": x != version} for x in asked])
            P.notes_out_of_tasks()
            d.commit()
        (closed, _), (still, text) = self.rows("SELECT status, text FROM tasks WHERE topic='תוכניות' ORDER BY id")
        self.assertEqual(("בוצע", "פתוחה"), (closed, still))
        self.assertTrue(text.endswith(": " + version))
        self.assertEqual([("note",), ("note",), ("open",)], self.rows("SELECT status FROM plan_issues ORDER BY status"))  # nothing is lost
        self.assertEqual([(version,)], self.rows("SELECT s.text FROM task_subitems s JOIN tasks t ON t.id=s.task_id WHERE t.status='פתוחה'"))

    def test_a_task_asks_what_the_valid_edition_says(self):
        """Whatever order the editions of a list were read in, and also for tasks that were merged or opened before this."""
        def doors(edition, date, *items):
            return {"kind": "רשימה", "title": "רשימות נגרות", "discipline": "אדריכל", "office": "משרד אינסטלציה", "stages": ["לביצוע"], "building": "התבור 46", "edition": edition, "edition_date": date,
                    "changes": [{"no": edition, "date": date, "text": ""}],
                    "items": [{"code": c, "qty": q, "marks": m, "size_table": "100/285", "size_sheet": s} for c, q, m, s in items]}
        old = doors("21", "12.03.26", ("01B", "46", "44", "100/285"), ("05B", "1", "1", "100/220"), ("09B", "2", "0", "100/285"))
        new = doors("26", "30.07.26", ("01B", "42", "41", "100/285"), ("05B", "1", "1", "100/220"), ("09B", "2", "2", "100/285"))
        open_tasks = lambda: self.rows("SELECT text FROM tasks WHERE status='פתוחה' AND topic='תוכניות'")
        asked = lambda: sorted(self.rows("SELECT text, status FROM plan_issues WHERE status='open'"))
        for name, files in (("later first", (new, old)), ("later last", (old, new))):
            with self.subTest(name):
                self.tearDown()
                self.setUp()
                got = self.take_in({("אדריכלות", f"{i}.pdf"): x for i, x in enumerate(files)})
                self.assertEqual({"26": "current", "21": "replaced"}, {v[2]: v[4] for v in got.values()})
                (text,), = open_tasks()
                self.assertIn("מהדורה 26: ", text)
                self.assertNotIn("46", text.split(": ", 1)[1])
                self.assertIn("כמות 42 בטבלה", text)
                self.assertIn("100/220", text)
                self.assertNotIn("09B", text)
                self.assertEqual(2, len(asked()))
                self.assertEqual([], self.rows("SELECT * FROM task_closure_pending"))
                self.assertEqual(2, self.rows("SELECT COUNT(*) FROM task_subitems s JOIN tasks t ON t.id=s.task_id WHERE t.status='פתוחה'")[0][0])
        with self.subTest("as it is on the site"), A.app.test_request_context():  # the later one was read first, its task merged into the earlier one's
            self.tearDown()
            self.setUp()
            with mock.patch.object(P, "ask_by_the_valid_edition"), mock.patch.object(R, "is_earlier", side_effect=lambda a, b: False):
                self.take_in({("אדריכלות", "0.pdf"): new, ("אדריכלות", "1.pdf"): old})
            d = A.db()
            d.execute("UPDATE plan_editions SET state='replaced', replaced_by=1 WHERE edition='21'")
            d.execute("UPDATE plan_editions SET state='current' WHERE edition='26'")
            first, last = [r[0] for r in d.execute("SELECT id FROM tasks WHERE topic='תוכניות' ORDER BY id")]
            d.execute("UPDATE tasks SET status='בוטלה', merged_into=? WHERE id=?", (last, first))
            d.execute("INSERT INTO plan_issues(site_id, edition_id, task_id, key, text, status) VALUES (1,2,?,'read:n','הערה שיצאה מהמשימה','note')", (last,))
            twice = d.execute("SELECT text FROM plan_issues WHERE text LIKE '%100/220%' LIMIT 1").fetchone()[0]  # both tasks asked it, and both noted a remark
            d.execute("INSERT INTO plan_issues(site_id, edition_id, task_id, key, text, for_order) SELECT 1,2,?,key,text,for_order FROM plan_issues WHERE text LIKE '%100/220%' LIMIT 1", (last,))
            for task, edition, said in ((first, 1, "מהדורה 12 לעיון, אך למכרז"), (last, 1, "מהדורה 12 לעיון אך למכרז")):
                d.execute("INSERT INTO plan_issues(site_id, edition_id, task_id, key, text) VALUES (1,?,?,?,?)", (edition, task, "read:" + said, said))
            d.execute("UPDATE plan_issues SET doc_id=NULL")  # asked while the files waited for their details
            other = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, merged_into) VALUES (1,'x','תוכניות','לברר ברשימה אחרת','בוטלה','2026-01-01',?)", (last,)).lastrowid
            alien = d.execute("INSERT INTO plan_editions(site_id, state, title, fields) VALUES (1,'current','רשימה אחרת','{}')").lastrowid
            d.execute("INSERT INTO plan_issues(site_id, edition_id, task_id, key, text) VALUES (1,?,?,'size:z','פריט של רשימה אחרת')", (alien, other))
            was = d.execute("SELECT text FROM tasks WHERE id=?", (last,)).fetchone()[0]
            self.assertIn("מהדורה 21", was)
            d.commit()
            P.ask_by_the_valid_editions()
            d.commit()
            (text,), = open_tasks()
            self.assertIn("מהדורה 26", text)
            self.assertIn("כמות 42 בטבלה", text)
            self.assertNotIn("כמות 46", text)
            self.assertEqual((1, 1), (text.count(twice), text.count("מהדורה 12")))
            self.assertEqual(3, self.rows("SELECT COUNT(*) FROM plan_issues WHERE status='open' AND key<>'size:z'")[0][0])
            self.assertNotIn("רשימה אחרת", text)
            self.assertEqual([(other,)], self.rows("SELECT task_id FROM plan_issues WHERE key='size:z'"))
            self.assertEqual([], self.rows("SELECT id FROM plan_issues WHERE doc_id IS NULL AND key<>'size:z'"))
            self.assertIn(was, self.rows("SELECT handled_by FROM task_status_log ORDER BY id DESC LIMIT 1")[0][0])  # nothing is lost
            d.execute("UPDATE tasks SET text=text || ' דיברתי עם האדריכל' WHERE id=?", (last,))
            d.execute("UPDATE plan_editions SET fields=json_set(fields,'$.edition','27') WHERE id=1")
            P.ask_by_the_valid_editions()
            self.assertTrue(d.execute("SELECT text FROM tasks WHERE id=?", (last,)).fetchone()[0].endswith("דיברתי עם האדריכל"))
            self.assertIn("מהדורה 26", d.execute("SELECT text FROM tasks WHERE id=?", (last,)).fetchone()[0])

    def test_questions_asked_before_the_office_was_known_belong_to_the_plan(self):
        """All the files of a new office wait for one confirmation; what was asked about them meanwhile is not lost for the plan."""
        def doors(edition, date, qty):
            return {"kind": "רשימה", "title": "רשימות נגרות", "discipline": "אדריכל", "office": "משרד חדש", "stages": ["לביצוע"], "building": "התבור 46", "edition": edition, "edition_date": date,
                    "changes": [{"no": edition, "date": date, "text": ""}], "items": [{"code": "01B", "qty": qty, "marks": "40"}, {"code": "02B", "qty": "1", "marks": "1"}]}
        self.take_in({("אדריכלות", "a.pdf"): doors("26", "30.07.26", "42"), ("אדריכלות", "b.pdf"): doors("21", "12.03.26", "46")})
        self.assertEqual({"review"}, {s for (s,) in self.rows("SELECT state FROM plan_editions")})
        with A.app.test_request_context():
            A.db().execute("INSERT INTO plan_offices(site_id, office, office_key) VALUES (1,'משרד חדש',?)", (P.office_key("משרד חדש"),))
            P.reconsider(1)
            A.db().commit()
            P.first_in_force()
        self.assertEqual([("21", "replaced"), ("26", "current")], self.rows("SELECT edition, state FROM plan_editions ORDER BY edition"))
        self.assertEqual([], self.rows("SELECT id FROM plan_issues WHERE doc_id IS NULL"))
        (text,), = self.rows("SELECT text FROM tasks WHERE status='פתוחה' AND topic='תוכניות'")
        self.assertIn("מהדורה 26: פריט 01B: כמות 42", text)

    def test_an_earlier_edition_never_takes_the_place_of_a_later_one(self):
        """However it comes in: from the Drive or sent in the app, by itself or approved by a person."""
        plan = lambda edition, date, **more: pipes("GF-PL", "התבור 44", "קומת קרקע", WATER, edition, date, **more)
        glass = lambda edition, date: {**plan(edition, date), "kind": "רשימה", "title": "רשימת זכוכית", "sheet_no": "", "items": [{"code": "Z1", "qty": "1"}]}
        for name, valid, late in (("number", plan("3", "01.08.26"), plan("2", "01.07.26")), ("number against the date", plan("3", "01.08.26"), plan("2", "01.09.26")),
                                  ("one number, an earlier day", plan("3", "01.08.26"), plan("3", "01.07.26")), ("no number", plan("", "01.08.26"), plan("", "01.07.26")),
                                  ("for review", plan("3", "01.08.26"), plan("2", "01.07.26", stages=["לעיון"])), ("a list", glass("3", "01.08.26"), glass("2", "01.07.26"))):
            for way in ("drive", "upload"):
                with self.subTest(name, way=way):
                    self.doCleanups()
                    self.tearDown()
                    self.setUp()
                    self.take_in({("אינסטלציה", "a.pdf"): valid})
                    c = self.login("sup@test")
                    if way == "upload":
                        self.sheets[b"%PDF late"] = late
                        c.post("/sites/1/plans/upload", data={"file": (io.BytesIO(b"%PDF late"), "b.pdf"), "discipline": ""}, content_type="multipart/form-data")
                    else:
                        self.sheets[b"%PDF late"] = late
                        self.drive([{"id": "f9", "name": "b.pdf", "size": "9", "md5Checksum": "m9", "folders": ["אינסטלציה"]}], {"f9": b"%PDF late"})
                        c.post("/sites/1/plans/scan")
                    self.assertEqual(["current", "replaced"], [v[4] for v in self.taken().values()])
                    with A.app.test_request_context():  # and also when a person approves it
                        A.db().execute("UPDATE plan_editions SET state='pending', replaced_by=NULL WHERE id=2")
                        self.assertEqual("replaced", P.approve(A.db().execute("SELECT * FROM plan_editions WHERE id=2").fetchone(), "מפקח"))
                        A.db().rollback()

    def test_a_whole_set_issued_again_waits_for_one_approval_each(self):
        """The architect issues the whole set once more, with file names that came out garbled, beside the files of the set before. Two of
        the sheets already had this edition's number, under an earlier day."""
        rows = [("26", "30.07.2026"), ("27", "17.09.206"), ("28", "06.10.2026"), ("30", "11.11.2026")]
        floor = lambda name, *levels: {"floors": [name], "levels": [{"name": name, "rel": x} for x in levels]}
        sheets = {"47": ("מרתף -3", "קומת מרתף -3", floor("מרתף -3")), "50": ("קומת קרקע",) * 2 + (floor("קומת קרקע"),), "51": ("קומה 1",) * 2 + (floor("קומה 1"),),
                  "52": ("קומה 2",) * 2 + (floor("קומה 2", "+6.60"),), "56": ("קומת גג",) * 2 + (floor("קומת גג", "+19.80"),), "57": ("קומת גג עליון",) * 2 + (floor("קומת גג עליון", "+23.10"),),
                  "57 (1)": ("Entrance Area",) * 2 + (floor("קומת קרקע"),), "58": ("חתך 1-1",) * 2 + ({"floors": []},), "59": ("חתך 2-2",) * 2 + ({"floors": []},),
                  "61": ("חזית מערבית",) * 2 + ({"floors": []},), "61 (1)": ("חזית מערבית ללא תריסים",) * 2 + ({"floors": []},), "67": ("גליון פרטי חזית",) * 2 + ({"floors": []},),
                  "ST01+ST02": ("גליון מדרגות",) * 2 + ({"floors": []},)}
        items = [{"code": f"4.{n}A", "description": "דלת", "qty": "1"} for n in range(1, 9)]

        def sheet(no, title, more, edition, changes):
            return {"kind": "תוכנית", "title": title, "discipline": "אדריכל", "office": "משרד אדריכל", "stages": ["לביצוע"], "sheet_no": no, "project": "התבור 44", "building": "התבור 44",
                    "edition": edition, "edition_date": changes[-1][1], "doc_date": "", "changes": [{"no": n, "date": d, "text": "עדכון תוכניות לביצוע"} for n, d in changes], **more}
        before, after = {}, {}
        for no, (new, old, more) in sheets.items():
            had = "30" if no in ("52", "56") else "26" if no.startswith("ST") else "28"
            before["אדריכלות/התבור 44", f"{no}-{old}-.pdf"] = sheet(no, old, more, had, [r for r in rows if r[0] <= had])
            after[f"{no}-ùàÄä-.pdf"] = sheet(no, new, more, "30", [*rows[:3], ("30", "17.12.2026")])
        metal = {"kind": "רשימה", "items": items}
        before["אדריכלות/התבור 44/רשימות", "LST_MAS.pdf"] = sheet("", "רשימת מסגרות", metal, "27", rows[:2])
        after["LST_MAS_20-12-26.pdf"] = sheet("", "רשימת מסגרות", {**metal, "items": [*items, {"code": "8.1A", "qty": "4"}]}, "30", [*rows[:2], ("30", "17.12.2026")])
        got = self.take_in(before, ("משרד אדריכל",))
        self.assertEqual({"current"}, {v[4] for v in got.values()})
        plans = {f.get("sheet_no") or "list": self.doc[k[1]] for k, f in before.items()}
        for i, (name, f) in enumerate(after.items()):
            self.sheets[b"%PDF new " + str(i).encode()] = f
        self.drive([{"id": f"n{i}", "name": name, "size": "9", "md5Checksum": f"x{i}", "folders": ["אדריכלות", "התבור 44"]} for i, name in enumerate(after)],
                   {f"n{i}": b"%PDF new " + str(i).encode() for i in range(len(after))})
        c = self.login("sup@test")
        c.post("/sites/1/plans/scan")
        got = self.taken()
        self.assertEqual({k: ("44", "אדריכל", "30", "2026-12-17", "pending", []) for k in after}, {k: (*got[k], self.why[k]) for k in after})
        self.assertEqual(plans, {f["sheet_no"] or "list": self.doc[k] for k, f in after.items()})
        page = c.get("/sites/1/plans?show=wait").get_data(as_text=True)
        self.assertIn(f"הכול ברור: {len(after)}", page)
        self.assertEqual(2, page.count("במקום מהדורה 30 מ-11.11.26"))  # one number on two days: the day tells which is which
        c.post("/sites/1/plans/approve", data={"edition": [str(i) for (i,) in self.rows("SELECT id FROM plan_editions WHERE state='pending'")]})
        got = self.taken()
        self.assertEqual({"current"}, {got[k][4] for k in after})
        self.assertEqual({"replaced"}, {got[k[1]][4] for k in before})

    def sheet_file(self, title, no, edition, rows, extra=()):
        """A big sheet whose title block and table of changes are written as text, as a drawing program writes them."""
        from bidi.algorithm import get_display
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.pdfgen import canvas
        pdfmetrics.registerFont(TTFont("heb", next(Path(A.__file__).parent.glob("static/fonts/*Sans-Regular.ttf"))))
        out = io.BytesIO()
        c = canvas.Canvas(out, pagesize=(2551, 2551), invariant=1)

        def put(right, y, words, size=9):
            c.setFont("heb", size)
            c.drawRightString(right, y, get_display(words))
        for right, y, words in ((400, 500, "מספר פרויקט:"), (400, 320, "חתימות:"), (400, 260, "מהדורה:"), (215, 260, "תאריך:"), (400, 200, "נושא:"), (400, 150, "גיליון:"), (215, 150, "קניימ:"), (400, 110, "קובץ:")):
            put(right, y, words)
        for right, y, words in ((300, 440, "התבור 44"), (340, 235, edition), (190, 235, rows[-1][1]), (360, 172, title), (340, 125, no), (180, 125, "1 : 50"), (1500, 1500, "חזית לרחוב"), (900, 700, "+3.30"), *extra):
            put(right, y, words, 14)
        for k, (n, day, words) in enumerate(rows):
            put(395, 1500 - 17 * k, n)
            put(375, 1500 - 17 * k, day)
            put(260, 1500 - 17 * k, words)
        c.save()
        return out.getvalue()

    ROWS = [("26", "30.07.2026", "עדכון תכניות לביצוע"), ("28", "06.10.2026", "עדכון תכניות לביצוע"), ("30", "17.12.2026", "עדכון תוכניות לביצוע")]

    def test_the_title_block_is_read_from_the_text_of_the_sheet(self):
        got = plan_reader.title_block(self.sheet_file("חזית מזרחית", "62", "30", self.ROWS))
        self.assertEqual(("חזית מזרחית", "62", "30", "17.12.2026", "התבור 44"), tuple(got.get(k) for k in ("title", "sheet_no", "edition", "edition_date", "building")))
        self.assertEqual(self.ROWS, [(r["no"], r["date"], r["text"]) for r in got["changes"]])
        self.assertEqual({}, plan_reader.title_block(self.sheet_file("", "", "", [("", "", "")])))
        read = {"kind": "תוכנית", "title": "", "sheet_no": "62", "edition": "29", "edition_date": "", "changes": [], "building": "התבור 46"}
        full = plan_reader.filled(read, got)  # only what the reading left empty
        self.assertEqual(("חזית מזרחית", "29", "", "התבור 46", 3), (full["title"], full["edition"], full["edition_date"], full["building"], len(full["changes"])))

    def test_a_picture_that_is_missing_is_made_up_for_by_the_text(self):
        data, real, sent = self.sheet_file("חזית מזרחית", "62", "30", self.ROWS), plan_reader._in_child, []

        def child(data, ext, hint, job, least=None):
            if job.get("draw") == 0 or job.get("parts", 1) is None:
                raise plan_reader.TooHeavy("out of memory")
            if "parts" in job:
                sent.append(job["parts"])
                return {"fields": {}, "how": "claude"}
            return real(data, ext, hint, job, least)
        with mock.patch.object(plan_reader, "_in_child", child), mock.patch.object(plan_reader, "available", return_value=True):
            plan_reader.read_apart(data, ".pdf")
        self.assertTrue(sent[0]["all"])  # the heavy file itself is not sent
        self.assertIn("17.12.2026", sent[0]["blocks"][-1]["text"])

    def test_a_sheet_that_could_not_be_read_gets_its_details_by_itself(self):
        """Its title block is written in the file, so nobody has to type the name, the number, the edition and the date."""
        old = {"kind": "תוכנית", "title": "חזית מזרחית", "discipline": "אדריכל", "office": "משרד אדריכל", "stages": ["לביצוע"], "sheet_no": "62", "building": "התבור 44", "project": "התבור 44",
               "edition": "28", "edition_date": "06.10.2026", "changes": [{"no": n, "date": d, "text": t} for n, d, t in self.ROWS[:2]]}
        self.take_in({("אדריכלות", "62.pdf"): old}, ("משרד אדריכל",))
        data, read = self.sheet_file("חזית מזרחית", "62", "30", self.ROWS), plan_reader.read
        for trouble in (plan_reader.TooHeavy("x"), plan_reader.NoSecondTry("x")):
            with self.subTest(type(trouble).__name__), mock.patch.object(plan_reader, "read", side_effect=lambda d, *a, **k: (_ for _ in ()).throw(trouble) if d == data else read(d, *a, **k)):
                self.drive([{"id": "n1", "name": "62-çåëÜ.pdf", "size": "9", "md5Checksum": "x1", "folders": ["אדריכלות", "התבור 44"]}], {"n1": data})
                c = self.login("sup@test")
                c.post("/sites/1/plans/scan")
                got = self.taken()["62-çåëÜ.pdf"]
                self.assertEqual(("44", "אדריכל", "30", "2026-12-17", "pending"), got, self.why)
                self.assertEqual(self.doc["62.pdf"], self.doc["62-çåëÜ.pdf"])
                with A.app.app_context():
                    A.db().execute("DELETE FROM plan_editions WHERE original_name LIKE '62-%'")
                    A.db().execute("DELETE FROM plan_drive_seen")
                    A.db().commit()

    def test_a_number_the_index_had_changed_is_the_sheets_own_again(self):
        self.take_in({("חשמל", "list.pdf"): POWER_LIST, ("חשמל", "a.pdf"): power("12", "תבור 44", "קומה ב'")})
        with A.app.app_context():
            d = A.db()
            e = d.execute("SELECT * FROM plan_editions WHERE original_name='a.pdf'").fetchone()
            d.execute("UPDATE plan_editions SET fields=? WHERE id=?", (json.dumps({**json.loads(e["fields"]), "sheet_no": "14", "sheet_written": "12"}, ensure_ascii=False), e["id"]))
            d.execute("UPDATE plan_docs SET sheet_no='14' WHERE id=?", (e["doc_id"],))
            P.numbers_as_written()
            d.commit()
            f = json.loads(d.execute("SELECT fields FROM plan_editions WHERE id=?", (e["id"],)).fetchone()[0])
            self.assertEqual(("12", "14", "12"), (f["sheet_no"], f["sheet_by_index"], d.execute("SELECT sheet_no FROM plan_docs WHERE id=?", (e["doc_id"],)).fetchone()[0]))

    def test_one_confirmation_of_a_new_office_releases_its_set(self):
        got = self.take_in({**{("חשמל ", k): v for k, v in self.ELECTRIC.items()}, ("חשמל ", "רשימת תוכניות.pdf08.09.26.pdf"): POWER_LIST}, known=())
        self.assertEqual({"review"}, {v[4] for v in got.values()})
        T.Register.confirm(self, self.login("sup@test"), len(got), then="keep", building_id="")
        got = self.taken()
        self.assertEqual("pending", got.pop("רשימת תוכניות.pdf08.09.26.pdf")[4])
        self.check_electric(got)

    def test_a_later_sheet_with_no_edition_number_replaces_by_its_table_of_changes(self):
        got = self.take_in({("חשמל", "a.pdf"): power("15", "תבור 44", "קומה ג'"), ("חשמל", "b.pdf"): power("15", "תבור 44", "קומה ג'", changes=dates("02.07.26", "14.04.25"))})
        self.assertEqual(["replaced", "current"], [v[4] for v in got.values()])
        self.assertEqual("2026-07-02", got["b.pdf"][3])

    def test_air_conditioning(self):
        got = self.take_in({("מיזוג ", k): v for k, v in {
            "3.BA-B01-AC-FL-בניין עמודים - מרתף1.pdf": air("3.BA-B01-AC-FL", "בניין עמודים - מרתף1", "P3"),
            "10.BT-B02-AC-FL-בניין התבור - מרתף2.pdf": air("10.BT-B02-AC-FL", "בניין התבור - מרתף2"),
            "11.BT-B01-AC-FL-בניין התבור - מרתף1.pdf": air("11.BT-B01-AC-FL", "בניין התבור - מרתף1", building=""),
            "10 חדש.pdf": air("10.BT-B02-AC-FL", "בניין התבור - מרתף2", "P2"),
            "AC- דירה 3.pdf": air("1500-01", "דירה 3", "3", project="מתחם העמודים", stages=["לעיון"], building="", floors=[], changes=[], edition_date="05.08.26")}.items()})
        self.assertEqual([("46", "מיזוג", "P3", "2026-11-22", "current"), ("44", "מיזוג", "P0", "2025-05-07", "replaced"), ("44", "מיזוג", "P0", "2025-05-07", "current"),
                          ("44", "מיזוג", "P2", "2026-08-10", "current"), ("?", "מיזוג", "3", "2026-08-05", "review")], list(got.values()))
        self.assertEqual(["building"], self.why["AC- דירה 3.pdf"])  # nothing in it says which building flat 3 is in

    def test_plumbing_with_one_number_in_both_buildings(self):
        got = self.take_in({("אינסטצליה ", k): v for k, v in {
            "התבור 46 קרקע ביוב.pdf": pipes("GF-PL-FL_SD", "התבור 46", "קומת קרקע", SEWAGE, "2"),
            "1604_46-GF-PL-FL_SD.pdf": pipes("GF-PL-FL_SD", "התבור 46", "קומת קרקע", SEWAGE, "3", "04.08.2026"),
            "התבור 44 גג.pdf": pipes("RF-PL-FL", "התבור 44", "קומת גג", SEWAGE),
            "התבור 46 גג.pdf": pipes("RF-PL-FL", "התבור 46", "קומת גג", SEWAGE),
            "44-46 מרתף 1.pdf": pipes("BM1-PL-FL_WF", "התבור 44-46", "מרתף 1", WATER)}.items()})
        self.assertEqual([("46", "2", "replaced"), ("46", "3", "current"), ("44", "1", "current"), ("46", "1", "current"), ("all", "1", "current")], [(b, n, s) for b, _t, n, _d, s in got.values()])

    def test_plans_already_in_are_put_right(self):
        """A sheet that was taken in before these rules, by the first issue's date and in the building of the project's name."""
        self.take_in({("חשמל", "x.pdf"): POWER_LIST, ("חשמל", "9.pdf"): power("9", "בית העמודים", "קומת מרתף 3-")})
        with A.app.app_context():
            d = A.db()
            f = json.loads(d.execute("SELECT fields FROM plan_editions WHERE id=2").fetchone()[0])
            f.update(edition_date="2022-05-16", building_id=2)
            d.execute("UPDATE plan_editions SET edition_date='2022-05-16', fields=? WHERE id=2", (json.dumps(f),))
            d.execute("UPDATE plan_docs SET building_id=2 WHERE sheet_no='9'")
            d.execute("DELETE FROM app_settings WHERE key='plan_rules'")
            d.commit()
            P.again_by_new_rules()
        self.assertEqual([("2025-04-14", "current", 1)], self.rows("SELECT e.edition_date, e.state, p.building_id FROM plan_editions e JOIN plan_docs p ON p.id=e.doc_id WHERE e.id=2"))

    BOARDS = {("חשמל", "20.pdf"): power("20", "בית העמודים", title="תכנית לוחות חשמל בית העמודים ציבורי", kind=R.SCHEME),
              ("חשמל", "22.pdf"): power("22", "תבור 44", title="תכנית לוחות חשמל הנובר 44 ציבורי", kind=R.SCHEME),
              ("חשמל", "40.pdf"): power("40", "תבור 44", title="סכמה עקרונית ללוח", kind=R.SCHEME),
              ("חשמל", "list.pdf"): {**POWER_LIST, "sheets": [*POWER_LIST["sheets"], {"no": "5521-20", "title": "לוחות חשמל בית העמודים ציבורי", "edition": "", "date": ""}]}}
    PLACES = {"20.pdf": "46", "22.pdf": "44", "40.pdf": "all"}

    def test_a_board_of_one_building_is_not_shown_in_the_other(self):
        """A drawing called a scheme only by its look belongs to the building it names; a principle scheme is good for both."""
        got = self.take_in(self.BOARDS)
        self.assertEqual(self.PLACES, {k: got[k][0] for k in self.PLACES})
        with A.app.app_context():  # as they were taken in before, and approved by a person
            d = A.db()
            for e in d.execute("SELECT id, fields FROM plan_editions WHERE original_name<>'list.pdf'").fetchall():
                f = {**json.loads(e["fields"]), "building_id": None, "all_buildings": True}
                d.execute("UPDATE plan_editions SET fields=?, state='current', decided_by='מפקח' WHERE id=?", (json.dumps(f), e["id"]))
            d.execute("UPDATE plan_docs SET building_id=NULL")
            d.execute("DELETE FROM app_settings WHERE key='plan_rules'")
            d.commit()
            P.again_by_new_rules()
        got = self.taken()
        self.assertEqual(self.PLACES, {k: got[k][0] for k in self.PLACES})
        self.assertEqual([("20", 2), ("22", 1), ("40", None)], self.rows("SELECT sheet_no, building_id FROM plan_docs WHERE sheet_no IN ('20','22','40') ORDER BY sheet_no"))

    def test_the_top_storey_that_the_architect_calls_the_roof(self):
        arch = lambda no, title, level: {"kind": "תוכנית", "title": title, "discipline": "אדריכל", "office": "משרד חשמל", "stages": ["לביצוע"], "sheet_no": no, "project": "התבור 44", "building": "התבור 44",
                                         "job_no": "7", "edition": "1", "edition_date": "01.10.26", "floors": [], "levels": [{"name": "", "rel": level, "abs": ""}]}
        self.take_in({("א", "56.pdf"): arch("56", "קומת גג", "+19.80"), ("א", "57.pdf"): arch("57", "קומת גג עליון", "+23.10"),
                      ("ק", "106.pdf"): {**arch("106", "קומה 6", "+19.80"), "discipline": "קונסטרוקטור"}, ("ק", "107.pdf"): {**arch("107", "קומת גג", ""), "levels": [], "discipline": "קונסטרוקטור"},
                      ("חשמל", "18.pdf"): power("18", "תבור 44", "קומת גג", title="תכנית חשמל קומת גג"), ("חשמל", "19.pdf"): power("19", "תבור 44", "גג טכני", title="תכנית חשמל גג טכני")})
        with A.app.test_request_context():
            d = A.db()
            d.execute("UPDATE plan_docs SET level=19.8, floors='[\"f6\"]' WHERE sheet_no='106'")
            d.execute("INSERT INTO plan_levels(site_id, building_id, rel, floor_key) VALUES (1,1,19.8,'f6')")
            d.execute("INSERT INTO plan_levels(site_id, building_id, rel, floor_key) VALUES (1,1,23.1,'roof')")
            v = P.building_view(1, P.buildings(1)[0], P.site_plans(1), True)
            self.assertEqual({"f6": {"56", "106", "18"}, "roof": {"57", "107", "19"}}, {r["key"]: {p["sheet"] for p in r["plans"]} for r in v["up"] if r["plans"]})

    def test_a_list_with_no_heading_tells_where_the_sheets_that_waited_belong(self):
        plain = lambda no, title="תכנית חשמל כח ומאור", **more: power(no, "", title=title, project="", building="", **more)
        files = {("חשמל ", "תוכנית מס' 1.pdf"): plain("1"), ("חשמל ", "תוכנית מס' 9.pdf"): plain("9"), ("חשמל ", "תוכנית מס' 27.pdf"): plain("27", ""),
                 ("חשמל ", "רשימת תוכניות חשמל בית העמודים.pdf"): {**POWER_LIST, "title": "", "kind": "רשימה"}}
        want = {"תוכנית מס' 1.pdf": ("46", "current"), "תוכנית מס' 9.pdf": ("44", "current"), "תוכנית מס' 27.pdf": ("all", "current"), "רשימת תוכניות חשמל בית העמודים.pdf": ("all", "current")}
        with mock.patch.object(P, "_title_not_written", return_value=""):  # as it was
            self.assertEqual({"review"}, {v[4] for v in self.take_in(files).values()})
        with A.app.app_context():
            A.db().execute("DELETE FROM app_settings WHERE key='plan_rules'")
            P.again_by_new_rules()
            P.first_in_force()
            A.db().commit()
        self.assertEqual(want, {k: (v[0], v[4]) for k, v in self.taken().items()})
        self.assertEqual([("תאורת חוץ",)], self.rows("SELECT title FROM plan_editions WHERE original_name LIKE '%27.pdf'"))

    def test_words(self):
        self.assertEqual(["2025-05-07", "2022-09-01", "2023-06-20", ""], [R.iso_date(x) for x in ("07-MAY-25", "01-SEP-22", "20 June 2023", "20 June 10:30")])
        order = lambda a, b: R.edition_order({"edition": a}, {"edition": b})
        self.assertEqual([1, 1, 1, -1, None], [order("P3", "P1"), order("P10", "P9"), order("E4.1", "E2.3"), order("E2.1", "E2.2"), order("P3", "T1")])
        self.assertEqual(["1", "31"], R.index_keys([{"no": "5521-1"}, {"no": "5521-31"}]))
        self.assertEqual(["1604-GF", "RF"], R.index_keys([{"no": "1604-GF"}, {"no": "RF"}]))

    def test_the_architect_is_always_first_and_each_plan_says_its_trade(self):
        self.take_in({("חשמל", "a.pdf"): power("15", "תבור 44", "קומה ג'"), ("אינסטצליה", "b.pdf"): pipes("L03-PL-FL", "התבור 44", "קומה 3", WATER),
                      ("אדריכל", "c.pdf"): {**pipes("53", "התבור 44", "קומה 3", "תוכנית"), "discipline": "אדריכל", "office": "משרד חשמל"}})
        c = self.login("sup@test")
        html = c.get("/sites/1/plans?b=1").get_data(as_text=True)
        self.assertEqual(["אדריכל", "אינסטלציה", "חשמל"], re.findall(r'<span class="tr">([^<]+)', html))
        tabs = html[html.index('aria-label="תחום"'):]
        self.assertLess(tabs.index("אדריכל"), tabs.index("אינסטלציה"))
        self.assertEqual(["", "אדריכל"], sorted(["אדריכל", ""], key=R.trade_order)[::-1])

    def test_a_sheet_that_was_split_in_two(self):
        """The lobbies: edition 27 is one sheet, number 1. In edition 28 sheet 1 is the basements, and what was in 27 is sheet 2."""
        def lobby(no, edition, floors, stage):
            rows = [{"no": "16", "date": "08.05.2025", "text": "מהדורה לביצוע"}, {"no": "27", "date": "17.09.2026", "text": "עדכון תכניות לביצוע"}, {"no": "28", "date": "06.10.2026", "text": "עדכון תכניות לביצוע"}]
            return {**pipes(no, "התבור 44", "", "", edition, "", doc_date=""), "title": "פריסת לוביים", "discipline": "אדריכל", "floors": floors, "stages": [stage], "changes": [r for r in rows if r["no"] <= edition]}
        up, down = ["קומת קרקע", "קומה טיפוסית", "קומת גג"], ["מרתף 3-", "מרתף 2-", "מרתף 1-"]
        old, one, two = (("אדריכלות", "פריסת לוביים.pdf"), lobby("1", "27", up, "לביצוע")), (("אדריכלות", "1-פריסת לוביים-.pdf"), lobby("1", "28", down, "לעיון")), (("אדריכלות", "2-פריסת לוביים-.pdf"), lobby("2", "28", up, "לעיון"))
        for files in ([one, two, old], [old, one, two], [two, old, one]):
            with self.subTest(files[0][0][1]):
                got = self.take_in(dict(files))
                self.assertEqual({"פריסת לוביים.pdf": "replaced", "1-פריסת לוביים-.pdf": "current", "2-פריסת לוביים-.pdf": "current"}, {k: v[4] for k, v in got.items()})
                self.assertEqual(self.doc["2-פריסת לוביים-.pdf"], self.doc["פריסת לוביים.pdf"])
                self.assertNotEqual(self.doc["2-פריסת לוביים-.pdf"], self.doc["1-פריסת לוביים-.pdf"])
                with A.app.app_context():
                    for table in ("plan_editions", "plan_docs", "plan_drive_seen", "plan_intake", "plan_buildings", "plan_offices", "plan_issues", "plan_drive"):
                        A.db().execute(f"DELETE FROM {table}")
                    A.db().commit()

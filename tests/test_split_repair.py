"""A file named with a date is one protocol of that date, even when a page inside it quotes an earlier
meeting date. Protocols an older intake split that way are joined back only on the supervisor's approval."""
import io
import json
from unittest import mock

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def row(n, task, date):
    return {"number": n, "topic": "מעליות", "task": task, "assignee": "דני", "target": "לידיעה", "meeting_date": date}


class SplitRepairTests(AppTestCase):
    def test_file_date_wins_over_dates_quoted_inside(self):
        rows = [row("1", "בדיקת מעלית ראשית בבניין", "19.10.25"), row("13", "פתרון חימום מים בבניין לשימור", "14.09.25")]
        c = self.login("admin@test")
        with mock.patch.object(A, "extract_rows", return_value=rows):
            c.post("/sites/1/meetings/new", data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4"), "סיכום פגישה- 19.10.2025.pdf")},
                   content_type="multipart/form-data")
        got = [tuple(r) for r in self._q("SELECT meeting_date, staged_rows FROM meetings")]
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "2025-10-19")
        self.assertEqual(len(json.loads(got[0][1])), 2)

    def _q(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchall()

    def _pub(self, rows, day_txt, name):
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1,'ביצוע',?,?,?)",
                            (name, json.dumps(rows, ensure_ascii=False), A.parse_date(day_txt))).lastrowid
            A.publish_meeting(mid)
            return mid

    def test_fragments_are_joined_back_only_when_approved(self):
        name = "סיכום פגישה- 19.10.2025.pdf"
        frag = self._pub([row("13", "פתרון חימום מים בבניין לשימור", "14.09.25")], "14.09.25", name)
        main = self._pub([row("1", "בדיקת מעלית ראשית בבניין", "19.10.25")], "19.10.25", name)
        with A.app.app_context():
            groups = A.split_fragments(1)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["target"]["id"], main)
        c = self.login("sup@test")
        self.assertIn("פרוטוקולים שהתפצלו", c.get("/sites/1/split-repair").get_data(as_text=True))
        c.post("/sites/1/split-repair", data={})
        self.assertEqual(len(self._q("SELECT id FROM meetings")), 2)
        c.post("/sites/1/split-repair", data={"group": groups[0]["key"]})
        self.assertEqual([r[0] for r in self._q("SELECT id FROM meetings")], [main])
        self.assertEqual(len(self._q("SELECT id FROM task_occurrences WHERE meeting_id=?", (main,))), 2)
        self.assertEqual(len(self._q("SELECT id FROM task_occurrences WHERE meeting_id=?", (frag,))), 0)
        staged = json.loads(self._q("SELECT staged_rows FROM meetings WHERE id=?", (main,))[0][0])
        self.assertEqual({r["meeting_date"] for r in staged}, {"19.10.25"})
        with A.app.app_context():
            self.assertEqual(A.split_fragments(1), [])

    def test_a_file_with_only_fragments_gets_the_file_date(self):
        name = "סיכום פגישה- 28.09.2025.pdf"
        a = self._pub([row("1", "פתרון חימום מים בבניין לשימור", "14.09.25")], "14.09.25", name)
        self._pub([row("2", "בדיקת מעלית ראשית בבניין", "18.09.25")], "18.09.25", name)
        with A.app.app_context():
            key = A.split_fragments(1)[0]["key"]
        self.login("sup@test").post("/sites/1/split-repair", data={"group": key})
        self.assertEqual([tuple(r) for r in self._q("SELECT id, meeting_date FROM meetings")], [(a, "2025-09-28")])

    def test_a_wrong_year_in_the_file_name_is_not_offered_for_joining(self):
        a = self._pub([row("1", "פתרון חימום מים בבניין לשימור", "25.01.26")], "25.01.26", "סיכום פגישה- 01.02.2025.pdf")
        b = self._pub([row("1", "בדיקת מעלית ראשית בבניין", "17.08.25")], "17.08.25", "סיכום פגישה 28.07.25.pdf")
        with A.app.app_context():
            groups = A.split_fragments(1)
        self.assertEqual([g["manual"] for g in groups], [True, True])
        for g in groups:
            self.login("sup@test").post("/sites/1/split-repair", data={"group": g["key"]})
        self.assertEqual(sorted(tuple(r) for r in self._q("SELECT id, meeting_date FROM meetings")),
                         [(a, "2026-01-25"), (b, "2025-08-17")])

    def test_dates_that_disagree_stop_the_intake_until_a_date_is_chosen(self):
        rows = [row("1", "בדיקת מעלית ראשית בבניין", "25.01.26"), row("2", "פתרון חימום מים בבניין לשימור", "18.01.26")]
        c = self.login("admin@test")
        with mock.patch.object(A, "extract_rows", return_value=rows):
            c.post("/sites/1/meetings/new", data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4"), "סיכום פגישה- 01.02.2025.pdf")},
                   content_type="multipart/form-data")
        self.assertEqual(self._q("SELECT id FROM meetings"), [])
        review = self._q("SELECT id, reason, date_options FROM mail_review")
        self.assertEqual(len(review), 1)
        self.assertIn("יש לבחור תאריך", review[0]["reason"])
        self.assertEqual([d for d, _ in json.loads(review[0]["date_options"])], ["01.02.25", "25.01.26", "18.01.26"])
        page_html = c.get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("באיזה תאריך הפגישה?", page_html)
        rid = review[0]["id"]
        self.assertEqual(c.post(f"/admin/mail-review/{rid}/ingest", data={"kind": "ביצוע", "mode": "keep_both"}).status_code, 400)
        with mock.patch.object(A, "extract_rows", return_value=rows):
            c.post(f"/admin/mail-review/{rid}/ingest", data={"kind": "ביצוע", "mode": "keep_both", "date": "01.02.25",
                                                             "date_other": "01.02.26"})
        got = self._q("SELECT meeting_date, staged_rows FROM meetings")
        self.assertEqual([r[0] for r in got], ["2026-02-01"])  # the typed date wins over the choice
        self.assertEqual(len(json.loads(got[0][1])), 2)

    def test_file_that_agrees_with_its_name_is_taken_without_asking(self):
        rows = [row("1", "בדיקת מעלית ראשית בבניין", "19.10.25"), row("2", "פתרון חימום מים בבניין לשימור", "14.09.25")]
        with mock.patch.object(A, "extract_rows", return_value=rows):
            self.login("admin@test").post("/sites/1/meetings/new", data={"kind": "ביצוע", "file": (io.BytesIO(b"%PDF-1.4"), "x 19.10.2025.pdf")},
                                          content_type="multipart/form-data")
        self.assertEqual(self._q("SELECT id FROM mail_review"), [])
        self.assertEqual([r[0] for r in self._q("SELECT meeting_date FROM meetings")], ["2025-10-19"])

    def test_a_protocol_with_a_wrong_date_is_fixed_on_the_screen_and_leaves_the_list(self):
        a = self._pub([row("1", "פתרון חימום מים בבניין לשימור", "25.01.26")], "25.01.26", "סיכום פגישה- 01.02.2025.pdf")
        b = self._pub([row("1", "בדיקת מעלית ראשית בבניין", "22.11.26")], "22.11.26", "סיכום פגישה- 15.11.2026.pdf")
        c2 = self._pub([row("1", "בדיקת מעלית ראשית בבניין", "22.11.26")], "22.11.26", "סיכום פגישה 15.11.2026.pdf")
        ok = self._pub([row("1", "בדיקת מעלית ראשית בבניין", "08.02.26")], "08.02.26", "סיכום פגישה- 08.02.2025.pdf")
        c = self.login("sup@test")
        html = c.get("/sites/1/split-repair").get_data(as_text=True)
        self.assertIn("תאריכים לבדיקה (3)", html)  # only the year is wrong in #ok's name: its date is right, not listed
        self.assertNotIn(f"פרוטוקול #{ok}<", html)
        self.assertIn("7 ימים לפני התאריך שבשם הקובץ (01.02.25, וכנראה השנה בשם הקובץ שגויה: 2025 במקום 2026)", html)
        self.assertIn("לשנות את התאריך ל-01.02.26?", html)
        self.assertIn("כנראה אותו פרוטוקול נקלט פעמיים", html)
        c.post(f"/sites/1/split-repair/date/{a}", data={"answer": "yes"})
        c.post(f"/sites/1/split-repair/date/{b}", data={"answer": "other", "date_other": "15/11/26"})
        c.post(f"/sites/1/split-repair/date/{c2}", data={"answer": "no"})
        got = dict((r[0], r[1]) for r in self._q("SELECT id, meeting_date FROM meetings"))
        self.assertEqual(got, {a: "2026-02-01", b: "2026-11-15", c2: "2026-11-22", ok: "2026-02-08"})
        with A.app.app_context():
            self.assertEqual(A.split_fragments(1), [])
        self.assertEqual(self.login("owner@test").post(f"/sites/1/split-repair/date/{a}", data={"answer": "yes"}).status_code, 403)
        self.assertEqual(c.post(f"/sites/1/split-repair/date/{a}", data={}).status_code, 400)

    def test_owner_cannot_open_the_repair(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/split-repair").status_code, 403)

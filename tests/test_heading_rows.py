"""Section headings written in a protocol's task column ('חריגים מאושרים', 'תכנון') are not tasks:
they are not recorded, and those recorded before can be cancelled from one page."""
import unittest

from test_app import AppTestCase
import app as A
import protocol_parser as P


class HeadingRuleTests(unittest.TestCase):
    def test_headings(self):
        for t in ("חריגים מאושרים", "חריגים לא מאושרים", "חריגים - הגשה", "היתר שינויים", "תכנון",
                  "שינויי דיירים", "עבודות נוספות - חריגים"):
            self.assertTrue(P.looks_like_heading(t), t)

    def test_tasks(self):
        for t in ("התבור 44 - ריצוף צף", "לעדכן נוסף מיגון בהתאמה לשינוי הנדרש ראה סעיף",
                  "בית העמודים מיגון :בורות קליטה", "לבצע ניקיון", "להעביר תוכניות", ""):
            self.assertFalse(P.looks_like_heading(t), t)

    def test_a_short_row_with_someone_or_a_target_is_a_task(self):
        self.assertFalse(P.looks_like_heading("תכנון", assignee="אדריכל"))
        self.assertFalse(P.looks_like_heading("תכנון", target="מיידי"))
        self.assertFalse(P.looks_like_heading("תכנון", update="הוגש"))


class HeadingPageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.head = d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1,'H1','חריגים מאושרים','פתוחה')").lastrowid
            self.task = d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1,'H2','לעדכן מיגון בהתאמה לשינוי','פתוחה')").lastrowid
            self.other = d.execute("INSERT INTO tasks(site_id, public_no, text, status, target_text) VALUES (1,'H3','תכנון','פתוחה','מיידי')").lastrowid
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,1,'2026-11-01')", (self.head,))
            d.commit()

    def test_warnings_page_points_to_the_headings(self):
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn("נמצאו 1 כותרות", html)
        self.assertIn("/sites/1/heading-rows", html)

    def test_cancel_the_marked(self):
        c = self.login("sup@test")
        html = c.get("/sites/1/heading-rows").get_data(as_text=True)
        self.assertIn("חריגים מאושרים", html)
        self.assertNotIn("לעדכן מיגון", html)
        # an id that is not a heading is never cancelled from here
        c.post("/sites/1/heading-rows", data={"task_id": [str(self.head), str(self.task)]})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.head,)), "בוטלה")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.task,)), "פתוחה")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.other,)), "פתוחה")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)
        self.assertNotIn("כותרות של פרקים", c.get("/sites/1/warnings").get_data(as_text=True))

    def test_only_task_managers(self):
        r = self.login("cons@test").post("/sites/1/heading-rows", data={"task_id": str(self.head)})
        self.assertIn(r.status_code, (302, 403))
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.head,)), "פתוחה")


class HeadingIntakeTests(unittest.TestCase):
    def test_a_heading_row_is_not_read_as_a_task(self):
        from test_column_mapping import _read
        v = lambda t: t[::-1]  # the PDF holds Hebrew in visual order
        header = [v("יעד"), v("לטיפול"), v("משימה"), v("נושא"), "#"]
        rows, _ = _read([header,
                         ["", "", v("חריגים מאושרים"), "", "1"],
                         [v("מיידי"), v("אלון"), v("לעדכן מיגון בהתאמה לשינוי"), "", "2"],
                         ["", v("אלון"), v("תכנון"), "", "3"]])
        self.assertEqual([r["number"] for r in rows], ["2", "3"])
        self.assertEqual(rows[0]["task"], "לעדכן מיגון בהתאמה לשינוי")

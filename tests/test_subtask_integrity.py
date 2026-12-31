"""Sub-task links stay one level deep and never form a loop: after publishing, after the periodic
sub-item linking and after an automatic merge. The intake log counts responsibility changes."""
import json
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def row(n, topic, task, who="דני כהן", target="15.12.26", date="01.12.26"):
    return {"number": n, "topic": topic, "task": task, "assignee": who, "target": target, "meeting_date": date}


class SubtaskIntegrityTests(AppTestCase):
    def pub(self, rows, day):
        d = A.db()
        mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1,'ביצוע','f.pdf',?,?)",
                        (json.dumps(rows, ensure_ascii=False), day)).lastrowid
        A.publish_meeting(mid)
        return mid

    def parents(self):
        return {r[0]: r[1] for r in A.db().execute("SELECT id, parent_task_id FROM tasks")}

    def assertNoLoop(self, parents):
        for tid, p in parents.items():
            if p is not None:
                self.assertNotEqual(p, tid)
                self.assertIsNone(parents.get(p), f"task {tid} hangs under {p}, which is itself a sub-task")

    def test_publish_then_site_page_makes_no_loop_and_keeps_both_tasks_visible(self):
        with A.app.app_context():
            self.pub([row("9.1", "מיזוג אוויר", "התקנת יחידות מיזוג בקומה שלישית בצד מערב")], "01.12.26")
            self.pub([row("9.2", "מיזוג אוויר", "בדיקת לחץ צנרת גז במעבים על הגג", date="08.12.26")], "08.12.26")
            parents = self.parents()
        self.assertNoLoop(parents)
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("יחידות מיזוג", html)
        self.assertIn("לחץ צנרת", html)

    def test_new_sub_task_never_hangs_under_another_sub_task(self):
        with A.app.app_context():
            self.pub([row("9.1", "מיזוג אוויר", "התקנת יחידות מיזוג בקומה שלישית בצד מערב")], "01.12.26")
            self.pub([row("9.2", "מיזוג אוויר", "בדיקת לחץ צנרת גז במעבים על הגג", date="08.12.26")], "08.12.26")
            self.pub([row("9.3", "מיזוג אוויר", "החלפת מסנני אוויר ביחידות הקיימות בלובי", date="15.12.26")], "15.12.26")
            parents = self.parents()
        self.assertNoLoop(parents)

    def test_merge_moves_sub_tasks_to_the_task_that_stays(self):
        with A.app.app_context():
            d = A.db()
            ids = []
            for code in ("M1", "M2"):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                          "VALUES (1, ?, 'איטום', 'איטום גג בניין A כולל יריעות ביטומניות ובדיקת הצפה', 'פתוחה', 'דני כהן', '2026-11-01')",
                          (code,))
                ids.append(d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0])
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at, parent_task_id) "
                      "VALUES (1, 'C1', 'חשמל', 'הזמנת לוח חשמל ראשי לבניין', 'פתוחה', 'משה לוי', '2026-11-01', ?)", (ids[0],))
            child = d.execute("SELECT id FROM tasks WHERE public_no='C1'").fetchone()[0]
            d.commit()
            mg, mt, _ = A._auto_merge_site(1)
            parents = self.parents()
            cancelled = d.execute("SELECT status, merged_into FROM tasks WHERE id=?", (ids[0],)).fetchone()
        self.assertEqual((mg, mt), (1, 1))
        self.assertEqual(tuple(cancelled), ("בוטלה", ids[1]))
        self.assertEqual(parents[child], ids[1])
        self.assertNoLoop(parents)

    def test_site_page_shows_protocol_count_and_first_last_dates(self):
        t = "התקנת יחידות מיזוג בקומה שלישית בצד מערב"
        with A.app.app_context():
            # the item number changes from protocol to protocol; the task is followed by its content
            self.pub([row("3", "מיזוג אוויר", t)], "01.12.26")
            self.pub([row("7", "מיזוג אוויר", t, date="08.12.26")], "08.12.26")
            self.pub([row("2", "מיזוג אוויר", t, date="15.12.26")], "15.12.26")
            tid = A.db().execute("SELECT id FROM tasks").fetchone()[0]
            seen = A.task_appearances(1)
        self.assertEqual(seen[tid], {"count": 3, "first": "01.12.26", "last": "15.12.26"})
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("הופיעה ב-3 פרוטוקולים · מ-01.12.26 עד 15.12.26", html)

    def test_intake_log_counts_responsibility_changes(self):
        t = "התקנת יחידות מיזוג בקומה שלישית בצד מערב"
        with A.app.app_context():
            self.pub([row("1", "מיזוג אוויר", t)], "01.12.26")
            self.pub([row("1", "מיזוג אוויר", t, who="משה לוי", date="08.12.26")], "08.12.26")
            summary = A.db().execute("SELECT summary FROM intake_log ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("שינויי אחראי: 1", summary)

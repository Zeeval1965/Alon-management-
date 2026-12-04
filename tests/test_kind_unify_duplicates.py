"""Weekly ('שבועית', older protocols) and execution ('ביצוע') are one kind: a new execution protocol continues
the tasks of an older weekly one. Stored weekly protocols are converted only on the admin's approval.
Tasks recorded twice (one waiting for closure, one opened later in the same topic) are merged only when a
supervisor approves the pair."""
import json
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

TEXT = "התקנת יחידות מיזוג בקומה שלישית בצד מערב"


def row(n, topic, task, date, who="דני כהן"):
    return {"number": n, "topic": topic, "task": task, "assignee": who, "target": "15.12.26", "meeting_date": date}


class KindUnifyDuplicatesTests(AppTestCase):
    def pub(self, rows, day, kind):
        d = A.db()
        mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1,?,?,?,?)",
                        (kind, f"{day}.pdf", json.dumps(rows, ensure_ascii=False), day)).lastrowid
        A.publish_meeting(mid)
        return mid

    def test_execution_protocol_continues_tasks_of_an_older_weekly_protocol(self):
        with A.app.app_context():
            self.pub([row("1", "מיזוג אוויר", TEXT, "15.11.26")], "15.11.26", "שבועית")
            self.pub([row("4", "מיזוג אוויר", TEXT, "06.12.26")], "06.12.26", "ביצוע")
            tasks = A.db().execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            pending = A.db().execute("SELECT COUNT(*) FROM task_closure_pending").fetchone()[0]
        self.assertEqual(tasks, 1)
        self.assertEqual(pending, 0)

    def test_weekly_task_missing_from_execution_protocol_waits_for_closure(self):
        with A.app.app_context():
            self.pub([row("1", "מיזוג אוויר", TEXT, "15.11.26"),
                      row("2", "חשמל", "הזמנת לוח חשמל ראשי לבניין והתקנה בחדר החשמל", "15.11.26")], "15.11.26", "שבועית")
            self.pub([row("1", "מיזוג אוויר", TEXT, "06.12.26")], "06.12.26", "ביצוע")
            pending = A.db().execute("SELECT COUNT(*) FROM task_closure_pending").fetchone()[0]
        self.assertEqual(pending, 1)

    def test_unify_kinds_screen_previews_then_converts(self):
        with A.app.app_context():
            self.pub([row("1", "מיזוג אוויר", TEXT, "15.11.26")], "15.11.26", "שבועית")
        c = self.login("admin@test")
        self.assertIn("15.11.26.pdf", c.get("/admin/unify-kinds").get_data(as_text=True))
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT kind FROM meetings").fetchone()[0], "שבועית")
        c.post("/admin/unify-kinds")
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT kind FROM meetings").fetchone()[0], "ביצוע")
        self.assertEqual(self.login("sup@test").get("/admin/unify-kinds").status_code, 403)

    def test_duplicate_pair_is_shown_and_merged_only_when_approved(self):
        with A.app.app_context():
            # a reworded row was not recognised as a continuation: the old task waits for closure, a new one opened
            self.pub([row("1", "איטום", "איטום גג בניין A כולל יריעות ביטומניות", "15.11.26")], "15.11.26", "ביצוע")
            self.pub([row("3", "איטום", "השלמת איטום גג בניין A כולל יריעות ביטומניות ובדיקת הצפה ותיקון חדירות", "06.12.26")],
                     "06.12.26", "ביצוע")
            old, new = [r[0] for r in A.db().execute("SELECT id FROM tasks ORDER BY id")]
            pairs = A.duplicate_pairs(1)
        self.assertEqual([(p["old"]["id"], p["new"]["id"]) for p in pairs], [(old, new)])
        c = self.login("sup@test")
        self.assertIn("משימות שנרשמו פעמיים", c.get("/sites/1/duplicates").get_data(as_text=True))
        c.post("/sites/1/duplicates", data={})  # nothing chosen: nothing changes
        with A.app.app_context():
            self.assertIsNone(A.db().execute("SELECT merged_into FROM tasks WHERE id=?", (old,)).fetchone()[0])
        c.post("/sites/1/duplicates", data={"pair": f"{old}:{new}"})
        with A.app.app_context():
            d = A.db()
            self.assertEqual(tuple(d.execute("SELECT status, merged_into FROM tasks WHERE id=?", (old,)).fetchone()),
                             ("בוטלה", new))
            self.assertEqual(d.execute("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (new,)).fetchone()[0], 2)
            self.assertEqual(d.execute("SELECT COUNT(*) FROM task_closure_pending").fetchone()[0], 0)
            self.assertEqual(A.task_appearances(1)[new]["count"], 2)

    def test_pairs_never_cross_topics(self):
        with A.app.app_context():
            self.pub([row("1", "איטום", "איטום גג בניין A כולל יריעות ביטומניות", "15.11.26")], "15.11.26", "ביצוע")
            self.pub([row("3", "חשמל", "איטום גג בניין A כולל יריעות ביטומניות ובדיקת הצפה", "06.12.26")], "06.12.26", "ביצוע")
            self.assertEqual(A.duplicate_pairs(1), [])

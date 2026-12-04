"""Stage B review fixes: publishing once, older protocols as history, yellow rows that keep their task,
responsibility moving with the protocol, merges and deletions that leave nothing behind, a mail intake
that survives one bad message, and the small safety checks."""
import glob
import json
import os
import tempfile
from unittest import mock

from test_app import AppTestCase
from test_mail_intake_end_to_end import FakeMailbox, _mail, ROW
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def row(number, task, day, assignee="", target="", topic="חשמל", flags=None):
    return {"number": number, "topic": topic, "task": task, "assignee": assignee, "target": target,
            "meeting_date": day, "flags": flags or []}


TASK_A = "להשלים לוח חשמל ראשי בקומה שנייה של הבניין"
TASK_B = "להתקין גופי תאורה בחדר המדרגות המרכזי בבניין"


class StageBCase(AppTestCase):
    def draft(self, rows, iso_day, kind="ביצוע"):
        with A.app.app_context():
            cur = A.db().execute(
                "INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows, source_name) "
                "VALUES (1, ?, ?, 'draft', ?, 'p.pdf')", (kind, iso_day, json.dumps(rows, ensure_ascii=False)))
            A.db().commit()
            return cur.lastrowid

    def publish(self, rows, iso_day, kind="ביצוע"):
        mid = self.draft(rows, iso_day, kind)
        with A.app.test_request_context():
            result = A.publish_meeting(mid)
        return mid, result

    def task(self, text):
        return self.db_one("SELECT * FROM tasks WHERE text=?", (text,))

    def add_person(self, first, last):
        with A.app.app_context():
            cur = A.db().execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?,?,?)", (f"{first}@x.test", first, last))
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (cur.lastrowid,))
            A.db().commit()
            return cur.lastrowid


class PublishTests(StageBCase):
    def test_a_published_protocol_is_never_published_twice(self):
        mid, _ = self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        with A.app.test_request_context():
            again = A.publish_meeting(mid)
        self.assertTrue(again.get("already"))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE meeting_id=?", (mid,)), 1)

    def test_review_page_does_not_republish(self):
        mid, _ = self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        c = self.login("admin@test")
        r = c.post(f"/meetings/{mid}/review", data={"action": "publish", "task_0": "טקסט אחר לגמרי"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE meeting_id=?", (mid,)), 1)
        self.assertIsNotNone(self.task(TASK_A))

    def test_older_protocol_adds_history_only(self):
        self.publish([row("1", TASK_A, "10.11.26", assignee="דני לוי", target="20.11.26"),
                      row("2", TASK_B, "10.11.26")], "2026-11-10")
        newer = self.task(TASK_A)
        _, result = self.publish([row("1", TASK_A, "02.11.26", assignee="יוסי כהן", target="05.11.26"),
                                  row("2", "לתקן את דלת הכניסה הראשית לבניין המגורים", "02.11.26")], "2026-11-02")
        self.assertTrue(result["history_only"])
        after = self.task(TASK_A)
        self.assertEqual(after["target_text"], "20.11.26")
        self.assertEqual(after["assignee_text"], "דני לוי")
        self.assertEqual(after["last_meeting_id"], newer["last_meeting_id"])
        self.assertIsNotNone(self.task("לתקן את דלת הכניסה הראשית לבניין המגורים"))  # missing task is created
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)  # B is not "gone"
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (after["id"],)), 2)

    def test_older_protocol_does_not_reopen_a_closed_task(self):
        self.publish([row("1", TASK_A, "10.11.26")], "2026-11-10")
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='בוצע', closed_at='2026-11-11' WHERE text=?", (TASK_A,))
            A.db().commit()
        self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        self.assertEqual(self.task(TASK_A)["status"], "בוצע")

    def test_newer_protocol_still_updates(self):
        self.publish([row("1", TASK_A, "02.11.26", target="05.11.26")], "2026-11-02")
        _, result = self.publish([row("1", TASK_A, "10.11.26", target="20.11.26")], "2026-11-10")
        self.assertFalse(result["history_only"])
        self.assertEqual(self.task(TASK_A)["target_text"], "20.11.26")

    def test_task_behind_a_yellow_row_is_not_sent_to_closure(self):
        self.publish([row("1", TASK_A, "02.11.26"), row("2", TASK_B, "02.11.26")], "2026-11-02")
        self.publish([row("1", TASK_A, "10.11.26"),
                      row("2", TASK_B, "10.11.26", flags=["יעד לא מזוהה"])], "2026-11-10")
        b = self.task(TASK_B)
        self.assertIsNone(self.db_one("SELECT 1 FROM task_closure_pending WHERE task_id=?", (b["id"],)))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM admin_queue WHERE status='נמחק בפרסום'"), 1)

    def test_task_really_missing_still_goes_to_closure(self):
        self.publish([row("1", TASK_A, "02.11.26"), row("2", TASK_B, "02.11.26")], "2026-11-02")
        self.publish([row("1", TASK_A, "10.11.26")], "2026-11-10")
        b = self.task(TASK_B)
        self.assertIsNotNone(self.db_one("SELECT 1 FROM task_closure_pending WHERE task_id=?", (b["id"],)))

    def test_responsibility_moves_with_the_protocol(self):
        dani = self.add_person("דני", "לוי")
        yossi = self.add_person("יוסי", "כהן")
        self.publish([row("1", TASK_A, "02.11.26", assignee="דני לוי")], "2026-11-02")
        t = self.task(TASK_A)
        self.assertIsNotNone(self.db_one("SELECT 1 FROM task_assignments WHERE task_id=? AND contact_id=?", (t["id"], dani)))
        self.publish([row("1", TASK_A, "10.11.26", assignee="יוסי כהן")], "2026-11-10")
        people = {r["contact_id"]: r for r in self.db_rows(
            "SELECT contact_id, confirmed, is_responsible FROM task_assignments WHERE task_id=?", (t["id"],))}
        self.assertNotIn(dani, people)
        self.assertEqual((people[yossi]["confirmed"], people[yossi]["is_responsible"]), (1, 1))

    def test_a_copied_person_stays_when_responsibility_moves(self):
        dani = self.add_person("דני", "לוי")
        cc = self.add_person("רונית", "שמש")
        self.publish([row("1", TASK_A, "02.11.26", assignee="דני לוי")], "2026-11-02")
        t = self.task(TASK_A)
        with A.app.app_context():
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_cc) VALUES (?,?,1,1)", (t["id"], cc))
            A.db().commit()
        self.publish([row("1", TASK_A, "10.11.26", assignee="יוסי כהן")], "2026-11-10")
        ids = {r["contact_id"] for r in self.db_rows("SELECT contact_id FROM task_assignments WHERE task_id=?", (t["id"],))}
        self.assertIn(cc, ids)
        self.assertNotIn(dani, ids)

    def db_rows(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchall()


class MergeAndDeleteTests(StageBCase):
    def test_merge_moves_comments_files_and_people(self):
        self.publish([row("1", TASK_A, "02.11.26"), row("2", TASK_B, "02.11.26", topic="תאורה")], "2026-11-02")
        head, member = self.task(TASK_A)["id"], self.task(TASK_B)["id"]
        dani = self.add_person("דני", "לוי")
        with A.app.test_request_context():
            d = A.db()
            d.execute("INSERT INTO task_comments(task_id, text) VALUES (?, 'הערה')", (member,))
            d.execute("INSERT INTO task_attachments(task_id, site_id, original_name, stored_name) VALUES (?,1,'a.pdf','x')", (member,))
            d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) VALUES (?,?,1,1)", (member, dani))
            A.merge_tasks(head, [member], "בדיקה")
            d.commit()
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_comments WHERE task_id=?", (head,)), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_attachments WHERE task_id=?", (head,)), 1)
        self.assertEqual(self.db_val("SELECT is_responsible FROM task_assignments WHERE task_id=? AND contact_id=?",
                                     (head, dani)), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_assignments WHERE task_id=?", (member,)), 0)

    def test_deleting_a_protocol_leaves_no_orphans(self):
        m1, _ = self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        m2, _ = self.publish([row("1", TASK_A, "10.11.26"), row("2", TASK_B, "10.11.26")], "2026-11-10")
        a, b = self.task(TASK_A)["id"], self.task(TASK_B)["id"]
        with A.app.app_context():
            A.db().execute("INSERT INTO task_attachments(task_id, site_id, original_name, stored_name) VALUES (?,1,'a','x')", (b,))
            A.db().execute("INSERT INTO task_closure_pending(task_id, meeting_id) VALUES (?,?)", (b, m1))
            A.db().execute("UPDATE tasks SET parent_task_id=? WHERE id=?", (b, a))
            A.db().commit()
        c = self.login("admin@test")
        c.post(f"/meetings/{m2}/delete", data={"confirm": "מחק"})
        self.assertIsNone(self.task(TASK_B))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_attachments WHERE task_id=?", (b,)), 0)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending WHERE task_id=?", (b,)), 0)
        kept = self.task(TASK_A)
        self.assertIsNone(kept["parent_task_id"])
        self.assertEqual(kept["last_meeting_id"], m1)


class TwoMessageBox(FakeMailbox):
    def search(self, *_):
        return None, [b" ".join(str(i + 1).encode() for i in range(len(self.messages)))]


class MailIntakeTests(StageBCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            A.db().execute("UPDATE sites SET mail_keyword='הלל הזקן' WHERE id=1")
            A.db().execute("INSERT INTO mail_senders(email) VALUES ('supervisor@test')")
            A.db().commit()

    def test_one_bad_message_does_not_stop_the_others(self):
        calls = []

        def extract(*a, **k):
            calls.append(1)
            if len(calls) == 1:
                raise ValueError("קובץ פגום")
            return [dict(ROW)]
        env = {"GMAIL_USER": "box@test", "GMAIL_APP_PASSWORD": "pw"}
        box = TwoMessageBox([_mail("<bad@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית"),
                           _mail("<good@t>", "supervisor@test", "הלל הזקן - סיכום פגישה שבועית")])
        with mock.patch.dict(os.environ, env), mock.patch("imaplib.IMAP4_SSL", return_value=box), \
                mock.patch.object(A, "extract_rows", side_effect=extract):
            with A.app.app_context():
                result = A.mail_poll_once()
        self.assertEqual(result["processed"], 2)
        self.assertIn("שגיאה בעיבוד", result["items"][0]["status"])
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM mail_review WHERE reason LIKE 'שגיאה בעיבוד%'"), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM meetings WHERE source_name='protocol.pdf'"), 1)

    def test_temporary_pdf_copy_is_removed(self):
        before = set(glob.glob(os.path.join(tempfile.gettempdir(), "*.pdf")))
        with mock.patch.object(A, "extract_rows", return_value=[dict(ROW)]):
            with A.app.test_request_context():
                A._ingest_pdf(1, b"%PDF-1.4 fake", "p.pdf")
        self.assertEqual(set(glob.glob(os.path.join(tempfile.gettempdir(), "*.pdf"))) - before, set())


class SmallSafetyTests(StageBCase):
    def test_backslash_next_is_not_followed(self):
        with A.app.app_context():
            self.assertEqual(A._safe_next("/\\evil.example", "/home"), "/home")
            self.assertEqual(A._safe_next("//evil.example", "/home"), "/home")
            self.assertEqual(A._safe_next("/sites/1", "/home"), "/sites/1")

    def test_non_ascii_token_is_a_plain_404(self):
        with mock.patch.dict(os.environ, {"MAIL_POLL_TOKEN": "secret"}):
            self.assertEqual(self.client.get("/mail/poll/שלום").status_code, 404)

    def test_unknown_protocol_kind_is_refused(self):
        mid, _ = self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        c = self.login("admin@test")
        r = c.post(f"/meetings/{mid}/update", data={"meeting_date": "2026-11-02", "kind": "משהו"})
        self.assertEqual(r.status_code, 400)

    def test_reopening_clears_the_close_date(self):
        self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        t = self.task(TASK_A)
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='בוצע', closed_at='2026-11-05' WHERE id=?", (t["id"],))
            A.db().commit()
        self.publish([row("1", TASK_A, "10.11.26")], "2026-11-10")
        after = self.task(TASK_A)
        self.assertEqual(after["status"], "לבדיקה חוזרת")
        self.assertIsNone(after["closed_at"])

    def test_cookie_settings(self):
        self.assertEqual(A.app.config["SESSION_COOKIE_SAMESITE"], "Lax")
        self.assertTrue(A.app.config["SESSION_COOKIE_HTTPONLY"])
        self.assertTrue(A.app.config["MAX_CONTENT_LENGTH"])

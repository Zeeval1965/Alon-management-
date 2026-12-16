"""Smoke and acceptance tests for the Hilel HaZaken 14 app.
Run from the app folder:  python -m unittest discover -s tests -v
The protocol PDFs are read from SAMPLE_DIR (set env HILEL_SAMPLES) and skipped when missing."""
import io
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("APP_SECRET", "tests-only")  # keep tests from writing a key file
os.environ.setdefault("APP_DEV_EMAIL", "owner@example.test")
sys.path.insert(0, os.path.dirname(HERE))

import app as A  # noqa: E402
import protocol_parser as P  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

SAMPLE_DIR = os.environ.get("HILEL_SAMPLES", "/home/claude/in")


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        A.DB_PATH = os.path.join(self.tmp.name, "test.db")
        A.UPLOAD_DIR = os.path.join(self.tmp.name, "uploads")
        A.init_db()
        self.client = A.app.test_client()
        A.app.config["TESTING"] = True
        A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own test below
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('הלל הזקן 14')")
            people = [("admin@test", 1, None), ("sup@test", 0, "מפקח"),
                      ("owner@test", 0, "בעלי דירות"), ("cons@test", 0, "יועצים")]
            for email, admin, role in people:
                cur = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) "
                                "VALUES (?,?,?,?,?)", (email, email, "", generate_password_hash("pw"), admin))
                if role:
                    d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)",
                              (cur.lastrowid, role))
            d.commit()

    def tearDown(self):
        self.tmp.cleanup()

    def login(self, email):
        c = A.app.test_client()
        c.post("/login", data={"email": email, "password": "pw"})
        return c

    def db_one(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchone()

    def db_val(self, sql, args=()):
        row = self.db_one(sql, args)
        return list(row)[0] if row else None


class AccessTests(AppTestCase):
    def test_anonymous_is_sent_to_login(self):
        r = self.client.get("/sites/1/decisions")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/login", r.headers["Location"])

    def test_role_matrix(self):
        cases = [
            ("admin@test", "/sites/1/supervision", "GET", 200),
            ("sup@test", "/sites/1/supervision", "GET", 200),
            ("owner@test", "/sites/1/supervision", "GET", 403),
            ("owner@test", "/sites/1/decisions", "GET", 200),
            ("owner@test", "/sites/1/plans", "POST", 403),
            ("owner@test", "/sites/1/progress", "GET", 200),
            ("owner@test", "/sites/1/progress", "POST", 403),
            ("cons@test", "/sites/1/plans", "GET", 200),
            ("cons@test", "/sites/1/supervision", "GET", 403),
            ("owner@test", "/admin/queue", "GET", 403),
            ("sup@test", "/admin/queue", "GET", 403),
            ("admin@test", "/admin/queue", "GET", 200),
        ]
        for email, path, method, want in cases:
            c = self.login(email)
            r = c.get(path) if method == "GET" else c.post(path, data={})
            self.assertEqual(r.status_code, want, f"{email} {method} {path}")

    def test_outsider_has_no_site(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) "
                           "VALUES ('out@test','x','',?,0)", (generate_password_hash("pw"),))
            A.db().commit()
        self.assertEqual(self.login("out@test").get("/sites/1").status_code, 403)


class DevRoutingTests(AppTestCase):
    def test_every_message_goes_to_owner_email(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO contacts(email, first_name, last_name, role, pref_channel, mobile) "
                      "VALUES ('g@x.com','גיא','פז','מנהל','whatsapp','050-0000000')")
            cid = d.execute("SELECT id FROM contacts WHERE email='g@x.com'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role, notify_freq) "
                      "VALUES (1,?,'מנהל אתר','מיידי')", (cid,))
            d.commit()
            A.notify_task_event({"site_id": 1, "public_no": "1", "topic": "x", "text": "בדיקה"}, "בדיקה")
            row = d.execute("SELECT o.channel, o.body, c.email FROM outbox o JOIN contacts c ON c.id=o.contact_id").fetchone()
        self.assertEqual(row["email"], A.DEV_EMAIL)
        self.assertEqual(row["channel"], "email")
        self.assertIn("במקור אל:", row["body"])


@unittest.skipUnless(os.path.exists(os.path.join(SAMPLE_DIR, "f1.pdf")), "f1.pdf not available")
class ProtocolTests(AppTestCase):
    def publish(self, path, kind):
        rows = P.extract_rows(path)
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows, status) VALUES (1,?,?, 'draft')",
                           (kind, json.dumps(rows, ensure_ascii=False)))
            A.db().commit()
            mid = A.db().execute("SELECT MAX(id) FROM meetings").fetchone()[0]
            A.publish_meeting(mid)
        return rows

    def test_execution_protocol_f1(self):
        rows = self.publish(os.path.join(SAMPLE_DIR, "f1.pdf"), "ביצוע")
        self.assertEqual(len(rows), 42)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks"), 24)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM admin_queue"), 0)
        self.assertGreater(self.db_val("SELECT COUNT(*) FROM decisions WHERE source='פרוטוקול'"), 0)

    def test_removal_only_within_same_kind(self):
        self.publish(os.path.join(SAMPLE_DIR, "f1.pdf"), "ביצוע")
        before = self.db_val("SELECT COUNT(*) FROM tasks WHERE status='בוצע'")
        rows = P.extract_rows(os.path.join(SAMPLE_DIR, "f1.pdf"))
        partial = [r for r in rows if r["meeting_date"] == "20.10.26"][:3]
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows, status) VALUES (1,'ביצוע',?, 'draft')",
                           (json.dumps(partial, ensure_ascii=False),))
            A.db().commit()
            A.publish_meeting(A.db().execute("SELECT MAX(id) FROM meetings").fetchone()[0])
        self.assertGreater(self.db_val("SELECT COUNT(*) FROM tasks WHERE status='בוצע'"), before)

    def test_queue_new_task_action(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows, status) VALUES (1,'ביצוע','[]','draft')")
            item = {"number": "9", "topic": "חשמל", "task": "בדיקה לתור", "assignee": "", "update": "",
                    "target": "שוטף", "meeting_date": "01.11.26"}
            A.to_queue(1, 1, item, "בדיקה")
            A.db().commit()
            qid = A.db().execute("SELECT id FROM admin_queue").fetchone()[0]
        c = self.login("admin@test")
        r = c.post(f"/admin/queue/{qid}/resolve", data={"action": "new"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE text='בדיקה לתור'"), 1)


class ModuleTests(AppTestCase):
    def test_decisions_add_and_list(self):
        c = self.login("sup@test")
        c.post("/sites/1/decisions", data={"topic": "חשמל", "text": "אישור גופי תאורה", "decided_on": "20.10.26"})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM decisions WHERE topic='חשמל'"), 1)

    def test_plan_upload_and_download(self):
        c = self.login("cons@test")
        c.post("/sites/1/plans", data={"title": "חתך א-א", "version": "A",
                                       "file": (io.BytesIO(b"%PDF-1.4 test"), "section-aa.pdf")},
               content_type="multipart/form-data")
        r = c.get("/plans/1/file")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"%PDF"))

    def test_progress_grid_saves_cell(self):
        c = self.login("sup@test")
        c.post("/sites/1/progress", data={"action": "config", "levels": "קרקע\nקומה 1", "stages": ""})
        c.post("/sites/1/progress", data={"level": "קרקע", "stage": "שלד", "status": "בביצוע"})
        self.assertEqual(self.db_val("SELECT status FROM stage_status WHERE level='קרקע' AND stage='שלד'"), "בביצוע")
        page = self.login("owner@test").get("/sites/1/progress").get_data(as_text=True)
        self.assertIn("קומה 1", page)

    @unittest.skipUnless(os.path.exists(os.path.join(SAMPLE_DIR, "f4.pdf")), "f4.pdf not available")
    def test_supervision_report_f4(self):
        c = self.login("sup@test")
        with open(os.path.join(SAMPLE_DIR, "f4.pdf"), "rb") as fh:
            c.post("/sites/1/supervision", data={"file": (fh, "f4.pdf"), "report_date": "09.11.26"},
                   content_type="multipart/form-data")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM supervision_items"), 28)


class ProtocolHelpers(AppTestCase):
    """Helpers for publishing hand-made protocol rows."""
    TEXT = "להזמין לוח חשמל ראשי לבניין ולתאם התקנה עם חברת החשמל"

    def row(self, target, day, text=None, **extra):
        r = {"number": "1", "topic": "חשמל", "task": text or self.TEXT, "assignee": "", "update": "",
             "target": target, "meeting_date": day, "subject": ""}
        r["flags"] = P.flags_of(r)
        r.update(extra)
        return r

    def publish_rows(self, rows, kind="ביצוע"):
        with A.app.app_context():
            cur = A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows) VALUES (1,?,?)",
                                 (kind, json.dumps(rows, ensure_ascii=False)))
            A.db().commit()
            return cur.lastrowid, A.publish_meeting(cur.lastrowid)

    def status(self):
        return self.db_val("SELECT status FROM tasks WHERE text=?", (self.TEXT,))



class ReviewFixTests(ProtocolHelpers):
    """Fixes from the code review of December 2026."""

    # finding 1
    def test_task_removed_from_protocol_is_closed(self):
        self.publish_rows([self.row("לידיעה", "01.11.26")])
        _, res = self.publish_rows([self.row("שוטף", "08.11.26", text="משימה אחרת לגמרי על איטום הגג והמרפסות העליונות")])
        self.assertEqual(self.status(), "בוצע")
        self.assertEqual(res["needs_review"], 0)

    def test_decision_removed_from_protocol_is_closed(self):
        self.publish_rows([self.row("החלטה", "01.11.26")])
        self.publish_rows([self.row("שוטף", "08.11.26", text="משימה אחרת לגמרי על איטום הגג והמרפסות העליונות")])
        self.assertEqual(self.status(), "בוצע")

    def test_action_task_removed_from_protocol_stays_open(self):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        _, res = self.publish_rows([self.row("שוטף", "08.11.26", text="משימה אחרת לגמרי על איטום הגג והמרפסות העליונות")])
        self.assertEqual(self.status(), "פתוחה")
        self.assertEqual(res["needs_review"], 1)

    def test_task_whose_row_went_to_queue_stays_open(self):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        _, res = self.publish_rows([self.row("יעד שלא ברור", "08.11.26")])
        self.assertEqual(res["queued"], 1)
        self.assertEqual(self.status(), "פתוחה")

    def test_task_whose_row_was_skipped_stays_open(self):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        self.publish_rows([self.row("15.11.26", "08.11.26", skip=True)])
        self.assertEqual(self.status(), "פתוחה")

    # finding 2
    def test_done_target_is_recognized(self):
        self.assertEqual(P.flags_of({"target": "בוצע", "task": "x"}), [])
        self.assertEqual(P.flags_of({"target": "12.11.26 בוצע", "task": "x"}), [])
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        _, res = self.publish_rows([self.row("12.11.26 בוצע", "08.11.26")])
        self.assertEqual(res["queued"], 0)
        self.assertEqual(self.status(), "בוצע")

    # finding 3
    def test_secret_key_is_generated_and_kept(self):
        path = os.path.join(self.tmp.name, "key")
        old_env = os.environ.pop("APP_SECRET")
        os.environ["APP_SECRET_FILE"] = path
        try:
            first, second = A._secret_key(), A._secret_key()
        finally:
            os.environ["APP_SECRET"] = old_env
            del os.environ["APP_SECRET_FILE"]
        self.assertEqual(first, second)
        self.assertGreaterEqual(len(first), 32)
        self.assertNotEqual(first, "dev-only")

    # finding 5
    def test_post_without_csrf_token_is_rejected(self):
        A.app.config["WTF_CSRF_ENABLED"] = True
        try:
            c = A.app.test_client()
            self.assertEqual(c.post("/login", data={"email": "sup@test", "password": "pw"}).status_code, 400)
            page = c.get("/login").get_data(as_text=True)
            self.assertIn('name="csrf_token"', page)
        finally:
            A.app.config["WTF_CSRF_ENABLED"] = False

    # finding 6
    def test_meeting_cannot_be_published_twice(self):
        mid, _ = self.publish_rows([self.row("10.11.26", "01.11.26")])
        with A.app.app_context():
            self.assertTrue(A.publish_meeting(mid).get("already_published"))
        r = self.login("sup@test").post(f"/meetings/{mid}/review", data={"action": "publish"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_targets"), 1)

    # finding 7 and the open question
    def make_task_with_assignee(self, confirmed):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        tid = self.db_val("SELECT id FROM tasks")
        cid = self.db_val("SELECT id FROM contacts WHERE email='owner@test'")
        with A.app.app_context():
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,?)",
                           (tid, cid, confirmed))
            A.db().commit()
        return tid

    def test_status_must_be_from_the_list(self):
        tid = self.make_task_with_assignee(0)
        c = self.login("sup@test")
        self.assertEqual(c.post(f"/tasks/{tid}/status", data={"status": "משהו"}).status_code, 400)

    def test_handled_by_is_the_signed_in_user(self):
        tid = self.make_task_with_assignee(0)
        self.login("sup@test").post(f"/tasks/{tid}/status", data={"status": "בטיפול", "by": "מישהו אחר"})
        body = self.db_val("SELECT body FROM outbox ORDER BY id DESC LIMIT 1")
        self.assertIn("sup@test", body)
        self.assertNotIn("מישהו אחר", body)

    def test_confirmed_assignee_can_update_status(self):
        tid = self.make_task_with_assignee(1)
        c = self.login("owner@test")
        self.assertIn("עדכון</button>", c.get("/sites/1").get_data(as_text=True))
        self.assertEqual(c.post(f"/tasks/{tid}/status", data={"status": "בוצע"}).status_code, 302)
        self.assertEqual(self.status(), "בוצע")

    def test_unconfirmed_assignee_cannot_update_status(self):
        tid = self.make_task_with_assignee(0)
        c = self.login("owner@test")
        self.assertNotIn("עדכון</button>", c.get("/sites/1").get_data(as_text=True))
        self.assertEqual(c.post(f"/tasks/{tid}/status", data={"status": "בוצע"}).status_code, 403)

    # finding 8
    def test_flash_message_is_shown(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows) VALUES (1,'ביצוע','[]')")
            A.db().commit()
        page = self.login("sup@test").post("/meetings/1/review", data={"action": "save"}).get_data(as_text=True)
        self.assertIn("נשמר כטיוטה", page)

    # finding 10
    def test_user_without_site_gets_a_friendly_page(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) "
                           "VALUES ('out@test','x','',?,0)", (generate_password_hash("pw"),))
            A.db().commit()
        c = A.app.test_client()
        r = c.post("/login", data={"email": "out@test", "password": "pw"}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertIn("עדיין לא שויכת", r.get_data(as_text=True))

    # finding 11
    def test_forms_hidden_without_write_permission(self):
        owner = self.login("owner@test")
        self.assertNotIn("<h2>החלטה חדשה</h2>", owner.get("/sites/1/decisions").get_data(as_text=True))
        self.assertNotIn("<select", owner.get("/sites/1/progress").get_data(as_text=True))
        self.assertNotIn("ייבוא אנשי קשר", owner.get("/sites/1").get_data(as_text=True))
        self.assertIn("<h2>החלטה חדשה</h2>", self.login("sup@test").get("/sites/1/decisions").get_data(as_text=True))

    # finding 12
    def test_database_is_created_without_init(self):
        A.DB_PATH = os.path.join(self.tmp.name, "fresh.db")
        self.assertEqual(self.client.get("/login").status_code, 200)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM sites"), 0)

    # finding 13
    def test_upload_over_limit_is_refused(self):
        A.app.config["MAX_CONTENT_LENGTH"] = 1024
        try:
            r = self.login("cons@test").post(
                "/sites/1/plans", data={"title": "x", "file": (io.BytesIO(b"x" * 4096), "big.pdf")},
                content_type="multipart/form-data")
        finally:
            A.app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024
        self.assertEqual(r.status_code, 413)


class SecondReviewTests(ProtocolHelpers):
    """Fixes from the second review (feature-dev code-reviewer)."""
    SHORT = "בדיקת פיגומים בקומה"

    def short_status(self):
        return [r[0] for r in self.query("SELECT status FROM tasks WHERE text=?", (self.SHORT,))]

    def query(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchall()

    # 1
    def test_short_task_relisted_is_not_duplicated(self):
        self.publish_rows([self.row("10.11.26", "01.11.26", text=self.SHORT)])
        self.publish_rows([self.row("20.11.26", "08.11.26", text=self.SHORT)])
        self.assertEqual(self.short_status(), ["פתוחה"])

    def test_unmatched_queued_row_suspends_closing(self):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        _, res = self.publish_rows([self.row("לא ברור", "08.11.26", text="ניסוח אחר לגמרי של אותה עבודה בשטח")])
        self.assertTrue(res["closing_suspended"])
        self.assertEqual(self.status(), "פתוחה")

    def test_suspension_warning_is_shown(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows) VALUES (1,'ביצוע',?)",
                           (json.dumps([self.row("לא ברור", "08.11.26")], ensure_ascii=False),))
            A.db().commit()
        page = self.login("sup@test").post("/meetings/1/review", data={"action": "publish"},
                                           follow_redirects=True).get_data(as_text=True)
        self.assertIn("לא נסגרה אף משימה", page)

    # 2
    def test_fixing_a_flagged_row_clears_its_flag(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, staged_rows) VALUES (1,'ביצוע',?)",
                           (json.dumps([self.row("לא ברור", "08.11.26")], ensure_ascii=False),))
            A.db().commit()
        self.login("sup@test").post("/meetings/1/review", data={
            "number_0": "1", "topic_0": "חשמל", "task_0": self.TEXT, "assignee_0": "",
            "target_0": "15.11.26", "action": "publish"})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM admin_queue"), 0)
        self.assertEqual(self.status(), "פתוחה")

    # 3 and 4
    def add_member(self, email, role, freq):
        with A.app.app_context():
            d = A.db()
            cid = d.execute("SELECT id FROM contacts WHERE email=?", (email,)).fetchone()
            cid = cid[0] if cid else d.execute("INSERT INTO contacts(email, first_name) VALUES (?, 'x')",
                                               (email,)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role, notify_freq) VALUES (1,?,?,?)",
                      (cid, role, freq))
            d.commit()
            return cid

    def test_muted_assignee_gets_no_reminder(self):
        cid = self.add_member("muted@test", "קבלן", "כבוי")
        self.publish_rows([self.row("01.01.20", "01.11.26")])
        with A.app.app_context():
            tid = A.db().execute("SELECT id FROM tasks").fetchone()[0]
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,1)", (tid, cid))
            A.db().commit()
            old, A.DEV_MODE = A.DEV_MODE, False
            try:
                A.send_task_reminders(1)
            finally:
                A.DEV_MODE = old
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM outbox WHERE contact_id=?", (cid,)), 0)

    def test_contact_with_two_roles_is_notified_once(self):
        cid = self.add_member("two@test", "קבלן", "יומי")
        self.add_member("two@test", "יועצים", "מיידי")
        with A.app.app_context():
            got = [(c["id"], mode) for c, mode in A.recipients_for_event(1) if c["id"] == cid]
        self.assertEqual(got, [(cid, "מיידי")])

    # 5
    def test_queued_decision_row_is_not_stored(self):
        self.publish_rows([self.row("החלטה משהו", "08.11.26")])
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM decisions"), 0)
        self.publish_rows([self.row("החלטה", "09.11.26", text="להשתמש בגופי תאורה מדגם אחיד בכל הלובי")])
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM decisions"), 1)

    # 6
    def test_done_task_listed_again_is_reopened(self):
        self.publish_rows([self.row("10.11.26", "01.11.26")])
        self.publish_rows([self.row("בוצע", "08.11.26")])
        self.assertEqual(self.status(), "בוצע")
        _, res = self.publish_rows([self.row("30.11.26", "15.11.26")])
        self.assertEqual(res["reopened"], 1)
        self.assertEqual(self.status(), "פתוחה")

    # 8
    def test_logout_needs_post(self):
        c = self.login("sup@test")
        self.assertEqual(c.get("/logout").status_code, 405)
        self.assertEqual(c.post("/logout").status_code, 302)
        self.assertEqual(c.get("/sites/1").status_code, 302)


if __name__ == "__main__":
    unittest.main()

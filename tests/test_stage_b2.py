"""Business rules chosen after the stage B review: a cancelled task that reappears comes back for review,
phone numbers only for the supervisor and administrator, real daily and weekly digests, and only an
administrator edits an administrator."""
import datetime as dt
from unittest import mock

from test_app import AppTestCase
from test_stage_b import StageBCase, row, TASK_A
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class CancelledTaskTests(StageBCase):
    def test_a_cancelled_task_that_reappears_comes_back_for_review(self):
        self.publish([row("1", TASK_A, "02.11.26")], "2026-11-02")
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='בוטלה' WHERE text=?", (TASK_A,))
            A.db().commit()
        self.publish([row("1", TASK_A, "10.11.26")], "2026-11-10")
        self.assertEqual(self.task(TASK_A)["status"], "לבדיקה חוזרת")


class PhoneVisibilityTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("UPDATE contacts SET mobile='050-1234567' WHERE email='owner@test'")
            cur = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash) VALUES "
                            "('builder@test', 'builder@test', '', ?)", (A.generate_password_hash("pw"),))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cur.lastrowid,))
            d.commit()
        self.owner_id = self.db_val("SELECT id FROM contacts WHERE email='owner@test'")

    def _sees_phone(self, email):
        c = self.login(email)
        listing = c.get("/sites/1/contacts").get_data(as_text=True)
        card = c.get(f"/sites/1/contacts/{self.owner_id}").get_data(as_text=True)
        return "050-1234567" in listing, "050-1234567" in card

    def test_supervisor_and_admin_see_phones(self):
        self.assertEqual(self._sees_phone("sup@test"), (True, True))
        self.assertEqual(self._sees_phone("admin@test"), (True, True))

    def test_contractor_does_not_see_phones(self):
        self.assertEqual(self._sees_phone("builder@test"), (False, False))


class DigestTests(AppTestCase):
    def _queue(self, mode, created, body="עדכון"):
        with A.app.app_context():
            cid = A.db().execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            A.db().execute("UPDATE sites SET digest_time='08:00', weekly_day='ראשון' WHERE id=1")
            cur = A.db().execute(
                "INSERT INTO outbox(site_id, contact_id, channel, body, mode, created, status) "
                "VALUES (1, ?, 'email', ?, ?, ?, 'queued')", (cid, body, mode, created))
            A.db().commit()
            return cur.lastrowid

    def _run(self, now):
        sent = []
        with mock.patch("mail_sender.deliver", side_effect=lambda to, subj, body: sent.append((subj, body)) or ("sent", "x")):
            with A.app.app_context():
                counts = A.deliver_outbox(now=now)
        return counts, sent

    def test_immediate_goes_at_once(self):
        self._queue("מיידי", "2026-12-03T10:00")
        counts, sent = self._run(dt.datetime(2026, 12, 3, 10, 1))
        self.assertEqual(counts["sent"], 1)

    def test_daily_waits_for_digest_time_then_goes_as_one_mail(self):
        self._queue("יומי", "2026-12-03T10:00", "ראשון")
        self._queue("יומי", "2026-12-03T15:00", "שני")
        counts, sent = self._run(dt.datetime(2026, 12, 3, 20, 0))
        self.assertEqual((counts["sent"], counts["waiting"]), (0, 2))
        counts, sent = self._run(dt.datetime(2026, 12, 4, 8, 5))
        self.assertEqual(counts["sent"], 2)
        self.assertEqual(len(sent), 1)
        self.assertIn("סיכום יומי", sent[0][0])
        self.assertIn("ראשון", sent[0][1])
        self.assertIn("שני", sent[0][1])

    def test_weekly_waits_for_the_weekly_day(self):
        self._queue("שבועי", "2026-12-03T10:00")  # Thursday; the weekly day is Sunday 06.12
        counts, _ = self._run(dt.datetime(2026, 12, 5, 9, 0))
        self.assertEqual(counts["waiting"], 1)
        counts, sent = self._run(dt.datetime(2026, 12, 6, 8, 0))
        self.assertEqual(counts["sent"], 1)
        self.assertIn("סיכום שבועי", sent[0][0])

    def test_due_time_helper(self):
        created = dt.datetime(2026, 12, 3, 7, 0)
        self.assertEqual(A.digest_due_at(created, "יומי", "08:00", "ראשון"), dt.datetime(2026, 12, 3, 8, 0))
        self.assertEqual(A.digest_due_at(created, "שבועי", "08:00", "ראשון"), dt.datetime(2026, 12, 6, 8, 0))


class AdminContactTests(AppTestCase):
    def test_supervisor_cannot_edit_an_administrator(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) "
                           "SELECT 1, id, 'יועצים' FROM contacts WHERE email='admin@test'")
            A.db().commit()
        admin_id = self.db_val("SELECT id FROM contacts WHERE email='admin@test'")
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/contacts/{admin_id}/edit").status_code, 403)
        r = c.post(f"/contacts/{admin_id}/edit", data={"email": "taken@evil.test"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.db_val("SELECT email FROM contacts WHERE id=?", (admin_id,)), "admin@test")

    def test_supervisor_still_edits_a_site_contact(self):
        owner_id = self.db_val("SELECT id FROM contacts WHERE email='owner@test'")
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/contacts/{owner_id}/edit").status_code, 200)

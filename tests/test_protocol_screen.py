"""The one protocol screen: every row decided (new / continues / sub-task, who is responsible), the tasks that
dropped out decided, and one approval; the mark for those who approve and the notice for everyone else."""
import json

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def row(task, day="08.12.26", assignee="קבלן", target="15.12.26", topic="שלד"):
    return {"number": "1", "topic": topic, "task": task, "assignee": assignee, "target": target, "meeting_date": day}


class ProtocolScreenTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            # a second site, to check that nothing here belongs to one site
            d.execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('kab@test', 'משה', 'כהן')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
            d.commit()
        self.kablan = cid

    def _meeting(self, rows, day, published=False, site=1):
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (?, 'ביצוע', 'x.pdf', ?, ?)",
                            (site, json.dumps(rows, ensure_ascii=False), day)).lastrowid
            d.commit()
            if published:
                A.publish_meeting(mid)
        return mid

    def _form(self, mid, **extra):
        rows = json.loads(self.db_val("SELECT staged_rows FROM meetings WHERE id=?", (mid,)))
        data = {}
        for i, r in enumerate(rows):
            for f in ("number", "topic", "task", "assignee", "target"):
                data[f"{f}_{i}"] = r[f]
        data.update(extra)
        return data

    def test_screen_shows_the_four_steps_and_one_approval(self):
        mid = self._meeting([row("יציקת תקרה קומה א")], "2026-12-08")
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        for text in ("ברורים, יאושרו כמו שהם", "צריכים את ההכרעה שלך", "אשר פרוטוקול ומשימות", "כל הסעיפים"):
            self.assertIn(text, html)
        self.assertIn('name="contact_0"', html)

    def test_row_chosen_as_new_task_does_not_continue_the_old_one(self):
        self._meeting([row("יציקת תקרה קומה א", day="01.12.26")], "2026-12-01", published=True)
        mid = self._meeting([row("יציקת תקרה קומה א")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(mid, link_0="new", action="publish"))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE text='יציקת תקרה קומה א'"), 2)

    def test_row_chosen_as_continuation_of_a_task(self):
        self._meeting([row("איטום גג מעל דירה 3", day="01.12.26")], "2026-12-01", published=True)
        old = self.db_val("SELECT id FROM tasks WHERE text='איטום גג מעל דירה 3'")
        mid = self._meeting([row("השלמת איטום במרפסת הגג")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(mid, link_0=f"task:{old}", action="publish"))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks"), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (old,)), 2)

    def test_row_chosen_as_sub_task(self):
        self._meeting([row("איטום גג מעל דירה 3", day="01.12.26")], "2026-12-01", published=True)
        old = self.db_val("SELECT id FROM tasks WHERE text='איטום גג מעל דירה 3'")
        mid = self._meeting([row("תיקון מרזב צפוני")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(mid, link_0=f"sub:{old}", action="publish"))
        self.assertEqual(self.db_val("SELECT parent_task_id FROM tasks WHERE text='תיקון מרזב צפוני'"), old)

    def test_a_task_of_another_site_is_never_linked(self):
        self._meeting([row("משימה באתר השני", day="01.12.26")], "2026-12-01", published=True, site=2)
        other = self.db_val("SELECT id FROM tasks WHERE site_id=2")
        mid = self._meeting([row("משימה חדשה כאן")], "2026-12-08")
        self.login("admin@test").post(f"/meetings/{mid}/review", data=self._form(mid, link_0=f"task:{other}", action="publish"))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE site_id=1"), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (other,)), 1)

    def test_responsible_chosen_on_the_screen_is_confirmed(self):
        mid = self._meeting([row("הזמנת חלונות", assignee="משה כ")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review",
                                    data=self._form(mid, contact_0=str(self.kablan), action="publish"))
        tid = self.db_val("SELECT id FROM tasks WHERE text='הזמנת חלונות'")
        self.assertEqual(self.db_val("SELECT confirmed FROM task_assignments WHERE task_id=? AND contact_id=?",
                                     (tid, self.kablan)), 1)

    def test_responsible_from_outside_the_site_is_ignored(self):
        outsider = self.db_val("SELECT id FROM contacts WHERE email='admin@test'")  # no membership on site 1
        mid = self._meeting([row("הזמנת דלתות")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review",
                                    data=self._form(mid, contact_0=str(outsider), action="publish"))
        tid = self.db_val("SELECT id FROM tasks WHERE text='הזמנת דלתות'")
        self.assertIsNone(self.db_val("SELECT 1 FROM task_assignments WHERE task_id=? AND contact_id=?", (tid, outsider)))

    def test_responsible_is_suggested_from_the_written_name(self):
        mid = self._meeting([row("הזמנת חלונות", assignee="משה כהן")], "2026-12-08")
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn(f'value="{self.kablan}" selected', html)

    def test_gone_tasks_are_decided_on_the_screen_and_leave_nothing_waiting(self):
        self._meeting([row("הזמנת מעליות", day="01.12.26"), row("חיבור חשמל זמני", day="01.12.26"),
                       row("ריצוף לובי הכניסה בבניין הצפוני", day="01.12.26")], "2026-12-01", published=True)
        done = self.db_val("SELECT id FROM tasks WHERE text='הזמנת מעליות'")
        keep = self.db_val("SELECT id FROM tasks WHERE text='חיבור חשמל זמני'")
        mid = self._meeting([row("ריצוף לובי הכניסה בבניין הצפוני")], "2026-12-08")
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn(f'name="gone_{done}"', html)
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(
            mid, gone_shown="1", **{f"gone_{done}": "done", f"gone_{keep}": "keep"}, action="publish"))
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (done,)), "בוצע")
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (keep,)), "פתוחה")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)

    def test_follow_up_task_is_suggested_to_stay_open(self):
        self._meeting([row("מעקב אחרי היתר", day="01.12.26")], "2026-12-01", published=True)
        tid = self.db_val("SELECT id FROM tasks")
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='מעקב' WHERE id=?", (tid,))
            A.db().commit()
        mid = self._meeting([row("משימה אחרת לגמרי")], "2026-12-08")
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn(f'<label class="sug"><input type="radio" name="gone_{tid}" value="keep"', html)

    def test_saved_decisions_come_back_and_apply_on_approval(self):
        self._meeting([row("משימה ישנה", day="01.12.26")], "2026-12-01", published=True)
        tid = self.db_val("SELECT id FROM tasks")
        mid = self._meeting([row("משימה אחרת לגמרי")], "2026-12-08")
        c = self.login("sup@test")
        c.post(f"/meetings/{mid}/review", data=self._form(mid, gone_shown="1", **{f"gone_{tid}": "info"}, action="save"))
        self.assertIn(f'name="gone_{tid}" value="info" checked', c.get(f"/meetings/{mid}/review").get_data(as_text=True))
        c.post(f"/meetings/{mid}/review", data=self._form(mid, action="publish"))
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (tid,)), "לידיעה")

    def test_approval_records_who_approved(self):
        mid = self._meeting([row("משימה")], "2026-12-08")
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(mid, action="publish"))
        self.assertEqual(self.db_val("SELECT approved_by FROM meetings WHERE id=?", (mid,)), "sup@test")
        self.assertIn("אושר על ידי", self.db_val("SELECT summary FROM intake_log WHERE meeting_id=? AND event='פרסום פרוטוקול'", (mid,)))

    def test_preview_follows_the_choice(self):
        self._meeting([row("יציקת תקרה קומה א", day="01.12.26")], "2026-12-01", published=True)
        mid = self._meeting([row("יציקת תקרה קומה א")], "2026-12-08")
        c = self.login("sup@test")
        c.post(f"/meetings/{mid}/review", data=self._form(mid, link_0="new", action="save"))
        with A.app.app_context():
            m = A.db().execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
            self.assertEqual(A.row_preview(m)[0][0]["tag"], "new")

    def test_owner_cannot_approve(self):
        mid = self._meeting([row("משימה")], "2026-12-08")
        self.assertEqual(self.login("owner@test").post(f"/meetings/{mid}/review",
                                                       data=self._form(mid, action="publish")).status_code, 403)


class ProtocolMarkTests(AppTestCase):
    def _draft(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) "
                           "VALUES (1, 'ביצוע', 'x.pdf', '[]', '2026-12-08')")
            A.db().commit()

    def test_supervisor_sees_the_waiting_mark(self):
        self._draft()
        html = self.login("sup@test").get("/sites/1").get_data(as_text=True)
        self.assertIn("פרוטוקול חדש ממתין לאישור", html)
        self.assertIn("/sites/1/protocol-desk", html)

    def test_general_user_sees_nothing_before_approval(self):
        self._draft()
        html = self.login("owner@test").get("/sites/1").get_data(as_text=True)
        self.assertNotIn("ממתין לאישור", html)
        self.assertNotIn("פורסם באתר", html)

    def test_general_user_sees_an_information_notice_after_approval(self):
        self._draft()
        with A.app.app_context():
            A.publish_meeting(A.db().execute("SELECT id FROM meetings").fetchone()[0])
        html = self.login("owner@test").get("/sites/1").get_data(as_text=True)
        self.assertIn("לידיעה: פרוטוקול 08.12.26 פורסם באתר הלל הזקן 14", html)
        self.assertNotIn("/protocol-desk", html)

    def test_a_role_given_protocol_permission_approves_on_any_site(self):
        with A.app.app_context():
            d = A.db()
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash) VALUES ('mgr@test','mgr','',?)",
                            (A.generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'מנהל אתר')", (cid,))
            d.execute("INSERT INTO app_settings(key, value) VALUES ('perm:1', ?)",
                      (json.dumps({"מנהל אתר": {"read": ["tasks", "protocols"], "write": ["protocols"]}}),))
            d.commit()
        self._draft()
        c = self.login("mgr@test")
        self.assertIn("פרוטוקול חדש ממתין לאישור", c.get("/sites/1").get_data(as_text=True))
        self.assertEqual(c.get("/sites/1/protocol-desk").status_code, 200)

    def test_desk_opens_each_draft_on_the_one_screen(self):
        self._draft()
        html = self.login("sup@test").get("/sites/1/protocol-desk").get_data(as_text=True)
        with A.app.app_context():
            mid = A.db().execute("SELECT id FROM meetings").fetchone()[0]
        self.assertIn(f'href="/meetings/{mid}/review"', html)
        self.assertNotIn("<iframe", html)


class OnePlaceTests(AppTestCase):
    def test_nothing_left_after_approval_with_everything_decided(self):
        with A.app.app_context():
            d = A.db()
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('k@test', 'דני', 'לוי')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                            (json.dumps([row("הזמנת חלונות לכל הדירות בבניין", assignee="דני לוי")], ensure_ascii=False),)).lastrowid
            d.commit()
        c = self.login("sup@test")
        html = c.get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertNotIn('name="nobody_0"', html)
        c.post(f"/meetings/{mid}/review", data={"number_0": "1", "topic_0": "שלד", "task_0": "הזמנת חלונות לכל הדירות בבניין",
                                                 "assignee_0": "דני לוי", "target_0": "15.12.26", "contact_0": str(cid), "action": "publish"})
        with A.app.app_context():
            self.assertEqual(A.inbox_count(1), 0)

    def test_screen_warns_what_will_be_left(self):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                                 (json.dumps([row("משימה בלי אחראי ידוע באתר", assignee="מישהו")], ensure_ascii=False),)).lastrowid
            A.db().commit()
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("בלי אחראי", html)
        self.assertIn('name="nobody_0"', html)


class StepByStepTests(AppTestCase):
    def _two(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'a.pdf', ?, '2026-12-01')",
                      (json.dumps([row("הגשת תוכניות אלומיניום מעודכנות לאישור היועץ", day="01.12.26", target="15.11.26")], ensure_ascii=False),))
            A.publish_meeting(d.execute("SELECT MAX(id) FROM meetings").fetchone()[0])
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'b.pdf', ?, '2026-12-08')",
                            (json.dumps([row("הגשת תוכניות אלומיניום מעודכנות לאישור היועץ והקבלן", target="20.12.26")], ensure_ascii=False),)).lastrowid
            d.commit()
        return mid, self.db_val("SELECT id FROM tasks")

    def test_changed_row_shows_both_wordings_with_the_difference_marked(self):
        mid, tid = self._two()
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("<ins>והקבלן</ins>", html)
        self.assertIn("בפרוטוקול הזה", html)
        self.assertIn("המשימה הקיימת", html)
        self.assertIn("הופיעה ב-1 פרוטוקולים", html)
        self.assertIn("disabled", html)  # approval waits for the decision

    def test_keep_old_leaves_the_task_as_it_was(self):
        mid, tid = self._two()
        self.login("sup@test").post(f"/meetings/{mid}/review", data={
            "number_0": "1", "topic_0": "שלד", "task_0": "הגשת תוכניות אלומיניום מעודכנות לאישור היועץ והקבלן",
            "assignee_0": "קבלן", "target_0": "20.12.26", "decide_0": f"keepold:{tid}", "nobody_0": "1", "action": "publish"})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks"), 1)
        self.assertEqual(self.db_val("SELECT target_text FROM tasks"), "15.11.26")

    def test_not_a_task_is_not_published(self):
        mid, tid = self._two()
        self.login("sup@test").post(f"/meetings/{mid}/review", data={
            "number_0": "1", "topic_0": "שלד", "task_0": "x", "assignee_0": "", "target_0": "", "decide_0": "notask", "action": "publish"})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_occurrences"), 1)

    def test_saved_decision_opens_checked(self):
        mid, tid = self._two()
        c = self.login("sup@test")
        c.post(f"/meetings/{mid}/review", data={"number_0": "1", "topic_0": "שלד",
                                                "task_0": "הגשת תוכניות אלומיניום מעודכנות לאישור היועץ והקבלן",
                                                "assignee_0": "קבלן", "target_0": "20.12.26", "decide_0": "new",
                                                "card_0": "changed", "cardtask_0": str(tid), "action": "save"})
        self.assertIn('value="new" checked', c.get(f"/meetings/{mid}/review").get_data(as_text=True))

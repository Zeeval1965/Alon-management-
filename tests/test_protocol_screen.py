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

    def test_choice_is_saved_in_the_background(self):
        # 2026-12-21: choices made on a phone were lost; each one is now saved as it is made
        self._meeting([row("הזמנת מעליות", day="01.12.26"), row("חיבור חשמל זמני", day="01.12.26"),
                       row("ריצוף לובי הכניסה בבניין הצפוני", day="01.12.26")], "2026-12-01", published=True)
        gone = self.db_val("SELECT id FROM tasks WHERE text='הזמנת מעליות'")
        mid = self._meeting([row("ריצוף לובי הכניסה בבניין הצפוני")], "2026-12-08")
        c = self.login("sup@test")
        html = c.get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("data-allsug", html)  # accept the suggestion on every dropped task at once
        r = c.post(f"/meetings/{mid}/review", data=self._form(mid, gone_shown="1", autosave="1",
                                                              **{f"gone_{gone}": "keep"}, action="save"))
        self.assertEqual(r.status_code, 204)
        self.assertIn(f'name="gone_{gone}" value="keep" checked', c.get(f"/meetings/{mid}/review").get_data(as_text=True))
    def test_gone_task_can_be_deleted(self):
        # "מחיקה" (2026-12-21): the task leaves every list as בוטלה, with its history kept
        self._meeting([row("הזמנת מעליות", day="01.12.26"), row("ריצוף לובי הכניסה בבניין הצפוני", day="01.12.26")],
                      "2026-12-01", published=True)
        gone = self.db_val("SELECT id FROM tasks WHERE text='הזמנת מעליות'")
        mid = self._meeting([row("ריצוף לובי הכניסה בבניין הצפוני")], "2026-12-08")
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn(f'name="gone_{gone}" value="delete"', html)
        self.login("sup@test").post(f"/meetings/{mid}/review", data=self._form(
            mid, gone_shown="1", **{f"gone_{gone}": "delete"}, action="publish"))
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (gone,)), "בוטלה")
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
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("פרוטוקול חדש ממתין לאישור", html)
        self.assertIn("/sites/1/protocol-desk", html)

    def test_general_user_sees_nothing_before_approval(self):
        self._draft()
        html = self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("ממתין לאישור", html)
        self.assertNotIn("פורסם באתר", html)

    def test_general_user_sees_an_information_notice_after_approval(self):
        self._draft()
        with A.app.app_context():
            A.publish_meeting(A.db().execute("SELECT id FROM meetings").fetchone()[0])
        html = self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("לידיעה: פרוטוקול 08.12.26 פורסם באתר הלל הזקן 14", html)
        self.assertNotIn("/protocol-desk", html)

    def test_a_site_rule_cannot_give_protocol_approval_to_another_role_for_now(self):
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
        self.assertNotIn("פרוטוקול חדש ממתין לאישור", c.get("/sites/1?full=1").get_data(as_text=True))
        self.assertEqual(c.get("/sites/1/protocol-desk").status_code, 403)
        self.assertIn("פרוטוקול חדש ממתין לאישור", self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True))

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
        self.assertIn("הופיעה בפרוטוקול אחד", html)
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


class PeoplePickTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for first, last in (("אריק", "לוי"), ("מאיר", "קלימי"), ("מאיר", "כהן")):
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?,?,?)",
                                (f"{first}{last}@t", first, last)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
            d.commit()

    def _names(self, text):
        with A.app.app_context():
            found, left = A.written_people(text, A.site_people(1))
            return [f"{p['first_name']} {p['last_name']}" for p in found], left

    def test_written_names_split_into_known_people_and_the_rest(self):
        self.assertEqual(self._names("מאיר קלימי אריק סאלח"), (["מאיר קלימי", "אריק לוי"], "סאלח"))

    def test_first_name_shared_by_two_needs_the_initial(self):
        self.assertEqual(self._names("מאיר ק..."), (["מאיר קלימי"], ""))
        self.assertEqual(self._names("מאיר"), ([], "מאיר"))

    def test_card_offers_to_add_the_unknown_name(self):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                                 (json.dumps([row("בדיקת איטום מרפסות בכל הקומות", assignee="סאלח אריק")], ensure_ascii=False),)).lastrowid
            A.db().commit()
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn('data-new="סאלח"', html)
        self.assertIn("אריק לוי", html)

    def test_quick_add_creates_a_site_contact_once(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/contacts/quick", data={"first_name": "סאלח", "last_name": "", "org": "קבלן ראשי בע\"מ", "role": "קבלן"})
        self.assertTrue(r.get_json()["ok"])
        again = c.post("/sites/1/contacts/quick", data={"first_name": "סאלח", "last_name": "", "role": "קבלן"}).get_json()
        self.assertEqual(again["id"], r.get_json()["id"])
        self.assertEqual(self.db_val("SELECT site_role FROM memberships WHERE contact_id=? AND site_id=1", (again["id"],)), "קבלן")

    def test_quick_add_is_refused_to_others(self):
        self.assertEqual(self.login("owner@test").post("/sites/1/contacts/quick", data={"first_name": "x"}).status_code, 403)


class MissingPeopleTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('a@t', 'אריק', 'לוי')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
            for i, who in enumerate(("סאלח אריק", "מאיר קלימי", "סאלח", "קבלן")):
                d.execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) VALUES (1, ?, ?, ?, ?)",
                          (f"2026-12-01#{i}", f"משימה {i}", who, "פתוחה" if i < 3 else "בוצע"))
            d.commit()

    def test_lists_names_missing_from_contacts(self):
        with A.app.app_context():
            items = {(f["first"], f["last"]): f for f in A.missing_people(1)}
        self.assertEqual(items[("סאלח", "")]["open"], 2)
        self.assertIn(("מאיר", "קלימי"), items)  # first and last name written together are one person
        self.assertNotIn(("אריק", ""), items)  # already a contact
        self.assertFalse(items[("קבלן", "")]["likely"])

    def test_adding_links_their_tasks_and_card_filters(self):
        c = self.login("sup@test")
        html = c.get("/sites/1/missing-people").get_data(as_text=True)
        self.assertIn('value="סאלח"', html)
        with A.app.app_context():
            items = A.missing_people(1)
        k = next(i for i, f in enumerate(items) if f["first"] == "סאלח")
        c.post("/sites/1/missing-people", data={"pick": str(k), f"first_{k}": "סאלח", f"last_{k}": "", f"org_{k}": "", f"role_{k}": "קבלן"})
        cid = self.db_val("SELECT id FROM contacts WHERE first_name='סאלח'")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_assignments WHERE contact_id=?", (cid,)), 2)
        card = c.get(f"/sites/1/contacts/{cid}?f=all").get_data(as_text=True)
        self.assertIn("כל הסטטוסים", card)
        self.assertIn("משימה 0", card)

    def test_contacts_page_says_who_is_missing(self):
        self.assertIn("חסרים ברשימה", self.login("sup@test").get("/sites/1/contacts").get_data(as_text=True))

    def test_protocol_screen_offers_to_add_new_people(self):
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                                 (json.dumps([row("בדיקת איטום מרפסות בכל הקומות", assignee="גיל")], ensure_ascii=False),)).lastrowid
            A.db().commit()
        html = self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True)
        self.assertIn("לא נמצאים באנשי הקשר", html)
        self.assertIn('name="first_0" value="גיל"', html)

class RolePickTests(MissingPeopleTests):
    """Adding people: no role is chosen in advance, a role can be set once for all, and a new one opened."""
    def test_no_role_is_chosen_in_advance(self):
        html = self.login("sup@test").get("/sites/1/missing-people").get_data(as_text=True)
        self.assertIn('<option value="">בחרו תחום</option>', html)
        self.assertIn("+ תחום חדש", html)
        self.assertIn('name="role_all"', html)

    def test_new_role_for_all_marked(self):
        c = self.login("sup@test")
        c.post("/sites/1/missing-people", data={"pick": ["0", "1"], "first_0": "סאלח", "first_1": "מאיר", "last_1": "קלימי",
                                               "role_all": "__new__", "role_all_new": "קבלן ביצוע", "org_all": "א.ב. בנייה",
                                               "role_0": "", "role_1": ""})
        with A.app.app_context():
            rows = A.db().execute("SELECT c.first_name, c.org, m.site_role FROM contacts c JOIN memberships m ON m.contact_id=c.id "
                           "WHERE m.site_id=1 AND c.first_name IN ('סאלח','מאיר')").fetchall()
        self.assertEqual(sorted(tuple(r) for r in rows), [("מאיר", "א.ב. בנייה", "קבלן ביצוע"), ("סאלח", "א.ב. בנייה", "קבלן ביצוע")])

    def test_a_row_can_differ_from_all(self):
        c = self.login("sup@test")
        c.post("/sites/1/missing-people", data={"pick": ["0", "1"], "first_0": "סאלח", "first_1": "מאיר",
                                               "role_all": "קבלן", "role_1": "יועצים"})
        self.assertEqual(self.db_val("SELECT m.site_role FROM contacts c JOIN memberships m ON m.contact_id=c.id WHERE c.first_name='מאיר'"), "יועצים")
        self.assertEqual(self.db_val("SELECT m.site_role FROM contacts c JOIN memberships m ON m.contact_id=c.id WHERE c.first_name='סאלח'"), "קבלן")

    def test_nothing_added_without_a_role(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/missing-people", data={"pick": ["0"], "first_0": "סאלח", "role_0": "", "role_all": ""})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(self.db_val("SELECT id FROM contacts WHERE first_name='סאלח'"))

    def test_quick_add_opens_a_new_role_and_needs_one(self):
        c = self.login("sup@test")
        bad = c.post("/sites/1/contacts/quick", data={"first_name": "ספיר", "role": ""})
        self.assertEqual(bad.status_code, 400)
        ok = c.post("/sites/1/contacts/quick", data={"first_name": "ספיר", "role": "__new__", "role_new": "חשמלאי"}).get_json()
        self.assertEqual(self.db_val("SELECT site_role FROM memberships WHERE contact_id=? AND site_id=1", (ok["id"],)), "חשמלאי")


class NameMemoryTests(AppTestCase):
    """A person picked by hand for a name the protocol wrote differently: the name is kept for the next protocol."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('s@t', 'סאלח', 'מוחמד')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (self.cid,))
            d.commit()

    def _publish(self, assignee, contact=None, text="בדיקת איטום מרפסות בכל הקומות"):
        r = row(text, assignee=assignee)
        if contact:
            r["contact_id"] = contact
        with A.app.app_context():
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) VALUES (1, 'ביצוע', 'x.pdf', ?, '2026-12-08')",
                                 (json.dumps([r], ensure_ascii=False),)).lastrowid
            A.db().commit()
            A.publish_meeting(mid)
        return mid

    def test_hand_pick_is_remembered_and_used_next_time(self):
        self._publish("אבו חסן", contact=self.cid)
        self.assertEqual(self.db_val("SELECT contact_id FROM contact_aliases WHERE site_id=1 AND alias='אבו חסן'"), self.cid)
        self._publish("אבו חסן", text="הזמנת חלונות אלומיניום לכל הדירות")
        tid = self.db_val("SELECT id FROM tasks WHERE text LIKE 'הזמנת חלונות%'")
        self.assertEqual(self.db_val("SELECT confirmed FROM task_assignments WHERE task_id=? AND contact_id=?", (tid, self.cid)), 1)

    def test_whole_name_kept_when_nothing_else_named(self):
        self._publish("הקבלן הראשי ס.", contact=self.cid)
        self.assertEqual(self.db_val("SELECT alias FROM contact_aliases WHERE site_id=1"), "הקבלן הראשי ס")

    def test_nothing_kept_when_text_already_names_the_person_or_is_long(self):
        self._publish("סאלח מוחמד", contact=self.cid)
        self._publish("מי שיתאם עם המפקח והאדריכל לגבי", contact=self.cid, text="תיאום ביקור באתר עם כל היועצים")
        self.assertIsNone(self.db_val("SELECT alias FROM contact_aliases"))

    def test_remembered_name_is_not_listed_as_missing(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO contact_aliases(site_id, alias, contact_id) VALUES (1, 'אבו', ?)", (self.cid,))
            A.db().commit()
            names = [f["first"] for f in A.missing_people(1, texts=[{"assignee_text": "אבו", "status": "פתוחה", "text": "x"}])]
        self.assertNotIn("אבו", names)

    def test_names_are_kept_per_site(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO contact_aliases(site_id, alias, contact_id) VALUES (1, 'אבו', ?)", (self.cid,))
            A.db().commit()
            self.assertEqual(A.alias_contacts(1, "אבו"), [self.cid])
            self.assertEqual(A.alias_contacts(2, "אבו"), [])

class AddedOnceTests(AppTestCase):
    """People added from a protocol are not offered again: by the name they were added as, or as written."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for email, last in (("m@t", "כהן"), ("m2@t", "לוי")):  # two people named מאיר: the name alone is not enough
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?, 'מאיר', ?)", (email, last)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'יועצים')", (cid,))
            for i, who in enumerate(("מאיר", "מתן, סאלח", "מאיר קלימי")):
                d.execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) VALUES (1, ?, ?, ?, 'פתוחה')",
                          (f"2026-12-01#{i}", f"משימה {i}", who))
            d.commit()

    def _missing(self):
        with A.app.app_context():
            return {(f["first"], f["last"]) for f in A.missing_people(1)}

    def test_two_names_with_a_comma_are_two_people(self):
        self.assertTrue({("מתן", ""), ("סאלח", "")} <= self._missing())

    def test_added_by_first_name_only_is_not_listed_again(self):
        self.assertIn(("מאיר", ""), self._missing())
        self.login("sup@test").post("/sites/1/missing-people", data={"pick": ["0"], "first_0": "מאיר", "written_0": "מאיר", "role_all": "קבלן"})
        self.assertNotIn(("מאיר", ""), self._missing())
        tid = self.db_val("SELECT id FROM tasks WHERE assignee_text='מאיר'")
        self.assertIsNotNone(self.db_val("SELECT 1 FROM task_assignments a JOIN contacts c ON c.id=a.contact_id "
                                         "WHERE a.task_id=? AND c.last_name IS NOT NULL AND c.last_name=''", (tid,)) or
                             self.db_val("SELECT 1 FROM task_assignments WHERE task_id=?", (tid,)))

    def test_corrected_name_is_remembered_as_written(self):
        self.login("sup@test").post("/sites/1/missing-people", data={"pick": ["0"], "first_0": "מאיר", "last_0": "קלימיאן",
                                                                     "written_0": "מאיר קלימי", "role_all": "קבלן"})
        self.assertNotIn(("מאיר", "קלימי"), self._missing())



class SamePersonTests(AppTestCase):
    """'גיל' written in a protocol is 'אורנן גיל' from the contacts: tied from the missing-people list, not added again."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('o@t', 'אורנן', 'גיל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'יועצים')", (self.cid,))
            for i, who in enumerate(("גיל", "גיל", "דנה")):
                d.execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) VALUES (1, ?, ?, ?, 'פתוחה')",
                          (f"2026-12-02#{i}", f"משימה {i}", who))
            d.commit()

    def _missing(self):
        with A.app.app_context():
            return [(f["first"], f["last"]) for f in A.missing_people(1)]

    def test_page_offers_existing_people(self):
        html = self.login("sup@test").get("/sites/1/missing-people").get_data(as_text=True)
        self.assertIn('name="same_0"', html)
        self.assertIn("אורנן גיל", html)

    def test_tie_to_existing_contact_links_tasks_and_adds_no_one(self):
        k = self._missing().index(("גיל", ""))
        before = self.db_val("SELECT COUNT(*) FROM contacts")
        self.login("sup@test").post("/sites/1/missing-people", data={
            "pick": [str(k)], f"first_{k}": "גיל", f"written_{k}": "גיל", f"same_{k}": str(self.cid), "role_all": ""})
        self.assertEqual(before, self.db_val("SELECT COUNT(*) FROM contacts"))
        self.assertNotIn(("גיל", ""), self._missing())
        self.assertEqual(2, self.db_val("SELECT COUNT(*) FROM task_assignments a JOIN tasks t ON t.id=a.task_id "
                                        "WHERE t.assignee_text='גיל' AND a.contact_id=?", (self.cid,)))
        self.assertEqual(3, self.db_val("SELECT COUNT(*) FROM tasks WHERE site_id=1"))  # nothing deleted

    def test_tie_to_a_row_added_in_the_same_submit(self):
        rows = self._missing()
        g, d = rows.index(("גיל", "")), rows.index(("דנה", ""))
        self.login("sup@test").post("/sites/1/missing-people", data={
            "pick": [str(d)], f"first_{d}": "דנה", f"written_{d}": "דנה", "role_all": "קבלן",
            f"first_{g}": "גיל", f"written_{g}": "גיל", f"same_{g}": f"row:{d}"})
        dana = self.db_val("SELECT id FROM contacts WHERE first_name='דנה'")
        self.assertEqual(dana, self.db_val("SELECT contact_id FROM contact_aliases WHERE site_id=1 AND alias='גיל'"))
        self.assertEqual([], self._missing())


class KnownPersonTests(AppTestCase):
    """'סאלח' who is in the contacts is not offered as a new person."""
    def _site(self, *people):
        with A.app.app_context():
            d = A.db()
            ids = []
            for email, first, last in people:
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?,?,?)", (email, first, last)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
                ids.append(cid)
            d.commit()
        return ids

    def _missing(self, text):
        with A.app.app_context():
            return [(f["first"], f["last"]) for f in A.missing_people(1, [{"assignee_text": text, "status": "פתוחה", "text": "x"}])]

    def test_name_in_brackets_or_with_dash_is_known(self):
        self._site(("saleh@x.test", "סאלח", ""))
        for text in ("(סאלח)", "סאלח-", "\"סאלח\""):
            self.assertEqual([], self._missing(text), text)

    def test_name_only_duplicate_is_joined_into_the_person_with_email(self):
        placeholder, real = self._site(("no-email-ab@contact.invalid", "סאלח", ""), ("saleh@x.test", "סאלח", ""))
        with A.app.app_context():
            tid = A.db().execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) VALUES (1,'y#1','t','סאלח','פתוחה')").lastrowid
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?,?)", (tid, placeholder))
            A.db().commit()
            self.assertEqual(1, A.fold_name_duplicates(1))
            A.db().commit()
        self.assertIsNone(self.db_val("SELECT id FROM contacts WHERE id=?", (placeholder,)))
        self.assertEqual(real, self.db_val("SELECT contact_id FROM task_assignments WHERE task_id=?", (tid,)))
        self.assertEqual([], self._missing("סאלח"))

    def test_same_person_defaults_to_the_likely_contact(self):
        gil, = self._site(("g@x.test", "אורנן", "גיל"))
        with A.app.app_context():
            people = A.site_people(1)
            html = str(A.same_pick(0, people, [{"first": "גיל", "last": ""}]))
            self.assertIn(f'value="{gil}" selected', html)
            self.assertNotIn("selected", str(A.same_pick(0, people, [{"first": "דנה", "last": ""}])))

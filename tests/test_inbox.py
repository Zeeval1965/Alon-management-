"""The decision inbox: one screen per site with every decision about open tasks, each row with a suggestion."""
import json

from test_app import AppTestCase
import app as A
import inbox


class InboxSeed(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.old = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-04-12')").lastrowid
            self.m = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-05-24')").lastrowid
            self.sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            self.sapir = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('sapir@x','ספיר','לוי')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יועצים')", (self.sapir,))

            def task(no, text, meeting, assignee_text=None, assigned=True):
                tid = d.execute("INSERT INTO tasks(site_id, public_no, text, status, assignee_text, last_meeting_id) "
                                "VALUES (1,?,?,'פתוחה',?,?)", (no, text, assignee_text, meeting)).lastrowid
                if assigned:
                    d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,1)", (tid, self.sup))
                return tid

            self.exist = task("2026-04-12#1", "כלונסאות: בדיקת תוואי כלונסאות וקורות ראש לאור חריגה בתוואי", self.old)
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text) VALUES (?,?,?)",
                      (self.exist, self.old, "בדיקת תוואי כלונסאות וקורות ראש לאור חריגה בתוואי"))
            self.heading = task("2026-05-24#2", "תכנון", self.m, assigned=False)
            self.gone = task("2026-04-12#3", "אלומיניום: הקבלן מתבקש להציע חלופה ליישום ריצוף צף", self.old)
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,?,'2026-05-24')", (self.gone, self.m))
            self.who = task("2026-05-24#4", "נגרות שימור: חלון לדוגמה על פי בחירת האדריכל", self.m, "ספיר", assigned=False)
            self.q = {}
            for key, text in (("same", "בדיקת תוואי כלונסאות וקורות ראש לאור חריגה בתוואי"),
                              ("head", "חריגים מאושרים"), ("new", "הקבלן טרם העביר לוח זמנים מפורט להמשך הפרויקט")):
                self.q[key] = d.execute("INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1,?,'יעד לא מזוהה',?,'פתוח')",
                                        (self.m, json.dumps({"task": text, "number": "1"}, ensure_ascii=False))).lastrowid
            d.commit()

    def build(self, meeting_id="latest"):
        with A.app.app_context():
            mid = self.m if meeting_id == "latest" else meeting_id
            return inbox.build_inbox(A.db(), 1, mid, A._queue_items, A.heading_tasks)


class InboxGroupsTests(InboxSeed):
    def test_groups_and_suggestions(self):
        box = self.build()
        new = {r["id"]: r for r in box["new"] if r["kind"] == "queue"}
        self.assertEqual(new[self.q["same"]]["suggest"]["action"], "same")
        self.assertEqual(new[self.q["head"]]["suggest"]["action"], "drop")
        self.assertEqual(new[self.q["new"]]["suggest"]["action"], "new")
        heading = [r for r in box["new"] if r["kind"] == "heading"]
        self.assertEqual([(r["task_id"], r["suggest"]["action"]) for r in heading], [(self.heading, "heading")])
        self.assertEqual([(r["task_id"], r["suggest"]["action"]) for r in box["gone"]], [(self.gone, "done")])
        self.assertEqual([r["task_id"] for r in box["who"]], [self.who])
        self.assertEqual(box["who"][0]["suggest"], {"action": "assign", "label": "ספיר לוי", "value": self.sapir})
        self.assertEqual(box["total"], 6)

    def test_ambiguous_name_has_no_suggestion(self):
        with A.app.app_context():
            d = A.db()
            for last in ("קורן", "קליין"):
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?, 'מאיר', ?)", (last + "@x", last)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'יועצים')", (cid,))
            d.execute("UPDATE tasks SET assignee_text='מאיר ק...' WHERE id=?", (self.who,))
            d.commit()
        self.assertIsNone(self.build()["who"][0]["suggest"])

    def test_task_in_two_groups_shows_once(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM task_assignments WHERE task_id=?", (self.gone,))
            A.db().commit()
        box = self.build()
        self.assertEqual([r["tags"] for r in box["gone"]], [["נעלמה", "בלי אחראי"]])
        self.assertNotIn(self.gone, [r["task_id"] for r in box["who"]])

    def test_filter_by_meeting(self):
        with A.app.app_context():
            A.db().execute("UPDATE admin_queue SET meeting_id=? WHERE id=?", (self.old, self.q["new"]))
            A.db().commit()
        self.assertNotIn(self.q["new"], [r["id"] for r in self.build()["new"]])
        self.assertIn(self.q["new"], [r["id"] for r in self.build(None)["new"]])
        self.assertEqual(self.build(self.old)["total"], 1)

    def test_default_meeting(self):
        with A.app.app_context():
            self.assertEqual(inbox.default_meeting(A.db(), 1), self.m)
            d = A.db()
            for t in ("admin_queue", "task_closure_pending", "task_assignments", "tasks"):
                d.execute("DELETE FROM " + t)
            d.commit()
            self.assertIsNone(inbox.default_meeting(A.db(), 1))


class InboxQueueActionsTests(InboxSeed):
    def status(self, qid):
        return self.db_val("SELECT status FROM admin_queue WHERE id=?", (qid,))

    def test_supervisor_closes_a_queue_row_of_his_site(self):
        r = self.login("sup@test").post(f"/sites/1/inbox/queue/{self.q['same']}/same", headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["hide"])
        self.assertEqual(self.status(self.q["same"]), "נסגר: קיימת כמשימה")
        self.login("sup@test").post(f"/sites/1/inbox/queue/{self.q['head']}/drop")
        self.assertEqual(self.status(self.q["head"]), "נסגר: לא משימה")

    def test_queue_row_of_another_site_is_404(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('ורשה')")
            A.db().execute("UPDATE admin_queue SET site_id=2 WHERE id=?", (self.q["new"],))
            A.db().commit()
        r = self.login("admin@test").post(f"/sites/1/inbox/queue/{self.q['new']}/drop")
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.status(self.q["new"]), "פתוח")

    def test_new_opens_the_completion_form(self):
        c = self.login("sup@test")
        r = c.post(f"/sites/1/inbox/queue/{self.q['new']}/new")
        self.assertEqual(r.status_code, 302)
        self.assertIn(f"/sites/1/inbox/queue/{self.q['new']}/complete", r.headers["Location"])
        html = c.get(f"/sites/1/inbox/queue/{self.q['new']}/complete").get_data(as_text=True)
        self.assertIn('name="contact_id"', html)
        self.assertIn("הקבלן טרם העביר", html)

    def test_consultant_cannot_act(self):
        r = self.login("cons@test").post(f"/sites/1/inbox/queue/{self.q['same']}/same")
        self.assertIn(r.status_code, (302, 403))
        self.assertEqual(self.status(self.q["same"]), "פתוח")


class InboxAcceptAllTests(InboxSeed):
    def rows(self, group, meeting="latest"):
        box = self.build(meeting)
        return [f"{r['kind']}:{r['id']}" for r in box[group]]

    def test_accept_all_applies_only_rows_with_a_suggestion(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO tasks(site_id, public_no, text, status, assignee_text, last_meeting_id) "
                              "VALUES (1,'2026-05-24#9','משימה של מישהו לא ידוע','פתוחה','פלוני',?)", (self.m,)).lastrowid
            d.commit()
        rows = self.rows("who")
        self.login("sup@test").post("/sites/1/inbox/accept", data={"group": "who", "meeting": str(self.m), "row": rows})
        self.assertEqual(self.db_val("SELECT contact_id FROM task_assignments WHERE task_id=? AND confirmed=1", (self.who,)), self.sapir)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_assignments WHERE task_id=?", (other,)), 0)

    def test_accept_all_gone_closes_as_done(self):
        self.login("sup@test").post("/sites/1/inbox/accept", data={"group": "gone", "meeting": "all", "row": self.rows("gone", None)})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.gone,)), "בוצע")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)
        self.assertEqual(self.db_val("SELECT handled_by FROM task_status_log WHERE task_id=?", (self.gone,)), "נסגרה לאחר היעלמה מפרוטוקול מלא")

    def test_accept_all_new_group(self):
        self.login("sup@test").post("/sites/1/inbox/accept", data={"group": "new", "meeting": str(self.m), "row": self.rows("new")})
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (self.q["same"],)), "נסגר: קיימת כמשימה")
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (self.q["head"],)), "נסגר: לא משימה")
        self.assertEqual(self.db_val("SELECT status FROM admin_queue WHERE id=?", (self.q["new"],)), "פתוח")  # needs the form
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (self.heading,)), "בוטלה")

    def test_accept_all_ignores_rows_of_another_site(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('ורשה')")
            t2 = d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (2,'x','משימה באתר אחר','פתוחה')").lastrowid
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id, created_at) VALUES (?,1,'2026-05-24')", (t2,))
            d.commit()
        self.login("admin@test").post("/sites/1/inbox/accept", data={"group": "gone", "meeting": "all", "row": [f"gone:{t2}"]})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (t2,)), "פתוחה")


class InboxPageTests(InboxSeed):
    def test_page_shows_three_groups_with_counts(self):
        html = self.login("sup@test").get("/sites/1/inbox").get_data(as_text=True)
        self.assertIn('שורות חדשות שלא זוהו</span> <b class="icnt">4</b>', html)
        self.assertIn('נעלמו מהפרוטוקול</span> <b class="icnt">1</b>', html)
        self.assertIn('בלי אחראי</span> <b class="icnt">1</b>', html)
        self.assertIn("✓ ספיר לוי", html)
        self.assertIn("קבל את כל ההצעות", html)

    def test_default_is_latest_protocol_and_all_is_offered(self):
        html = self.login("sup@test").get("/sites/1/inbox").get_data(as_text=True)
        self.assertIn('class="on" href="/sites/1/inbox?meeting=%d">מהפרוטוקול 24.05.26' % self.m, html)
        self.assertIn('href="/sites/1/inbox?meeting=all">הכול', html)

    def test_nothing_open_shows_all_without_error(self):
        with A.app.app_context():
            for t in ("admin_queue", "task_closure_pending", "task_assignments", "tasks"):
                A.db().execute("DELETE FROM " + t)
            A.db().commit()
        r = self.login("sup@test").get("/sites/1/inbox")
        self.assertEqual(r.status_code, 200)
        self.assertIn("אין החלטות שמחכות", r.get_data(as_text=True))

    def test_whats_left_is_inside_the_protocols_screen(self):
        c = self.login("sup@test")
        self.assertNotIn('href="/sites/1/inbox">', c.get("/sites/1").get_data(as_text=True))  # one place: no menu item of its own
        html = c.get("/sites/1/protocol-desk").get_data(as_text=True)
        self.assertIn("החלטות שנשארו מפרוטוקולים קודמים (6)", html)
        self.assertIn('href="/sites/1/inbox?meeting=all"', html)
        self.assertNotIn("/sites/1/inbox", self.login("cons@test").get("/sites/1").get_data(as_text=True))

    def test_supervisor_sees_new_rows_group(self):
        html = self.login("sup@test").get("/sites/1/inbox?meeting=all").get_data(as_text=True)
        self.assertIn("הקבלן טרם העביר לוח זמנים", html)
        self.assertIn(f'/sites/1/inbox/queue/{self.q["same"]}/same', html)

    def test_old_screens_link_to_inbox(self):
        c = self.login("admin@test")
        self.assertIn('href="/sites/1/inbox"', c.get("/sites/1/warnings").get_data(as_text=True))
        self.assertIn("תיבת החלטות", c.get("/admin/queue?site=1").get_data(as_text=True))


class GoneKeptTests(InboxSeed):
    """A task kept open after it dropped out of a protocol is not asked about again for a month."""

    def login_sup(self):
        return self.login("sup@test")

    def publish_full(self, day):
        """A new full protocol that does not list self.gone, published by the closure rule of publish."""
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published',?)", (day,)).lastrowid
            gone = d.execute(
                "SELECT t.id FROM tasks t JOIN meetings lm ON lm.id = t.last_meeting_id WHERE t.site_id=1 "
                "AND t.status NOT IN ('בוצע','בוטלה','החלטה') AND lm.kind IN (?,?) AND t.last_meeting_id != ?" + A.GONE_QUIET_SQL,
                (*A.EXECUTION_KINDS, mid, A.keep_quiet_since())).fetchall()
            return {r[0] for r in gone}

    def test_keep_is_remembered_and_quiet_for_a_month(self):
        self.login_sup().post(f"/tasks/{self.gone}/closure/keep")
        with A.app.app_context():
            row = A.db().execute("SELECT kept_at FROM closure_kept WHERE task_id=?", (self.gone,)).fetchone()
            self.assertIsNotNone(row)
        self.assertNotIn(self.gone, self.publish_full("2026-06-01"))
        with A.app.app_context():
            A.db().execute("UPDATE closure_kept SET kept_at='2000-01-01T00:00' WHERE task_id=?", (self.gone,))
            A.db().commit()
        self.assertIn(self.gone, self.publish_full("2026-06-08"))

    def test_follow_up_is_suggested_to_stay_open(self):
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='מעקב' WHERE id=?", (self.gone,))
            A.db().commit()
        box = self.build(None)
        self.assertEqual([(r["task_id"], r["suggest"]["action"]) for r in box["gone"]], [(self.gone, "keep")])

    def test_accept_all_keeps_follow_up_open_and_remembers(self):
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='מעקב' WHERE id=?", (self.gone,))
            A.db().commit()
        self.login_sup().post("/sites/1/inbox/accept", data={"group": "gone", "meeting": "all", "row": f"gone:{self.gone}"})
        with A.app.app_context():
            d = A.db()
            self.assertEqual(d.execute("SELECT status FROM tasks WHERE id=?", (self.gone,)).fetchone()[0], "מעקב")
            self.assertIsNone(d.execute("SELECT 1 FROM task_closure_pending WHERE task_id=?", (self.gone,)).fetchone())
            self.assertIsNotNone(d.execute("SELECT 1 FROM closure_kept WHERE task_id=?", (self.gone,)).fetchone())

    def test_accept_all_does_not_close_follow_up_of_someone_else(self):
        """Even when 'done' is the suggestion, a follow-up task is closed only by its approver or the admin."""
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='מעקב' WHERE id=?", (self.gone,))
            A.db().commit()
        c = self.login_sup()
        orig = A.inbox.GONE_KEEP_STATUSES
        A.inbox.GONE_KEEP_STATUSES = ()  # force the 'done' suggestion
        try:
            c.post("/sites/1/inbox/accept", data={"group": "gone", "meeting": "all", "row": f"gone:{self.gone}"})
        finally:
            A.inbox.GONE_KEEP_STATUSES = orig
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (self.gone,)).fetchone()[0], "מעקב")


class QueueRecordTests(InboxSeed):
    """A queued row that records an approval is kept as a closed decision under its own topic."""

    def add_row(self, topic, text, target=""):
        with A.app.app_context():
            qid = A.db().execute(
                "INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1,?,'התאמה מרובה',?,'פתוח')",
                (self.m, json.dumps({"task": text, "topic": topic, "number": "7", "target": target}, ensure_ascii=False))).lastrowid
            A.db().commit()
            return qid

    def test_approval_wording_is_suggested_as_decision(self):
        a = self.add_row("מעלית", "09.03.26 - אושר חריג תעליות")
        e = self.add_row("מעלית", "לפי הנחיות הנציגות מאושרים לביצוע סעיפים 4+1 בהתאמה לסעיף מתוך חוזה קבלן ראשי")
        b = self.add_row("RHS", "הקונסטרוקטור אישר שינוי פרופיל RHS 250 בקומת מרתף")
        c = self.add_row("איטום", "פרט איטום לרפסודה אושרה על ידי הפיקוח")
        i = self.add_row("כללי", "הקבלן יעביר תכנית התארגנות מעודכנת למשרד הפיקוח בשבוע הבא", "לידיעה")
        plain = self.add_row("כללי", "הקבלן יעביר תכנית התארגנות מעודכנת לאתר")
        rows = {r["id"]: r["suggest"]["action"] for r in self.build(None)["new"] if r["kind"] == "queue"}
        self.assertEqual(rows[e], "decision")
        self.assertEqual((rows[a], rows[b], rows[c], rows[i], rows[plain]), ("decision", "decision", "decision", "info", "new"))

    def test_decision_button_saves_closed_decision_under_topic(self):
        qid = self.add_row("מעלית", "09.03.26 - אושר חריג תעליות")
        c = self.login("sup@test")
        c.post(f"/sites/1/inbox/queue/{qid}/decision")
        with A.app.app_context():
            d = A.db()
            q = d.execute("SELECT status, task_id FROM admin_queue WHERE id=?", (qid,)).fetchone()
            self.assertEqual(q["status"], A.QUEUE_RECORDED)
            t = d.execute("SELECT * FROM tasks WHERE id=?", (q["task_id"],)).fetchone()
            self.assertEqual((t["status"], t["topic"], t["created_at"]), ("החלטה", "מעלית", "2026-05-24"))
            self.assertIsNotNone(d.execute("SELECT 1 FROM task_occurrences WHERE task_id=? AND meeting_id=?", (t["id"], self.m)).fetchone())
            self.assertIsNotNone(d.execute("SELECT 1 FROM decisions WHERE site_id=1 AND topic='מעלית'").fetchone())
            self.assertEqual(A.main_topic(t["topic"], t["text"]), "מעליות")
        box = self.build(None)
        self.assertNotIn(q["task_id"], [r["task_id"] for r in box["who"]])

    def test_accept_all_records_decisions(self):
        qid = self.add_row("מעלית", "09.03.26 - אושר חריג תעליות")
        c = self.login("sup@test")
        c.post("/sites/1/inbox/accept", data={"group": "new", "meeting": "all", "row": f"queue:{qid}"})
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM admin_queue WHERE id=?", (qid,)).fetchone()[0], A.QUEUE_RECORDED)


class MainTopicTests(InboxSeed):
    def test_guesses_from_wording_under_a_general_heading(self):
        self.assertEqual(A.main_topic_guess("ביצוע", "איטום : פרט איטום לרפסודה אושרה על ידי הפיקוח"), "איטום")
        self.assertEqual(A.main_topic_guess("ביצוע", "RHS : הקונסטרוקטור אישר שינוי פרופיל RHS 250 בקומת מרתף"), "שלד ובטון")
        self.assertEqual(A.main_topic_guess("מעלית", "09.03.26 - אושר חריג תעליות"), "מעליות")
        self.assertIsNone(A.main_topic_guess("ביצוע", "אושר לוח הזמנים המעודכן"))

    def test_chosen_main_topic_is_kept_and_used_by_the_index(self):
        with A.app.app_context():
            qid = A.db().execute(
                "INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1,?,'x',?,'פתוח')",
                (self.m, json.dumps({"task": "אושר לוח הזמנים המעודכן של הקבלן", "topic": "ביצוע", "number": "9"},
                                    ensure_ascii=False))).lastrowid
            A.db().commit()
        c = self.login("sup@test")
        page = c.get("/sites/1/inbox?meeting=all").get_data(as_text=True)
        self.assertIn("imain-unsure", page)
        c.post(f"/sites/1/inbox/queue/{qid}/decision", data={"main": "היתרים ורשויות"})
        with A.app.app_context():
            tid = A.db().execute("SELECT task_id FROM admin_queue WHERE id=?", (qid,)).fetchone()[0]
            self.assertEqual(A.db().execute("SELECT main_topic_set FROM tasks WHERE id=?", (tid,)).fetchone()[0], "היתרים ורשויות")
            with A.app.test_request_context():
                files = A.recipient_files(1)
            items = [i for f in files.values() for i in f["decisions"] if i["id"] == tid]
            self.assertTrue(items)
            self.assertEqual(items[0]["main"], "היתרים ורשויות")


class IndexUnsureTests(InboxSeed):
    def test_unsure_main_topic_is_marked_in_the_index_and_fixed_there(self):
        with A.app.app_context():
            tid = A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text) "
                                 "VALUES (1,'2026-05-24#9','ביצוע','אושר לוח הזמנים המעודכן של הקבלן','החלטה','קבלן')").lastrowid
            A.db().commit()
        c = self.login("sup@test")
        h = c.get("/sites/1/recipients?who=" + "קבלן").get_data(as_text=True)
        if "נושא ראשי לא זוהה" not in h:
            h = c.get("/sites/1/recipients").get_data(as_text=True)
        self.assertIn("נושא ראשי לא זוהה", h)
        c.post(f"/tasks/{tid}/main-topic", data={"main": "היתרים ורשויות", "next": "/sites/1/recipients"})
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT main_topic_set FROM tasks WHERE id=?", (tid,)).fetchone()[0], "היתרים ורשויות")
        self.assertEqual(self.login("cons@test").post(f"/tasks/{tid}/main-topic", data={"main": "איטום"}).status_code, 403)

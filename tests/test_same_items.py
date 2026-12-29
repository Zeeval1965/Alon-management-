"""The same item recorded more than once: listed for a manager, united only when ticked, and not opened twice."""
import json

from test_app import AppTestCase
import task_hygiene
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False

LIFT = "נשלחה שאלה ליועץ המעליות לגבי מידות הפיר, מעלית שירות בבניין 44"
PIPE = "מיקום קו הניקוז אושר לפי תוכנית היועץ שהועברה לקבלן בשבוע שעבר לביצוע מיידי בקומת הקרקע"


class SameItemsTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.m = [d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published',?)",
                                (x,)).lastrowid for x in ("2025-10-19", "2025-11-02")]
            d.commit()

    def add(self, text, status, m=0, topic="מעליות"):
        with A.app.app_context():
            d = A.db()
            n = d.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
            tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, last_meeting_id) VALUES (1,?,?,?,?,'קבלן',?)",
                            (f"S#{n}", topic, text, status, self.m[m])).lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, text) VALUES (?,?,?)", (tid, self.m[m], text))
            d.commit()
            return tid

    def row(self, tid):
        with A.app.app_context():
            return A.db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()

    def found(self):
        with A.app.test_request_context():
            return [(x["kind"], x["keep"]["id"], [t["id"] for t in x["rest"]]) for x in A.same_items.groups(1)]

    def test_a_decision_and_the_same_for_information_are_united_only_when_ticked(self):
        info, dec = self.add(LIFT, "לידיעה"), self.add(LIFT + ".", "החלטה", 1)
        self.assertEqual(self.found(), [("same", dec, [info])])
        c = self.login("sup@test")
        self.assertIn("/sites/1/same-items", c.get("/sites/1/recipients").get_data(as_text=True))
        self.assertIn(f'value="{info}-{dec}" checked', c.get("/sites/1/same-items").get_data(as_text=True))
        c.post("/sites/1/same-items", data={})
        self.assertIsNone(self.row(info)["merged_into"])
        c.post("/sites/1/same-items", data={"group": f"{info}-{dec}"})
        self.assertEqual((self.row(info)["merged_into"], self.row(dec)["status"]), (dec, "החלטה"))
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (dec,)).fetchone()[0], 2)
        self.assertEqual(self.found(), [])
        self.assertEqual(c.get("/sites/1/recipients").get_data(as_text=True).count('class="tp-k '), 1)

    def test_which_one_stays(self):
        dec, info = self.add(LIFT, "החלטה"), self.add(LIFT, "לידיעה", 1)
        self.assertEqual(self.found(), [("same", dec, [info])])  # a decision binds, even when it is the earlier one
        live = self.add(LIFT, "פתוחה")
        self.assertEqual(self.found(), [("same", live, [info, dec])])  # an open task is never closed by uniting

    def test_unsure_groups_are_not_ticked(self):
        a, b = self.add(PIPE, "לידיעה"), self.add(PIPE + " ומרתף", "החלטה", 1)
        h1, h2 = self.add("תכנון", "בוצע"), self.add("תכנון", "בוצע", 1)
        self.assertEqual(self.found(), [("near", b, [a]), ("short", h2, [h1])])
        page = self.login("sup@test").get("/sites/1/same-items").get_data(as_text=True)
        self.assertNotIn(" checked", page)
        self.assertIn(PIPE + "</div>", page)  # both wordings are there to compare

    def test_other_place_negation_and_tenants(self):
        self.add(PIPE + " בניין 44", "לידיעה"), self.add(PIPE + " בניין 46", "לידיעה", 1)
        self.add("לא " + PIPE, "לידיעה")
        self.assertEqual(self.found(), [])
        self.add("שינויי דיירים בדירה לפי הבקשה שנמסרה", "בוצע"), self.add("שינויי דיירים בדירה לפי הבקשה שנמסרה", "בוצע", 1)
        self.assertEqual([x[0] for x in self.found()], ["short"])

    def test_a_group_that_changed_is_left_alone_and_others_may_not_open(self):
        a, b = self.add(LIFT, "לידיעה"), self.add(LIFT, "החלטה", 1)
        self.add(LIFT, "לידיעה", 1)
        self.login("sup@test").post("/sites/1/same-items", data={"group": f"{a}-{b}"})
        self.assertIsNone(self.row(a)["merged_into"])
        for who in ("owner@test", "cons@test"):
            self.assertEqual(self.login(who).get("/sites/1/same-items").status_code, 403)

    def test_an_old_row_saved_as_a_decision_joins_the_item_that_says_the_same(self):
        info = self.add(LIFT, "לידיעה")
        with A.app.app_context():
            d = A.db()
            q = [d.execute("INSERT INTO admin_queue(site_id, meeting_id, reason, item_json, status) VALUES (1,?,'x',?,'פתוח')",
                           (self.m[1], json.dumps({"task": x, "topic": "מעליות", "number": "7"}, ensure_ascii=False))).lastrowid
                 for x in (LIFT, "תכנון")]
            d.commit()
        c = self.login("sup@test")
        for x in q:
            c.post(f"/sites/1/inbox/queue/{x}/decision")
        with A.app.app_context():
            d = A.db()
            self.assertEqual([tuple(r) for r in d.execute("SELECT id, status, last_meeting_id FROM tasks WHERE text=?", (LIFT,))],
                             [(info, "החלטה", self.m[1])])
            self.assertEqual(d.execute("SELECT COUNT(*) FROM task_occurrences WHERE task_id=?", (info,)).fetchone()[0], 2)
            self.assertEqual(tuple(d.execute("SELECT status, task_id FROM admin_queue WHERE id=?", (q[0],)).fetchone()), (A.QUEUE_RECORDED, info))
            self.assertEqual(d.execute("SELECT COUNT(*) FROM decisions WHERE text=?", (LIFT,)).fetchone()[0], 1)

    def publish(self, day, text, topic="מעליות", target="לידיעה"):
        with A.app.test_request_context():
            iso = A.parse_date(day)
            mid = A.db().execute("INSERT INTO meetings(site_id, kind, status, meeting_date, staged_rows) VALUES (1,'ביצוע','draft',?,?)",
                                 (iso, json.dumps([{"number": "1", "topic": topic, "task": text, "assignee": "קבלן", "target": target,
                                                    "meeting_date": day}], ensure_ascii=False))).lastrowid
            A.publish_meeting(mid)
            A.db().commit()

    def test_an_item_that_comes_back_with_more_said_is_the_same_task(self):
        more = LIFT + " תשובת היועץ: המידות מופיעות בגיליון החתכים. אין צורך בשינוי הקירות, והספק יאשר את הפיר לפני היציקה"
        self.publish("19.10.25", LIFT)
        self.publish("26.10.25", more)
        self.publish("09.11.25", "09.11.25 : יש לפעול לפי המפרט המצורף. " + more, topic="קבלן")
        with A.app.app_context():
            got = A.db().execute("SELECT text, (SELECT COUNT(*) FROM task_occurrences o WHERE o.task_id=t.id) FROM tasks t "
                                 "WHERE text LIKE '%ליועץ המעליות%'").fetchall()
        self.assertEqual(len(got), 1)
        self.assertEqual((got[0][0].startswith("09.11.25"), got[0][1]), (True, 3))

    def test_what_is_not_the_same_item_with_more_said(self):
        grown = task_hygiene.grown_from
        self.assertFalse(grown("יש להעביר תוכנית", "יש להעביר תוכנית חדשה לקבלן"))  # too few words
        self.assertFalse(grown(LIFT, " ".join(f"סעיף{i}" for i in range(60)) + " " + LIFT))  # one item of a long list
        self.assertFalse(grown(LIFT + " ועוד כמה מילים", LIFT))  # the new one says less
        self.publish("19.10.25", LIFT)
        self.publish("26.10.25", LIFT + " וגם בניין 46 לפי אותו מפרט")  # 44 stays in it: an addition, not another place
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT COUNT(*) FROM tasks WHERE text LIKE '%ליועץ המעליות%'").fetchone()[0], 1)

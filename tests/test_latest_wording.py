"""A task reads as the latest protocol says (user, 2026-12-27: "it works today, only a change is not taken in"): the
new wording goes into the task by itself, the earlier ones stay in its history, and the same line is one task."""
import json

from test_app import AppTestCase
import app as A

ONE = "יש להעביר מפרטים טכניים של היחידות ליועץ החשמל לצורך מיקום לוח חשמל בקומת הגג"
BOTH = ONE + " .2 החלטת הדיירים בפנטהאוז תבור 44 יבוצעו הכנות בלבד"


class LatestWordingTests(AppTestCase):
    def _publish(self, text, day, topic="קבלן", target="31.12.26"):
        row = {"number": "1", "topic": topic, "task": text, "assignee": "ספיר", "target": target,
               "meeting_date": f"{day[8:]}.{day[5:7]}.{day[2:4]}"}
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) "
                            "VALUES (1, 'ביצוע', 'x.pdf', ?, ?)", (json.dumps([row], ensure_ascii=False), day)).lastrowid
            d.commit()
            A.publish_meeting(mid)

    def _text(self):
        return self.db_val("SELECT text FROM tasks")

    def _set(self, sql, *args):
        with A.app.app_context():
            A.db().execute(sql, args)
            A.db().commit()

    def _carry(self):
        with A.app.app_context():
            n = A.carry_latest_wording(A.db())
            A.db().commit()
        return n

    def test_the_task_takes_the_new_wording_and_keeps_the_old_one_in_its_history(self):
        self._publish(BOTH, "2026-11-07")
        self._publish(ONE, "2026-11-15")
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM tasks"))
        self.assertEqual(ONE, self._text())
        self.assertEqual(BOTH, self.db_val("SELECT text FROM task_occurrences ORDER BY id"))

    def test_an_older_protocol_does_not_bring_its_wording_back(self):
        self._publish(ONE, "2026-11-15")
        self._publish(BOTH, "2026-11-07")
        self.assertEqual(ONE, self._text())

    def test_a_wording_edited_by_hand_stays_until_the_protocol_changes(self):
        self._publish(ONE, "2026-11-15")
        self._set("UPDATE tasks SET text='הנוסח של המפקח: ' || text")
        self._set("INSERT INTO task_status_log(task_id, status, handled_by, changed_at) VALUES (1,'פתוחה','עריכה ידנית','')")
        self._publish(ONE, "2026-11-22")
        self.assertTrue(self._text().startswith("הנוסח של המפקח"))
        self.assertEqual(0, self._carry())
        self._publish(BOTH, "2026-11-29")
        self.assertEqual(BOTH, self._text())

    def test_tasks_from_before_get_their_latest_wording_once(self):
        self._publish(BOTH, "2026-11-07")
        self._publish(ONE, "2026-11-15")
        self._set("UPDATE tasks SET text=?", BOTH)  # as the old code left it
        self.assertEqual(1, self._carry())
        self.assertEqual(ONE, self._text())
        self.assertIn(BOTH, self.db_val("SELECT detail FROM audit_log WHERE action='עדכון נוסח משימה'"))
        self.assertEqual(0, self._carry())

    def test_done_tasks_and_unknown_wordings_are_left_alone(self):
        self._publish(BOTH, "2026-11-07")
        self._publish(ONE, "2026-11-15")
        self._set("UPDATE tasks SET text='נוסח אחר לגמרי'")
        self.assertEqual(0, self._carry())
        self._set("UPDATE tasks SET text=?, status='בוצע'", BOTH)
        self.assertEqual(0, self._carry())

    def test_the_same_wording_under_another_topic_is_one_task(self):
        self._publish(ONE, "2026-12-08", topic="קונסט")
        self._publish(ONE.replace("בקומת הגג", "בקומת גג"), "2026-12-13", topic="ביצוע")
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM tasks"))

    def test_another_place_or_the_opposite_under_another_topic_is_a_new_task(self):
        self._publish(ONE + " דירה 3", "2026-12-08", topic="קונסט")
        self._publish(ONE + " דירה 4", "2026-12-13", topic="ביצוע")
        self._publish("לא " + ONE + " דירה 3", "2026-12-14", topic="אדריכל")
        self.assertEqual(3, self.db_val("SELECT COUNT(*) FROM tasks"))

    def test_a_short_line_that_repeats_is_one_task(self):
        for day in ("2026-12-01", "2026-12-08", "2026-12-15"):
            self._publish("רשימת ציוד", day)
        self._publish("רשימת ציוד", "2026-12-22", topic="אלומיניום")
        self.assertEqual(2, self.db_val("SELECT COUNT(*) FROM tasks"))

    def test_of_similar_tasks_the_row_continues_the_one_of_its_place(self):
        d3, d4 = ("ריצוף וחיפוי חדרי רחצה לפי תוכנית " + x for x in ("דירה 3", "דירה 4"))
        self._publish(d3, "2026-12-01")
        self._set("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'x','קבלן',?,'פתוחה')", d4)
        self._set("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (2, 1, 'קבלן', ?)", d4)
        self._publish(d4 + " בוצע חלקית", "2026-12-08")
        self.assertEqual(2, self.db_val("SELECT COUNT(*) FROM tasks"))
        self.assertEqual(d4 + " בוצע חלקית", self.db_val("SELECT text FROM tasks WHERE id=2"))

    def _status(self):
        return self.db_val("SELECT status FROM tasks")

    def test_the_words_that_close(self):
        for text, want in (("בוצע", "בוצע"), ("20.12.26 בוצע", "בוצע"), ("בוצע - ספיר", "בוצע"), ("בוצע (מתן) 20.12.26", "בוצע"),
                           ("לידיעה", "לידיעה"), ("לידיעה (ספיר)", "לידיעה"), ("לידיעה - ספיר", "לידיעה"),
                           ("לידיעת הקבלן", "לידיעה"), ("30.11.26 לידיעה", "לידיעה"),
                           ("לא בוצע", None), ("טרם בוצע", None), ("בוצע חלקית", None), ("יבוצע", None),
                           ("31.12.26", None), ("מיידי", None), ("שוטף", None), ("", None), (None, None)):
            self.assertEqual(want, A.target_closes(text), text)

    def test_done_or_for_information_closes_a_task_that_was_open(self):
        for target, want in (("בוצע - ספיר", "בוצע"), ("לידיעה (ספיר)", "לידיעה")):
            with self.subTest(target=target):
                self.setUp()
                self._publish(ONE, "2026-12-13")
                self.assertEqual("פתוחה", self._status())
                self._publish(ONE, "2026-12-27", target=target)
                self.assertEqual(want, self._status())
                self.assertEqual(want, self.db_val("SELECT status FROM task_status_log ORDER BY id DESC"))
                with A.app.app_context():
                    self.assertFalse(A.db().execute("SELECT 1 FROM tasks WHERE target_date IS NOT NULL").fetchone())

    def test_a_new_item_for_information_never_opens(self):
        self._publish(ONE, "2026-12-27", target="לידיעה")
        self.assertEqual("לידיעה", self._status())

    def test_the_person_written_beside_it_is_kept(self):
        for text, want in (("לידיעה (ספיר)", "ספיר"), ("לידיעת הקבלן", "הקבלן"), ("לידיעה", None), ("30.11.26 לידיעה", None)):
            self.assertEqual(want, A.info_name(text), text)
        self._publish(ONE, "2026-12-27", target="לידיעה (ספיר)")
        self.assertEqual("ספיר", self.db_val("SELECT info_for FROM tasks"))

    def test_a_done_task_repeated_for_information_stays_done(self):
        self._publish(ONE, "2026-12-13", target="בוצע")
        self._publish(ONE, "2026-12-27", target="לידיעה")
        self.assertEqual("בוצע", self._status())

    def test_an_information_item_with_a_new_target_opens_again(self):
        self._publish(ONE, "2026-12-13", target="לידיעה")
        self._publish(ONE, "2026-12-27", target="31.12.26")
        self.assertEqual("פתוחה", self._status())

    def test_an_older_protocol_does_not_close(self):
        self._publish(ONE, "2026-12-27")
        self._publish(ONE, "2026-12-13", target="לידיעה")
        self.assertEqual("פתוחה", self._status())

    def test_open_tasks_from_before_close_once(self):
        self._publish(ONE, "2026-12-13", target="לידיעה")
        self._set("UPDATE tasks SET status='פתוחה'")
        self._set("DELETE FROM app_settings WHERE key='info_targets_closed'")
        for want in (1, 0):
            with A.app.app_context():
                self.assertEqual(want, A.close_info_targets(A.db()))
                A.db().commit()
        self.assertEqual("לידיעה", self._status())

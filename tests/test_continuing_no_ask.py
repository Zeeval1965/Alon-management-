"""A row that continues an existing task is not asked about again (user, 2026-12-27): the protocol screen asks only
when the responsible, the matter or the status really changed, and never about people it already knows."""
import json

from test_app import AppTestCase
import app as A

OLD = "דלתות כניסה לדירה לפי תכנית הבטיחות וקבלן מעביר דוגמאות צבע לפריטי הנגרות"


class ContinuingRowsTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.people = {}
        with A.app.app_context():
            d = A.db()
            # the safety consultant comes first, as in the real contact list: his first name is another's last name
            for key, first, last in (("daus", "אלון", "דאוס"), ("sapir", "ספיר", ""), ("shiler", "ערן", "שילר"),
                                     ("matan", "מתן", ""), ("zeev", "זאב", "אלון"), ("pardo", "יניב פרדו", "")):
                cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?,?,?)",
                                (f"{key}@x.test", first, last)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
                self.people[key] = cid
            d.commit()

    def _meeting(self, rows, day, publish=False):
        rows = [{"number": str(i + 1), "topic": "קבלן", "task": t, "assignee": who, "target": target,
                 "meeting_date": f"{day[8:]}.{day[5:7]}.{day[2:4]}"} for i, (t, who, target) in enumerate(rows)]
        with A.app.app_context():
            d = A.db()
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date) "
                            "VALUES (1, 'ביצוע', 'x.pdf', ?, ?)", (json.dumps(rows, ensure_ascii=False), day)).lastrowid
            d.commit()
            if publish:
                A.publish_meeting(mid)
        return mid

    def _cards(self, mid):
        with A.app.test_request_context():
            m = A.db().execute("SELECT * FROM meetings WHERE id=?", (mid,)).fetchone()
            return [(c["kind"], c["i"] if c["i"] is not None else c["task"]["id"]) for c in A.review_cards(m)]

    def _next(self, text, who="ספיר", target="לידיעה", old=OLD):
        self._meeting([(old, "ספיר", "13.12.26")], "2026-12-13", publish=True)
        return self._cards(self._meeting([(text, who, target)], "2026-12-27"))

    def _linked(self, tid):
        with A.app.app_context():
            return {r[0]: r[1] for r in A.db().execute(
                "SELECT contact_id, is_responsible FROM task_assignments WHERE task_id=? AND confirmed=1", (tid,))}

    def test_new_target_or_an_added_update_is_not_asked(self):
        self.assertEqual([], self._next(OLD + ". עדכון 27.12.26 הקבלן העביר תגובה"))

    def test_a_replaced_date_is_not_a_change(self):
        self.assertEqual([], self._next(OLD + " עדכון 20.12", old=OLD + " עדכון 13.12"))

    def test_a_number_glued_to_the_first_word_is_not_a_change(self):
        self.assertFalse(A.other_place(".1התקיימה פגישה עם המתכנן", "1. התקיימה פגישה עם המתכנן"))
        self.assertTrue(A.other_place("ציפוי קיר דירה3 בלובי", "ציפוי קיר דירה4 בלובי"))

    def test_a_real_change_is_still_asked(self):
        for text, who in ((OLD, "מתן"),  # another responsible
                          (OLD.replace("דירה", "דירה 4"), "ספיר")):
            with self.subTest(text=text, who=who):
                self.setUp()
                old = OLD.replace("דירה", "דירה 3") if "דירה 4" in text else OLD
                self.assertEqual([("changed", 0)], self._next(text, who, old=old))

    def test_another_place_is_not_the_same_task(self):
        self.assertTrue(A.other_place("יציקת תקרה בטון קומה א", "יציקת תקרה בטון קומה ב"))
        self.assertTrue(A.other_place("חלונות התבור 44", "חלונות התבור ( 46 )"))
        self.assertFalse(A.other_place("איטום קומת גג", "איטום קומת גג בהתבור 44"))  # only added
        self.assertFalse(A.other_place("תוכנית 52 גירסה 30", "תוכנית 52 גירסה 31"))  # an update, not a place

    def test_a_changed_wording_is_not_asked(self):
        self.assertEqual([], self._next(OLD.replace("לפי תכנית הבטיחות", "במרתף")))
        self.assertEqual([], self._next(OLD + " ולא אושרו"))

    def test_a_closed_task_that_returns_is_asked(self):
        self._meeting([(OLD, "ספיר", "13.12.26")], "2026-12-13", publish=True)
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='בוצע'")
            A.db().commit()
        self.assertEqual([("changed", 0)], self._cards(self._meeting([(OLD, "ספיר", "30.12.26")], "2026-12-27")))

    def test_publishing_without_a_question_updates_the_same_task(self):
        self._meeting([(OLD, "ספיר", "13.12.26")], "2026-12-13", publish=True)
        self._meeting([(OLD, "ספיר", "31.12.26")], "2026-12-27", publish=True)
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM tasks"))
        self.assertEqual("31.12.26", self.db_val("SELECT target_text FROM tasks"))

    def test_several_known_people_are_not_asked_and_the_first_is_responsible(self):
        mid = self._meeting([(OLD, "זאב אלון, מתן, ערן שילר", "מיידי")], "2026-12-27")
        self.assertEqual([], self._cards(mid))
        with A.app.app_context():
            A.publish_meeting(mid)
        p = self.people
        self.assertEqual({p["zeev"]: 1, p["matan"]: 0, p["shiler"]: 0}, self._linked(self.db_val("SELECT id FROM tasks")))

    def test_an_unknown_name_among_them_is_still_asked(self):
        self.assertEqual([("who", 0)], self._cards(self._meeting([(OLD, "זאב אלון, מתן, גדעון", "מיידי")], "2026-12-27")))

    def test_a_last_name_is_not_another_persons_first_name(self):
        with A.app.app_context():
            for text, ids in (("זאב אלון", ["zeev"]), ("זאב אלון, אלון", ["zeev", "daus"]), ("יניב פרדו", ["pardo"])):
                named, left = A.written_people(text, A.site_people(1))
                self.assertEqual(([self.people[i] for i in ids], ""), ([c["id"] for c in named], left), text)
        self._meeting([(OLD, "זאב אלון", "מיידי")], "2026-12-27", publish=True)
        self.assertEqual({self.people["zeev"]: 1}, self._linked(self.db_val("SELECT id FROM tasks")))

    def test_a_task_set_to_info_is_not_asked_about_when_it_drops_out(self):
        self._meeting([(OLD, "ספיר", "13.12.26")], "2026-12-13", publish=True)
        tid = self.db_val("SELECT id FROM tasks")
        mid = self._meeting([("בדיקת אטימות חלונות בחזית הצפונית", "ספיר", "30.12.26")], "2026-12-27")
        self.assertEqual([("gone", tid)], self._cards(mid))
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET status='לידיעה'")
            A.db().commit()
        self.assertEqual([], self._cards(mid))
        with A.app.app_context():  # decided on this draft before: the card and the decision stay
            A.db().execute("UPDATE meetings SET review_state=? WHERE id=?", (json.dumps({"gone": {str(tid): "delete"}}), mid))
            A.db().commit()
        self.assertEqual([("gone", tid)], self._cards(mid))

    def test_decisions_taken_before_stay_on_the_draft(self):
        self._meeting([(OLD, "ספיר", "13.12.26")], "2026-12-13", publish=True)
        tid = self.db_val("SELECT id FROM tasks")
        mid = self._meeting([(OLD, "ספיר", "31.12.26")], "2026-12-27")
        with A.app.app_context():
            rows = json.loads(A.db().execute("SELECT staged_rows FROM meetings WHERE id=?", (mid,)).fetchone()[0])
            rows[0].update(decided=f"task:{tid}", card="changed", card_task=tid, link={"mode": "task", "id": tid})
            A.db().execute("UPDATE meetings SET staged_rows=? WHERE id=?", (json.dumps(rows, ensure_ascii=False), mid))
            A.db().commit()
        self.assertEqual([("changed", 0)], self._cards(mid))
        self.assertIn(f'value="task:{tid}" checked', self.login("sup@test").get(f"/meetings/{mid}/review").get_data(as_text=True))

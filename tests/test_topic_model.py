"""Topic detection: proposals from the wording of every task, applied only when the supervisor approves."""
from test_app import AppTestCase
import app as A
import topic_model as tm
A.app.config["WTF_CSRF_ENABLED"] = False


def model(rows):
    return tm.Model([{"id": i, "topic": topic, "text": text, "open": True} for i, (topic, text) in enumerate(rows)])


class EngineTests(AppTestCase):
    def test_a_big_topic_splits_by_recurring_phrases(self):
        rows = [("ביצוע", f"היתר שינויים התבור 44 סעיף {i} להשלמה") for i in range(5)]
        rows += [("ביצוע", f"מפרט מטבחים דירה {i} לבחירת דיירים") for i in range(5)]
        rows += [("ביצוע", f"פריט כללי מספר {i}") for i in range(3)]
        rows += [("היתר שינויים", "הגשת בקשה לוועדה")]
        subs = {s["label"]: len(s["ids"]) for g in model(rows).split_proposals() if g["topic"] == "ביצוע" for s in g["subs"]}
        self.assertEqual(subs.get("היתר שינויים"), 5)  # an existing topic lends its name
        self.assertTrue(any("מטבחים" in k or "מפרט" in k for k in subs), subs)

    def test_a_task_without_topic_gets_the_topic_it_names_or_opens_with(self):
        m = model([("שינוי דיירים", "בקשת שינוי בדירה 4"), ("נגרות שימור", "חלון עץ"),
                   ("", "שינויי דיירים"), ("", "נגרות שימור : דלת כניסה לפי דוגמה"), ("", "בלה בלה")])
        got = {p["id"]: p["topic"] for p in m.untopiced_proposals()}
        self.assertEqual(got.get(3), "נגרות שימור")
        self.assertNotIn(4, got)

    def test_spelling_variants_but_not_different_numbers(self):
        m = model([("קונסטרוקציה", "א"), ("קונסטרוקציה", "ב"), ("קונסרוקציה", "ג"),
                   ("התבור 44", "ד"), ("התבור 46", "ה")])
        pairs = {(p["variant"], p["canonical"]) for p in m.spelling_proposals()}
        self.assertIn(("קונסרוקציה", "קונסטרוקציה"), pairs)
        self.assertFalse(any("התבור" in v for v, _ in pairs))
        self.assertEqual(m.spelling_proposals(known_pairs=[("קונסרוקציה", "קונסטרוקציה")]), [])

    def test_new_task_for_a_topic_that_keeps_coming_back(self):
        occ = [(3, "חלונות", "חלון לדוגמה"), (2, "חלונות", "חלון לדוגמה ישן"), (3, "חשמל", "לוח")]
        got = tm.new_task_proposals(occ, {"חשמל": 0, "חלונות": 0}, [3, 2, 1])
        self.assertEqual([(p["topic"], p["text"]) for p in got], [("חלונות", "חלון לדוגמה")])
        self.assertEqual(tm.new_task_proposals(occ, {"חלונות": 1}, [3, 2, 1]), [])


class PageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.ids = [d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,?,?,'פתוחה')",
                                  (f"T{i}", topic, text)).lastrowid
                        for i, (topic, text) in enumerate([("נגרות שימור", "חלון עץ"), ("", "נגרות שימור : דלת כניסה")])]
            d.commit()

    def test_setting_a_topic_keeps_the_protocol_topic(self):
        c = self.login("sup@test")
        self.assertIn("נגרות שימור : דלת כניסה", c.get("/sites/1/topic-model").get_data(as_text=True))
        c.post("/sites/1/topic-model", data={"action": "set_each", "task": [str(self.ids[1])], f"topic_{self.ids[1]}": "נגרות שימור"})
        row = self.db_one("SELECT topic, topic_set FROM tasks WHERE id=?", (self.ids[1],))
        self.assertEqual((row[0], row[1]), ("", "נגרות שימור"))
        html = c.get("/sites/1").get_data(as_text=True)
        cards = html[html.index('id="topic-h"'):html.index('id="open-h"')]
        self.assertIn('<span class="tname">נגרות שימור</span><b>2</b>', cards)  # both now count under it

    def test_pair_and_new_task(self):
        c = self.login("sup@test")
        c.post("/sites/1/topic-model", data={"action": "pair", "variant": "נגרות", "canonical": "נגרות שימור"})
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE variant='נגרות'"), "מאושר")
        c.post("/sites/1/topic-model", data={"action": "new_task", "topic": "חלונות", "text": "חלון לדוגמה"})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE text='חלון לדוגמה'"), "פתוחה")

    def test_only_managers(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/topic-model").status_code, 403)
        self.assertEqual(self.login("owner@test").post("/sites/1/topic-model", data={"action": "new_task", "text": "x"}).status_code, 403)

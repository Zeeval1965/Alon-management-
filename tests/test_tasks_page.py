"""The tasks page (user's pick, 29.12.2026): one search, two lists, a line for each trade; actions are on the task card."""
import datetime as dt
import json
import re

from test_app import AppTestCase
import app as A


def day(n):
    return (dt.date.today() + dt.timedelta(days=n)).isoformat()


class TasksPageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.ids = {}
            for key, topic, text, status, target, who in (
                    ("late", "חשמל", "להזמין לוח ראשי", "פתוחה", day(-3), "קבלן חשמל"), ("far", "חשמל", "תאורת מבואה", "בטיפול", day(40), ""),
                    ("tile", "ריצוף", "דוגמת ריצוף", "פתוחה", None, "אדריכל"), ("none", "", "משימה שאין לה נושא", "פתוחה", None, ""),
                    ("done", "שלד", "יציקת מרתף", "בוצע", day(-9), "קבלן שלד"), ("info", "חשמל", "לידיעת החשמלאי", "לידיעה", None, "")):
                self.ids[key] = d.execute(
                    "INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, target_text, assignee_text, created_at) "
                    "VALUES (1,?,?,?,?,?,?,?,?)", (f"2026-11-01#{len(self.ids) + 1}", topic, text, status, target, target or "", who, day(-60))).lastrowid
            d.execute("INSERT INTO decisions(site_id, topic, text) VALUES (1,'חשמל','הלוח יוצב במרתף')")
            for status, text in (("draft", "לוח שממתין לאישור"), ("published", "לוח שהוצג בישיבה")):
                d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows) VALUES (1,'ביצוע','2026-12-08',?,?)",
                          (status, json.dumps([{"number": "1", "topic": "חשמל", "task": text}], ensure_ascii=False)))
            d.commit()

    def html(self, query=None, who="sup@test"):
        r = self.login(who).get("/sites/1/search", query_string=query or {})
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True).split('<div class="tp">', 1)[1]

    def test_a_task_stands_under_its_trade_and_not_under_who_handles_it(self):
        with A.app.app_context():
            d = A.db()
            add = lambda no, topic, text, trade=None: d.execute(
                "INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, main_topic_set) VALUES (1,?,?,?,'פתוחה',?,?)",
                (no, topic, text, day(-5), trade))
            add("z1", "אדריכל", "גובה פאנל בלובי")
            add("z2", "קבלן", "לסיים את מה שסוכם", "איטום")  # set on the task card
            d.commit()
        h = self.html()
        self.assertNotIn('data-k="אדריכל"', h)
        self.assertNotIn('data-k="קבלן"', h)
        tiles = h[h.index('data-k="ריצוף וחיפוי"'):]
        self.assertIn("גובה פאנל בלובי", tiles[:tiles.index("</details>")])
        seal = h[h.index('data-k="איטום"'):]
        self.assertIn("לסיים את מה שסוכם", seal[:seal.index("</details>")])

    def test_open_tasks_stand_under_their_trades(self):
        h = self.html()
        topics = re.findall(r'data-k="([^"]*)"', h)
        self.assertEqual(topics, ["חשמל ותקשורת", "ריצוף וחיפוי", "תחום לא זוהה"])  # late first, unknown last
        self.assertIn("1 באיחור", h)
        self.assertIn("באיחור 3 ימים", h)
        self.assertIn(f'/tasks/{self.ids["late"]}?', h)
        self.assertNotIn("יציקת מרתף", h)
        self.assertNotIn("לידיעת החשמלאי", h)
        self.assertRegex(h, r"פתוחות <span>4</span>")
        self.assertRegex(h, r"הושלמו <span>1</span>")

    def test_the_done_list(self):
        h = self.html({"view": "done"})
        self.assertIn("יציקת מרתף", h)
        self.assertNotIn("באיחור", h)
        self.assertNotIn("להזמין לוח", h)

    def test_each_list_remembers_its_own_open_topics(self):
        self.assertIn("'tp-open-1-open'", self.html())
        self.assertIn("'tp-open-1-done'", self.html({"view": "done"}))

    def test_filters_and_taking_one_off(self):
        h = self.html({"nobody": 1})
        self.assertIn("תאורת מבואה", h)
        self.assertNotIn("דוגמת ריצוף", h)
        h = self.html({"nobody": 1, "topic": "חשמל"})
        self.assertNotIn("משימה שאין לה נושא", h)
        self.assertIn('href="/sites/1/search?nobody=1" title="הסרת הסינון"', h)

    def test_one_search_finds_tasks_decisions_and_protocols(self):
        h = re.sub(r"</?mark>", "", self.html({"q": "לוח"}))
        for words in ("להזמין לוח ראשי", "הלוח יוצב במרתף", "לוח שהוצג בישיבה", "לוח שממתין לאישור"):
            self.assertIn(words, h)

    def test_other_forms_of_the_word_are_found_after_the_word_itself(self):
        with A.app.app_context():
            d = A.db()
            for no, text in (("s1", "צלונים נסתרים בפנטהאוז"), ("s2", "פתרון לצאלונים ברשימות"), ("s3", "לעדכן את הרשימות " * 12 + "חלון עם צאלון כלוא")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,'אדריכל',?,'בוצע')", (no, text))
            d.commit()
        h = self.html({"q": "צאלון"})
        self.assertIn("<mark>צלונים</mark>", h)
        self.assertLess(h.index("<mark>צאלון</mark> כלוא"), h.index("נסתרים"))  # as typed comes first
        self.assertIn("ברשימות", h)
        row = h[h.index("<b>"):h.index("</b>")]
        self.assertTrue(row.startswith("<b>… "), row)       # a long text opens near the found word
        self.assertLess(row.index("<mark>"), 60)
        self.assertIn("כלוא", self.html({"q": "צאלונים כלואים"}))

    def test_a_draft_is_not_found_by_whoever_may_not_see_drafts(self):
        for who in ("owner@test", "cons@test"):
            h = re.sub(r"</?mark>", "", self.html({"q": "לוח"}, who))
            self.assertIn("להזמין לוח ראשי", h)
            self.assertNotIn("לוח שממתין לאישור", h)

    def test_the_words_of_a_search_are_escaped(self):
        self.assertNotIn("<script>alert", self.html({"q": "<script>alert(1)</script>"}))

    def test_what_a_row_used_to_do_is_on_the_card(self):
        path = f'/tasks/{self.ids["late"]}'
        h = self.login("sup@test").get(path).get_data(as_text=True)
        for words in ("סמן להדפסה", "סמן כדחוף", "ביטול המשימה"):
            self.assertIn(words, h)
        self.assertIn("פיצול לסעיפים", self.login("admin@test").get(path).get_data(as_text=True))  # the administrator's screen
        self.assertNotIn("סמן להדפסה", self.login("owner@test").get(path).get_data(as_text=True))

    def test_the_position_bar_is_only_on_the_home_screen(self):
        real = A.schedule_position
        A.schedule_position = lambda site_id: {"ahead": 5, "words": "מקדימים 5 חודשים", "behind": [], "month": "11.26"}
        try:
            c = self.login("sup@test")
            for path, there in (("/sites/1/today", True), ("/sites/1/payments", False), ("/sites/1/plan-vs-paid", False), ("/sites/1/building-map", False), ("/sites/1/search", False), ("/sites/1/plans", False)):
                self.assertEqual('<div class="sbar' in c.get(path).get_data(as_text=True), there, path)
        finally:
            A.schedule_position = real

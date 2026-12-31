"""Baskets (baskets.py): tasks about one thing stand together under its name, a branch each, until all of them are
closed (the user, 2026-12-27, with ג'קוזי #396 and #450 as the example)."""
import datetime as dt
import re

from test_app import AppTestCase
import app as A
import baskets as B
A.app.config["WTF_CSRF_ENABLED"] = False

JAC = 'ג\'קוזי בהתאמה לסעיף 27 בנספח הגובר יש להציע ספק "ג\'קוזי". 1. יש להעביר מפרטים טכניים של היחידות ליועץ החשמל'
YARD = "בית העמודים : נדרש לבטל חצרות הגנה למנועי גקוזי כפי שתוכננו במידת הצורך נא לעדכן היתר שינויים"
day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()


class BasketTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            d.commit()
        self.wood = self.add("דלתות כניסה לדירה", target=day(-193))
        self.yard = self.add(YARD, topic="אדריכל", target=day(-69), who="דנה")
        self.jac = self.add(JAC, topic="קבלן", target=day(-27), who="יוסי")

    def add(self, text, topic="קבלן", target=None, who="", status="פתוחה", site=1, opened=-60, closed=None):
        with A.app.app_context():
            d = A.db()
            n = d.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] + 1
            i = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, target_text, assignee_text, created_at, closed_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?,?)", (site, f"2026-11-01#{n}", topic, text, status, target, target or "", who, day(opened), closed and day(closed))).lastrowid
            d.commit()
            return i

    def run_sql(self, sql, *args):
        with A.app.app_context():
            A.db().execute(sql, args)
            A.db().commit()

    def baskets(self, site=1):
        with A.app.test_request_context():
            return {k["name"]: k for k in B.site_baskets(site)}

    def ids(self, name="ג'קוזי"):
        k = self.baskets().get(name)
        return k and {t["id"] for b in k["branches"] for t in b["tasks"]}

    def late(self, h):
        return re.search(r'id="g-late">.*?</section>', h, re.S).group(0)

    def today(self, who="sup@test", url="/sites/1/today"):
        return self.login(who).get(url).get_data(as_text=True)

    def test_two_ways_of_writing_are_one_basket_with_a_branch_each(self):
        k = self.baskets()["ג'קוזי"]
        self.assertEqual([[self.jac], [self.yard]], [[t["id"] for t in b["tasks"]] for b in k["branches"]])
        s = self.late(self.today())
        self.assertEqual(1, s.count('class="bk"'))
        inside = s[s.index('class="bk"'):]
        self.assertIn("<b>ג&#39;קוזי</b>", inside)
        self.assertIn(f'href="/tasks/{self.jac}"', inside)
        self.assertIn(f'href="/tasks/{self.yard}"', inside)
        self.assertNotIn(f'href="/tasks/{self.wood}"', inside)
        self.assertIn("באיחור 69 ימים", inside)
        self.assertIn("באיחור 27 ימים", inside)

    def test_a_closed_task_stays_until_the_last_one_closes(self):
        self.run_sql("UPDATE tasks SET status='לידיעה' WHERE id=?", self.jac)
        self.run_sql("INSERT INTO task_status_log(task_id, status, changed_at) VALUES (?,'לידיעה',?)", self.jac, day(0))
        self.assertEqual({self.jac, self.yard}, self.ids())
        s = self.late(self.today())
        self.assertIn(f'href="/tasks/{self.jac}"', s)
        self.assertIn("נסגרה אחת", s)
        self.run_sql("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", day(0), self.yard)
        self.assertIsNone(self.ids())

    def test_a_task_closed_before_the_others_opened_is_not_in_the_basket(self):
        self.add("התקנת גקוזי בגג", status="בוצע", opened=-300, closed=-200)
        cancelled = self.add("ג'קוזי בקומה 5", status="בוטלה")
        self.assertEqual({self.jac, self.yard}, self.ids())
        self.assertNotIn(cancelled, self.ids())

    def test_the_same_wording_joins_its_branch_with_its_protocol_dates(self):
        same = self.add(JAC.replace("טכניים", "טכנים"), status="בוצע", opened=-90, closed=-40)
        with A.app.app_context():
            d = A.db()
            for when, tid in (("2026-10-18", same), ("2026-11-15", self.jac), ("2026-12-06", self.jac)):
                m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')", (when,)).lastrowid
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, m))
            d.commit()
        b = self.baskets()["ג'קוזי"]["branches"][0]
        self.assertEqual([self.jac, same], [t["id"] for t in b["tasks"]])
        self.assertEqual(["2026-12-06", "2026-11-15", "2026-10-18"], [x["iso"] for x in b["dates"]])
        s = self.late(self.today())
        self.assertIn("3 פרוטוקולים, האחרון 06.12.26", s)
        self.assertIn("עוד משימה באותו נוסח", s)
        self.assertIn(f'href="/tasks/{same}"', s)

    def test_a_basket_is_shown_closed_with_the_task_that_came_up_last(self):
        with A.app.app_context():
            d = A.db()
            for when, tid in (("2026-12-20", self.yard), ("2026-12-06", self.jac)):
                m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')", (when,)).lastrowid
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, m))
            d.commit()
        s = self.late(self.today())
        s = s[s.index('class="bk"'):]
        self.assertIn("<details><summary", s)  # not open
        self.assertIn("2 באיחור", s)
        out = s[s.rindex("</details>"):]  # what is seen while it is closed
        self.assertIn(f'class="last" href="/tasks/{self.yard}"', out)
        self.assertIn("באיחור 69 ימים", out)
        self.assertNotIn(f'href="/tasks/{self.jac}"', out)
        c = self.login("sup@test")
        self.assertIn("<details><summary", c.get("/sites/1/baskets").get_data(as_text=True))
        self.assertIn("<details open><summary", c.get("/sites/1/baskets?name=ג'קוזי").get_data(as_text=True))

    def test_a_not_or_another_building_is_another_branch(self):
        self.assertFalse(B.same_wording("נדרש לאשר את הפרגולה בגג", "נדרש לא לאשר את הפרגולה בגג"))
        self.assertFalse(B.same_wording("פריסות לוביים בתבור 44 לאישור", "פריסות לוביים בתבור 46 לאישור"))
        self.assertTrue(B.same_wording("פריסות לוביים בתבור 44 לאישור", "פריסות לוביים בתבור 44 לאישור."))

    def test_a_word_far_inside_the_wording_makes_no_basket(self):
        self.add("יש להשלים " + "פרט ועוד " * 10 + "גנרטור")
        self.add("גנרטור: להזמין")
        self.assertNotIn("גנרטור", self.baskets())

    def test_a_second_thing_in_a_list_does_not_decide(self):
        self.add("שיחרור עשן: להעביר מפרטים לרבות לוחות חשמל")
        self.add("ציוד לאישור: אינטרקום, גנרטור, לוחות חשמל")
        self.assertEqual({"ג'קוזי"}, set(self.baskets()))

    def test_a_basket_is_never_cut_by_the_limit(self):
        for i in range(A.TODAY_LATE - 2):
            self.add(f"עבודה דחופה מספר {i}", target=day(-300 + i))
        s = self.late(self.today())
        n = A.TODAY_LATE - 2
        self.assertIn(f'href="/tasks/{self.yard}"', s)  # the basket starts at the last place, and is shown whole
        self.assertIn(f'href="/tasks/{self.jac}"', s)
        self.add("עוד אחת", target=day(-400))
        s = self.late(self.today())
        self.assertNotIn(f'href="/tasks/{self.yard}"', s)
        self.assertIn("ועוד 2", s)
        self.assertEqual(A.TODAY_LATE, n + 2)

    def test_a_manager_sets_removes_and_returns(self):
        c = self.login("sup@test")
        post = lambda tid, **f: c.post(f"/tasks/{tid}/basket", data=f)
        post(self.jac, do="out")
        self.assertIsNone(self.ids())
        post(self.jac, do="auto")
        self.assertEqual({self.jac, self.yard}, self.ids())
        post(self.wood, do="set", name="גקוזי")  # the same basket, however it is written
        self.assertEqual({self.jac, self.yard, self.wood}, self.ids())
        other = self.add("ארון תקשורת: להזמין")
        post(self.wood, do="set", name="ארון תקשורת")  # a new name: tasks that open with it join
        self.assertEqual({self.wood, other}, self.ids("ארון תקשורת"))
        post(self.wood, do="set", name="א")
        self.assertEqual({self.wood, other}, self.ids("ארון תקשורת"))
        self.assertIn('value="ארון תקשורת"', c.get(f"/tasks/{self.wood}").get_data(as_text=True))

    def test_others_can_not_change_and_a_contractor_has_no_basket_page(self):
        c = self.login("cons@test")
        self.assertEqual(403, c.post(f"/tasks/{self.jac}/basket", data={"do": "out"}).status_code)
        self.assertEqual(302, c.get("/sites/1/baskets").status_code)

    def test_the_basket_page_the_open_list_and_the_administrator(self):
        c = self.login("sup@test")
        h = c.get("/sites/1/baskets?name=ג'קוזי").get_data(as_text=True)
        self.assertIn(f'href="/tasks/{self.yard}"', h)
        self.assertIn("סל: ג&#39;קוזי", c.get("/sites/1?full=1").get_data(as_text=True))
        self.add("גקוזי באתר השני", site=2, target=day(-5))
        h = self.today("admin@test", "/")
        s = self.late(h)
        self.assertEqual(1, s.count('class="bk"'))  # one task on the other site is no basket, and sites do not mix
        self.assertIn("/switch", s[s.index('class="bk"'):])

    def test_the_decisions_index_lists_the_baskets_folded(self):
        self.add("ציוד שאושר", topic="קבלן", status="החלטה", who="קבלן")
        c = self.login("sup@test")
        h = c.get("/sites/1/recipients").get_data(as_text=True)
        i = h.index('<details class="tp-g" id="baskets"><summary><b>סלי משימות</b><span>1</span>')
        self.assertLess(i, h.index("ציוד שאושר"))  # one line above the topics, which are as they were
        self.assertIn(f'href="/tasks/{self.jac}"', h[i:])
        self.assertNotIn('id="baskets"', self.login("cons@test").get("/sites/1/recipients").get_data(as_text=True))
        for i in (self.jac, self.yard):
            self.run_sql("UPDATE tasks SET status='בוצע', closed_at=? WHERE id=?", day(0), i)
        self.assertNotIn('id="baskets"', c.get("/sites/1/recipients").get_data(as_text=True))

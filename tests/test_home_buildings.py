"""The home page and the bar approved on 21.12.2026: both buildings floor by floor, what waits for the coming floor, the
position against the schedule for everyone who signs in, the same information for the developer's project manager."""
import datetime as dt
import io
import re
from test_app import AppTestCase
from test_floor_link import add_task, two_buildings
from werkzeug.security import generate_password_hash
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class HomeBuildings(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            two_buildings(d)
            for b, name, st, en in (("44", "קירות ותקרה קומת קרקע", "2026-09-01", "2026-09-30"), ("44", "קירות ותקרה קומה 1", "2026-12-01", "2026-12-31"),
                                    ("44", "קירות ותקרה קומה 2", "2027-01-01", "2027-02-28"), ("46", "קירות ותקרה קומת קרקע", "2026-08-01", "2026-08-31"),
                                    ("46", "קירות ותקרה מרתף -1", "2027-01-01", "2027-02-28")):
                d.execute("INSERT INTO schedule_acts(site_id, building, name, planned_start, planned_end) VALUES (1,?,?,?,?)",
                          (b, name, st, en))
            self.dec = add_task(d, "שינוי קוטר זיון קומה 2 בבניין 44", "החלטה")
            self.far = add_task(d, "הגבהת שטור בגג התבור 44", "החלטה")
            self.task = add_task(d, "לאשר תבניות קומה 2 בבניין 44", target="01.12.26")
            pm = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash) VALUES ('pm@test','נועה','יזם',?)",
                           (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (pm, A.PM_DEV))
            d.commit()

    def _home(self, who):
        r = self.login(who).get("/sites/1/today")
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    @staticmethod
    def _bar(html):
        m = re.search(r'<div class="sbar.*?</div>\s*</?(?:nav|h1|p|div class="(?!sb))', html, re.S)  # its own card under the top bar
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", m.group(0))) if m else ""

    def test_the_ways_between_the_money_pages_are_buttons(self):
        c = self.login("sup@test")
        for path in ("payments", "plan-vs-paid", "building-map"):
            nav = c.get(f"/sites/1/{path}").get_data(as_text=True).split('<nav class="mtabs"')[1].split("</nav>")[0]
            self.assertEqual(nav.count("<a "), 4, path)  # the same four tabs on each of them (1.1.2027)

    def test_buildings_and_what_waits_for_the_next_floor(self):
        h = self._home("sup@test")
        for x in ("התבור 44", "התבור 46", "נבנה כלפי מעלה", "נבנה כלפי מטה", "הבאה: קומה 2"):
            self.assertIn(x, h)
        near = h[h.index('id="near-h"'):h.index('id="bld"')]
        self.assertIn("/sites/1/recipients?stage=now&amp;b=44", near)  # one floor ahead: the decisions are behind the building's line
        self.assertNotIn("שינוי קוטר זיון", near)
        self.assertIn("שינוי קוטר זיון", self.login("sup@test").get("/sites/1/recipients?stage=now&b=44").get_data(as_text=True))
        self.assertIn("לאשר תבניות", near)
        self.assertNotIn("הגבהת שטור", near)        # the roof is not near yet: only on a tap on the roof
        self.assertIn("הגבהת שטור", h[h.index('id="tp-44-roof"'):])

    def test_a_basement_number_is_closed_before_the_percent(self):
        h = self._home("sup@test")
        self.assertIn("מרתף \u200e-1\u200f (50%)", h)  # without the closing mark a phone shows "-1 (50%) מרתף"
        self.assertIn("<b>התבור 44:</b>", h)            # "התבור 44 2 מתוך 4" read as one number

    def test_on_a_phone_the_key_is_folded_and_the_long_words_are_hidden(self):
        h = self._home("sup@test")
        head = h[h.index('<div class="shd">'):h.index('<div class="bs">')]
        self.assertIn('<details class="key" open>', head)  # open on a computer; the script folds it on a phone
        self.assertIn('querySelector("#scene .key").open=false', head)
        self.assertIn('.sc .wide{display:none}', h)
        short = re.sub(r'<span class="wide">.*?</span>(?=</li>| · בביצוע)', "", head)
        self.assertNotIn("הבאה: קומה 2", short)
        self.assertIn("קומה 1 (80%)", short)

    def test_bar_counts_match_the_page(self):
        bar = self._bar(self._home("sup@test"))
        self.assertRegex(bar, "הקדמה של|פיגור של|לפי לוח הזמנים")
        self.assertNotIn("באיחור", bar)  # the first card says it, right below
        self.assertNotIn("₪", bar)

    def test_the_position_opens_the_chapters_behind_and_not_the_money_page(self):
        with A.app.app_context():
            A.db().execute("UPDATE schedule_acts SET planned_start=date(planned_start,'-4 months'), planned_end=date(planned_end,'-4 months')")
            A.db().commit()
        h = self._home("sup@test")
        self.assertRegex(self._bar(h), "פיגור של .* בשלד של התבור 44, מול הלוח שהועלה")
        bar = h[h.index('<div class="sbar'):h.index('<div class="cw">')]
        self.assertIn('href="#g-behind"', bar)
        self.assertNotIn("plan-vs-paid", bar)
        self.assertIn('id="g-behind"', h)

    def _late_schedule(self, critical):
        with A.app.app_context():
            A.db().execute("UPDATE schedule_acts SET planned_start=date(planned_start,'-4 months'), planned_end=date(planned_end,'-4 months')")
            for b, name in critical:
                A.db().execute("UPDATE schedule_acts SET critical=1 WHERE building=? AND name=?", (b, name))
            A.db().commit()
        h = self._home("sup@test")
        return h, h[h.index('id="g-behind"'):h.index('id="g-docs"')]

    def test_what_holds_up_the_critical_path_is_named_and_stands_first(self):
        """The user, 31.12.2026: the chapters behind are named by the critical path."""
        h, behind = self._late_schedule([("44", "קירות ותקרה קומה 2")])  # due and not paid yet
        self.assertRegex(self._bar(h), "1 מהם בנתיב הקריטי")
        self.assertEqual(1, behind.count("בנתיב הקריטי</span>"))
        self.assertLess(behind.index("התבור 44"), behind.index("בנתיב הקריטי</span>"))
        self.assertLess(behind.index("בנתיב הקריטי</span>"), behind.index("התבור 46"))
        self.assertIn("עיכוב בנתיב הקריטי דוחה את סיום הפרויקט", behind)

    def test_critical_work_that_is_already_paid_holds_nothing_up(self):
        h, _ = self._late_schedule([("44", "קירות ותקרה קומת קרקע")])
        self.assertNotIn("בנתיב הקריטי", h)

    def test_a_schedule_without_marks_says_nothing_of_a_critical_path(self):
        h, _ = self._late_schedule([])
        self.assertNotIn("בנתיב הקריטי", h)

    def test_the_schedule_file_brings_its_critical_path(self):
        act = lambda n, name, c, summ=0: (f"<Task><UID>{n}</UID><Name>{name}</Name><OutlineLevel>1</OutlineLevel><Summary>{summ}</Summary>"
                                          f"<Start>2026-0{n}-01T07:00:00</Start><Finish>2026-0{n}-20T16:00:00</Finish><Critical>{c}</Critical></Task>")
        xml = ('<Project xmlns="http://schemas.microsoft.com/project"><Tasks><Task><UID>0</UID><Name>התבור 44</Name><OutlineLevel>0</OutlineLevel></Task>'
               + act(1, "חפירה", 1) + act(2, "ריצוף", 0) + act(3, "שלד", 1, 1) + "</Tasks></Project>").encode()
        r = self.login("sup@test").post("/sites/1/payments", data={"files": (io.BytesIO(xml), "44.xml")},
                                        content_type="multipart/form-data", follow_redirects=True)
        self.assertIn("1 בנתיב הקריטי", r.get_data(as_text=True))
        with A.app.app_context():
            self.assertEqual({"חפירה": 1, "ריצוף": 0, "שלד": 0},
                             dict(tuple(x) for x in A.db().execute("SELECT name, critical FROM schedule_acts WHERE building='44'")))

    def test_general_home_shows_the_position_in_the_sites_table_not_in_the_bar(self):
        html = self.login("admin@test").get("/").get_data(as_text=True)
        self.assertEqual(self._bar(html), "")
        self.assertRegex(html[html.index('id="sites-h"'):], "הקדמה של|פיגור של|לפי לוח הזמנים")

    def test_the_position_is_on_today_and_nowhere_else_on_the_site(self):
        """The user, 29.12.2026: the strip shows on "היום" and on the money pages only."""
        self.assertRegex(self._bar(self._home("sup@test")), "הקדמה של|פיגור של|לפי לוח הזמנים")
        for who, path in (("sup@test", "/sites/1"), ("sup@test", "/sites/1/protocol-desk"), ("cons@test", "/sites/1")):
            self.assertEqual("", self._bar(self.login(who).get(path).get_data(as_text=True)), path)
        self.assertNotIn("plan-vs-paid", self.login("cons@test").get("/sites/1").get_data(as_text=True))

    def test_project_manager_sees_the_same_and_changes_nothing(self):
        sup, pm = self._home("sup@test"), self._home("pm@test")
        self.assertEqual(self._bar(sup), self._bar(pm))
        cut = lambda h: re.sub(r"\s+", " ", h[h.index('id="near-h"'):h.index('id="g-blocks"')] + h[h.index('id="scene"'):h.index("<template")])
        self.assertEqual(cut(sup), cut(pm))
        self.assertIn("כן, עלולה לעכב", sup)
        self.assertNotIn("כן, עלולה לעכב", pm)
        c = self.login("pm@test")
        self.assertEqual(c.post(f"/tasks/{self.task}/blocks", data={"value": "1"}).status_code, 403)
        for url in set(re.findall(r'<(?:main).*', pm, re.S)[0:1] and re.findall(r'href="(/sites/1[^"#]*|/tasks/\d+)', pm)):
            self.assertLess(c.get(url.replace("&amp;", "&")).status_code, 400, url)  # no link to a page closed to them
        self.assertEqual(c.get("/sites/1/payments").status_code, 200)  # sees what the supervisor sees (31.12.2026)
        self.assertEqual(c.get("/sites/1/plan-vs-paid").status_code, 200)
        self.assertEqual(c.post("/sites/1/payments", data={}).status_code, 403)

    def test_a_site_without_invoices_has_the_page_without_the_drawing(self):
        with A.app.app_context():
            for t in ("invoices", "invoice_items", "invoice_chapters", "schedule_acts"):
                A.db().execute(f"DELETE FROM {t}")
            A.db().commit()
        h = self._home("sup@test")
        self.assertNotIn('id="scene"', h)
        self.assertIn("באיחור", h)
        self.assertIn("משימה באיחור", h)

    def test_invoices_without_a_schedule(self):
        with A.app.app_context():
            A.db().execute("DELETE FROM schedule_acts")
            A.db().commit()
        h = self._home("sup@test")
        self.assertIn('id="scene"', h)
        self.assertNotIn("הקדמה", self._bar(h))

    def test_marked_task_leads_the_floor(self):
        self.login("sup@test").post(f"/tasks/{self.task}/blocks", data={"value": "1"})
        h = self._home("pm@test")
        near = h[h.index('id="near-h"'):h.index('id="g-blocks"')]
        self.assertIn("לאשר תבניות", near)
        self.assertIn("עלולה לעכב</span>", near)

    def test_position_on_the_home_over_all_sites(self):
        """The administrator's home has it in the sites table: test_general_home_shows_the_position_..."""
        bar = self._bar(self.login("cons@test").get("/desk").get_data(as_text=True))
        self.assertRegex(bar, "(הקדמה של|פיגור של|לפי לוח הזמנים).* לפי חשבון 11/2026")

    def test_the_main_screen_order_and_each_building_under_the_other(self):
        """The user, 31.12.2026: one main screen for the supervisor, with what matters and the forecast near the top."""
        h = self._home("sup@test")
        for k in ("late", "forecast", "next", "ball", "blocks"):
            self.assertEqual(1, h.count(f'id="g-{k}"'), k)
        self.assertIn(".home .cn{order:1}.home .cf{order:2}.home .cx{order:3}", h)  # on a phone: tasks, forecast, what is next
        self.assertLess(h.index('id="g-next"'), h.index('id="near-h"'))
        scene = h[h.index('id="scene"'):h.index('id="sc-pick"')]
        self.assertLess(h.index('<details class="fold" id="bld">'), h.index('id="scene"'))  # the full drawing opens on a press
        self.assertEqual((scene.count('class="bd"'), scene.count('class="grass"')), (2, 2))
        self.assertLess(scene.index('id="fl-44-raft"'), scene.index('id="fl-46-g"'))  # all of 44, then 46
        self.assertIn("b,strong{font-weight:700}", h)  # "bolder" shows a serif Hebrew font on Windows

    def test_the_coming_stage_in_short(self):
        h = self._home("sup@test")
        near = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h[h.index('id="near-h"'):h.index('id="bld"')]))
        self.assertRegex(near, "התבור 44 קרקע הושלמה קומה 1 בביצוע, 80% קומה 2 הבאה")
        self.assertRegex(near, "התבור 46 קרקע הושלמה מרתף .{0,2}-1.{0,2} בביצוע, 50% מרתף .{0,2}-2.{0,2} הבאה")

    def test_the_forecast_says_why_and_how_often_it_was_right(self):
        with A.app.app_context():
            d, day = A.db(), lambda n: (dt.date.today() + dt.timedelta(days=n))
            t = add_task(d, "לאשר ציוד ללוח החשמל", topic="חשמל", target=day(-2).strftime("%d.%m.%y"))
            for i in range(6):
                m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                              (day(-45 + 7 * i).isoformat(),)).lastrowid
                target = day(-37 + 7 * i).strftime("%d.%m.%y")
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, target) VALUES (?,?,?)", (t, m, target))
                d.execute("INSERT INTO task_targets(task_id, meeting_id, target_text) VALUES (?,?,?)", (t, m, target))
            d.commit()
        for who in ("sup@test", "pm@test", "admin@test"):  # the same for the three
            h = self._home(who)
            fc = h[h.index('id="g-forecast"'):h.index("</section>", h.index('id="g-forecast"'))]
            self.assertIn("לאשר ציוד ללוח החשמל: היעד נדחה 5 פעמים, חוזרת כבר 6 פרוטוקולים.", fc)
            self.assertIn("בבדיקה על 3 פרוטוקולים קודמים, 100% מהנושאים שנצפו אכן נתקעו", fc)
            self.assertNotIn("ציון", fc)

"""Topic summaries (option ב): items checked on the topic page are kept as a titled document, exported as PDF,
listed on their own page, and the latest 10 shown on the site page with a link to the topic page."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class TopicSummaryTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.ids = [d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                                  "VALUES (1,?,'שחרור עשן',?,'פתוחה',?)", (f"s{i}", f"סעיף שחרור עשן {i}", f"2026-0{i}-01")).lastrowid
                        for i in (3, 1, 2)]
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            self.other = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) "
                                   "VALUES (2,'x1','אחר','של אתר אחר','פתוחה')").lastrowid
            d.commit()

    def _save(self, c, title="שחרור עשן - אישור ביצוע תיאום תכנון לקבלן", ids=None):
        return c.post("/sites/1/summaries", data={"summary_title": title, "action": "set_topic", "topic": "שחרור עשן",
                                                  "task": [str(i) for i in (ids or self.ids)]})

    def test_save_list_pdf_and_dashboard(self):
        c = self.login("sup@test")
        r = self._save(c, ids=self.ids + [self.other])
        self.assertEqual(r.status_code, 302)
        row = self.db_one("SELECT * FROM topic_summaries")
        self.assertEqual(row["title"], "שחרור עשן - אישור ביצוע תיאום תכנון לקבלן")
        import json
        rows = json.loads(row["rows"])
        self.assertEqual([x["text"] for x in rows], ["סעיף שחרור עשן 1", "סעיף שחרור עשן 2", "סעיף שחרור עשן 3"])  # by date
        self.assertNotIn("של אתר אחר", row["rows"])  # another site's task is never added
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE topic_set IS NOT NULL"), 0)  # topics unchanged
        listing = c.get("/sites/1/summaries").get_data(as_text=True)
        self.assertIn("שחרור עשן - אישור ביצוע תיאום תכנון לקבלן", listing)
        pdf = c.get(f"/sites/1/summaries/{row['id']}.pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.data.startswith(b"%PDF"))
        home = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn('id="sum-h"', home)
        self.assertIn("/sites/1/topic-model", home)
        self.assertIn(f"/sites/1/summaries/{row['id']}.pdf", home)

    def test_dashboard_shows_the_latest_ten(self):
        c = self.login("sup@test")
        for i in range(12):
            self._save(c, title=f"סיכום {i:02d}")
        home = c.get("/sites/1?full=1").get_data(as_text=True)
        box = home[home.index('id="sum-h"'):home.index("</section>", home.index('id="sum-h"'))]
        self.assertIn("סיכום 11", box)
        self.assertNotIn("סיכום 01", box)
        self.assertEqual(box.count(".pdf"), 10)

    def test_needs_title_and_items(self):
        c = self.login("sup@test")
        self._save(c, title=" - ")
        self._save(c, ids=[self.other])
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM topic_summaries"), 0)

    def test_only_the_supervisor_saves_or_deletes_others_view(self):
        self.assertEqual(self._save(self.login("owner@test")).status_code, 403)
        self._save(self.login("sup@test"))
        sid = self.db_val("SELECT id FROM topic_summaries")
        owner = self.login("owner@test")
        self.assertEqual(owner.get(f"/sites/1/summaries/{sid}.pdf").status_code, 200)
        self.assertNotIn("מחיקה", owner.get("/sites/1/summaries").get_data(as_text=True))
        self.assertEqual(owner.post("/sites/1/summaries", data={"action": "delete", "summary_id": sid}).status_code, 403)
        self.login("sup@test").post("/sites/1/summaries", data={"action": "delete", "summary_id": sid})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM topic_summaries"), 0)

    def test_other_site_cannot_read_it(self):
        self._save(self.login("sup@test"))
        sid = self.db_val("SELECT id FROM topic_summaries")
        self.assertEqual(self.login("sup@test").get(f"/sites/2/summaries/{sid}.pdf").status_code in (403, 404), True)

    def test_topic_page_boxes_start_unchecked_and_links(self):
        with A.app.app_context():
            d = A.db()
            for i in range(14):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,?,'מיזוג',?,'פתוחה')",
                          (f"m{i}", f"מיזוג בית העמודים יחידה {i}" if i % 2 else f"מלונית תיק דייר {i}"))
            d.commit()
        c = self.login("sup@test")
        h = c.get("/sites/1/topic-model").get_data(as_text=True)
        split = h[h.index('id="split"'):h.index('id="spell"')]
        self.assertNotRegex(split, r'name="task" value="\d+" checked')
        self.assertIn("/sites/1/topic-model", c.get("/sites/1/manage").get_data(as_text=True))
        self.assertIn("/sites/1/summaries", c.get("/sites/1/manage").get_data(as_text=True))

    def test_bundle_links_the_tasks_and_shows_status_today(self):
        c = self.login("sup@test")
        self._save(c, title="שחרור עשן - מקבץ")
        sid = self.db_val("SELECT id FROM topic_summaries")
        c.post(f"/tasks/{self.ids[0]}/status", data={"status": "בוצע"})
        page = c.get(f"/sites/1/summaries/{sid}").get_data(as_text=True)
        self.assertIn("2 עדיין פתוחות", page)
        self.assertIn("בוצע", page)
        home = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("במקבץ: <a", home)
        self.assertIn(f"/sites/1/summaries/{sid}\"", home)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE merged_into IS NOT NULL"), 0)  # nothing merged
        self.assertEqual(self.login("owner@test").get(f"/sites/1/summaries/{sid}").status_code, 200)
        self.login("sup@test").post("/sites/1/summaries", data={"action": "delete", "summary_id": sid})
        self.assertNotIn("במקבץ:", self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True))

    def test_merge_checked_into_the_oldest(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/topic-model", data={"action": "set_topic", "back": "split", "topic": "שחרור עשן",
                                                 "merge": "1", "task": [str(i) for i in self.ids + [self.other]]})
        self.assertEqual(r.status_code, 302)
        head = self.ids[1]  # created 2026-01-01, the oldest
        self.assertIsNone(self.db_val("SELECT merged_into FROM tasks WHERE id=?", (head,)))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE merged_into=?", (head,)), 2)
        self.assertIsNone(self.db_val("SELECT merged_into FROM tasks WHERE id=?", (self.other,)))  # other site untouched
        self.assertIsNone(self.db_val("SELECT topic_set FROM tasks WHERE id=?", (head,)))  # merge does not set topics

    def test_merge_needs_two_and_the_supervisor(self):
        self.login("sup@test").post("/sites/1/topic-model", data={"action": "set_topic", "merge": "1", "task": [str(self.ids[0])]})
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE merged_into IS NOT NULL"), 0)
        r = self.login("owner@test").post("/sites/1/topic-model", data={"merge": "1", "task": [str(i) for i in self.ids]})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks WHERE merged_into IS NOT NULL"), 0)

    def test_dashboard_top_link_on_every_site(self):
        c = self.login("sup@test")
        self._save(c)
        self._save(c, title="סיכום שני")
        home = c.get("/sites/1?full=1").get_data(as_text=True)
        top = home[home.index('class="sumlink"'):]
        top = top[:top.index("</p>")]
        self.assertIn('href="/sites/1/summaries"', top)
        self.assertIn("2</b>", top)
        self.assertLess(home.index('class="sumlink"'), home.index('id="sum-h"'))  # above the list at the bottom
        a = self.login("admin@test")
        other = a.get("/sites/2?full=1").get_data(as_text=True)
        self.assertIn('href="/sites/2/summaries"', other)

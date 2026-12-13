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
        home = c.get("/sites/1").get_data(as_text=True)
        self.assertIn('id="sum-h"', home)
        self.assertIn("/sites/1/topic-model", home)
        self.assertIn(f"/sites/1/summaries/{row['id']}.pdf", home)

    def test_dashboard_shows_the_latest_ten(self):
        c = self.login("sup@test")
        for i in range(12):
            self._save(c, title=f"סיכום {i:02d}")
        home = c.get("/sites/1").get_data(as_text=True)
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
        split = h[h.index('id="split"'):h.index('id="none"')]
        self.assertNotRegex(split, r'name="task" value="\d+" checked')
        self.assertIn("/sites/1/topic-model", c.get("/sites/1/manage").get_data(as_text=True))
        self.assertIn("/sites/1/summaries", c.get("/sites/1/manage").get_data(as_text=True))

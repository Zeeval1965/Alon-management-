import unittest
from test_app import AppTestCase
import app as A


class HeaderSiteTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            self.other = A.db().execute("INSERT INTO sites(name) VALUES ('ורשה')").lastrowid
            A.db().commit()

    def _picker(self, html):
        at = html.index('class="switch"')
        return html[at:html.index("</select>", at)]

    def test_general_admin_page_names_no_site(self):
        c = self.login("admin@test")
        c.get(f"/sites/{self.other}", follow_redirects=True)
        picker = self._picker(c.get("/admin").get_data(as_text=True))
        self.assertIn('<option value="" selected disabled>כל האתרים · ניהול כללי</option>', picker)
        self.assertEqual(picker.count("selected"), 1)

    def test_general_mode_looks_different_from_a_site(self):
        c = self.login("admin@test")
        for url in ("/", "/admin", "/my-items"):
            html = c.get(url).get_data(as_text=True)
            self.assertIn('<header class="top gen">', html, url)
            self.assertIn("לא בתוך אתר", self._picker(html), url)
        html = c.get(f"/sites/{self.other}", follow_redirects=True).get_data(as_text=True)
        self.assertIn('<header class="top">', html)
        self.assertIn('<span class="lbl">בתוך אתר</span>', self._picker(html))
        self.assertIn('<header class="top">', self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True))

    def test_site_page_names_its_site(self):
        c = self.login("admin@test")
        picker = self._picker(c.get(f"/sites/{self.other}", follow_redirects=True).get_data(as_text=True))
        self.assertIn(f'<option value="{self.other}" selected>', picker)
        self.assertEqual(picker.count("selected"), 1)

    def test_administrator_goes_back_to_all_sites_from_the_picker(self):
        c = self.login("admin@test")
        picker = self._picker(c.get(f"/sites/{self.other}", follow_redirects=True).get_data(as_text=True))
        self.assertIn('<option value="all">כל האתרים · ניהול כללי</option>', picker)
        self.assertEqual(c.get("/switch-site?to=all").headers["Location"], "/")

    def test_all_sites_choice_is_for_the_administrator_only(self):
        with A.app.app_context():
            d = A.db()
            sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?, 'מפקח')", (self.other, sup))
            d.commit()
        c = self.login("sup@test")
        self.assertNotIn("כל האתרים", self._picker(c.get("/sites/1?full=1").get_data(as_text=True)))
        self.assertEqual(c.get("/switch-site?to=all").status_code, 403)


class AdminScreensFollowTheSiteTests(AppTestCase):
    """General admin screens that show one site's things open on the site last worked in, not the first site."""
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.other = d.execute("INSERT INTO sites(name) VALUES ('ורשה')").lastrowid
            d.execute("INSERT INTO admin_queue(site_id, reason, item_json, status) VALUES (1, 'סיבה', '{\"task\": \"שורת הלל\"}', 'פתוח')")
            d.execute("INSERT INTO admin_queue(site_id, reason, item_json, status) VALUES (?, 'סיבה', '{\"task\": \"שורת ורשה\"}', 'פתוח')", (self.other,))
            d.commit()
        self.c = self.login("admin@test")
        self.c.get(f"/sites/{self.other}", follow_redirects=True)

    def test_queue_shows_the_current_site_and_all_on_request(self):
        html = self.c.get("/admin/queue").get_data(as_text=True)
        self.assertIn("שורת ורשה", html)
        self.assertNotIn("שורת הלל", html)
        html = self.c.get("/admin/queue?site=all").get_data(as_text=True)
        self.assertIn("שורת הלל", html)

    def test_people_screens_never_take_the_site_visited_last(self):
        """Contacts import and roles sync apply to a site chosen on purpose, not to the site visited last."""
        for url in ("/roles/sync", "/contacts/import"):
            html = self.c.get(url).get_data(as_text=True)
            self.assertNotIn(f'<option value="{self.other}" selected>', html, url)
            self.assertNotIn('<option value="1" selected>', html, url)
            self.assertIn('<option value="" disabled selected>בחר אתר</option>', html, url)
        # the site's own link names its site
        html = self.c.get("/contacts/import?site_id=1").get_data(as_text=True)
        self.assertIn('<option value="1" selected>', html)

    def test_queue_rows_close_together_admin_only(self):
        with A.app.app_context():
            ids = [r[0] for r in A.db().execute("SELECT id FROM admin_queue ORDER BY id").fetchall()]
        self.assertEqual(self.login("sup@test").post("/admin/queue/bulk-close", data={"qid": ids}).status_code, 403)
        r = self.c.post("/admin/queue/bulk-close", data={"qid": [str(ids[0])], "site": "all"})
        self.assertIn("/admin/queue?site=all", r.headers["Location"])
        with A.app.app_context():
            st = dict(A.db().execute("SELECT id, status FROM admin_queue").fetchall())
        self.assertEqual(st[ids[0]], "נסגר: קיימת כמשימה")  # bulk is for rows already found as a task
        self.assertEqual(st[ids[1]], "פתוח")
        html = self.c.get("/admin/queue?site=all").get_data(as_text=True)
        self.assertIn("סקירה אחת-אחת", html)


if __name__ == "__main__":
    unittest.main()

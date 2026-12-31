"""Side menu: every item is reachable for the roles that see it, and each item matches its permission section.
Run from the app folder:  python3 -m unittest discover -s tests -p "test_navigation.py" """
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class MenuDefinitionTests(unittest.TestCase):
    def test_every_menu_item_matches_its_permission_section(self):
        for group, label, endpoint, section in A.SIDE_SITE_ITEMS:
            self.assertEqual(A.SECTION_OF.get(endpoint), section, f"{label} ({endpoint})")

    def test_no_duplicate_labels_or_endpoints(self):
        labels = [label for _, label, _, _ in A.SIDE_SITE_ITEMS]
        endpoints = [endpoint for _, _, endpoint, _ in A.SIDE_SITE_ITEMS]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual(len(endpoints), len(set(endpoints)))

    def test_app_hub_screens_are_not_open_to_site_roles(self):
        for _, items in A.APP_HUB:
            for label, endpoint, _, _ in items:
                self.assertNotIn(endpoint, A.SECTION_OF, label)

    def test_every_hub_endpoint_exists(self):
        for hub in (A.SITE_HUB, A.APP_HUB):
            for _, items in hub:
                for label, endpoint, _, _ in items:
                    self.assertIn(endpoint, A.app.view_functions, label)


class SupervisorMenuTests(AppTestCase):
    def test_supervisor_sees_and_opens_every_screen_in_its_groups(self):
        c = self.login("sup@test")
        for path in ("/sites/1?full=1", "/sites/1/decisions", "/sites/1/supervision", "/sites/1/progress",
                     "/sites/1/meetings", "/sites/1/equivalences", "/sites/1/progress-board",
                     "/sites/1/search", "/sites/1/contacts", "/sites/1/plans",
                     "/sites/1/print", "/sites/1/audit"):
            self.assertEqual(c.get(path).status_code, 200, path)
        html = c.get("/sites/1/updates").get_data(as_text=True)  # the updates page side bar holds the screens
        for label in ("החלטות", "פיקוח", "התקדמות", "צימודי מילים ונושאים", "לוח התקדמות"):
            self.assertIn(label, html)
        self.assertNotIn("בדיקת כללי משימות", c.get("/sites/1?full=1").get_data(as_text=True))  # management screens live on the hub
        hub = c.get("/sites/1/manage")
        self.assertEqual(hub.status_code, 200)
        html = hub.get_data(as_text=True)
        for label in ("קליטת פרוטוקולים", "כפילויות ואיחוד", "החלטות שנשארו", "לוח התקדמות לפי נושא"):
            self.assertIn(label, html)
        self.assertNotIn("ניהול כללי", html)  # the app-admin page is admin only
        self.assertEqual(c.get("/admin").status_code, 403)


class OwnerMenuTests(AppTestCase):
    def test_owner_does_not_see_or_open_supervisor_only_screens(self):
        c = self.login("owner@test")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("צימודי מילים ונושאים", html)
        self.assertNotIn("לוח מעקב נושאים", html)
        self.assertEqual(c.get("/sites/1/equivalences").status_code, 403)
        self.assertEqual(c.get("/sites/1/supervision").status_code, 403)


class AdminMenuTests(AppTestCase):
    def test_site_hub_holds_the_site_tools_and_app_hub_holds_the_app_tools(self):
        c = self.login("admin@test")
        site = c.get("/sites/1/manage").get_data(as_text=True)
        for label in ("כפילויות ואיחוד", "בדיקת Gmail של האתר", "הגדרות אתר"):  # the duplicate screens are its tabs
            self.assertIn(label, site)
        app_page = c.get("/admin").get_data(as_text=True)
        for label in ("יומן קליטה וסיכומי פרסום", "תור מנהל", "איחוד סוג פרוטוקול", "תיקון שיוכי תת-משימה", "ניהול אתר"):
            self.assertIn(label, app_page)
        self.assertEqual(c.get("/sites/1/task-hygiene").status_code, 200)

    def test_protocol_page_and_admin_page_stay_on_the_site_that_was_open(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            mid = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (?,'ביצוע','2025-09-14','published')",
                            (other,)).lastrowid
            d.commit()
        c = self.login("admin@test")
        html = c.get(f"/meetings/{mid}/view").get_data(as_text=True)
        self.assertIn(f'href="/sites/{other}/today">ראשי', html)
        self.assertIn(f'/sites/{other}/manage', html)

    def test_site_switch_is_remembered_for_the_next_sign_in(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?, 'יועצים')", (other, sup))
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("החלפת אתר", html)
        self.assertIn("הלל הזקן 14 · מפקח · ניהול", html)
        self.assertIn("אתר שני · יועצים", html)
        self.assertEqual(c.get(f"/switch-site?to={other}").headers["Location"], f"/sites/{other}")
        # more than one site: sign-in opens the site picker, which marks the site last worked on
        again = self.login("sup@test")
        r = again.post("/login", data={"email": "sup@test", "password": "pw"})
        self.assertEqual(r.headers["Location"], "/choose-site")
        pick = again.get("/choose-site").get_data(as_text=True)
        self.assertIn("אתר שני", pick)
        self.assertIn("האתר האחרון שבו עבדת", pick)
        self.assertEqual(self.login("owner@test").get(f"/switch-site?to={other}").status_code, 403)
        self.assertNotIn("החלפת אתר", self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True))

    def test_main_bar_is_trimmed(self):
        admin = self.login("admin@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn('href="/admin"', admin[admin.index('<nav class="side"'):admin.index("</header>")])
        self.assertNotIn("ייבוא אנשי קשר", admin)
        self.assertNotIn("כלי מנהל", admin)
        sup = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("ניהול כללי", sup)

    def test_dashboard_is_in_the_menu_only_inside_a_site(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?, 'מפקח')", (other, sup))
            d.commit()

        def bar(c, path):
            html = c.get(path).get_data(as_text=True)
            return html[html.index('<header class="top'):html.index("</header>")]
        admin, sup = self.login("admin@test"), self.login("sup@test")
        for c in (admin, sup):
            c.get("/sites/1?full=1")  # a site was open before
        for c, path in ((admin, "/"), (admin, "/admin"), (admin, "/my-items"), (sup, "/choose-site"), (sup, "/my-items")):
            self.assertNotIn(">ראשי<", bar(c, path), path)
        self.assertNotIn('<nav class="side"', bar(sup, "/choose-site"))  # no empty menu
        self.assertIn('href="/">כל האתרים', bar(admin, "/admin"))

    def test_all_sites_items_link_is_for_the_administrator_only(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            sup = d.execute("SELECT id FROM contacts WHERE email='sup@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?, 'מפקח')", (other, sup))
            d.commit()
        admin = self.login("admin@test")
        for path, shown in (("/", True), ("/admin", True), ("/my-items", True), ("/sites/1", False), ("/sites/1/today", False)):
            html = admin.get(path, follow_redirects=True).get_data(as_text=True)  # in the general mode only, never inside a site
            nav = html[html.index('<nav class="side"'):html.index("</header>")]
            for link in ('href="/my-items"', 'href="/admin"'):
                (self.assertIn if shown else self.assertNotIn)(link, nav, path)
        c = self.login("sup@test")
        for path in ("/sites/1", f"/sites/{other}", "/choose-site"):
            self.assertNotIn("הפריטים שלי מכל האתרים", c.get(path, follow_redirects=True).get_data(as_text=True), path)


if __name__ == "__main__":
    unittest.main()


class WarningsSearchTests(AppTestCase):
    def test_warnings_page_has_a_search_box_that_filters_rows(self):
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn('id="warn-q"', html)
        self.assertIn("warn-act", html)
        self.assertIn("getElementById('warn-q')", html)

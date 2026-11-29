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


class MenuDefinitionTests(unittest.TestCase):
    def test_every_menu_item_matches_its_permission_section(self):
        for group, label, endpoint, section in A.SIDE_SITE_ITEMS:
            self.assertEqual(A.SECTION_OF.get(endpoint), section, f"{label} ({endpoint})")

    def test_no_duplicate_labels_or_endpoints(self):
        labels = [label for _, label, _, _ in A.SIDE_SITE_ITEMS]
        endpoints = [endpoint for _, _, endpoint, _ in A.SIDE_SITE_ITEMS]
        self.assertEqual(len(labels), len(set(labels)))
        self.assertEqual(len(endpoints), len(set(endpoints)))

    def test_admin_site_tools_are_not_open_to_other_roles(self):
        for _, endpoint in A.ADMIN_SITE_TOOLS:
            self.assertNotIn(endpoint, A.SECTION_OF, endpoint)


class SupervisorMenuTests(AppTestCase):
    def test_supervisor_sees_and_opens_every_screen_in_its_groups(self):
        c = self.login("sup@test")
        for path in ("/sites/1", "/sites/1/decisions", "/sites/1/supervision", "/sites/1/progress",
                     "/sites/1/meetings", "/sites/1/equivalences", "/sites/1/progress-board",
                     "/sites/1/search", "/sites/1/contacts", "/sites/1/plans",
                     "/sites/1/print", "/sites/1/audit"):
            self.assertEqual(c.get(path).status_code, 200, path)
        html = c.get("/sites/1/updates").get_data(as_text=True)  # the updates page side bar holds the screens
        for label in ("החלטות", "פיקוח", "התקדמות", "צימודי מילים ונושאים", "לוח התקדמות"):
            self.assertIn(label, html)
        self.assertNotIn("בדיקת כללי משימות", c.get("/sites/1").get_data(as_text=True))  # admin tools stay out of a supervisor's menu


class OwnerMenuTests(AppTestCase):
    def test_owner_does_not_see_or_open_supervisor_only_screens(self):
        c = self.login("owner@test")
        html = c.get("/sites/1").get_data(as_text=True)
        self.assertNotIn("צימודי מילים ונושאים", html)
        self.assertNotIn("לוח מעקב נושאים", html)
        self.assertEqual(c.get("/sites/1/equivalences").status_code, 403)
        self.assertEqual(c.get("/sites/1/supervision").status_code, 403)


class AdminMenuTests(AppTestCase):
    def test_admin_sees_site_tools_group(self):
        c = self.login("admin@test")
        html = c.get("/sites/1").get_data(as_text=True)
        for label in ("כלי מנהל", "בדיקת כללי משימות", "בדיקת המשכיות", "תור מנהל", "בדיקת Gmail"):
            self.assertIn(label, html)
        self.assertEqual(c.get("/sites/1/task-hygiene").status_code, 200)


if __name__ == "__main__":
    unittest.main()


class WarningsSearchTests(AppTestCase):
    def test_warnings_page_has_a_search_box_that_filters_rows(self):
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn('id="warn-q"', html)
        self.assertIn("warn-act", html)
        self.assertIn("getElementById('warn-q')", html)

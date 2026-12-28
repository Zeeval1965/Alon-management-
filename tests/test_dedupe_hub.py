"""'כפילויות ואיחוד': the screens that find tasks recorded more than once are tabs of one screen, with one
entry on the site management page."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False

TAB_PATHS = ["/sites/1/same-items", "/sites/1/duplicates", "/sites/1/repeat-duplicates", "/sites/1/continuity", "/sites/1/equivalences"]


class DedupeHubTests(AppTestCase):
    def get(self, who, path):
        return self.login(who).get(path)

    def test_manage_page_has_one_entry_for_all(self):
        html = self.get("admin@test", "/sites/1/manage").get_data(as_text=True)
        self.assertIn("כפילויות ואיחוד", html)
        for old in ("משימה שחזרה ונרשמה פעמיים", "בדיקת המשכיות", "בדיקת כללי משימות ואיחוד"):
            self.assertNotIn(old, html)

    def test_every_tab_screen_shows_the_tabs_and_marks_its_own(self):
        c = self.login("admin@test")
        for path in TAB_PATHS + ["/sites/1/task-hygiene"]:
            html = c.get(path).get_data(as_text=True)
            self.assertIn('class="dtabs"', html, path)
            row = html[html.index('class="dtabs"'):html.index("</nav>", html.index('class="dtabs"'))]
            self.assertEqual(row.count('aria-current="page"'), 1, path)
            self.assertIn(f'href="{path}" aria-current="page"', html, path)

    def test_continuity_settings_belong_to_the_continuity_tab(self):
        html = self.get("admin@test", "/sites/1/continuity/tune").get_data(as_text=True)
        self.assertIn('href="/sites/1/continuity" aria-current="page"', html)

    def test_hub_opens_the_first_tab_with_something_to_decide(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO equivalences(site_id, kind, variant, canonical) VALUES (1,'topic','חשמל ','חשמל')")
            A.db().commit()
        r = self.get("admin@test", "/sites/1/dedupe")
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r.headers["Location"].endswith("/sites/1/equivalences"))

    def test_hub_opens_the_first_tab_when_nothing_waits(self):
        r = self.get("admin@test", "/sites/1/dedupe")
        self.assertTrue(r.headers["Location"].endswith("/sites/1/same-items"))

    def test_supervisor_sees_only_the_tabs_they_may_open(self):
        html = self.get("sup@test", "/sites/1/duplicates").get_data(as_text=True)
        self.assertIn('class="dtabs"', html)
        self.assertNotIn("/sites/1/task-hygiene", html)  # administrator only

    def test_owner_may_not_open_the_hub(self):
        self.assertEqual(self.get("owner@test", "/sites/1/dedupe").status_code, 403)

    def test_embedded_tab_has_no_tab_row(self):
        html = self.get("admin@test", "/sites/1/duplicates?embed=1").get_data(as_text=True)
        self.assertNotIn('class="dtabs"', html)


if __name__ == "__main__":
    unittest.main()

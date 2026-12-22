"""Phone tap targets and no 'back' links that repeat the breadcrumbs."""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False


class SmallUiTests(AppTestCase):
    def test_no_back_links_beside_the_breadcrumbs(self):
        c = self.login("admin@test")
        self.assertNotIn("חזרה ללוח הבקרה", c.get("/sites/1/plans").get_data(as_text=True))
        self.assertNotIn("חזרה לניהול האתר", c.get("/sites/1/repeat-duplicates").get_data(as_text=True))

    def test_phone_rules_cover_card_actions_chips_and_checkboxes(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'1','חשמל','בדיקת לוח','פתוחה')")
            A.db().commit()
        html = self.login("admin@test").get("/sites/1/search?q=לוח&kind=הכל").get_data(as_text=True)
        self.assertIn('<div class="acts">', html)
        for rule in (".acts a{", "main .chips a,main .slinks a{min-height:44px}", "input[type=checkbox],input[type=radio]{width:24px;height:24px"):
            self.assertIn(rule, html)


if __name__ == "__main__":
    unittest.main()

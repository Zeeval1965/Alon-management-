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
        c.get(f"/sites/{self.other}")
        picker = self._picker(c.get("/admin").get_data(as_text=True))
        self.assertIn('<option value="" selected disabled>כל האתרים · ניהול כללי</option>', picker)
        self.assertEqual(picker.count("selected"), 1)

    def test_site_page_names_its_site(self):
        c = self.login("admin@test")
        picker = self._picker(c.get(f"/sites/{self.other}").get_data(as_text=True))
        self.assertNotIn("כל האתרים · ניהול כללי", picker)
        self.assertIn(f'<option value="{self.other}" selected>', picker)


if __name__ == "__main__":
    unittest.main()

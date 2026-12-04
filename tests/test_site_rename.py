"""Admin can rename a project; others cannot; names must be unique and non-empty."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class SiteRenameTests(AppTestCase):
    def _name(self, site_id=1):
        with A.app.app_context():
            return A.db().execute("SELECT name FROM sites WHERE id=?", (site_id,)).fetchone()[0]

    def test_admin_renames_project(self):
        c = self.login("admin@test")
        r = c.post("/admin/sites/1/rename", data={"name": "קבוצת הכרם"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self._name(), "קבוצת הכרם")

    def test_non_admin_cannot_rename(self):
        c = self.login("sup@test")
        self.assertEqual(c.post("/admin/sites/1/rename", data={"name": "x"}).status_code, 403)
        self.assertNotEqual(self._name(), "x")

    def test_duplicate_or_empty_name_is_refused(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אתר אחר')")
            A.db().commit()
        c = self.login("admin@test")
        before = self._name()
        c.post("/admin/sites/1/rename", data={"name": "אתר אחר"})
        c.post("/admin/sites/1/rename", data={"name": "   "})
        self.assertEqual(self._name(), before)

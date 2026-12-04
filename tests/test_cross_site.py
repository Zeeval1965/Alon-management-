"""Cross-site permissions: a supervisor changes only people within their own sites, and adds roles only on
their own site. Run from the app folder:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py
from werkzeug.security import generate_password_hash  # noqa: E402


class CrossSiteTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר ב')")            # site 2
            sup2 = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash) VALUES "
                             "('sup2@test','sup2','',?)", (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'מפקח')", (sup2,))
            only2 = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('only2@test','o2','')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'יועצים')", (only2,))
            d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('lone@test','lone','')")
            d.commit()

    def cid(self, email):
        return self.db_val("SELECT id FROM contacts WHERE email=?", (email,))

    def test_supervisor_cannot_edit_a_person_of_another_site(self):
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/contacts/{self.cid('only2@test')}/edit").status_code, 403)
        self.assertEqual(c.post(f"/contacts/{self.cid('only2@test')}/edit", data={"first_name": "x"}).status_code, 403)
        self.assertEqual(self.db_val("SELECT first_name FROM contacts WHERE email='only2@test'"), "o2")

    def test_supervisor_edits_a_person_of_own_site(self):
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/contacts/{self.cid('cons@test')}/edit").status_code, 200)

    def test_shared_person_is_editable_by_administrator_only(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'יועצים')",
                           (self.cid("cons@test"),))
            A.db().commit()
        self.assertEqual(self.login("sup@test").get(f"/contacts/{self.cid('cons@test')}/edit").status_code, 403)
        self.assertEqual(self.login("sup2@test").get(f"/contacts/{self.cid('cons@test')}/edit").status_code, 403)
        self.assertEqual(self.login("admin@test").get(f"/contacts/{self.cid('cons@test')}/edit").status_code, 200)

    def test_supervisor_cannot_add_role_on_another_site(self):
        c = self.login("sup@test")
        r = c.post(f"/contacts/{self.cid('cons@test')}/roles/add", data={"site_id": 2, "site_role": "יועצים"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships WHERE contact_id=? AND site_id=2",
                                     (self.cid("cons@test"),)), 0)

    def test_supervisor_cannot_pull_a_person_of_another_site_into_own_site(self):
        c = self.login("sup@test")
        r = c.post(f"/contacts/{self.cid('only2@test')}/roles/add", data={"site_id": 1, "site_role": "יועצים"})
        self.assertEqual(r.status_code, 403)

    def test_supervisor_adds_unattached_person_to_own_site(self):
        c = self.login("sup@test")
        r = c.post(f"/contacts/{self.cid('lone@test')}/roles/add", data={"site_id": 1, "site_role": "יועצים"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships WHERE contact_id=? AND site_id=1",
                                     (self.cid("lone@test"),)), 1)

    def test_supervisor_cannot_import_into_another_site(self):
        c = self.login("sup@test")
        self.assertEqual(c.post("/contacts/import/preview", data={"site_id": 2}).status_code, 403)
        self.assertEqual(c.post("/contacts/import/confirm", data={"site_id": 2, "token": "x"}).status_code, 403)

    def test_supervisor_detaches_a_person_from_own_site_only(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'יועצים')",
                           (self.cid("cons@test"),))
            A.db().commit()
        r = self.login("sup@test").post(f"/sites/1/contacts/{self.cid('cons@test')}/detach")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships WHERE contact_id=? AND site_id=1",
                                     (self.cid("cons@test"),)), 0)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships WHERE contact_id=? AND site_id=2",
                                     (self.cid("cons@test"),)), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM contacts WHERE email='cons@test'"), 1)

    def test_supervisor_cannot_detach_from_another_site(self):
        r = self.login("sup@test").post(f"/sites/2/contacts/{self.cid('only2@test')}/detach")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships WHERE contact_id=? AND site_id=2",
                                     (self.cid("only2@test"),)), 1)

    def test_contact_card_hides_a_person_of_another_site(self):
        c = self.login("sup@test")
        self.assertEqual(c.get(f"/sites/1/contacts/{self.cid('only2@test')}").status_code, 404)
        self.assertEqual(c.get(f"/sites/1/contacts/{self.cid('cons@test')}").status_code, 200)

    def test_site_contact_list_offers_edit_only_for_own_people(self):
        html = self.login("sup@test").get("/sites/1/contacts").get_data(as_text=True)
        self.assertIn(f"/contacts/{self.cid('cons@test')}/edit", html)
        self.assertNotIn(f"/contacts/{self.cid('only2@test')}/edit", html)


if __name__ == "__main__":
    unittest.main()

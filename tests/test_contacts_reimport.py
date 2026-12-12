"""Importing the contacts file again merges with what is there: people added from protocols by name only get
their email and keep their tasks and names, and are not removed by a full list."""
import io
import re

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class ReimportTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            self.meir = A.add_site_contact(1, "מאיר", "קלימי", "", "קבלן")
            self.gil = A.add_site_contact(1, "אורנן", "גיל", "", "יועצים")
            A.db().execute("INSERT INTO contact_aliases(site_id, alias, contact_id) VALUES (1, 'גיל', ?)", (self.gil,))
            self.salah = A.add_site_contact(1, "סאלח", "", "", "קבלן")
            self.other = A.add_site_contact(1, "פלוני", "", "", "קבלן")
            tid = A.db().execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) "
                                 "VALUES (1, 'x#1', 'משימה', 'מאיר קלימי', 'פתוחה')").lastrowid
            A.db().execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?, ?)", (tid, self.meir))
            A.db().commit()

    def _file(self):
        import openpyxl
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in (["שם פרטי", "שם משפחה", 'דוא"ל', "תפקיד"], ["מאיר", "קלימי", "meir@slc.test", "קבלן"],
                  ["גיל", "אורנן", "gil@x.test", "יועצים"], ["סאלח", "", "saleh@slc.test", "קבלן"]):
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _preview(self, replace=False):
        c = self.login("admin@test")
        data = {"site_id": "1", "file": (io.BytesIO(self._file()), "c.xlsx")}
        if replace:
            data["replace"] = "1"
        html = c.post("/contacts/import/preview", data=data, content_type="multipart/form-data").get_data(as_text=True)
        return c, html, re.search(r'name="token" value="([0-9a-f]{32})"', html).group(1)

    def test_people_added_by_name_get_their_email_and_keep_tasks(self):
        c, html, token = self._preview()
        self.assertIn("מקבל דוא", html)
        c.post("/contacts/import/confirm", data={"token": token, "site_id": "1", "include_0": "on", "include_1": "on", "include_2": "on"})
        self.assertEqual(self.meir, self.db_val("SELECT id FROM contacts WHERE email='meir@slc.test'"))
        self.assertEqual(self.gil, self.db_val("SELECT id FROM contacts WHERE email='gil@x.test'"))  # names the other way round
        self.assertEqual(self.salah, self.db_val("SELECT id FROM contacts WHERE email='saleh@slc.test'"))
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM contacts WHERE first_name='מאיר'"))
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM task_assignments WHERE contact_id=?", (self.meir,)))
        self.assertEqual(self.gil, self.db_val("SELECT contact_id FROM contact_aliases WHERE alias='גיל'"))

    def test_existing_email_absorbs_the_name_only_duplicate(self):
        with A.app.app_context():
            real = A.db().execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('meir@slc.test', 'מאיר', 'ק')").lastrowid
            A.db().commit()
        c, html, token = self._preview()
        c.post("/contacts/import/confirm", data={"token": token, "site_id": "1", "include_0": "on"})
        self.assertIsNone(self.db_val("SELECT id FROM contacts WHERE id=?", (self.meir,)))
        self.assertEqual(1, self.db_val("SELECT COUNT(*) FROM task_assignments WHERE contact_id=?", (real,)))
        self.assertIsNotNone(self.db_val("SELECT 1 FROM memberships WHERE site_id=1 AND contact_id=?", (real,)))

    def test_full_list_does_not_preselect_people_without_email(self):
        c, html, token = self._preview(replace=True)
        self.assertNotIn(f'value="{self.meir}" checked', html)  # in the file by name: not listed at all
        self.assertIn(f'value="{self.other}"', html)
        self.assertNotIn(f'value="{self.other}" checked', html)
        self.assertIn("לא מסומן להסרה", html)


class UpdateTests(AppTestCase):
    def test_newer_file_updates_phone_and_org_keeps_name_and_blank_cells(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO contacts(email, first_name, last_name, org, phone, address) "
                           "VALUES ('u@x.test', 'אורנן', 'גיל', 'ישן', '111', 'רחוב')")
            A.import_rows([{"email": "u@x.test", "first": "גיל", "last": "אורנן", "org": "חדש", "phone": "222", "address": ""}])
            r = A.db().execute("SELECT * FROM contacts WHERE email='u@x.test'").fetchone()
        self.assertEqual(("אורנן", "גיל", "חדש", "222", "רחוב"), (r["first_name"], r["last_name"], r["org"], r["phone"], r["address"]))

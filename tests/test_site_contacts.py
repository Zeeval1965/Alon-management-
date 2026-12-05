"""Each site keeps its own people: sign-in with several sites opens a picker, a full contacts file
for a site removes from that site (only) whoever is not in it, and choice lists name the organization."""
import io

from openpyxl import Workbook

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def xlsx(rows):
    wb = Workbook()
    ws = wb.active
    ws.append(["דוא\"ל", "שם פרטי", "שם משפחה", "תפקיד", "ארגון"])
    for r in rows:
        ws.append(r)
    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out


class SitePickerTests(AppTestCase):
    def test_one_site_goes_straight_in(self):
        r = self.login("owner@test").post("/login", data={"email": "owner@test", "password": "pw"})
        self.assertEqual(r.headers["Location"], "/sites/1")

    def test_several_sites_open_the_picker(self):
        with A.app.app_context():
            d = A.db()
            other = d.execute("INSERT INTO sites(name) VALUES ('בית כנסת')").lastrowid
            owner = d.execute("SELECT id FROM contacts WHERE email='owner@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'יועצים')", (other, owner))
            d.commit()
        c = self.login("owner@test")
        r = c.post("/login", data={"email": "owner@test", "password": "pw"})
        self.assertEqual(r.headers["Location"], "/choose-site")
        html = c.get("/choose-site").get_data(as_text=True)
        self.assertIn("בית כנסת", html)
        self.assertIn("הלל הזקן 14", html)
        self.assertIn(f"/switch-site?to={other}", html)


class SiteContactListTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.other = d.execute("INSERT INTO sites(name) VALUES ('בית כנסת')").lastrowid
            self.old = d.execute("INSERT INTO contacts(email, first_name, last_name, org) VALUES "
                                 "('old@test','ותיק','מאתר אחר','חברה ישנה')").lastrowid
            for site in (1, self.other):
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'יועצים')", (site, self.old))
            d.commit()

    def _upload(self, c, replace):
        data = {"site_id": "1", "file": (xlsx([["cons@test", "יועץ", "נוכחי", "יועצים", "משרד"]]), "list.xlsx")}
        if replace:
            data["replace"] = "1"
        return c.post("/contacts/import/preview", data=data, content_type="multipart/form-data")

    def test_full_list_shows_who_leaves_and_removes_only_from_this_site(self):
        c = self.login("sup@test")
        html = self._upload(c, True).get_data(as_text=True)
        self.assertIn("יוסרו מהאתר", html)
        self.assertIn("ותיק", html)
        self.assertNotIn('value="1" checked aria-label="הסרת admin', html)  # the administrator is never listed
        token = html.split('name="token" value="')[1].split('"')[0]
        c.post("/contacts/import/confirm", data={"token": token, "site_id": "1", "include_0": "on", "remove": [str(self.old)]})
        self.assertIsNone(self.db_one("SELECT 1 FROM memberships WHERE site_id=1 AND contact_id=?", (self.old,)))
        self.assertIsNotNone(self.db_one("SELECT 1 FROM memberships WHERE site_id=? AND contact_id=?", (self.other, self.old)))
        self.assertIsNotNone(self.db_one("SELECT 1 FROM contacts WHERE id=?", (self.old,)))

    def test_without_the_full_list_option_nobody_leaves(self):
        html = self._upload(self.login("sup@test"), False).get_data(as_text=True)
        self.assertNotIn("יוסרו מהאתר", html)

    def test_choice_lists_name_the_organization(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'U1','חשמל','משימה','פתוחה')")
            A.db().commit()
        html = self.login("sup@test").get("/sites/1/warnings").get_data(as_text=True)
        self.assertIn("ותיק מאתר אחר · חברה ישנה · יועצים", html)


class QuickStatusTests(AppTestCase):
    def test_protocol_view_has_one_list_per_row_and_the_name_comes_from_the_login(self):
        with A.app.app_context():
            d = A.db()
            m = d.execute("INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (1,'ביצוע','published','2026-08-18')").lastrowid
            t = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1,'Q1','חשמל','משימה','פתוחה')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text) VALUES (?,?,'1','חשמל','משימה')", (t, m))
            d.commit()
        c = self.login("sup@test")
        html = c.get(f"/meetings/{m}/view").get_data(as_text=True)
        self.assertIn('class="qstat"', html)
        self.assertNotIn('placeholder="מי טיפל"', html)
        c.post(f"/tasks/{t}/status", data={"status": "בטיפול"})
        self.assertEqual(self.db_val("SELECT handled_by FROM task_status_log WHERE task_id=?", (t,)), "sup@test")

"""Fixed roles (PR 6): the developer's project manager sees and approves like the supervisor, on their own
sites only; the contractor's project manager and the foreman see like the contractor; professions are
consultants; free-text role names move to fixed roles only after the administrator approves the preview."""
from unittest import mock

from werkzeug.security import generate_password_hash

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class FixedRoleNameTests(AppTestCase):
    def test_names(self):
        with A.app.app_context():
            self.assertEqual(A.fixed_role("אדריכלית"), ("יועצים", False))
            self.assertEqual(A.fixed_role("יועץ חשמל"), ("יועצים", False))
            self.assertEqual(A.fixed_role("מנהלת עבודה"), (A.FOREMAN, False))
            self.assertEqual(A.fixed_role("מנהל פרויקט מטעם הקבלן"), (A.PM_CON, False))
            self.assertEqual(A.fixed_role("מנהל פרויקט מטעם היזם"), (A.PM_DEV, False))
            self.assertEqual(A.fixed_role("מנהל האתר"), (A.PM_DEV, False))
            self.assertEqual(A.fixed_role("מנהל פרויקט"), (A.PM_DEV, True))
            self.assertEqual(A.fixed_role("מפקח"), (None, False))
            self.assertEqual(A.fixed_role("חברת ניקיון"), (None, False))
            self.assertEqual(A._site_role_of("יועץ קרקע"), "יועצים")
            self.assertEqual(A._site_role_of("מנהל פרויקט"), "מנהל פרויקט")  # side unknown: left for the administrator

    def test_contractor_reads_decisions(self):
        self.assertIn("decisions", A.ROLE_READ["קבלן"])
        self.assertEqual(A.ROLE_READ[A.PM_CON], A.ROLE_READ["קבלן"] | {"protocols", "supervision"})
        self.assertEqual(A.ROLE_READ[A.FOREMAN], A.ROLE_READ["קבלן"])


class ProjectManagerSiteOnlyTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            cid = d.execute("INSERT INTO contacts(email, first_name, password_hash) VALUES ('pm@test','דני',?)",
                            (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (cid, A.PM_DEV))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2,?,'יזם')", (cid,))
            d.commit()
            self.pm = d.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone()

    def test_views_only_for_now_on_every_site(self):
        # for now only the supervisor edits: the developer's project manager views and reads reports
        with A.app.test_request_context():
            self.assertFalse(A.can_approve_protocols(self.pm, 1))
            self.assertFalse(A.is_task_manager(self.pm, 1))
            self.assertFalse(A.is_task_manager(self.pm, 1))
            self.assertIn("protocols", A.role_sections(A.PM_DEV, site_id=1))
            self.assertFalse(A.can_approve_protocols(self.pm, 2))
            self.assertFalse(A.is_task_manager(self.pm, 2))
            self.assertFalse(A.is_task_manager(self.pm, 2))

    def test_sees_what_the_supervisor_sees(self):
        with A.app.test_request_context():
            see = A.role_caps.SEE_CAPS
            self.assertEqual(A.role_caps.caps_of(A.PM_DEV) & see, A.role_caps.caps_of("מפקח") & see)
            self.assertEqual(A.role_caps.caps_of(A.PM_DEV) - see, {"comment", "plans_upload"})
        c = self.login("pm@test")
        for path in ("today", "payments", "plan-vs-paid", "building-map", "supervisor-board", "contacts", "next-meeting", "summaries"):
            r = c.get(f"/sites/1/{path}", follow_redirects=True)
            self.assertEqual(r.status_code, 200, path)
        self.assertIn('id="week-h"', c.get("/sites/1?full=1").get_data(as_text=True))
        with A.app.test_request_context():
            files = {"קבלן": {"decisions": [{"id": 1, "contacts": [], "orgs": [], "roles": []}], "info": [], "docs": [], "roles": {}}}
            with mock.patch.object(A, "recipient_files", return_value=files):
                self.assertEqual(A._index_files(1, self.pm), files)  # the whole index, not only their own
                self.assertEqual(A._index_files(2, self.pm), {})
        self.assertEqual(c.post("/sites/1/payments", data={}).status_code, 403)
        self.assertEqual(c.post("/sites/1/building-map", data={}).status_code, 403)
        self.assertEqual(c.get("/sites/2/payments").status_code, 403)

    def test_pages(self):
        c = self.login("pm@test")
        self.assertEqual(c.get("/sites/1?full=1").status_code, 200)
        self.assertEqual(c.get("/sites/1/protocol-desk").status_code, 403)
        self.assertEqual(c.get("/sites/2/protocol-desk").status_code, 403)


class RoleMapPageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            self.ids = {}
            for email, first, site, role in [("arch@x", "רינה", 1, "אדריכלית"), ("pm@x", "דני", 1, "מנהל פרויקט"),
                                             ("fm@x", "יוסי", 2, "מנהל עבודות"), ("el@x", "משה", 2, "יועץ חשמל")]:
                cid = d.execute("INSERT INTO contacts(email, first_name) VALUES (?,?)", (email, first)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,?)", (site, cid, role))
                self.ids[email] = d.execute("SELECT id FROM memberships WHERE contact_id=?", (cid,)).fetchone()[0]
            d.commit()

    def test_preview_lists_all_sites_and_changes_nothing(self):
        h = self.login("admin@test").get("/admin/role-map").get_data(as_text=True)
        for name in ("רינה", "דני", "יוסי", "משה", "בית העמודים", "לא כתוב מטעם מי"):
            self.assertIn(name, h)
        self.assertEqual(self.db_val("SELECT site_role FROM memberships WHERE id=?", (self.ids["arch@x"],)), "אדריכלית")

    def test_only_admin(self):
        self.assertEqual(self.login("sup@test").get("/admin/role-map").status_code, 403)

    def test_approve_marked_rows_only(self):
        c = self.login("admin@test")
        c.post("/admin/role-map", data={"pick": [self.ids["arch@x"], self.ids["pm@x"], self.ids["fm@x"]],
                                        f"to_{self.ids['pm@x']}": A.PM_CON})
        role = lambda e: self.db_val("SELECT site_role FROM memberships WHERE id=?", (self.ids[e],))
        self.assertEqual(role("arch@x"), "יועצים")
        self.assertEqual(role("pm@x"), A.PM_CON)
        self.assertEqual(role("fm@x"), A.FOREMAN)
        self.assertEqual(role("el@x"), "יועץ חשמל")  # not marked: unchanged
        self.assertEqual(self.db_val("SELECT role FROM contacts WHERE email='arch@x'"), "אדריכלית")
        self.assertIsNotNone(self.db_val("SELECT 1 FROM audit_log WHERE action='שינוי תפקיד'"))


class RolesFromContactsListTests(AppTestCase):
    """The roles proposed come from the contacts list: the role on each person's card."""

    def test_names_from_the_contacts_file(self):
        cases = {'מנה"פ קבלן': A.PM_CON, "מהנדס ביצוע - שגרוואי": "קבלן", "מהנדסת ביצוע": "קבלן",
                 "שינוי דיירים": "קבלן", "פיתוח": "יועצים", "תיאום מערכות": "יועצים", "מנהל בים": "יועצים",
                 "פיקוח": "מפקח", "קבלן פיתוח": None, "מנהלה": None}
        for name, want in cases.items():
            self.assertEqual(A.fixed_role(name)[0], want, name)
        self.assertEqual(A.fixed_role('מנה"פ'), (A.PM_DEV, True))
        self.assertEqual(A._site_role_of("פיקוח"), "פיקוח")  # an import never makes a supervisor

    def test_plan_uses_the_card_role_and_never_premarks_a_supervisor(self):
        with A.app.app_context():
            d = A.db()
            rows = {}
            for email, first, site_role, card in [("a@x", "סאלח", "יועצים", 'מנה"פ קבלן'),
                                                  ("b@x", "זאב", "פיקוח", "פיקוח"),
                                                  ("c@x", "ארי", "קבלן", "קבלן")]:
                cid = d.execute("INSERT INTO contacts(email, first_name, role) VALUES (?,?,?)", (email, first, card)).lastrowid
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (cid, site_role))
                rows[first] = cid
            d.commit()
        h = self.login("admin@test").get("/admin/role-map").get_data(as_text=True)
        self.assertIn("סאלח", h)
        self.assertIn("בכרטיס: מנה\"פ קבלן", h.replace("&#34;", '"').replace("&quot;", '"'))
        self.assertIn("נותן הרשאת עריכה", h)
        self.assertNotIn("ארי", h)  # nothing to change
        with A.app.app_context():
            plan = {p["name"]: p for p in A.role_map_plan()}
        self.assertEqual(plan["סאלח"]["to"], A.PM_CON)
        self.assertEqual(plan["זאב"]["to"], "מפקח")
        self.assertTrue(plan["זאב"]["edit"])

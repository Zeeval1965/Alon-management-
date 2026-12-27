"""After the screen-by-screen review: identical wording continues its task (and old copies can be joined),
nobody is shown a button or link they cannot use, refusals are a Hebrew page, guests leave nothing behind,
every form field has a name for screen readers, and the older pages read right to left."""
import datetime as dt
import re

from test_app import AppTestCase
from test_stage_b import StageBCase, row
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

FLOOR = "חשמל: לבצע בדיקה והשלמת עבודות בקומה {} לפי התוכנית המאושרת"


class RepeatMatchingTests(StageBCase):
    def test_identical_wording_continues_the_task_even_with_similar_ones(self):
        self.publish([row(str(i), FLOOR.format(i), "02.11.26", topic="חשמל") for i in (1, 9, 17)], "2026-11-02")
        self.publish([row(str(i), FLOOR.format(i), "16.11.26", topic="חשמל") for i in (1, 9, 17)], "2026-11-16")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM tasks"), 3)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)

    def _old_copy(self):
        """The state the earlier rule left behind: a copy recorded as a sub-task, the original waiting for closure."""
        self.publish([row("1", FLOOR.format(1), "02.11.26")], "2026-11-02")
        orig = self.task(FLOOR.format(1))["id"]
        with A.app.app_context():
            d = A.db()
            cur = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, parent_task_id) "
                            "VALUES (1, '16.11.26#1', 'חשמל', ?, 'פתוחה', ?)", (FLOOR.format(1), orig))
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id) VALUES (?, 1)", (orig,))
            d.execute("INSERT INTO task_comments(task_id, text) VALUES (?, 'הערה ישנה')", (orig,))
            d.commit()
            return orig, cur.lastrowid

    def test_cleanup_screen_joins_the_copy_with_its_original(self):
        orig, copy = self._old_copy()
        c = self.login("sup@test")
        page = c.get("/sites/1/repeat-duplicates").get_data(as_text=True)
        self.assertIn("ממתינה לסגירה", page)
        c.post("/sites/1/repeat-duplicates", data={"pair": f"{orig}-{copy}"})
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (orig,)), "בוטלה")
        self.assertIsNone(self.db_val("SELECT parent_task_id FROM tasks WHERE id=?", (copy,)))
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_closure_pending"), 0)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM task_comments WHERE task_id=?", (copy,)), 1)
        self.assertIn("אין משימות כאלה", c.get("/sites/1/repeat-duplicates").get_data(as_text=True))

    def test_cleanup_screen_is_for_managers_only(self):
        self._old_copy()
        self.assertEqual(self.login("owner@test").get("/sites/1/repeat-duplicates").status_code, 403)


class HiddenWhenNotAllowedTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'T1', 'חשמל', 'משימה לבדיקה', 'פתוחה')")
            d.execute("INSERT INTO task_closure_pending(task_id, meeting_id) VALUES (1, NULL)")
            d.commit()

    def _links_and_forms(self, html):
        return set(re.findall(r'href="(/[^"]*)"', html)), set(re.findall(r'<form[^>]*action="(/[^"]*)"', html))

    def test_owner_sees_no_management_links_or_closure_buttons(self):
        c = self.login("owner@test")
        html = c.get("/sites/1/manage").get_data(as_text=True)
        links, forms = self._links_and_forms(html)
        self.assertNotIn("/sites/1/warnings", links)
        self.assertNotIn("/sites/1/schedule", forms)
        self.assertNotIn("הגדרות אתר", html)
        for path in links:
            self.assertNotEqual(c.get(path).status_code, 403, path)

    def test_supervisor_keeps_management_links_and_settings(self):
        c = self.login("sup@test")
        html = c.get("/sites/1/manage").get_data(as_text=True)
        links, forms = self._links_and_forms(html)
        self.assertIn("/sites/1/inbox", links)  # closures are decided with what's left; the old warnings page is off the menu
        self.assertIn("/sites/1/schedule", forms)
        self.assertIn('/tasks/1/closure/approve', c.get("/sites/1/warnings").get_data(as_text=True))

    def test_owner_cannot_open_the_closure_page(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/warnings").status_code, 403)

    def test_refusal_and_missing_pages_are_hebrew(self):
        c = self.login("owner@test")
        r = c.get("/sites/1/warnings")
        self.assertIn('dir="rtl"', r.get_data(as_text=True))
        self.assertIn("אין הרשאה", r.get_data(as_text=True))
        self.assertIn("מי שרשאי: מפקח, מנהל האפליקציה.", r.get_data(as_text=True))
        r = c.get("/no/such/page")
        self.assertEqual(r.status_code, 404)
        self.assertIn("הדף לא נמצא", r.get_data(as_text=True))
        r = c.get("/sites/1/warnings", headers={"X-Requested-With": "fetch"})
        self.assertEqual(r.get_json()["ok"], False)

    def test_site_list_sends_a_non_admin_home(self):
        r = self.login("owner@test").get("/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/sites/1", r.headers["Location"])


class GuestTests(AppTestCase):
    def _guest_link(self):
        html = self.login("admin@test").post("/sites/1/guest-link").get_data(as_text=True)
        return re.search(r"/guest/([\w-]+)", html).group(1)

    def test_expired_guests_are_removed(self):
        self._guest_link()
        with A.app.app_context():
            A.db().execute("UPDATE contacts SET expires_at='2000-01-01T00:00' WHERE is_guest=1")
            A.db().commit()
        self._guest_link()  # a new link clears the expired one
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM contacts WHERE is_guest=1"), 1)
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM memberships m JOIN contacts c ON c.id=m.contact_id "
                                     "WHERE c.is_guest=1"), 1)

    def test_guest_is_not_listed_among_contacts(self):
        self._guest_link()
        html = self.login("sup@test").get("/sites/1/contacts").get_data(as_text=True)
        self.assertNotIn("אורח", html)

    def test_guest_sees_only_what_it_may_use(self):
        token = self._guest_link()
        g = A.app.test_client()
        g.get(f"/guest/{token}")
        html = g.get("/sites/1/manage").get_data(as_text=True)
        sup = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        links = lambda h: set(re.findall(r'href="(/sites/1/[^"]*)"', h))
        self.assertLessEqual(links(sup), links(html))  # every screen of its site, as the supervisor sees them
        # every form that saves is there to read, switched off
        for form in re.findall(r'<form\b[^>]*method="post"[^>]*>.*?</form>', html, re.S | re.I):
            self.assertIn('<fieldset class="gv" disabled>', form)


class AccessibilityTests(AppTestCase):
    def test_every_field_has_a_name(self):
        html = self.login("admin@test").get("/sites/1/manage").get_data(as_text=True)
        for tag in re.findall(r"<(?:input|select|textarea)\b[^>]*>", html):
            if re.search(r'type="?(hidden|submit|button)', tag):
                continue
            self.assertRegex(tag, r'aria-label=|title=|placeholder=', tag)

    def test_label_helper(self):
        out = A._label_fields('<select name="status_3"></select><label>שם <input name="q"></label>'
                              '<input name="q" placeholder=\'לדוגמה: "חשמל"\'>')
        self.assertIn('<select name="status_3" aria-label="סטטוס">', out)
        self.assertIn('<label>שם <input name="q">', out)  # already inside a label: unchanged
        self.assertIn('aria-label="לדוגמה: &#34;חשמל&#34;"', out)

    def test_older_pages_read_right_to_left(self):
        html = self.login("sup@test").get("/sites/1/decisions").get_data(as_text=True)
        self.assertIn('dir="rtl"', html)

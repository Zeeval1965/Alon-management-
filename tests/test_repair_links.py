"""One-time repair of sub-task links: preview first, change only on approval, each site on its own."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class RepairLinksTests(AppTestCase):
    def _t(self, d, code, parent=None, status="פתוחה", merged_into=None, site=1):
        d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, parent_task_id, merged_into) "
                  "VALUES (?, ?, 'מיזוג אוויר', ?, ?, '2026-11-01', ?, ?)", (site, code, f"טקסט {code}", status, parent, merged_into))
        return d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]

    def parents(self):
        return {r[0]: r[1] for r in A.db().execute("SELECT id, parent_task_id FROM tasks")}

    def test_preview_changes_nothing_and_apply_fixes_every_case(self):
        with A.app.app_context():
            d = A.db()
            a = self._t(d, "R1")
            b = self._t(d, "R2", parent=a)
            d.execute("UPDATE tasks SET parent_task_id=? WHERE id=?", (b, a))       # a <-> b loop
            stay = self._t(d, "R3")
            gone = self._t(d, "R4", status="בוטלה", merged_into=stay)              # merged away
            child = self._t(d, "R5", parent=gone)
            top = self._t(d, "R6")
            mid = self._t(d, "R7", parent=top)
            low = self._t(d, "R8", parent=mid)                                    # two levels
            d.execute("INSERT INTO sites(name) VALUES ('אתר ב')")
            s2 = d.execute("SELECT MAX(id) FROM sites").fetchone()[0]
            other = self._t(d, "R9", parent=top, site=s2)                         # parent in another site
            d.commit()
            before = self.parents()
        c = self.login("admin@test")
        html = c.get("/admin/repair-links").get_data(as_text=True)
        self.assertIn("הפניה מעגלית", html)
        with A.app.app_context():
            self.assertEqual(self.parents(), before)  # preview changes nothing
        self.assertEqual(c.post("/admin/repair-links").status_code, 302)
        with A.app.app_context():
            p = self.parents()
            logged = A.db().execute("SELECT COUNT(*) FROM task_status_log WHERE status='תיקון שיוך'").fetchone()[0]
        self.assertIsNone(p[a])          # the older task of the loop is the main task
        self.assertEqual(p[b], a)
        self.assertEqual(p[child], stay)  # follows the merge to the task that stayed
        self.assertEqual(p[low], top)     # one level only
        self.assertEqual(p[mid], top)
        self.assertIsNone(p[other])       # never linked across sites
        self.assertEqual(logged, 4)
        self.assertIn("לא נמצאו שיוכים לתיקון", c.get("/admin/repair-links").get_data(as_text=True))

    def test_only_admin_can_open_it(self):
        self.assertEqual(self.login("sup@test").get("/admin/repair-links").status_code, 403)

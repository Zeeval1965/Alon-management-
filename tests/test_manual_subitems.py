"""A task manager puts chosen tasks under one main task. Nothing is cancelled; statuses stay."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class ManualSubitemsTests(AppTestCase):
    def _tasks(self):
        with A.app.app_context():
            d = A.db()
            ids = []
            for code, text, status in (("MS1", "להשלים איטום גג", "בטיפול"),
                                       ("MS2", "לתקן דליפה בחניון", "פתוחה"),
                                       ("MS3", "להחליף משאבה במרתף", "פתוחה")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                          "VALUES (1, ?, 'איטום', ?, ?, '2026-11-01')", (code, text, status))
                ids.append(d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0])
            d.commit()
        return ids

    def test_chosen_tasks_become_sub_items_and_nothing_is_cancelled(self):
        main, b, c = self._tasks()
        cl = self.login("sup@test")
        r = cl.post(f"/sites/1/subitems/link", data={"main": str(main), "member": [str(b), str(c)], "next": "/sites/1"})
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            d = A.db()
            rows = {t["id"]: t for t in d.execute("SELECT * FROM tasks WHERE id IN (?,?,?)", (main, b, c)).fetchall()}
        self.assertIsNone(rows[main]["parent_task_id"])
        self.assertEqual(rows[b]["parent_task_id"], main)
        self.assertEqual(rows[c]["parent_task_id"], main)
        self.assertEqual(rows[b]["status"], "פתוחה")
        self.assertEqual(rows[main]["status"], "בטיפול")

    def test_a_task_with_sub_items_cannot_become_one(self):
        main, b, c = self._tasks()
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET parent_task_id=? WHERE id=?", (main, b))
            A.db().commit()
        cl = self.login("sup@test")
        r = cl.post("/sites/1/subitems/link", data={"main": str(c), "member": [str(main)]})
        self.assertEqual(r.status_code, 400)

    def test_dashboard_offers_the_selection_to_a_manager(self):
        self._tasks()
        cl = self.login("sup@test")
        html = cl.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn('id="subitems-form"', html)
        self.assertIn('form="subitems-form"', html)

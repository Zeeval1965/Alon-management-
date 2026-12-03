"""Sub-items of one protocol item (9.1, 9.2 under 9) with the same topic point to one head task.
Nothing is cancelled: each sub-item keeps its own status and person."""
from test_app import AppTestCase
import app as A


class SubitemLinkTests(AppTestCase):
    def _task(self, d, code, topic, status, who, number):
        d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                  "VALUES (1, ?, ?, ?, ?, ?, '2026-11-01')", (code, topic, f"טקסט {code}", status, who))
        tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
        d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target, created_at) "
                  "VALUES (?, NULL, ?, ?, 'x', '', '2026-11-01')", (tid, number, topic))
        return tid

    def test_parent_number(self):
        self.assertEqual(A.protocol_parent_number("9.1"), "9")
        self.assertEqual(A.protocol_parent_number("11.1"), "11")
        self.assertIsNone(A.protocol_parent_number("9"))
        self.assertIsNone(A.protocol_parent_number(""))
        self.assertIsNone(A.protocol_parent_number(None))

    def test_sub_items_of_same_heading_and_topic_link_to_head_and_keep_status(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SI1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SI2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            c = self._task(d, "SI3", "שיחרור עשן", "בטיפול", "גיא פז", "9")
            d.commit()
            linked = A.link_protocol_subitems(1)
            rows = {r["id"]: r for r in d.execute("SELECT * FROM tasks WHERE id IN (?,?,?)", (a, b, c)).fetchall()}
        self.assertEqual(linked, 1)
        self.assertEqual(rows[a]["parent_task_id"], b)  # the latest task of the group is the head
        self.assertIsNone(rows[b]["parent_task_id"])
        self.assertIsNone(rows[c]["parent_task_id"])
        self.assertEqual(rows[a]["status"], "בטיפול")
        self.assertEqual(rows[a]["assignee_text"], "גיא פז")
        self.assertEqual(rows[b]["status"], "פתוחה")
        self.assertEqual(rows[b]["assignee_text"], "דני שביט")

    def test_dashboard_shows_sub_item_under_head_not_as_its_own_row(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SD1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SD2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1").get_data(as_text=True)
        self.assertIn(f"/tasks/{a}/status", html)
        self.assertIn("↳", html)
        self.assertIn("טקסט SD2", html)
        self.assertIn("דני שביט", html)
        # the sub-item has its own status form, nested under its head
        self.assertIn(f"/tasks/{b}/status", html)
        self.assertLess(html.index("↳"), html.index(f"/tasks/{b}/status"))

    def test_status_of_sub_item_can_be_changed_from_the_dashboard(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SU1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SU2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            d.commit()
        c = self.login("sup@test")
        c.get("/sites/1")
        self.assertEqual(c.post(f"/tasks/{b}/status", data={"status": "בוצע", "next": "/sites/1"}).status_code, 302)
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (b,)).fetchone()[0], "בוצע")
            self.assertEqual(A.db().execute("SELECT status FROM tasks WHERE id=?", (a,)).fetchone()[0], "בטיפול")

    def test_manual_link_is_never_overwritten_by_automatic_grouping(self):
        with A.app.app_context():
            d = A.db()
            a = self._task(d, "SM1", "מיזוג אוויר", "בטיפול", "גיא פז", "9.1")
            b = self._task(d, "SM2", "מיזוג אוויר", "פתוחה", "דני שביט", "9.2")
            c = self._task(d, "SM3", "מיזוג אוויר", "פתוחה", "יוסי", "9.3")
            # a human chose a as the head of b, which automatic grouping would not pick (c is the latest)
            d.execute("UPDATE tasks SET parent_task_id=?, parent_manual=1 WHERE id=?", (a, b))
            d.commit()
            A.link_protocol_subitems(1)
            row_a = d.execute("SELECT parent_task_id FROM tasks WHERE id=?", (a,)).fetchone()
            row_b = d.execute("SELECT parent_task_id FROM tasks WHERE id=?", (b,)).fetchone()
        self.assertEqual(row_b[0], a)   # manual choice kept
        self.assertEqual(row_a[0], c)   # automatic grouping links the rest to the latest task

    def test_main_item_is_not_merged_with_its_sub_items_when_topic_differs(self):
        with A.app.app_context():
            d = A.db()
            main = self._task(d, "SI4", "שיחרור עשן", "פתוחה", "", "9")
            sub = self._task(d, "SI5", "מיזוג אוויר", "פתוחה", "", "9.1")
            d.commit()
            A.link_protocol_subitems(1)
            self.assertIsNone(d.execute("SELECT parent_task_id FROM tasks WHERE id=?", (sub,)).fetchone()[0])
            self.assertIsNone(d.execute("SELECT parent_task_id FROM tasks WHERE id=?", (main,)).fetchone()[0])

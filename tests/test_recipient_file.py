"""תיק מקבל: every decision, for-information item and document that went to a person or organisation."""
import json

from test_app import AppTestCase
import app as A


class RecipientFileTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.cons = d.execute("SELECT id FROM contacts WHERE email='cons@test'").fetchone()[0]
            d.execute("UPDATE contacts SET org='א.ב. בנייה' WHERE id=?", (self.cons,))
            m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-12-08','approved')").lastrowid
            add = lambda no, text, status, target="", info_for=None: d.execute(
                "INSERT INTO tasks(site_id, public_no, text, status, target_text, info_for, last_meeting_id, topic) VALUES (1,?,?,?,?,?,?,'לובי')",
                (no, text, status, target, info_for, m)).lastrowid
            self.dec = add("R1", "ריצוף לובי בגרניט פורצלן", "החלטה")
            self.info = add("R2", "המפקח בחופשה", "לידיעה")
            self.by_target = add("R3", "חלונות בגוון 7016", "פתוחה", "החלטה")
            self.open = add("R4", "להזמין בדיקת מעבדה", "פתוחה")
            self.info_for = add("R5", "לוח זמנים מעודכן", "לידיעה", "", "היזם")
            for t in (self.dec, self.info, self.by_target, self.open):
                d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,1)", (t, self.cons))
            d.execute("INSERT INTO topic_summaries(site_id, title, created_at, rows) VALUES (1,'איטום גגות','2026-12-01T10:00',?)",
                      (json.dumps([{"task_id": self.open, "no": "R4", "topic": "", "text": "x"}]),))
            d.commit()

    def test_the_contractor_file_has_decisions_info_and_documents(self):
        c = self.login("sup@test")
        html = c.get("/sites/1/recipients?who=א.ב. בנייה").get_data(as_text=True)
        self.assertIn("ריצוף לובי בגרניט פורצלן", html)
        self.assertIn("חלונות בגוון 7016", html)  # target column says החלטה though the status was not set
        self.assertNotIn("להזמין בדיקת מעבדה", html)
        self.assertIn("מחייב", html)
        html = c.get("/sites/1/recipients?who=א.ב. בנייה&tab=info").get_data(as_text=True)
        self.assertIn("המפקח בחופשה", html)
        html = c.get("/sites/1/recipients?who=א.ב. בנייה&tab=docs").get_data(as_text=True)
        self.assertIn("איטום גגות", html)
        html = c.get("/sites/1/recipients?who=היזם&tab=info").get_data(as_text=True)
        self.assertIn("לוח זמנים מעודכן", html)

    def test_a_non_manager_sees_only_their_own_file(self):
        c = self.login("cons@test")
        html = c.get("/sites/1/recipients?who=היזם&tab=info").get_data(as_text=True)
        self.assertNotIn("לוח זמנים מעודכן", html)
        self.assertIn("א.ב. בנייה", html)

    def test_pdf(self):
        r = self.login("sup@test").get("/sites/1/recipients.pdf?who=א.ב. בנייה")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"%PDF"))


class DecisionIndexMenuTests(RecipientFileTests):
    def test_the_index_is_in_the_menu_after_the_dashboard(self):
        html = self.login("sup@test").get("/sites/1").get_data(as_text=True)
        self.assertIn("אינדקס החלטות", html)
        self.assertLess(html.index("לוח בקרה"), html.index("אינדקס החלטות"))

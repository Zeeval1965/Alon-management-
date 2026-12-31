"""אינדקס החלטות: decisions, items for information and documents, grouped by side (קבלן, יזם, אדריכל...) and,
under a side, by role (מהנדס ביצוע, מנהל פרויקט...). The side is set on the contact card or follows the role."""
import json
import unittest
from unittest import mock

from test_app import AppTestCase
import app as A


class SideRuleTests(unittest.TestCase):
    def test_sides_of_written_roles(self):
        self.assertEqual(A.party_side_of_text("מהנדס ביצוע"), "קבלן")
        self.assertEqual(A.party_side_of_text("מנהל פרויקט (קבלן)"), "קבלן")
        self.assertEqual(A.party_side_of_text("מנהל עבודה"), "קבלן")
        self.assertEqual(A.party_side_of_text("מנהל פרויקט (יזם)"), "יזם")
        self.assertEqual(A.party_side_of_text("היזם"), "יזם")
        self.assertEqual(A.party_side_of_text("אדריכל"), "אדריכל")
        self.assertEqual(A.party_side_of_text("יועץ חשמל"), "יועצים")
        self.assertEqual(A.party_side_of_text("מפקח"), "פיקוח")
        self.assertEqual(A.party_side_of_text('סמנכ"ל הנדסה'), "")  # says nothing: set on the card


class DecisionIndexTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            new = lambda email, first, role, org, side=None: d.execute(
                "INSERT INTO contacts(email, first_name, last_name, role, org, party_side) VALUES (?,?,'',?,?,?)",
                (email, first, role, org, side)).lastrowid
            self.eng = new("eng@x.co", "אבי", "מהנדס ביצוע", "שגראווי")
            self.pm = new("pm@x.co", "דנה", "מנהל פרויקט (קבלן)", "שגראווי")
            self.vp = new("vp@x.co", "רון", 'סמנכ"ל הנדסה', "שגראווי", "קבלן")  # side set on the card
            self.arch = new("arch@x.co", "מיכל", "אדריכלית", "משרד כהן")
            m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע','2026-12-08','approved')").lastrowid
            add = lambda no, text, status, target="", info_for=None: d.execute(
                "INSERT INTO tasks(site_id, public_no, text, status, target_text, info_for, last_meeting_id, topic) VALUES (1,?,?,?,?,?,?,'לובי')",
                (no, text, status, target, info_for, m)).lastrowid
            link = lambda t, c: d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,1)", (t, c))
            self.t1 = add("R1", "ריצוף לובי בגרניט פורצלן", "החלטה"); link(self.t1, self.eng)
            self.t2 = add("R2", "המפקח בחופשה", "לידיעה"); link(self.t2, self.pm)
            self.t3 = add("R3", "חלונות בגוון 7016", "פתוחה", "החלטה"); link(self.t3, self.vp)
            self.t4 = add("R4", "להזמין בדיקת מעבדה", "פתוחה"); link(self.t4, self.eng)
            self.t5 = add("R5", "חיפוי אבן בחזית צפונית", "החלטה"); link(self.t5, self.arch)
            self.t6 = add("R6", "לוח זמנים מעודכן", "לידיעה", "", "היזם")
            d.execute("INSERT INTO topic_summaries(site_id, title, created_at, rows) VALUES (1,'איטום גגות','2026-12-01T10:00',?)",
                      (json.dumps([{"task_id": self.t4, "no": "R4", "topic": "", "text": "x"}]),))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (self.eng,))
            d.commit()

    def test_roles_of_the_contractor_sit_under_one_side(self):
        c = self.login("sup@test")
        html = c.get("/sites/1/recipients?who=קבלן").get_data(as_text=True)
        for text in ("ריצוף לובי בגרניט פורצלן", "המפקח בחופשה", "חלונות בגוון 7016"):
            self.assertIn(text, html)
        self.assertNotIn("להזמין בדיקת מעבדה", html)  # an open task is not a decision
        self.assertNotIn("חיפוי אבן", html)
        # 20.12.26: every contractor role is one group "קבלן"; the role shows beside each item, not as a chip
        self.assertNotIn("כל קבלן", html)
        for role in ("מהנדס ביצוע", "מנהל פרויקט (קבלן)", "הנדסה"):
            self.assertIn(role, html)
        # items are grouped by main topic, and a topic's summary sits in its group
        self.assertIn('data-k="אלומיניום"', html)
        self.assertIn('data-k="ריצוף וחיפוי"', html)
        self.assertIn('data-k="איטום"', html)
        self.assertIn("סיכום: איטום גגות", html)
        for side in ("קבלן (3)", "אדריכל (1)", "יזם (1)"):
            self.assertIn(side + "</option>", html)  # a for-information mark goes to its side
        html = c.get("/sites/1/recipients?who=קבלן&role=מהנדס ביצוע").get_data(as_text=True)
        self.assertIn("ריצוף לובי", html)
        self.assertNotIn("המפקח בחופשה", html)
        html = c.get("/sites/1/recipients?who=קבלן&tab=docs").get_data(as_text=True)
        self.assertIn("איטום גגות", html)

    def test_side_changed_on_the_card_moves_the_person(self):
        c = self.login("admin@test")
        data = {"first_name": "אבי", "last_name": "", "org": "שגראווי", "role": "מהנדס ביצוע", "phone": "", "mobile": "",
                "email": "eng@x.co", "address": "", "party_side": "יזם"}
        c.post(f"/contacts/{self.eng}/edit", data=data)
        self.assertEqual(self.db_val("SELECT party_side FROM contacts WHERE id=?", (self.eng,)), "יזם")
        html = c.get("/sites/1/recipients?who=יזם").get_data(as_text=True)
        self.assertIn("ריצוף לובי", html)

    def test_the_contacts_file_sets_the_side(self):
        with A.app.app_context():
            A.import_rows([{"email": "new@x.co", "first": "גיל", "last": "", "role": "מתאם", "org": "שגראווי", "side": "קבלן"}], 1, None)
            A.db().commit()
        self.assertEqual(self.db_val("SELECT party_side FROM contacts WHERE email='new@x.co'"), "קבלן")

    def test_a_non_manager_sees_only_what_went_to_them(self):
        with A.app.app_context():
            A.db().execute("UPDATE contacts SET org='משרד כהן' WHERE email='cons@test'")
            A.db().commit()
        html = self.login("cons@test").get("/sites/1/recipients?who=קבלן").get_data(as_text=True)
        self.assertNotIn("ריצוף לובי", html)
        self.assertIn("חיפוי אבן", html)

    def test_pdf(self):
        r = self.login("sup@test").get("/sites/1/recipients.pdf?who=קבלן&role=מהנדס ביצוע")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.data.startswith(b"%PDF"))

    def test_the_index_is_in_the_menu_after_the_dashboard(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertLess(html.index(">ראשי<"), html.index(">משימות<"))
        self.assertNotIn("אינדקס החלטות", html)  # a tab of the tasks page, not a page of its own (the user, 29.12.2026)

    def test_all_sides_together_show_an_item_once(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed) VALUES (?,?,1)", (self.t1, self.arch))
            d.commit()
        c = self.login("sup@test")
        html = c.get("/sites/1/recipients").get_data(as_text=True)
        entries = html[html.index("data-k="):]  # below the folded line of the baskets
        for text in ("ריצוף לובי בגרניט פורצלן", "המפקח בחופשה", "חלונות בגוון 7016", "חיפוי אבן", "לוח זמנים מעודכן"):
            self.assertEqual(entries.count(text), 1, text)
        self.assertIn('class="on" aria-current="page">החלטות ולידיעה <span>5</span>', html)
        self.assertIn("החלטות ולידיעה <span>5</span>", c.get("/sites/1/search").get_data(as_text=True))
        html = c.get("/sites/1/recipients?tab=info").get_data(as_text=True)
        self.assertIn("המפקח בחופשה", html)
        self.assertNotIn("ריצוף לובי", html)
        self.assertTrue(c.get("/sites/1/recipients.pdf").data.startswith(b"%PDF"))

    def test_a_decision_is_not_among_the_done_tasks(self):
        c = self.login("sup@test")
        self.assertNotIn("ריצוף לובי", c.get("/sites/1/search?view=done").get_data(as_text=True))
        html = c.get("/sites/1/search?q=פורצלן").get_data(as_text=True)
        self.assertIn("<h2>החלטות ולידיעה <span>1</span>", html)

    def test_whoever_has_the_index_without_the_tasks_searches_in_it(self):
        with A.app.app_context():
            A.db().execute("UPDATE contacts SET org='משרד כהן' WHERE email='cons@test'")
            A.db().commit()
        with mock.patch.object(A.role_caps, "can", side_effect=lambda me, cap, *a: cap == "index"):
            c = self.login("cons@test")
            self.assertIn("חיפוי אבן", c.get("/sites/1/recipients").get_data(as_text=True))
            self.assertNotIn("צפונית", c.get("/sites/1/recipients?q=גרניט").get_data(as_text=True))
            html = c.get("/sites/1/recipients?q=צפוני").get_data(as_text=True)
            self.assertIn('action="/sites/1/recipients" role="search"', html)
            self.assertIn("חיפוי אבן", html)
            self.assertNotIn(">פתוחות <span>", html)


class MainTopicTests(unittest.TestCase):
    def test_main_topic_by_topic_then_wording(self):
        self.assertEqual(A.main_topic("אדריכל", 'חלונות ממ"ד: פרט חיבור'), "אלומיניום")
        self.assertEqual(A.main_topic("", "והחלונות יוחלפו"), "אלומיניום")
        self.assertEqual(A.main_topic("אנסטלציה", ""), "אינסטלציה")
        self.assertEqual(A.main_topic("תיק דייר", "דירה 11"), "שינויי דיירים")
        self.assertEqual(A.main_topic("לובי", "המפקח בחופשה"), "לובי")
        self.assertEqual(A.main_topic("", "ביצוע עבודות בבית העמודים"), "כללי")


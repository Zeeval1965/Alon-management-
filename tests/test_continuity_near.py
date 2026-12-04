"""Copies of the same task with near-identical text are grouped even when the responsible people differ."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

ALUM = ("אלומניום : 1. הקבלן נדרש לקדם התקשרות עם קבלן אלומיניום לצורך אישורו על ידי היועץ אלומניום . "
        "2. הקבלן נדרש להגיש SD לאישור אדריכל ויועצים. הבהרה : אישור מפרטים יערך עד 30 ימי עבודה .")
OTHER = ("הפיקוח לא יאשר תשלומים בגין עבודות שיבוצעו ללא קבלת האישורים המתאימים , אם מדובר מיועצים "
         "או משימוש בתחליפים. על הקבלן לקחת בחשבון שאישור מפרטים טכנים יכולים להימשך עד 30 ימי עבודה.")


class NearIdenticalContinuityTests(AppTestCase):
    def test_copies_with_different_responsible_people_are_grouped(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO contacts(first_name, last_name, email) VALUES ('גיא', 'x', 'guy-near@test')")
            cid = d.execute("SELECT id FROM contacts WHERE email='guy-near@test'").fetchone()[0]
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                      "VALUES (1, 'NA1', 'אלומניום', ?, 'פתוחה', '', '2026-10-20')", (ALUM,))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                      "VALUES (1, 'NA2', 'אלומניום', ?, 'פתוחה', 'גיא', '2026-11-10')", (ALUM,))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text, created_at) "
                      "VALUES (1, 'NA3', 'מפרטים', ?, 'פתוחה', '', '2026-11-10')", (OTHER,))
            t2 = d.execute("SELECT id FROM tasks WHERE public_no='NA2'").fetchone()[0]
            d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?, ?, 'גיא', 1)", (t2, cid))
            d.commit()
            a = A.continuity_analysis(1, "topic_resp")
        self.assertEqual(a["removed"], 1)
        members = [m["no"] for g in a["group_rows"] for m in g["members"]]
        self.assertIn("NA1", members)
        self.assertIn("NA2", members)
        self.assertNotIn("NA3", members)

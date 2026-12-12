"""Tenant changes ('שינויי דיירים') are split by building and apartment inside their topic (TASK_MERGE_RULES §6)."""
from test_app import AppTestCase
import app as A


class TenantUnitTests(AppTestCase):
    def test_unit_from_text(self):
        self.assertEqual(A.tenant_unit("הזזת קיר בדירה 12 לפי בקשת הדייר"), "דירה 12")
        self.assertEqual(A.tenant_unit("בניין ב' דירה מס' 4: הוספת שקע"), "בניין ב · דירה 4")
        self.assertEqual(A.tenant_unit("דירת 7א - החלפת ריצוף"), "דירה 7א")
        self.assertEqual(A.tenant_unit("בפנטהאוז תבור 44 הכנה לג'קוזי"), "פנטהאוז")
        self.assertEqual(A.tenant_unit("תיאום כללי מול הדיירים"), "")

    def test_site_page_offers_apartment_chips_and_filters(self):
        with A.app.app_context():
            d = A.db()
            for i, text in enumerate(("הזזת קיר בדירה 12 לפי בקשת הדייר", "שקע נוסף בדירה 12 במטבח", "החלפת ריצוף בדירה 3")):
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, ?, 'שינויי דיירים', ?, 'פתוחה')",
                          (f"2026-12-01#t{i}", text))
            d.commit()
        c = self.login("admin@test")
        html = c.get("/sites/1?topic=שינוי דיירים").get_data(as_text=True)
        self.assertIn("כל הדירות", html)
        self.assertIn("דירה 12 <b>2</b>", html)
        html = c.get("/sites/1?topic=שינוי דיירים&unit=דירה 3").get_data(as_text=True)
        self.assertIn('style="width:100%">החלפת ריצוף בדירה 3', html)
        self.assertNotIn('style="width:100%">הזזת קיר בדירה 12', html)

    def test_other_topics_have_no_apartment_chips(self):
        self.assertNotIn("כל הדירות", self.login("admin@test").get("/sites/1?topic=שלד").get_data(as_text=True))

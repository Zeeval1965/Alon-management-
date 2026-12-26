"""A building kept over the dig (preservation, e.g. התבור 46, confirmed 26.12.2026): its upper floors were paid in full
before any basement began. The drawing shows them as an existing building, not as a finished new skeleton, and does not
count them among the skeleton floors done."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def kept_over_dig(d, site=1):
    items = {"02.02.01.001": ("עבודות בטון התבור 46", "קומה 1", [100, 100, 100]),
             "02.02.01.002": ("עבודות בטון התבור 46", "קומה 2", [100, 100, 100]),
             "02.02.01.003": ("עבודות בטון התבור 46", "קומת קרקע", [0, 100, 100]),
             "02.02.01.004": ("עבודות בטון התבור 46", "מרתף -1", [0, 100, 100]),
             "02.02.01.005": ("עבודות בטון התבור 46", "מרתף -2", [0, 0, 50]),
             "02.02.01.006": ("עבודות בטון התבור 46", "רפסודה", [0, 0, 0])}
    for n in range(3):
        d.execute("INSERT INTO invoices(site_id, invoice_no, month, file_name, created_at) VALUES (?,?,?,'x','x')",
                  (site, n + 1, f"2026-{9 + n:02d}"))
        for code, (ch, desc, pct) in items.items():
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                      "VALUES (?,?,?,?,?,?,100,?)", (site, n + 1, code, ch, desc, pct[n], pct[n]))
    d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (?,'עבודות בטון התבור 46','x')", (site,))


class KeptBuilding(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            kept_over_dig(A.db())
            A.db().commit()

    def test_upper_floors_paid_before_the_dig_are_an_existing_building(self):
        with A.app.test_request_context():
            x = next(iter(A.site_floors(1).values()))
            self.assertEqual(sorted(x["kept"]), ["f1", "f2"])
            b = A.home_scene(1)["buildings"][0]
        states = {f["k"]: f["state"] for f in b["up"] + b["low"]}
        self.assertEqual(states["f1"], "kept")
        self.assertEqual(states["g"], "done")  # the ground floor is new work under the kept building
        self.assertEqual((b["done_n"], b["total"], b["kept_n"]), (2, 4, 2))

    def test_page_says_existing_and_explains_it(self):
        h = self.login("sup@test").get("/sites/1/today").get_data(as_text=True)
        self.assertIn("2 מתוך 4 קומות הושלמו", h)
        self.assertIn("2 קומות מבנה קיים (שימור)", h)
        self.assertIn("מבנה קיים (שימור)</span>", h)  # in the legend
        self.assertIn('class="f kept"', h)


if __name__ == "__main__":
    import unittest
    unittest.main()

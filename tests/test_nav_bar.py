"""The fixed bar (31.12.2026): five places in one order for every role, one item on per page, every page belongs to an item."""
import re

import app as A
import nav_bar
from test_ui_overhaul import AppTestCase


class FixedBarTests(AppTestCase):
    def nav(self, who, url="/sites/1"):
        h = self.login(who).get(url, follow_redirects=True).get_data(as_text=True)
        return re.search(r'<nav class="side".*?</nav>', h, re.S).group(0)

    def tabs(self, who, url="/sites/1"):
        return re.findall(r'<a [^>]*>([^<]+)', self.nav(who, url).split('<div class="more"')[0])

    def test_five_places_for_those_who_run_the_site(self):
        for who in ("sup@test", "admin@test"):
            self.assertEqual([t.strip() for t in self.tabs(who)], ["ראשי", "משימות", "ביצוע וכסף", "תוכניות", "תמונות"], who)

    def test_protocols_are_first_in_the_menu_and_money_only_for_whoever_may_see_it(self):
        for who in ("sup@test", "admin@test"):
            more = self.nav(who).split('<div class="more"')[1]
            self.assertTrue(re.findall(r'<a [^>]*>([^<]+)', more)[0].startswith("פרוטוקולים"), who)
        self.assertNotIn("/money", self.nav("owner@test"))

    def test_a_waiting_protocol_shows_its_number_on_the_menu_button(self):
        with A.app.app_context():
            d = A.db()
            d.execute("DELETE FROM meetings WHERE site_id=1 AND status!='published'")
            d.commit()
        button = lambda: re.search(r'<button type="button" class="menub".*?</button>', self.login("sup@test").get("/sites/1/today").get_data(as_text=True), re.S).group(0)
        self.assertNotIn("מחכה", button())
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO meetings(site_id,kind,meeting_date,source_name,status,staged_rows) VALUES (1,'ביצוע','2026-12-29','a.pdf','draft','[]')")
            d.commit()
        self.assertIn('aria-label="פרוטוקול אחד מחכה">1<', button())

    def test_one_search_and_it_is_on_the_tasks_page(self):
        c = self.login("sup@test")
        self.assertNotIn('type="search"', c.get("/sites/1/protocol-desk").get_data(as_text=True).split("<main")[1])
        self.assertIn('placeholder="משימה או פרוטוקול"', c.get("/sites/1/search").get_data(as_text=True))

    def test_never_more_than_five_and_never_twice(self):
        for who in ("sup@test", "admin@test", "owner@test"):
            nav = self.nav(who)
            self.assertLessEqual(len(self.tabs(who)), 5, who)
            hrefs = re.findall(r'href="([^"]+)"', nav)
            self.assertEqual(len(hrefs), len(set(hrefs)), (who, hrefs))

    def test_one_item_is_on_on_every_page(self):
        for url in ("/sites/1/today", "/sites/1", "/sites/1/search", "/sites/1/protocols", "/sites/1/protocol-desk", "/sites/1/plans",
                    "/sites/1/images", "/sites/1/money", "/sites/1/payments", "/sites/1/contacts", "/sites/1/manage", "/sites/1/recipients"):
            self.assertEqual(self.nav("sup@test", url).count('aria-current="page"'), 1, url)

    def test_every_named_page_exists(self):
        known = set(A.app.view_functions)
        named = {e for v in nav_bar.BELONGS.values() for e in v} | {e for t in nav_bar.TABS for e in t[2]} | {f[0] for f in nav_bar.FILL}
        self.assertEqual(named - known, set())

    def test_the_bar_stays_on_a_page_of_no_site(self):
        cid = self.db_val("SELECT id FROM contacts WHERE email='owner@test'")
        nav = self.nav("sup@test", f"/contacts/{cid}/edit")
        self.assertIn('href="/sites/1/today">ראשי', nav)
        self.assertEqual(nav.count('aria-current="page"'), 1)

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
            self.assertEqual([t.strip() for t in self.tabs(who)], ["ראשי", "משימות", "פרוטוקולים", "תוכניות", "תמונות"], who)

    def test_never_more_than_five_and_never_twice(self):
        for who in ("sup@test", "admin@test", "owner@test"):
            nav = self.nav(who)
            self.assertLessEqual(len(self.tabs(who)), 5, who)
            hrefs = re.findall(r'href="([^"]+)"', nav)
            self.assertEqual(len(hrefs), len(set(hrefs)), (who, hrefs))

    def test_one_item_is_on_on_every_page(self):
        for url in ("/sites/1/today", "/sites/1", "/sites/1/search", "/sites/1/protocols", "/sites/1/protocol-desk", "/sites/1/plans",
                    "/sites/1/images", "/sites/1/payments", "/sites/1/contacts", "/sites/1/manage", "/sites/1/recipients"):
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

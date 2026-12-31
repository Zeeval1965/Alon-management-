"""Long lists come in pages: search results, the task-rule lists and the thread suggestions. Each list has its own
page parameter, and topic threads are folded so the page opens short."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False

N = 60


class LongPagesTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            for i in range(N):
                A.db().execute("INSERT INTO tasks(site_id, public_no, topic, text, assignee_text, status) "
                               "VALUES (1,?,?,?,'קבלן','פתוחה')",
                               (f"P{i:03d}", ["חשמל", "שלד"][i % 2], f"בדיקת צנרת מספר {i:03d}"))
            A.db().commit()
        self.c = self.login("admin@test")

    def html(self, path):
        r = self.c.get(path)
        self.assertEqual(r.status_code, 200, path)
        return r.get_data(as_text=True)

    def test_search_cards_come_twenty_at_a_time(self):
        first = self.html("/sites/1/search?q=צנרת&kind=הכל")
        self.assertEqual(len(re.findall(r"בדיקת צנרת מספר \d{3}", re.sub(r"</?mark>", "", first))) > 0, True)
        self.assertIn(f"1–20 מתוך {N}", first)
        self.assertIn("tp=2", first)
        third = self.html("/sites/1/search?q=צנרת&kind=הכל&tp=3")
        self.assertIn(f"41–60 מתוך {N}", third)
        self.assertNotIn("tp=4", third)

    def test_search_table_comes_in_pages_and_keeps_the_query(self):
        html = self.html("/sites/1/search?kind=משימות&q=צנרת&tp=2")
        self.assertIn(f"26–50 מתוך {N}", html)
        self.assertRegex(html, r'href="[^"]*q=%D7%A6%D7%A0%D7%A8%D7%AA[^"]*tp=3[^"]*#rows-h"')

    def test_page_number_out_of_range_shows_the_last_page(self):
        self.assertIn(f"51–60 מתוך {N}", self.html("/sites/1/search?kind=משימות&tp=99"))

    def test_rule_lists_page_on_their_own(self):
        html = self.html("/sites/1/task-hygiene?pp=2")
        self.assertIn('id="h-pairs"', html)
        self.assertIn("26–50 מתוך", html)  # the pairs list is on its second page
        for link in re.findall(r'href="([^"]*rp=2[^"]*)"', html):
            self.assertIn("pp=2", link)  # paging one list keeps the other where it was

    def test_threads_are_folded(self):
        html = self.html("/sites/1/threads")
        self.assertIn('<details class="thread">', html)
        self.assertNotIn('<details class="thread" open', html)
        self.assertIn("בדיקת צנרת מספר 000", html)  # still on the page, inside the fold

    def test_short_list_has_no_pager(self):
        html = self.html("/sites/1/search?kind=משימות&q=מספר 001")
        self.assertNotIn('class="pager"', html)


class CentredPagesTests(AppTestCase):
    def test_every_page_has_the_width_of_the_top_bar(self):
        """One centred width for all pages, the same as the bar above them; no page opts out to the full window."""
        html = self.login("admin@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertRegex(html, r"main\{[^}]*max-width:67rem")
        self.assertNotRegex(html, r"main:has\([^)]*\)\{max-width:none")
        with open(A.__file__, encoding="utf-8") as f:
            self.assertNotRegex(f.read(), r"main:has\([^)]*\)\{max-width:none")


if __name__ == "__main__":
    unittest.main()

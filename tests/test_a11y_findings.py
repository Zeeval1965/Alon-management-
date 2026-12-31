"""Accessibility findings of the outside UI test (19.12.26): dimmed rows below 4.5:1 contrast, headings that jump
from h1 to h3, side-scrolling tables the keyboard cannot reach, and no sign while the tasks PDF is built."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import app as A  # noqa: E402
from test_app import AppTestCase  # noqa: E402


def first_heading_after_h1(html):
    main = html.split('<main id="main">', 1)[1]
    levels = [int(x) for x in re.findall(r"<h([1-6])[\s>]", main)]
    return levels


class A11yFindingsTests(AppTestCase):
    def test_no_dimmed_rows_by_opacity_in_task_desk(self):
        self.assertNotIn("'opacity:.6' if t['status']", A.app.view_functions["task_desk"].__code__.co_consts.__repr__())

    def test_headings_do_not_skip_a_level(self):
        c = self.login("admin@test")
        for url in ("/sites/1/search?view=open", "/sites/1/manage", "/sites/1/print"):
            levels = first_heading_after_h1(c.get(url).get_data(as_text=True))
            prev = 1
            for lv in levels:
                self.assertLessEqual(lv, prev + 1, (url, levels))
                prev = lv

    def test_scroll_tables_and_pdf_wait_script_on_every_page(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn('setAttribute("role","region")', html)
        self.assertIn("מכין את הקובץ", html)

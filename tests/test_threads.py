"""Topic threads: grouping by topic, keyword for tasks with no topic, sub-items, and suggestions only.
Run from the app folder:  python3 -m unittest discover -s tests -p "test_threads.py" """
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import threads as T  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py
from test_app import AppTestCase  # noqa: E402


def task(i, topic, text, dates=(), status="בטיפול", public_no=None):
    return {"id": i, "public_no": public_no or f"S{i}", "topic": topic, "text": text,
            "status": status, "assignee_text": "", "dates": list(dates)}


class BuildThreadsTests(unittest.TestCase):
    def test_tasks_group_by_topic_and_sort_by_first_protocol(self):
        tasks = [task(1, "נגרות שימור", "חלון לדוגמה", ["05.07.26"]),
                 task(2, "נגרות שימור", "הדגם הנבחר", ["11.01.26"]),
                 task(3, "חשמל", "לוח ראשי", ["01.02.26"])]
        threads = T.build_threads(tasks)
        self.assertEqual([g["name"] for g in threads], ["נגרות שימור", "חשמל"])
        self.assertEqual([r["task"]["id"] for r in threads[0]["rows"]], [2, 1])

    def test_blank_topic_joins_only_when_keyword_is_in_text(self):
        tasks = [task(1, "", "נגרות שימור: חלון"), task(2, "", "צבע חוץ")]
        threads = T.build_threads(tasks, keyword="נגרות")
        self.assertEqual(len(threads), 1)
        self.assertEqual(threads[0]["name"], "נגרות")
        self.assertEqual([r["task"]["id"] for r in threads[0]["rows"]], [1])
        self.assertEqual(T.build_threads(tasks), [])

    def test_numbered_items_become_sub_items(self):
        tasks = [task(1, "נגרות", "נגרות שימור - 1. הקבלן נדרש 2. לבצע בדיקה")]
        row = T.build_threads(tasks)[0]["rows"][0]
        self.assertIsNotNone(row["split"])
        self.assertEqual([body for _, body in row["split"]["items"]], ["הקבלן נדרש", "לבצע בדיקה"])

    def test_first_and_last_dates_come_from_protocols(self):
        threads = T.build_threads([task(1, "נגרות", "א", ["11.01.26", "05.07.26"])])
        row = threads[0]["rows"][0]
        self.assertEqual(str(row["first"]), "2026-01-11")
        self.assertEqual(str(row["last"]), "2026-07-05")


class SuggestionsTests(unittest.TestCase):
    def test_similar_tasks_in_different_threads_are_suggested_not_merged(self):
        tasks = [task(1, "נגרות", "החלפת דלת עץ בבניין הראשי"),
                 task(2, "דלתות", "החלפת דלת עץ בבניין הראשי הקיים")]
        threads = T.build_threads(tasks)
        pairs = T.suggestions(threads)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(sorted(pairs[0]["ids"]), [1, 2])

    def test_similar_tasks_in_the_same_thread_are_not_suggested(self):
        tasks = [task(1, "נגרות", "החלפת דלת עץ בבניין הראשי"),
                 task(2, "נגרות", "החלפת דלת עץ בבניין הראשי הקיים")]
        self.assertEqual(T.suggestions(T.build_threads(tasks)), [])


class ThreadsPageTests(AppTestCase):
    def test_supervisor_sees_threads_page(self):
        r = self.login("sup@test").get("/sites/1/threads?q=נגרות")
        self.assertEqual(r.status_code, 200)
        self.assertIn("חוטי נושא", r.get_data(as_text=True))

    def test_owner_cannot_open_threads_page(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/threads").status_code, 403)


class ContinuityAndMergeTests(unittest.TestCase):
    def test_trail_lists_every_protocol_oldest_first(self):
        threads = T.build_threads([task(1, "נגרות", "א", ["05.07.26", "11.01.26", "05.07.26"])])
        self.assertEqual([str(d) for d in threads[0]["rows"][0]["trail"]], ["2026-01-11", "2026-07-05"])

    def test_in_latest_says_whether_the_task_is_in_the_newest_protocol(self):
        import datetime as dt
        latest = dt.date(2026, 7, 5)
        tasks = [task(1, "נגרות", "א", ["05.07.26"]), task(2, "נגרות", "ב", ["11.01.26"])]
        rows = {r["task"]["id"]: r["in_latest"] for r in T.build_threads(tasks, latest=latest)[0]["rows"]}
        self.assertEqual(rows, {1: True, 2: False})

    def test_identical_text_inside_one_thread_is_a_merge_group(self):
        same = "החלפת דלת עץ בבניין הראשי"
        tasks = [task(1, "נגרות", same, ["11.01.26"]), task(2, "נגרות", same, ["05.07.26"]),
                 task(3, "נגרות", "צביעת חלונות בקומה שנייה")]
        groups = T.merge_groups(T.build_threads(tasks))
        self.assertEqual(len(groups), 1)
        self.assertEqual(sorted(groups[0][1]), [1, 2])

    def test_no_merge_group_across_threads(self):
        same = "החלפת דלת עץ בבניין הראשי"
        tasks = [task(1, "נגרות", same), task(2, "דלתות", same)]
        self.assertEqual(T.merge_groups(T.build_threads(tasks)), [])


class KeywordMainThreadTests(unittest.TestCase):
    def test_main_thread_holds_every_task_that_mentions_the_keyword(self):
        tasks = [task(1, "", "סקילייט עבר לטיפול הנציגות", ["29.03.26"]),
                 task(2, "חשמל", "בדיקת סקילייט מול הספק", ["12.04.26"]),
                 task(3, "צביעה", "צביעת חלונות", ["01.02.26"])]
        main = T.keyword_thread(tasks, "סקילייט")
        self.assertEqual(main["name"], "סקילייט")
        self.assertEqual([r["task"]["id"] for r in main["rows"]], [1, 2])

    def test_main_thread_is_none_without_a_keyword(self):
        self.assertIsNone(T.keyword_thread([task(1, "", "א")], ""))


class KeywordHistoryTests(unittest.TestCase):
    def test_older_wording_in_a_protocol_still_puts_the_task_in_the_main_thread(self):
        tasks = [task(1, "", "צביעת חלונות בקומה שנייה", ["29.03.26", "12.04.26"])]
        occurrences = {1: [("29.03.26", "", "סקילייט עבר לטיפול הנציגות"),
                           ("12.04.26", "", "צביעת חלונות בקומה שנייה")]}
        main = T.keyword_thread(tasks, "סקילייט", occurrences=occurrences)
        self.assertEqual([str(r["date"]) for r in main["rows"]], ["2026-03-29"])
        self.assertEqual(main["count"], 1)

    def test_one_row_per_protocol_entry_in_date_order(self):
        import datetime as dt
        tasks = [task(1, "", "צביעת חלונות", ["12.04.26", "29.03.26"])]
        occurrences = {1: [("12.04.26", "", "סקילייט: תתקיים פגישה"),
                           ("29.03.26", "", "סקילייט עבר לטיפול")]}
        main = T.keyword_thread(tasks, "סקילייט", occurrences=occurrences, latest=dt.date(2026, 4, 12))
        self.assertEqual([str(r["date"]) for r in main["rows"]], ["2026-03-29", "2026-04-12"])
        self.assertEqual([r["in_latest"] for r in main["rows"]], [False, True])
        self.assertEqual(main["count"], 1)

    def test_no_history_and_no_keyword_in_current_text_means_not_in_the_thread(self):
        tasks = [task(1, "", "צביעת חלונות")]
        self.assertEqual(T.keyword_thread(tasks, "סקילייט")["rows"], [])


class SharedSearchRuleTests(unittest.TestCase):
    def test_approved_variant_in_text_matches_the_canonical_term(self):
        words = {"סקיליייט": "סקילייט"}
        text = T.search_engine.haystack(["סקיליייט: תתקיים פגישה"], words)
        self.assertTrue(T.search_engine.matches(["סקילייט"], text, words))

    def test_canonical_text_matches_a_variant_term(self):
        words = {"סקיליייט": "סקילייט"}
        text = T.search_engine.haystack(["סקילייט עבר לטיפול"], words)
        self.assertTrue(T.search_engine.matches(["סקיליייט"], text, words))

    def test_without_approved_pairs_a_variant_does_not_match(self):
        text = T.search_engine.haystack(["סקיליייט עבר לטיפול"])
        self.assertFalse(T.search_engine.matches(["סקילייט"], text))

    def test_every_term_must_appear_and_phrases_stay_together(self):
        text = T.search_engine.haystack(["צביעת חלונות בקומה שנייה"])
        self.assertTrue(T.search_engine.matches(["צביעת", "שנייה"], text))
        self.assertFalse(T.search_engine.matches(["צביעת", "מטבח"], text))
        self.assertEqual(T.search_engine.search_terms('"צביעת חלונות" שנייה'), ["צביעת חלונות", "שנייה"])


class SharedSearchPageTests(AppTestCase):
    def test_task_search_finds_an_older_wording_from_a_published_protocol(self):
        with A.app.app_context():
            d = A.db()
            tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'H7', '', 'צביעה', 'בטיפול')").lastrowid
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                            "VALUES (1,'שבועית','h.pdf','[]','published','12.04.26')").lastrowid
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)",
                      (tid, mid, "", "סקילייט עבר לטיפול הנציגות"))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט").get_data(as_text=True)
        self.assertIn("· H7<", html)

    def test_task_search_applies_an_approved_word_pair(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'H8', '', 'סקיליייט בדיקה', 'בטיפול')")
            d.execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status) VALUES (1,'word','סקיליייט','סקילייט','מאושר')")
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט").get_data(as_text=True)
        self.assertIn("· H8<", html)


class KeywordTimelinePageTests(AppTestCase):
    def test_keyword_page_shows_timeline_with_highlighted_word(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'K1', '', 'סקילייט עבר לטיפול הנציגות', 'בוצע')")
            d.commit()
        html = self.login("sup@test").get("/sites/1/threads?q=סקילייט").get_data(as_text=True)
        self.assertIn("חוט ראשי: סקילייט", html)
        self.assertIn("<mark>סקילייט</mark>", html)
        self.assertIn("נמצאו 1 משימות", html)


class FullHistoryTests(unittest.TestCase):
    def test_every_protocol_entry_of_the_word_is_shown_with_no_cap(self):
        import datetime as dt
        days = [dt.date(2026, 1, 1) + dt.timedelta(days=7 * i) for i in range(12)]
        tasks = [task(1, "", "סקילייט", [d.strftime("%d.%m.%y") for d in days])]
        occurrences = {1: [(d.strftime("%d.%m.%y"), "", f"סקילייט שלב {i}") for i, d in enumerate(days)]}
        main = T.keyword_thread(tasks, "סקילייט", occurrences=occurrences, latest=days[-1])
        self.assertEqual(len(main["rows"]), 12)
        self.assertEqual(main["count"], 1)
        self.assertEqual([r["date"] for r in main["rows"]], days)
        self.assertEqual(sum(r["in_latest"] for r in main["rows"]), 1)


class AllRecordTypesSearchTests(AppTestCase):
    def test_general_search_returns_tasks_decisions_and_every_protocol_row(self):
        import json as _json
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'R1', '', 'סקילייט בדיקה', 'בטיפול')")
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on, source) VALUES (1, 'נושא', 'החלטה על סקילייט', '12.04.26', 'פרוטוקול')")
            rows = [{"number": "7", "topic": "חשמל", "task": "סקילייט בטיוטה", "meeting_date": "05.04.26"}]
            d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                      "VALUES (1,'שבועית','draft.pdf',?, 'draft','05.04.26')", (_json.dumps(rows, ensure_ascii=False),))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט&kind=הכל").get_data(as_text=True)
        self.assertIn("החלטה על <mark>סקילייט</mark>", html)
        self.assertIn("<mark>סקילייט</mark> בטיוטה", html)
        self.assertIn("שורות בטיוטות", html)
        self.assertIn("<mark>סקילייט</mark> בדיקה", html)
        self.assertIn("סטטוס כללי: <b>בטיפול</b>", html)
        self.assertIn("פתיחת המשימה", html)
        self.assertIn("נמצאו 1 משימות", html)


class AllRecordsOrderingAndMetricsTests(AppTestCase):
    def test_task_groups_newest_first_with_metrics_and_led_colors(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'O1', '', 'סקילייט ישן', 'בוצע')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'O2', '', 'סקילייט חדש', 'בטיפול')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'O3', '', 'סקילייט לידיעה', 'לידיעה')")
            ids = {r["public_no"]: r["id"] for r in d.execute("SELECT id, public_no FROM tasks WHERE site_id=1").fetchall()}
            for day, tid in (("30.07.26", ids["O1"]), ("15.06.26", ids["O2"]), ("20.03.26", ids["O3"])):
                cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                                "VALUES (1,'שבועית','p.pdf','[]','published',?)", (day,))
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target) "
                          "VALUES (?, ?, '1', '', 'סקילייט', '')", (tid, cur.lastrowid))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט&kind=הכל").get_data(as_text=True)
        self.assertLess(html.index("</mark> חדש"), html.index("</mark> לידיעה"))
        # Open first, then gray, then done (green) even though the done task is the newest.
        self.assertLess(html.index("</mark> לידיעה"), html.index("</mark> ישן"))
        self.assertLess(html.index("</mark> חדש"), html.index("</mark> ישן"))
        self.assertIn(">3</b>", html)
        self.assertIn("אזכורים של המילה", html)
        self.assertIn(">1</b>", html)
        self.assertIn("מתוך 2 משימות נסגרו", html)  # "לידיעה" is not counted, as on the site page
        self.assertIn("משימות פתוחות", html)
        self.assertIn("#2E7D32", html)
        self.assertIn("#F9A825", html)
        self.assertIn("#9E9E9E", html)
        self.assertIn("background:#FFF6E0", html)
        self.assertIn("background:#EAF6EC", html)
        self.assertIn("background:#F2F2F2", html)


class SearchDefaultKindTests(AppTestCase):
    def test_plain_search_page_is_the_tasks_page(self):
        html = self.login("sup@test").get("/sites/1/search").get_data(as_text=True)
        self.assertIn('class="tp-s"', html)
        self.assertNotIn("<option selected>הכל</option>", html)

    def test_quick_view_keeps_task_list(self):
        html = self.login("sup@test").get("/sites/1/search?view=open&kind=משימות").get_data(as_text=True)
        self.assertIn("<option selected>משימות</option>", html)


class DashboardSearchBoxTests(AppTestCase):
    def test_site_dashboard_opens_with_all_records_search(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("סעיפי הפרוטוקול: חיפוש, סטטוסים ובדיקות", html)
        self.assertNotIn("הרץ בדיקת המשכיות", html)  # moved to the protocol-items page


class MostRepeatedTasksTests(AppTestCase):
    def test_tasks_with_most_mentions_listed_with_search_link(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'M1', '', 'סקילייט חוזר', 'פתוחה')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'M2', '', 'סקילייט פעם אחת', 'פתוחה')")
            ids = {r["public_no"]: r["id"] for r in d.execute("SELECT id, public_no FROM tasks WHERE site_id=1").fetchall()}
            for day in ("01.02.26", "02.03.26", "03.04.26"):
                cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                                "VALUES (1,'שבועית','p.pdf','[]','published',?)", (day,))
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target) "
                          "VALUES (?, ?, '1', '', 'סקילייט', '')", (ids["M1"], cur.lastrowid))
            cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                            "VALUES (1,'שבועית','p.pdf','[]','published','04.05.26')")
            d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target) "
                      "VALUES (?, ?, '1', '', 'סקילייט', '')", (ids["M2"], cur.lastrowid))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט&kind=הכל").get_data(as_text=True)
        self.assertIn("משימות שחוזרות הכי הרבה על המילה", html)
        self.assertIn("</mark> חוזר", html[html.index("משימות שחוזרות הכי הרבה"):])
        # The task mentioned once is not in the repeat list.
        block = html[html.index("משימות שחוזרות הכי הרבה"):html.index("נמצאו ", html.index("משימות שחוזרות הכי הרבה"))]
        self.assertNotIn("פעם אחת", block)


class EmptySearchAllTasksTests(AppTestCase):
    def test_empty_all_records_search_shows_status_summary_and_full_list(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'E1', '', 'משימה פתוחה ריקה', 'בטיפול')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'E2', '', 'משימה שבוצעה ריקה', 'בוצע')")
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?kind=הכל").get_data(as_text=True)
        self.assertIn("משימה פתוחה ריקה", html)
        self.assertIn("משימה שבוצעה ריקה", html)
        self.assertIn("בטיפול</b>", html)
        self.assertNotIn("אזכורים של המילה", html)
        self.assertLess(html.index("משימה פתוחה ריקה"), html.index("משימה שבוצעה ריקה"))


class DashboardEmbedsAllRecordsTests(AppTestCase):
    def test_dashboard_shows_all_records_output_in_place_of_old_kpi_block(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("משימות ישנות ופתוחות (מעל 30 יום)", html)
        self.assertNotIn("נושאים מעכבים (הכי הרבה פתוחים)", html)


class SiteManagePageTests(AppTestCase):
    def test_dashboard_no_longer_has_admin_controls_and_manage_page_has_them(self):
        dash = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("שעת שליחה לסיכומים", dash)
        self.assertNotIn("עלייה לקרקע", dash)
        manage = self.login("sup@test").get("/sites/1/manage").get_data(as_text=True)
        self.assertIn("שעת שליחה לסיכומים", manage)
        self.assertIn("עלייה לקרקע", manage)
        self.assertIn("ניהול אתר", manage)


class DashboardCleanupTests(AppTestCase):
    def test_dashboard_has_no_plans_block_and_no_embedded_search_form(self):
        html = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn("תוכניות האתר", html)
        self.assertNotIn("רשימה והיסטוריית גרסאות", html)
        self.assertNotIn('<input name="q" value="', html)
        self.assertNotIn("נמצאו", html)  # the all-records output now lives on the protocol-items page


class CollapsedHistoryTests(AppTestCase):
    def test_only_latest_protocol_open_rest_collapsed(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'C1', '', 'סקילייט מקופל', 'בטיפול')")
            tid = d.execute("SELECT id FROM tasks WHERE public_no='C1'").fetchone()[0]
            for day in ("01.02.26", "02.03.26", "03.04.26"):
                cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                                "VALUES (1,'שבועית','p.pdf','[]','published',?)", (day,))
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target) "
                          "VALUES (?, ?, '1', '', 'סקילייט', '')", (tid, cur.lastrowid))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=סקילייט&kind=הכל").get_data(as_text=True)
        self.assertIn("<details", html)
        self.assertIn("עוד 2 פרוטוקולים", html)


class DeduplicatedRowsTests(AppTestCase):
    def test_same_protocol_line_shows_once_per_task(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'D1', '', 'שכפול מעלית', 'בטיפול')")
            tid = d.execute("SELECT id FROM tasks WHERE public_no='D1'").fetchone()[0]
            for _ in range(2):
                cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, status, meeting_date) "
                                "VALUES (1,'שבועית','p.pdf','[]','published','05.05.26')")
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, number, topic, text, target) "
                          "VALUES (?, ?, '1', '', 'מעלית זהה', '')", (tid, cur.lastrowid))
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=מעלית&kind=הכל").get_data(as_text=True)
        self.assertEqual(html.count("מעלית</mark> זהה"), 1)


class LatestStatusBadgeTests(AppTestCase):
    def test_each_task_card_shows_latest_status_badge(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, 'S1', '', 'סטטוס אחרון מעלית', 'בוצע')")
            d.commit()
        html = self.login("sup@test").get("/sites/1/search?q=מעלית&kind=הכל").get_data(as_text=True)
        self.assertIn("סטטוס אחרון: בוצע", html)


class ProtocolItemsPageTests(AppTestCase):
    def test_protocol_items_page_holds_actions_and_all_records(self):
        html = self.login("sup@test").get("/sites/1/search?kind=הכל").get_data(as_text=True)
        self.assertIn("העלאת פרוטוקול", html)
        self.assertIn("הרץ בדיקת המשכיות", html)
        self.assertIn("נמצאו", html)  # the all-records output is on this page


class UpdatesHubTests(AppTestCase):
    def test_updates_hub_embeds_each_form_in_a_tab(self):
        html = self.login("sup@test").get("/sites/1/updates").get_data(as_text=True)
        self.assertIn("עדכוני משימות ופרוטוקולים", html)
        self.assertIn("/sites/1/assignments?embed=1", html)
        self.assertIn("/sites/1/warnings?embed=1", html)

    def test_side_bar_lists_every_protocol_task_and_report_page(self):
        html = self.login("sup@test").get("/sites/1/updates").get_data(as_text=True)
        self.assertIn("<nav>", html)
        for path in ("task-hygiene", "decisions", "continuity", "meetings/new", "protocols",
                     "supervision", "progress", "send-links"):
            self.assertIn(f"/sites/1/{path}?embed=1", html)

    def test_embedded_form_has_no_site_chrome(self):
        html = self.login("sup@test").get("/sites/1/warnings?embed=1").get_data(as_text=True)
        self.assertNotIn('class="side"', html)
        self.assertIn("ללא שיוך", html)

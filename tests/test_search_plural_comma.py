"""Search: a comma between words is not a term, and a plural word finds its singular."""
import json

import search_engine
from test_app import AppTestCase
import app as A


class SearchTermsTests(AppTestCase):
    def test_comma_is_dropped_and_plural_finds_singular(self):
        terms = search_engine.search_terms("חריג , מעליות")
        self.assertEqual(terms, ["חריג", "מעליות"])
        self.assertTrue(search_engine.matches(terms, "מעלית 09.03.26 - אושר חריג תעליות"))
        self.assertTrue(search_engine.matches(["ברזים"], "החלפת ברז במטבח"))
        self.assertFalse(search_engine.matches(["דלתות"], "חלון"))
        self.assertEqual(search_engine.search_terms('"ליאור ישראלי", סקילייט:'), ["ליאור ישראלי", "סקילייט:"])
        self.assertEqual(search_engine.search_terms("#2, חריג"), ["#2", "חריג"])

    def test_protocol_search_page(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, status, meeting_date, staged_rows) VALUES (1,'ביצוע','published','2026-03-15',?)",
                           (json.dumps([{"number": "3", "topic": "מעלית", "task": "09.03.26 - אושר חריג תעליות"}], ensure_ascii=False),))
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/protocol-search?q=" + "חריג , מעליות").get_data(as_text=True)
        self.assertIn("אושר חריג תעליות", h.replace("<mark>", "").replace("</mark>", ""))

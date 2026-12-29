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

    def found(self, q, *texts):
        return search_engine.free_search(q, [t.lower() for t in texts])

    def test_free_search_other_forms_of_a_word(self):
        for typed, written in (("צאלון", "צאלונים"), ("צאלון", "הצלונים"), ("צלונים", "צאלון"), ("כלואים", "כלוא"), ("חלון", "חלונות"),
                               ("תקרה", "תקרות"), ("רשימה", "רשימת"), ("אלומניום", "אלומיניום"), ("קיר", "קירות"), ("בצאלונים", "צלונים"), ("במרתף", "מרתף"),
                               ("בקומה", "קומת"), ("ג'קוזי", "גקוזי"), ("גקוזי", "לג'קוזי")):
            self.assertIn(0, self.found(typed, f"יש {written} בקומה")["found"], (typed, written))
        for typed, written in (("דלת", "חלון"), ("דירה", "דייר"), ("מעלית", "למעלה"), ("בטיחות", "טיח"), ("קומה", "במקום"), ("ריצוף", "איטום"), ("#19", "#28"), ("RHS", "UPN")):
            self.assertEqual({}, self.found(typed, f"יש {written} בלובי")["found"], (typed, written))

    def test_free_search_best_first_and_part_of_the_words(self):
        r = self.found("נחפש פעולות בנושא צאלונים כלואים", "חלון עם צאלון כלוא", "צלונים נסתרים", "ריצוף בלובי")
        self.assertEqual(set(r["found"]), {0, 1})
        self.assertTrue(r["found"][0][0])       # has every word
        self.assertFalse(r["found"][1][0])
        self.assertNotIn("פעולות", r["marks"])  # a word that only asks
        self.assertEqual([0], list(self.found("ריצוף חלון דירה", "ריצוף דירה וחלון", "דירה", "מרפסת")["found"]))

    def test_free_search_a_typing_mistake(self):
        r = self.found("צאלונים קלויים", "חלון עם צאלון כלוא", "צלונים נסתרים")
        self.assertTrue(r["found"][0][0])
        self.assertEqual({"קלויים": ["כלוא"]}, r["guessed"])
        self.assertEqual({}, self.found("ריצוף", "ריצוף הלובי", "ריצוד המסך")["guessed"])  # the word is there: no guessing
        r = self.found("צאלון גמבזו", "צלונים נסתרים")
        self.assertEqual((["גמבזו"], {0}), (r["missing"], set(r["found"])))

    def test_protocol_search_page(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO meetings(site_id, kind, status, meeting_date, staged_rows) VALUES (1,'ביצוע','published','2026-03-15',?)",
                           (json.dumps([{"number": "3", "topic": "מעלית", "task": "09.03.26 - אושר חריג תעליות"}], ensure_ascii=False),))
            A.db().commit()
        h = self.login("sup@test").get("/sites/1/protocol-search?q=" + "חריג , מעליות").get_data(as_text=True)
        self.assertIn("אושר חריג תעליות", h.replace("<mark>", "").replace("</mark>", ""))

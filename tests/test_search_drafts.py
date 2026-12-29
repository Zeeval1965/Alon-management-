"""The site's search shows rows of unpublished protocols only to whoever may see drafts (29.12.2026)."""
import json

from test_app import AppTestCase
import app as A


class SearchDraftTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for status, text in (("draft", "יציקה שממתינה"), ("published", "יציקה שפורסמה")):
                d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status, staged_rows) VALUES (1,'ביצוע','2026-12-08',?,?)",
                          (status, json.dumps([{"number": "1", "topic": "שלד", "task": text}], ensure_ascii=False)))
            d.commit()

    def search(self, email, query):
        r = self.login(email).get("/sites/1/search", query_string=query)
        self.assertEqual(r.status_code, 200)
        return r.get_data(as_text=True)

    def test_only_who_may_see_drafts_finds_their_rows(self):
        for email, sees in (("sup@test", True), ("admin@test", True), ("owner@test", False), ("cons@test", False)):
            for query in ({"q": "יציקה"}, {"q": "יציקה", "kind": "הכל"}):
                with self.subTest(email=email, query=query):
                    h = self.search(email, query)
                    (self.assertIn if sees else self.assertNotIn)("שממתינה", h)
                    self.assertIn("שפורסמה", h)
                    if not sees and "kind" in query:
                        self.assertIn("0 שורות בטיוטות", h)

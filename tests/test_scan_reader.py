"""Protocols sent as page pictures: read once by Claude, then mapped and taken in like any other table."""
import hashlib
import json
import os
import tempfile
import types
from unittest import mock

from test_app import AppTestCase
from test_held_column_mapping import pdf
import app as A
import scan_reader
A.app.config["WTF_CSRF_ENABLED"] = False

READ = {"meeting_date": "13.12.26",
        "columns": ["מס'", "נושא", "תאור", "אחראי", "עדכון", "יעד"],
        "rows": [["1", "ביצוע", "המשכיות קירות מבנה קים מרתף 1-", "מאיר קלימי", "13.12.26", "14.12.26"],
                 ["4.1", "קבלן", "נגרות שימור - יש להשלים ל - SD", "ספיר, אריק", "6.12.26", "17.6.26"]]}


class ScanReaderTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self.cache = tempfile.mkdtemp()
        self.old_cache = scan_reader.CACHE_DIR
        scan_reader.CACHE_DIR = self.cache
        self.scan = pdf(text=False)

    def tearDown(self):
        scan_reader.CACHE_DIR = self.old_cache
        super().tearDown()

    def _remember(self, data=READ):
        with open(os.path.join(self.cache, hashlib.sha256(self.scan).hexdigest() + ".json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)

    def _held(self):
        with A.app.app_context():
            rid = A._save_review({"subject": "s"}, 1, "ביצוע", "לא נמצאו שורות בקובץ", "מתחם 13.12.26.pdf", self.scan)
            A.db().commit()
        return rid

    def test_without_key_the_screen_says_what_to_set(self):
        rid = self._held()
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            html = self.login("sup@test").get(f"/review/{rid}/columns").get_data(as_text=True)
        self.assertIn("ANTHROPIC_API_KEY", html)

    def test_read_table_is_guessed_and_taken_in(self):
        self._remember()
        rid = self._held()
        c = self.login("sup@test")
        html = c.get(f"/review/{rid}/columns").get_data(as_text=True)
        self.assertIn("נקראה מתמונות הקובץ", html)
        self.assertIn('value="number" selected', html)
        self.assertIn("המשכיות קירות", html)
        cols = {f"col_{i}": f for i, f in enumerate(["number", "topic", "task", "assignee", "update", "target"])}
        r = c.post(f"/review/{rid}/columns", data={"table": "0", "header": "1", "remember": "1", "go": "1", **cols})
        self.assertIn("/meetings/", r.headers.get("Location", ""))
        with A.app.app_context():
            m = A.db().execute("SELECT * FROM meetings ORDER BY id DESC LIMIT 1").fetchone()
            rows = json.loads(m["staged_rows"])
        self.assertEqual("2026-12-13", m["meeting_date"])
        self.assertEqual(["1", "4.1"], [x["number"] for x in rows])
        self.assertEqual("ספיר, אריק", rows[1]["assignee"])
        self.assertEqual("17.6.26", rows[1]["target"])

    def test_reader_sends_the_pdf_once_and_keeps_the_result(self):
        calls = []

        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return types.SimpleNamespace(stop_reason="end_turn",
                                             content=[types.SimpleNamespace(type="text", text=json.dumps(READ))])

        class Client:
            def __init__(self):
                self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(stream=self.stream))

            def stream(self, **kw):
                calls.append(kw)
                return Stream()

        path = os.path.join(self.cache, "f.pdf")
        with open(path, "wb") as fh:
            fh.write(self.scan)
        import anthropic
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), mock.patch.object(anthropic, "Anthropic", Client):
            first = scan_reader.read_scan(path)
            second = scan_reader.read_scan(path)
        self.assertEqual(READ["rows"], first["rows"])
        self.assertEqual(first, second)
        self.assertEqual(1, len(calls))  # the second read came from the kept result
        kw = calls[0]
        self.assertEqual("claude-opus-5-5", kw["model"])
        self.assertEqual("document", kw["messages"][0]["content"][0]["type"])
        self.assertEqual("json_schema", kw["output_config"]["format"]["type"])

    def test_refusal_is_reported_not_kept(self):
        class Stream:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def get_final_message(self):
                return types.SimpleNamespace(stop_reason="refusal", content=[])

        class Client:
            def __init__(self):
                self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(stream=lambda **kw: Stream()))

        path = os.path.join(self.cache, "g.pdf")
        with open(path, "wb") as fh:
            fh.write(self.scan)
        import anthropic
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "k"}), mock.patch.object(anthropic, "Anthropic", Client):
            with self.assertRaises(scan_reader.ScanReaderUnavailable):
                scan_reader.read_scan(path)
        self.assertIsNone(scan_reader.cached(self.scan))

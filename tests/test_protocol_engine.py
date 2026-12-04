"""Protocol progress engine: pure logic, no database. Run: python3 -m unittest discover -s tests -p "test_protocol_engine.py" """
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import protocol_engine as E  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


def ident(t):
    return t or ""


MEETINGS = [{"id": 1, "date": "2026-01-01"}, {"id": 2, "date": "2026-02-01"}, {"id": 3, "date": "2026-03-01"}]


def occ(task, meeting, topic="אינסטלציה", text="x"):
    return {"task_id": task, "meeting_id": meeting, "topic": topic, "text": text}


class BoardTests(unittest.TestCase):
    def test_new_carried_closed_counts_against_previous_protocol(self):
        occs = [occ(10, 1), occ(11, 1),          # protocol 1: 10 and 11
                occ(10, 2), occ(12, 2),          # protocol 2: 10 carried, 12 new, 11 closed
                occ(10, 3), occ(12, 3)]          # protocol 3: 10 and 12 carried
        row = E.build_board(MEETINGS, occs, ident)[0]
        self.assertEqual((row["open"], row["new"], row["carried"], row["closed"]), (2, 0, 2, 0))
        self.assertEqual(row["repeats"], 2)
        self.assertEqual(row["first_meeting"], 1)
        self.assertEqual(row["last_meeting"], 3)

    def test_latest_protocol_counts_new_items(self):
        occs = [occ(10, 1), occ(12, 2)]
        row = E.build_board(MEETINGS[:2], occs, ident)[0]
        self.assertEqual((row["new"], row["carried"], row["closed"]), (1, 0, 1))

    def test_topics_are_grouped_by_canonical_name(self):
        occs = [occ(10, 1, topic="אינסטצליה"), occ(11, 1, topic="אינסטלציה")]
        board = E.build_board(MEETINGS[:1], occs, lambda t: "אינסטלציה" if t == "אינסטצליה" else t)
        self.assertEqual(len(board), 1)
        self.assertEqual(board[0]["open"], 2)

    def test_empty_topic_goes_to_no_topic_bucket(self):
        board = E.build_board(MEETINGS[:1], [occ(10, 1, topic="")], ident)
        self.assertEqual(board[0]["topic"], "ללא נושא")

    def test_unknown_meeting_is_ignored(self):
        self.assertEqual(E.build_board(MEETINGS[:1], [occ(10, 99)], ident), [])

    def test_sorted_by_open_items(self):
        occs = [occ(10, 1, topic="א"), occ(11, 1, topic="ב"), occ(12, 1, topic="ב")]
        board = E.build_board(MEETINGS[:1], occs, ident)
        self.assertEqual([r["topic"] for r in board], ["ב", "א"])


class BoardPageTests(AppTestCase):
    """The board page works on every site, drafts excluded."""

    def _site_with_protocols(self):
        with A.app.app_context():
            cur = A.db().execute("INSERT INTO sites(name) VALUES (?)", ("אתר בדיקה",))
            sid = cur.lastrowid
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (?,?,?,?)",
                           (sid, "ביצוע", "2026-01-01", "approved"))
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (?,?,?,?)",
                           (sid, "ביצוע", "2026-02-01", "approved"))
            A.db().execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (?,?,?,?)",
                           (sid, "ביצוע", "2026-03-01", "draft"))
            m1, m2, m3 = [r[0] for r in A.db().execute(
                "SELECT id FROM meetings WHERE site_id=? ORDER BY meeting_date", (sid,)).fetchall()]
            rows = [(10, m1, "אינסטלציה"), (11, m1, "אינסטלציה"), (10, m2, "אינסטלציה"), (12, m2, "אינסטלציה"),
                    (13, m3, "אינסטלציה")]  # the draft meeting must not count
            for tid, mid, topic in rows:
                A.db().execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)",
                               (tid, mid, topic, "בדיקה"))
            A.db().commit()
        return sid

    def test_board_counts_only_approved_protocols(self):
        sid = self._site_with_protocols()
        c = self.login("admin@test")
        r = c.get(f"/sites/{sid}/progress-board")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("אינסטלציה", html)
        # latest approved protocol holds tasks 10 and 12: 10 carried, 12 new, 11 closed
        self.assertRegex(html, r"<td>אינסטלציה</td><td>2</td><td>1</td><td>1</td><td>1</td>")

    def test_every_site_gets_the_board(self):
        c = self.login("admin@test")
        self.assertEqual(c.get("/sites/1/progress-board").status_code, 200)

    def test_unknown_site_is_404(self):
        c = self.login("admin@test")
        self.assertEqual(c.get("/sites/99999/progress-board").status_code, 404)


if __name__ == "__main__":
    unittest.main()

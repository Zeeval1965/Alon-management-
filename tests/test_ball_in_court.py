"""מי צריך לטפל (option ג): only the critical open tasks, in words, grouped by party (organisation, else person).
Critical = appeared in CRITICAL_SEEN protocols or more, or CRITICAL_MERGES earlier tasks merged into it. No time
limit: the older, the more important, so the oldest comes first. One site only, managers only, no averages."""
import datetime as dt
import re

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class BallInCourtTests(AppTestCase):
    def setUp(self):
        super().setUp()
        past = lambda d: (dt.date.today() - dt.timedelta(days=d)).isoformat()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            d.execute("INSERT INTO contacts(email, first_name, last_name, org) VALUES ('avi@x','אבי','לוי','ש.ב. קבלנות')")
            d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('rina@x','רינה','אדריכלית')")
            avi, rina = (d.execute("SELECT id FROM contacts WHERE email=?", (e,)).fetchone()[0] for e in ("avi@x", "rina@x"))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (avi,))
            meetings = [d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                                  (past(70 - 7 * i),)).lastrowid for i in range(6)]
            # (no, text, created, who, protocols it appeared in, tasks merged into it)
            rows = [("b1", "הגשת תכנית אינסטלציה", past(200), avi, 6, 0),
                    ("b2", "אישור ספק חלונות", past(400), avi, 2, 3),
                    ("b3", "פרט מעקה", past(100), rina, 5, 0),
                    ("b4", "סעיף שהופיע פעמיים", past(500), rina, 2, 0),
                    ("b5", "בלי איש", past(50), None, 5, 0)]
            for no, text, created, cid, n_seen, n_merged in rows:
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at, target_date) "
                                "VALUES (1,?,'כללי',?,'פתוחה',?,'0202-01-01')", (no, text, created)).lastrowid
                for m in meetings[:n_seen]:
                    d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, m))
                for k in range(n_merged):
                    d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, merged_into, created_at) "
                              "VALUES (1,?,'כללי','ישנה','בוטלה',?,?)", (f"{no}m{k}", tid, past(600 + k)))
                if cid:
                    d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) "
                              "VALUES (?,?,'',1,1)", (tid, cid))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text) "
                      "VALUES (2,'o1','אחר','לא כאן','פתוחה','גורם זר')")
            d.commit()
        self.c = self.login("sup@test")
        self.html = self.c.get("/sites/1?full=1").get_data(as_text=True)

    def section(self):
        h = self.html
        return h[h.index('id="ball-h"'):h.index("</section>", h.index('id="ball-h"'))]

    def test_only_critical_tasks_oldest_first_in_words(self):
        s = self.section()
        self.assertNotIn("סעיף שהופיע פעמיים", s)  # old, but neither repeated nor merged enough
        self.assertIn("פרט מעקה", s)
        self.assertLess(s.index("ש.ב. קבלנות"), s.index("רינה אדריכלית"))  # holds the oldest critical task
        self.assertLess(s.index("רינה אדריכלית"), s.index("בלי אחראי"))  # no one is always last
        card = s[s.index("ש.ב. קבלנות"):s.index("רינה אדריכלית")]
        self.assertLess(card.index("אישור ספק חלונות"), card.index("הגשת תכנית אינסטלציה"))  # oldest first
        self.assertIn("3 איחודים", card)
        self.assertIn("6 פרוטוקולים", card)
        opened = (dt.date.today() - dt.timedelta(days=602)).strftime("%d.%m.%y")
        self.assertIn(f"פתוחה מ-{opened}", card)  # the oldest of the merged tasks
        self.assertIn("2 קריטיות", card)
        self.assertNotIn("ממוצע", s)
        self.assertNotIn("bled", s)
        self.assertIn('href="/sites/1?f=all&amp;who=%D7%A9', s)

    def test_a_bad_year_is_not_a_date(self):
        self.assertIsNone(A.parse_date("1.1.202"))
        self.assertNotIn("באיחור 664", self.html)
        with A.app.test_request_context():
            sched = A.task_schedules(1)
        self.assertTrue(all(v["days"] is None or abs(v["days"]) < 5000 for v in sched.values()))

    def test_other_site_not_shown(self):
        self.assertNotIn("גורם זר", self.html)

    def test_filter_by_party_and_days_on_row(self):
        h = self.c.get("/sites/1", query_string={"f": "all", "who": "ש.ב. קבלנות"}).get_data(as_text=True)
        rows = h[h.index('<table class="cards ot">'):h.index("</table>", h.index('<table class="cards ot">'))]
        self.assertIn("מי צריך לטפל: <b>ש.ב. קבלנות</b>", h)
        self.assertIn("אישור ספק חלונות", rows)
        self.assertNotIn("פרט מעקה", rows)
        self.assertIn("ימים אצלו", rows)

    def test_no_ball_metaphor_is_shown(self):
        self.assertIn("מי צריך לטפל", self.section())
        task = self.c.get("/tasks/1").get_data(as_text=True)
        self.assertIn("<dt>מי צריך לטפל</dt>", task)
        board = self.c.get("/sites/1/today").get_data(as_text=True)
        self.assertIn("מי צריך לטפל", board)
        for h in (self.html, task, board):
            self.assertNotIn("הכדור", h)

    def test_worker_does_not_see_section(self):
        h = self.login("cons@test").get("/sites/1?full=1").get_data(as_text=True)
        self.assertNotIn('id="ball-h"', h)


class BallRowTextTests(AppTestCase):
    """How the text of a critical task is laid out: numbered items apart, no stray punctuation, nothing lost."""
    LONG = ("הנחיות פיקוח לשינוי דיירים : 1. הקבלן נדרש לדרוש ביצוע תיאום . 2. הקבלן יפעל כך שלא יפגע טופס 4 "
            "או טופס איכלוס . 3. כל עבודה לא תשפיע על לוחות הזמנים .")

    def test_numbered_items_are_split_either_way_the_dot_was_written(self):
        want = {"head": "הנחיות פיקוח לשינוי דיירים", "items": [
            "הקבלן נדרש לדרוש ביצוע תיאום", "הקבלן יפעל כך שלא יפגע טופס 4 או טופס איכלוס",
            "כל עבודה לא תשפיע על לוחות הזמנים"]}
        self.assertEqual(A.task_hygiene.shown_parts(self.LONG), want)
        self.assertEqual(A.task_hygiene.shown_parts(re.sub(r"([123])\. ", r".\1 ", self.LONG)), want)

    def test_dates_floors_and_plain_numbers_do_not_split(self):
        f = A.task_hygiene.shown_parts
        self.assertEqual(f(": 10.11.26 הפיקוח לא יאשר עד 30 ימי עבודה."),
                         {"head": "10.11.26 הפיקוח לא יאשר עד 30 ימי עבודה.", "items": []})
        for t in ("לתקן בקומה 1. לבדוק בקומה 2. לסיים", "1 דלת ו-2 חלונות", "סעיף 4.1 וסעיף 4.2", "", None):
            self.assertEqual(f(t), {"head": t or "", "items": []})

    def test_row_on_the_page(self):
        with A.app.app_context():
            d = A.db()
            tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, created_at) "
                            "VALUES (1,'z1','שינוי דיירים',?,'פתוחה','2026-10-01')", (self.LONG,)).lastrowid
            for i in range(5):
                m = d.execute("INSERT INTO meetings(site_id, kind, meeting_date, status) VALUES (1,'ביצוע',?,'published')",
                              (f"2026-10-0{i + 1}",)).lastrowid
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id) VALUES (?,?)", (tid, m))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, merged_into, created_at) "
                      "VALUES (1,'z2','x','ישנה','בוטלה',?,'2026-09-01')", (tid,))
            d.commit()
        h = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        s = h[h.index('id="ball-h"'):h.index("</section>", h.index('id="ball-h"'))]
        self.assertIn(f'href="/tasks/{tid}?next=/sites/1">הנחיות פיקוח לשינוי דיירים</a> <small>· שינוי דיירים</small>', s)
        self.assertEqual(s.count("<li>"), 3)
        self.assertIn("כל 3 הסעיפים", s)
        self.assertIn("איחוד אחד", s)
        self.assertNotIn("1 איחודים", s)

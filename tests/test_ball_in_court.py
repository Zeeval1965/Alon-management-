"""על מי הכדור (option ב2): a card per party holding open tasks, worst first, one LED per open task by its state,
the task held longest, a per-party filter, days held on each row, one site only, managers only."""
import datetime as dt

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
            d.execute("INSERT INTO contacts(email, first_name, last_name, org) VALUES ('moshe@x','משה','כהן','ש.ב. קבלנות')")
            d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('rina@x','רינה','אדריכלית')")
            avi, moshe, rina = (d.execute("SELECT id FROM contacts WHERE email=?", (e,)).fetchone()[0]
                                for e in ("avi@x", "moshe@x", "rina@x"))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,'קבלן')", (avi,))
            rows = [("b1", "הגשת תכנית אינסטלציה", past(30), past(40), avi),
                    ("b2", "אישור ספק חלונות", past(10), past(12), moshe),
                    ("b3", "פרט מעקה", None, past(5), rina),
                    ("b4", "סעיף בלי איש", None, past(2), None)]
            for no, text, target, created, cid in rows:
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, created_at) "
                          "VALUES (1,?,'כללי',?,'פתוחה',?,?)", (no, text, target, created))
                tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (no,)).fetchone()[0]
                if cid:
                    d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible) "
                              "VALUES (?,?,'',1,1)", (tid, cid))
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, assignee_text) "
                      "VALUES (2,'o1','אחר','לא כאן','פתוחה','גורם זר')")
            d.commit()
        self.c = self.login("sup@test")
        self.html = self.c.get("/sites/1").get_data(as_text=True)

    def section(self):
        h = self.html
        return h[h.index('id="ball-h"'):h.index("</section>", h.index('id="ball-h"'))]

    def test_party_by_org_worst_first_with_leds(self):
        s = self.section()
        self.assertIn('<span class="tname">ש.ב. קבלנות</span>', s)
        self.assertLess(s.index("ש.ב. קבלנות"), s.index("רינה אדריכלית"))
        self.assertLess(s.index("רינה אדריכלית"), s.index("בלי אחראי"))  # no one is always last
        card = s[s.index("ש.ב. קבלנות"):s.index("רינה אדריכלית")]
        self.assertEqual(card.count('class="bled l-late"'), 2)
        self.assertIn("2 באיחור · ממוצע 20 ימים", card)
        self.assertIn("קבלן", card)  # the site role
        self.assertIn("הכי ותיקה אצלו: הגשת תכנית אינסטלציה · 40 ימים", card)
        self.assertIn('class="bcard t-hot" href="/sites/1?f=all&amp;who=%D7%A9', s)

    def test_other_site_not_shown(self):
        self.assertNotIn("גורם זר", self.html)

    def test_filter_by_party_and_days_on_row(self):
        h = self.c.get("/sites/1", query_string={"f": "all", "who": "ש.ב. קבלנות"}).get_data(as_text=True)
        rows = h[h.index('<table class="cards">'):h.index("</table>", h.index('<table class="cards">'))]
        self.assertIn("אצל: <b>ש.ב. קבלנות</b>", h)
        self.assertIn("אישור ספק חלונות", rows)
        self.assertNotIn("פרט מעקה", rows)
        self.assertIn("40 ימים אצלו", rows)

    def test_worker_does_not_see_section(self):
        h = self.login("cons@test").get("/sites/1").get_data(as_text=True)
        self.assertNotIn('id="ball-h"', h)

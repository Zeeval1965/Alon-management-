"""The supervisor's week and the next meeting (option א of the site structure by role): 'יעדים השבוע' on the site
dashboard and 'הכנה לישיבה הבאה', an agenda by topic, most pressing first."""
import datetime as dt

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


class NextMeetingTests(AppTestCase):
    def setUp(self):
        super().setUp()
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()
        with A.app.app_context():
            d = A.db()
            rows = [("1", "שלד", "יציקה באיחור", day(-5), "פתוחה", None),
                    ("2", "שלד", "יציקה בעוד שלושה ימים", day(3), "פתוחה", None),
                    ("3", "חשמל", "לוחות חשמל בעוד חודשיים", day(60), "פתוחה", None),
                    ("4", "חשמל", "חזר מהמתנה", None, A.DEFERRED_STATUS, day(-1)),
                    ("5", "חשמל", "עוד ממתין לעתיד", None, A.DEFERRED_STATUS, day(30)),
                    ("6", "שלד", "נסגרה כבר", day(2), "בוצע", None)]
            for no, topic, text, target, status, until in rows:
                d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_date, defer_until) "
                          "VALUES (1,?,?,?,?,?,?)", (no, topic, text, status, target, until))
            d.commit()

    def test_agenda_order_and_content(self):
        h = self.login("sup@test").get("/sites/1/next-meeting").get_data(as_text=True)
        self.assertLess(h.index("1. שלד"), h.index("2. חשמל"))  # the topic with a late task first
        self.assertLess(h.index("יציקה באיחור"), h.index("יציקה בעוד שלושה ימים"))
        self.assertLess(h.index("חזר מהמתנה"), h.index("לוחות חשמל בעוד חודשיים"))
        self.assertIn("חזרה לטיפול", h)
        for absent in ("עוד ממתין לעתיד", "נסגרה כבר"):
            self.assertNotIn(absent, h)

    def test_week_on_dashboard(self):
        h = self.login("sup@test").get("/sites/1?full=1").get_data(as_text=True)
        i = h.index('id="week-h"')
        sec = h[i:h.index("</section>", i)]
        self.assertIn("יציקה בעוד שלושה ימים", sec)
        self.assertNotIn("יציקה באיחור", sec)
        self.assertNotIn("נסגרה כבר", sec)
        self.assertIn("/sites/1/next-meeting", sec)

    def test_only_managers(self):
        self.assertEqual(self.login("owner@test").get("/sites/1/next-meeting").status_code, 403)
        self.assertNotIn('id="week-h"', self.login("owner@test").get("/sites/1?full=1").get_data(as_text=True))

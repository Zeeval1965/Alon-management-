"""A site opens to a person only when the administrator approves it; the contacts page says what is really open; an
invitation shows which sites will be open; and nobody loses what they had (30.12.2026)."""
import re
from unittest import mock

from test_app import AppTestCase
import app as A


class SiteAccessTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            self.s2 = d.execute("INSERT INTO sites(name) VALUES ('אתר שני')").lastrowid
            self.cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('ron@test.co','רון','אשואל')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'יועצים')", (self.s2, self.cid))
            d.commit()

    def join_first(self, *roles):
        with A.app.app_context():
            for r in roles or ("מנהל בים", "תיאום מערכות"):
                A.db().execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (self.cid, r))
            A.db().commit()

    def invite(self, path=None, **data):
        with mock.patch("mail_sender.deliver", return_value=("sent", "x")) as m:
            h = self.login("admin@test").post(path or f"/sites/{self.s2}/contacts/{self.cid}/login", data=data).get_data(as_text=True)
        return h, m

    def opens(self):
        with A.app.app_context():
            return A.open_sites(self.cid)

    def badge(self, site=1):
        h = self.login("admin@test").get(f"/sites/{site}/contacts").get_data(as_text=True)
        return re.search(r'<span class="chip \w">([^<]*)</span>', h[h.index(f'id="pp-{self.cid}"'):]).group(1)

    def add_by_file(self, role):
        with A.app.app_context():
            A.import_rows([{"email": "ron@test.co", "first": "רון", "last": "אשואל", "role": role}], site_id=1)

    def test_a_file_a_role_and_a_joined_duplicate_open_nothing(self):
        self.invite()
        self.add_by_file("יועץ מים")
        self.assertEqual((self.opens(), self.badge()), ({self.s2}, "אין גישה לאתר"))
        self.login("admin@test").post(f"/contacts/{self.cid}/roles/add", data={"site_id": 1, "site_role": "קבלן"})
        self.assertEqual(self.opens(), {self.s2})
        with A.app.app_context():
            other = A.add_site_contact(1, "רון", "אשואל", "", "מודד")
            A._fold_contact(other, self.cid)
            A.db().commit()
        self.assertEqual((self.opens(), self.badge()), ({self.s2}, "אין גישה לאתר"))
        self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/access", data={"access": "open"})
        self.assertEqual(self.opens(), {1, self.s2})
        self.add_by_file("יועץ קרקע")  # what is open stays open
        self.assertEqual(self.opens(), {1, self.s2})

    def test_the_badge_tells_a_partly_open_site(self):
        self.invite()
        self.join_first()
        with A.app.app_context():
            A.db().execute("UPDATE memberships SET no_access=1 WHERE contact_id=? AND site_id=1 AND site_role='מנהל בים'", (self.cid,))
            A.db().commit()
        self.assertEqual((self.opens(), self.badge()), ({1, self.s2}, "הוזמן · טרם נכנס"))
        self.login("admin@test").post(f"/sites/1/contacts/{self.cid}/access")
        self.assertEqual((self.opens(), self.badge()), ({self.s2}, "אין גישה לאתר"))

    def test_an_invitation_shows_and_sets_the_sites(self):
        self.invite()
        self.join_first()  # open there, as it happened on the live site
        h = self.login("admin@test").get(f"/sites/{self.s2}/contacts").get_data(as_text=True)
        self.assertRegex(h, rf'name="sites_{self.cid}" value="1" checked')
        self.invite()  # sent without the choice: nothing is closed
        self.assertEqual(self.opens(), {1, self.s2})
        shown = {f"sites_shown_{self.cid}": "1"}
        h, _ = self.invite(reset="1", **shown)
        self.assertEqual(self.opens(), {self.s2})
        self.assertIn("רשום גם ב", h)
        self.invite(**shown, **{f"sites_{self.cid}": "1"})
        self.assertEqual(self.opens(), {1, self.s2})
        with A.app.app_context():
            log = [r[0] for r in A.db().execute("SELECT action FROM audit_log WHERE site_id=1 AND detail LIKE '%ron@test.co%' ORDER BY id")]
        self.assertEqual(log, ["ביטול גישה לאתר", "מתן גישה לאתר"])

    def test_inviting_several_asks_before_anything_is_sent(self):
        self.join_first("יועצים")
        path = f"/sites/{self.s2}/contacts/invite"
        h, m = self.invite(path, ids=str(self.cid))
        m.assert_not_called()
        self.assertIn("עוד לא נשלח דבר", h)
        self.assertNotRegex(h, rf'name="sites_{self.cid}" value="1" checked')
        h, m = self.invite(path, ids=str(self.cid), confirmed="1", **{f"sites_shown_{self.cid}": "1", f"sites_{self.cid}": "1"})
        m.assert_called_once()
        self.assertEqual(self.opens(), {1, self.s2})

    def test_the_administrator_finds_access_nobody_approved(self):
        self.invite()
        self.join_first()
        admin = self.login("admin@test")
        h = admin.get("/admin").get_data(as_text=True)
        self.assertIn("בלי רישום של אישור (1)", h)
        self.assertEqual(self.opens(), {1, self.s2})  # only shown
        r = admin.post(f"/sites/1/contacts/{self.cid}/access", data={"access": "open", "next": "/admin"})
        self.assertTrue(r.headers["Location"].endswith("/admin"))
        self.assertNotIn("בלי רישום של אישור", admin.get("/admin").get_data(as_text=True))
        self.assertEqual(self.opens(), {1, self.s2})

"""One protocols page (31.12.2026): both addresses open it, what waits is first, rare actions are folded, permissions as before."""
import re

import app as A
from test_app import AppTestCase


class ProtocolsPageTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            for n in range(1, 13):
                d.execute("INSERT INTO meetings(site_id, kind, meeting_date, source_name, status, staged_rows) VALUES (1,?,?,?,'published','[{\"text\":\"a\"}]')",
                          ("שימור" if n == 12 else "ביצוע", f"2026-{n:02d}-05", f"p{n}.pdf"))
            d.execute("INSERT INTO meetings(site_id, kind, meeting_date, source_name, status, staged_rows) VALUES (1,'ביצוע','2026-12-20','draft.pdf','draft','[]')")
            self.rid = d.execute("INSERT INTO mail_review(site_id, filename, reason, status, received, kind) VALUES "
                                 "(1,'held.pdf','לא נמצא תאריך פגישה בקובץ','ממתין','2026-12-21','ביצוע')").lastrowid
            cid = d.execute("INSERT INTO contacts(email, first_name, password_hash) SELECT 'dev@x.test','דב',password_hash FROM contacts WHERE email='sup@test'").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (cid, A.PM_DEV))
            d.commit()

    def main(self, who, url):
        h = self.login(who).get(url).get_data(as_text=True)
        return re.sub(r'value="[0-9a-zA-Z_.\-]{40,}"', "", h[h.index("<main"):h.index("</main>")])

    def test_both_addresses_open_the_same_page(self):
        a, b = (self.main("sup@test", f"/sites/1/{p}").replace("/sites/1/protocol-desk", "/sites/1/protocols") for p in ("protocol-desk", "protocols"))
        self.assertEqual(a, b)
        self.assertIn(f'id="held-{self.rid}"', a)

    def test_order_waiting_then_list_then_rare_actions(self):
        h = self.main("sup@test", "/sites/1/protocol-desk")
        pos = [h.index(x) for x in ("העלאת פרוטוקול", 'id="waiting"', 'id="published"', "עוד פעולות", "פרסם הכל", "תיקון תאריכים וסוגים")]
        self.assertEqual(pos, sorted(pos))
        self.assertIn("עוד 2 פרוטוקולים קודמים", h)
        self.assertNotIn("מחיקת כל הפרוטוקולים", h)  # the administrator's only
        self.assertIn("מחיקת כל הפרוטוקולים", self.main("admin@test", "/sites/1/protocols"))

    def test_filter_by_month_and_kind(self):
        h = self.main("sup@test", "/sites/1/protocols?ym=2026-03")
        self.assertIn('datetime="2026-03-05"', h)
        self.assertNotIn('datetime="2026-04-05"', h)
        h = self.main("sup@test", "/sites/1/protocols?kind=שימור")
        self.assertEqual(h.count("<time "), 1)

    def test_who_reads_drafts_and_does_not_approve_sees_no_actions(self):
        h = self.main("dev@x.test", "/sites/1/protocols")
        self.assertIn("held.pdf", h)
        self.assertIn("draft", h)
        for x in ("mail-review", "protocols/publish", "held/dismiss", "drafts/delete", "העלאת פרוטוקול", "protocol-dates"):
            self.assertNotIn(x, h)
        self.assertEqual(self.login("dev@x.test").get("/sites/1/protocol-desk").status_code, 403)

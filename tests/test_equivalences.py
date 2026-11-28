"""Word and topic pairings: only the site's supervisor approves, separates or adds them.
Run from the app folder:  python -m unittest discover -s tests -v"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402


class EquivalenceTests(AppTestCase):
    def db_rows(self, sql, args=()):
        with A.app.app_context():
            return A.db().execute(sql, args).fetchall()

    def _eid(self, variant):
        return self.db_val("SELECT id FROM equivalences WHERE site_id=1 AND variant=?", (variant,))

    def _add_pending(self, variant, canonical, kind="topic"):
        with A.app.app_context():
            A.db().execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status) "
                           "VALUES (1,?,?,?,'ממתין')", (kind, variant, canonical))
            A.db().commit()

    def test_supervisor_adds_pair_and_it_is_approved(self):
        c = self.login("sup@test")
        r = c.post("/sites/1/equivalences/add",
                   data={"kind": "topic", "variant": "אינסטצליה", "canonical": "אינסטלציה"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE variant='אינסטצליה'"), "מאושר")
        with A.app.app_context():
            self.assertEqual(A.approved_equivalents(1), {"אינסטצליה": "אינסטלציה"})

    def test_pending_pair_is_not_used_until_approved(self):
        self._add_pending("תאום מערכוות", "תיאום מערכות")
        with A.app.app_context():
            self.assertEqual(A.approved_equivalents(1), {})
        c = self.login("sup@test")
        c.post(f"/sites/1/equivalences/{self._eid('תאום מערכוות')}/approve")
        with A.app.app_context():
            self.assertEqual(A.approved_equivalents(1), {"תאום מערכוות": "תיאום מערכות"})

    def test_approve_then_separate_removes_pair_from_use(self):
        self._add_pending("אלומניום", "אלומיניום")
        c = self.login("sup@test")
        eid = self._eid("אלומניום")
        c.post(f"/sites/1/equivalences/{eid}/approve")
        c.post(f"/sites/1/equivalences/{eid}/separate")
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE id=?", (eid,)), "הופרד")
        with A.app.app_context():
            self.assertEqual(A.approved_equivalents(1), {})

    def test_reject_is_recorded_and_not_used(self):
        self._add_pending("פיקוח", "פיתוח")
        c = self.login("sup@test")
        eid = self._eid("פיקוח")
        c.post(f"/sites/1/equivalences/{eid}/reject")
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE id=?", (eid,)), "נדחה")
        with A.app.app_context():
            self.assertEqual(A.approved_equivalents(1), {})

    def test_illegal_transition_is_refused(self):
        self._add_pending("קונסטרוציה", "קונסטרוקציה")
        c = self.login("sup@test")
        eid = self._eid("קונסטרוציה")
        # a pending pair cannot be separated: it was never approved
        r = c.post(f"/sites/1/equivalences/{eid}/separate")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE id=?", (eid,)), "ממתין")

    def test_owner_cannot_approve_or_add(self):
        self._add_pending("אנסטלציה", "אינסטלציה")
        eid = self._eid("אנסטלציה")
        owner = self.login("owner@test")
        self.assertIn(owner.post(f"/sites/1/equivalences/{eid}/approve").status_code, (302, 403))
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE id=?", (eid,)), "ממתין")
        r = owner.post("/sites/1/equivalences/add", data={"kind": "word", "variant": "א", "canonical": "ב"})
        self.assertIn(r.status_code, (302, 403))
        self.assertIsNone(self._eid("א"))

    def test_add_rejects_bad_input(self):
        c = self.login("sup@test")
        self.assertEqual(c.post("/sites/1/equivalences/add",
                                data={"kind": "bogus", "variant": "x y", "canonical": "z"}).status_code, 400)
        self.assertEqual(c.post("/sites/1/equivalences/add",
                                data={"kind": "topic", "variant": "same", "canonical": "same"}).status_code, 400)
        self.assertEqual(c.post("/sites/1/equivalences/add",
                                data={"kind": "topic", "variant": "", "canonical": "x"}).status_code, 400)

    def test_supervisor_page_renders_all_three_tables(self):
        self._add_pending("תיק דייר", "תיק דייר")
        self._add_pending("תיקי דייר", "תיק דייר")
        c = self.login("sup@test")
        r = c.get("/sites/1/equivalences")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("ממתינים לאישור", html)
        self.assertIn("מאושרים", html)
        self.assertIn("נדחו או הופרדו", html)
        self.assertIn("תיקי דייר", html)

    def test_seed_loads_pending_once_and_keeps_decisions(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('בית העמודים ')")
            A.db().commit()
        A.init_db()
        site_id = self.db_val("SELECT id FROM sites WHERE TRIM(name)='בית העמודים'")
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE site_id=? AND variant='אנסטלציה'",
                                     (site_id,)), "ממתין")
        # the supervisor approves one pair, then the app restarts: the decision stays and nothing is duplicated
        with A.app.app_context():
            A.db().execute("UPDATE equivalences SET status='מאושר' WHERE site_id=? AND variant='אנסטלציה'",
                           (site_id,))
            A.db().commit()
        count_before = self.db_val("SELECT COUNT(*) FROM equivalences WHERE site_id=?", (site_id,))
        A.init_db()
        self.assertEqual(self.db_val("SELECT status FROM equivalences WHERE site_id=? AND variant='אנסטלציה'",
                                     (site_id,)), "מאושר")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM equivalences WHERE site_id=?", (site_id,)), count_before)

    def test_admin_sees_pairings_of_all_sites_and_others_do_not(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אתר שני')")
            A.db().execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status) "
                           "VALUES (2,'word','מזגן','מיזוג','מאושר')")
            A.db().commit()
        self._add_pending("תיקי דייר", "תיק דייר")
        r = self.login("admin@test").get("/admin/equivalences")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("אתר שני", html)
        self.assertIn("מזגן", html)
        self.assertIn("תיקי דייר", html)
        self.assertEqual(self.login("sup@test").get("/admin/equivalences").status_code, 403)

    def test_new_site_starts_from_most_recently_updated_table(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('אתר ישן')")          # site 2: older decision
            d.execute("INSERT INTO sites(name) VALUES ('אתר מעודכן')")       # site 3: newer decision
            d.execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_at) "
                      "VALUES (2,'topic','ישן','ישן מאושר','מאושר','2026-01-01T10:00','2026-01-01T10:00')")
            d.execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_at) "
                      "VALUES (3,'topic','חדש','חדש מאושר','מאושר','2026-02-01T10:00','2026-02-01T10:00')")
            d.execute("INSERT INTO equivalences(site_id, kind, variant, canonical, status, created_at, decided_at) "
                      "VALUES (3,'topic','נדחה','בסיס','נדחה','2026-02-01T10:00','2026-02-02T09:00')")
            d.commit()
        c = self.login("admin@test")
        c.post("/sites/new", data={"name": "אתר חדש לגמרי"})
        new_id = self.db_val("SELECT id FROM sites WHERE name='אתר חדש לגמרי'")
        rows = {(r[0], r[1]) for r in self.db_rows(
            "SELECT variant, status FROM equivalences WHERE site_id=?", (new_id,))}
        self.assertEqual(rows, {("חדש", "מאושר"), ("נדחה", "נדחה")})

    def test_decisions_are_logged(self):
        self._add_pending("ביצוע", "ביצועים")
        c = self.login("sup@test")
        c.post(f"/sites/1/equivalences/{self._eid('ביצוע')}/approve")
        self.assertEqual(self.db_val("SELECT COUNT(*) FROM intake_log WHERE event='צימוד' AND site_id=1"), 1)

    def test_approved_variant_takes_canonical_topic_only_when_approved(self):
        recs = [{"topic": "ביצוע"}, {"topic": "ביצועים"}]
        self._add_pending("ביצוע", "ביצועים")
        with A.app.app_context():
            out = A.apply_topic_pairs(1, [dict(r) for r in recs])
        self.assertEqual([r["topic"] for r in out], ["ביצוע", "ביצועים"])  # pending: unchanged
        c = self.login("sup@test")
        c.post(f"/sites/1/equivalences/{self._eid('ביצוע')}/approve")
        with A.app.app_context():
            out = A.apply_topic_pairs(1, [dict(r) for r in recs])
        self.assertEqual([r["topic"] for r in out], ["ביצועים", "ביצועים"])

    def test_approved_word_pair_is_read_as_canonical_word_in_text(self):
        self._add_pending("דירים", "דיירים", kind="word")
        recs = [{"topic": "", "text": "שינוי דירים בקומה"}]
        with A.app.app_context():
            self.assertEqual(A.apply_word_pairs(1, [dict(recs[0])])[0]["text"], "שינוי דירים בקומה")
        c = self.login("sup@test")
        c.post(f"/sites/1/equivalences/{self._eid('דירים')}/approve")
        with A.app.app_context():
            self.assertEqual(A.apply_word_pairs(1, [dict(recs[0])])[0]["text"], "שינוי דיירים בקומה")

    def test_aged_threshold_is_one_value_of_thirty_days(self):
        self.assertEqual(A.AGED_DAYS, 30)


if __name__ == "__main__":
    unittest.main()

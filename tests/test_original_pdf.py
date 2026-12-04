"""The original PDF of every protocol draft is kept for one year, then deleted; the extracted rows stay."""
import datetime as dt
import os

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class OriginalPdfTests(AppTestCase):
    def _draft(self, d, day_saved):
        cur = d.execute("INSERT INTO meetings(site_id, kind, source_name, staged_rows, meeting_date, status) "
                        "VALUES (1, 'ביצוע', 'x.pdf', '[]', '01.12.26', 'draft')")
        mid = cur.lastrowid
        path = A.keep_original_pdf(1, mid, b"%PDF-1.4 test")
        d.execute("UPDATE meetings SET original_saved=? WHERE id=?", (day_saved, mid))
        d.commit()
        return mid, path

    def test_original_is_stored_with_the_draft(self):
        with A.app.app_context():
            mid, path = self._draft(A.db(), dt.date.today().isoformat())
            self.assertTrue(os.path.exists(path))
            self.assertEqual(A.db().execute("SELECT original_path FROM meetings WHERE id=?", (mid,)).fetchone()[0], path)

    def test_original_older_than_a_year_is_deleted_and_rows_stay(self):
        old = (dt.date.today() - dt.timedelta(days=A.PROTOCOL_ORIGINAL_DAYS + 1)).isoformat()
        with A.app.app_context():
            d = A.db()
            mid, path = self._draft(d, old)
            removed = A.purge_protocol_originals()
            row = d.execute("SELECT original_path, staged_rows FROM meetings WHERE id=?", (mid,)).fetchone()
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(path))
        self.assertIsNone(row[0])
        self.assertEqual(row[1], "[]")

    def test_recent_original_is_kept(self):
        with A.app.app_context():
            mid, path = self._draft(A.db(), dt.date.today().isoformat())
            self.assertEqual(A.purge_protocol_originals(), 0)
            self.assertTrue(os.path.exists(path))

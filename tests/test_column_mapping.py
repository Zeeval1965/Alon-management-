"""Protocol tables are read by their column labels. A table that cannot be read is reported, never
silently empty, and an admin's column mapping is used for that table's width."""
from unittest import mock

import protocol_parser as P
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class _Row:
    def __init__(self):
        self.bbox = None


class _Table:
    def __init__(self, data):
        self._data = data
        self.rows = [_Row() for _ in data]

    def extract(self):
        return self._data


class _Page:
    def __init__(self, data):
        self._table = _Table(data)
        self.images = []
        self.page_number = 1

    def find_tables(self):
        return [self._table]

    def extract_text(self):
        return ""


class _PDF:
    def __init__(self, pages):
        self.pages = pages

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _read(data, layout=None):
    with mock.patch.object(P.pdfplumber, "open", return_value=_PDF([_Page(data)])):
        return P.extract_rows_checked("fake.pdf", layout=layout)


class ColumnMappingTests(AppTestCase):
    def test_labelled_five_column_table_is_read_by_its_labels(self):
        header = ["יעד", "לטיפול", "משימה", "נושא", "#"]
        rows, unknown = _read([header, ["החלטה", "סאלח", "משימה טקסט", "ביצוע", "1"]])
        self.assertEqual(unknown, [])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["number"], "1")
        self.assertEqual(rows[0]["topic"], P.fix_visual("ביצוע"))
        self.assertEqual(rows[0]["task"], P.fix_visual("משימה טקסט"))

    def test_unreadable_table_is_reported_not_silently_empty(self):
        rows, unknown = _read([["א", "ב", "ג", "ד"], ["x", "y", "z", "1"]])
        self.assertEqual(rows, [])
        self.assertTrue(unknown)
        self.assertEqual(unknown[0], ["א", "ב", "ג", "ד"])  # the first row of the table, for the admin to see

    def test_admin_mapping_reads_an_unreadable_table(self):
        layout = ["target", "assignee", "task", "number"]
        rows, unknown = _read([["א", "ב", "ג", "ד"], ["החלטה", "סאלח", "משימה", "7"]], layout=layout)
        self.assertEqual(unknown, [])
        self.assertEqual(rows[0]["number"], "7")
        self.assertEqual(rows[0]["assignee"], P.fix_visual("סאלח"))

    def test_admin_page_offers_a_column_mapping_for_an_unreadable_table(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO mail_review(site_id, kind, reason, filename, status, file_path) "
                           "VALUES (1,'ביצוע','תבנית טבלה לא מזוהה: יש למפות את העמודות','x.pdf','ממתין','/tmp/mapping_review.pdf')")
            A.db().commit()
        with open("/tmp/mapping_review.pdf", "wb") as fh:
            fh.write(b"%PDF-1.4 fake")
        c = self.login("admin@test")
        with mock.patch.object(A, "extract_rows_checked", return_value=([], [["א", "ב", "ג", "ד"]])):
            html = c.get("/admin").get_data(as_text=True)
        self.assertIn('name="col_0"', html)
        self.assertIn('name="col_3"', html)

    def test_admin_page_survives_an_unreadable_stored_file(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO mail_review(site_id, kind, reason, filename, status, file_path) "
                           "VALUES (1,'ביצוע','תבנית טבלה לא מזוהה: יש למפות את העמודות','y.pdf','ממתין','/tmp/not_a_pdf.pdf')")
            A.db().commit()
        with open("/tmp/not_a_pdf.pdf", "wb") as fh:
            fh.write(b"not a pdf")
        c = self.login("admin@test")
        self.assertEqual(c.get("/admin").status_code, 200)

    def test_ingest_puts_an_unreadable_table_in_review_with_its_reason(self):
        with A.app.app_context():
            A.db().execute("UPDATE sites SET mail_keyword='הלל הזקן' WHERE id=1")
            A.db().commit()
        with mock.patch.object(A, "extract_rows", return_value=[]), \
             mock.patch.object(A, "extract_rows_checked", return_value=([], [["א", "ב", "ג", "ד"]])):
            with A.app.app_context():
                ids = A._ingest_pdf(1, b"%PDF-1.4 fake", "protocol.pdf", kind="ביצוע", mode="review")
                reasons = [r["reason"] for r in A.db().execute("SELECT reason FROM mail_review").fetchall()]
        self.assertEqual(ids, [])
        self.assertEqual(reasons, ["תבנית טבלה לא מזוהה: יש למפות את העמודות"])

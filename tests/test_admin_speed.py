"""The general admin page stays fast: a kept file's table headers are read from its PDF once, not on every
load, and the list of sites counts open and closed tasks with one query."""
import os

from test_app import AppTestCase
import app as A


class AdminPageSpeedTests(AppTestCase):
    def test_headers_are_read_once(self):
        folder = os.path.join(A.UPLOAD_DIR, "mail_review")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "t.pdf")
        with open(path, "wb") as f:
            f.write(b"%PDF")
        with A.app.app_context():
            A.db().execute("INSERT INTO mail_review(site_id, kind, reason, filename, file_path, status) "
                           "VALUES (1,'ביצוע','תבנית טבלה לא מזוהה: יש למפות את העמודות','t.pdf',?,'ממתין')", (path,))
            A.db().commit()
        calls = []
        real = A.extract_rows_checked
        A.extract_rows_checked = lambda p, *a, **k: (calls.append(p), ([], [["יעד", "משימה"]]))[1]
        try:
            c = self.login("admin@test")
            for _ in range(3):
                html = c.get("/admin").get_data(as_text=True)
        finally:
            A.extract_rows_checked = real
        self.assertEqual(len(calls), 1)
        self.assertIn("עמודה 1 (", html)
        self.assertIn("עמודה 2 (", html)

    def test_site_counts(self):
        with A.app.app_context():
            d = A.db()
            for i, st in enumerate(("פתוחה", "פתוחה", "בטיפול", "בוצע", "לידיעה")):
                d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1, ?, 'y', ?)", ("x%d" % i, st))
            d.commit()
            self.assertEqual(A.site_open_closed(1), {"open": 3, "closed": 1})
            kp = A.site_kpis(1)
            self.assertEqual((kp["open"], kp["closed"]), (3, 1))

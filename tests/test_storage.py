"""Pictures and attached files are kept where they last: next to the database, not in the code folder
that Render replaces at every deploy. The general admin page tells whether any are missing."""
import os
import subprocess
import sys
import tempfile

from test_app import AppTestCase
import app as A

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _upload_dir_with(env_extra):
    env = {k: v for k, v in os.environ.items() if k not in ("APP_UPLOAD_DIR", "APP_DB")}
    env.update({"APP_SECRET": "t", "APP_DEV_EMAIL": "owner@example.test"}, **env_extra)
    out = subprocess.run([sys.executable, "-c", "import app; print(app.UPLOAD_DIR)"], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=120)
    return out.stdout.strip().splitlines()[-1]


class UploadPlaceTests(AppTestCase):
    def test_default_is_next_to_the_database(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_upload_dir_with({"APP_DB": os.path.join(d, "app.db")}), os.path.join(d, "uploads"))

    def test_setting_wins(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(_upload_dir_with({"APP_DB": os.path.join(d, "app.db"), "APP_UPLOAD_DIR": "/x/files"}),
                             "/x/files")

    def test_old_files_are_copied_once_and_kept(self):
        with tempfile.TemporaryDirectory() as old, tempfile.TemporaryDirectory() as new:
            os.makedirs(os.path.join(old, "protocol_images", "1"))
            with open(os.path.join(old, "protocol_images", "1", "a.png"), "wb") as f:
                f.write(b"old")
            os.makedirs(os.path.join(new, "protocol_images", "1"))
            with open(os.path.join(new, "protocol_images", "1", "b.png"), "wb") as f:
                f.write(b"keep")
            with open(os.path.join(old, "protocol_images", "1", "b.png"), "wb") as f:
                f.write(b"older")
            self.assertEqual(A.bring_old_uploads(old, new), 1)
            with open(os.path.join(new, "protocol_images", "1", "a.png"), "rb") as f:
                self.assertEqual(f.read(), b"old")
            with open(os.path.join(new, "protocol_images", "1", "b.png"), "rb") as f:
                self.assertEqual(f.read(), b"keep")  # a file already there is never replaced
            self.assertEqual(A.bring_old_uploads(old, new), 0)
            self.assertEqual(A.bring_old_uploads(new, new), 0)
            self.assertEqual(A.bring_old_uploads(os.path.join(old, "none"), new), 0)

    def test_admin_page_reports_missing_pictures(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, text, status) VALUES (1, 'S1', 'x', 'פתוחה')")
            d.execute("INSERT INTO task_images(task_id, site_id, file) VALUES (1, 1, 'aaaaaaaaaaaaaaaa.png')")
            d.execute("INSERT INTO task_images(task_id, site_id, file) VALUES (1, 1, 'bbbbbbbbbbbbbbbb.png')")
            d.commit()
        folder = os.path.join(A.UPLOAD_DIR, "protocol_images", "1")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "aaaaaaaaaaaaaaaa.png"), "wb") as f:
            f.write(b"png")
        html = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertIn("שמירת תמונות וקבצים: יש בעיה", html)
        self.assertIn("תמונות מפרוטוקולים: 2", html)
        self.assertIn("1 חסרות בדיסק", html)
        self.assertIn("ליד מסד הנתונים", html)  # the tests keep files in a temporary folder, not in the code

    def test_admin_page_says_all_is_well(self):
        html = self.login("admin@test").get("/admin").get_data(as_text=True)
        self.assertIn("✓ שמירת תמונות וקבצים: תקין", html)


class LostReviewFileTests(AppTestCase):
    """A file kept for review whose PDF was lost (before the files moved to the disk) gets a clear message,
    not "page not found", and can still be dismissed from the protocols page."""

    def _review(self, path):
        with A.app.app_context():
            rid = A.db().execute("INSERT INTO mail_review(site_id, kind, reason, filename, file_path, status) "
                                 "VALUES (1, 'ביצוע', 'לא נמצא תאריך', 'תיאום 14.9.25.pdf', ?, 'ממתין')",
                                 (path,)).lastrowid
            A.db().commit()
            return rid

    def test_missing_file_says_so_and_can_be_dismissed(self):
        A.app.config["WTF_CSRF_ENABLED"] = False
        rid = self._review("/opt/render/project/src/uploads/mail_review/gone.pdf")
        c = self.login("admin@test")
        html = c.get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("הקובץ כבר לא שמור בשרת", html)
        r = c.post(f"/admin/mail-review/{rid}/ingest",
                   data={"kind": "ביצוע", "mode": "keep_both", "next": "/sites/1/protocols"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r.headers["Location"], "/sites/1/protocols")
        page = c.get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn("כבר לא שמור בשרת", page)
        self.assertIn("1 קבצים שממתינים לבדיקה חסרים בדיסק", c.get("/admin").get_data(as_text=True))
        r = c.post(f"/admin/mail-review/{rid}/dismiss", data={"next": "/sites/1/protocols"})
        self.assertEqual(r.headers["Location"], "/sites/1/protocols")
        with A.app.app_context():
            self.assertEqual(A.db().execute("SELECT status FROM mail_review WHERE id=?", (rid,)).fetchone()[0], "נדחה")
        # once handled, a second click explains instead of failing
        r = c.post(f"/admin/mail-review/{rid}/ingest",
                   data={"kind": "ביצוע", "mode": "keep_both", "next": "/sites/1/protocols"})
        self.assertEqual(r.status_code, 302)
        self.assertIn("כבר טופל", c.get("/sites/1/protocols").get_data(as_text=True))

    def test_file_is_found_after_the_folder_moved(self):
        folder = os.path.join(A.UPLOAD_DIR, "mail_review")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "here.pdf"), "wb") as f:
            f.write(b"%PDF")
        self.assertEqual(A.upload_file("/old/place/uploads/mail_review/here.pdf"), os.path.join(folder, "here.pdf"))
        self.assertIsNone(A.upload_file("/old/place/uploads/mail_review/none.pdf"))
        self.assertIsNone(A.upload_file(None))
        rid = self._review("/old/place/uploads/mail_review/here.pdf")
        html = self.login("admin@test").get("/sites/1/protocols").get_data(as_text=True)
        self.assertNotIn("הקובץ כבר לא שמור בשרת", html)
        self.assertTrue(rid)

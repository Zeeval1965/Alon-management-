"""Attaching a file or picture to a task: saved with the task, listed on its card, downloadable."""
import io
import os
import tempfile
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class TaskAttachmentTests(AppTestCase):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_dir = A.UPLOAD_DIR
        A.UPLOAD_DIR = self._tmp.name

    def tearDown(self):
        A.UPLOAD_DIR = self._orig_dir
        self._tmp.cleanup()
        super().tearDown()

    def _task(self, code="AT1"):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status) VALUES (1, ?, 'חשמל', 'משימה עם קובץ', 'בטיפול')", (code,))
            tid = d.execute("SELECT id FROM tasks WHERE public_no=?", (code,)).fetchone()[0]
            d.commit()
        return tid

    def _upload(self, client, tid, name, data=b"hello", next_="/sites/1/updates"):
        return client.post(f"/tasks/{tid}/attach",
                           data={"file": (io.BytesIO(data), name), "next": next_},
                           content_type="multipart/form-data")

    def test_supervisor_attaches_picture_and_it_is_saved_with_the_task(self):
        tid = self._task()
        c = self.login("sup@test")
        r = self._upload(c, tid, "photo.jpg", b"\xff\xd8fake")
        self.assertEqual(r.status_code, 302)
        with A.app.app_context():
            row = A.db().execute("SELECT * FROM task_attachments WHERE task_id=?", (tid,)).fetchone()
        self.assertEqual(row["original_name"], "photo.jpg")
        self.assertTrue(row["stored_name"].endswith(".jpg"))
        stored = os.path.join(A.UPLOAD_DIR, "task_files", "1", str(tid), row["stored_name"])
        self.assertTrue(os.path.isfile(stored))

    def test_attachment_is_downloadable(self):
        tid = self._task("AT2")
        c = self.login("sup@test")
        self._upload(c, tid, "שרטוט.pdf", b"%PDF-1.4 test")
        with A.app.app_context():
            att = A.db().execute("SELECT id FROM task_attachments WHERE task_id=?", (tid,)).fetchone()[0]
        r = c.get(f"/tasks/{tid}/attachments/{att}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data, b"%PDF-1.4 test")

    def test_unsupported_extension_is_refused(self):
        tid = self._task("AT3")
        c = self.login("sup@test")
        self._upload(c, tid, "virus.exe", b"MZ")
        with A.app.app_context():
            n = A.db().execute("SELECT COUNT(*) FROM task_attachments WHERE task_id=?", (tid,)).fetchone()[0]
        self.assertEqual(n, 0)

    def test_open_task_shows_attachment_and_upload_form_on_dashboard(self):
        tid = self._task("AT8")
        c = self.login("sup@test")
        self.assertIn(f"/tasks/{tid}/attach", c.get("/sites/1?full=1").get_data(as_text=True))
        self._upload(c, tid, "תוכנית.pdf", b"%PDF-1.4 x")
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("תוכנית.pdf", html)

    def test_caption_is_saved_shown_edited_and_cleared(self):
        tid = self._task("AT9")
        c = self.login("sup@test")
        c.post(f"/tasks/{tid}/attach", data={"file": (io.BytesIO(b"x"), "a.pdf"), "caption": "גרסה לאישור", "next": "/sites/1"},
               content_type="multipart/form-data")
        self.assertIn("גרסה לאישור", c.get("/sites/1?full=1").get_data(as_text=True))
        with A.app.app_context():
            att = A.db().execute("SELECT id FROM task_attachments WHERE task_id=?", (tid,)).fetchone()[0]
        c.post(f"/tasks/{tid}/attachments/{att}/caption", data={"caption": "גרסה 2", "next": "/sites/1"})
        html = c.get("/sites/1?full=1").get_data(as_text=True)
        self.assertIn("גרסה 2", html)
        self.assertNotIn("גרסה לאישור", html)
        c.post(f"/tasks/{tid}/attachments/{att}/caption", data={"caption": "  ", "next": "/sites/1"})
        with A.app.app_context():
            n = A.db().execute("SELECT COUNT(*) FROM task_attachment_captions WHERE attachment_id=?", (att,)).fetchone()[0]
        self.assertEqual(n, 0)

    def test_owner_cannot_change_caption(self):
        tid = self._task("AT10")
        c = self.login("sup@test")
        c.post(f"/tasks/{tid}/attach", data={"file": (io.BytesIO(b"x"), "a.pdf")}, content_type="multipart/form-data")
        with A.app.app_context():
            att = A.db().execute("SELECT id FROM task_attachments WHERE task_id=?", (tid,)).fetchone()[0]
        self.assertEqual(self.login("owner@test").post(f"/tasks/{tid}/attachments/{att}/caption", data={"caption": "x"}).status_code, 403)

    def test_owner_cannot_attach(self):
        tid = self._task("AT4")
        self.assertEqual(self._upload(self.login("owner@test"), tid, "a.pdf").status_code, 403)

    def test_unsafe_next_is_replaced_by_site_page(self):
        tid = self._task("AT5")
        c = self.login("sup@test")
        r = self._upload(c, tid, "a.pdf", next_="https://evil.example/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/sites/1", r.headers["Location"])
        self.assertNotIn("evil.example", r.headers["Location"])

    def test_attachment_of_another_task_is_not_served(self):
        tid = self._task("AT6")
        other = self._task("AT7")
        c = self.login("sup@test")
        self._upload(c, tid, "a.pdf", b"x")
        with A.app.app_context():
            att = A.db().execute("SELECT id FROM task_attachments WHERE task_id=?", (tid,)).fetchone()[0]
        self.assertEqual(c.get(f"/tasks/{other}/attachments/{att}").status_code, 404)

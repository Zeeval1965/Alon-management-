"""The intake queue: several protocols uploaded at once wait in a queue and are read one by one,
each with its own state; a bad file does not stop the others, and a job cut off by a restart goes on."""
import datetime as dt
import io
import os
import time

from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py

FETCH = {"X-Requested-With": "fetch", "Accept": "application/json"}


def _pdf(task="seal the roof"):
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas
    from reportlab.platypus import Table, TableStyle
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    t = Table([["target", "assignee", "task", "topic", "#"], ["15.12.26", "dani", task, "roof", "1"]],
              colWidths=[80, 80, 200, 80, 30])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, (0, 0, 0))]))
    t.wrapOn(c, w, h)
    t.drawOn(c, 40, h - 200)
    c.showPage()
    c.save()
    return buf.getvalue()


class IntakeQueueTests(AppTestCase):
    def _jobs(self):
        with A.app.app_context():
            return [dict(r) for r in A.db().execute("SELECT * FROM intake_jobs ORDER BY id").fetchall()]

    def _upload(self, c, files):
        return c.post("/sites/1/meetings/new", data={"kind": "ביצוע", "file": [(io.BytesIO(b), n) for n, b in files]},
                      content_type="multipart/form-data")

    def test_several_files_go_through_the_queue(self):
        c = self.login("admin@test")
        r = self._upload(c, [("סיכום 01.12.26.pdf", _pdf()), ("סיכום 08.12.26.pdf", _pdf("paint"))])
        self.assertEqual(r.status_code, 302)
        self.assertIn("/protocols#intake", r.headers["Location"])
        jobs = self._jobs()
        self.assertEqual([j["status"] for j in jobs], ["done", "done"])
        self.assertTrue(all(j["meeting_ids"] for j in jobs))
        self.assertFalse(any(os.path.exists(j["path"]) for j in jobs))  # the queue copy is removed after reading
        with A.app.app_context():
            days = [r[0] for r in A.db().execute("SELECT meeting_date FROM meetings WHERE status='draft' ORDER BY meeting_date")]
            log = [r[0] for r in A.db().execute("SELECT event FROM intake_log")]
        self.assertEqual(days, ["2026-12-01", "2026-12-08"])
        self.assertIn("העלאה לתור", log)
        self.assertIn("קליטה מהתור", log)
        html = c.get("/sites/1/protocols").get_data(as_text=True)
        self.assertIn('id="intake"', html)
        self.assertIn("נוצרה טיוטה אחת", html)

    def test_one_file_is_still_read_at_once(self):
        c = self.login("admin@test")
        r = self._upload(c, [("סיכום 01.12.26.pdf", _pdf())])
        self.assertIn("/review", r.headers["Location"])
        self.assertEqual(self._jobs(), [])

    def test_a_bad_file_does_not_stop_the_others(self):
        c = self.login("admin@test")
        self._upload(c, [("broken 01.12.26.pdf", b"not a pdf at all"), ("סיכום 08.12.26.pdf", _pdf())])
        jobs = self._jobs()
        self.assertIn(jobs[0]["status"], ("failed", "review"))
        self.assertEqual(jobs[1]["status"], "done")

    def test_the_same_file_twice_goes_to_review(self):
        c = self.login("admin@test")
        self._upload(c, [("a 01.12.26.pdf", _pdf()), ("a 01.12.26.pdf", _pdf())])
        self.assertEqual([j["status"] for j in self._jobs()], ["done", "review"])

    def test_two_summaries_of_one_date_are_both_kept(self):
        # several summaries of one date are normal (a planning meeting beside the site meeting)
        c = self.login("admin@test")
        self._upload(c, [("a 01.12.26.pdf", _pdf()), ("b 01.12.26.pdf", _pdf("other"))])
        self.assertEqual([j["status"] for j in self._jobs()], ["done", "done"])

    def test_enqueue_one_file_at_a_time_answers_json(self):
        c = self.login("admin@test")
        r = c.post("/sites/1/intake/enqueue", data={"kind": "ביצוע", "file": (io.BytesIO(_pdf()), "s 01.12.26.pdf")},
                   content_type="multipart/form-data", headers=FETCH)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(len(r.get_json()["ids"]), 1)
        d = c.get("/sites/1/intake/status").get_json()
        self.assertEqual(d["active"], 0)
        self.assertEqual(d["jobs"][0]["label"], "נקלט")

    def test_cut_off_job_goes_on_and_gives_up_after_three_tries(self):
        old = (dt.datetime.now() - dt.timedelta(hours=2)).isoformat(timespec="seconds")
        with A.app.app_context():
            folder = os.path.join(A.UPLOAD_DIR, "intake_queue", "1")
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, "x.pdf")
            with open(path, "wb") as f:
                f.write(_pdf())
            d = A.db()
            d.execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status, attempts, started_at) "
                      "VALUES (1,'ביצוע','s 01.12.26.pdf',?,'working',1,?)", (path, old))
            d.execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status, attempts, started_at) "
                      "VALUES (1,'ביצוע','t 08.12.26.pdf','/nowhere.pdf','working',3,?)", (old,))
            d.commit()
        self.assertEqual(A.run_intake_jobs(), 1)
        jobs = self._jobs()
        self.assertEqual(jobs[0]["status"], "done")
        self.assertEqual(jobs[1]["status"], "failed")
        self.assertIn("נקטעה", jobs[1]["result"])

    def test_only_one_file_is_read_at_a_time(self):
        now = dt.datetime.now().isoformat(timespec="seconds")
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status, attempts, started_at) "
                      "VALUES (1,'ביצוע','busy.pdf','/x.pdf','working',1,?)", (now,))
            d.execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status) VALUES (1,'ביצוע','next.pdf','/y.pdf','waiting')")
            d.commit()
        self.assertEqual(A.run_intake_jobs(), 0)
        self.assertEqual([j["status"] for j in self._jobs()], ["working", "waiting"])

    def test_retry_and_remove(self):
        c = self.login("admin@test")
        self._upload(c, [("broken 01.12.26.pdf", b"junk"), ("other 02.12.26.pdf", b"junk")])
        jobs = self._jobs()
        failed = [j for j in jobs if j["status"] == "failed"]
        if failed:
            jid = failed[0]["id"]
            self.assertEqual(c.post(f"/sites/1/intake/{jid}/retry").status_code, 302)
            self.assertEqual(self._jobs()[0]["attempts"], 1)  # read again at once in tests
        jid = jobs[0]["id"]
        self.assertEqual(c.post(f"/sites/1/intake/{jid}/remove").status_code, 302)
        self.assertNotIn(jid, [j["id"] for j in self._jobs()])

    def test_waiting_job_cannot_be_removed_and_other_site_cannot_touch_it(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('ורשה')")
            d.execute("INSERT INTO intake_jobs(site_id, kind, filename, path, status) VALUES (1,'ביצוע','w.pdf','/w.pdf','working')")
            d.commit()
        c = self.login("admin@test")
        jid = self._jobs()[0]["id"]
        self.assertEqual(c.post(f"/sites/1/intake/{jid}/remove").status_code, 400)
        self.assertEqual(c.post(f"/sites/2/intake/{jid}/remove").status_code, 404)
        self.assertEqual(c.post(f"/sites/2/intake/{jid}/retry").status_code, 404)

    def test_people_without_protocol_rights_cannot_use_the_queue(self):
        c = self.login("owner@test")
        r = c.post("/sites/1/intake/enqueue", data={"kind": "ביצוע", "file": (io.BytesIO(_pdf()), "s 01.12.26.pdf")},
                   content_type="multipart/form-data")
        self.assertEqual(r.status_code, 403)
        self.assertEqual(self._jobs(), [])

    def test_background_reader_runs_in_its_own_thread(self):
        A.app.config["INTAKE_THREAD"] = True
        try:
            c = self.login("admin@test")
            self._upload(c, [("a 01.12.26.pdf", _pdf()), ("b 08.12.26.pdf", _pdf("x"))])
            if A._intake_thread is not None:
                A._intake_thread.join(60)
        finally:
            A.app.config["INTAKE_THREAD"] = False
        self.assertEqual([j["status"] for j in self._jobs()], ["done", "done"])

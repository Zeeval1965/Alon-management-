"""Sites are kept apart: a second site's tasks, protocols, decisions, people, names and log never show on the
first site's pages, for the administrator or a site supervisor, and a supervisor of one site cannot open or
change the other site's things. Every GET page that takes a site, task, meeting or contact id is crawled."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


SKIP = {"static", "logout"}  # logging out would leave the rest of the crawl looking at the login page


class SiteIsolationTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name, mail_keyword) VALUES ('בית העמודים', 'עמודים')")
            self.sup2 = sup2 = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('zz@leak', 'ZZLEAKPERSON', 'ZZLEAKLAST')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (2, ?, 'קבלן')", (sup2,))
            self.s1c = s1c = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES ('a1@x', 'אריק', 'אחד')").lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (s1c,))
            self.ids = ids = {}
            for site, mark in ((1, "SITEONE"), (2, "ZZLEAK")):
                mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, title, status, meeting_date, staged_rows) VALUES (?, 'ביצוע', ?, ?, 'published', '2026-12-01', '[]')",
                                (site, f"{mark}.pdf", f"{mark} title")).lastrowid
                tid = d.execute("INSERT INTO tasks(site_id, public_no, topic, text, assignee_text, status, target_text, target_date, created_at) VALUES (?, '2026-12-01#1', 'אלומיניום', ?, ?, 'פתוחה', '01.01.26', '2026-01-01', '2026-11-01')",
                                (site, f"{mark} אלומיניום חלונות", "ZZLEAKPERSON" if site == 2 else "אריק")).lastrowid
                d.execute("INSERT INTO task_occurrences(task_id, meeting_id, topic, text) VALUES (?,?,?,?)", (tid, mid, "אלומיניום", f"{mark} אלומיניום"))
                d.execute("INSERT INTO task_targets(task_id, target_text) VALUES (?, '01.01.26')", (tid,))
                d.execute("INSERT INTO decisions(site_id, topic, text, decided_on) VALUES (?, 'אלומיניום', ?, '2026-12-01')", (site, f"{mark} החלטה אלומיניום"))
                d.execute("INSERT INTO audit_log(at, site_id, actor, action, detail) VALUES ('2026-12-01T10:00', ?, 'x', 'מחיקה', ?)", (site, mark))
                d.execute("INSERT INTO contact_aliases(site_id, alias, contact_id) VALUES (?, ?, ?)", (site, mark + "ALIAS", sup2 if site == 2 else s1c))
                d.execute("INSERT INTO mail_review(site_id, filename, status, subject, file_path) VALUES (?, ?, 'ממתין', ?, 'x')", (site, mark + ".pdf", mark))
                ids[site] = (mid, tid)
            d.execute("INSERT INTO task_assignments(task_id, contact_id) VALUES (?, ?)", (ids[2][1], sup2))
            d.commit()

    def _url(self, rule, sub):
        url = rule.rule
        for k, v in sub.items():
            url = url.replace(f"<int:{k}>", str(v)).replace(f"<{k}>", str(v))
        return url

    def _sub(self, site):
        mid, tid = self.ids[site]
        return {"site_id": site, "meeting_id": mid, "task_id": tid, "contact_id": self.s1c if site == 1 else self.sup2}

    def test_no_page_of_site_one_shows_site_two(self):
        sub = self._sub(1)
        extra = {"site_search": ["?q=אלומיניום&kind=הכל", "?q=אלומיניום", "?q=חלונות&kind=הכל", "?q=אלומיניום&kind=משימות", "?q=אלומיניום&kind=החלטות", f"?contact={self.sup2}&kind=הכל"],
                 "site_view": ["?topic=אלומיניום", "?f=late", "?f=moved", "?sort=late"]}
        crawled = 0
        for who in ("admin@test", "sup@test"):
            c = self.login(who)
            for rule in A.app.url_map.iter_rules():
                if "GET" not in rule.methods or rule.endpoint in SKIP or not set(rule.arguments) <= set(sub):
                    continue
                if not rule.arguments and who == "admin@test":
                    continue  # the administrator's own pages without a site (ניהול כללי) cover every site on purpose
                for q in [""] + extra.get(rule.endpoint, []):
                    r = c.get(self._url(rule, sub) + q)
                    crawled += 1
                    if r.mimetype in ("text/html", "application/json", "text/plain"):
                        self.assertFalse("ZZLEAK" in r.get_data(as_text=True), f"site two shows on {rule.endpoint}{q} for {who}")
        self.assertGreater(crawled, 100)
        self.assertEqual(200, c.get("/sites/1?full=1").status_code)  # still signed in at the end: the crawl saw real pages
        html = self.login("admin@test").get("/sites/1/search?q=אלומיניום&kind=הכל").get_data(as_text=True)
        self.assertIn("SITEONE", html)  # the search did find this site's own task

    def test_supervisor_of_one_site_cannot_open_or_change_the_other(self):
        c, sub = self.login("sup@test"), self._sub(2)
        for rule in A.app.url_map.iter_rules():
            if not rule.arguments or not set(rule.arguments) <= set(sub):
                continue
            if "GET" in rule.methods and rule.endpoint not in SKIP:
                r = c.get(self._url(rule, sub))
                if r.status_code == 200 and r.mimetype in ("text/html", "application/json"):
                    self.assertFalse("ZZLEAK" in r.get_data(as_text=True), f"site two opened by its outsider: {rule.endpoint}")
        before = self._state()
        for rule in A.app.url_map.iter_rules():
            if "POST" in rule.methods and rule.arguments and set(rule.arguments) <= set(sub):
                c.post(self._url(rule, sub), data={"status": "בוצע", "text": "HACK", "action": "publish", "main": str(self.ids[2][1]),
                                                   "member": str(self.ids[1][1]), "first_name": "HACK", "role": "קבלן"})
                self.assertEqual(before, self._state(), rule.endpoint)

    def _state(self):
        with A.app.app_context():
            d = A.db()
            return (tuple(d.execute("SELECT * FROM tasks WHERE site_id=2").fetchone()),
                    d.execute("SELECT COUNT(*) FROM task_assignments").fetchone()[0],
                    d.execute("SELECT COUNT(*) FROM memberships WHERE site_id=2").fetchone()[0],
                    d.execute("SELECT COUNT(*) FROM decisions WHERE site_id=2").fetchone()[0])


class MisfiledProtocolTests(AppTestCase):
    def test_title_naming_another_site_blocks_approval_until_confirmed(self):
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO sites(name) VALUES ('בית העמודים')")
            mid = d.execute("INSERT INTO meetings(site_id, kind, source_name, title, staged_rows, meeting_date) "
                            "VALUES (1, 'ביצוע', 'x.pdf', 'בית העמודים : סיכום פגישה', '[]', '2026-12-01')").lastrowid
            d.commit()
            self.assertEqual("בית העמודים", A.other_site_named(1, "בית העמודים : סיכום פגישה")["name"])
            self.assertIsNone(A.other_site_named(1, "הלל הזקן 14 : סיכום"))
            self.assertEqual(1, len(A.misfiled_meetings()))
        c = self.login("admin@test")
        self.assertIn("שימו לב", c.get(f"/meetings/{mid}/review").get_data(as_text=True))
        c.post(f"/meetings/{mid}/review", data={"action": "publish"})
        self.assertNotEqual("published", self.db_val("SELECT status FROM meetings WHERE id=?", (mid,)))
        self.assertIn("בית העמודים", c.get("/admin/misfiled-protocols").get_data(as_text=True))

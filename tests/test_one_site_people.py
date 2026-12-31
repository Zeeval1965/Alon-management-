"""Whoever is invited to one site sees that site only (user, 30.12.2026): no "בית", no site switcher, no other site's
name on any page, and nothing of another site by a direct address, even where they are listed there without access."""
import os
import re

from test_app import generate_password_hash
import test_site_isolation_crawl as crawl
import app as A

OTHER = ("ZZLEAK", "בית העמודים")
WORDS = ("כל האתרים", "אתרים שלך", "האתרים שלי")


class OneSitePeopleTests(crawl.SiteIsolationTests):
    # the crawl of the other class is not repeated here
    test_no_page_of_site_one_shows_site_two = None
    test_supervisor_of_one_site_cannot_open_or_change_the_other = None

    def person(self, role, second=1):
        """Someone on site one; on site two they are listed, with a confirmed task and a file there."""
        with A.app.app_context():
            d = A.db()
            for (old,) in d.execute("SELECT id FROM contacts WHERE email='yaron@test.co'").fetchall():
                for sql in ("DELETE FROM memberships WHERE contact_id=?", "DELETE FROM task_assignments WHERE contact_id=?", "DELETE FROM contacts WHERE id=?"):
                    d.execute(sql, (old,))
            cid = d.execute("INSERT INTO contacts(email, first_name, last_name, password_hash) VALUES ('yaron@test.co','ירון','כהן',?)",
                            (generate_password_hash("pw"),)).lastrowid
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1,?,?)", (cid, role))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role, no_access) VALUES (2,?,?,?)", (cid, role, second))
            for site in (1, 2):
                d.execute("INSERT INTO task_assignments(task_id, contact_id, confirmed, is_responsible) VALUES (?,?,1,1)", (self.ids[site][1], cid))
            d.commit()
        return self.login("yaron@test.co")

    def bar(self, c):
        h = c.get("/", follow_redirects=True).get_data(as_text=True)
        nav = re.search(r'<nav class="side".*?</nav>', h, re.S).group(0)
        return h, [x.strip() for x in re.findall(r"<a[^>]*>([^<]*)", nav)]

    def test_every_role_sees_one_site_only(self):
        for role, _ in A.SYSTEM_ROLE_LABELS:
            c = self.person(role)
            h, bar = self.bar(c)
            self.assertNotIn("בית", bar, role)
            self.assertNotIn('class="switch"', h, role)
            self.assertIn("הלל הזקן 14</b>", h, role)  # the bar names their site
            for site in (1, 2):
                sub = self._sub(site)
                for rule in A.app.url_map.iter_rules():
                    if "GET" not in rule.methods or rule.endpoint in ("static", "logout") or not set(rule.arguments) <= set(sub):
                        continue
                    r = c.get(self._url(rule, sub))
                    if site == 2 and rule.arguments:
                        self.assertIn(r.status_code, (403, 404), f"{rule.endpoint} {role}")
                    if r.status_code == 200 and r.mimetype in ("text/html", "application/json", "text/plain"):
                        body = r.get_data(as_text=True)
                        for w in OTHER + (WORDS if rule.endpoint in ("desk", "my_items") else ()):
                            self.assertNotIn(w, body, f"{rule.endpoint} {role}")
            self.assertEqual(c.get("/switch-site?to=2").status_code, 403)

    def test_no_role_changes_the_other_site(self):
        sub, before = self._sub(2), None
        for role, _ in A.SYSTEM_ROLE_LABELS:
            c = self.person(role)
            before = self._state()
            for rule in A.app.url_map.iter_rules():
                if "POST" in rule.methods and rule.arguments and set(rule.arguments) <= set(sub):
                    c.post(self._url(rule, sub), data={"status": "בוצע", "text": "HACK", "action": "publish", "site_id": 2,
                                                       "first_name": "HACK", "role": "קבלן", "site_role": "קבלן"})
                    self.assertEqual(before, self._state(), f"{rule.endpoint} {role}")

    def test_a_file_of_a_task_on_a_closed_site_is_closed(self):
        tid = self.ids[2][1]
        c = self.person("קבלן")
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO task_attachments(id, task_id, site_id, stored_name, original_name) VALUES (1,?,2,'a.txt','a.txt')", (tid,))
            d.commit()
            folder = A._task_files_dir(2, tid)
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, "a.txt"), "w") as fh:
                fh.write("ZZLEAK")
            with A.app.test_request_context():
                url = A.url_for("task_attachment_file", task_id=tid, att_id=1)
        self.assertEqual(c.get(url).status_code, 403)
        c = self.person("קבלן", second=0)
        self.assertEqual(c.get(url).status_code, 200)

    def test_two_approved_sites_keep_the_way_between_them(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אתר שלישי')")
            A.db().commit()
        h, bar = self.bar(self.person("קבלן", second=0))
        self.assertIn("ראשי", bar)
        picker = re.search(r'<form class="switch".*?</form>', h, re.S).group(0)
        self.assertIn("בית העמודים", picker)
        self.assertNotIn("אתר שלישי", h)

    def test_a_closed_site_sends_no_updates(self):
        self.person("מפקח")
        with A.app.app_context():
            to = {site: [r["email"] for r, _ in A.recipients_for_event(site)] for site in (1, 2)}
        self.assertIn("yaron@test.co", to[1])
        self.assertNotIn("yaron@test.co", to[2])

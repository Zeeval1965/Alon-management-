"""Four sites side by side: a person sees and changes only the sites they belong to, and nothing of one
site shows up in another (pages, tasks, protocols, people, links)."""
import re
import unittest
from werkzeug.security import generate_password_hash
from test_app import AppTestCase
import app as A

SITES = ["הלל הזקן 14", "בית העמודים", "ורשה", "בית כנסת צעירי איראן חולון"]


class SiteIsolationTests(AppTestCase):
    def setUp(self):
        super().setUp()  # site 1 = הלל הזקן 14; sup@test supervises it
        with A.app.app_context():
            d = A.db()
            self.site = {SITES[0]: 1}
            for name in SITES[1:]:
                self.site[name] = d.execute("INSERT INTO sites(name) VALUES (?)", (name,)).lastrowid
            people = {}
            for email in ("two@test", "warsaw@test"):
                people[email] = d.execute(
                    "INSERT INTO contacts(email, first_name, last_name, password_hash, is_admin) VALUES (?,?,?,?,0)",
                    (email, email.split("@")[0], "בדיקה", generate_password_hash("pw"))).lastrowid
            # two@test: supervisor of בית העמודים and ורשה. warsaw@test: contractor on ורשה only.
            self.amudim, self.warsaw, self.shul = self.site["בית העמודים"], self.site["ורשה"], self.site[SITES[3]]
            for sid in (self.amudim, self.warsaw):
                d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'מפקח')", (sid, people["two@test"]))
            d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (?,?,'קבלן')", (self.warsaw, people["warsaw@test"]))
            self.warsaw_person = people["warsaw@test"]
            self.task, self.meeting = {}, {}
            for name, sid in self.site.items():
                self.meeting[sid] = d.execute(
                    "INSERT INTO meetings(site_id, kind, status, meeting_date) VALUES (?,'ביצוע','published','2026-11-16')", (sid,)).lastrowid
                self.task[sid] = d.execute(
                    "INSERT INTO tasks(site_id, public_no, topic, text, status, last_meeting_id) VALUES (?,?,?,?, 'פתוחה', ?)",
                    (sid, f"T{sid}", "בדיקה", f"משימה ייחודית של {name}", self.meeting[sid])).lastrowid
            d.commit()

    # ---- what each person may open

    def test_sites_list_and_choice_show_only_own_sites(self):
        c = self.login("two@test")
        html = c.get("/choose-site").get_data(as_text=True)
        self.assertIn("בית העמודים", html)
        self.assertIn("ורשה", html)
        self.assertNotIn("הלל הזקן 14", html)
        self.assertNotIn("בית כנסת", html)
        self.assertEqual(c.get(f"/switch-site?to={self.shul}").status_code, 403)
        self.assertEqual(c.get("/switch-site?to=1").status_code, 403)

    def test_every_site_page_refuses_a_person_of_another_site(self):
        """Every GET page under /sites/<id>/ is closed to someone who has no role on that site."""
        c = self.login("two@test")
        checked = 0
        for rule in A.app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.arguments != {"site_id"}:
                continue
            for sid in (1, self.shul):
                url = rule.rule.replace("<int:site_id>", str(sid))
                code = c.get(url).status_code
                self.assertIn(code, (403, 404), f"{url} answered {code}")
                checked += 1
        self.assertGreater(checked, 40)

    def test_task_and_protocol_pages_of_another_site_are_closed(self):
        c = self.login("two@test")
        other_task, other_meeting = self.task[self.shul], self.meeting[self.shul]
        for rule in A.app.url_map.iter_rules():
            if "GET" not in rule.methods or rule.arguments not in ({"task_id"}, {"meeting_id"}):
                continue
            url = rule.rule.replace("<int:task_id>", str(other_task)).replace("<int:meeting_id>", str(other_meeting))
            self.assertIn(c.get(url).status_code, (403, 404), url)
        for url, data in ((f"/tasks/{other_task}/status", {"status": "בוצע"}),
                          (f"/tasks/{other_task}/edit", {"text": "x", "status": "פתוחה"}),
                          (f"/tasks/{other_task}/release", {}),
                          (f"/tasks/{other_task}/cancel", {})):
            self.assertIn(c.post(url, data=data).status_code, (403, 404), url)
        self.assertEqual(self.db_val("SELECT status FROM tasks WHERE id=?", (other_task,)), "פתוחה")

    def test_contractor_of_one_site_sees_nothing_of_the_others(self):
        c = self.login("warsaw@test")
        self.assertEqual(c.get(f"/sites/{self.warsaw}?f=all").status_code, 200)
        for sid in (1, self.amudim, self.shul):
            self.assertIn(c.get(f"/sites/{sid}?full=1").status_code, (403, 404))

    # ---- nothing of one site inside another

    def test_site_pages_hold_only_their_own_tasks(self):
        c = self.login("admin@test")
        for name, sid in self.site.items():
            html = c.get(f"/sites/{sid}?full=1").get_data(as_text=True)
            html += c.get(f"/sites/{sid}/search?q=משימה").get_data(as_text=True)
            for other, osid in self.site.items():
                if osid != sid:
                    self.assertNotIn(f"ייחודית של {other}", html, f"{other} inside {name}")
            self.assertIn(f"משימה ייחודית של {name}", html)

    def test_people_of_one_site_are_not_shown_or_assignable_on_another(self):
        c = self.login("admin@test")
        html = c.get(f"/sites/{self.amudim}/contacts").get_data(as_text=True)
        self.assertNotIn("warsaw@test", html)
        self.assertEqual(c.get(f"/sites/{self.amudim}/contacts/{self.warsaw_person}").status_code, 404)
        r = c.post(f"/tasks/{self.task[self.amudim]}/assign", data={"contact_id": self.warsaw_person})
        self.assertEqual(r.status_code, 400)

    def test_a_task_cannot_be_linked_under_a_task_of_another_site(self):
        c = self.login("two@test")
        r = c.post(f"/sites/{self.amudim}/subitems/link",
                   data={"main": self.task[self.amudim], "member": self.task[self.warsaw]})
        self.assertEqual(r.status_code, 400)
        self.assertIsNone(self.db_val("SELECT parent_task_id FROM tasks WHERE id=?", (self.task[self.warsaw],)))

    def test_moving_between_sites_follows_the_address(self):
        """Two tabs on two sites: each page shows its own site, whatever was opened last."""
        c = self.login("two@test")
        c.get(f"/sites/{self.warsaw}?f=all")
        html = c.get(f"/sites/{self.amudim}?f=all").get_data(as_text=True)
        self.assertIn("משימה ייחודית של בית העמודים", html)
        c.get(f"/sites/{self.warsaw}?f=all")  # the other tab
        html = c.get(f"/sites/{self.amudim}/search?q=משימה").get_data(as_text=True)
        self.assertIn("ייחודית של בית העמודים", html)  # the search word itself is highlighted (<mark>)
        self.assertNotIn("ייחודית של ורשה", html)
        picker = re.search(r'<select name="to".*?</select>', html, re.S).group(0)
        self.assertIn(f'<option value="{self.amudim}" selected>', picker)


if __name__ == "__main__":
    unittest.main()

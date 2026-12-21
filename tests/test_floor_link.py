"""Decisions, information and tasks are tied to a building and a floor by their wording, the supervisor may correct it,
and an open task of the floor in work or the next one is suggested as 'עלולה לעכב' (approved 21.12.2026)."""
from test_app import AppTestCase
import app as A
A.app.config["WTF_CSRF_ENABLED"] = False


def two_buildings(d, site=1):
    """Three invoices: 44 is cast upwards (floor 1 under way), 46 from the ground down (basement 1 under way)."""
    items = {"02.01.01.001": ("עבודות בטון התבור 44", "רפסודה", [100, 100, 100]),
             "02.01.01.002": ("עבודות בטון התבור 44", "קומת קרקע", [0, 100, 100]),
             "02.01.01.003": ("עבודות בטון התבור 44", "קומה 1", [0, 0, 80]),
             "02.01.01.004": ("עבודות בטון התבור 44", "קומה 2", [0, 0, 2]),
             "02.02.01.001": ("עבודות בטון התבור 46", "רפסודה", [0, 0, 0]),
             "02.02.01.002": ("עבודות בטון התבור 46", "מרתף -2", [0, 0, 0]),
             "02.02.01.003": ("עבודות בטון התבור 46", "מרתף -1", [0, 0, 50]),
             "02.02.01.004": ("עבודות בטון התבור 46", "קומת קרקע", [100, 100, 100])}
    for n in range(3):
        d.execute("INSERT INTO invoices(site_id, invoice_no, month, file_name, created_at) VALUES (?,?,?,'x','x')",
                  (site, n + 1, f"2026-{9 + n:02d}"))
        for code, (ch, desc, pct) in items.items():
            d.execute("INSERT INTO invoice_items(site_id, invoice_no, code, chapter, description, pct, amount, cum) "
                      "VALUES (?,?,?,?,?,?,100,?)", (site, n + 1, code, ch, desc, pct[n], pct[n]))
    for ch in ("עבודות בטון התבור 44", "עבודות בטון התבור 46"):
        d.execute("INSERT INTO invoice_chapters(site_id, chapter, approved_at) VALUES (?,?,'x')", (site, ch))


def add_task(d, text, status="פתוחה", topic="שלד", target="", site=1):
    n = d.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] + 1
    return d.execute("INSERT INTO tasks(site_id, public_no, topic, text, status, target_text, target_date, created_at) "
                     "VALUES (?,?,?,?,?,?,?,'2026-11-01')", (site, f"2026-11-01#{n}", topic, text, status, target,
                                                             A.current_target_date(target))).lastrowid


class FloorLink(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            two_buildings(A.db())
            self.t = add_task(A.db(), "לאשר תבניות תקרת קומה 2 בבניין 44")
            self.far = add_task(A.db(), "פיר מעלית קומה 6 בבניין 44")
            A.db().commit()

    def test_floors_in_the_wording(self):
        for text, want in (("קומה 2", ["f2"]), ("קומות 2-4", ["f2", "f3", "f4"]), ("קומות 1, 2 ו-3", ["f1", "f2", "f3"]),
                           ("קומות 2 עד 4", ["f2", "f3", "f4"]), ("קומה שלישית", ["f3"]), ("בקומה השנייה", ["f2"]),
                           ("קומה ב'", ["f2"]), ("מרתף -2", ["b2"]), ("מרתפים 1-3", ["b3", "b2", "b1"]),
                           ("קומה מינוס 1", ["b1"]), ("קומות -1, -2", ["b2", "b1"]), ("קומת קרקע", ["g"]),
                           ("דוח קרקע", []), ("בגג התבור 44", ["roof"]), ("גגון", []), ("קומה 2 ו-20 ס\"מ", ["f2"]),
                           ("עד 12.11.26", []), ("רפסודה 46", ["raft"]), ("", [])):
            self.assertEqual(A.floors_in(text), want, text)

    def test_floor_in_work_and_the_next(self):
        with A.app.app_context():
            f = A.site_floors(1)
        self.assertEqual((f["44"]["now"], f["44"]["next"]), (["f1"], "f2"))  # 2% is an advance, not a start
        self.assertEqual((f["46"]["now"], f["46"]["next"]), (["b1"], "b2"))  # built downwards

    def test_next_floor_directions(self):
        nf = lambda order, started: A.next_floor({k: 0 for k in order}, started)
        self.assertEqual(nf(["raft", "g", "f1"], {}), "raft")
        self.assertEqual(nf(["raft", "g", "f1"], {"raft": 0, "g": 1, "f1": 2}), "roof")
        self.assertEqual(nf(["b2", "b1", "g", "f1", "f2"], {"g": 0, "b1": 1}), "b2")
        self.assertEqual(nf(["b2", "b1", "g", "f1", "f2"], {"g": 0, "f1": 1}), "f2")

    def test_a_number_that_is_no_building_is_not_one(self):
        with A.app.app_context():
            f = A.site_floors(1)
            t = A.db().execute("SELECT * FROM tasks WHERE id=?", (add_task(A.db(), "הגבהה ב-46 ס\"מ בגג התבור 44"),)).fetchone()
            self.assertEqual(A.task_place_of(t, f)["floors"], ["roof"])
            t = A.db().execute("SELECT * FROM tasks WHERE id=?", (add_task(A.db(), "פתח 20 ס\"מ בקומה 1"),)).fetchone()
            p = A.task_place_of(t, f)
            self.assertEqual((p["building"], A.place_near(p, f)), ("", [("44", "f1")]))

    def _state(self, tid):
        with A.app.app_context():
            f, t = A.site_floors(1), A.db().execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone()
            return A.block_state(t, A.task_place_of(t, f), f)

    def test_suggested_then_decided_by_the_supervisor(self):
        self.assertEqual((self._state(self.t), self._state(self.far)), ("suggest", ""))
        c = self.login("sup@test")
        self.assertIn("אולי מעכבת", c.get(f"/tasks/{self.t}").get_data(as_text=True))
        c.post(f"/tasks/{self.t}/blocks", data={"value": "0"})
        self.assertEqual(self._state(self.t), "")
        c.post(f"/tasks/{self.far}/blocks", data={"value": "1"})
        self.assertEqual(self._state(self.far), "yes")
        c.post(f"/tasks/{self.far}/status", data={"status": "בוצע"})
        self.assertEqual(self._state(self.far), "")  # done: holds nothing up

    def test_supervisor_corrects_the_floor(self):
        c = self.login("sup@test")
        c.post(f"/tasks/{self.t}/place", data={"building": "44", "floor": "f3"})  # not a floor of the invoices
        self.assertEqual(self._state(self.t), "suggest")
        c.post(f"/tasks/{self.t}/place", data={"building": "46", "floor": "raft"})
        self.assertEqual(self._state(self.t), "")
        self.assertIn("התבור 46 · רפסודה", c.get(f"/tasks/{self.t}").get_data(as_text=True))
        c.post(f"/tasks/{self.t}/place", data={"auto": "1", "building": "46", "floor": "raft"})
        self.assertEqual(self._state(self.t), "suggest")

    def test_readers_see_the_mark_but_do_not_change_it(self):
        c = self.login("cons@test")
        self.assertEqual(c.post(f"/tasks/{self.t}/blocks", data={"value": "1"}).status_code, 403)
        self.assertEqual(c.post(f"/tasks/{self.t}/place", data={"floor": "f1"}).status_code, 403)
        self.assertNotIn("אולי מעכבת", c.get(f"/tasks/{self.t}").get_data(as_text=True))  # a suggestion is the supervisor's
        self.login("sup@test").post(f"/tasks/{self.t}/blocks", data={"value": "1"})
        self.assertIn("עלולה לעכב", self.login("cons@test").get(f"/tasks/{self.t}").get_data(as_text=True))

    def test_merging_keeps_the_mark(self):
        with A.app.app_context():
            A.db().execute("UPDATE tasks SET blocks=1 WHERE id=?", (self.far,))
            A.merge_tasks(self.t, [self.far], "בדיקה")
            self.assertEqual(A.db().execute("SELECT blocks FROM tasks WHERE id=?", (self.t,)).fetchone()[0], 1)

    def test_a_site_without_invoices_still_shows_the_floor(self):
        with A.app.app_context():
            A.db().execute("INSERT INTO sites(name) VALUES ('אתר בלי חשבון')")
            sid = A.db().execute("SELECT MAX(id) FROM sites").fetchone()[0]
            tid = add_task(A.db(), "בדיקה בקומה 2", site=sid)
            A.db().commit()
        r = self.login("admin@test").get(f"/tasks/{tid}")
        self.assertIn("קומה 2", r.get_data(as_text=True))
        self.assertNotIn("בניין וקומה", r.get_data(as_text=True))

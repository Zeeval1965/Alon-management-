"""A plan uploaded in the app is kept in Drive too, in its folder, once; and the plans page shows where a new plan is."""
import json
import os
import urllib.parse
from unittest import mock

import app as A
import drive_keep as K
import plan_docs as P
import test_plan_register as T
from test_plan_register import sheet

ROOT = "1AbCdEfGhIjKl"
CLIENT = json.dumps({"web": {"client_id": "cid", "client_secret": "very-secret"}})


class Keep(T.Register):
    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"GOOGLE_OAUTH_CLIENT_JSON": CLIENT})
        env.start()
        self.addCleanup(env.stop)
        self.added, self.tree, self.content = [], [], {}
        for p in (mock.patch.object(K, "_service", return_value="svc"), mock.patch.object(K.drive_storage, "add_file", side_effect=self.add),
                  mock.patch.object(K.drive_storage, "ensure_folder", side_effect=lambda svc, parent, name: f"{parent}/{name}"),
                  mock.patch.object(P.drive_storage, "can_read", return_value=True), mock.patch.object(P.drive_storage, "folder_name", return_value="בית"),
                  mock.patch.object(P.drive_storage, "list_tree", side_effect=lambda i, svc=None: [dict(f) for f in self.tree]),
                  mock.patch.object(P.drive_storage, "download", side_effect=lambda i: self.content[i])):
            p.start()
            self.addCleanup(p.stop)
        with A.app.app_context():
            for k in ("44", "46"):
                A.db().execute("INSERT INTO plan_buildings(site_id, name, key) VALUES (1,?,?)", (f"התבור {k}", k))
            A.db().commit()

    def add(self, svc, parent, name, data):
        f = {"id": f"up{len(self.added)}", "name": name, "size": str(len(data)), "md5Checksum": K.hashlib.md5(data).hexdigest(), "webViewLink": f"https://drive.google.com/x{len(self.added)}"}
        self.added.append((parent, name))
        top = parent.split("/")[0]
        self.tree.append({**f, "folders": [parent], "folder_ids": [top], "parent": parent})
        self.content[f["id"]] = data
        return f

    def in_drive(self, i, title, no, folders, old=False):
        data = b"%PDF-1.4 " + i.encode()
        self.sheets[data] = sheet(title, "", no, discipline="אדריכל", office="", building=folders[1], edition="1")
        self.content[i] = data
        names = folders + (["OLD"] if old else [])
        self.tree.append({"id": i, "name": i + ".pdf", "size": "9", "md5Checksum": K.hashlib.md5(data).hexdigest(), "folders": names,
                          "folder_ids": ["/".join(names[:k + 1]) for k in range(len(names))], "parent": "/".join(names)})

    def link(self, c):
        c.post("/sites/1/plans/settings", data={"action": "drive", "folder": ROOT})
        c.post("/sites/1/plans/scan")

    def connect(self):
        with A.app.app_context():
            K._set(**{K.TOKEN_KEY: K._box().encrypt(b"refresh-me").decode()})

    def facades(self, **more):
        return sheet("חזיתות אחוריות", "", "AVD04A", discipline="אדריכל", office="", building="התבור 46", edition="28", **more)

    def test_an_uploaded_plan_goes_beside_its_like_and_is_not_taken_in_again(self):
        self.in_drive("a", "חזית צפונית", "60", ["אדריכלות", "התבור 44"])
        self.in_drive("b", "חזית דרומית", "AVD04", ["אדריכלות", "התבור 46"])
        self.in_drive("c", "חזית ישנה", "AVD09", ["אדריכלות", "התבור 46"], old=True)
        c = self.login("sup@test")
        self.link(c)
        self.connect()
        self.send(c, self.facades(), name="AVD04A.pdf")
        self.assertEqual([("אדריכלות/התבור 46", "AVD04A.pdf")], self.added)
        n = self.rows("SELECT COUNT(*) FROM plan_editions")
        c.post("/sites/1/plans/scan")
        c.post("/sites/1/plans/scan")
        self.assertEqual((n, 1), (self.rows("SELECT COUNT(*) FROM plan_editions"), len(self.added)))
        self.assertEqual([("https://drive.google.com/x0", 1, None)], self.rows("SELECT drive_url, drive_live, gone FROM plan_editions WHERE original_name='AVD04A.pdf'"))
        self.assertEqual([], self.rows("SELECT 1 FROM app_settings WHERE key=?", K.BUSY_KEY))

    def test_a_file_the_person_also_put_in_drive_is_only_linked(self):
        c = self.login("sup@test")
        self.link(c)
        self.send(c, self.facades(), name="AVD04A.pdf")
        page = c.get("/sites/1/plans?part=admin").get_data(as_text=True)
        self.assertIn("קובץ שמועלה כאן לא נשמר בדרייב", page)
        self.assertIn("קובץ אחד שהועלה באתר עוד לא נמצא", page)
        data = next(d for d in self.sheets if b"AVD04A" in d)
        self.tree.append({"id": "mine", "name": "other name.pdf", "size": "9", "md5Checksum": K.hashlib.md5(data).hexdigest(), "folders": ["אדריכלות"], "folder_ids": ["x"], "parent": "x"})
        self.content["mine"] = data
        self.connect()
        c.post("/sites/1/plans/scan")
        self.assertEqual([], self.added)
        self.assertEqual([("mine", "upload")], self.rows("SELECT drive_file_id, source FROM plan_editions"))

    def test_folders_are_opened_when_there_is_none_and_a_failure_waits(self):
        c = self.login("sup@test")
        self.link(c)
        self.connect()
        with mock.patch.object(K.drive_storage, "add_file", side_effect=K.RefreshError("x")):
            self.send(c, self.facades(), name="AVD04A.pdf")
            self.assertIn(K.LOST, c.get("/sites/1/plans?part=admin").get_data(as_text=True))
            self.assertIn(K.LOST, c.get("/sites/1/plans/settings").get_data(as_text=True))
        c.post("/sites/1/plans/scan")
        self.assertEqual([(f"{ROOT}/אדריכל/התבור 46", "AVD04A.pdf")], self.added)
        self.assertNotIn(K.LOST, c.get("/sites/1/plans?part=admin").get_data(as_text=True))

    def test_the_drive_api_is_off_in_the_project_of_the_client(self):
        off = K.HttpError(mock.Mock(status=403, reason="x"), b'{"error": {"errors": [{"reason": "accessNotConfigured"}]}}')
        c = self.login("sup@test")
        self.link(c)
        self.connect()
        with mock.patch.object(K.drive_storage, "add_file", side_effect=off), mock.patch.dict(os.environ, {"GOOGLE_OAUTH_CLIENT_JSON": CLIENT.replace("cid", "123-abc.apps")}):
            self.send(c, self.facades(), name="AVD04A.pdf")
            html = c.get("/sites/1/plans/settings").get_data(as_text=True)
        self.assertIn(K.API_OFF, html)
        self.assertIn("drive.googleapis.com?project=123", html)

    def test_connecting(self):
        sup, c = self.login("sup@test"), self.login("admin@test")
        self.assertEqual(403, sup.post("/sites/1/plans/drive/connect").status_code)
        self.assertEqual(403, sup.get("/drive/connected?state=x&code=y").status_code)
        go = c.post("/sites/1/plans/drive/connect")
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(go.location).query))
        self.assertEqual((K.SCOPE, "offline"), (q["scope"], q["access_type"]))
        self.assertTrue(q["redirect_uri"].endswith("/drive/connected"))
        self.assertNotIn("very-secret", go.location)
        with mock.patch.object(K, "_post", return_value={"scope": K.SCOPE, "refresh_token": "refresh-me"}) as post:
            self.assertEqual(400, c.get("/drive/connected?state=other&code=y").status_code)
            self.assertFalse(post.called)
            state = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(c.post("/sites/1/plans/drive/connect").location).query))["state"]
            self.assertEqual(302, c.get(f"/drive/connected?state={state}&code=y").status_code)
        kept = self.rows("SELECT value FROM app_settings WHERE key=?", K.TOKEN_KEY)[0][0]
        self.assertNotIn("refresh-me", kept)
        with A.app.app_context():
            self.assertEqual("refresh-me", K._token())
        page = c.get("/sites/1/plans/settings").get_data(as_text=True)
        self.assertIn("ניתוק", page)
        self.assertNotIn("very-secret", page)
        with mock.patch.object(K, "_post"):
            c.post("/sites/1/plans/drive/disconnect")
        with A.app.app_context():
            self.assertFalse(K.connected())

    def test_the_page_opens_where_the_new_plan_is_and_says_which_building(self):
        self.in_drive("a", "חזית צפונית", "60", ["אדריכלות", "התבור 44"])
        c = self.login("sup@test")
        self.link(c)
        c.get("/sites/1/plans")
        with A.app.app_context():
            A.db().execute("UPDATE bar_visits SET mark=json_set(mark,'$.at','2999-01-01'), prev=json_set(prev,'$.at','2999-01-01')")
            A.db().commit()
        self.assertIn("חזיתות וחתכים · התבור 44", c.get("/sites/1/plans?part=plans").get_data(as_text=True))
        with A.app.app_context():
            A.db().execute("UPDATE plan_editions SET uploaded_at='2020-01-01T00:00:00'")
            A.db().execute("UPDATE plan_intake SET done_at='2020-01-01T00:00:00'")
            A.db().execute("UPDATE bar_visits SET mark=json_set(mark,'$.at','2021-01-01T00:00:00'), prev=json_set(prev,'$.at','2021-01-01T00:00:00')")
            A.db().commit()
        self.send(c, self.facades(), name="AVD04A.pdf")
        doc = self.rows("SELECT id FROM plan_docs WHERE sheet_no='AVD04A'")[0][0]
        html = c.get("/sites/1/plans?part=plans").get_data(as_text=True)
        self.assertIn("חזיתות וחתכים · התבור 46", html)
        self.assertIn(f'id="p-{doc}"', html)
        self.assertIn(f"/sites/1/plans?b=2#p-{doc}", html)

    def test_facades_and_sections_are_in_their_group_whatever_they_were_read_as(self):
        g = lambda kind, title: P._group_of({"kind": kind, "title": title, "sheet": "AVD04A", "discipline": "אדריכל", "level": None})
        for kind, title in (("תוכנית", "חזיתות אחוריות"), (P.R.DETAIL, "חזיתות אחוריות"), (P.R.SCHEME, "חתך א-א"), ("תוכנית", "חתכי מעטפת"), ("תוכנית", "גיליון פרטי חזית")):
            self.assertEqual(P.GROUPS[0], g(kind, title), title)
        self.assertEqual(P.GROUPS[2], g(P.R.DETAIL, "פרט חזית"))


for _name in [n for n in dir(T.Register) if n.startswith("test_")]:
    setattr(Keep, _name, None)  # only its tools are used here

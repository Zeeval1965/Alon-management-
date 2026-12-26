"""The site installs as an app: Chrome/Edge find a manifest and a service worker, every page links them,
and the top bar has a hidden "התקנת האפליקציה" button that the page shows only where installing is possible."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from test_app import AppTestCase
import app as A


class InstallAppTests(AppTestCase):
    def test_manifest_is_public_and_complete(self):
        r = A.app.test_client().get("/manifest.webmanifest")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/manifest+json")
        m = json.loads(r.get_data(as_text=True))
        self.assertEqual(m["name"], A.APP_NAME)
        self.assertEqual(m["short_name"], A.APP_SHORT_NAME)
        self.assertEqual((m["start_url"], m["display"], m["dir"], m["lang"]), ("/", "standalone", "rtl", "he"))
        sizes = {(i["sizes"], i["purpose"]) for i in m["icons"]}
        self.assertTrue({("192x192", "any"), ("512x512", "any"), ("512x512", "maskable")} <= sizes)

    def test_every_icon_exists(self):
        m = json.loads(A.app.test_client().get("/manifest.webmanifest").get_data(as_text=True))
        c = A.app.test_client()
        for icon in m["icons"] + [{"src": "/static/icons/apple-touch-icon.png"}, {"src": "/static/icons/favicon-48.png"}]:
            r = c.get(icon["src"])
            self.assertEqual(r.status_code, 200, icon["src"])
            self.assertEqual(r.mimetype, "image/png")
            r.close()

    def test_service_worker_is_public_at_the_root(self):
        r = A.app.test_client().get("/sw.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "text/javascript")
        self.assertEqual(r.headers["Service-Worker-Allowed"], "/")
        js = r.get_data(as_text=True)
        self.assertIn("addEventListener('fetch'", js)
        self.assertIn("אין חיבור לאינטרנט", js)

    def test_login_page_links_the_manifest(self):
        html = A.app.test_client().get("/login").get_data(as_text=True)
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', html)
        self.assertIn("serviceWorker.register('/sw.js')", html)

    def test_signed_in_page_has_hidden_install_button(self):
        c = self.login("admin@test")
        html = c.get("/", follow_redirects=True).get_data(as_text=True)
        self.assertIn('<link rel="manifest" href="/manifest.webmanifest">', html)
        self.assertIn('<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png">', html)
        self.assertIn('<button type="button" class="inst" data-install hidden>התקנת האפליקציה</button>', html)
        self.assertEqual(html.count("serviceWorker.register('/sw.js')"), 1)


    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_install_script_is_valid_javascript(self):
        # A syntax error stops the whole script: no service worker and no install button on any page.
        s = A.INSTALL_SCRIPT
        js = s[s.index("<script>") + len("<script>"):s.rindex("</script>")]
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
            f.write(js)
        try:
            r = subprocess.run(["node", "--check", f.name], capture_output=True, text=True)
        finally:
            os.unlink(f.name)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()

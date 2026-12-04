"""Every GET page of a site renders without a server error, with real data, both as a full page and as an
embedded tab (?embed=1), for the administrator and for a supervisor."""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_app import AppTestCase  # noqa: E402
import app as A  # noqa: E402
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py
from werkzeug.security import generate_password_hash  # noqa: E402


class PagesRenderTests(AppTestCase):
    def setUp(self):
        super().setUp()
        with A.app.app_context():
            d = A.db()
            d.execute("INSERT INTO tasks(site_id, public_no, topic_no, topic, text, assignee_text, status, target_text, "
                      "target_date) VALUES (1,'1','1','אינסטלציה','בדיקת משימה','אורה לשעה','פתוחה','עד סוף החודש',"
                      "'2026-12-31')")
            d.execute("INSERT INTO tasks(site_id, public_no, topic_no, topic, text, assignee_text, status) "
                      "VALUES (1,'2','2','נגרות','משימה נוספת','','בוצע')")
            tid = d.execute("SELECT id FROM tasks WHERE public_no='1' AND site_id=1").fetchone()[0]
            cid = d.execute("SELECT id FROM contacts WHERE email='cons@test'").fetchone()[0]
            d.execute("INSERT OR IGNORE INTO task_assignments(task_id, contact_id, raw_name, confirmed) "
                      "VALUES (?,?,?,1)", (tid, cid, "cons"))
            d.execute("INSERT INTO decisions(site_id, topic, text, decided_on, source, created) "
                      "VALUES (1,'נגרות','החלטה לבדיקה','2026-11-01','x','2026-11-01')")
            d.commit()

    def test_every_site_page_renders_as_page_and_as_tab(self):
        failures = []
        for who in ("admin@test", "sup@test"):
            c = self.login(who)
            for rule in A.app.url_map.iter_rules():
                if "GET" not in rule.methods or "<" not in rule.rule:
                    continue
                url = re.sub(r"<(?:int:)?\w+>", "1", rule.rule)
                if "<" in url:
                    continue
                for query in ("", "?embed=1"):
                    try:
                        status = c.get(url + query).status_code
                    except Exception as e:  # an exception is a failure too
                        failures.append((who, url + query, type(e).__name__))
                        continue
                    if status >= 500:
                        failures.append((who, url + query, status))
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()

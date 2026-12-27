"""Links made because a last name was read as another person's first name are removed; every other link stays."""
from test_app import AppTestCase
import app as A


class NameInsideNameTests(AppTestCase):
    def _person(self, d, first, last):
        cid = d.execute("INSERT INTO contacts(email, first_name, last_name) VALUES (?,?,?)",
                        (f"{first}{last}@x.test", first, last)).lastrowid
        d.execute("INSERT INTO memberships(site_id, contact_id, site_role) VALUES (1, ?, 'קבלן')", (cid,))
        return cid

    def test_only_the_wrong_links_go(self):
        with A.app.app_context():
            d = A.db()
            daus, zeev = self._person(d, "אלון", "דאוס"), self._person(d, "זאב", "אלון")
            cases = {  # text, written name on the link, responsible, copied: does the link stay?
                "a": ("זאב אלון, מתן", "אלון", 0, 0, False),
                "b": ("עמיקם זאב אלון צור", "אלון", 0, 0, False),
                "c": ("זאב אלון, אלון", "אלון", 0, 0, True),  # named by himself too
                "d": ("אלון דאוס", "אלון דאוס", 0, 0, True),
                "e": ("זאב אלון", "", 0, 0, True),  # linked by hand
                "f": ("זאב אלון", "אלון", 1, 0, True),  # the responsible is a person's decision
                "g": ("זאב אלון", "אלון", 0, 1, True),  # copied on purpose
                "h": ("אלון", "אלון", 0, 0, True),
            }
            for no, (text, raw, resp, cc, _stays) in cases.items():
                tid = d.execute("INSERT INTO tasks(site_id, public_no, text, assignee_text, status) VALUES (1,?,'t',?,'פתוחה')",
                                (no, text)).lastrowid
                d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed, is_responsible, is_cc) "
                          "VALUES (?,?,?,1,?,?)", (tid, daus, raw, resp, cc))
                d.execute("INSERT INTO task_assignments(task_id, contact_id, raw_name, confirmed) VALUES (?,?,'זאב אלון',1)", (tid, zeev))
            d.commit()
            self.assertEqual(2, A.drop_name_inside_name(d))
            d.commit()
            left = {r[0] for r in d.execute("SELECT t.public_no FROM task_assignments a JOIN tasks t ON t.id=a.task_id "
                                            "WHERE a.contact_id=?", (daus,))}
            self.assertEqual({k for k, v in cases.items() if v[4]}, left)
            self.assertEqual(len(cases), d.execute("SELECT COUNT(*) FROM task_assignments WHERE contact_id=?", (zeev,)).fetchone()[0])
            self.assertEqual(2, d.execute("SELECT COUNT(*) FROM audit_log WHERE action='הסרת שיוך שגוי' AND site_id=1").fetchone()[0])
            self.assertEqual(0, A.drop_name_inside_name(d))

"""Meeting kind taken from a mail subject. Planning-for-permit meetings are their own kind."""
import unittest

import app as A
A.app.config["WTF_CSRF_ENABLED"] = False  # CSRF has its own tests in test_security.py


class MailKindTests(unittest.TestCase):
    def test_permit_planning_subject_is_its_own_kind(self):
        subject = "בית כנסת צעירי איראן חולון - אדריכלות & קונסטרוקציה תכנון להיתר - 02.12.26"
        self.assertEqual(A._kind_from_subject(subject), "תכנון להיתר")

    def test_weekly_and_preservation_subjects_keep_their_kinds(self):
        self.assertEqual(A._kind_from_subject("הלל הזקן 14 - סיכום פגישה שבועית - 01.12.2026"), "ביצוע")
        self.assertEqual(A._kind_from_subject("בית העמודים : סיכום פגישת שימור - בחירת גוונים"), "שימור")

    def test_unknown_subject_has_no_kind(self):
        self.assertIsNone(A._kind_from_subject("Welcome to Fleck"))

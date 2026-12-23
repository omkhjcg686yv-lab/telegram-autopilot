from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.helpers import make_settings


class AllowlistConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_plain_list_keeps_the_current_behaviour(self):
        settings = make_settings(self.data_dir, ALLOWLIST="@Ahmed, 123456")
        self.assertFalse(settings.allowlist_all)
        self.assertEqual(settings.allowlist, ("ahmed", "123456"))

    def test_star_means_everyone(self):
        settings = make_settings(self.data_dir, ALLOWLIST="*")
        self.assertTrue(settings.allowlist_all)
        self.assertEqual(settings.allowlist, ())

    def test_star_anywhere_in_the_list_means_everyone(self):
        settings = make_settings(self.data_dir, ALLOWLIST="*, ahmed")
        self.assertTrue(settings.allowlist_all)
        self.assertEqual(settings.allowlist, ("ahmed",))

    def test_empty_allowlist_is_not_everyone(self):
        settings = make_settings(self.data_dir, ALLOWLIST="")
        self.assertFalse(settings.allowlist_all)
        self.assertEqual(settings.allowlist, ())

    def test_blocklist_is_parsed(self):
        settings = make_settings(self.data_dir, ALLOWLIST="*", BLOCKLIST="@Mona, 987654")
        self.assertEqual(settings.blocklist, ("mona", "987654"))

    def test_blocklist_defaults_to_empty(self):
        self.assertEqual(make_settings(self.data_dir, ALLOWLIST="ahmed").blocklist, ())

    def test_describe_reports_everyone_without_secrets(self):
        settings = make_settings(self.data_dir, ALLOWLIST="*", BLOCKLIST="mona")
        described = settings.describe()
        self.assertTrue(described["allowlist_all"])
        self.assertEqual(described["blocklist_count"], 1)
        self.assertNotIn(settings.api_hash, str(described))


if __name__ == "__main__":
    unittest.main()

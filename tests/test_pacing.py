from __future__ import annotations

import random
import unittest

from app.bot import reply_delay, split_reply
from tests.helpers import make_settings
import tempfile
from pathlib import Path


class PacingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.settings = make_settings(
            Path(self.tmp.name),
            MIN_DELAY_SECONDS="4",
            MAX_DELAY_SECONDS="20",
            DELAY_PER_CHAR_SECONDS="0.06",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_delay_grows_with_reply_length(self):
        rng = random.Random(1)
        short = reply_delay("تمام", self.settings, rng)
        long = reply_delay("ت" * 200, self.settings, rng)
        self.assertGreater(long, short)

    def test_delay_is_clamped(self):
        rng = random.Random(2)
        for _ in range(50):
            value = reply_delay("ت" * 5000, self.settings, rng)
            self.assertGreaterEqual(value, 4.0)
            self.assertLessEqual(value, 20.0)

    def test_short_reply_is_never_instant(self):
        self.assertGreaterEqual(reply_delay("", self.settings, random.Random(3)), 4.0)

    def test_long_reply_splits_into_two(self):
        text = "أول جزء من الكلام هنا وهو كلام طويل شوية. " * 8
        parts = split_reply(text, 2)
        self.assertEqual(len(parts), 2)
        self.assertTrue(all(part.strip() for part in parts))

    def test_short_reply_is_one_bubble(self):
        self.assertEqual(split_reply("تمام", 2), ["تمام"])


if __name__ == "__main__":
    unittest.main()

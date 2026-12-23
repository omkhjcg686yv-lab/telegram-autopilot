from __future__ import annotations

import unittest

from app.policy import Policy


class FakeClock:
    def __init__(self, now: float = 1_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.policy = Policy(cooldown_seconds=60, hourly_cap=3, takeover_minutes=30, clock=self.clock)

    def test_first_reply_allowed(self):
        self.assertEqual(self.policy.check(1), (True, "ok"))

    def test_cooldown_blocks_a_second_reply_in_the_same_chat(self):
        self.policy.record_reply(1)
        self.clock.advance(30)
        self.assertEqual(self.policy.check(1), (False, "cooldown"))
        self.clock.advance(31)
        self.assertEqual(self.policy.check(1), (True, "ok"))

    def test_cooldown_is_per_chat(self):
        self.policy.record_reply(1)
        self.assertEqual(self.policy.check(2), (True, "ok"))

    def test_hourly_cap_is_global(self):
        for chat in (1, 2, 3):
            self.assertEqual(self.policy.check(chat), (True, "ok"))
            self.policy.record_reply(chat)
            self.clock.advance(61)
        self.assertEqual(self.policy.check(4), (False, "hourly_cap"))

    def test_hourly_cap_recovers_after_an_hour(self):
        for chat in (1, 2, 3):
            self.policy.record_reply(chat)
            self.clock.advance(61)
        self.assertEqual(self.policy.check(4), (False, "hourly_cap"))
        self.clock.advance(3600)
        self.assertEqual(self.policy.check(4), (True, "ok"))

    def test_takeover_pauses_the_chat_and_expires(self):
        self.policy.pause(7)
        self.assertTrue(self.policy.is_paused(7))
        self.assertEqual(self.policy.check(7), (False, "takeover_pause"))
        self.clock.advance(30 * 60 + 1)
        self.assertFalse(self.policy.is_paused(7))
        self.assertEqual(self.policy.check(7), (True, "ok"))

    def test_takeover_does_not_touch_other_chats(self):
        self.policy.pause(7)
        self.assertEqual(self.policy.check(8), (True, "ok"))

    def test_global_pause_blocks_everything(self):
        self.policy.pause_globally(120)
        self.assertEqual(self.policy.check(9), (False, "global_pause"))
        self.clock.advance(121)
        self.assertEqual(self.policy.check(9), (True, "ok"))

    def test_snapshot_round_trip_keeps_pauses(self):
        self.policy.pause(7)
        self.policy.record_reply(3)
        data = self.policy.snapshot()

        other = Policy(cooldown_seconds=60, hourly_cap=3, takeover_minutes=30, clock=self.clock)
        other.restore(data)
        self.assertTrue(other.is_paused(7))
        self.assertEqual(other.check(3), (False, "cooldown"))

    def test_corrupt_snapshot_does_not_crash(self):
        self.policy.restore({"last_reply": {"x": "y"}, "replies": None})
        self.assertEqual(self.policy.check(1), (True, "ok"))


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from app.llm import parse_decision


class ParseDecisionTests(unittest.TestCase):
    def test_reply(self):
        decision = parse_decision('{"action":"reply","reply":"تمام، هكلمك بعدين","reason":"ok"}')
        self.assertTrue(decision.should_reply)
        self.assertEqual(decision.text, "تمام، هكلمك بعدين")

    def test_reply_wrapped_in_code_fence(self):
        raw = '```json\n{"action":"reply","reply":"ماشي"}\n```'
        self.assertTrue(parse_decision(raw).should_reply)

    def test_skip(self):
        decision = parse_decision('{"action":"skip","reply":"","reason":"price question"}')
        self.assertFalse(decision.should_reply)
        self.assertEqual(decision.reason, "price question")

    def test_unclear_action_is_a_skip(self):
        decision = parse_decision('{"action":"maybe","reply":"مش عارف"}')
        self.assertFalse(decision.should_reply)
        self.assertEqual(decision.reason, "model_skip")

    def test_garbage_is_a_skip(self):
        for raw in ("", "مش فاهم", "{oops}", "[]"):
            self.assertFalse(parse_decision(raw).should_reply, raw)

    def test_empty_reply_is_a_skip(self):
        self.assertEqual(parse_decision('{"action":"reply","reply":"   "}').reason, "empty_reply")

    def test_self_disclosure_is_a_skip(self):
        decision = parse_decision('{"action":"reply","reply":"أنا بوت مش عمر"}')
        self.assertFalse(decision.should_reply)
        self.assertEqual(decision.reason, "model_self_disclosed")

    def test_long_reply_is_trimmed(self):
        long_text = "كلمة " * 200
        decision = parse_decision('{"action":"reply","reply":"%s"}' % long_text.strip(), max_chars=80)
        self.assertTrue(decision.should_reply)
        self.assertLessEqual(len(decision.text), 81)


if __name__ == "__main__":
    unittest.main()

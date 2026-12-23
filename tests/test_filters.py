from __future__ import annotations

import unittest

from app.filters import Allowlist, IncomingMessage, classify, find_avoid_topic, has_money_amount
from app.persona import DEFAULT_AVOID_TOPICS


def msg(**overrides) -> IncomingMessage:
    base = dict(
        chat_id=1,
        sender_id=555,
        sender_username="ahmed",
        sender_is_bot=False,
        sender_is_self=False,
        chat_is_private=True,
        chat_is_group=False,
        chat_is_channel=False,
        text="عامل ايه؟",
    )
    base.update(overrides)
    return IncomingMessage(**base)


class AllowlistTests(unittest.TestCase):
    def test_empty_allowlist_allows_nobody(self):
        allow = Allowlist([])
        self.assertFalse(allow)
        self.assertFalse(allow.allows(555, "ahmed"))
        decision = classify(msg(), allow, ())
        self.assertFalse(decision.ok)
        self.assertEqual(decision.reason, "allowlist_empty")

    def test_username_is_case_insensitive_and_at_sign_ignored(self):
        allow = Allowlist(["@Ahmed", "Sara"])
        self.assertTrue(allow.allows(1, "ahmed"))
        self.assertTrue(allow.allows(1, "AHMED"))
        self.assertTrue(allow.allows(1, "sara"))
        self.assertFalse(allow.allows(1, "mona"))

    def test_numeric_id(self):
        allow = Allowlist(["123456789"])
        self.assertTrue(allow.allows(123456789, None))
        self.assertFalse(allow.allows(123456780, None))

    def test_allowlisted_private_message_is_a_candidate(self):
        decision = classify(msg(), Allowlist(["ahmed"]), ())
        self.assertTrue(decision.ok)


class ChatTypeTests(unittest.TestCase):
    def setUp(self):
        self.allow = Allowlist(["ahmed"])

    def test_group_is_never_answered(self):
        decision = classify(msg(chat_is_private=False, chat_is_group=True), self.allow, ())
        self.assertFalse(decision.ok)
        self.assertEqual(decision.reason, "not_private_chat")

    def test_channel_is_never_answered(self):
        decision = classify(msg(chat_is_private=False, chat_is_channel=True), self.allow, ())
        self.assertFalse(decision.ok)

    def test_bot_is_never_answered(self):
        decision = classify(msg(sender_is_bot=True), self.allow, ())
        self.assertEqual(decision.reason, "sender_is_bot")

    def test_telegram_service_account_is_never_answered(self):
        decision = classify(msg(sender_id=777000, sender_username=None), Allowlist(["777000"]), ())
        self.assertEqual(decision.reason, "telegram_service")

    def test_self_and_outgoing_are_ignored(self):
        self.assertEqual(classify(msg(sender_is_self=True), self.allow, ()).reason, "from_self")
        self.assertEqual(classify(msg(is_outgoing=True), self.allow, ()).reason, "outgoing")

    def test_empty_message_is_ignored(self):
        self.assertEqual(classify(msg(text="   "), self.allow, ()).reason, "no_text")


class DoNotAnswerTests(unittest.TestCase):
    def test_price_question_is_skipped(self):
        decision = classify(msg(text="بكام الحاجة دي؟"), Allowlist(["ahmed"]), DEFAULT_AVOID_TOPICS)
        self.assertFalse(decision.ok)
        self.assertTrue(decision.reason.startswith("avoid_topic"))

    def test_arabic_letters_are_normalised(self):
        # "السعر" with a hamza-alef and a final ta-marbuta variant must still match.
        self.assertIsNotNone(find_avoid_topic("إيه السِّعْر بتاعه", ["سعر"]))
        self.assertIsNotNone(find_avoid_topic("وعدني إنك هتيجي", ["وعد"]))

    def test_promise_words_are_skipped(self):
        decision = classify(msg(text="اوعدني إنك هتيجي"), Allowlist(["ahmed"]), DEFAULT_AVOID_TOPICS)
        self.assertFalse(decision.ok)

    def test_money_amount_is_skipped_even_without_a_keyword(self):
        self.assertTrue(has_money_amount("هحولك 500 جنيه"))
        self.assertEqual(
            classify(msg(text="هحولك 500 جنيه"), Allowlist(["ahmed"]), ()).reason, "money_amount"
        )

    def test_normal_message_passes(self):
        decision = classify(msg(text="هنروح القهوة بكرة؟"), Allowlist(["ahmed"]), DEFAULT_AVOID_TOPICS)
        self.assertTrue(decision.ok, decision.reason)

    def test_english_keyword_needs_word_boundary(self):
        self.assertIsNone(find_avoid_topic("I said hello", ["ai"]))
        self.assertIsNotNone(find_avoid_topic("is this an ai?", ["ai"]))


class EveryoneModeTests(unittest.TestCase):
    """ALLOWLIST=* : every real user, minus the blocklist."""

    def test_star_answers_an_unknown_user(self):
        allow = Allowlist([], everyone=True)
        decision = classify(msg(sender_id=4242, sender_username=None), allow, ())
        self.assertTrue(decision.ok, decision.reason)

    def test_star_still_drops_bots_groups_and_service_accounts(self):
        allow = Allowlist([], everyone=True)
        self.assertEqual(classify(msg(sender_is_bot=True), allow, ()).reason, "sender_is_bot")
        self.assertEqual(
            classify(msg(chat_is_private=False, chat_is_group=True), allow, ()).reason, "not_private_chat"
        )
        self.assertEqual(classify(msg(sender_id=777000), allow, ()).reason, "telegram_service")

    def test_blocklist_by_username_and_id(self):
        allow = Allowlist([], everyone=True, blocked=["@Mona", "4242"])
        self.assertEqual(classify(msg(sender_username="mona"), allow, ()).reason, "blocklisted")
        self.assertEqual(classify(msg(sender_id=4242, sender_username=None), allow, ()).reason, "blocklisted")
        self.assertTrue(classify(msg(sender_username="ahmed"), allow, ()).ok)

    def test_blocklist_wins_over_an_explicit_allowlist(self):
        allow = Allowlist(["ahmed"], blocked=["ahmed"])
        self.assertEqual(classify(msg(sender_username="ahmed"), allow, ()).reason, "blocklisted")

    def test_empty_list_is_still_nobody(self):
        allow = Allowlist([])
        self.assertFalse(allow)
        self.assertEqual(classify(msg(), allow, ()).reason, "allowlist_empty")


if __name__ == "__main__":
    unittest.main()

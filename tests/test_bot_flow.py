"""The reply flow, driven by a fake Telegram client and a fake model.

No account, no network: this checks the wiring between the handlers, the
merger, the limits, the model decision and the send.
"""
from __future__ import annotations

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app.bot import Autopilot
from app.llm import BrainDecision
from app.persona import Persona
from app.policy import Policy
from app.state import RuntimeState
from app.store import Store
from tests.helpers import make_settings

CHAT = 555001
OWNER_ID = 999000


async def _no_sleep(*args, **kwargs):
    return None


class FakeSender:
    def __init__(self, user_id: int, username: str | None = None, first_name: str = "أحمد", bot: bool = False):
        self.id = user_id
        self.username = username
        self.first_name = first_name
        self.last_name = None
        self.bot = bot


class FakeMessage:
    def __init__(self, message_id: int, text: str, out: bool = False):
        self.id = message_id
        self.message = text
        self.out = out


class FakeEvent:
    def __init__(self, sender, text="", chat_id=CHAT, message_id=1, out=False, private=True):
        self.chat_id = chat_id
        self.message = FakeMessage(message_id, text, out)
        self.is_private = private
        self.is_group = not private
        self.is_channel = False
        self._sender = sender

    async def get_sender(self):
        return self._sender


class FakeAction:
    def __init__(self, chat_id: int, kind: str):
        self.chat_id = chat_id
        self.kind = kind

    async def __aenter__(self):
        return None

    async def __aexit__(self, *exc_info):
        return False


class FakeClient:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []
        self.reads: list[int] = []
        self.typing: list[int] = []
        self.handlers: dict[str, object] = {}
        self.connected = False
        self._next_id = 900

    async def connect(self):
        self.connected = True

    async def disconnect(self):
        self.connected = False

    async def is_user_authorized(self):
        return True

    async def get_me(self):
        return FakeSender(OWNER_ID, "owner", "عمر")

    def add_event_handler(self, callback, event):
        self.handlers[callback.__name__] = callback

    async def send_read_acknowledge(self, chat_id):
        self.reads.append(chat_id)

    def action(self, chat_id, kind):
        self.typing.append(chat_id)
        return FakeAction(chat_id, kind)

    async def send_message(self, chat_id, text):
        self._next_id += 1
        self.sent.append((chat_id, text))
        return FakeMessage(self._next_id, text, out=True)


class FakeBrain:
    def __init__(self, decision: BrainDecision):
        self.decision = decision
        self.calls: list[tuple[str, list, str]] = []

    async def decide(self, text, history, sender_name):
        self.calls.append((text, history, sender_name))
        return self.decision


class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.settings = make_settings(
            self.data_dir,
            ALLOWLIST="ahmed",
            MERGE_WINDOW_SECONDS="0",
            MIN_DELAY_SECONDS="0",
            MAX_DELAY_SECONDS="0",
            DELAY_PER_CHAR_SECONDS="0",
            COOLDOWN_SECONDS="60",
            HOURLY_CAP="5",
            TAKEOVER_MINUTES="30",
        )
        self.settings.session_path.write_text("fake-session-string-for-tests", encoding="utf-8")
        self.store = Store(self.settings.db_path)
        self.policy = Policy(60, 5, 30)
        self.state = RuntimeState()
        self.client = FakeClient()
        self.bot = Autopilot(
            self.settings,
            self.store,
            self.policy,
            Persona(name="عمر"),
            self.state,
            client_factory=lambda _session: self.client,
            brain=FakeBrain(BrainDecision("reply", "تمام، هبعتلك بعدين")),
        )
        self._sleep_patch = mock.patch("asyncio.sleep", new=_no_sleep)
        self._sleep_patch.start()

    async def asyncTearDown(self):
        self._sleep_patch.stop()
        self.store.close()
        self.tmp.cleanup()

    async def _start(self, decision: BrainDecision | None = None):
        if decision is not None:
            self.bot._brain = FakeBrain(decision)
        await self.bot.start()
        return self.bot._brain

    async def _flush(self):
        batches = self.bot.buffer.due(time.monotonic() + 1)
        for batch in batches:
            await self.bot._handle(batch)
        return batches

    async def test_allowlisted_message_gets_one_reply(self):
        brain = await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        self.assertEqual(len(brain.calls), 0)  # nothing sent before the merge window closes
        await self._flush()
        self.assertEqual(len(brain.calls), 1)
        self.assertEqual(self.client.sent, [(CHAT, "تمام، هبعتلك بعدين")])
        self.assertEqual(self.client.reads, [CHAT])
        self.assertEqual(self.client.typing, [CHAT])
        self.assertEqual(self.policy.replies_last_hour(), 1)
        self.assertEqual(self.state.replies_sent, 1)

    async def test_message_is_stored_as_memory(self):
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        await self._flush()
        turns = self.store.recent_turns(CHAT, 10)
        self.assertEqual([t["role"] for t in turns], ["user", "assistant"])
        self.assertEqual(turns[0]["text"], "عامل ايه؟")

    async def test_stranger_is_ignored(self):
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(777, "stranger"), "السلام عليكم"))
        await self._flush()
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.state.skipped, 1)

    async def test_group_message_is_ignored(self):
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "رسالة جروب", private=False))
        await self._flush()
        self.assertEqual(self.client.sent, [])

    async def test_consecutive_messages_are_merged_into_one_reply(self):
        brain = await self._start()
        for index, text in enumerate(["السلام عليكم", "عامل ايه", "وحشتني"], start=1):
            await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), text, message_id=index))
        await self._flush()
        self.assertEqual(len(self.client.sent), 1)
        self.assertEqual(brain.calls[0][0], "السلام عليكم\nعامل ايه\nوحشتني")

    async def test_model_skip_sends_nothing(self):
        await self._start(BrainDecision("skip", reason="model_skip"))
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        await self._flush()
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.state.skipped, 1)
        self.assertEqual(self.policy.replies_last_hour(), 0)

    async def test_avoid_topic_never_reaches_the_model(self):
        brain = await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "بكام الحاجة دي؟"))
        await self._flush()
        self.assertEqual(brain.calls, [])
        self.assertEqual(self.client.sent, [])

    async def test_cooldown_blocks_a_second_reply(self):
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "رسالة أولى"))
        await self._flush()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "رسالة تانية"))
        await self._flush()
        self.assertEqual(len(self.client.sent), 1)

    async def test_owner_writing_pauses_the_chat(self):
        await self._start()
        await self.bot._on_outgoing(FakeEvent(FakeSender(OWNER_ID, "owner"), "أنا هنا", out=True, message_id=4242))
        self.assertTrue(self.policy.is_paused(CHAT))
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "تمام"))
        await self._flush()
        self.assertEqual(self.client.sent, [])

    async def test_our_own_sent_message_does_not_pause_the_chat(self):
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        await self._flush()
        self.assertEqual(len(self.client.sent), 1)
        own_id = 901  # FakeClient hands out ids starting at 901
        self.bot._suppress_until.clear()
        await self.bot._on_outgoing(FakeEvent(FakeSender(OWNER_ID, "owner"), self.client.sent[0][1], out=True, message_id=own_id))
        self.assertFalse(self.policy.is_paused(CHAT))

    async def test_disabled_switch_sends_nothing(self):
        self.settings = make_settings(
            self.data_dir,
            ALLOWLIST="ahmed",
            AUTOPILOT_ENABLED="false",
            MIN_DELAY_SECONDS="0",
            MAX_DELAY_SECONDS="0",
        )
        self.bot = Autopilot(
            self.settings,
            self.store,
            self.policy,
            Persona(name="عمر"),
            self.state,
            client_factory=lambda _session: self.client,
            brain=FakeBrain(BrainDecision("reply", "تمام")),
        )
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        await self._flush()
        self.assertEqual(self.client.sent, [])

    async def test_empty_allowlist_answers_nobody(self):
        self.settings = make_settings(self.data_dir, ALLOWLIST="", MIN_DELAY_SECONDS="0", MAX_DELAY_SECONDS="0")
        self.bot = Autopilot(
            self.settings,
            self.store,
            self.policy,
            Persona(name="عمر"),
            self.state,
            client_factory=lambda _session: self.client,
            brain=FakeBrain(BrainDecision("reply", "تمام")),
        )
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(555, "ahmed"), "عامل ايه؟"))
        await self._flush()
        self.assertEqual(self.client.sent, [])

    async def test_everyone_mode_answers_a_stranger(self):
        self.settings = make_settings(
            self.data_dir,
            ALLOWLIST="*",
            MERGE_WINDOW_SECONDS="0",
            MIN_DELAY_SECONDS="0",
            MAX_DELAY_SECONDS="0",
            DELAY_PER_CHAR_SECONDS="0",
        )
        self.bot = Autopilot(
            self.settings,
            self.store,
            self.policy,
            Persona(name="عمر"),
            self.state,
            client_factory=lambda _session: self.client,
            brain=FakeBrain(BrainDecision("reply", "أهلاً")),
        )
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(4242, None), "السلام عليكم"))
        await self._flush()
        self.assertEqual(self.client.sent, [(CHAT, "أهلاً")])

    async def test_everyone_mode_still_obeys_the_blocklist(self):
        self.settings = make_settings(
            self.data_dir,
            ALLOWLIST="*",
            BLOCKLIST="mona",
            MERGE_WINDOW_SECONDS="0",
            MIN_DELAY_SECONDS="0",
            MAX_DELAY_SECONDS="0",
            DELAY_PER_CHAR_SECONDS="0",
        )
        self.bot = Autopilot(
            self.settings,
            self.store,
            self.policy,
            Persona(name="عمر"),
            self.state,
            client_factory=lambda _session: self.client,
            brain=FakeBrain(BrainDecision("reply", "أهلاً")),
        )
        await self._start()
        await self.bot._on_incoming(FakeEvent(FakeSender(4243, "mona"), "السلام عليكم"))
        await self._flush()
        self.assertEqual(self.client.sent, [])
        self.assertEqual(self.state.skipped, 1)


if __name__ == "__main__":
    unittest.main()

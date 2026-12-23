"""The userbot loop: Telethon handlers, pacing, and one log line per decision."""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Iterable

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

from .config import Settings
from .filters import Allowlist, IncomingMessage, classify
from .llm import Brain
from .logging_setup import fingerprint, log_event
from .merger import MergeBuffer, PendingBatch
from .persona import Persona
from .policy import Policy
from .state import RuntimeState
from .store import Store

log = logging.getLogger(__name__)


class SessionInvalid(RuntimeError):
    """The saved session exists but Telegram no longer accepts it."""


def reply_delay(text: str, settings: Settings, rng: random.Random | None = None) -> float:
    """Randomised wait, longer for longer replies, clamped to the configured range."""
    rng = rng or random
    base = settings.min_delay_seconds + len(text) * settings.delay_per_char_seconds
    jitter = base * rng.uniform(-0.15, 0.15)
    return max(settings.min_delay_seconds, min(settings.max_delay_seconds, base + jitter))


def split_reply(text: str, parts: int) -> list[str]:
    """Split a long reply into at most `parts` bubbles, at a natural break."""
    text = text.strip()
    if parts <= 1 or len(text) < 220:
        return [text]
    target = len(text) // 2
    best = -1
    for sep in ("؟", "?", "\n", ".", "،", "!"):
        idx = text.find(sep, max(0, target - 60))
        if idx != -1 and idx < target + 80:
            best = idx + 1
            break
    if best <= 0:
        return [text]
    first, second = text[:best].strip(), text[best:].strip()
    if not first or not second:
        return [text]
    return [first, second]


class Autopilot:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        policy: Policy,
        persona: Persona,
        state: RuntimeState,
        client_factory=None,
        brain=None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.policy = policy
        self.persona = persona
        self.state = state
        self.allowlist = Allowlist(
            settings.allowlist,
            everyone=settings.allowlist_all,
            blocked=settings.blocklist,
        )
        self.topics: tuple[str, ...] = tuple(persona.avoid_topics) + tuple(settings.extra_avoid_topics)
        self.buffer = MergeBuffer(settings.merge_window_seconds)
        self.client: TelegramClient | None = None
        self.me_id: int | None = None
        self._brain: Brain | None = brain
        self._sent_ids: set[int] = set()
        self._suppress_until: dict[int, float] = {}
        self._busy: set[int] = set()
        self._tasks: set[asyncio.Task] = set()
        self._client_factory = client_factory

    # ---------- lifecycle ----------
    def _build_client(self, session_string: str):
        """The real client, unless a test injected a stand-in."""
        if self._client_factory is not None:
            return self._client_factory(session_string)
        return TelegramClient(
            StringSession(session_string),
            self.settings.api_id,
            self.settings.api_hash,
            device_model="Samsung SM-A125F",
            system_version="SDK 33",
            app_version="10.6.1",
            lang_code="ar",
            system_lang_code="ar",
            connection_retries=5,
            retry_delay=3,
        )

    async def start(self) -> None:
        """Connect, register handlers and get ready. No loop."""
        session_string = self._read_session()
        client = self._build_client(session_string)
        await client.connect()
        if not await client.is_user_authorized():
            await client.disconnect()
            raise SessionInvalid("session file is not authorised any more")

        me = await client.get_me()
        self.me_id = int(me.id)
        self.state.bot_account = me.username or str(me.id)
        self.client = client
        if self._brain is None:
            if self.settings.model_ready:
                self._brain = Brain(
                    api_key=self.settings.openai_api_key,
                    base_url=self.settings.openai_base_url,
                    model=self.settings.openai_model,
                    persona=self.persona,
                    max_reply_chars=self.settings.max_reply_chars,
                )
            else:
                log.warning("event=model_not_configured replies_disabled=true")

        if self.allowlist.everyone:
            log.warning(
                "event=allowlist_everyone action=replies_to_any_real_user blocklist=%s",
                len(self.allowlist.blocked),
            )
        elif not self.allowlist:
            log.warning("event=allowlist_empty action=no_replies every private message will be ignored")
        if not self.settings.enabled:
            log.warning("event=autopilot_disabled_by_env")

        client.add_event_handler(self._on_incoming, events.NewMessage(incoming=True))
        client.add_event_handler(self._on_outgoing, events.NewMessage(outgoing=True))

        self.state.bot_running = True
        log_event(
            log,
            "bot_started",
            account=self.state.bot_account,
            allowlist=len(self.allowlist),
            everyone=self.allowlist.everyone,
            blocklist=len(self.allowlist.blocked),
            cooldown=self.settings.cooldown_seconds,
            hourly_cap=self.settings.hourly_cap,
        )

    async def run(self) -> None:
        await self.start()
        try:
            await self._tick_loop()
        finally:
            self.state.bot_running = False
            for task in list(self._tasks):
                task.cancel()
            try:
                if self.client is not None:
                    await self.client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    def _read_session(self) -> str:
        try:
            value = self.settings.session_path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise SessionInvalid("session file is missing") from exc
        if not value:
            raise SessionInvalid("session file is empty")
        return value

    # ---------- handlers ----------
    async def _on_incoming(self, event: events.NewMessage.Event) -> None:
        try:
            if not event.is_private:
                return
            sender = await event.get_sender()
            if sender is None:
                return
            message = event.message
            incoming = IncomingMessage(
                chat_id=int(event.chat_id),
                sender_id=int(getattr(sender, "id", 0) or 0),
                sender_username=getattr(sender, "username", None),
                sender_is_bot=bool(getattr(sender, "bot", False)),
                sender_is_self=bool(self.me_id and getattr(sender, "id", 0) == self.me_id),
                chat_is_private=bool(event.is_private),
                chat_is_group=bool(event.is_group),
                chat_is_channel=bool(event.is_channel),
                text=message.message or "",
            )
            decision = classify(incoming, self.allowlist, self.topics)
            if not decision.ok:
                if decision.reason in {"not_allowlisted", "blocklisted", "sender_is_bot", "telegram_service"}:
                    log_event(
                        log,
                        "decision",
                        chat=incoming.chat_id,
                        decision="skipped",
                        reason=decision.reason,
                        fp=fingerprint(incoming.text),
                    )
                    self.state.skipped += 1
                return
            name = " ".join(
                part for part in [getattr(sender, "first_name", None), getattr(sender, "last_name", None)] if part
            ) or (getattr(sender, "username", None) or "صاحب الرسالة")
            self.buffer.add(incoming.chat_id, incoming.text, name, time.monotonic())
            log_event(
                log,
                "buffered",
                chat=incoming.chat_id,
                chars=len(incoming.text),
                fp=fingerprint(incoming.text),
            )
        except Exception as exc:  # noqa: BLE001
            log_event(log, "handler_error", level=logging.WARNING, error=type(exc).__name__)

    async def _on_outgoing(self, event: events.NewMessage.Event) -> None:
        """The owner wrote in a chat himself: stop the autopilot there."""
        try:
            if not event.is_private:
                return
            message = event.message
            chat_id = int(event.chat_id)
            if message.id in self._sent_ids:
                self._sent_ids.discard(message.id)
                return
            if self._suppress_until.get(chat_id, 0.0) > time.time():
                return
            self.policy.pause(chat_id)
            self.store.set_json("policy", self.policy.snapshot())
            log_event(log, "takeover", chat=chat_id, minutes=self.settings.takeover_minutes)
        except Exception as exc:  # noqa: BLE001
            log_event(log, "handler_error", level=logging.WARNING, error=type(exc).__name__)

    # ---------- tick loop ----------
    async def _tick_loop(self) -> None:
        while True:
            await asyncio.sleep(0.5)
            try:
                for batch in self.buffer.due(time.monotonic()):
                    if batch.chat_id in self._busy:
                        # Still working on the previous batch: put it back.
                        self.buffer.add(batch.chat_id, batch.merged_text, batch.sender_name, time.monotonic())
                        continue
                    task = asyncio.create_task(self._handle(batch))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
            except Exception as exc:  # noqa: BLE001
                log_event(log, "tick_error", level=logging.WARNING, error=type(exc).__name__)

    async def _handle(self, batch: PendingBatch) -> None:
        chat_id = batch.chat_id
        text = batch.merged_text
        self._busy.add(chat_id)
        try:
            if not self.settings.enabled:
                self._skip(chat_id, "disabled_by_env", text)
                return
            if self._brain is None:
                self._skip(chat_id, "model_not_ready", text)
                return
            allowed, reason = self.policy.check(chat_id)
            if not allowed:
                self._skip(chat_id, reason, text)
                return

            now = time.time()
            self.store.add_turn(chat_id, "user", text, now, keep=max(40, self.settings.memory_turns * 4))
            history = self.store.recent_turns(chat_id, self.settings.memory_turns + 1)[:-1]
            decision = await self._brain.decide(text, history, batch.sender_name)
            if not decision.should_reply:
                self._skip(chat_id, decision.reason or "model_skip", text)
                return
            await self._deliver(chat_id, decision.text, text)
        except asyncio.CancelledError:
            raise
        except FloodWaitError as exc:
            self.policy.pause_globally(exc.seconds)
            self.store.set_json("policy", self.policy.snapshot())
            log_event(log, "flood_wait", level=logging.WARNING, chat=chat_id, seconds=exc.seconds)
        except Exception as exc:  # noqa: BLE001
            log_event(log, "decision", level=logging.ERROR, chat=chat_id, decision="failed", reason=type(exc).__name__)
        finally:
            self._busy.discard(chat_id)

    async def _deliver(self, chat_id: int, reply: str, incoming: str) -> None:
        assert self.client is not None
        delay = reply_delay(reply, self.settings)
        parts = split_reply(reply, self.settings.reply_parts)

        try:
            await self.client.send_read_acknowledge(chat_id)
        except Exception:  # noqa: BLE001 - a read receipt is cosmetic
            pass

        await asyncio.sleep(delay * 0.6)
        self._suppress_until[chat_id] = time.time() + 6.0
        async with self.client.action(chat_id, "typing"):
            await asyncio.sleep(max(1.5, delay * 0.4))

        for index, part in enumerate(parts):
            sent = await self.client.send_message(chat_id, part)
            if sent is not None:
                self._sent_ids.add(sent.id)
            if index < len(parts) - 1:
                await asyncio.sleep(1.2)

        self.store.add_turn(chat_id, "assistant", reply, time.time())
        self.policy.record_reply(chat_id)
        self.store.set_json("policy", self.policy.snapshot())
        self.state.replies_sent += 1
        self.state.last_decision = "replied"
        self.state.last_decision_at = time.time()
        log_event(
            log,
            "decision",
            chat=chat_id,
            decision="replied",
            chars=len(reply),
            parts=len(parts),
            delay=round(delay, 1),
            fp=fingerprint(incoming),
        )

    def _skip(self, chat_id: int, reason: str, text: str) -> None:
        self.state.skipped += 1
        self.state.last_decision = f"skipped:{reason}"
        self.state.last_decision_at = time.time()
        log_event(
            log,
            "decision",
            chat=chat_id,
            decision="skipped",
            reason=reason,
            chars=len(text),
            fp=fingerprint(text),
        )


async def run_bot(
    settings: Settings,
    store: Store,
    policy: Policy,
    persona: Persona,
    state: RuntimeState,
) -> None:
    await Autopilot(settings, store, policy, persona, state).run()

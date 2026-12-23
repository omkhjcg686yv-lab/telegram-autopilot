"""Which incoming messages deserve an answer, and which are left alone.

Pure logic: no Telethon, no I/O, so it can be tested without an account.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

# Telegram's own service account (login codes, service notices).
TELEGRAM_SERVICE_ID = 777000
# Accounts Telegram uses for anonymous admins / channel automation. We never
# answer groups, but they are listed so a misconfigured chat can never slip in.
OTHER_SERVICE_IDS = frozenset({1087968824, 136817688, 4244000})

_DIACRITICS = re.compile(r"[\u064B-\u0652\u0670\u0640\u06D6-\u06ED]")
_MONEY = re.compile(
    r"\d+\s*(?:جنيه|ج\.?\s?م|دولار|ريال|درهم|يورو|الف|ألف|k\b|usd|egp|sar|aed)"
    r"|(?:جنيه|دولار|ريال|درهم)\s*\d+",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    text = (text or "").lower()
    text = _DIACRITICS.sub("", text)
    text = re.sub("[إأآٱ]", "ا", text)
    text = text.replace("ى", "ي").replace("ئ", "ي").replace("ؤ", "و").replace("ة", "ه")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _is_ascii_keyword(word: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9 ]+", word))


@dataclass(frozen=True)
class IncomingMessage:
    chat_id: int
    sender_id: int
    sender_username: str | None
    sender_is_bot: bool
    sender_is_self: bool
    chat_is_private: bool
    chat_is_group: bool
    chat_is_channel: bool
    text: str
    is_outgoing: bool = False

    @property
    def has_text(self) -> bool:
        return bool((self.text or "").strip())


@dataclass(frozen=True)
class Decision:
    ok: bool
    reason: str


def _clean_entries(entries: Iterable[str]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            entry.strip().lower().lstrip("@")
            for entry in entries
            if entry and entry.strip() and entry.strip() != "*"
        )
    )


class Allowlist:
    """Who may receive replies.

    Either an explicit list of usernames / numeric ids, or `everyone=True`
    (ALLOWLIST=*), which admits any real user except the blocklist.
    """

    def __init__(
        self,
        entries: Iterable[str] = (),
        everyone: bool = False,
        blocked: Iterable[str] = (),
    ) -> None:
        self.entries = _clean_entries(entries)
        self.blocked = _clean_entries(blocked)
        self.everyone = bool(everyone)

    def __len__(self) -> int:
        return len(self.entries)

    def __bool__(self) -> bool:
        return self.everyone or bool(self.entries)

    @staticmethod
    def _matches(values: tuple[str, ...], sender_id: int, username: str | None) -> bool:
        if str(sender_id) in values:
            return True
        return bool(username and username.strip().lower().lstrip("@") in values)

    def is_blocked(self, sender_id: int, username: str | None) -> bool:
        return self._matches(self.blocked, sender_id, username)

    def allows(self, sender_id: int, username: str | None) -> bool:
        if self.is_blocked(sender_id, username):
            return False
        if self.everyone:
            return True
        return self._matches(self.entries, sender_id, username)


def find_avoid_topic(text: str, topics: Iterable[str]) -> str | None:
    """Return the first configured topic the message hits, if any."""
    normalized = normalize(text)
    if not normalized:
        return None
    for topic in topics:
        needle = normalize(topic)
        if not needle:
            continue
        if _is_ascii_keyword(needle):
            if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", normalized):
                return topic
        elif needle in normalized:
            return topic
    return None


def has_money_amount(text: str) -> bool:
    return bool(_MONEY.search(normalize(text)))


def classify(message: IncomingMessage, allowlist: Allowlist, topics: Iterable[str]) -> Decision:
    """Decide whether this message is a candidate for an automatic reply."""
    if message.is_outgoing:
        return Decision(False, "outgoing")
    if not message.chat_is_private or message.chat_is_group or message.chat_is_channel:
        return Decision(False, "not_private_chat")
    if message.sender_is_self:
        return Decision(False, "from_self")
    if message.sender_id == TELEGRAM_SERVICE_ID or message.sender_id in OTHER_SERVICE_IDS:
        return Decision(False, "telegram_service")
    if message.sender_is_bot:
        return Decision(False, "sender_is_bot")
    if not message.has_text:
        return Decision(False, "no_text")
    if not allowlist:
        return Decision(False, "allowlist_empty")
    if allowlist.is_blocked(message.sender_id, message.sender_username):
        return Decision(False, "blocklisted")
    if not allowlist.allows(message.sender_id, message.sender_username):
        return Decision(False, "not_allowlisted")
    topic = find_avoid_topic(message.text, topics)
    if topic:
        return Decision(False, f"avoid_topic:{topic}")
    if has_money_amount(message.text):
        return Decision(False, "money_amount")
    return Decision(True, "reply_candidate")

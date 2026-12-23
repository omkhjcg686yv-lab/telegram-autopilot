"""Rate limits and the owner-takeover pause.

Clock is injected so tests can move time without sleeping.
"""
from __future__ import annotations

import time
from collections import deque
from typing import Callable


class Policy:
    def __init__(
        self,
        cooldown_seconds: int,
        hourly_cap: int,
        takeover_minutes: int,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cooldown_seconds = int(cooldown_seconds)
        self.hourly_cap = int(hourly_cap)
        self.takeover_seconds = int(takeover_minutes) * 60
        self._clock = clock
        self._last_reply: dict[int, float] = {}
        self._paused_until: dict[int, float] = {}
        self._global_pause_until: float = 0.0
        self._replies: deque[float] = deque()

    # ---------- takeover ----------
    def pause(self, chat_id: int) -> float:
        """Owner wrote in this chat: stop the autopilot here for a while."""
        until = self._clock() + self.takeover_seconds
        self._paused_until[int(chat_id)] = until
        return until

    def resume(self, chat_id: int) -> None:
        self._paused_until.pop(int(chat_id), None)

    def is_paused(self, chat_id: int) -> bool:
        until = self._paused_until.get(int(chat_id))
        if until is None:
            return False
        if until <= self._clock():
            self._paused_until.pop(int(chat_id), None)
            return False
        return True

    def paused_chats(self) -> list[int]:
        now = self._clock()
        return [chat for chat, until in self._paused_until.items() if until > now]

    def pause_globally(self, seconds: float) -> None:
        """Used after a Telegram flood wait: stop everything for a while."""
        self._global_pause_until = max(self._global_pause_until, self._clock() + float(seconds))

    # ---------- rate limits ----------
    def _prune(self, now: float) -> None:
        cutoff = now - 3600
        while self._replies and self._replies[0] <= cutoff:
            self._replies.popleft()

    def replies_last_hour(self) -> int:
        self._prune(self._clock())
        return len(self._replies)

    def check(self, chat_id: int) -> tuple[bool, str]:
        now = self._clock()
        if now < self._global_pause_until:
            return False, "global_pause"
        if self.is_paused(chat_id):
            return False, "takeover_pause"
        last = self._last_reply.get(int(chat_id))
        if last is not None and now - last < self.cooldown_seconds:
            return False, "cooldown"
        self._prune(now)
        if len(self._replies) >= self.hourly_cap:
            return False, "hourly_cap"
        return True, "ok"

    def record_reply(self, chat_id: int) -> None:
        now = self._clock()
        self._last_reply[int(chat_id)] = now
        self._replies.append(now)

    # ---------- persistence ----------
    def snapshot(self) -> dict:
        return {
            "last_reply": {str(k): v for k, v in self._last_reply.items()},
            "paused_until": {str(k): v for k, v in self._paused_until.items()},
            "replies": list(self._replies)[-200:],
            "global_pause_until": self._global_pause_until,
        }

    def restore(self, data: dict | None) -> None:
        if not data:
            return
        try:
            self._last_reply = {int(k): float(v) for k, v in (data.get("last_reply") or {}).items()}
            self._paused_until = {int(k): float(v) for k, v in (data.get("paused_until") or {}).items()}
            self._replies = deque(float(v) for v in (data.get("replies") or []))
            self._global_pause_until = float(data.get("global_pause_until") or 0.0)
        except (TypeError, ValueError):
            # Corrupt state is not worth crashing over: start clean.
            self._last_reply, self._paused_until, self._replies = {}, {}, deque()
            self._global_pause_until = 0.0

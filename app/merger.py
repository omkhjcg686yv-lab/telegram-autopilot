"""Merge consecutive messages from the same person into one reply.

`MergeBuffer` is driven by the bot's tick loop, and takes `now` as an
argument, so tests can flush deterministically.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class PendingBatch:
    chat_id: int
    sender_name: str
    texts: list[str] = field(default_factory=list)
    first_ts: float = 0.0
    last_ts: float = 0.0

    @property
    def merged_text(self) -> str:
        return join_texts(self.texts)


def join_texts(texts: list[str]) -> str:
    parts = [t.strip() for t in texts if t and t.strip()]
    return "\n".join(parts)


class MergeBuffer:
    def __init__(self, window_seconds: float) -> None:
        self.window_seconds = max(0.0, float(window_seconds))
        self._pending: dict[int, PendingBatch] = {}

    def add(self, chat_id: int, text: str, sender_name: str, now: float) -> PendingBatch:
        chat_id = int(chat_id)
        batch = self._pending.get(chat_id)
        if batch is None:
            batch = PendingBatch(chat_id=chat_id, sender_name=sender_name, first_ts=now)
            self._pending[chat_id] = batch
        batch.texts.append(text)
        batch.last_ts = now
        if sender_name:
            batch.sender_name = sender_name
        return batch

    def due(self, now: float) -> list[PendingBatch]:
        ready = [
            batch
            for batch in self._pending.values()
            if now - batch.last_ts >= self.window_seconds
        ]
        for batch in ready:
            self._pending.pop(batch.chat_id, None)
        ready.sort(key=lambda b: b.first_ts)
        return ready

    def drop(self, chat_id: int) -> PendingBatch | None:
        return self._pending.pop(int(chat_id), None)

    def pending(self, chat_id: int) -> PendingBatch | None:
        return self._pending.get(int(chat_id))

    def __len__(self) -> int:
        return len(self._pending)

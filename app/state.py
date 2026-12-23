"""Shared runtime state, used by the status page."""
from __future__ import annotations

import time
from dataclasses import dataclass, field


@dataclass
class RuntimeState:
    started_at: float = field(default_factory=time.time)
    bot_running: bool = False
    bot_account: str = ""
    last_error: str = ""
    replies_sent: int = 0
    skipped: int = 0
    last_decision: str = ""
    last_decision_at: float = 0.0

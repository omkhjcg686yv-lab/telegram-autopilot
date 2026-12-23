"""One line per decision, never the message body."""
from __future__ import annotations

import hashlib
import logging
import sys


def setup_logging(level: str = "INFO") -> None:
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level.upper())
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S%z")
    )
    root.addHandler(handler)
    root.setLevel(level.upper())
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


def fingerprint(text: str) -> str:
    """Short stable hash so the same message can be recognised in logs."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:8]


def _clean(value: object) -> str:
    text = str(value)
    text = text.replace("\n", " ").replace("\r", " ").replace(" ", "_")
    return text[:80]


def log_event(logger: logging.Logger, event: str, level: int = logging.INFO, **fields: object) -> None:
    parts = [f"event={event}"]
    for key, value in fields.items():
        if value is None:
            continue
        parts.append(f"{key}={_clean(value)}")
    logger.log(level, " ".join(parts))

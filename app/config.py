"""Environment configuration.

Everything the app needs is read from the environment once, validated here,
and handed around as a frozen Settings object.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_DATA_DIR = "/data"
PROJECT_ROOT = Path(__file__).resolve().parent.parent


class ConfigError(RuntimeError):
    """A required environment variable is missing or malformed."""


def _raw(env: dict[str, str], key: str, default: str = "") -> str:
    value = env.get(key, default)
    if value is None:
        return default
    return str(value).strip()


def _int(env: dict[str, str], key: str, default: int, minimum: int | None = None) -> int:
    raw = _raw(env, key)
    if raw == "":
        return default
    try:
        value = int(float(raw))
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number (got {raw!r})") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}")
    return value


def _float(env: dict[str, str], key: str, default: float, minimum: float | None = None) -> float:
    raw = _raw(env, key)
    if raw == "":
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} must be a number (got {raw!r})") from exc
    if minimum is not None and value < minimum:
        raise ConfigError(f"{key} must be >= {minimum}")
    return value


def _bool(env: dict[str, str], key: str, default: bool) -> bool:
    raw = _raw(env, key).lower()
    if raw == "":
        return default
    return raw in {"1", "true", "yes", "on", "y"}


def parse_allowlist(raw: str) -> tuple[str, ...]:
    """Comma separated usernames or numeric ids, normalised for matching."""
    entries: list[str] = []
    for part in (raw or "").split(","):
        item = part.strip().lower()
        if not item:
            continue
        if item.startswith("@"):
            item = item[1:]
        if item and item not in entries:
            entries.append(item)
    return tuple(entries)


def parse_topics(raw: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in (raw or "").split(",") if item.strip())


@dataclass(frozen=True)
class Settings:
    api_id: int
    api_hash: str
    setup_token: str
    openai_api_key: str
    openai_base_url: str
    openai_model: str
    allowlist: tuple[str, ...]
    cooldown_seconds: int
    hourly_cap: int
    takeover_minutes: int
    merge_window_seconds: float
    min_delay_seconds: float
    max_delay_seconds: float
    delay_per_char_seconds: float
    memory_turns: int
    max_reply_chars: int
    enabled: bool
    data_dir: Path
    persona_path: Path
    port: int
    log_level: str
    extra_avoid_topics: tuple[str, ...] = ()
    reply_parts: int = 2
    allowlist_all: bool = False
    blocklist: tuple[str, ...] = ()

    @property
    def session_path(self) -> Path:
        return self.data_dir / "session.string"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "autopilot.sqlite3"

    @property
    def model_ready(self) -> bool:
        return bool(self.openai_api_key and self.openai_base_url and self.openai_model)

    def describe(self) -> dict[str, object]:
        """Safe-to-log view: never includes secrets."""
        return {
            "allowlist_count": len(self.allowlist),
            "allowlist_all": self.allowlist_all,
            "blocklist_count": len(self.blocklist),
            "cooldown_seconds": self.cooldown_seconds,
            "hourly_cap": self.hourly_cap,
            "takeover_minutes": self.takeover_minutes,
            "merge_window_seconds": self.merge_window_seconds,
            "enabled": self.enabled,
            "model": self.openai_model,
            "model_ready": self.model_ready,
            "data_dir": str(self.data_dir),
        }


def load_settings(env: dict[str, str] | None = None) -> Settings:
    env = dict(os.environ) if env is None else dict(env)

    missing = [key for key in ("API_ID", "API_HASH", "SETUP_TOKEN") if not _raw(env, key)]
    if missing:
        raise ConfigError("missing required environment variables: " + ", ".join(missing))

    setup_token = _raw(env, "SETUP_TOKEN")
    if len(setup_token) < 12:
        raise ConfigError("SETUP_TOKEN must be at least 12 characters (use a random string)")

    data_dir = Path(_raw(env, "DATA_DIR", DEFAULT_DATA_DIR) or DEFAULT_DATA_DIR)
    persona_path = Path(
        _raw(env, "PERSONA_PATH", str(PROJECT_ROOT / "config" / "persona.toml"))
    )

    min_delay = _float(env, "MIN_DELAY_SECONDS", 4.0, minimum=0.0)
    max_delay = _float(env, "MAX_DELAY_SECONDS", 25.0, minimum=min_delay)

    parsed_allowlist = parse_allowlist(_raw(env, "ALLOWLIST"))
    allowlist_all = "*" in parsed_allowlist
    allowlist = tuple(entry for entry in parsed_allowlist if entry != "*")

    return Settings(
        api_id=_int(env, "API_ID", 0, minimum=1),
        api_hash=_raw(env, "API_HASH"),
        setup_token=setup_token,
        openai_api_key=_raw(env, "OPENAI_API_KEY"),
        openai_base_url=_raw(env, "OPENAI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        openai_model=_raw(env, "OPENAI_MODEL", "gemini-2.0-flash"),
        allowlist=allowlist,
        cooldown_seconds=_int(env, "COOLDOWN_SECONDS", 120, minimum=0),
        hourly_cap=_int(env, "HOURLY_CAP", 20, minimum=1),
        takeover_minutes=_int(env, "TAKEOVER_MINUTES", 120, minimum=1),
        merge_window_seconds=_float(env, "MERGE_WINDOW_SECONDS", 6.0, minimum=0.0),
        min_delay_seconds=min_delay,
        max_delay_seconds=max_delay,
        delay_per_char_seconds=_float(env, "DELAY_PER_CHAR_SECONDS", 0.06, minimum=0.0),
        memory_turns=_int(env, "MEMORY_TURNS", 12, minimum=0),
        max_reply_chars=_int(env, "MAX_REPLY_CHARS", 280, minimum=20),
        enabled=_bool(env, "AUTOPILOT_ENABLED", True),
        data_dir=data_dir,
        persona_path=persona_path,
        port=_int(env, "PORT", 8080, minimum=1),
        log_level=_raw(env, "LOG_LEVEL", "INFO").upper() or "INFO",
        extra_avoid_topics=parse_topics(_raw(env, "DO_NOT_ANSWER")),
        reply_parts=_int(env, "REPLY_PARTS", 2, minimum=1),
        allowlist_all=allowlist_all,
        blocklist=parse_allowlist(_raw(env, "BLOCKLIST")),
    )

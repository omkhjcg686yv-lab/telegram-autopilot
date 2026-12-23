from __future__ import annotations

from pathlib import Path

from app.config import Settings, load_settings
from app.telegram_login import LoginError

BASE_ENV = {
    "API_ID": "12345",
    "API_HASH": "0123456789abcdef0123456789abcdef",
    "SETUP_TOKEN": "test-token-that-is-long-enough",
    "OPENAI_API_KEY": "test-key",
    "OPENAI_BASE_URL": "https://example.invalid/v1",
    "OPENAI_MODEL": "test-model",
}


def make_settings(tmp_path: Path, **overrides: str) -> Settings:
    env = dict(BASE_ENV)
    env["DATA_DIR"] = str(tmp_path)
    env.update({k: str(v) for k, v in overrides.items()})
    return load_settings(env)


class FakeLogin:
    """Stands in for TelegramLogin: no network, no account."""

    def __init__(self) -> None:
        self.phones: list[str] = []
        self.codes: list[str] = []
        self.closed = False
        self.session_string = "1BVtsOK4FAKE-session-string-for-tests-0123456789"

    async def start(self, phone: str) -> dict:
        self.phones.append(phone)
        return {"status": "code_sent"}

    async def submit_code(self, code: str) -> dict:
        self.codes.append(code)
        if code == "11111":
            return {"status": "needs_password"}
        if code == "00000":
            raise LoginError("code_invalid", "الكود غلط")
        return {"status": "done", "session": self.session_string}

    async def submit_password(self, password: str) -> dict:
        if password == "wrong":
            raise LoginError("password_invalid", "الباسورد غلط")
        return {"status": "done", "session": self.session_string}

    async def close(self) -> None:
        self.closed = True

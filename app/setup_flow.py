"""The one-time setup: phone -> code -> optional 2FA -> session file.

Holds at most one in-progress login. Once a session exists the flow refuses to
do anything, which is what makes the setup page harmless after first use.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import time
from pathlib import Path
from typing import Awaitable, Callable

from .telegram_login import LoginError

log = logging.getLogger(__name__)

PHONE_RE = re.compile(r"^\+?[0-9]{7,15}$")
MAX_TOKEN_FAILURES = 10
TOKEN_LOCKOUT_SECONDS = 15 * 60


class SetupFlow:
    def __init__(
        self,
        session_path: Path,
        token: str,
        login_factory: Callable[[], object],
        clock: Callable[[], float] = time.time,
        on_done: Callable[[], Awaitable[None] | None] | None = None,
    ) -> None:
        self.session_path = Path(session_path)
        self._token = token
        self._factory = login_factory
        self._clock = clock
        self._on_done = on_done
        self._login = None
        self._failures = 0
        self._locked_until = 0.0

    # ---------- state ----------
    def configured(self) -> bool:
        try:
            return self.session_path.exists() and self.session_path.stat().st_size > 10
        except OSError:
            return False

    def read_session(self) -> str | None:
        if not self.configured():
            return None
        try:
            value = self.session_path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return value or None

    # ---------- token ----------
    def token_ok(self, token: str) -> bool:
        """Constant-time check of the setup token."""
        return hmac.compare_digest(str(token or ""), self._token)

    # Kept as an alias so older callers keep working.
    _token_ok = token_ok

    def _guard(self, token: str) -> dict | None:
        now = self._clock()
        if now < self._locked_until:
            return {"status": "error", "code": "too_many_attempts", "message": "محاولات كتير غلط. استنى شوية وجرب تاني."}
        if not self._token_ok(token):
            self._failures += 1
            log.warning("event=setup_bad_token failures=%s", self._failures)
            if self._failures >= MAX_TOKEN_FAILURES:
                self._locked_until = now + TOKEN_LOCKOUT_SECONDS
                self._failures = 0
            return {"status": "error", "code": "bad_token", "message": "التوكن غلط. افتح الصفحة بالرابط اللي فيه التوكن الصح."}
        if self.configured():
            return {"status": "error", "code": "already_configured", "message": "الحساب متسجل خلاص. الصفحة دي اتقفلت."}
        return None

    # ---------- steps ----------
    async def start(self, token: str, phone: str) -> dict:
        blocked = self._guard(token)
        if blocked:
            return blocked
        cleaned = re.sub(r"[\s\-()]", "", str(phone or ""))
        if not PHONE_RE.match(cleaned):
            return {"status": "error", "code": "phone_invalid", "message": "اكتب الرقم بصيغة دولية، مثال: +201234567890"}
        if self._login is None:
            self._login = self._factory()
        try:
            await self._login.start(cleaned)
        except LoginError as exc:
            return {"status": "error", "code": exc.code, "message": exc.message}
        except Exception as exc:  # noqa: BLE001
            log.warning("event=setup_start_failed error=%s", type(exc).__name__)
            return {"status": "error", "code": "start_failed", "message": "مش قادر أبعت الكود. جرّب تاني."}
        log.info("event=setup_code_sent")
        return {"status": "code_sent", "message": "بعتنا كود على تليجرام. اكتبه هنا."}

    async def submit_code(self, token: str, code: str) -> dict:
        blocked = self._guard(token)
        if blocked:
            return blocked
        if self._login is None:
            return {"status": "error", "code": "no_login", "message": "مفيش تسجيل شغال. ابدأ بالرقم تاني."}
        cleaned = re.sub(r"\s", "", str(code or ""))
        if not cleaned.isdigit():
            return {"status": "error", "code": "code_invalid", "message": "الكود أرقام بس."}
        try:
            result = await self._login.submit_code(cleaned)
        except LoginError as exc:
            return {"status": "error", "code": exc.code, "message": exc.message}
        except Exception as exc:  # noqa: BLE001
            log.warning("event=setup_code_failed error=%s", type(exc).__name__)
            return {"status": "error", "code": "code_failed", "message": "الكود مش مقبول. جرّب تاني."}
        if result.get("status") == "needs_password":
            log.info("event=setup_needs_password")
            return {"status": "needs_password", "message": "الحساب عليه تحقق بخطوتين. اكتب باسورد التحقق."}
        return await self._finish(str(result.get("session") or ""))

    async def submit_password(self, token: str, password: str) -> dict:
        blocked = self._guard(token)
        if blocked:
            return blocked
        if self._login is None:
            return {"status": "error", "code": "no_login", "message": "مفيش تسجيل شغال. ابدأ بالرقم تاني."}
        if not str(password or ""):
            return {"status": "error", "code": "password_empty", "message": "اكتب باسورد التحقق بخطوتين."}
        try:
            result = await self._login.submit_password(str(password))
        except LoginError as exc:
            return {"status": "error", "code": exc.code, "message": exc.message}
        except Exception as exc:  # noqa: BLE001
            log.warning("event=setup_password_failed error=%s", type(exc).__name__)
            return {"status": "error", "code": "password_failed", "message": "تسجيل الدخول فشل. جرّب تاني."}
        return await self._finish(str(result.get("session") or ""))

    # ---------- finish ----------
    async def _finish(self, session_string: str) -> dict:
        if len(session_string) < 20:
            return {"status": "error", "code": "empty_session", "message": "تليجرام رجع جلسة فاضية. جرّب من الأول."}
        self._save_session(session_string)
        await self._close_login()
        log.info("event=setup_done session_saved=true")
        if self._on_done is not None:
            try:
                result = self._on_done()
                if hasattr(result, "__await__"):
                    await result  # type: ignore[func-returns-value]
            except Exception as exc:  # noqa: BLE001
                log.warning("event=setup_on_done_failed error=%s", type(exc).__name__)
        return {"status": "done", "message": "تم. البوت بقى شغال على حسابك."}

    def _save_session(self, session_string: str) -> None:
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.session_path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(session_string.strip())
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            os.replace(tmp, self.session_path)
        os.chmod(self.session_path, 0o600)

    async def _close_login(self) -> None:
        if self._login is not None:
            try:
                await self._login.close()
            except Exception:  # noqa: BLE001
                pass
            self._login = None

    async def close(self) -> None:
        await self._close_login()

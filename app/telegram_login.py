"""Thin wrapper around Telethon's sign-in, used only by the setup flow."""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

DEVICE_MODEL = "Samsung SM-A125F"
SYSTEM_VERSION = "SDK 33"
APP_VERSION = "10.6.1"


class LoginError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TelegramLogin:
    """One in-progress login. Created by the setup flow, thrown away after."""

    def __init__(self, api_id: int, api_hash: str) -> None:
        self._api_id = api_id
        self._api_hash = api_hash
        self._client = None
        self._phone: str | None = None
        self._phone_code_hash: str | None = None

    async def start(self, phone: str) -> dict:
        from telethon import TelegramClient
        from telethon.errors import FloodWaitError, PhoneNumberInvalidError
        from telethon.sessions import StringSession

        await self.close()
        client = TelegramClient(
            StringSession(),
            self._api_id,
            self._api_hash,
            device_model=DEVICE_MODEL,
            system_version=SYSTEM_VERSION,
            app_version=APP_VERSION,
            lang_code="ar",
            system_lang_code="ar",
            connection_retries=3,
            retry_delay=2,
        )
        try:
            await client.connect()
            sent = await client.send_code_request(phone)
        except PhoneNumberInvalidError as exc:
            await client.disconnect()
            raise LoginError("phone_invalid", "رقم التليفون مش مقبول عند تليجرام. راجع الرقم وجرب تاني.") from exc
        except FloodWaitError as exc:
            await client.disconnect()
            raise LoginError("flood_wait", f"تليجرام طالب نستنى {exc.seconds} ثانية قبل ما نطلب كود تاني.") from exc
        except Exception as exc:  # noqa: BLE001
            await client.disconnect()
            raise LoginError("start_failed", "مش قادر أبعت الكود. راجع API_ID و API_HASH والإنترنت.") from exc
        self._client = client
        self._phone = phone
        self._phone_code_hash = sent.phone_code_hash
        return {"status": "code_sent"}

    async def submit_code(self, code: str) -> dict:
        from telethon.errors import (
            PhoneCodeExpiredError,
            PhoneCodeInvalidError,
            SessionPasswordNeededError,
        )
        from telethon.sessions import StringSession

        if self._client is None or self._phone is None:
            raise LoginError("no_login", "مفيش تسجيل شغال. ابدأ من الأول بالرقم.")
        try:
            await self._client.sign_in(phone=self._phone, code=code, phone_code_hash=self._phone_code_hash)
        except SessionPasswordNeededError:
            return {"status": "needs_password"}
        except PhoneCodeInvalidError as exc:
            raise LoginError("code_invalid", "الكود غلط. جرّب الكود اللي وصلك بالظبط.") from exc
        except PhoneCodeExpiredError as exc:
            raise LoginError("code_expired", "الكود انتهت صلاحيته. ارجع للخطوة الأولى واطلب كود جديد.") from exc
        except Exception as exc:  # noqa: BLE001
            log.warning("event=sign_in_failed error=%s", type(exc).__name__)
            raise LoginError("code_failed", "تسجيل الدخول فشل. جرّب تاني.") from exc
        return {"status": "done", "session": StringSession.save(self._client.session)}

    async def submit_password(self, password: str) -> dict:
        from telethon.errors import PasswordHashInvalidError
        from telethon.sessions import StringSession

        if self._client is None:
            raise LoginError("no_login", "مفيش تسجيل شغال. ابدأ من الأول بالرقم.")
        try:
            await self._client.sign_in(password=password)
        except PasswordHashInvalidError as exc:
            raise LoginError("password_invalid", "باسورد التحقق بخطوتين غلط.") from exc
        except Exception as exc:  # noqa: BLE001
            log.warning("event=password_sign_in_failed error=%s", type(exc).__name__)
            raise LoginError("password_failed", "تسجيل الدخول فشل. جرّب تاني.") from exc
        return {"status": "done", "session": StringSession.save(self._client.session)}

    async def close(self) -> None:
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:  # noqa: BLE001
                pass
            self._client = None


def default_login_factory(api_id: int, api_hash: str):
    def factory() -> TelegramLogin:
        return TelegramLogin(api_id, api_hash)

    return factory

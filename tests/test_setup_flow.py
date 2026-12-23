from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path

from app.setup_flow import SetupFlow
from tests.helpers import FakeLogin

TOKEN = "setup-token-for-tests-123456"


class SetupFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.session_path = self.data_dir / "session.string"
        self.login = FakeLogin()
        self.done_calls = 0
        self.flow = SetupFlow(
            session_path=self.session_path,
            token=TOKEN,
            login_factory=lambda: self.login,
            on_done=self._on_done,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _on_done(self) -> None:
        self.done_calls += 1

    async def test_full_flow_saves_the_session(self):
        result = await self.flow.start(TOKEN, "+20 123 456 7890")
        self.assertEqual(result["status"], "code_sent")
        self.assertEqual(self.login.phones, ["+201234567890"])

        result = await self.flow.submit_code(TOKEN, "54321")
        self.assertEqual(result["status"], "done")

        self.assertTrue(self.session_path.exists())
        self.assertEqual(self.session_path.read_text().strip(), self.login.session_string)
        mode = stat.S_IMODE(os.stat(self.session_path).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertTrue(self.flow.configured())
        self.assertEqual(self.done_calls, 1)

    async def test_two_factor_step(self):
        await self.flow.start(TOKEN, "+201234567890")
        result = await self.flow.submit_code(TOKEN, "11111")
        self.assertEqual(result["status"], "needs_password")
        self.assertFalse(self.session_path.exists())

        bad = await self.flow.submit_password(TOKEN, "wrong")
        self.assertEqual(bad["status"], "error")
        self.assertFalse(self.session_path.exists())

        good = await self.flow.submit_password(TOKEN, "correct-horse")
        self.assertEqual(good["status"], "done")
        self.assertTrue(self.session_path.exists())

    async def test_wrong_token_is_refused(self):
        result = await self.flow.start("nope", "+201234567890")
        self.assertEqual(result["code"], "bad_token")
        self.assertEqual(self.login.phones, [])
        self.assertFalse(self.session_path.exists())

    async def test_token_is_locked_after_repeated_failures(self):
        for _ in range(10):
            await self.flow.start("nope", "+201234567890")
        result = await self.flow.start(TOKEN, "+201234567890")
        self.assertEqual(result["code"], "too_many_attempts")

    async def test_setup_stops_working_once_a_session_exists(self):
        await self.flow.start(TOKEN, "+201234567890")
        await self.flow.submit_code(TOKEN, "54321")

        again = await self.flow.start(TOKEN, "+201234567890")
        self.assertEqual(again["code"], "already_configured")
        again = await self.flow.submit_code(TOKEN, "54321")
        self.assertEqual(again["code"], "already_configured")

    async def test_session_survives_a_restart(self):
        await self.flow.start(TOKEN, "+201234567890")
        await self.flow.submit_code(TOKEN, "54321")

        restarted = SetupFlow(
            session_path=self.session_path,
            token=TOKEN,
            login_factory=lambda: FakeLogin(),
        )
        self.assertTrue(restarted.configured())
        self.assertEqual(restarted.read_session(), self.login.session_string)
        blocked = await restarted.start(TOKEN, "+201234567890")
        self.assertEqual(blocked["code"], "already_configured")

    async def test_phone_must_be_international(self):
        for phone in ("", "abc", "123", "+2012345678901234"):
            result = await self.flow.start(TOKEN, phone)
            self.assertEqual(result["code"], "phone_invalid", phone)

    async def test_empty_session_is_not_saved(self):
        class EmptyLogin(FakeLogin):
            async def submit_code(self, code: str) -> dict:
                return {"status": "done", "session": ""}

        flow = SetupFlow(self.session_path, TOKEN, lambda: EmptyLogin())
        await flow.start(TOKEN, "+201234567890")
        result = await flow.submit_code(TOKEN, "54321")
        self.assertEqual(result["code"], "empty_session")
        self.assertFalse(self.session_path.exists())

    async def test_failed_code_keeps_the_login_open(self):
        await self.flow.start(TOKEN, "+201234567890")
        result = await self.flow.submit_code(TOKEN, "00000")
        self.assertEqual(result["status"], "error")
        self.assertFalse(self.session_path.exists())
        # A second, correct attempt still works.
        result = await self.flow.submit_code(TOKEN, "54321")
        self.assertEqual(result["status"], "done")


if __name__ == "__main__":
    unittest.main()

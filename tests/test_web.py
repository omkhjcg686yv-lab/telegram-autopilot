from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from fastapi.testclient import TestClient

    from app.state import RuntimeState
    from app.web import create_app

    HAVE_WEB = True
except Exception:  # pragma: no cover - only when fastapi/httpx are absent
    HAVE_WEB = False

from app.setup_flow import SetupFlow
from tests.helpers import FakeLogin, make_settings

TOKEN = "setup-token-for-tests-123456"


@unittest.skipUnless(HAVE_WEB, "fastapi/httpx not installed")
class WebTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.settings = make_settings(self.data_dir, SETUP_TOKEN=TOKEN)
        self.login = FakeLogin()
        self.flow = SetupFlow(self.settings.session_path, TOKEN, lambda: self.login)
        self.state = RuntimeState()
        self.client = TestClient(create_app(self.settings, self.flow, self.state))

    def tearDown(self):
        self.tmp.cleanup()

    def test_setup_page_needs_the_token(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("الصفحة مقفولة", response.text)

    def test_setup_page_opens_with_the_token(self):
        response = self.client.get(f"/?token={TOKEN}")
        self.assertIn("رقم التليفون", response.text)
        self.assertNotIn("الصفحة مقفولة", response.text)

    def test_api_rejects_a_wrong_token(self):
        response = self.client.post("/api/setup/start", json={"token": "wrong", "phone": "+201234567890"})
        self.assertEqual(response.json()["code"], "bad_token")

    def test_done_page_replaces_setup_after_login(self):
        self.client.post("/api/setup/start", json={"token": TOKEN, "phone": "+201234567890"})
        self.client.post("/api/setup/code", json={"token": TOKEN, "code": "54321"})
        response = self.client.get(f"/?token={TOKEN}")
        self.assertIn("تم", response.text)
        self.assertNotIn("رقم التليفون", response.text)
        # And the setup API refuses to run again.
        again = self.client.post("/api/setup/start", json={"token": TOKEN, "phone": "+201234567890"})
        self.assertEqual(again.json()["code"], "already_configured")

    def test_status_has_no_secrets(self):
        payload = self.client.get("/status").json()
        self.assertIn("configured", payload)
        self.assertIn("allowlist_all", payload)
        self.assertFalse(payload["configured"])
        body = str(payload)
        self.assertNotIn(TOKEN, body)
        self.assertNotIn(self.settings.api_hash, body)
        self.assertNotIn(self.settings.openai_api_key, body)

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"ok": True})


if __name__ == "__main__":
    unittest.main()

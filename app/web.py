"""The phone-friendly setup page and a tiny status endpoint."""
from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import Body, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .config import Settings
from .setup_flow import SetupFlow
from .state import RuntimeState

log = logging.getLogger(__name__)

BASE_STYLE = """
:root { color-scheme: dark; }
* { box-sizing: border-box; }
body {
  margin: 0; min-height: 100vh; padding: 24px 18px 40px;
  background: #0d1117; color: #e6edf3;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Tahoma, sans-serif;
  direction: rtl; line-height: 1.7;
}
.card { max-width: 460px; margin: 0 auto; background: #161b22; border: 1px solid #263041;
  border-radius: 18px; padding: 22px 20px; box-shadow: 0 18px 40px rgba(0,0,0,.35); }
h1 { font-size: 21px; margin: 0 0 6px; }
p.sub { color: #9aa7b4; font-size: 14px; margin: 0 0 20px; }
label { display: block; font-size: 14px; margin: 14px 0 6px; color: #c9d4e0; }
input { width: 100%; padding: 13px 14px; font-size: 17px; border-radius: 12px;
  border: 1px solid #303a4a; background: #0d1117; color: #e6edf3; }
input:focus { outline: 2px solid #2f81f7; border-color: #2f81f7; }
button { width: 100%; margin-top: 18px; padding: 14px; font-size: 17px; font-weight: 600;
  border: 0; border-radius: 12px; background: #238636; color: #fff; }
button:disabled { background: #2a3340; color: #7d8794; }
.step { display: none; }
.step.active { display: block; }
.msg { margin-top: 14px; font-size: 14px; min-height: 22px; }
.msg.error { color: #ff7b72; }
.msg.ok { color: #3fb950; }
.hint { color: #8b949e; font-size: 13px; margin-top: 14px; }
.warn { background: #1c2128; border: 1px solid #30363d; border-radius: 12px;
  padding: 12px 14px; font-size: 13px; color: #d0d7de; margin-top: 18px; }
code { background: #0d1117; padding: 2px 6px; border-radius: 6px; font-size: 13px; }
.big { font-size: 42px; text-align: center; margin: 10px 0; }
"""

SETUP_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>إعداد الرد الآلي</title>
<style>__STYLE__</style>
</head>
<body>
<div class="card">
  <h1>إعداد الرد الآلي</h1>
  <p class="sub">تسجيل حسابك مرة واحدة بس. بعد كده الصفحة دي بتتقفل لوحدها.</p>

  <div id="step1" class="step active">
    <label for="phone">رقم التليفون (بصيغة دولية)</label>
    <input id="phone" type="tel" inputmode="tel" placeholder="+201234567890" autocomplete="tel">
    <button id="btn1" onclick="sendPhone()">ابعت الكود</button>
    <div id="msg1" class="msg"></div>
  </div>

  <div id="step2" class="step">
    <label for="code">الكود اللي وصلك على تليجرام</label>
    <input id="code" type="text" inputmode="numeric" placeholder="12345" autocomplete="one-time-code">
    <button id="btn2" onclick="sendCode()">تأكيد الكود</button>
    <div id="msg2" class="msg"></div>
    <div class="hint">الكود بيوصل جوه تليجرام نفسه في محادثة "Telegram"، أو SMS لو مفيش جلسة مفتوحة.</div>
  </div>

  <div id="step3" class="step">
    <label for="password">باسورد التحقق بخطوتين</label>
    <input id="password" type="password" autocomplete="current-password">
    <button id="btn3" onclick="sendPassword()">تأكيد</button>
    <div id="msg3" class="msg"></div>
    <div class="hint">لو مش فاكره: تليجرام ← الإعدادات ← الخصوصية والأمان ← التحقق بخطوتين.</div>
  </div>

  <div class="warn">
    الجلسة اللي بتتسجل هنا بتدي تحكم كامل في حسابك. متشاركهاش مع حد،
    ولو حسيت إنها اتسرّبت اقفلها من تليجرام: الإعدادات ← الأجهزة.
  </div>
</div>
<script>
const TOKEN = new URLSearchParams(location.search).get("token") || "";

function show(n) {
  for (const i of [1, 2, 3]) {
    document.getElementById("step" + i).classList.toggle("active", i === n);
  }
}
function say(n, text, ok) {
  const el = document.getElementById("msg" + n);
  el.textContent = text || "";
  el.className = "msg " + (ok ? "ok" : "error");
}
function busy(n, on) {
  const btn = document.getElementById("btn" + n);
  if (btn) btn.disabled = on;
}
async function call(path, body, n) {
  busy(n, true);
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(Object.assign({token: TOKEN}, body)),
    });
    const data = await res.json();
    return data;
  } catch (e) {
    return {status: "error", message: "مشكلة في الاتصال. جرّب تاني."};
  } finally {
    busy(n, false);
  }
}
async function sendPhone() {
  const phone = document.getElementById("phone").value.trim();
  if (!phone) { say(1, "اكتب الرقم الأول.", false); return; }
  const data = await call("/api/setup/start", {phone}, 1);
  if (data.status === "code_sent") {
    say(1, "تمام، الكود اتبعت.", true);
    show(2);
    document.getElementById("code").focus();
  } else {
    say(1, data.message || "حصلت مشكلة.", false);
  }
}
async function sendCode() {
  const code = document.getElementById("code").value.trim();
  if (!code) { say(2, "اكتب الكود.", false); return; }
  const data = await call("/api/setup/code", {code}, 2);
  if (data.status === "done") { location.reload(); return; }
  if (data.status === "needs_password") {
    say(2, "الحساب عليه تحقق بخطوتين.", true);
    show(3);
    document.getElementById("password").focus();
    return;
  }
  say(2, data.message || "الكود مش مقبول.", false);
}
async function sendPassword() {
  const password = document.getElementById("password").value;
  if (!password) { say(3, "اكتب الباسورد.", false); return; }
  const data = await call("/api/setup/password", {password}, 3);
  if (data.status === "done") { location.reload(); return; }
  say(3, data.message || "الباسورد مش مقبول.", false);
}
</script>
</body>
</html>
"""

DONE_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>تم</title>
<style>__STYLE__</style>
</head>
<body>
<div class="card">
  <div class="big">✅</div>
  <h1>تم</h1>
  <p class="sub">الحساب متسجل والرد الآلي شغال. الصفحة دي مبقاش ليها لازمة، اقفلها.</p>
  <p class="hint">لو حبيت توقف الرد الآلي في أي وقت: غيّر <code>AUTOPILOT_ENABLED=false</code> في Railway.</p>
</div>
</body>
</html>
"""

LOCKED_PAGE = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>الصفحة مقفولة</title>
<style>__STYLE__</style>
</head>
<body>
<div class="card">
  <h1>الصفحة مقفولة</h1>
  <p class="sub">صفحة الإعداد بتفتح بس بالرابط اللي فيه التوكن الصح، وبس قبل ما الحساب يتسجل.</p>
  <p class="hint">افتح الرابط بالشكل ده: <code>https://your-app.up.railway.app/?token=...</code></p>
</div>
</body>
</html>
"""


def _page(template: str) -> HTMLResponse:
    return HTMLResponse(
        template.replace("__STYLE__", BASE_STYLE),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


def create_app(settings: Settings, flow: SetupFlow, state: RuntimeState) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"ok": True}

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        if flow.configured():
            return _page(DONE_PAGE)
        token = request.query_params.get("token", "")
        if not flow.token_ok(token):
            return _page(LOCKED_PAGE)
        return _page(SETUP_PAGE)

    @app.get("/status")
    async def status() -> JSONResponse:
        payload = {
            "configured": flow.configured(),
            "enabled": settings.enabled,
            "model_ready": settings.model_ready,
            "allowlist_count": len(settings.allowlist),
            "allowlist_all": settings.allowlist_all,
            "blocklist_count": len(settings.blocklist),
            "bot_running": state.bot_running,
            "bot_account": state.bot_account,
            "replies_sent": state.replies_sent,
            "skipped": state.skipped,
            "last_decision": state.last_decision,
            "last_error": state.last_error,
            "uptime_seconds": int(time.time() - state.started_at),
        }
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @app.post("/api/setup/start")
    async def setup_start(payload: dict = Body(...)) -> JSONResponse:
        result = await flow.start(str(payload.get("token") or ""), str(payload.get("phone") or ""))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/setup/code")
    async def setup_code(payload: dict = Body(...)) -> JSONResponse:
        result = await flow.submit_code(str(payload.get("token") or ""), str(payload.get("code") or ""))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    @app.post("/api/setup/password")
    async def setup_password(payload: dict = Body(...)) -> JSONResponse:
        result = await flow.submit_password(str(payload.get("token") or ""), str(payload.get("password") or ""))
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    return app

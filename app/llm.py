"""The model call: an OpenAI-compatible client pointed at a base URL.

The model only ever writes the text of a reply. Whether a reply may be sent at
all is decided here, in code: unclear output, self-disclosure or an empty
answer all become "skip".
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from dataclasses import dataclass

from .persona import Persona

log = logging.getLogger(__name__)

SKIP_ACTIONS = {"skip", "ignore", "no_reply", "none"}

_SELF_DISCLOSURE = re.compile(
    r"(انا|أنا)\s+(بوت|روبوت|ذكاء\s*اصطناعي)|as an ai|i am an ai|chatgpt|مساعد\s+آلي",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class BrainDecision:
    action: str  # "reply" | "skip"
    text: str = ""
    reason: str = ""

    @property
    def should_reply(self) -> bool:
        return self.action == "reply" and bool(self.text.strip())


def _strip_fences(raw: str) -> str:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
    text = re.sub(r"```$", "", text).strip()
    return text


def parse_decision(raw: str, max_chars: int = 280) -> BrainDecision:
    """Turn the model's raw text into a decision we can act on safely."""
    text = _strip_fences(raw)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return BrainDecision("skip", reason="model_unparsed")
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return BrainDecision("skip", reason="model_unparsed")
    if not isinstance(data, dict):
        return BrainDecision("skip", reason="model_unparsed")

    action = str(data.get("action") or "").strip().lower()
    reason = str(data.get("reason") or "").strip()[:120]
    reply = str(data.get("reply") or "").strip()

    if action in SKIP_ACTIONS or action not in {"reply"}:
        return BrainDecision("skip", reason=reason or "model_skip")
    if not reply:
        return BrainDecision("skip", reason="empty_reply")
    if _SELF_DISCLOSURE.search(reply):
        return BrainDecision("skip", reason="model_self_disclosed")

    reply = re.sub(r"\s+", " ", reply).strip()
    if len(reply) > max_chars:
        cut = reply[:max_chars]
        for sep in ("؟", "?", ".", "،", "!", "\n"):
            idx = cut.rfind(sep)
            if idx > max_chars * 0.5:
                cut = cut[: idx + 1]
                break
        reply = cut.strip()
    if not reply:
        return BrainDecision("skip", reason="empty_reply")
    return BrainDecision("reply", text=reply, reason=reason or "ok")


class Brain:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        persona: Persona,
        timeout_seconds: float = 30.0,
        max_reply_chars: int = 280,
    ) -> None:
        from openai import AsyncOpenAI  # imported here so tests need no network client

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=timeout_seconds)
        self._model = model
        self._persona = persona
        self._timeout = timeout_seconds
        self._max_chars = max_reply_chars

    async def decide(self, incoming_text: str, history: list[dict], sender_name: str) -> BrainDecision:
        messages = [{"role": "system", "content": self._persona.system_prompt()}]
        for turn in history:
            role = "assistant" if turn.get("role") == "assistant" else "user"
            content = str(turn.get("text") or "").strip()
            if content:
                messages.append({"role": role, "content": content})
        prefix = f"الرسالة الجديدة من {sender_name}:\n" if sender_name else "الرسالة الجديدة:\n"
        messages.append({"role": "user", "content": prefix + incoming_text.strip()})

        try:
            response = await asyncio.wait_for(
                self._client.chat.completions.create(
                    model=self._model,
                    messages=messages,
                    temperature=0.7,
                    max_tokens=220,
                ),
                timeout=self._timeout,
            )
        except asyncio.TimeoutError:
            return BrainDecision("skip", reason="model_timeout")
        except Exception as exc:  # noqa: BLE001 - never let a model error crash the bot
            log.warning("event=model_error error=%s", type(exc).__name__)
            return BrainDecision("skip", reason="model_error")

        try:
            raw = response.choices[0].message.content or ""
        except (AttributeError, IndexError):
            return BrainDecision("skip", reason="model_empty_response")
        return parse_decision(raw, self._max_chars)

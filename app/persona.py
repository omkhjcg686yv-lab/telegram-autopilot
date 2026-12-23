"""Persona: how the owner writes, loaded from config/persona.toml.

The file is data, not code, so it can be edited without touching the app.
Empty fields are dropped instead of being sent to the model as blanks.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - only on older local Python
    import tomli as tomllib  # type: ignore[no-redef]

log = logging.getLogger(__name__)

DEFAULT_AVOID_TOPICS: tuple[str, ...] = (
    "سعر", "تمن", "بكام", "بكم", "تكلفة", "مصاريف", "فلوس", "جنيه", "دولار", "ريال", "درهم", "دفع", "تحويل",
    "رقم كارت", "فيزا", "قسط", "قرض", "فاتورة", "حساب بنكي",
    "اوعد", "وعد", "ضمان", "اتفقنا", "عقد",
    "باسورد", "password", "رقم سري", "كود التحقق", "otp",
    "بوت", "روبوت", "ذكاء اصطناعي",
)


@dataclass(frozen=True)
class Persona:
    name: str = "صاحب الحساب"
    language: str = "مصري عامي"
    age: str = ""
    city: str = ""
    job: str = ""
    max_chars: int = 180
    emoji: str = "only_if_they_use"
    style_notes: str = ""
    facts: dict[str, str] = field(default_factory=dict)
    avoid_topics: tuple[str, ...] = DEFAULT_AVOID_TOPICS
    extra_prompt: str = ""

    def style_rules(self) -> list[str]:
        rules = [
            f"اكتب {self.language}، زي ما شاب مصري بيكتب على تليجرام.",
            f"خلي الرد قصير: {self.max_chars} حرف كحد أقصى، سطر أو سطرين.",
            "متبدأش بـ\"أهلاً بك\" ولا تكتب رسمي ولا تشرح كتير.",
            "متعملش فقرة ولا نقاط ولا تنسيق ماركداون.",
        ]
        if self.emoji == "never":
            rules.append("ممنوع تستخدم إيموجي خالص.")
        elif self.emoji == "only_if_they_use":
            rules.append("مستخدمش إيموجي إلا لو الطرف التاني استخدم إيموجي في رسالته.")
        else:
            rules.append("الإيموجي مسموح بشكل بسيط جداً.")
        if self.style_notes.strip():
            rules.append(self.style_notes.strip())
        return rules

    def fact_lines(self) -> list[str]:
        lines = []
        for key, value in self.facts.items():
            value = (value or "").strip()
            if value:
                lines.append(f"- {key.strip()}: {value}")
        for label, value in (("السن", self.age), ("المدينة", self.city), ("الشغل", self.job)):
            value = (value or "").strip()
            if value:
                lines.append(f"- {label}: {value}")
        return lines

    def system_prompt(self) -> str:
        parts = [
            f"انت بترد على رسايل تليجرام الخاصة بدل {self.name}، كأنك هو.",
            "الرد بيتبعت من حسابه الشخصي، فالطرف التاني مش عارف إن فيه مساعد بيرد.",
            "",
            "قواعد الكتابة:",
        ]
        parts.extend(f"- {rule}" for rule in self.style_rules())
        parts += [
            "",
            "حقائق مسموح تستخدمها (ومتخترعش أي حقيقة تانية، ولا تكتب تفاصيل شخصية مش موجودة هنا):",
        ]
        facts = self.fact_lines()
        parts.extend(facts if facts else ["- (مفيش حقائق متسجلة، فمتقولش أي حاجة عن حياته)"])
        parts += [
            "",
            "لو الرسالة فيها حاجة من دول، ارجع action=skip وسبب واضح، ومتكتبش رد:",
            "- سعر أو فلوس أو دفع أو أي وعد أو اتفاق أو ضمان.",
            "- بيانات شخصية (رقم، عنوان، باسورد، كود).",
            "- سؤال انت بوت ولا لا، أو طلب يتكلم مع صاحب الحساب نفسه.",
            "- أي حاجة مش متأكد منها أو محتاجة قرار منه.",
            "",
            "لو مش فاهم أو مش متأكد، ارجع action=skip. السكوت أفضل من رد غلط.",
            "",
            "ارجع JSON بس، من غير أي كلام حواليه، بالشكل ده:",
            '{"action":"reply","reply":"نص الرد","reason":"سبب قصير"}',
            'أو: {"action":"skip","reply":"","reason":"سبب قصير"}',
        ]
        if self.extra_prompt.strip():
            parts += ["", self.extra_prompt.strip()]
        return "\n".join(parts)


def load_persona(path: Path) -> Persona:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        log.warning("event=persona_missing path=%s using_defaults", path)
        return Persona()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - a broken persona must not kill the bot
        log.error("event=persona_invalid path=%s error=%s", path, type(exc).__name__)
        return Persona()

    identity = data.get("identity", {}) or {}
    style = data.get("style", {}) or {}
    facts = {str(k): str(v) for k, v in (data.get("facts", {}) or {}).items()}
    avoid = data.get("avoid", {}) or {}
    prompt = data.get("prompt", {}) or {}

    topics = tuple(str(t) for t in (avoid.get("topics") or []) if str(t).strip())
    if not topics:
        topics = DEFAULT_AVOID_TOPICS

    return Persona(
        name=str(identity.get("name") or "صاحب الحساب"),
        language=str(identity.get("language") or "مصري عامي"),
        age=str(identity.get("age") or ""),
        city=str(identity.get("city") or ""),
        job=str(identity.get("job") or ""),
        max_chars=int(style.get("max_chars") or 180),
        emoji=str(style.get("emoji") or "only_if_they_use"),
        style_notes=str(style.get("notes") or ""),
        facts=facts,
        avoid_topics=topics,
        extra_prompt=str(prompt.get("extra") or ""),
    )

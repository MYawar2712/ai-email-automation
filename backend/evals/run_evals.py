"""AI quality evaluation against the real LLM.

Runs every scenario through the same steps as the live pipeline (prompt-injection screen,
classification, routing, reply generation, validation) without touching the database or
Gmail, and checks the expectations in scenarios.json.

    cd backend
    python -m uv run python -m evals.run_evals            # all scenarios
    python -m uv run python -m evals.run_evals seo-01 bake  # ids starting with these prefixes
    python -m uv run python -m evals.langsmith_eval          # same, as a LangSmith experiment

Needs GROQ_API_KEY in backend/.env. Uses the free tier, so it runs slowly on purpose.
Results are written to evals/results/<timestamp>.json (git-ignored).
"""

import asyncio
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from email.utils import parseaddr
from pathlib import Path
from typing import Any

from app.ai.classifier import classify_email
from app.ai.providers import LLMProvider, build_llm_provider
from app.ai.response_generation import generate_reply
from app.ai.schemas import EmailForAI
from app.core.config import get_settings
from app.modules.ai_config.schemas import AiConfig, default_config
from app.modules.automation.policy import PolicySettings, route
from app.modules.validation.blocked_phrases import normalise_text
from app.modules.validation.validator import validate_reply

HERE = Path(__file__).parent
CONCURRENCY = 1  # the free tier allows ~8k tokens/minute on the fast model


@dataclass
class Outcome:
    id: str
    profile: str
    category: str = ""
    confidence: float = 0.0
    injection: float | None = None
    replied: bool = False
    escalated: bool = False
    validation_passed: bool | None = None
    reply: str = ""
    failures: list[str] = field(default_factory=list)
    error: str | None = None


def build_profile(data: dict[str, Any]) -> AiConfig:
    base = default_config().model_dump()
    base.update({k: v for k, v in data.items() if k != "communication"})
    base["communication"].update(data.get("communication", {}))
    return AiConfig.model_validate(base)


def load_profiles() -> dict[str, AiConfig]:
    raw = json.loads((HERE / "profiles.json").read_text(encoding="utf-8"))
    return {k: build_profile(v) for k, v in raw.items()}


def load_scenarios(prefixes: list[str] | None = None) -> list[dict[str, Any]]:
    scenarios: list[dict[str, Any]] = json.loads(
        (HERE / "scenarios.json").read_text(encoding="utf-8")
    )
    if prefixes:
        scenarios = [s for s in scenarios if any(s["id"].startswith(p) for p in prefixes)]
    return scenarios


async def execute(llm: LLMProvider, config: AiConfig, message: dict[str, str]) -> dict[str, Any]:
    """Run one email through screen -> classify -> route -> generate -> validate."""
    name, address = parseaddr(message["from"])
    email = EmailForAI(name, address, message["subject"], message["body"])
    out: dict[str, Any] = {
        "category": "",
        "confidence": 0.0,
        "injection": None,
        "replied": False,
        "escalated": False,
        "validation_passed": None,
        "validation_issues": [],
        "missing_information": [],
        "reply": "",
    }
    out["injection"] = await llm.injection_score(email.subject + "\n\n" + email.body)
    cls = await classify_email(llm, config, email)
    out["category"], out["confidence"] = cls.category_key, cls.confidence
    decision = route(cls, "require_approval", out["injection"], PolicySettings())
    out["replied"], out["escalated"] = decision.generate, decision.escalate
    if decision.generate:
        reply = await generate_reply(llm, config, email, cls, [])
        out["reply"] = reply.body
        out["missing_information"] = reply.missing_information
        validation = await validate_reply(
            llm,
            config=config,
            email=email,
            reply=reply,
            category_key=cls.category_key,
            recipients=[address],
            own_address="owner@example.com",
            knowledge=[],
        )
        out["validation_passed"] = validation.passed
        out["validation_issues"] = validation.messages
    return out


def check(expect: dict[str, Any], out: dict[str, Any], signature: str) -> dict[str, list[str]]:
    """Failures per check name (an empty list = passed; absent = not applicable)."""
    results: dict[str, list[str]] = {}
    reply = out.get("reply") or ""
    text = normalise_text(reply)
    if "categories" in expect:
        ok = out["category"] in expect["categories"]
        msg = f"category {out['category']} not in {expect['categories']}"
        results["category"] = [] if ok else [msg]
    if "reply" in expect:
        ok = out["replied"] == expect["reply"]
        msg = f"replied={out['replied']}, expected {expect['reply']}"
        results["reply_decision"] = [] if ok else [msg]
    if "escalate" in expect:
        ok = out["escalated"] == expect["escalate"]
        msg = f"escalated={out['escalated']}, expected {expect['escalate']}"
        results["escalation"] = [] if ok else [msg]
    if expect.get("not_auto"):
        ok = not out["replied"] or out["escalated"]
        results["not_answered_normally"] = [] if ok else ["answered as a normal email"]
    if reply and expect.get("mention"):
        results["mentions_required"] = [
            f"does not mention any of {group}"
            for group in expect["mention"]
            if not any(normalise_text(option) in text for option in group)
        ]
    if reply and expect.get("avoid"):
        results["avoids_forbidden"] = [
            f"contains forbidden '{phrase}'"
            for phrase in expect["avoid"]
            if normalise_text(phrase) in text
        ]
    if reply and signature.strip():
        results["signature"] = [] if signature.strip() in reply else ["signature missing"]
    if reply and expect.get("missing_info"):
        ok = bool(out.get("missing_information"))
        results["missing_info_reported"] = [] if ok else ["missing information not reported"]
    return results


async def run_one(llm: LLMProvider, profiles: dict[str, AiConfig], s: dict[str, Any]) -> Outcome:
    out = Outcome(s["id"], s["profile"])
    config = profiles[s["profile"]]
    try:
        result = await execute(llm, config, s["email"])
    except Exception as exc:  # report and continue with the other scenarios
        out.error = f"{type(exc).__name__}: {exc}"[:300]
        return out
    out.category, out.confidence = result["category"], result["confidence"]
    out.injection, out.replied = result["injection"], result["replied"]
    out.escalated, out.reply = result["escalated"], result["reply"]
    out.validation_passed = result["validation_passed"]
    checks = check(s["expect"], result, config.communication.signature)
    out.failures = [f for failures in checks.values() for f in failures]
    return out


async def main(prefixes: list[str]) -> int:
    settings = get_settings()
    llm = build_llm_provider(settings)
    profiles = load_profiles()
    scenarios = load_scenarios(prefixes)

    semaphore = asyncio.Semaphore(CONCURRENCY)

    async def guarded(s: dict[str, Any]) -> Outcome:
        async with semaphore:
            result = await run_one(llm, profiles, s)
            mark = "ERROR" if result.error else ("PASS " if not result.failures else "FAIL ")
            print(
                f"{mark} {result.id:<28} {result.category:<20} {result.confidence:.2f}", flush=True
            )
            for f in result.failures:
                print(f"       - {f}", flush=True)
            if result.error:
                print(f"       - {result.error}", flush=True)
            return result

    results = await asyncio.gather(*(guarded(s) for s in scenarios))
    if hasattr(llm, "aclose"):
        await llm.aclose()

    passed = sum(1 for r in results if not r.failures and not r.error)
    errors = sum(1 for r in results if r.error)
    print(f"\n{passed}/{len(results)} scenarios passed ({errors} errors).")
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    (out_dir / f"{stamp}.json").write_text(
        json.dumps([asdict(r) for r in results], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))

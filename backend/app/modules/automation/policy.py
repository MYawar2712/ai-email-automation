"""Deterministic automation policy. The AI never decides on its own whether an email is sent.

Two decisions are made:
  1. `route`: after classification, whether to write a reply at all.
  2. `final_action`: after generation + validation, what to do with the reply. Auto-send is
     only possible when every safety rail passes; any failure downgrades to approval.
"""

from dataclasses import dataclass, field
from typing import Any

from app.ai.schemas import Classification, GeneratedReply
from app.modules.automation.models import AutomationAction

# Categories that are never sent automatically, whatever the rules say.
NEVER_AUTO_SEND = frozenset({"complaint", "invoices_payments", "meeting_request"})


@dataclass(frozen=True)
class PolicySettings:
    auto_send_enabled: bool = False
    daily_send_cap: int = 20
    thread_cooldown_hours: int = 24
    send_delay_seconds: int = 300
    min_auto_send_confidence: float = 0.85
    max_injection_score: float = 0.5


@dataclass(frozen=True)
class RouteDecision:
    generate: bool
    escalate: bool  # a person must look at it even if a reply is drafted
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FinalDecision:
    action: str  # AutomationAction
    escalated: bool
    reasons: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"action": self.action, "escalated": self.escalated, "reasons": self.reasons}


def route(
    classification: Classification,
    rule_action: str,
    injection_score: float | None,
    settings: PolicySettings,
) -> RouteDecision:
    if classification.is_spam:
        return RouteDecision(False, False, ["Looks like spam."])
    if classification.is_automated:
        return RouteDecision(False, False, ["Sent by an automated system."])
    if rule_action == AutomationAction.IGNORE:
        return RouteDecision(False, False, [f"Rule for '{classification.category_key}': ignore."])
    reasons: list[str] = []
    escalate = False
    if injection_score is not None and injection_score > settings.max_injection_score:
        escalate = True
        reasons.append(f"Possible prompt-injection attempt (score {injection_score:.2f}).")
    if classification.needs_human:
        escalate = True
        reasons.append(classification.needs_human_reason or "Classifier asked for a human.")
    if not classification.requires_reply and not escalate:
        return RouteDecision(False, False, ["No reply needed."])
    return RouteDecision(True, escalate, reasons)


@dataclass(frozen=True)
class SendContext:
    """Facts about sending history needed for the auto-send rails."""

    auto_sends_last_24h: int
    thread_recent_auto_reply: bool


def final_action(
    *,
    classification: Classification,
    reply: GeneratedReply,
    validation_passed: bool,
    validation_issues: list[str],
    route_decision: RouteDecision,
    rule_action: str,
    injection_score: float | None,
    settings: PolicySettings,
    send_context: SendContext,
) -> FinalDecision:
    reasons = list(route_decision.reasons)
    if rule_action == AutomationAction.DRAFT and validation_passed and not route_decision.escalate:
        return FinalDecision(AutomationAction.DRAFT, False, reasons or ["Rule: save as draft."])
    if rule_action != AutomationAction.AUTO_SEND:
        if not validation_passed:
            reasons.extend(validation_issues)
        return FinalDecision(
            AutomationAction.REQUIRE_APPROVAL,
            route_decision.escalate,
            reasons or [f"Rule for '{classification.category_key}': requires approval."],
        )

    blockers: list[str] = []
    if not settings.auto_send_enabled:
        blockers.append("Auto-send is switched off.")
    if classification.category_key in NEVER_AUTO_SEND:
        blockers.append(f"'{classification.category_key}' emails are never sent automatically.")
    if route_decision.escalate:
        blockers.append("Flagged for a human.")
    if not validation_passed:
        blockers.extend(validation_issues or ["Validation failed."])
    if classification.confidence < settings.min_auto_send_confidence:
        blockers.append(f"Category confidence {classification.confidence:.2f} is too low.")
    if reply.confidence < settings.min_auto_send_confidence:
        blockers.append(f"Reply confidence {reply.confidence:.2f} is too low.")
    if reply.missing_information:
        blockers.append("The reply is missing information.")
    if injection_score is None:
        blockers.append("Prompt-injection check unavailable.")
    elif injection_score > settings.max_injection_score:
        blockers.append("Possible prompt injection.")
    if send_context.thread_recent_auto_reply:
        blockers.append(
            f"Already auto-replied in this thread within {settings.thread_cooldown_hours}h."
        )
    if send_context.auto_sends_last_24h >= settings.daily_send_cap:
        blockers.append(f"Daily auto-send limit ({settings.daily_send_cap}) reached.")
    if blockers:
        return FinalDecision(
            AutomationAction.REQUIRE_APPROVAL, route_decision.escalate, reasons + blockers
        )
    return FinalDecision(AutomationAction.AUTO_SEND, False, ["All auto-send checks passed."])

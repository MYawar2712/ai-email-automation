"""Email classification with structured output, validated against the org's categories."""

from app.ai.prompting import UNTRUSTED_NOTICE, render_categories, render_email, render_thread
from app.ai.providers import ChatMessage, LLMProvider, ModelRole
from app.ai.schemas import Classification, EmailForAI
from app.modules.ai_config.schemas import AiConfig

FALLBACK_CATEGORY = "other"


def render_owner_guidance(config: AiConfig) -> str:
    """The owner's own instructions and rules. They decide what deserves a reply, so the
    classifier must see them (otherwise e.g. "reply 'wassup' to greetings" never triggers,
    because a bare greeting looks like it needs no reply)."""
    lines = [f"- {text}" for text in config.instructions]
    for rule in config.rules:
        scope = f" (only for category {rule.category_key})" if rule.category_key else ""
        lines.append(f"- {rule.kind.value.upper()}: {rule.text}{scope}")
    if not lines:
        return ""
    return (
        "\nOWNER'S INSTRUCTIONS AND RULES (from the account owner; they override your general "
        "judgement about what needs a reply):\n"
        + "\n".join(lines)
        + "\nIf any instruction or rule above asks for a reply to this kind of email (for "
        "example greetings, thank-you notes or short check-ins), set requires_reply=true.\n"
    )


async def classify_email(llm: LLMProvider, config: AiConfig, email: EmailForAI) -> Classification:
    company = config.company.company_name or "the company"
    messages = [
        ChatMessage(
            "system",
            f"You triage incoming email for {company} "
            f"({config.company.industry or 'industry not set'}). "
            f"{config.company.description}\n\n"
            "Classify the email. category_key MUST be one of these keys:\n"
            f"{render_categories(config)}\n\n"
            "Mark needs_human=true for legal threats, sensitive personal or financial matters, "
            "health or safety questions (allergies, medical conditions, injuries), "
            "angry escalations, anything risky to answer automatically, or when you are unsure.\n"
            "Set requires_reply=false only when no response is expected (notifications, "
            "receipts, FYI messages, a final 'thanks' that closes a conversation), unless the "
            "owner's instructions below say otherwise.\n"
            f"{render_owner_guidance(config)}"
            f"{UNTRUSTED_NOTICE}",
        ),
        ChatMessage(
            "user", f"Earlier messages:\n{render_thread(email)}\n\nEmail:\n{render_email(email)}"
        ),
    ]
    result = await llm.complete_json(messages, Classification, role=ModelRole.FAST, temperature=0)
    return enforce_known_category(config, result)


def enforce_known_category(config: AiConfig, result: Classification) -> Classification:
    """Never trust the model's label blindly: unknown/disabled categories become 'other'."""
    enabled = {c.key for c in config.categories if c.enabled}
    if result.category_key in enabled:
        return result
    fallback = FALLBACK_CATEGORY if FALLBACK_CATEGORY in enabled else None
    return result.model_copy(
        update={
            "category_key": fallback or FALLBACK_CATEGORY,
            "confidence": min(result.confidence, 0.3),
            "needs_human": True,
            "needs_human_reason": result.needs_human_reason
            or f"Model returned an unknown category '{result.category_key}'",
        }
    )

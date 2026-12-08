"""Reply generation grounded in the company profile and retrieved knowledge."""

from app.ai.prompting import (
    LENGTH_GUIDE,
    TONE_GUIDE,
    UNTRUSTED_NOTICE,
    effective_style,
    render_company,
    render_email,
    render_rules,
    render_thread,
)
from app.ai.providers import ChatMessage, LLMProvider, ModelRole
from app.ai.schemas import Classification, EmailForAI, GeneratedReply
from app.modules.ai_config.schemas import AiConfig, LanguageMode


def _language_rule(config: AiConfig, detected: str) -> str:
    comm = config.communication
    if comm.language_mode is LanguageMode.FIXED:
        return f"Write the reply in {comm.fixed_language}."
    return f"Write the reply in the sender's language ({detected or 'same as the email'})."


def build_reply_messages(
    config: AiConfig,
    email: EmailForAI,
    classification: Classification,
    knowledge: list[str],
    *,
    extra_guidance: str | None = None,
) -> list[ChatMessage]:
    category = config.category(classification.category_key)
    tone, length = effective_style(config, category)
    comm = config.communication
    style = [
        f"Tone: {tone.value} ({TONE_GUIDE[tone]}).",
        f"Length: {LENGTH_GUIDE[length]}.",
        _language_rule(config, classification.language),
        "Avoid jargon." if comm.avoid_jargon else "",
        "Do not use emojis." if not comm.use_emojis else "Emojis are allowed sparingly.",
        f'Greeting style: "{comm.greeting}".' if comm.greeting else "",
        f'Sign-off: "{comm.sign_off}".' if comm.sign_off else "",
        "Do not add a signature block; it is appended automatically.",
    ]
    category_text = ""
    if category is not None:
        category_text = f"Email category: {category.name}."
        if category.instructions:
            category_text += f"\nCategory-specific instructions: {category.instructions}"
    instructions = "\n".join(f"- {i}" for i in config.instructions) or "(none)"
    knowledge_text = (
        "<<<KNOWLEDGE\n" + "\n---\n".join(knowledge) + "\nKNOWLEDGE>>>"
        if knowledge
        else "(no knowledge base excerpts)"
    )
    system = f"""You write email replies on behalf of this company.

COMPANY PROFILE
{render_company(config)}

WRITING STYLE
{chr(10).join(s for s in style if s)}

{category_text}

BUSINESS RULES (must be followed; NEVER rules are absolute)
{render_rules(config, classification.category_key)}

ADDITIONAL INSTRUCTIONS
{instructions}

GROUNDING
- Only state facts about the company that appear in the profile, the rules/instructions above or
  the knowledge excerpts. Never invent prices, discounts, dates, availability, policies or names.
- If the email asks for something you can't answer from that information, say you'll follow up
  (or ask the sender a clarifying question).
- missing_information: list EVERY question or request in the email that the information above
  does not fully answer (e.g. features, programmes, dates, prices or policies that are not
  listed), even when the reply handles it gracefully. Use an empty list only if everything
  asked is covered.
- Never promise anything a rule forbids. Never commit to meetings, refunds, discounts or
  deadlines unless the rules explicitly allow it.
- List every factual statement about the company you made in `claims`.

{UNTRUSTED_NOTICE}"""
    user = (
        f"Knowledge base excerpts:\n{knowledge_text}\n\n"
        f"Earlier messages in the thread:\n{render_thread(email)}\n\n"
        f"Email to reply to:\n{render_email(email)}\n\n"
        f"Sender's apparent intent: {classification.primary_intent}"
    )
    if extra_guidance:
        user += f"\n\nThe account owner asked for this change to the reply: {extra_guidance}"
    return [ChatMessage("system", system), ChatMessage("user", user)]


def append_signature(config: AiConfig, body: str) -> str:
    signature = config.communication.signature.strip()
    if not signature or signature in body:
        return body.rstrip()
    return f"{body.rstrip()}\n\n{signature}"


def reply_subject(original_subject: str) -> str:
    subject = original_subject.strip() or "(no subject)"
    return subject if subject.lower().startswith("re:") else f"Re: {subject}"


async def generate_reply(
    llm: LLMProvider,
    config: AiConfig,
    email: EmailForAI,
    classification: Classification,
    knowledge: list[str],
    *,
    extra_guidance: str | None = None,
) -> GeneratedReply:
    messages = build_reply_messages(
        config, email, classification, knowledge, extra_guidance=extra_guidance
    )
    reply = await llm.complete_json(messages, GeneratedReply, role=ModelRole.REASONING)
    # Subject and signature are set deterministically, not by the model.
    return reply.model_copy(
        update={
            "subject": reply_subject(email.subject),
            "body": append_signature(config, reply.body),
        }
    )

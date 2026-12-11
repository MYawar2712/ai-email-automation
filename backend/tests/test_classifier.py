"""The classifier decides whether an email needs a reply, so it must see the owner's own
instructions and rules (e.g. "reply 'wassup' to greetings"), not just generic judgement."""

from app.ai.classifier import classify_email
from app.ai.schemas import Classification, EmailForAI
from app.modules.ai_config.schemas import BusinessRule, RuleKind, default_config
from tests.fakes import FakeLLM
from tests.helpers import classification


async def test_classifier_prompt_includes_owner_instructions_and_rules() -> None:
    config = default_config().model_copy(
        update={
            "instructions": ["Reply with 'wassup' whenever you receive a greeting."],
            "rules": [
                BusinessRule(
                    kind=RuleKind.ALWAYS,
                    text="Answer every thank-you note.",
                    category_key="general",
                )
            ],
        }
    )
    llm = FakeLLM({Classification: classification(requires_reply=True)})
    await classify_email(llm, config, EmailForAI("Bob", "bob@x.com", "Hi", "Hi!"))
    [prompt] = llm.prompts_for(Classification)
    assert "Reply with 'wassup' whenever you receive a greeting." in prompt
    assert "Answer every thank-you note." in prompt
    assert "requires_reply" in prompt


async def test_classifier_prompt_without_instructions_has_no_owner_section() -> None:
    llm = FakeLLM({Classification: classification()})
    await classify_email(llm, default_config(), EmailForAI("Bob", "bob@x.com", "Hi", "Hi!"))
    [prompt] = llm.prompts_for(Classification)
    assert "OWNER'S INSTRUCTIONS" not in prompt

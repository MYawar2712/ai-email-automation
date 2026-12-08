"""Unit tests: config operations, diff, strict schema, blocked phrases, classifier guard."""

import pytest

from app.ai.classifier import enforce_known_category
from app.ai.interpreter import Interpretation
from app.ai.prompting import effective_style, render_rules
from app.ai.providers.json_schema import strict_json_schema
from app.ai.response_generation import append_signature, reply_subject
from app.ai.schemas import Classification, Priority, Sentiment
from app.modules.ai_config.diff import diff_configs
from app.modules.ai_config.operations import (
    ConfigOperation,
    OperationError,
    apply_operations,
    check_operation,
)
from app.modules.ai_config.schemas import (
    AiConfig,
    ResponseLength,
    RuleKind,
    Tone,
    default_config,
)
from app.modules.validation.blocked_phrases import find_blocked_phrases


def op(**kw: object) -> ConfigOperation:
    return ConfigOperation.model_validate({"summary": "s", **kw})


def test_default_config_has_eleven_categories() -> None:
    cfg = default_config()
    assert len(cfg.categories) == 11
    assert all(c.is_default and c.enabled for c in cfg.categories)


def test_apply_preserves_unrelated_settings() -> None:
    base = apply_operations(
        default_config(),
        [
            op(op="set_company_field", field="company_name", value="Acme"),
            op(op="add_rule", rule_kind="never", value="Promise discounts"),
        ],
    )
    changed = apply_operations(
        base, [op(op="set_communication_field", field="tone", value="formal")]
    )
    assert changed.communication.tone is Tone.FORMAL
    assert changed.company.company_name == "Acme"
    assert [r.text for r in changed.rules] == ["Promise discounts"]
    assert base.communication.tone is Tone.PROFESSIONAL  # original untouched


@pytest.mark.parametrize(
    ("operation", "message"),
    [
        ({"op": "set_company_field", "field": "password", "value": "x"}, "unknown company field"),
        ({"op": "set_communication_field", "field": "tone", "value": "angry"}, "invalid value"),
        ({"op": "set_communication_field", "field": "use_emojis", "value": "maybe"}, "true or"),
        ({"op": "remove_rule", "target": "does not exist"}, "not found"),
        ({"op": "update_category", "target": "nope", "field": "enabled", "value": "false"}, ""),
        ({"op": "add_rule", "rule_kind": "never", "value": "x", "category_key": "ghost"}, ""),
    ],
)
def test_invalid_operations_are_rejected(operation: dict[str, object], message: str) -> None:
    error = check_operation(default_config(), op(**operation))
    assert error is not None
    assert message in error


def test_category_override_and_scoped_rule() -> None:
    cfg = apply_operations(
        default_config(),
        [
            op(op="update_category", target="complaint", field="tone_override", value="empathetic"),
            op(op="update_category", target="complaint", field="length_override", value="detailed"),
            op(
                op="add_rule", rule_kind="always", value="Apologise first", category_key="complaint"
            ),
            op(op="add_rule", rule_kind="never", value="Share internal prices"),
        ],
    )
    complaint = cfg.category("complaint")
    assert effective_style(cfg, complaint) == (Tone.EMPATHETIC, ResponseLength.DETAILED)
    assert effective_style(cfg, cfg.category("sales_inquiry")) == (
        Tone.PROFESSIONAL,
        ResponseLength.MEDIUM,
    )
    assert "Apologise first" in render_rules(cfg, "complaint")
    assert "Apologise first" not in render_rules(cfg, "sales_inquiry")
    assert "Share internal prices" in render_rules(cfg, "sales_inquiry")

    cleared = apply_operations(
        cfg, [op(op="update_category", target="complaint", field="tone_override", value="null")]
    )
    assert cleared.category("complaint").tone_override is None  # type: ignore[union-attr]


def test_add_and_remove_items() -> None:
    cfg = apply_operations(
        default_config(),
        [
            op(op="add_product", name="SEO audit", description="Full site audit"),
            op(op="add_category", name="Press inquiries", description="Journalists"),
            op(op="add_blocked_phrase", value="guaranteed results"),
            op(op="add_instruction", value="Mention our free trial when relevant."),
        ],
    )
    assert cfg.category("press_inquiries") is not None
    removed = apply_operations(
        cfg,
        [
            op(op="remove_product", target="seo AUDIT"),
            op(op="remove_blocked_phrase", target="Guaranteed Results"),
            op(op="remove_instruction", target="mention our free trial when relevant."),
        ],
    )
    assert removed.products == [] and removed.blocked_phrases == [] and removed.instructions == []


def test_duplicate_product_rejected() -> None:
    cfg = apply_operations(default_config(), [op(op="add_product", name="SEO")])
    with pytest.raises(OperationError, match="already exists"):
        apply_operations(cfg, [op(op="add_product", name="seo")])


def test_diff_reports_changes_additions_removals() -> None:
    before = default_config()
    after = apply_operations(
        before,
        [
            op(op="set_communication_field", field="tone", value="informal"),
            op(op="add_rule", rule_kind=RuleKind.NEVER, value="Promise refunds"),
            op(op="update_category", target="recruitment", field="enabled", value="false"),
        ],
    )
    changes = diff_configs(before.model_dump(mode="json"), after.model_dump(mode="json"))
    as_tuples = {(c.path, c.kind) for c in changes}
    assert ("communication.tone", "changed") in as_tuples
    assert ("rules", "added") in as_tuples
    assert ("categories[Recruitment].enabled", "changed") in as_tuples
    assert diff_configs(after.model_dump(mode="json"), after.model_dump(mode="json")) == []


def test_strict_schema_is_closed_and_fully_required() -> None:
    schema = strict_json_schema(Interpretation)

    def walk(node: object) -> None:
        if isinstance(node, dict):
            assert "$ref" not in node
            if node.get("type") == "object":
                assert node["additionalProperties"] is False
                assert set(node["required"]) == set(node["properties"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)


@pytest.mark.parametrize(
    ("text", "phrases", "expected"),
    [
        ("We offer GUARANTEED   results!", ["guaranteed results"], ["guaranteed results"]),
        ("This is free of charge", ["free"], ["free"]),
        ("Freedom matters", ["free"], []),
        ("Call 100% now", ["100%"], ["100%"]),
        ("nothing here", ["discount"], []),
    ],
)
def test_blocked_phrases(text: str, phrases: list[str], expected: list[str]) -> None:
    assert find_blocked_phrases(text, phrases) == expected


def _classification(category: str, confidence: float = 0.9) -> Classification:
    return Classification(
        primary_intent="x",
        category_key=category,
        priority=Priority.NORMAL,
        sentiment=Sentiment.NEUTRAL,
        customer_intent="x",
        requires_reply=True,
        is_spam=False,
        is_automated=False,
        needs_human=False,
        needs_human_reason=None,
        language="English",
        confidence=confidence,
    )


def test_unknown_or_disabled_category_falls_back_to_other() -> None:
    cfg = apply_operations(
        default_config(),
        [op(op="update_category", target="recruitment", field="enabled", value="false")],
    )
    for label in ("made_up_category", "recruitment"):
        result = enforce_known_category(cfg, _classification(label))
        assert result.category_key == "other"
        assert result.needs_human is True
        assert result.confidence <= 0.3
    ok = enforce_known_category(cfg, _classification("sales_inquiry"))
    assert ok.category_key == "sales_inquiry" and ok.needs_human is False


def test_signature_and_subject_are_deterministic() -> None:
    cfg = AiConfig.model_validate(
        default_config().model_dump() | {"communication": {"signature": "Jane\nAcme Ltd"}}
    )
    assert append_signature(cfg, "Hello\n\nThanks,") == "Hello\n\nThanks,\n\nJane\nAcme Ltd"
    assert append_signature(cfg, "Hi\nJane\nAcme Ltd") == "Hi\nJane\nAcme Ltd"
    assert reply_subject("Pricing question") == "Re: Pricing question"
    assert reply_subject("RE: Pricing") == "RE: Pricing"
    assert reply_subject("") == "Re: (no subject)"

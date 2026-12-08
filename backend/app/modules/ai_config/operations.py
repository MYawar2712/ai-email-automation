"""Typed configuration changes and their application.

The instruction interpreter may ONLY produce these operations. Each one edits the AI
configuration document; none of them can trigger any other action (sending email, changing
permissions, calling tools), so a prompt can never escalate into side effects.
"""

import enum
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.modules.ai_config.schemas import (
    AiConfig,
    BusinessRule,
    EmailCategory,
    ProductService,
    RuleKind,
    slugify_category,
)


class OpType(enum.StrEnum):
    SET_COMPANY_FIELD = "set_company_field"
    SET_COMMUNICATION_FIELD = "set_communication_field"
    ADD_PRODUCT = "add_product"
    REMOVE_PRODUCT = "remove_product"
    ADD_RULE = "add_rule"
    REMOVE_RULE = "remove_rule"
    ADD_CATEGORY = "add_category"
    UPDATE_CATEGORY = "update_category"
    ADD_BLOCKED_PHRASE = "add_blocked_phrase"
    REMOVE_BLOCKED_PHRASE = "remove_blocked_phrase"
    ADD_INSTRUCTION = "add_instruction"
    REMOVE_INSTRUCTION = "remove_instruction"


COMPANY_FIELDS = {
    "company_name",
    "industry",
    "business_type",
    "description",
    "target_audience",
    "website",
}
COMMUNICATION_FIELDS = {
    "tone",
    "response_length",
    "greeting",
    "sign_off",
    "signature",
    "avoid_jargon",
    "use_emojis",
    "language_mode",
    "fixed_language",
}
CATEGORY_FIELDS = {
    "name",
    "description",
    "enabled",
    "tone_override",
    "length_override",
    "instructions",
}
_BOOL_FIELDS = {"avoid_jargon", "use_emojis", "enabled"}
_NULLABLE_FIELDS = {"tone_override", "length_override"}


class ConfigOperation(BaseModel):
    """One proposed change. Flat shape so it works with strict structured output."""

    op: OpType
    field: str | None = Field(
        default=None, description="Field name for set_* and update_category operations."
    )
    value: str | None = Field(
        default=None,
        description='New value as text. Booleans as "true"/"false"; enums by their value; '
        'empty string or "null" clears an optional override.',
    )
    target: str | None = Field(
        default=None,
        description="Existing item to act on: product name, rule text, category key, "
        "blocked phrase or instruction text (for remove_*/update_category).",
    )
    rule_kind: RuleKind | None = None
    category_key: str | None = Field(
        default=None, description="Category the rule applies to, or key for add_category."
    )
    name: str | None = Field(default=None, description="Name for add_product/add_category.")
    description: str | None = None
    summary: str = Field(description="One short human-readable sentence describing the change.")


class OperationError(ValueError):
    pass


def _coerce(field: str, value: str | None) -> Any:
    if field in _NULLABLE_FIELDS and (value is None or value.strip().lower() in {"", "null"}):
        return None
    if value is None:
        raise OperationError(f"'{field}' needs a value")
    if field in _BOOL_FIELDS:
        lowered = value.strip().lower()
        if lowered not in {"true", "false"}:
            raise OperationError(f"'{field}' must be true or false")
        return lowered == "true"
    return value


def _find(items: list[Any], attr: str, target: str | None) -> Any:
    if not target:
        raise OperationError("target is required")
    wanted = target.strip().lower()
    for item in items:
        if str(getattr(item, attr)).strip().lower() == wanted:
            return item
    raise OperationError(f"'{target}' was not found")


def _apply_one(doc: AiConfig, op: ConfigOperation) -> None:
    match op.op:
        case OpType.SET_COMPANY_FIELD:
            if op.field not in COMPANY_FIELDS:
                raise OperationError(f"unknown company field '{op.field}'")
            setattr(doc.company, op.field, _coerce(op.field, op.value))
        case OpType.SET_COMMUNICATION_FIELD:
            if op.field not in COMMUNICATION_FIELDS:
                raise OperationError(f"unknown communication field '{op.field}'")
            setattr(doc.communication, op.field, _coerce(op.field, op.value))
        case OpType.ADD_PRODUCT:
            if not op.name:
                raise OperationError("product name is required")
            if any(p.name.lower() == op.name.strip().lower() for p in doc.products):
                raise OperationError(f"product '{op.name}' already exists")
            doc.products.append(ProductService(name=op.name, description=op.description or ""))
        case OpType.REMOVE_PRODUCT:
            doc.products.remove(_find(doc.products, "name", op.target))
        case OpType.ADD_RULE:
            if op.rule_kind is None or not op.value:
                raise OperationError("rule needs a kind and text (value)")
            if any(r.text.lower() == op.value.strip().lower() for r in doc.rules):
                raise OperationError("this rule already exists")
            doc.rules.append(
                BusinessRule(kind=op.rule_kind, text=op.value, category_key=op.category_key)
            )
        case OpType.REMOVE_RULE:
            doc.rules.remove(_find(doc.rules, "text", op.target))
        case OpType.ADD_CATEGORY:
            if not op.name:
                raise OperationError("category name is required")
            key = op.category_key or slugify_category(op.name)
            if doc.category(key):
                raise OperationError(f"category '{key}' already exists")
            doc.categories.append(
                EmailCategory(key=key, name=op.name, description=op.description or "")
            )
        case OpType.UPDATE_CATEGORY:
            category = doc.category((op.target or "").strip())
            if category is None:
                raise OperationError(f"category '{op.target}' was not found")
            if op.field not in CATEGORY_FIELDS:
                raise OperationError(f"unknown category field '{op.field}'")
            setattr(category, op.field, _coerce(op.field, op.value))
        case OpType.ADD_BLOCKED_PHRASE:
            if not op.value:
                raise OperationError("phrase is required")
            doc.blocked_phrases.append(op.value)
        case OpType.REMOVE_BLOCKED_PHRASE:
            phrase = _find([_Str(p) for p in doc.blocked_phrases], "v", op.target)
            doc.blocked_phrases.remove(phrase.v)
        case OpType.ADD_INSTRUCTION:
            if not op.value:
                raise OperationError("instruction text is required")
            doc.instructions.append(op.value)
        case OpType.REMOVE_INSTRUCTION:
            item = _find([_Str(p) for p in doc.instructions], "v", op.target)
            doc.instructions.remove(item.v)


class _Str:
    def __init__(self, v: str) -> None:
        self.v = v


def apply_operations(config: AiConfig, ops: list[ConfigOperation]) -> AiConfig:
    """Apply operations in order and re-validate. Raises OperationError on the first failure."""
    doc = config.model_copy(deep=True)
    for index, op in enumerate(ops):
        try:
            _apply_one(doc, op)
        except OperationError as exc:
            raise OperationError(f"change {index + 1}: {exc}") from exc
        except ValidationError as exc:
            msg = exc.errors()[0]["msg"]
            raise OperationError(f"change {index + 1}: invalid value ({msg})") from exc
    try:
        return AiConfig.model_validate(doc.model_dump(mode="json"))
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(p) for p in first["loc"])
        raise OperationError(f"invalid result at {where}: {first['msg']}") from exc


def check_operation(config: AiConfig, op: ConfigOperation) -> str | None:
    """Dry-run a single operation; returns an error message or None if it applies cleanly."""
    try:
        apply_operations(config, [op])
    except OperationError as exc:
        return str(exc).removeprefix("change 1: ")
    return None

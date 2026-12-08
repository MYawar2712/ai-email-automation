"""Automation settings and per-category rules."""

import uuid
from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.guards import must
from app.modules.ai_config.schemas import AiConfig
from app.modules.automation.audit import audit
from app.modules.automation.models import AutomationAction, AutomationRule, AutomationSettings
from app.modules.automation.policy import NEVER_AUTO_SEND, PolicySettings
from app.modules.emails.models import DraftStatus, Email, EmailDraft, EmailThread


class AutomationSettingsIn(BaseModel):
    processing_paused: bool
    auto_send_enabled: bool
    daily_send_cap: int = Field(ge=1, le=200)
    thread_cooldown_hours: int = Field(ge=1, le=168)
    send_delay_seconds: int = Field(ge=60, le=86400)
    min_auto_send_confidence: float = Field(ge=0.5, le=1.0)
    max_injection_score: float = Field(ge=0.05, le=0.95)


class CategoryRuleOut(BaseModel):
    category_key: str
    category_name: str
    enabled: bool
    action: str
    auto_send_allowed: bool


class AutomationOut(BaseModel):
    settings: AutomationSettingsIn
    rules: list[CategoryRuleOut]


class RuleIn(BaseModel):
    category_key: str
    action: str

    @model_validator(mode="after")
    def _check(self) -> "RuleIn":
        if self.action not in AutomationAction.ALL:
            raise ValueError(f"action must be one of {', '.join(AutomationAction.ALL)}")
        if self.action == AutomationAction.AUTO_SEND and self.category_key in NEVER_AUTO_SEND:
            raise ValueError(f"'{self.category_key}' emails can never be sent automatically")
        return self


class AutomationIn(BaseModel):
    settings: AutomationSettingsIn
    rules: list[RuleIn]


async def get_settings_row(session: AsyncSession, org_id: uuid.UUID) -> AutomationSettings:
    await session.execute(
        insert(AutomationSettings)
        .values(id=uuid.uuid4(), organization_id=org_id)
        .on_conflict_do_nothing(index_elements=["organization_id"])
    )
    row = await session.scalar(
        select(AutomationSettings).where(AutomationSettings.organization_id == org_id)
    )
    row = must(row, "row")
    return row


def policy_settings(row: AutomationSettings) -> PolicySettings:
    return PolicySettings(
        auto_send_enabled=row.auto_send_enabled,
        daily_send_cap=row.daily_send_cap,
        thread_cooldown_hours=row.thread_cooldown_hours,
        send_delay_seconds=row.send_delay_seconds,
        min_auto_send_confidence=row.min_auto_send_confidence,
        max_injection_score=row.max_injection_score,
    )


async def rule_actions(session: AsyncSession, org_id: uuid.UUID) -> dict[str, str]:
    rows = await session.scalars(
        select(AutomationRule).where(AutomationRule.organization_id == org_id)
    )
    return {r.category_key: r.action for r in rows}


async def rule_action_for(session: AsyncSession, org_id: uuid.UUID, category_key: str) -> str:
    return (await rule_actions(session, org_id)).get(
        category_key, AutomationAction.REQUIRE_APPROVAL
    )


def _settings_out(row: AutomationSettings) -> AutomationSettingsIn:
    return AutomationSettingsIn.model_validate(row, from_attributes=True)


async def get_automation(
    session: AsyncSession, org_id: uuid.UUID, config: AiConfig
) -> AutomationOut:
    row = await get_settings_row(session, org_id)
    await session.commit()
    actions = await rule_actions(session, org_id)
    return AutomationOut(
        settings=_settings_out(row),
        rules=[
            CategoryRuleOut(
                category_key=c.key,
                category_name=c.name,
                enabled=c.enabled,
                action=actions.get(c.key, AutomationAction.REQUIRE_APPROVAL),
                auto_send_allowed=c.key not in NEVER_AUTO_SEND,
            )
            for c in config.categories
        ],
    )


async def save_automation(
    session: AsyncSession,
    org_id: uuid.UUID,
    user_id: uuid.UUID,
    data: AutomationIn,
    config: AiConfig,
) -> tuple[AutomationOut, bool]:
    """Returns the new state and whether processing was just un-paused."""
    row = await get_settings_row(session, org_id)
    was_paused = row.processing_paused
    before = _settings_out(row).model_dump()
    for key, value in data.settings.model_dump().items():
        setattr(row, key, value)
    known = {c.key for c in config.categories}
    existing = {
        r.category_key: r
        for r in await session.scalars(
            select(AutomationRule).where(AutomationRule.organization_id == org_id)
        )
    }
    changed_rules: dict[str, str] = {}
    for rule in data.rules:
        if rule.category_key not in known:
            continue
        current = existing.get(rule.category_key)
        if current is None:
            session.add(
                AutomationRule(
                    organization_id=org_id, category_key=rule.category_key, action=rule.action
                )
            )
            changed_rules[rule.category_key] = rule.action
        elif current.action != rule.action:
            current.action = rule.action
            changed_rules[rule.category_key] = rule.action
    after = data.settings.model_dump()
    changed_settings = {k: v for k, v in after.items() if before.get(k) != v}
    if changed_settings or changed_rules:
        audit(
            session,
            org_id,
            "automation.updated",
            user_id=user_id,
            entity_type="automation_settings",
            entity_id=row.id,
            details={"settings": changed_settings, "rules": changed_rules},
        )
    await session.commit()
    return await get_automation(session, org_id, config), was_paused and not row.processing_paused


async def auto_sends_last_24h(session: AsyncSession, org_id: uuid.UUID) -> int:
    since = datetime.now(UTC) - timedelta(hours=24)
    count = await session.scalar(
        select(func.count())
        .select_from(EmailDraft)
        .where(
            EmailDraft.organization_id == org_id,
            EmailDraft.scheduled_send_at.is_not(None),
            EmailDraft.created_at >= since,
            EmailDraft.status.in_([DraftStatus.SCHEDULED, DraftStatus.SENDING, DraftStatus.SENT]),
        )
    )
    return int(count or 0)


async def thread_recently_auto_replied(
    session: AsyncSession, thread_id: uuid.UUID, cooldown_hours: int
) -> bool:
    thread = await session.get(EmailThread, thread_id)
    since = datetime.now(UTC) - timedelta(hours=cooldown_hours)
    if thread is not None and thread.last_auto_reply_at and thread.last_auto_reply_at >= since:
        return True
    # An auto-reply already queued in this thread counts too.
    pending = await session.scalar(
        select(func.count())
        .select_from(EmailDraft)
        .join(Email, Email.id == EmailDraft.email_id)
        .where(
            Email.thread_id == thread_id,
            EmailDraft.status.in_([DraftStatus.SCHEDULED, DraftStatus.SENDING]),
        )
    )
    return bool(pending)

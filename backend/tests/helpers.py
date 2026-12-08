"""Shared builders for pipeline/API tests."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.schemas import Classification, GeneratedReply
from app.core.config import Settings
from app.core.crypto import Encryptor
from app.modules.email_accounts.models import EmailAccount, EmailAccountStatus, OAuthCredential
from app.modules.emails.ingestion import store_message
from app.modules.validation.validator import ReplyReview
from app.workflows.email_pipeline import PipelineDeps
from tests.fakes import FakeEmbedder, FakeLLM, FakeMailbox, make_message


def classification(**overrides: Any) -> Classification:
    data: dict[str, Any] = {
        "primary_intent": "asks for the price of the Pro plan",
        "category_key": "pricing_inquiry",
        "priority": "normal",
        "sentiment": "neutral",
        "customer_intent": "buy",
        "requires_reply": True,
        "is_spam": False,
        "is_automated": False,
        "needs_human": False,
        "needs_human_reason": None,
        "language": "English",
        "confidence": 0.95,
    }
    data.update(overrides)
    return Classification.model_validate(data)


def reply(**overrides: Any) -> GeneratedReply:
    data: dict[str, Any] = {
        "subject": "ignored",
        "body": "Hi Alice,\n\nThe Pro plan is $49 per month.\n\nBest regards",
        "language": "English",
        "missing_information": [],
        "claims": ["The Pro plan is $49 per month."],
        "confidence": 0.93,
    }
    data.update(overrides)
    return GeneratedReply.model_validate(data)


def review(**overrides: Any) -> ReplyReview:
    data: dict[str, Any] = {
        "follows_rules": True,
        "rule_violations": [],
        "unsupported_claims": [],
        "answers_the_email": True,
        "tone_matches": True,
        "safe_to_send": True,
        "notes": "",
    }
    data.update(overrides)
    return ReplyReview.model_validate(data)


def happy_llm(llm: FakeLLM) -> FakeLLM:
    llm.set(Classification, classification())
    llm.set(GeneratedReply, reply())
    llm.set(ReplyReview, review())
    llm.injection = 0.01
    return llm


async def connect_account(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    org_id: uuid.UUID,
    address: str = "me@example.com",
) -> uuid.UUID:
    enc = Encryptor(settings)
    async with session_factory() as session:
        account = EmailAccount(
            organization_id=org_id,
            provider="gmail",
            email_address=address,
            status=EmailAccountStatus.CONNECTED,
            history_id="100",
        )
        session.add(account)
        await session.flush()
        # Connected "a while ago", so freshly delivered test mail counts as new.
        account.created_at = datetime.now(UTC) - timedelta(hours=1)
        session.add(
            OAuthCredential(
                email_account_id=account.id,
                encrypted_refresh_token=enc.encrypt("refresh"),
                encrypted_access_token=enc.encrypt("access"),
                access_token_expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        await session.commit()
        return account.id


async def ingest(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    account_id: uuid.UUID,
    **message: Any,
) -> uuid.UUID:
    """Store one inbound message directly (bypassing history sync)."""
    async with session_factory() as session:
        account = await session.get(EmailAccount, account_id)
        assert account is not None
        new_id = await store_message(session, Encryptor(settings), account, make_message(**message))
        await session.commit()
    assert new_id is not None
    return new_id


def deps(
    session_factory: async_sessionmaker[AsyncSession],
    settings: Settings,
    llm: FakeLLM,
    mailbox: FakeMailbox,
    embedder: FakeEmbedder | None = None,
) -> PipelineDeps:
    return PipelineDeps(
        session_factory=session_factory,
        settings=settings,
        llm=llm,
        provider_for=mailbox.provider,
        embedder=embedder,
    )

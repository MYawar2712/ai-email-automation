"""MailPrint end to end: consent, reading sent mail, profile build, replies in the owner's
style, the owner's edits always winning, and learning from what happens to drafts."""

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.schemas import GeneratedReply
from app.core.config import Settings
from app.core.crypto import Encryptor
from app.integrations.email.base import Address, NormalizedMessage
from app.modules.emails.models import DraftStatus, Email, EmailDraft, EmailStatus
from app.modules.mailprint.learning import EditAnalysis
from app.modules.mailprint.models import (
    FeedbackEvent,
    MailPrintSettings,
    Outcome,
    SentMessage,
    Suggestion,
)
from app.workers import mailprint_jobs
from app.workers.runtime import WorkerContext
from app.workflows.email_pipeline import process_email
from tests.fakes import FakeLLM, FakeMailbox, RecordingQueue
from tests.helpers import connect_account, deps, happy_llm, ingest, reply

Factory = async_sessionmaker[AsyncSession]
ME = "me@example.com"
SIGNATURE = "Ali Khan\nAcme Ltd | +44 20 7946 0000"


@pytest.fixture
async def account_id(
    owner: AsyncClient, org_id: uuid.UUID, db_session_factory: Factory, test_settings: Settings
) -> uuid.UUID:
    return await connect_account(db_session_factory, test_settings, org_id)


def _ctx(db_app: Any, settings: Settings, llm: FakeLLM, mailbox: FakeMailbox) -> WorkerContext:
    class Ctx(WorkerContext):
        def provider_for(self, account_id: uuid.UUID) -> Any:
            return mailbox.provider()

    ctx = Ctx(settings, db_app.state.session_factory, db_app.state.redis)
    ctx._clients["llm"] = llm
    return ctx


_n = 0


def sent(
    body: str,
    *,
    to: str = "sam@partner.com",
    name: str = "Sam",
    in_reply_to: str | None = None,
    thread_id: str | None = None,
    days_ago: int = 3,
) -> NormalizedMessage:
    global _n
    _n += 1
    mid = f"s{_n}-{uuid.uuid4().hex[:6]}"
    return NormalizedMessage(
        provider_message_id=mid,
        provider_thread_id=thread_id or f"st-{mid}",
        rfc822_message_id=f"<{mid}@mail.example>",
        in_reply_to=in_reply_to,
        references=in_reply_to,
        sender=Address("Ali", ME),
        reply_to=None,
        to=[Address(name, to)],
        cc=[],
        subject="Re: Catch up",
        body_text=body,
        received_at=datetime.now(UTC) - timedelta(days=days_ago),
        label_ids=["SENT"],
    )


HABITS = [
    "Thursday works for me, I'll bring the numbers.",
    "Yep, I've had a look and it's all fine from my side.",
    "Thanks for sending this over, I'll review it today.",
    "Sounds good. Let's go with option two then.",
    "No worries at all, I'll chase the supplier tomorrow.",
    "Great, I'll update the doc and ping you once it's done.",
]


def deliver_history(mailbox: FakeMailbox) -> None:
    for i, line in enumerate(HABITS):
        mailbox.deliver(sent(f"Hi Sam,\n\n{line}\n\nCheers,\n{SIGNATURE}", days_ago=10 + i))
    # Never learned from: a mass mailing and a calendar reply.
    mailbox.deliver(
        dataclasses.replace(
            sent("Hi all, the office is closed on Friday."),
            to=[Address("", f"p{i}@x.com") for i in range(20)],
        )
    )


async def profile_fields(owner: AsyncClient) -> dict[str, Any]:
    overview = (await owner.get("/api/v1/mailprint")).json()
    return {f["path"]: f for f in overview["profile"]["fields"]}


async def enable_and_build(
    owner: AsyncClient,
    ctx: WorkerContext,
    queue: RecordingQueue,
    account_id: uuid.UUID,
) -> None:
    resp = await owner.post("/api/v1/mailprint/enable", json={"consent": True})
    assert resp.status_code == 202, resp.text
    assert queue.backfills == [account_id]
    summary = await mailprint_jobs.backfill_page(ctx, queue, account_id)
    assert summary["more"] is False
    assert queue.builds == [(account_id, "bootstrap")]
    await mailprint_jobs.build(ctx, account_id, "bootstrap")


async def test_off_by_default_and_needs_consent(
    owner: AsyncClient, account_id: uuid.UUID, queue: RecordingQueue
) -> None:
    overview = (await owner.get("/api/v1/mailprint")).json()
    assert overview["settings"]["enabled"] is False
    assert overview["settings"]["status"] == "off"
    assert (await owner.post("/api/v1/mailprint/enable", json={})).status_code == 422
    assert queue.backfills == []


async def test_learns_from_sent_mail_and_replies_in_that_style(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    db_session_factory: Factory,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    await enable_and_build(owner, ctx, queue, account_id)

    overview = (await owner.get("/api/v1/mailprint")).json()
    assert overview["settings"]["status"] == "ready"
    assert overview["counts"]["learnable"] == 6
    assert overview["counts"]["excluded"] == 1
    fields = {f["path"]: f for f in overview["profile"]["fields"]}
    assert fields["greeting"]["value"]["default"] == "Hi {first_name},"
    assert fields["sign_off"]["value"]["default"] == "Cheers,"
    assert fields["sign_off"]["source"] == "learned"
    # The detected signature is not mistaken for writing style, and isn't stored in bodies.
    async with db_session_factory() as s:
        row = (await s.scalars(select(SentMessage).where(SentMessage.eligible))).first()
        assert row is not None and row.body_encrypted
        assert "7946" not in Encryptor(test_settings).decrypt(row.body_encrypted)

    # A new email gets a reply written with the learned style.
    happy_llm(fake_llm)
    fake_llm.set(GeneratedReply, reply(body="Hi Alice,\n\nIt's $49 a month.\n\nCheers,"))
    email_id = await ingest(db_session_factory, test_settings, account_id)
    await process_email(deps(db_session_factory, test_settings, fake_llm, mailbox), email_id)
    prompt = fake_llm.prompts_for(GeneratedReply)[0]
    assert "Write the way the account owner writes" in prompt
    assert '"Cheers,"' in prompt
    async with db_session_factory() as s:
        draft = (await s.scalars(select(EmailDraft))).one()
    assert draft.decision["mailprint"]["style_issues"] == []
    assert len(fake_llm.prompts_for(GeneratedReply)) == 1  # no retry needed


async def test_style_mismatch_gets_one_retry_with_fixes(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    db_session_factory: Factory,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    await enable_and_build(owner, _ctx(db_app, test_settings, fake_llm, mailbox), queue, account_id)
    happy_llm(fake_llm)
    replies = iter(
        [
            reply(body="Dear Alice,\n\nThe Pro plan is $49 per month.\n\nYours faithfully,"),
            reply(body="Hi Alice,\n\nThe Pro plan is $49 per month.\n\nCheers,"),
        ]
    )
    fake_llm.set(GeneratedReply, lambda _messages: next(replies))
    email_id = await ingest(db_session_factory, test_settings, account_id)
    await process_email(deps(db_session_factory, test_settings, fake_llm, mailbox), email_id)
    prompts = fake_llm.prompts_for(GeneratedReply)
    assert len(prompts) == 2
    assert 'End with "Cheers,"' in prompts[1]
    async with db_session_factory() as s:
        draft = (await s.scalars(select(EmailDraft))).one()
    assert "Cheers," in Encryptor(test_settings).decrypt(draft.body_encrypted)


async def test_owner_edits_win_over_learning_and_ai_settings_still_apply(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    await enable_and_build(owner, ctx, queue, account_id)

    # A sign-off typed in AI settings beats the learned one...
    cfg = (await owner.get("/api/v1/ai-config")).json()["config"]
    cfg["communication"]["sign_off"] = "Best,"
    assert (
        await owner.put("/api/v1/ai-config", json={"base_version": 0, "config": cfg})
    ).is_success
    fields = await profile_fields(owner)
    assert fields["sign_off"]["value"]["default"] == "Best,"
    assert fields["sign_off"]["from_ai_settings"] is True

    # ...and a value set on the MailPrint page is locked and survives a rebuild.
    resp = await owner.put(
        "/api/v1/mailprint/profile/fields/greeting",
        json={"value": {"default": "Hey {first_name},", "variants": []}},
    )
    assert resp.is_success, resp.text
    await mailprint_jobs.build(ctx, account_id, "rebuild")
    fields = await profile_fields(owner)
    assert fields["greeting"]["value"]["default"] == "Hey {first_name},"
    assert fields["greeting"]["locked"] is True
    assert fields["greeting"]["source"] == "user"

    bad = await owner.put("/api/v1/mailprint/profile/fields/formality", json={"value": 9})
    assert bad.status_code == 422

    # Hand control back to MailPrint.
    assert (
        await owner.post("/api/v1/mailprint/profile/fields/greeting/lock", json={"locked": False})
    ).is_success
    fields = await profile_fields(owner)
    assert fields["greeting"]["locked"] is False
    versions = (await owner.get("/api/v1/mailprint/versions")).json()
    assert len(versions) >= 3


async def _draft_for_new_email(
    factory: Factory, settings: Settings, llm: FakeLLM, mailbox: FakeMailbox, account_id: uuid.UUID
) -> tuple[Email, EmailDraft, str]:
    thread = f"th-{uuid.uuid4().hex[:6]}"
    email_id = await ingest(factory, settings, account_id, thread_id=thread)
    await process_email(deps(factory, settings, llm, mailbox), email_id)
    async with factory() as s:
        email = await s.get(Email, email_id)
        draft = (await s.scalars(select(EmailDraft).where(EmailDraft.email_id == email_id))).one()
    assert email is not None
    return email, draft, thread


async def test_learns_from_drafts_edited_in_gmail_and_cleans_up_rewritten_ones(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    db_session_factory: Factory,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    await enable_and_build(owner, ctx, queue, account_id)
    happy_llm(fake_llm)
    fake_llm.set(
        GeneratedReply,
        reply(body="Hi Alice,\n\nThe Pro plan is $49 per month, billed monthly.\n\nCheers,"),
    )
    fake_llm.set(EditAnalysis, EditAnalysis(edits=[]))

    # Three drafts in three conversations, each sent from Gmail after swapping the sign-off.
    for _ in range(3):
        email, draft, thread = await _draft_for_new_email(
            db_session_factory, test_settings, fake_llm, mailbox, account_id
        )
        assert draft.provider_draft_id is not None
        mailbox.drafts.pop(draft.provider_draft_id)  # Gmail removes a draft once it's sent
        msg = sent(
            "Hi Alice,\n\nThe Pro plan is $49 per month, billed monthly.\n\nTalk soon,",
            to="alice@customer.com",
            name="Alice",
            in_reply_to=email.rfc822_message_id,
            thread_id=thread,
            days_ago=0,
        )
        mailbox.deliver(msg)
        await mailprint_jobs.ingest_new_sent(ctx, account_id, [msg.provider_message_id], [])

    async with db_session_factory() as s:
        events = (await s.scalars(select(FeedbackEvent))).all()
        drafts = (await s.scalars(select(EmailDraft))).all()
    assert [e.outcome for e in events] == [Outcome.SENT_EDITED] * 3
    assert all(d.status == DraftStatus.SENT for d in drafts)

    totals = await mailprint_jobs.process_feedback(ctx)
    assert totals["events"] == 3
    suggestions = (await owner.get("/api/v1/mailprint/suggestions")).json()
    [sign_off] = [x for x in suggestions if x["path"] == "sign_off"]
    assert sign_off["value"]["default"] == "Talk soon,"
    assert sign_off["status"] == "auto_applied"  # low-risk, within the weekly cap
    # All three edits were in replies to customers, so only that context changes.
    context = sign_off["context_key"]
    assert context != "base"

    async def context_sign_off() -> Any:
        overview = (await owner.get("/api/v1/mailprint")).json()
        [row] = [c for c in overview["contexts"] if c["key"] == context]
        field = {f["path"]: f for f in row["fields"]}.get("sign_off")
        return field["value"] if field else {"default": None}

    assert (await context_sign_off())["default"] == "Talk soon,"
    assert (await profile_fields(owner))["sign_off"]["value"]["default"] == "Cheers,"

    # The owner can undo it.
    undone = await owner.post(f"/api/v1/mailprint/suggestions/{sign_off['id']}/revert")
    assert undone.is_success, undone.text
    assert (await context_sign_off())["default"] is None  # back to the base "Cheers,"

    # Replying yourself with something different: our stale draft is removed from Gmail.
    email, draft, thread = await _draft_for_new_email(
        db_session_factory, test_settings, fake_llm, mailbox, account_id
    )
    own = sent(
        "Alice, let's jump on a call instead. What time suits?",
        to="alice@customer.com",
        in_reply_to=email.rfc822_message_id,
        thread_id=thread,
        days_ago=0,
    )
    mailbox.deliver(own)
    await mailprint_jobs.ingest_new_sent(ctx, account_id, [own.provider_message_id], [])
    async with db_session_factory() as s:
        stale = await s.get(EmailDraft, draft.id)
        parent = await s.get(Email, email.id)
        rewritten = await s.scalar(
            select(func.count()).where(FeedbackEvent.outcome == Outcome.REWRITTEN)
        )
    assert stale is not None and stale.status == DraftStatus.CANCELLED
    assert draft.provider_draft_id not in mailbox.drafts
    assert parent is not None and parent.status == EmailStatus.SENT
    assert rewritten == 1


async def test_deleting_sent_mail_and_switching_off_forget_everything(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    db_session_factory: Factory,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    await enable_and_build(owner, ctx, queue, account_id)
    async with db_session_factory() as s:
        first = (await s.scalars(select(SentMessage.provider_message_id))).first()
    assert first is not None
    await mailprint_jobs.ingest_new_sent(ctx, account_id, [], [first])
    async with db_session_factory() as s:
        gone = select(func.count()).where(SentMessage.provider_message_id == first)
        assert await s.scalar(gone) == 0

    assert (await owner.post("/api/v1/mailprint/disable")).is_success
    async with db_session_factory() as s:
        assert await s.scalar(select(func.count()).select_from(SentMessage)) == 0
        assert await s.scalar(select(func.count()).select_from(Suggestion)) == 0
        settings = (await s.scalars(select(MailPrintSettings))).one()
    assert settings.enabled is False and settings.consent_at is None

    # While off, sync no longer reads sent mail and replies use AI settings only.
    happy_llm(fake_llm)
    email_id = await ingest(db_session_factory, test_settings, account_id)
    await process_email(deps(db_session_factory, test_settings, fake_llm, mailbox), email_id)
    assert "Write the way the account owner writes" not in fake_llm.prompts_for(GeneratedReply)[0]


async def test_cold_start_quiz_and_pasted_samples(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    await enable_and_build(owner, ctx, queue, account_id)  # empty Sent folder
    overview = (await owner.get("/api/v1/mailprint")).json()
    assert overview["settings"]["status"] == "needs_calibration"

    from app.modules.mailprint.calibration import QuizSamples

    fake_llm.set(QuizSamples, QuizSamples(pairs=[]))  # falls back to built-in examples
    quiz = (await owner.get("/api/v1/mailprint/calibration")).json()
    dimensions = {q["dimension"] for q in quiz}
    assert dimensions == {"formality", "length", "greeting", "sign_off", "energy"}
    resp = await owner.post(
        "/api/v1/mailprint/calibration",
        json={"answers": {"formality": "a", "greeting": "a", "sign_off": "b"}},
    )
    assert resp.json()["changed"] >= 3
    overview = (await owner.get("/api/v1/mailprint")).json()
    assert overview["settings"]["status"] == "ready"
    fields = {f["path"]: f for f in overview["profile"]["fields"]}
    assert fields["sign_off"]["value"]["default"] == "Kind regards,"
    assert fields["sign_off"]["source"] == "calibration"

    resp = await owner.post(
        "/api/v1/mailprint/samples",
        json={"samples": ["Hi Jo,\n\nThat's sorted now, thanks for flagging it.\n\nCheers"]},
    )
    assert resp.json() == {"added": 1}
    assert (account_id, "samples") in queue.builds


async def test_sync_reads_new_sent_mail_only_while_mailprint_is_on(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    from app.workers import jobs

    ctx = _ctx(db_app, test_settings, fake_llm, mailbox)
    first = sent("Hi Sam,\n\nAll good here.\n\nCheers,", days_ago=0)
    mailbox.deliver(first)
    await jobs.sync_account(ctx, queue, account_id)
    assert queue.sent_ingests == []  # off: sent mail is never read

    await enable_and_build(owner, ctx, queue, account_id)
    second = sent("Hi Sam,\n\nDone, see attached.\n\nCheers,", days_ago=0)
    mailbox.deliver(second)
    await jobs.sync_account(ctx, queue, account_id)
    assert queue.sent_ingests == [(account_id, [second.provider_message_id], [])]


async def test_nested_fields_like_phrases_to_avoid_are_saved(
    owner: AsyncClient,
    account_id: uuid.UUID,
    db_app: Any,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
    queue: RecordingQueue,
) -> None:
    deliver_history(mailbox)
    await enable_and_build(owner, _ctx(db_app, test_settings, fake_llm, mailbox), queue, account_id)
    for phrases in (["per my last email"], ["per my last email", "circle back"]):
        resp = await owner.put(
            "/api/v1/mailprint/profile/fields/vocabulary.avoid", json={"value": phrases}
        )
        assert resp.is_success, resp.text
        assert (await profile_fields(owner))["vocabulary.avoid"]["value"] == phrases

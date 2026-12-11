"""The email processing workflow, as a LangGraph state graph.

    load -> screen -> classify -> route --(no reply)----------------------------------> finish
                                       \\-> personalize -> retrieve -> generate -> validate
                                                                         -> decide -> finish

personalize (MailPrint, when switched on): contact, context and the owner's writing profile;
generate then checks the draft against that profile and retries once with concrete fixes.

Every node persists its result, and re-running the graph for the same email reuses what is
already stored (classification, draft), so Celery retries are safe. Decrypted email text only
lives in memory for the duration of a run; it is never written to a checkpoint.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

import httpx
import structlog
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.classifier import classify_email
from app.ai.providers import LLMError, LLMProvider
from app.ai.response_generation import generate_reply
from app.ai.schemas import Classification, EmailForAI, GeneratedReply, ThreadMessage
from app.core.config import Settings
from app.core.crypto import Encryptor
from app.core.guards import must
from app.integrations.email.gmail.client import GmailApiError
from app.modules.ai_config.repository import AiConfigRepository
from app.modules.ai_config.schemas import AiConfig
from app.modules.automation import service as automation
from app.modules.automation.audit import audit
from app.modules.automation.models import AutomationAction
from app.modules.automation.policy import (
    FinalDecision,
    PolicySettings,
    RouteDecision,
    SendContext,
    final_action,
    route,
)
from app.modules.email_accounts.models import EmailAccount
from app.modules.emails.models import (
    DraftStatus,
    Email,
    EmailClassification,
    EmailDraft,
    EmailStatus,
    WorkflowExecution,
)
from app.modules.emails.outbound import (
    LABEL_DRAFTED,
    LABEL_ESCALATED,
    LABEL_IGNORED,
    LABEL_NEEDS_APPROVAL,
    NewDraft,
    ProviderFor,
    active_draft,
    create_draft,
    label_safely,
    reply_recipients,
)
from app.modules.knowledge_base import service as knowledge
from app.modules.knowledge_base.embeddings import EmbeddingError, EmbeddingProvider
from app.modules.mailprint.runtime import StylePlan, prepare_style, review_draft
from app.modules.mailprint.style_check import StyleIssue
from app.modules.validation.validator import Issue, ValidationResult, validate_reply

log = structlog.get_logger(__name__)

THREAD_HISTORY_MESSAGES = 5

# Failures worth retrying later; anything else is a bug or bad data and fails immediately.
TRANSIENT_ERRORS: tuple[type[Exception], ...] = (
    LLMError,
    GmailApiError,
    EmbeddingError,
    httpx.TransportError,
    ConnectionError,
    TimeoutError,
)


@dataclass
class PipelineDeps:
    session_factory: async_sessionmaker[AsyncSession]
    settings: Settings
    llm: LLMProvider
    provider_for: ProviderFor
    embedder: EmbeddingProvider | None = None
    now: Callable[[], datetime] = field(default=lambda: datetime.now(UTC))

    @property
    def enc(self) -> Encryptor:
        return Encryptor(self.settings)


@dataclass
class Loaded:
    org_id: uuid.UUID
    account_id: uuid.UUID
    thread_id: uuid.UUID
    own_address: str
    provider_message_id: str
    config: AiConfig
    policy: PolicySettings
    email: EmailForAI
    recipients: list[str]


class State(TypedDict, total=False):
    email_id: uuid.UUID
    stop: str  # set when the run should end early (reason)
    loaded: Loaded
    injection_score: float | None
    classification: Classification
    rule_action: str
    route: RouteDecision
    knowledge: list[str]
    knowledge_sources: list[str]
    style_plan: StylePlan | None
    style_issues: list[StyleIssue]
    reply: GeneratedReply
    validation: ValidationResult
    decision: FinalDecision
    outcome: str
    scheduled_draft_id: uuid.UUID | None
    scheduled_send_at: datetime | None
    steps: list[dict[str, Any]]


def _step(state: State, name: str, **detail: Any) -> list[dict[str, Any]]:
    return [*state.get("steps", []), {"step": name, "at": datetime.now(UTC).isoformat(), **detail}]


async def _thread_history(
    session: AsyncSession, enc: Encryptor, email: Email
) -> list[ThreadMessage]:
    earlier = (
        await session.scalars(
            select(Email)
            .where(Email.thread_id == email.thread_id, Email.received_at < email.received_at)
            .order_by(Email.received_at.desc())
            .limit(THREAD_HISTORY_MESSAGES)
        )
    ).all()
    sent = (
        await session.scalars(
            select(EmailDraft)
            .join(Email, Email.id == EmailDraft.email_id)
            .where(Email.thread_id == email.thread_id, EmailDraft.status == DraftStatus.SENT)
            .order_by(EmailDraft.sent_at.desc())
            .limit(THREAD_HISTORY_MESSAGES)
        )
    ).all()
    items: list[tuple[datetime, ThreadMessage]] = []
    for e in earlier:
        if e.body_encrypted:
            items.append(
                (e.received_at, ThreadMessage(e.sender_email, enc.decrypt(e.body_encrypted), False))
            )
    for d in sent:
        items.append(
            (d.sent_at or d.created_at, ThreadMessage("us", enc.decrypt(d.body_encrypted), True))
        )
    items.sort(key=lambda pair: pair[0])
    return [m for _, m in items[-THREAD_HISTORY_MESSAGES:]]


def _mailprint_decision(state: State) -> dict[str, Any]:
    plan = state.get("style_plan")
    if plan is None:
        return {}
    return {"mailprint": plan.as_decision(state.get("style_issues", []))}


def build_graph(deps: PipelineDeps) -> Any:
    enc = deps.enc

    async def load(state: State) -> State:
        async with deps.session_factory() as session:
            email = await session.get(Email, state["email_id"], with_for_update=True)
            if email is None:
                return {"stop": "email not found"}
            if email.status not in (EmailStatus.RECEIVED, EmailStatus.PROCESSING):
                return {"stop": f"already {email.status}"}
            settings_row = await automation.get_settings_row(session, email.organization_id)
            if settings_row.processing_paused:
                await session.commit()
                return {"stop": "processing paused"}
            account = await session.get(EmailAccount, email.email_account_id)
            account = must(account, "account")
            email.status = EmailStatus.PROCESSING
            execution = (
                await session.scalars(
                    select(WorkflowExecution).where(WorkflowExecution.email_id == email.id)
                )
            ).one_or_none()
            if execution is None:
                execution = WorkflowExecution(
                    organization_id=email.organization_id, email_id=email.id, status="running"
                )
                session.add(execution)
            execution.status = "running"
            execution.attempts = (execution.attempts or 0) + 1
            execution.started_at = deps.now()
            execution.current_step = "load"
            execution.last_error = None
            config, _ = await AiConfigRepository(session, email.organization_id).load()
            body = enc.decrypt(email.body_encrypted) if email.body_encrypted else ""
            history = await _thread_history(session, enc, email)
            loaded = Loaded(
                org_id=email.organization_id,
                account_id=email.email_account_id,
                thread_id=email.thread_id,
                own_address=account.email_address,
                provider_message_id=email.provider_message_id,
                config=config,
                policy=automation.policy_settings(settings_row),
                email=EmailForAI(
                    sender_name=email.sender_name,
                    sender_email=email.sender_email,
                    subject=email.subject,
                    body=body,
                    thread=history,
                ),
                recipients=[a.email for a in reply_recipients(email)],
            )
            await session.commit()
        return {"loaded": loaded, "steps": _step(state, "load")}

    async def screen(state: State) -> State:
        e = state["loaded"].email
        try:
            score = await deps.llm.injection_score(f"{e.subject}\n\n{e.body}")
        except Exception as exc:  # the guard is a signal, not a hard dependency
            log.info("pipeline.injection_check_failed", error=type(exc).__name__)
            score = None
        return {"injection_score": score, "steps": _step(state, "screen", injection_score=score)}

    async def classify(state: State) -> State:
        loaded = state["loaded"]
        async with deps.session_factory() as session:
            stored = (
                await session.scalars(
                    select(EmailClassification).where(
                        EmailClassification.email_id == state["email_id"]
                    )
                )
            ).one_or_none()
            if stored is not None:
                result = Classification.model_validate(stored.raw)
            else:
                result = await classify_email(deps.llm, loaded.config, loaded.email)
                session.add(
                    EmailClassification(
                        organization_id=loaded.org_id,
                        email_id=state["email_id"],
                        category_key=result.category_key,
                        primary_intent=result.primary_intent[:500],
                        priority=result.priority.value,
                        sentiment=result.sentiment.value,
                        confidence=result.confidence,
                        requires_reply=result.requires_reply,
                        is_spam=result.is_spam,
                        is_automated=result.is_automated,
                        needs_human=result.needs_human,
                        needs_human_reason=(result.needs_human_reason or "")[:1000] or None,
                        language=result.language[:50],
                        injection_score=state.get("injection_score"),
                        model=deps.settings.llm_model_fast,
                        raw=result.model_dump(mode="json"),
                    )
                )
            email = await session.get(Email, state["email_id"])
            email = must(email, "email")
            email.category_key = result.category_key
            rule_action = await automation.rule_action_for(
                session, loaded.org_id, result.category_key
            )
            await session.commit()
        decision = route(result, rule_action, state.get("injection_score"), loaded.policy)
        return {
            "classification": result,
            "rule_action": rule_action,
            "route": decision,
            "steps": _step(
                state,
                "classify",
                category=result.category_key,
                confidence=result.confidence,
                generate=decision.generate,
            ),
        }

    async def personalize(state: State) -> State:
        loaded = state["loaded"]
        async with deps.session_factory() as session:
            account = must(await session.get(EmailAccount, loaded.account_id), "account")
            plan = await prepare_style(
                session,
                enc,
                deps.embedder,
                account,
                loaded.config,
                sender_email=loaded.email.sender_email,
                sender_name=loaded.email.sender_name,
                subject=loaded.email.subject,
                body=loaded.email.body,
                category_key=state["classification"].category_key,
            )
            await session.commit()
        detail = (
            {"context": plan.context.key, "examples": len(plan.examples)} if plan else {"off": True}
        )
        return {"style_plan": plan, "steps": _step(state, "personalize", **detail)}

    async def retrieve(state: State) -> State:
        loaded = state["loaded"]
        if deps.embedder is None:
            return {"knowledge": [], "knowledge_sources": [], "steps": _step(state, "retrieve")}
        query = f"{loaded.email.subject}\n{loaded.email.body[:3000]}"
        try:
            async with deps.session_factory() as session:
                chunks = await knowledge.search(session, deps.embedder, loaded.org_id, query)
        except EmbeddingError as exc:
            log.warning("pipeline.retrieval_failed", error=str(exc))
            chunks = []
        return {
            "knowledge": [c.content for c in chunks],
            "knowledge_sources": sorted({c.filename for c in chunks}),
            "steps": _step(state, "retrieve", chunks=len(chunks)),
        }

    async def generate(state: State) -> State:
        loaded = state["loaded"]
        async with deps.session_factory() as session:
            existing = await active_draft(session, state["email_id"])
        if existing is not None:  # a previous attempt already got this far
            return {"stop": "draft already exists", "steps": _step(state, "generate", reused=True)}
        plan = state.get("style_plan")
        reply = await generate_reply(
            deps.llm,
            loaded.config,
            loaded.email,
            state["classification"],
            state["knowledge"],
            personal=plan.guidance() if plan else None,
        )
        issues: list[StyleIssue] = []
        if plan is not None:
            issues = review_draft(
                plan,
                reply.body,
                loaded.config,
                email_body=loaded.email.body,
                knowledge=state["knowledge"],
            )
            if issues:  # one more attempt with concrete fixes
                retry = await generate_reply(
                    deps.llm,
                    loaded.config,
                    loaded.email,
                    state["classification"],
                    state["knowledge"],
                    personal=plan.guidance([i.fix for i in issues]),
                )
                retry_issues = review_draft(
                    plan,
                    retry.body,
                    loaded.config,
                    email_body=loaded.email.body,
                    knowledge=state["knowledge"],
                )
                if len(retry_issues) <= len(issues):
                    reply, issues = retry, retry_issues
        return {
            "reply": reply,
            "style_issues": issues,
            "steps": _step(
                state, "generate", confidence=reply.confidence, style_issues=len(issues)
            ),
        }

    async def validate(state: State) -> State:
        loaded = state["loaded"]
        result = await validate_reply(
            deps.llm,
            config=loaded.config,
            email=loaded.email,
            reply=state["reply"],
            category_key=state["classification"].category_key,
            recipients=loaded.recipients,
            own_address=loaded.own_address,
            knowledge=state["knowledge"],
        )
        for issue in state.get("style_issues", []):
            # Style mismatches are informational; copying facts from old emails is blocking.
            result.issues.append(Issue(f"style_{issue.code}", issue.message, issue.blocking))
        return {"validation": result, "steps": _step(state, "validate", passed=result.passed)}

    async def decide(state: State) -> State:
        loaded = state["loaded"]
        async with deps.session_factory() as session:
            context = SendContext(
                auto_sends_last_24h=await automation.auto_sends_last_24h(session, loaded.org_id),
                thread_recent_auto_reply=await automation.thread_recently_auto_replied(
                    session, loaded.thread_id, loaded.policy.thread_cooldown_hours
                ),
            )
        validation = state["validation"]
        decision = final_action(
            classification=state["classification"],
            reply=state["reply"],
            validation_passed=validation.passed,
            validation_issues=validation.messages,
            route_decision=state["route"],
            rule_action=state["rule_action"],
            injection_score=state.get("injection_score"),
            settings=loaded.policy,
            send_context=context,
        )
        return {"decision": decision, "steps": _step(state, "decide", action=decision.action)}

    async def finish(state: State) -> State:
        loaded = state["loaded"]
        provider = deps.provider_for(loaded.account_id)
        scheduled_id: uuid.UUID | None = None
        send_at: datetime | None = None
        try:
            async with deps.session_factory() as session:
                email = await session.get(Email, state["email_id"], with_for_update=True)
                email = must(email, "email")
                route_decision = state["route"]
                label: str | None
                if not route_decision.generate:
                    email.status = EmailStatus.IGNORED
                    email.status_reason = "; ".join(route_decision.reasons)[:500]
                    outcome = "ignored"
                    label = LABEL_IGNORED
                else:
                    decision = state["decision"]
                    reply = state["reply"]
                    status = {
                        AutomationAction.AUTO_SEND: DraftStatus.SCHEDULED,
                        AutomationAction.DRAFT: DraftStatus.DRAFTED,
                    }.get(decision.action, DraftStatus.PENDING_APPROVAL)
                    if status == DraftStatus.SCHEDULED:
                        send_at = deps.now() + timedelta(seconds=loaded.policy.send_delay_seconds)
                    draft = await create_draft(
                        session,
                        provider,
                        enc,
                        email,
                        NewDraft(
                            subject=reply.subject,
                            body=reply.body,
                            status=status,
                            decision={
                                **decision.as_dict(),
                                "rule_action": state["rule_action"],
                                "injection_score": state.get("injection_score"),
                                "reply_confidence": reply.confidence,
                                "knowledge_sources": state.get("knowledge_sources", []),
                                **_mailprint_decision(state),
                            },
                            validation=state["validation"].as_dict(),
                            missing_information=reply.missing_information,
                            scheduled_send_at=send_at,
                        ),
                    )
                    if status == DraftStatus.SCHEDULED:
                        scheduled_id = draft.id
                        email.status = EmailStatus.SCHEDULED
                        label = None  # labelled once actually sent
                        outcome = "scheduled"
                    elif status == DraftStatus.DRAFTED:
                        email.status = EmailStatus.DRAFTED
                        label = LABEL_DRAFTED
                        outcome = "drafted"
                    else:
                        email.status = (
                            EmailStatus.ESCALATED
                            if decision.escalated
                            else EmailStatus.AWAITING_APPROVAL
                        )
                        label = LABEL_ESCALATED if decision.escalated else LABEL_NEEDS_APPROVAL
                        outcome = email.status
                    email.status_reason = "; ".join(decision.reasons)[:500]
                    audit(
                        session,
                        email.organization_id,
                        f"reply.{outcome}",
                        entity_type="email_draft",
                        entity_id=draft.id,
                        details={"email_id": str(email.id), "action": decision.action},
                    )
                steps = _step(state, "finish", outcome=outcome)
                await _finish_execution(session, state["email_id"], "succeeded", steps, None)
                await session.commit()
            if label is not None:
                await label_safely(provider, loaded.provider_message_id, label)
        finally:
            await provider.aclose()
        return {
            "outcome": outcome,
            "scheduled_draft_id": scheduled_id,
            "scheduled_send_at": send_at,
            "steps": steps,
        }

    def after_load(state: State) -> str:
        return END if state.get("stop") else "screen"

    def after_classify(state: State) -> str:
        return "personalize" if state["route"].generate else "finish"

    def after_generate(state: State) -> str:
        return END if state.get("stop") else "validate"

    graph = StateGraph(State)
    for name, fn in (
        ("load", load),
        ("screen", screen),
        ("classify", classify),
        ("personalize", personalize),
        ("retrieve", retrieve),
        ("generate", generate),
        ("validate", validate),
        ("decide", decide),
        ("finish", finish),
    ):
        graph.add_node(name, fn)
    graph.add_edge(START, "load")
    graph.add_conditional_edges("load", after_load, ["screen", END])
    graph.add_edge("screen", "classify")
    graph.add_conditional_edges("classify", after_classify, ["personalize", "finish"])
    graph.add_edge("personalize", "retrieve")
    graph.add_edge("retrieve", "generate")
    graph.add_conditional_edges("generate", after_generate, ["validate", END])
    graph.add_edge("validate", "decide")
    graph.add_edge("decide", "finish")
    graph.add_edge("finish", END)
    return graph.compile()


async def _finish_execution(
    session: AsyncSession,
    email_id: uuid.UUID,
    status: str,
    steps: list[dict[str, Any]],
    error: str | None,
) -> None:
    execution = (
        await session.scalars(
            select(WorkflowExecution).where(WorkflowExecution.email_id == email_id)
        )
    ).one_or_none()
    if execution is None:
        return
    execution.status = status
    execution.steps = steps
    execution.current_step = steps[-1]["step"] if steps else None
    execution.last_error = error
    execution.finished_at = datetime.now(UTC)


@dataclass(frozen=True)
class PipelineResult:
    outcome: str
    scheduled_draft_id: uuid.UUID | None = None
    scheduled_send_at: datetime | None = None


async def process_email(
    deps: PipelineDeps, email_id: uuid.UUID, *, final_attempt: bool = True
) -> PipelineResult:
    """Run the workflow for one email. The exception of a failed run is re-raised.

    A transient error (provider down, network) leaves the email in PROCESSING for a retry unless
    this is the last attempt; any other error is final right away, so the email is marked
    FAILED and can be retried from the UI instead of being re-queued forever."""
    graph = build_graph(deps)
    try:
        state: State = await graph.ainvoke({"email_id": email_id, "steps": []})
    except Exception as exc:
        log.exception("pipeline.failed", email_id=str(email_id))
        final = final_attempt or not isinstance(exc, TRANSIENT_ERRORS)
        await _record_failure(deps.session_factory, email_id, exc, final)
        raise
    if state.get("stop"):
        return PipelineResult(outcome=f"stopped: {state['stop']}")
    return PipelineResult(
        outcome=state.get("outcome", "unknown"),
        scheduled_draft_id=state.get("scheduled_draft_id"),
        scheduled_send_at=state.get("scheduled_send_at"),
    )


async def _record_failure(
    session_factory: async_sessionmaker[AsyncSession],
    email_id: uuid.UUID,
    exc: Exception,
    final_attempt: bool,
) -> None:
    message = f"{type(exc).__name__}: {str(exc)[:300]}"
    async with session_factory() as session:
        email = await session.get(Email, email_id)
        if email is None:
            return
        if final_attempt and email.status == EmailStatus.PROCESSING:
            email.status = EmailStatus.FAILED
            email.status_reason = "Processing failed; you can retry it from the inbox."
        execution = (
            await session.scalars(
                select(WorkflowExecution).where(WorkflowExecution.email_id == email_id)
            )
        ).one_or_none()
        if execution is not None:
            execution.status = "failed" if final_attempt else "retrying"
            execution.last_error = message[:1000]
            execution.finished_at = datetime.now(UTC)
        await session.commit()


ProcessFn = Callable[[PipelineDeps, uuid.UUID], Awaitable[PipelineResult]]

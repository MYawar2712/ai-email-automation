"""Build or rebuild a mailbox's writing profiles from its sent mail.

bootstrap/rescan: statistics -> (enough history) LLM map-reduce -> verify -> write the base
profile, language profiles (>= 20 emails) and context profiles (>= 15 emails, only fields that
really differ). Fields the owner set or locked are never overwritten; differing evidence on
them becomes a suggestion. On a periodic rebuild, risky changes (tone, formality, structure)
become suggestions instead of being applied.
"""

import random
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.ai.providers import LLMError, LLMProvider
from app.core.crypto import Encryptor
from app.modules.email_accounts.models import EmailAccount
from app.modules.knowledge_base.embeddings import EmbeddingProvider
from app.modules.mailprint import stylometrics as sm
from app.modules.mailprint.ingest import add_example
from app.modules.mailprint.models import (
    ANY_LANGUAGE,
    BASE_CONTEXT,
    MailPrintSettings,
    MailPrintStatus,
    SentMessage,
    SentSource,
    StyleExample,
    SuggestionKind,
)
from app.modules.mailprint.profile import (
    FIELD_LABELS,
    LOW_RISK_PATHS,
    Source,
    get_path,
    meta_entry,
    set_path,
)
from app.modules.mailprint.store import get_profile_row, save_profile
from app.modules.mailprint.suggestions import suggest
from app.modules.mailprint.synthesis import (
    BATCH,
    LLM_PATHS,
    STATS_PATHS,
    StyleObservations,
    observe,
    profile_from_stats,
    synthesize,
    verify,
)

log = structlog.get_logger(__name__)

MAX_MESSAGES = 3000
SAMPLE_SIZE = 40
MIN_FOR_LLM = 10
MIN_FOR_STATS = 3
MIN_FOR_LANGUAGE = 20
MIN_FOR_CONTEXT = 15
MAX_EXAMPLE_BACKFILL = 200


@dataclass
class Corpus:
    rows: list[SentMessage]
    texts: dict[str, str]  # sent message id -> decrypted text


async def load_corpus(session: AsyncSession, enc: Encryptor, account_id: Any) -> Corpus:
    rows = list(
        (
            await session.scalars(
                select(SentMessage)
                .where(
                    SentMessage.email_account_id == account_id,
                    SentMessage.eligible.is_(True),
                    SentMessage.source.in_(SentSource.LEARNABLE),
                    SentMessage.body_encrypted.is_not(None),
                )
                .order_by(SentMessage.sent_at.desc())
                .limit(MAX_MESSAGES)
            )
        ).all()
    )
    texts = {str(r.id): enc.decrypt(r.body_encrypted) for r in rows if r.body_encrypted}
    return Corpus(rows, texts)


def _stats(rows: list[SentMessage]) -> dict[str, Any]:
    return sm.aggregate([sm.Sample(r.features, r.sent_at) for r in rows])


def _sample(rows: list[SentMessage], size: int) -> list[SentMessage]:
    """Diverse, recency-biased sample: newest third plus an even spread over the rest."""
    if len(rows) <= size:
        return rows
    newest = rows[: size // 3]
    rest = rows[size // 3 :]
    step = len(rest) / (size - len(newest))
    spread = [rest[int(i * step)] for i in range(size - len(newest))]
    return newest + spread


async def _llm_profile(
    llm: LLMProvider, texts: list[str], stats: dict[str, Any]
) -> tuple[dict[str, Any] | None, list[StyleObservations]]:
    observations: list[StyleObservations] = []
    try:
        for start in range(0, len(texts), BATCH):
            observations.append(await observe(llm, texts[start : start + BATCH]))
        synth = await synthesize(llm, observations, stats)
    except LLMError as exc:
        log.warning("mailprint.synthesis_failed", error=str(exc))
        return None, observations
    profile, dropped = verify(synth, stats, texts)
    if dropped:
        log.info("mailprint.claims_dropped", count=len(dropped))
    return profile, observations


def _confidence(n: int, path: str) -> float:
    scale = 50 if path in STATS_PATHS else 30
    return round(min(1.0, n / scale), 3)


async def _write_learned(
    session: AsyncSession,
    account: EmailAccount,
    settings: MailPrintSettings,
    *,
    context_key: str,
    language: str,
    learned: dict[str, Any],
    paths: list[str],
    n: int,
    reason: str,
    stats: dict[str, Any],
    prune_unlisted: bool = False,
) -> int:
    """Apply learned values to one profile row, respecting locks; returns fields changed."""
    row = await get_profile_row(session, account, context_key, language)
    assert row is not None  # noqa: S101
    profile = dict(row.profile)
    meta = dict(row.field_meta)
    periodic = reason == "rebuild"
    for path in paths:
        value = get_path(learned, path)
        current = meta.get(path)
        if current is not None and get_path(profile, path) == value:
            continue
        label = FIELD_LABELS.get(path, path)
        if current and (current.get("locked") or current.get("source") == Source.USER):
            await suggest(
                session,
                account,
                settings,
                kind=SuggestionKind.STYLE,
                path=path,
                value=value,
                previous=get_path(profile, path),
                title=f"Your emails suggest a different {label.lower()}",
                rationale=(
                    f"Based on {n} recent emails. You set this yourself, so it wasn't changed."
                ),
                evidence={"emails": n},
                context_key=context_key,
                language=language,
                allow_auto=False,
            )
            continue
        if periodic and current is not None and path not in LOW_RISK_PATHS:
            await suggest(
                session,
                account,
                settings,
                kind=SuggestionKind.STYLE,
                path=path,
                value=value,
                previous=get_path(profile, path),
                title=f"Update your {label.lower()}?",
                rationale=f"Your recent {n} emails point to a change.",
                evidence={"emails": n},
                context_key=context_key,
                language=language,
                allow_auto=False,
            )
            continue
        set_path(profile, path, value)
        meta[path] = meta_entry(Source.LEARNED, confidence=_confidence(n, path), evidence=n)
    if prune_unlisted:
        for path in list(meta):
            if path not in paths and meta[path].get("source") == Source.LEARNED:
                meta.pop(path)
    changes = await save_profile(
        session,
        row,
        profile,
        meta,
        source="rebuild" if periodic else "bootstrap",
        summary=f"Learned from {n} emails",
        stats=stats,
        sample_size=n,
    )
    return len(changes)


def _context_delta(
    base: dict[str, Any], ctx: dict[str, Any], ctx_stats: dict[str, Any], base_stats: dict[str, Any]
) -> list[str]:
    """Fields where a context clearly differs from the base style."""
    paths: list[str] = []
    for path, table in (("greeting", "greetings"), ("sign_off", "sign_offs")):
        top = ctx_stats.get(table, [])
        if top and top[0][0] and top[0][1] >= 0.4 and get_path(ctx, path) != get_path(base, path):
            paths.append(path)
    if ctx.get("formality") and base.get("formality") and ctx["formality"] != base["formality"]:
        paths.append("formality")
    median = ctx_stats.get("words", {}).get("median", 0)
    bw = base_stats.get("words", {})
    if median and bw and not (bw.get("p25", 0) <= median <= bw.get("p75", 0)):
        paths.append("length")
    if get_path(ctx, "sentences.contractions") != get_path(base, "sentences.contractions"):
        paths.append("sentences")
    return paths


async def backfill_examples(
    session: AsyncSession, enc: Encryptor, embedder: EmbeddingProvider, account_id: Any
) -> int:
    """Embed eligible messages that have no example yet (e.g. embedding was down at ingest)."""
    rows = (
        await session.scalars(
            select(SentMessage)
            .outerjoin(StyleExample, StyleExample.sent_message_id == SentMessage.id)
            .where(
                SentMessage.email_account_id == account_id,
                SentMessage.eligible.is_(True),
                SentMessage.body_encrypted.is_not(None),
                StyleExample.id.is_(None),
            )
            .order_by(SentMessage.sent_at.desc())
            .limit(MAX_EXAMPLE_BACKFILL)
        )
    ).all()
    added = 0
    for row in rows:
        if row.body_encrypted and await add_example(
            session,
            enc,
            embedder,
            row,
            enc.decrypt(row.body_encrypted),
            "",
            contact_id=row.contact_id,
        ):
            added += 1
    return added


async def build_profile(
    session: AsyncSession,
    enc: Encryptor,
    llm: LLMProvider | None,
    embedder: EmbeddingProvider | None,
    account: EmailAccount,
    settings: MailPrintSettings,
    *,
    reason: str = "bootstrap",
) -> dict[str, Any]:
    settings.status = MailPrintStatus.BUILDING
    await session.commit()
    if embedder is not None:
        await backfill_examples(session, enc, embedder, account.id)
    corpus = await load_corpus(session, enc, account.id)
    n = len(corpus.rows)
    if n < MIN_FOR_STATS:
        settings.status = MailPrintStatus.NEEDS_CALIBRATION
        settings.status_detail = (
            f"Only {n} usable sent emails so far. Take the 1-minute quiz or paste a few emails "
            "you've written; MailPrint keeps learning as you send more."
        )
        settings.last_built_at = datetime.now(UTC)
        settings.new_evidence = 0
        await session.commit()
        return {"emails": n, "changed": 0}

    languages = Counter(r.language for r in corpus.rows if r.language != ANY_LANGUAGE)
    primary = languages.most_common(1)[0][0] if languages else ANY_LANGUAGE
    main_rows = [r for r in corpus.rows if r.language in (primary, ANY_LANGUAGE)] or corpus.rows
    stats = _stats(main_rows)
    learned = profile_from_stats(stats)
    paths = list(STATS_PATHS)
    facts: list[str] = []
    if llm is not None and len(main_rows) >= MIN_FOR_LLM:
        sample = _sample(main_rows, SAMPLE_SIZE)
        random.Random(len(sample)).shuffle(sample)  # noqa: S311  (mixes contexts per batch)
        texts = [corpus.texts[str(r.id)] for r in sample if str(r.id) in corpus.texts]
        llm_profile, observations = await _llm_profile(llm, texts, stats)
        if llm_profile is not None:
            learned = llm_profile
            paths += list(LLM_PATHS)
        facts = [f for o in observations for f in o.business_facts]
    changed = await _write_learned(
        session,
        account,
        settings,
        context_key=BASE_CONTEXT,
        language=ANY_LANGUAGE,
        learned=learned,
        paths=paths,
        n=len(main_rows),
        reason=reason,
        stats=stats,
    )

    # Other languages: statistics-only overrides (greeting, sign-off, length...).
    for language, count in languages.items():
        if language == primary or count < MIN_FOR_LANGUAGE:
            continue
        lang_rows = [r for r in corpus.rows if r.language == language]
        lang_stats = _stats(lang_rows)
        changed += await _write_learned(
            session,
            account,
            settings,
            context_key=BASE_CONTEXT,
            language=language,
            learned=profile_from_stats(lang_stats),
            paths=list(STATS_PATHS),
            n=len(lang_rows),
            reason=reason,
            stats=lang_stats,
        )

    # Contexts: only the fields that clearly differ from the base style.
    by_context: dict[str, list[SentMessage]] = {}
    for r in main_rows:
        by_context.setdefault(r.context_key, []).append(r)
    for context_key, rows in by_context.items():
        if len(rows) < MIN_FOR_CONTEXT or context_key == BASE_CONTEXT:
            continue
        ctx_stats = _stats(rows)
        ctx_profile = profile_from_stats(ctx_stats)
        delta = _context_delta(learned, ctx_profile, ctx_stats, stats)
        changed += await _write_learned(
            session,
            account,
            settings,
            context_key=context_key,
            language=ANY_LANGUAGE,
            learned=ctx_profile,
            paths=delta,
            n=len(rows),
            reason=reason,
            stats=ctx_stats,
            prune_unlisted=True,
        )

    for fact in dict.fromkeys(f.strip() for f in facts if f.strip()):
        await suggest(
            session,
            account,
            settings,
            kind=SuggestionKind.FACT,
            title=fact[:300],
            value=fact[:2000],
            rationale="You stated this in your sent emails. Add it to AI settings so replies can "
            "use it? (Facts are never added automatically.)",
            allow_auto=False,
        )
    settings.status = MailPrintStatus.READY
    settings.status_detail = f"Learned from {n} sent emails."
    settings.last_built_at = datetime.now(UTC)
    settings.new_evidence = 0
    await session.commit()
    log.info("mailprint.built", emails=n, changed=changed, reason=reason)
    return {"emails": n, "changed": changed}

"""Find the owner's own past replies to situations like the current one (voice examples).

Stage 1: nearest situations by cosine similarity (HNSW), scoped to the mailbox and language.
Stage 2: rerank = 0.55 similarity + 0.20 same contact + 0.10 same context + 0.10 quality
         + 0.05 recency, then MMR for variety. Fallback: the most recent replies in the context.
"""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import Encryptor
from app.modules.knowledge_base.embeddings import EmbeddingProvider
from app.modules.mailprint.models import ANY_LANGUAGE, SentMessage, SentSource, StyleExample
from app.modules.mailprint.redaction import redact

CANDIDATES = 30
MIN_SIMILARITY = 0.35
MMR_LAMBDA = 0.75
TOKEN_BUDGET_CHARS = 6000  # ~1,500 tokens


@dataclass(frozen=True)
class Example:
    text: str
    similarity: float
    same_contact: bool
    redacted: bool


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return float(dot / (na * nb))


def _recency(sent_at: datetime) -> float:
    return float(0.5 ** (max((datetime.now(UTC) - sent_at).days, 0) / 180))


async def find_examples(
    session: AsyncSession,
    enc: Encryptor,
    embedder: EmbeddingProvider,
    account_id: uuid.UUID,
    *,
    situation: str,
    contact_id: uuid.UUID | None,
    contact_names: list[str],
    context_key: str,
    language: str,
    redaction_mode: str,
    k: int = 3,
) -> list[Example]:
    has_any = await session.scalar(
        select(StyleExample.id).where(StyleExample.email_account_id == account_id).limit(1)
    )
    if has_any is None:
        return []
    [query] = await embedder.embed([situation[:4000]], "matching")
    distance = StyleExample.situation_embedding.cosine_distance(query).label("distance")
    rows = (
        await session.execute(
            select(StyleExample, distance)
            .where(
                StyleExample.email_account_id == account_id,
                StyleExample.embedding_model == embedder.model,
                or_(StyleExample.language == language, StyleExample.language == ANY_LANGUAGE)
                if language != ANY_LANGUAGE
                else StyleExample.id.is_not(None),
            )
            .order_by(distance)
            .limit(CANDIDATES)
        )
    ).all()
    scored: list[tuple[float, float, StyleExample]] = []
    for example, dist in rows:
        sim = 1.0 - float(dist)
        if sim < MIN_SIMILARITY:
            continue
        score = (
            0.55 * sim
            + 0.20 * (1.0 if contact_id and example.contact_id == contact_id else 0.0)
            + 0.10 * (1.0 if example.context_key == context_key else 0.0)
            + 0.10 * example.quality
            + 0.05 * _recency(example.sent_at)
        )
        scored.append((score, sim, example))
    chosen = _mmr(scored, k)
    if not chosen:
        chosen = [(0.0, 0.0, e) for e in await _fallback(session, account_id, context_key, k)]
    examples: list[Example] = []
    used = 0
    for _, sim, example in chosen:
        text = enc.decrypt(example.reply_encrypted)
        same = bool(contact_id and example.contact_id == contact_id)
        must_redact = redaction_mode == "always" or (
            redaction_mode == "cross_recipient" and not same
        )
        if must_redact:
            text = redact(text, contact_names)
        if used + len(text) > TOKEN_BUDGET_CHARS and examples:
            break
        used += len(text)
        examples.append(Example(text, round(sim, 3), same, must_redact))
    return examples


def _mmr(
    scored: list[tuple[float, float, StyleExample]], k: int
) -> list[tuple[float, float, StyleExample]]:
    pool = sorted(scored, key=lambda item: item[0], reverse=True)
    chosen: list[tuple[float, float, StyleExample]] = []
    while pool and len(chosen) < k:

        def mmr_score(item: tuple[float, float, StyleExample]) -> float:
            redundancy = max(
                (_cosine(item[2].reply_embedding, c[2].reply_embedding) for c in chosen),
                default=0.0,
            )
            return MMR_LAMBDA * item[0] - (1 - MMR_LAMBDA) * redundancy

        best = max(pool, key=mmr_score)
        chosen.append(best)
        pool.remove(best)
    return chosen


async def _fallback(
    session: AsyncSession, account_id: uuid.UUID, context_key: str, k: int
) -> list[StyleExample]:
    """No close situation: anchor the voice with recent replies the owner wrote themselves."""
    rows = (
        await session.scalars(
            select(StyleExample)
            .join(SentMessage, SentMessage.id == StyleExample.sent_message_id)
            .where(
                StyleExample.email_account_id == account_id,
                SentMessage.source.in_((SentSource.USER_WRITTEN, SentSource.AI_REWRITTEN)),
            )
            .order_by((StyleExample.context_key == context_key).desc(), StyleExample.sent_at.desc())
            .limit(k)
        )
    ).all()
    return list(rows)

"""Discover writing contexts from the data: cluster the owner's emails by style, then suggest a
relationship type for contacts whose emails consistently land in a cluster dominated by one
known relationship (e.g. unlabelled addresses written to like colleagues).

Pure Python k-means over a small normalised feature vector; suggestions need the owner's OK.
"""

import random
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.email_accounts.models import EmailAccount
from app.modules.mailprint.models import (
    Contact,
    MailPrintSettings,
    SentMessage,
    SentSource,
    SuggestionKind,
)
from app.modules.mailprint.suggestions import suggest

MIN_MESSAGES = 50
MIN_CONTACT_MESSAGES = 3
MAJORITY = 0.7
RELATIONSHIP_LABELS = {
    "colleague": "a colleague",
    "client": "a client",
    "customer": "a customer",
    "vendor": "a vendor",
    "personal": "a friend or family member",
}


def vector(features: dict[str, object]) -> list[float]:
    greeting = str(features.get("greeting") or "").lower()
    sign_off = str(features.get("sign_off") or "").lower()

    def num(key: str) -> float:
        value = features.get(key, 0)
        return float(value) if isinstance(value, int | float) else 0.0

    return [
        num("formality"),
        min(num("contractions_per_100") / 8.0, 1.0),
        min(num("words") / 250.0, 1.0),
        1.0 if num("exclamations") else 0.0,
        1.0 if num("emojis") else 0.0,
        1.0 if greeting.startswith(("hey", "hiya", "yo")) else 0.0,
        1.0 if greeting.startswith("dear") else 0.0,
        1.0 if not greeting else 0.0,
        1.0 if "regards" in sign_off or "sincerely" in sign_off else 0.0,
        1.0 if sign_off.startswith(("cheers", "x", "love", "thx")) else 0.0,
    ]


def _dist(a: list[float], b: list[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b, strict=True))


def kmeans(points: list[list[float]], k: int, *, iterations: int = 25, seed: int = 7) -> list[int]:
    rng = random.Random(seed)  # noqa: S311  (not security related)
    centres = [list(p) for p in rng.sample(points, k)]
    labels = [0] * len(points)
    for _ in range(iterations):
        labels = [min(range(k), key=lambda c: _dist(p, centres[c])) for p in points]
        for c in range(k):
            members = [p for p, label in zip(points, labels, strict=True) if label == c]
            if members:
                centres[c] = [sum(col) / len(members) for col in zip(*members, strict=True)]
    return labels


async def discover(
    session: AsyncSession, account: EmailAccount, settings: MailPrintSettings
) -> int:
    rows = (
        await session.execute(
            select(SentMessage.features, SentMessage.contact_id)
            .where(
                SentMessage.email_account_id == account.id,
                SentMessage.eligible.is_(True),
                SentMessage.source.in_(SentSource.LEARNABLE),
                SentMessage.contact_id.is_not(None),
            )
            .order_by(SentMessage.sent_at.desc())
            .limit(3000)
        )
    ).all()
    settings.last_discovery_at = datetime.now(UTC)
    if len(rows) < MIN_MESSAGES:
        return 0
    contacts = {
        c.id: c
        for c in (
            await session.scalars(select(Contact).where(Contact.email_account_id == account.id))
        ).all()
    }
    k = max(2, min(5, len(rows) // 40))
    labels = kmeans([vector(f) for f, _ in rows], k)
    by_cluster: defaultdict[int, Counter[str]] = defaultdict(Counter)
    contact_clusters: defaultdict[uuid.UUID, Counter[int]] = defaultdict(Counter)
    for (_, contact_id), label in zip(rows, labels, strict=True):
        contact = contacts.get(contact_id)
        if contact is None:
            continue
        contact_clusters[contact.id][label] += 1
        if contact.relationship != "unknown":
            by_cluster[label][contact.relationship] += 1
    made = 0
    for contact_id, clusters in contact_clusters.items():
        contact = contacts[contact_id]
        total = sum(clusters.values())
        if contact.relationship != "unknown" or total < MIN_CONTACT_MESSAGES:
            continue
        cluster, count = clusters.most_common(1)[0]
        known = by_cluster.get(cluster)
        if count / total < MAJORITY or not known:
            continue
        relationship, votes = known.most_common(1)[0]
        if votes / sum(known.values()) < MAJORITY or relationship not in RELATIONSHIP_LABELS:
            continue
        name = contact.display_name or contact.email
        if await suggest(
            session,
            account,
            settings,
            kind=SuggestionKind.CONTACT,
            path=f"contact:{contact.id}",
            value=relationship,
            title=f"Treat {name} as {RELATIONSHIP_LABELS[relationship]}?",
            rationale=(
                f"You write to {name} the way you write to your other "
                f"{relationship} contacts ({count} of {total} emails)."
            ),
            evidence={"emails": total, "cluster_share": round(count / total, 2)},
            contact_id=contact.id,
            allow_auto=False,
        ):
            made += 1
    return made

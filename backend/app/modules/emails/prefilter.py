"""Deterministic pre-filter: decide, without any AI call, that an email must not be answered."""

import re

from app.integrations.email.base import NormalizedMessage

_SKIP_LABELS = {
    "CATEGORY_PROMOTIONS": "promotions tab",
    "CATEGORY_SOCIAL": "social tab",
    "CATEGORY_UPDATES": "updates tab",
    "CATEGORY_FORUMS": "forums tab",
    "SPAM": "spam",
    "TRASH": "trash",
    "DRAFT": "draft",
    "SENT": "sent by you",
}
_NO_REPLY = re.compile(
    r"^(no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer[-_.]daemon|postmaster|bounces?|"
    r"notifications?|alerts?)([+.\-_].*)?$",
    re.IGNORECASE,
)
_AUTO_SUBJECT = re.compile(
    r"^(automatic reply|auto[- ]?reply|out of (the )?office|undeliverable|"
    r"delivery status notification|mail delivery failed|returned mail)",
    re.IGNORECASE,
)


def skip_reason(message: NormalizedMessage, own_address: str) -> str | None:
    """Return why this message is skipped, or None if it should go through the AI pipeline."""
    labels = set(message.label_ids)
    if "INBOX" not in labels:
        return "not in inbox"
    for label, reason in _SKIP_LABELS.items():
        if label in labels:
            return reason
    sender = message.sender.email.lower()
    if not sender:
        return "no sender"
    if sender == own_address.lower():
        return "sent by you"
    local_part = sender.split("@", 1)[0]
    if _NO_REPLY.match(local_part):
        return "no-reply / automated sender"
    h = message.headers
    if "list-unsubscribe" in h or "list-id" in h:
        return "newsletter or mailing list"
    if h.get("precedence", "").lower() in {"bulk", "list", "junk", "auto_reply"}:
        return "bulk mail"
    auto = h.get("auto-submitted", "").lower()
    if auto and auto != "no":
        return "auto-submitted message"
    if "x-autoreply" in h or "x-autorespond" in h:
        return "auto-reply"
    if "x-failed-recipients" in h:
        return "bounce"
    if _AUTO_SUBJECT.match(message.subject.strip()):
        return "auto-reply or bounce"
    return None

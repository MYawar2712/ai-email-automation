"""Gmail message payload <-> normalized message / RFC 2822 reply."""

import base64
import html
import re
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import formataddr, getaddresses, make_msgid
from html.parser import HTMLParser
from typing import Any

from app.integrations.email.base import Address, AttachmentMeta, NormalizedMessage, OutgoingReply

# Headers kept for the deterministic pre-filter.
_KEEP_HEADERS = {
    "list-unsubscribe",
    "list-id",
    "precedence",
    "auto-submitted",
    "x-autoreply",
    "x-autorespond",
    "x-auto-response-suppress",
    "return-path",
    "x-failed-recipients",
}


def _b64decode(data: str) -> bytes:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))


class _TextExtractor(HTMLParser):
    _BLOCK = frozenset({"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"})

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style", "head"}:
            self._skip += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style", "head"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    parser.feed(html)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


def _addresses(value: str | None) -> list[Address]:
    if not value:
        return []
    return [Address(name=n.strip(), email=e.strip().lower()) for n, e in getaddresses([value]) if e]


def _walk(part: dict[str, Any]) -> list[dict[str, Any]]:
    out = [part]
    for child in part.get("parts", []) or []:
        out.extend(_walk(child))
    return out


def parse_gmail_message(msg: dict[str, Any]) -> NormalizedMessage:
    payload: dict[str, Any] = msg.get("payload", {})
    headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}
    parts = _walk(payload)

    plain = [
        p for p in parts if p.get("mimeType") == "text/plain" and p.get("body", {}).get("data")
    ]
    html = [p for p in parts if p.get("mimeType") == "text/html" and p.get("body", {}).get("data")]
    if plain:
        body = "\n".join(
            _b64decode(p["body"]["data"]).decode("utf-8", "replace") for p in plain
        ).strip()
    elif html:
        body = html_to_text(_b64decode(html[0]["body"]["data"]).decode("utf-8", "replace"))
    else:
        body = msg.get("snippet", "")

    attachments = [
        AttachmentMeta(
            filename=p["filename"],
            mime_type=p.get("mimeType", "application/octet-stream"),
            size=int(p.get("body", {}).get("size", 0)),
        )
        for p in parts
        if p.get("filename")
    ]
    senders = _addresses(headers.get("from"))
    reply_to = _addresses(headers.get("reply-to"))
    internal = int(msg.get("internalDate", "0")) / 1000
    return NormalizedMessage(
        provider_message_id=msg["id"],
        provider_thread_id=msg.get("threadId", msg["id"]),
        rfc822_message_id=headers.get("message-id"),
        in_reply_to=headers.get("in-reply-to"),
        references=headers.get("references"),
        sender=senders[0] if senders else Address(name="", email=""),
        reply_to=reply_to[0] if reply_to else None,
        to=_addresses(headers.get("to")),
        cc=_addresses(headers.get("cc")),
        subject=headers.get("subject", ""),
        body_text=body.replace("\r\n", "\n"),
        received_at=datetime.fromtimestamp(internal, tz=UTC) if internal else datetime.now(UTC),
        label_ids=list(msg.get("labelIds", [])),
        attachments=attachments,
        headers={k: v for k, v in headers.items() if k in _KEEP_HEADERS},
    )


def text_to_html(text: str) -> str:
    """Plain reply text -> minimal HTML: blank lines split paragraphs, single newlines become <br>.

    Sending an HTML alternative lets paragraphs reflow to the screen width. Plain-text-only mail
    gets hard-wrapped at ~76 characters by Gmail, which looks broken on phones.
    """
    paragraphs = [p.strip("\n") for p in re.split(r"\n\s*\n", text.replace("\r\n", "\n"))]
    blocks = [
        "<br>".join(html.escape(line) for line in p.split("\n")) for p in paragraphs if p.strip()
    ]
    return "".join(f"<p>{block}</p>" for block in blocks)


def build_raw_reply(reply: OutgoingReply) -> str:
    message = EmailMessage()
    message["From"] = formataddr((reply.from_address.name, reply.from_address.email))
    message["To"] = ", ".join(formataddr((a.name, a.email)) for a in reply.to)
    if reply.cc:
        message["Cc"] = ", ".join(formataddr((a.name, a.email)) for a in reply.cc)
    message["Subject"] = reply.subject
    message["Message-ID"] = make_msgid()
    if reply.in_reply_to:
        message["In-Reply-To"] = reply.in_reply_to
        refs = f"{reply.references} {reply.in_reply_to}" if reply.references else reply.in_reply_to
        message["References"] = refs.strip()
    message.set_content(reply.body_text)
    message.add_alternative(
        f'<div dir="auto">{text_to_html(reply.body_text)}</div>', subtype="html"
    )
    return base64.urlsafe_b64encode(message.as_bytes()).decode()

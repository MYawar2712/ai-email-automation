"""Pure unit tests: pre-filter, MIME, policy, validator, extraction/chunking, Pub/Sub parsing."""

import base64
import email
import email.policy
import io
import json
from typing import Any

import pytest

from app.ai.schemas import EmailForAI
from app.integrations.email.base import Address, OutgoingReply
from app.integrations.email.gmail.mime import build_raw_reply, html_to_text, parse_gmail_message
from app.modules.ai_config.schemas import default_config
from app.modules.automation.models import AutomationAction
from app.modules.automation.policy import PolicySettings, SendContext, final_action, route
from app.modules.emails.prefilter import skip_reason
from app.modules.knowledge_base.extraction import ExtractionError, chunk_text, extract_text
from app.modules.validation.validator import check_reply
from app.workers.pubsub_listener import parse_notification
from tests.fakes import make_message
from tests.helpers import classification, reply

ON = PolicySettings(auto_send_enabled=True)
OK_CONTEXT = SendContext(auto_sends_last_24h=0, thread_recent_auto_reply=False)

# --- Pre-filter ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "expected"),
    [
        ({}, None),
        ({"labels": ["INBOX", "CATEGORY_PROMOTIONS"]}, "promotions tab"),
        ({"labels": ["SENT"]}, "not in inbox"),
        ({"sender": "noreply@github.com"}, "no-reply / automated sender"),
        ({"sender": "mailer-daemon@googlemail.com"}, "no-reply / automated sender"),
        ({"headers": {"list-unsubscribe": "<mailto:x>"}}, "newsletter or mailing list"),
        ({"headers": {"auto-submitted": "auto-replied"}}, "auto-submitted message"),
        ({"headers": {"precedence": "bulk"}}, "bulk mail"),
        ({"subject": "Out of Office: back Monday"}, "auto-reply or bounce"),
        ({"sender": "me@example.com"}, "sent by you"),
    ],
)
def test_prefilter(kwargs: dict[str, Any], expected: str | None) -> None:
    assert skip_reason(make_message(**kwargs), "me@example.com") == expected


# --- MIME -------------------------------------------------------------------------------


def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def test_parse_gmail_message_prefers_plain_text() -> None:
    msg = {
        "id": "m1",
        "threadId": "t1",
        "internalDate": "1700000000000",
        "labelIds": ["INBOX"],
        "payload": {
            "headers": [
                {"name": "From", "value": "Alice Smith <Alice@Example.com>"},
                {"name": "Subject", "value": "Hello"},
                {"name": "Message-ID", "value": "<abc@x>"},
                {"name": "List-Id", "value": "news"},
            ],
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("Plain body")}},
                {"mimeType": "text/html", "body": {"data": _b64("<p>HTML body</p>")}},
                {"mimeType": "application/pdf", "filename": "a.pdf", "body": {"size": 10}},
            ],
        },
    }
    parsed = parse_gmail_message(msg)
    assert parsed.body_text == "Plain body"
    assert parsed.sender.email == "alice@example.com"
    assert parsed.rfc822_message_id == "<abc@x>"
    assert parsed.headers["list-id"] == "news"
    assert parsed.attachments[0].filename == "a.pdf"


def test_html_to_text_drops_scripts() -> None:
    text = html_to_text("<p>Hi</p><script>alert(1)</script><div>there</div>")
    assert "alert" not in text and "Hi" in text and "there" in text


def test_reply_mime_has_threading_headers() -> None:
    raw = build_raw_reply(
        OutgoingReply(
            from_address=Address("", "me@example.com"),
            to=[Address("Alice", "alice@x.com")],
            cc=[],
            subject="Re: Hello",
            body_text="Thanks!",
            provider_thread_id="t1",
            in_reply_to="<abc@x>",
            references="<root@x>",
        )
    )
    decoded = base64.urlsafe_b64decode(raw).decode()
    assert "In-Reply-To: <abc@x>" in decoded
    assert "References: <root@x> <abc@x>" in decoded


def test_reply_mime_has_html_part_so_paragraphs_reflow_on_mobile() -> None:
    long_paragraph = "Thank you for reaching out about pricing and discounts. " * 8
    raw = build_raw_reply(
        OutgoingReply(
            from_address=Address("", "me@example.com"),
            to=[Address("Alice", "alice@x.com")],
            cc=[],
            subject="Re: Prices",
            body_text=(
                f"Hello Alice,\n\n{long_paragraph.strip()}\n\nKind regards,\nSam <Sales & Support>"
            ),
            provider_thread_id="t1",
            in_reply_to=None,
            references=None,
        )
    )
    message = email.message_from_bytes(base64.urlsafe_b64decode(raw), policy=email.policy.default)
    assert message.get_content_type() == "multipart/alternative"
    plain = message.get_body(preferencelist=("plain",))
    html = message.get_body(preferencelist=("html",))
    assert plain is not None and html is not None
    # Plain text keeps each paragraph as one line; mail clients wrap it to the screen.
    assert long_paragraph.strip() in plain.get_content()
    html_body = html.get_content()
    assert f"<p>{long_paragraph.strip()}</p>" in html_body
    assert "Kind regards,<br>Sam &lt;Sales &amp; Support&gt;" in html_body


# --- Policy -------------------------------------------------------------------------------


def _final(**overrides: Any) -> Any:
    args: dict[str, Any] = {
        "classification": classification(),
        "reply": reply(),
        "validation_passed": True,
        "validation_issues": [],
        "route_decision": route(classification(), AutomationAction.AUTO_SEND, 0.01, ON),
        "rule_action": AutomationAction.AUTO_SEND,
        "injection_score": 0.01,
        "settings": ON,
        "send_context": OK_CONTEXT,
    }
    args.update(overrides)
    return final_action(**args)


def test_auto_send_when_everything_passes() -> None:
    assert _final().action == AutomationAction.AUTO_SEND


@pytest.mark.parametrize(
    "overrides",
    [
        {"settings": PolicySettings(auto_send_enabled=False)},
        {"classification": classification(category_key="complaint")},
        {"classification": classification(confidence=0.6)},
        {"reply": reply(confidence=0.5)},
        {"reply": reply(missing_information=["delivery date"])},
        {"validation_passed": False, "validation_issues": ["blocked phrase"]},
        {"injection_score": None},
        {"injection_score": 0.9},
        {"send_context": SendContext(auto_sends_last_24h=20, thread_recent_auto_reply=False)},
        {"send_context": SendContext(auto_sends_last_24h=0, thread_recent_auto_reply=True)},
    ],
)
def test_any_failed_rail_downgrades_to_approval(overrides: dict[str, Any]) -> None:
    decision = _final(**overrides)
    assert decision.action == AutomationAction.REQUIRE_APPROVAL
    assert decision.reasons


def test_route_ignores_spam_automated_and_ignore_rules() -> None:
    assert not route(classification(is_spam=True), "require_approval", 0, ON).generate
    assert not route(classification(is_automated=True), "require_approval", 0, ON).generate
    assert not route(classification(), AutomationAction.IGNORE, 0, ON).generate
    assert not route(classification(requires_reply=False), "require_approval", 0, ON).generate
    escalated = route(classification(needs_human=True), "require_approval", 0, ON)
    assert escalated.generate and escalated.escalate


def test_draft_rule_saves_draft_only() -> None:
    decision = _final(rule_action=AutomationAction.DRAFT)
    assert decision.action == AutomationAction.DRAFT


# --- Validator --------------------------------------------------------------------------


def _check(body: str, **kw: Any) -> set[str]:
    config = default_config()
    config.blocked_phrases = ["free forever"]
    config.company.website = "https://acme.example"
    args: dict[str, Any] = {
        "config": config,
        "email": EmailForAI("Alice", "alice@x.com", "Hi", "Question about https://their.site"),
        "body": body,
        "recipients": ["alice@x.com"],
        "own_address": "me@example.com",
        "knowledge": ["Contact support@acme.example for help."],
    }
    args.update(kw)
    return {i.code for i in check_reply(**args)}


def test_validator_accepts_grounded_reply() -> None:
    body = "See https://acme.example or https://their.site, or write to support@acme.example."
    assert _check(body) == set()


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("It is FREE  forever!", "blocked_phrase"),
        ("Pay to https://evil.example/pay", "new_url"),
        ("Email billing@evil.example", "new_email"),
        ("Card 4111 1111 1111 1111", "sensitive_data"),
        ("password: hunter2", "secret"),
        ("Dear [Your Name],", "placeholder"),
        ("", "empty"),
    ],
)
def test_validator_flags(body: str, code: str) -> None:
    assert code in _check(body)


def test_validator_rejects_self_and_bad_recipients() -> None:
    assert "self_recipient" in _check("ok", recipients=["me@example.com"])
    assert "bad_recipient" in _check("ok", recipients=["not-an-email"])
    assert "no_recipient" in _check("ok", recipients=[])


# --- Knowledge extraction -----------------------------------------------------------------


def test_extract_txt_and_docx() -> None:
    assert extract_text("a.txt", b"Hello\x00 world") == "Hello world"
    from docx import Document

    doc = Document()
    doc.add_paragraph("Our office is in Lahore.")
    buf = io.BytesIO()
    doc.save(buf)
    assert "Lahore" in extract_text("a.docx", buf.getvalue())
    with pytest.raises(ExtractionError):
        extract_text("a.exe", b"x")
    with pytest.raises(ExtractionError):
        extract_text("a.txt", b"   ")


def test_chunking_overlaps_and_respects_size() -> None:
    paragraphs = [f"Paragraph {i} " + "word " * 60 for i in range(20)]
    chunks = chunk_text("\n\n".join(paragraphs), size=800, overlap=100)
    assert len(chunks) > 3
    assert all(len(c) <= 800 for c in chunks)
    assert "Paragraph 0" in chunks[0] and "Paragraph 19" in chunks[-1]
    single = chunk_text("x " * 2000, size=500)
    assert all(len(c) <= 500 for c in single)


# --- Pub/Sub ------------------------------------------------------------------------------


def test_parse_pubsub_notification() -> None:
    data = base64.b64encode(json.dumps({"emailAddress": "Me@X.com", "historyId": 5}).encode())
    assert parse_notification({"messageId": "9", "data": data.decode()}) == ("9", "me@x.com")
    assert parse_notification({"messageId": "9", "data": "!!!"}) is None
    assert parse_notification({}) is None


def test_blocked_phrases_ignore_dash_lookalikes() -> None:
    from app.modules.validation.blocked_phrases import find_blocked_phrases

    assert find_blocked_phrases("A 100\u2011percent guarantee", ["100-percent"]) == ["100-percent"]

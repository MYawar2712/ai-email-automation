"""Inbox, approval queue, draft actions, automation settings, integrations and knowledge API."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.ai.schemas import GeneratedReply
from app.core.config import Settings
from app.integrations.email.base import MailboxProfile
from app.integrations.email.gmail import oauth
from app.modules.email_accounts import service as accounts
from app.workflows.email_pipeline import process_email
from tests.fakes import FakeEmbedder, FakeLLM, FakeMailbox, FakeProvider, RecordingQueue
from tests.helpers import connect_account, deps, happy_llm, ingest, reply

Factory = async_sessionmaker[AsyncSession]


def _soon() -> datetime:
    return datetime.now(UTC) + timedelta(hours=1)


API = "/api/v1"


@pytest.fixture
async def pending(
    owner: AsyncClient,
    org_id: uuid.UUID,
    db_session_factory: Factory,
    test_settings: Settings,
    fake_llm: FakeLLM,
    mailbox: FakeMailbox,
) -> dict[str, Any]:
    """One processed email with a reply waiting for approval."""
    account_id = await connect_account(db_session_factory, test_settings, org_id)
    happy_llm(fake_llm)
    email_id = await ingest(db_session_factory, test_settings, account_id)
    await process_email(deps(db_session_factory, test_settings, fake_llm, mailbox), email_id)
    [item] = (await owner.get(f"{API}/approvals")).json()
    return {"email_id": email_id, "draft_id": item["draft"]["id"], "item": item}


async def test_inbox_lists_and_shows_details(owner: AsyncClient, pending: dict[str, Any]) -> None:
    page = (await owner.get(f"{API}/emails")).json()
    assert page["total"] == 1
    assert page["items"][0]["status"] == "awaiting_approval"
    assert page["items"][0]["priority"] == "normal"
    detail = (await owner.get(f"{API}/emails/{pending['email_id']}")).json()
    assert "Pro plan" in detail["body"]
    assert detail["classification"]["category_key"] == "pricing_inquiry"
    assert detail["drafts"][0]["status"] == "pending_approval"
    assert detail["workflow"]["status"] == "succeeded"
    stats = (await owner.get(f"{API}/stats")).json()
    assert stats["awaiting_approval"] == 1 and stats["received_7d"] == 1


async def test_approve_with_edit_sends_edited_text(
    owner: AsyncClient, pending: dict[str, Any], mailbox: FakeMailbox
) -> None:
    draft_id = pending["draft_id"]
    resp = await owner.post(
        f"{API}/drafts/{draft_id}/approve",
        json={"subject": "Re: Pricing question", "body": "Edited by me. $49/month."},
    )
    assert resp.status_code == 200, resp.text
    [sent] = mailbox.sent
    assert sent.body_text == "Edited by me. $49/month."
    detail = (await owner.get(f"{API}/emails/{pending['email_id']}")).json()
    assert detail["status"] == "sent"
    assert [h["action"] for h in detail["history"]] == ["edited", "approved"]

    # Approving twice never sends twice.
    again = await owner.post(f"{API}/drafts/{draft_id}/approve", json={})
    assert again.status_code == 409
    assert len(mailbox.sent) == 1
    log = (await owner.get(f"{API}/audit-logs")).json()
    assert "reply.sent" in {e["action"] for e in log["items"]}


async def test_reject_deletes_gmail_draft(
    owner: AsyncClient, pending: dict[str, Any], mailbox: FakeMailbox
) -> None:
    assert mailbox.drafts
    resp = await owner.post(f"{API}/drafts/{pending['draft_id']}/reject", json={"note": "no"})
    assert resp.status_code == 204
    assert mailbox.drafts == {} and mailbox.sent == []
    assert (await owner.get(f"{API}/approvals")).json() == []


async def test_regenerate_with_guidance(
    owner: AsyncClient, pending: dict[str, Any], fake_llm: FakeLLM
) -> None:
    fake_llm.set(GeneratedReply, reply(body="Shorter answer: $49/month."))
    resp = await owner.post(
        f"{API}/drafts/{pending['draft_id']}/regenerate", json={"guidance": "make it shorter"}
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["body"].startswith("Shorter answer")
    assert "make it shorter" in fake_llm.prompts_for(GeneratedReply)[-1]
    queue = (await owner.get(f"{API}/approvals")).json()
    assert [q["draft"]["id"] for q in queue] == [resp.json()["id"]]


async def test_auto_send_cannot_be_enabled_for_complaints(owner: AsyncClient) -> None:
    current = (await owner.get(f"{API}/automation")).json()
    assert current["settings"]["auto_send_enabled"] is False
    assert {r["action"] for r in current["rules"]} == {"require_approval"}
    rules = [{"category_key": "complaint", "action": "auto_send"}]
    resp = await owner.put(
        f"{API}/automation", json={"settings": current["settings"], "rules": rules}
    )
    assert resp.status_code == 422


async def test_reprocess_requeues_failed_email(
    owner: AsyncClient,
    org_id: uuid.UUID,
    db_session_factory: Factory,
    test_settings: Settings,
    queue: RecordingQueue,
) -> None:
    account_id = await connect_account(db_session_factory, test_settings, org_id)
    email_id = await ingest(db_session_factory, test_settings, account_id)
    resp = await owner.post(f"{API}/emails/{email_id}/reprocess")
    assert resp.status_code == 202
    assert queue.processed == [email_id]


# --- Integrations -----------------------------------------------------------------------------


async def test_connect_flow(
    owner: AsyncClient,
    org_id: uuid.UUID,
    db_app: Any,
    db_session_factory: Factory,
    test_settings: Settings,
    mailbox: FakeMailbox,
) -> None:
    resp = await owner.post(f"{API}/integrations/gmail/connect")
    assert resp.status_code == 200
    url = resp.json()["authorization_url"]
    params = parse_qs(urlsplit(url).query)
    assert params["scope"] == ["https://www.googleapis.com/auth/gmail.modify"]
    assert params["code_challenge_method"] == ["S256"]
    assert params["access_type"] == ["offline"]
    state = params["state"][0]

    data = await accounts.pop_state(db_app.state.redis, state)
    assert data is not None
    assert await accounts.pop_state(db_app.state.redis, state) is None  # single use

    async def fake_exchange(_s: Settings, code: str, verifier: str) -> oauth.TokenSet:
        assert verifier == data["verifier"]
        return oauth.TokenSet("acc", _soon(), "ref", list(oauth.GMAIL_SCOPES))

    class Box(FakeProvider):
        async def get_profile(self) -> MailboxProfile:
            return MailboxProfile("me@example.com", "555")

    async with db_session_factory() as s:
        account = await accounts.complete_connect(
            s,
            test_settings,
            organization_id=org_id,
            user_id=uuid.UUID(data["user"]),
            code="c",
            verifier=data["verifier"],
            exchange=fake_exchange,
            provider_factory=lambda _t: Box(mailbox),  # type: ignore[arg-type,return-value]
        )
    assert account.history_id == "555"

    listing = (await owner.get(f"{API}/integrations")).json()
    assert listing["gmail_configured"] is True
    [acc] = listing["accounts"]
    assert acc["email_address"] == "me@example.com" and acc["status"] == "connected"
    assert "token" not in str(listing).lower()

    resp = await owner.delete(f"{API}/integrations/accounts/{acc['id']}")
    assert resp.status_code == 204
    assert (await owner.get(f"{API}/integrations")).json()["accounts"] == []


async def test_callback_rejects_unknown_state(owner: AsyncClient) -> None:
    resp = await owner.get(f"{API}/integrations/gmail/callback?state=bogus&code=x")
    assert resp.status_code == 303
    assert resp.headers["location"].endswith("/integrations?error=expired")


async def test_missing_refresh_token_is_rejected(
    owner: AsyncClient, org_id: uuid.UUID, db_session_factory: Factory, test_settings: Settings
) -> None:
    async def no_refresh(_s: Settings, code: str, verifier: str) -> oauth.TokenSet:
        return oauth.TokenSet("acc", _soon(), None, list(oauth.GMAIL_SCOPES))

    async with db_session_factory() as s:
        with pytest.raises(Exception, match="refresh token"):
            await accounts.complete_connect(
                s,
                test_settings,
                organization_id=org_id,
                user_id=uuid.uuid4(),
                code="c",
                verifier="v",
                exchange=no_refresh,
            )


# --- Knowledge base -------------------------------------------------------------------------


async def test_knowledge_upload_index_search_delete(
    owner: AsyncClient,
    db_session_factory: Factory,
    queue: RecordingQueue,
    embedder: FakeEmbedder,
) -> None:
    files = {
        "file": ("faq.md", b"Refunds\n\nRefunds are possible within 30 days.", "text/markdown")
    }
    resp = await owner.post(f"{API}/knowledge/documents", files=files)
    assert resp.status_code == 201, resp.text
    doc_id = uuid.UUID(resp.json()["id"])
    assert queue.indexed == [doc_id]

    dup = await owner.post(f"{API}/knowledge/documents", files=files)
    assert dup.status_code == 409
    bad = await owner.post(
        f"{API}/knowledge/documents", files={"file": ("x.exe", b"MZ", "application/x")}
    )
    assert bad.status_code == 422

    from app.modules.knowledge_base import service as knowledge

    async with db_session_factory() as s:
        await knowledge.index_document(s, embedder, doc_id)
    listing = (await owner.get(f"{API}/knowledge")).json()
    assert listing["documents"][0]["status"] == "ready"

    hits = (await owner.post(f"{API}/knowledge/search", json={"query": "refunds 30 days"})).json()
    assert hits and "30 days" in hits[0]["content"]

    assert (await owner.delete(f"{API}/knowledge/documents/{doc_id}")).status_code == 204
    assert (await owner.get(f"{API}/knowledge")).json()["documents"] == []

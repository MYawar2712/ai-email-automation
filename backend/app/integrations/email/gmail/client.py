"""Gmail REST API implementation of EmailProvider."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import httpx

from app.integrations.email.base import (
    HistoryExpiredError,
    HistoryPage,
    MailboxProfile,
    MessageNotFoundError,
    MessagePage,
    NormalizedMessage,
    OutgoingReply,
    ReauthorizationRequiredError,
)
from app.integrations.email.gmail.mime import build_raw_reply, parse_gmail_message

API = "https://gmail.googleapis.com/gmail/v1/users/me"
_RETRY = {429, 500, 502, 503, 504}

# Returns a valid access token; force=True must refresh even if the cached one looks valid.
TokenSource = Callable[[bool], Awaitable[str]]


class GmailApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Gmail API {status}: {message}")
        self.status = status


class GmailProvider:
    def __init__(self, token_source: TokenSource, client: httpx.AsyncClient | None = None) -> None:
        self._token_source = token_source
        self._client = client or httpx.AsyncClient(timeout=30)
        self._owns_client = client is None
        self._label_ids: dict[str, str] | None = None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        token = await self._token_source(False)
        delay = 1.0
        refreshed = False
        for attempt in range(5):
            resp = await self._client.request(
                method, f"{API}{path}", headers={"Authorization": f"Bearer {token}"}, **kwargs
            )
            if resp.status_code == 401 and not refreshed:
                token = await self._token_source(True)
                refreshed = True
                continue
            if resp.status_code in _RETRY and attempt < 4:
                await asyncio.sleep(delay)
                delay *= 2
                continue
            if resp.status_code == 401:
                raise ReauthorizationRequiredError("Gmail rejected the access token")
            if resp.status_code >= 400:
                raise GmailApiError(resp.status_code, resp.text[:300])
            return resp.json() if resp.content else None
        raise GmailApiError(503, "retries exhausted")

    # --- reading ------------------------------------------------------------------------

    async def get_profile(self) -> MailboxProfile:
        data = await self._request("GET", "/profile")
        return MailboxProfile(
            email_address=data["emailAddress"].lower(), history_id=data["historyId"]
        )

    async def fetch_message(self, message_id: str) -> NormalizedMessage:
        try:
            data = await self._request("GET", f"/messages/{message_id}", params={"format": "full"})
        except GmailApiError as exc:
            if exc.status == 404:
                raise MessageNotFoundError(message_id) from exc
            raise
        return parse_gmail_message(data)

    async def fetch_thread(self, thread_id: str) -> list[NormalizedMessage]:
        data = await self._request("GET", f"/threads/{thread_id}", params={"format": "full"})
        return [parse_gmail_message(m) for m in data.get("messages", [])]

    async def get_message_history(self, start_history_id: str, label: str = "INBOX") -> HistoryPage:
        ids: list[str] = []
        deleted: list[str] = []
        page_token: str | None = None
        latest = start_history_id
        # Deletions only matter for sent mail (MailPrint forgets emails the owner deletes).
        types = ["messageAdded", "messageDeleted"] if label == "SENT" else ["messageAdded"]
        while True:
            params: dict[str, Any] = {
                "startHistoryId": start_history_id,
                "historyTypes": types,
                "labelId": label,
                "maxResults": 500,
            }
            if page_token:
                params["pageToken"] = page_token
            try:
                data = await self._request("GET", "/history", params=params)
            except GmailApiError as exc:
                if exc.status == 404:
                    raise HistoryExpiredError(start_history_id) from exc
                raise
            for record in data.get("history", []):
                for added in record.get("messagesAdded", []):
                    mid = added["message"]["id"]
                    if mid not in ids:
                        ids.append(mid)
                for removed in record.get("messagesDeleted", []):
                    deleted.append(removed["message"]["id"])
            latest = data.get("historyId", latest)
            page_token = data.get("nextPageToken")
            if not page_token:
                return HistoryPage(message_ids=ids, history_id=str(latest), deleted_ids=deleted)

    async def list_recent_inbox_ids(self, newer_than_days: int) -> list[str]:
        data = await self._request(
            "GET",
            "/messages",
            params={"q": f"in:inbox newer_than:{newer_than_days}d", "maxResults": 100},
        )
        return [m["id"] for m in data.get("messages", [])]

    async def list_sent_ids(
        self, newer_than_days: int, page_token: str | None = None, page_size: int = 50
    ) -> MessagePage:
        params: dict[str, Any] = {
            "q": f"in:sent -in:chats -in:drafts newer_than:{newer_than_days}d",
            "maxResults": page_size,
        }
        if page_token:
            params["pageToken"] = page_token
        data = await self._request("GET", "/messages", params=params)
        return MessagePage(
            message_ids=[m["id"] for m in data.get("messages", [])],
            next_page_token=data.get("nextPageToken"),
        )

    async def draft_exists(self, draft_id: str) -> bool:
        try:
            await self._request("GET", f"/drafts/{draft_id}", params={"format": "minimal"})
        except GmailApiError as exc:
            if exc.status == 404:
                return False
            raise
        return True

    # --- writing ------------------------------------------------------------------------

    async def create_draft(self, reply: OutgoingReply) -> str:
        body = {"message": {"raw": build_raw_reply(reply), "threadId": reply.provider_thread_id}}
        data = await self._request("POST", "/drafts", json=body)
        return str(data["id"])

    async def update_draft(self, draft_id: str, reply: OutgoingReply) -> str:
        body = {
            "id": draft_id,
            "message": {"raw": build_raw_reply(reply), "threadId": reply.provider_thread_id},
        }
        data = await self._request("PUT", f"/drafts/{draft_id}", json=body)
        return str(data["id"])

    async def delete_draft(self, draft_id: str) -> None:
        try:
            await self._request("DELETE", f"/drafts/{draft_id}")
        except GmailApiError as exc:
            if exc.status != 404:  # already sent or deleted by the user
                raise

    async def send_draft(self, draft_id: str) -> str:
        data = await self._request("POST", "/drafts/send", json={"id": draft_id})
        return str(data["id"])

    async def send_email(self, reply: OutgoingReply) -> str:
        body = {"raw": build_raw_reply(reply), "threadId": reply.provider_thread_id}
        data = await self._request("POST", "/messages/send", json=body)
        return str(data["id"])

    async def _label_id(self, name: str) -> str:
        if self._label_ids is None:
            data = await self._request("GET", "/labels")
            self._label_ids = {lbl["name"]: lbl["id"] for lbl in data.get("labels", [])}
        if name not in self._label_ids:
            created = await self._request(
                "POST",
                "/labels",
                json={
                    "name": name,
                    "labelListVisibility": "labelShow",
                    "messageListVisibility": "show",
                },
            )
            self._label_ids[name] = created["id"]
        return self._label_ids[name]

    async def apply_label(self, message_id: str, label_name: str) -> None:
        label_id = await self._label_id(label_name)
        await self._request(
            "POST", f"/messages/{message_id}/modify", json={"addLabelIds": [label_id]}
        )

    # --- push notifications --------------------------------------------------------------

    async def register_webhook(self, topic: str) -> tuple[str, datetime]:
        data = await self._request(
            "POST",
            "/watch",
            json={"topicName": topic, "labelIds": ["INBOX"], "labelFilterBehavior": "include"},
        )
        expires = datetime.fromtimestamp(int(data["expiration"]) / 1000, tz=UTC)
        return str(data["historyId"]), expires

    async def stop_webhook(self) -> None:
        await self._request("POST", "/stop")

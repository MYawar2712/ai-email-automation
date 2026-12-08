"""Pulls Gmail change notifications from Google Pub/Sub and hands them to the worker.

Pull (instead of push) means no public HTTPS endpoint is needed, so this works on a laptop.
Run with:  python -m app.workers.pubsub_listener

Notifications are only hints: the worker de-duplicates them and reads the mailbox history
itself, so a lost or duplicated message cannot lose or duplicate an email. Messages are acked
after they are queued; if queueing fails they are redelivered by Pub/Sub.
"""

import asyncio
import base64
import json
import signal
from typing import Any

import httpx
import structlog
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import service_account

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging

log = structlog.get_logger(__name__)

PUBSUB_SCOPE = "https://www.googleapis.com/auth/pubsub"
PUBSUB_API = "https://pubsub.googleapis.com/v1"


def parse_notification(message: dict[str, Any]) -> tuple[str, str] | None:
    """(event id, mailbox address) from a Pub/Sub message, or None if malformed."""
    try:
        payload = json.loads(base64.b64decode(message["data"]))
        return str(message["messageId"]), str(payload["emailAddress"]).lower()
    except (KeyError, ValueError, TypeError):
        return None


class PubSubPuller:
    def __init__(self, settings: Settings) -> None:
        if not (settings.google_pubsub_subscription and settings.google_service_account_file):
            raise RuntimeError("Pub/Sub is not configured")
        self.subscription = settings.google_pubsub_subscription
        self._credentials = service_account.Credentials.from_service_account_file(  # type: ignore[no-untyped-call]
            settings.google_service_account_file, scopes=[PUBSUB_SCOPE]
        )
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(90.0))

    async def _token(self) -> str:
        if not self._credentials.valid:
            await asyncio.to_thread(self._credentials.refresh, GoogleRequest())
        return str(self._credentials.token)

    async def pull(self, max_messages: int = 20) -> list[dict[str, Any]]:
        resp = await self._client.post(
            f"{PUBSUB_API}/{self.subscription}:pull",
            headers={"Authorization": f"Bearer {await self._token()}"},
            json={"maxMessages": max_messages},
        )
        resp.raise_for_status()
        messages: list[dict[str, Any]] = resp.json().get("receivedMessages", [])
        return messages

    async def ack(self, ack_ids: list[str]) -> None:
        if not ack_ids:
            return
        resp = await self._client.post(
            f"{PUBSUB_API}/{self.subscription}:acknowledge",
            headers={"Authorization": f"Bearer {await self._token()}"},
            json={"ackIds": ack_ids},
        )
        resp.raise_for_status()

    async def aclose(self) -> None:
        await self._client.aclose()


async def listen(settings: Settings, stop: asyncio.Event) -> None:
    from app.workers.tasks.email import handle_notification

    puller = PubSubPuller(settings)
    log.info("pubsub.listening", subscription=settings.google_pubsub_subscription)
    backoff = 1.0
    try:
        while not stop.is_set():
            try:
                received = await puller.pull()
            except (httpx.HTTPError, OSError) as exc:
                log.warning("pubsub.pull_failed", error=type(exc).__name__)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)
                continue
            backoff = 1.0
            ack_ids: list[str] = []
            for item in received:
                parsed = parse_notification(item.get("message", {}))
                if parsed is not None:
                    event_id, address = parsed
                    handle_notification.delay(event_id, address)
                ack_ids.append(item["ackId"])
            await puller.ack(ack_ids)
            if not received:
                await asyncio.sleep(1)
    finally:
        await puller.aclose()


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    stop = asyncio.Event()

    async def runner() -> None:
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop.set)
            except NotImplementedError:  # Windows
                pass
        if not (settings.google_pubsub_subscription and settings.google_service_account_file):
            log.info(
                "pubsub.disabled",
                hint="Set GOOGLE_PUBSUB_SUBSCRIPTION and GOOGLE_SERVICE_ACCOUNT_FILE for instant "
                "processing; until then mailboxes are synced on a schedule.",
            )
            await stop.wait()
            return
        await listen(settings, stop)

    asyncio.run(runner())


if __name__ == "__main__":
    main()

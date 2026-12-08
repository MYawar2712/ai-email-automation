"""GroqProvider retry behaviour, against a mocked HTTP transport (no real API calls)."""

import json
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from app.ai.providers.base import ChatMessage, LLMError
from app.ai.providers.groq import GroqProvider
from app.core.config import Settings

from .conftest import _base_settings


class Answer(BaseModel):
    text: str


def _ok(content: dict[str, Any]) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})


def _provider(responses: list[httpx.Response], sent: list[dict[str, Any]]) -> GroqProvider:
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return queue.pop(0)

    settings: Settings = _base_settings(groq_api_key=SecretStr("k"))
    client = httpx.AsyncClient(base_url="https://groq.test", transport=httpx.MockTransport(handler))
    return GroqProvider(settings, client)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr("app.ai.providers.groq.asyncio.sleep", fake_sleep)
    return waits


async def test_rate_limit_waits_as_told_then_succeeds(no_sleep: list[float]) -> None:
    sent: list[dict[str, Any]] = []
    limited = httpx.Response(
        429, json={"error": {"message": "Rate limit reached. Please try again in 2.5s."}}
    )
    llm = _provider([limited, _ok({"text": "hi"})], sent)
    result = await llm.complete_json([ChatMessage("user", "x")], Answer)
    assert result.text == "hi"
    assert no_sleep and no_sleep[0] >= 2.5


async def test_rejected_structured_output_is_sampled_again() -> None:
    sent: list[dict[str, Any]] = []
    rejected = httpx.Response(
        400, json={"error": {"code": "json_validate_failed", "message": "Failed to validate JSON"}}
    )
    llm = _provider([rejected, _ok({"text": "ok"})], sent)
    assert (await llm.complete_json([ChatMessage("user", "x")], Answer)).text == "ok"
    assert len(sent) == 2 and sent[1]["temperature"] > sent[0]["temperature"]


async def test_other_client_errors_are_not_retried() -> None:
    sent: list[dict[str, Any]] = []
    llm = _provider([httpx.Response(401, json={"error": {"message": "bad key"}})], sent)
    with pytest.raises(LLMError):
        await llm.complete_json([ChatMessage("user", "x")], Answer)
    assert len(sent) == 1


async def test_fast_model_falls_back_to_reasoning_model_on_last_try() -> None:
    from app.ai.providers.base import ModelRole

    sent: list[dict[str, Any]] = []
    rejected = httpx.Response(400, json={"error": {"code": "output_parse_failed"}})
    llm = _provider([rejected, rejected, _ok({"text": "ok"})], sent)
    result = await llm.complete_json([ChatMessage("user", "x")], Answer, role=ModelRole.FAST)
    assert result.text == "ok"
    assert sent[0]["model"] != sent[2]["model"]

"""Groq (OpenAI-compatible chat completions) implementation of LLMProvider."""

import asyncio
import json
import re
from typing import Any

import httpx
import structlog
from pydantic import ValidationError

from app.ai.providers.base import ChatMessage, LLMError, ModelRole, ModelT
from app.ai.providers.json_schema import strict_json_schema
from app.core.config import Settings

log = structlog.get_logger(__name__)

_RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504}
_GUARD_CHUNK_CHARS = 1800  # prompt-guard context is 512 tokens
_GUARD_MAX_CHUNKS = 6
_ATTEMPTS = 6
_MAX_WAIT_SECONDS = 30.0
_TRY_AGAIN = re.compile(r"try again in (?:(\d+)m)?([\d.]+)(ms|s)")


class _InvalidGenerationError(LLMError):
    """The provider's structured-output decoder rejected the model's output (transient)."""


def _suggested_wait(resp: httpx.Response) -> float | None:
    header = resp.headers.get("retry-after")
    if header and header.replace(".", "", 1).isdigit():
        return float(header)
    match = _TRY_AGAIN.search(resp.text)
    if match:
        minutes, value, unit = match.groups()
        seconds = float(value) / (1000 if unit == "ms" else 1)
        return seconds + 60 * int(minutes or 0) + 0.25
    return None


class GroqProvider:
    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        if settings.groq_api_key is None:
            raise LLMError("GROQ_API_KEY is not configured")
        self._settings = settings
        self._client = client or httpx.AsyncClient(
            base_url=settings.groq_base_url,
            timeout=settings.llm_timeout_seconds,
            headers={"Authorization": f"Bearer {settings.groq_api_key.get_secret_value()}"},
        )
        self._models = {
            ModelRole.REASONING: settings.llm_model_reasoning,
            ModelRole.FAST: settings.llm_model_fast,
        }

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        delay = 1.0
        for attempt in range(_ATTEMPTS):
            last = attempt == _ATTEMPTS - 1
            try:
                resp = await self._client.post("/chat/completions", json=payload)
            except httpx.TransportError as exc:
                if last:
                    raise LLMError(f"LLM request failed ({type(exc).__name__})") from exc
            else:
                if resp.status_code < 400:
                    data: dict[str, Any] = resp.json()
                    return data
                if resp.status_code == 400 and (
                    "json_validate_failed" in resp.text or "output_parse_failed" in resp.text
                ):
                    raise _InvalidGenerationError("structured output rejected by the provider")
                if resp.status_code not in _RETRY_STATUSES or last:
                    # Error bodies from the provider never contain our secrets; keep it short.
                    raise LLMError(f"LLM error {resp.status_code}: {resp.text[:300]}")
                wait = _suggested_wait(resp)
                if wait is not None:
                    delay = max(delay, wait)
            await asyncio.sleep(min(delay, _MAX_WAIT_SECONDS))
            delay *= 2
        raise LLMError("unreachable")

    async def complete_json(
        self,
        messages: list[ChatMessage],
        schema: type[ModelT],
        *,
        role: ModelRole = ModelRole.REASONING,
        temperature: float = 0.2,
    ) -> ModelT:
        convo = [{"role": m.role, "content": m.content} for m in messages]
        payload: dict[str, Any] = {
            "model": self._models[role],
            "messages": convo,
            "temperature": temperature,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "strict": True,
                    "schema": strict_json_schema(schema),
                },
            },
            "reasoning_effort": "medium" if role is ModelRole.REASONING else "low",
        }
        last_error: Exception | None = None
        for attempt in range(3):
            if attempt == 2 and role is ModelRole.FAST:
                # Last try on the larger model, which follows strict schemas more reliably.
                payload["model"] = self._models[ModelRole.REASONING]
            try:
                data = await self._post(payload)
            except _InvalidGenerationError as exc:
                # Sampling again usually produces valid output.
                last_error = exc
                log.warning("llm.generation_rejected", schema=schema.__name__)
                payload["temperature"] = min(temperature + 0.3, 1.0)
                continue
            content = data["choices"][0]["message"].get("content") or ""
            try:
                return schema.model_validate(json.loads(content))
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = exc
                log.warning("llm.invalid_output", schema=schema.__name__, error=type(exc).__name__)
                payload["messages"] = [
                    *convo,
                    {"role": "assistant", "content": content[:4000]},
                    {
                        "role": "user",
                        "content": "That output was invalid against the schema: "
                        f"{str(exc)[:800]}. Return corrected JSON only.",
                    },
                ]
        raise LLMError(f"LLM returned invalid {schema.__name__}") from last_error

    async def injection_score(self, text: str) -> float | None:
        chunks = [
            text[i : i + _GUARD_CHUNK_CHARS] for i in range(0, len(text), _GUARD_CHUNK_CHARS)
        ][:_GUARD_MAX_CHUNKS]
        best = 0.0
        for chunk in chunks or [""]:
            try:
                data = await self._post(
                    {
                        "model": self._settings.llm_model_prompt_guard,
                        "messages": [{"role": "user", "content": chunk}],
                    }
                )
                best = max(best, float(data["choices"][0]["message"]["content"].strip()))
            except (LLMError, ValueError, KeyError):
                return None  # the guard is an extra signal; its absence must not block work
        return best

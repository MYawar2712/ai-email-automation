"""Embedding providers. Jina (jina-embeddings-v3) is the default; tests use a fake."""

import asyncio
from typing import Literal, Protocol

import httpx
import structlog

from app.core.config import Settings

log = structlog.get_logger(__name__)

# passage/query: asymmetric search (questions vs documents); matching: symmetric similarity
# (email vs email), used by MailPrint to find past replies to similar situations.
EmbeddingTask = Literal["passage", "query", "matching"]
_JINA_TASKS = {
    "passage": "retrieval.passage",
    "query": "retrieval.query",
    "matching": "text-matching",
}


class EmbeddingError(Exception):
    pass


class EmbeddingNotConfiguredError(EmbeddingError):
    pass


class EmbeddingProvider(Protocol):
    model: str

    async def embed(self, texts: list[str], task: EmbeddingTask) -> list[list[float]]: ...


class JinaEmbeddings:
    """https://api.jina.ai/v1/embeddings — free tier, OpenAI-like request/response."""

    _BATCH = 64

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        if settings.jina_api_key is None:
            raise EmbeddingNotConfiguredError("JINA_API_KEY is not set")
        self.model = settings.embedding_model
        self._dimensions = settings.embedding_dimensions
        self._client = client or httpx.AsyncClient(
            base_url=settings.jina_base_url,
            headers={"Authorization": f"Bearer {settings.jina_api_key.get_secret_value()}"},
            timeout=httpx.Timeout(60.0),
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def embed(self, texts: list[str], task: EmbeddingTask) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._BATCH):
            vectors.extend(await self._embed_batch(texts[start : start + self._BATCH], task))
        return vectors

    async def _embed_batch(self, texts: list[str], task: EmbeddingTask) -> list[list[float]]:
        payload = {
            "model": self.model,
            "task": _JINA_TASKS[task],
            "dimensions": self._dimensions,
            "normalized": True,
            "input": texts,
        }
        for attempt in range(4):
            try:
                resp = await self._client.post("/embeddings", json=payload)
            except httpx.TransportError as exc:
                if attempt == 3:
                    raise EmbeddingError(f"Jina unreachable: {type(exc).__name__}") from exc
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code >= 400:
                # Never log the request body (document content) or the key.
                raise EmbeddingError(f"Jina returned HTTP {resp.status_code}")
            data = resp.json()["data"]
            ordered = sorted(data, key=lambda d: d["index"])
            return [list(map(float, d["embedding"])) for d in ordered]
        raise EmbeddingError("Jina retries exhausted")


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    return JinaEmbeddings(settings)

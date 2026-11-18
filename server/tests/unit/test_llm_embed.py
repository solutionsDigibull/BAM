"""`embed` (E6.2 ranking): every input is cut to MAX_INPUT_CHARS so an oversized chunk can't make
the embedding model refuse the whole SOW generation (HTTP 400 over 8,192 tokens)."""

import asyncio
import json

import httpx
from sbam_workers.llm import embed as embed_module
from sbam_workers.settings import WorkerSettings


def test_embed_cuts_each_input_to_the_model_limit() -> None:
    sent: list[list[str]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["input"]
        sent.append(texts)
        data = [{"index": i, "embedding": [float(len(t))]} for i, t in enumerate(texts)]
        return httpx.Response(200, json={"data": data})

    settings = WorkerSettings.model_construct(
        bifrost_url="http://bifrost:8080", llm_timeout_seconds=5
    )
    texts = ["short", "x" * (embed_module.MAX_INPUT_CHARS * 8)]

    async def run() -> list[list[float]]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
            return await embed_module.embed(settings, texts, http=http)

    vectors = asyncio.run(run())

    assert sent == [["short", "x" * embed_module.MAX_INPUT_CHARS]]
    assert vectors == [[5.0], [float(embed_module.MAX_INPUT_CHARS)]]

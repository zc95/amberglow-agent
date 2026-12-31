import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.agent.rag import embeddings, keywords, rerank
from app.agent.rag.release import Release
from app.api.routes import system


@pytest.mark.parametrize(
    ("module", "name", "factory"),
    [(embeddings, "load_encoder", "TextEmbedding"), (rerank, "load_reranker", "TextCrossEncoder")],
)
def test_single_model_construction(monkeypatch, module, name, factory):
    def slow(*args, **kwargs):
        time.sleep(0.03)
        return "offline"

    monkeypatch.setattr(module, "snapshot_download", slow)
    monkeypatch.setattr(module, "Tokenizer", MagicMock(), raising=False)
    model = MagicMock()
    monkeypatch.setattr(module, factory, model)
    load = getattr(module, name)
    cache = getattr(module, "_" + name)

    async def run():
        results = await asyncio.gather(
            *(asyncio.to_thread(load, local_only=True) for _ in range(8))
        )
        assert all(item is results[0] for item in results)
        model.assert_called_once()

    cache.cache_clear()
    try:
        asyncio.run(run())
    finally:
        cache.cache_clear()


def test_single_index_build_and_probe(monkeypatch):
    async def run():
        monkeypatch.setattr(keywords, "_index", None)
        monkeypatch.setattr(keywords, "_build_lock", asyncio.Lock())
        session = MagicMock()
        session.execute = AsyncMock()
        session.execute.return_value.all = MagicMock(return_value=[(1, "相机", "拍摄")])
        sessions = MagicMock()
        sessions.return_value.__aenter__.return_value = session
        monkeypatch.setattr(keywords, "sessions", sessions)
        values = await asyncio.gather(*(keywords.keyword_search("拍摄", (1,), 1) for _ in range(8)))
        assert all(1 in v for v in values)
        assert session.execute.await_count == 1
        await keywords.keyword_search("拍摄", (2,), 1)
        assert session.execute.await_count == 2
        monkeypatch.setattr(system, "_probe_cache", None)
        monkeypatch.setattr(system, "_probe_lock", asyncio.Lock())

        async def search(*a, **kw):
            await asyncio.sleep(0.01)
            return [1]

        mock = AsyncMock(side_effect=search)
        monkeypatch.setattr(system, "search", mock)
        assert all(await asyncio.gather(*(system.probe(Release(3, (1,)), False) for _ in range(8))))
        assert mock.await_count == 1
        assert await system.probe(Release(3, (1,)), True)
        assert mock.await_count == 2

    asyncio.run(run())

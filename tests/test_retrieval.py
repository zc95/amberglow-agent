import hashlib
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from app.infra import rag_models
from app.services.knowledge import cards, index, search
from app.services.retrieval import Candidates, fuse


def test_local_model_integrity(monkeypatch, tmp_path):
    monkeypatch.setattr(rag_models, "MODEL_DIR", tmp_path)
    monkeypatch.setattr(
        rag_models,
        "MANIFEST",
        {"test": ("revision", {"tokenizer.json": hashlib.sha256(b"ok").hexdigest()})},
    )
    path = tmp_path / "test/tokenizer.json"
    path.parent.mkdir()
    with pytest.raises(RuntimeError, match="make models"):
        rag_models.prepare()
    path.write_bytes(b"ok")
    rag_models.prepare()
    path.write_bytes(b"damaged")
    with pytest.raises(RuntimeError, match="make models"):
        rag_models.prepare()


def test_fusion_rewards_consensus():
    assert fuse([1, 3], [2, 3]) == [3, 1, 2]
    assert fuse([], [9, 5]) == [9, 5]
    assert fuse([], []) == []


def test_embedding_index_and_parallel_queries():
    engine = index()
    assert engine.vectors.shape == (len(cards()), 512)
    assert not engine.vectors.flags.writeable
    np.testing.assert_allclose(np.linalg.norm(engine.vectors, axis=1), 1, atol=1e-5)
    assert search(" ") == []
    with ThreadPoolExecutor(max_workers=3) as pool:
        sunset, noise, aerosol = pool.map(
            search, ["太阳下去了还烧是怎么回事", "云服务器每个月多少钱", "AOD 是什么"]
        )
    assert sunset[0]["id"] == "WX-01"
    assert noise == []
    assert aerosol[0]["id"] == "WX-05"


def test_consensus_gate_and_top_three(monkeypatch):
    engine = index()
    batch = Candidates([0, 1, 2], [0, 1, 2], [0, 1, 2], {0: 0.60, 1: 0.60, 2: 0.60})
    monkeypatch.setattr(engine.model, "rerank", lambda *_: np.array([0.2, 0.3, 0.9]))
    assert [hit.card["id"] for hit in engine.rerank("q", batch)] == ["WX-03", "WX-01"]
    batch = engine.recall("气溶胶")
    monkeypatch.setattr(engine.model, "rerank", lambda _, docs: np.ones(len(docs)))
    assert len(engine.rerank("q", batch)) == 3

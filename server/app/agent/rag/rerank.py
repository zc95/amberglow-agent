"""可选的交叉编码器。只处理已经召回的少量候选，不扫描整库。"""

from functools import cache
from threading import Lock

from fastembed.common.utils import define_cache_dir
from fastembed.rerank.cross_encoder import TextCrossEncoder
from huggingface_hub import snapshot_download

# 仅在显式要求重排时下载并加载，普通混合检索不需要这份模型。
_load_lock = Lock()


def load_reranker(*, local_only: bool = False) -> TextCrossEncoder:
    # cache 允许并发未命中。锁只保护构造，模型推理仍可并行。
    with _load_lock:
        return _load_reranker(local_only=local_only)


@cache
def _load_reranker(*, local_only: bool = False) -> TextCrossEncoder:
    path = snapshot_download(
        "onnx-community/bge-reranker-v2-m3-ONNX",
        revision="6f5ff65298512715a1e669753bc754d2bc8f367b",
        cache_dir=define_cache_dir(),
        local_files_only=local_only,  # 在线请求不触发模型下载。
        allow_patterns=[
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "onnx/model_int8.onnx",
        ],
    )
    return TextCrossEncoder("BAAI/bge-reranker-v2-m3-int8", specific_model_path=path)


# 模型按输入顺序返回分数。先绑定文本块 ID，再按分数排序，避免打乱原文和出处。
def rerank(query: str, passages: dict[int, str], *, local_only: bool = False) -> dict[int, float]:
    if not passages:
        return {}
    scores = load_reranker(local_only=local_only).rerank(
        query, list(passages.values()), batch_size=4
    )
    pairs = zip(passages, scores, strict=True)
    return dict(sorted(pairs, key=lambda pair: pair[1], reverse=True))

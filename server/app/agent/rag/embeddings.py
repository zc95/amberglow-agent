"""文档和查询共用同一套模型与分词器，分别使用段落编码和查询编码。"""

from functools import cache
from pathlib import Path
from threading import Lock

from fastembed import TextEmbedding
from fastembed.common.utils import define_cache_dir
from huggingface_hub import snapshot_download
from tokenizers import Tokenizer

from app.agent.rag.chunking import KnowledgeChunk

# 固定模型权重和分词器的快照。只比较模型名称，可能会复用不同版本生成的向量。
MODEL_NAME = "BAAI/bge-small-zh-v1.5"
MODEL_REVISION = "46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59"
MAX_TOKENS = 512


# 首次使用时加载一次。复用 FastEmbed 的缓存，独立分词器用于检查未截断的输入长度。
_load_lock = Lock()


def load_encoder(*, local_only: bool = False) -> tuple[TextEmbedding, Tokenizer]:
    # cache 允许并发未命中。锁只保护构造，模型推理仍可并行。
    with _load_lock:
        return _load_encoder(local_only=local_only)


@cache
def _load_encoder(*, local_only: bool = False) -> tuple[TextEmbedding, Tokenizer]:
    path = snapshot_download(
        "Qdrant/bge-small-zh-v1.5",
        revision=MODEL_REVISION,
        cache_dir=define_cache_dir(),
        local_files_only=local_only,  # 在线请求不触发模型下载。
        allow_patterns=[
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "model_optimized.onnx",
        ],
    )
    tokenizer = Tokenizer.from_file(str(Path(path) / "tokenizer.json"))
    tokenizer.no_truncation()
    tokenizer.no_padding()
    return TextEmbedding(MODEL_NAME, specific_model_path=path), tokenizer


# 标题带有机型和章节信息，与正文一起编码。超限时中止写入，避免模型静默丢掉末尾。
def encode_chunks(chunks: list[KnowledgeChunk]) -> list[list[float]]:
    model, tokenizer = load_encoder()
    texts = [f"{chunk.title}\n{chunk.text}" for chunk in chunks]
    for text, chunk in zip(texts, chunks, strict=True):
        if len(tokenizer.encode(text).ids) > MAX_TOKENS:
            raise ValueError(
                f"{chunk.title} 第 {chunk.part} 块超过 {MAX_TOKENS} Token，需要重新切分"
            )
    return [vector.tolist() for vector in model.passage_embed(texts)]


# 一次只编码一个问题。query_embed 返回迭代器，用 next 取出唯一的向量。
def encode_query(query: str, *, local_only: bool = False) -> list[float]:
    query = query.strip()
    if not query:
        raise ValueError("检索问题不能为空")
    model, tokenizer = load_encoder(local_only=local_only)
    if len(tokenizer.encode(query).ids) > MAX_TOKENS:
        raise ValueError(f"检索问题超过 {MAX_TOKENS} Token，请缩短问题")
    return next(model.query_embed(query)).tolist()

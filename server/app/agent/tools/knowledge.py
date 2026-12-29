"""查本轮固定版本的摄影资料。只把编号和原文给模型，页面出处由服务端生成。"""

import asyncio
import logging
import re
from dataclasses import asdict
from urllib.parse import urlsplit

from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from pydantic import BaseModel, ConfigDict, Field

from app.agent.rag.release import read_release
from app.agent.rag.search import RetrievalStats, SearchHit, search
from app.agent.tools import ToolContext, ToolOutput
from app.core.config import settings

logger = logging.getLogger(__name__)

SEARCH_TIMEOUT = 6
EVIDENCE_BUDGET = 3000  # 单次问答所有检索共用，按标题和正文字数计。
CITATION = re.compile(r"【([0-9]+)】")


class KnowledgeArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    query: str = Field(
        min_length=1, max_length=240, description="用户原问题，必要时包含同一场次的上一问"
    )


def reference_links(urls: list[str]) -> list[str]:
    links = []
    for url in urls:
        try:
            parsed = urlsplit(url)
            if parsed.scheme == "https" and parsed.hostname and not parsed.username:
                links.append(url)
        except ValueError:
            continue
    return list(dict.fromkeys(links))


def document(hit: SearchHit) -> Document:
    return Document(
        page_content=hit.body,
        metadata={
            "title": hit.title,
            "document_id": hit.document_id,
            "chunk_id": hit.chunk_id,
            "section_line": hit.section_line,
            "page_start": hit.page_start,
            "page_end": hit.page_end,
            "urls": reference_links(hit.source_urls),
        },
    )


class PhotoRetriever(BaseRetriever):
    """每次检索绑定已发布的文档清单，统计只属于当前调用。"""

    document_ids: tuple[int, ...]
    stats: RetrievalStats = Field(default_factory=RetrievalStats)

    def _get_relevant_documents(self, query: str) -> list[Document]:
        raise NotImplementedError("异步数据库检索请使用 ainvoke")

    async def _aget_relevant_documents(self, query: str) -> list[Document]:
        hits = await search(
            query,
            mode="rerank" if settings.rag_rerank else "hybrid",
            document_ids=self.document_ids,
            stats=self.stats,
            min_similarity=settings.rag_min_similarity,
        )
        return [document(hit) for hit in hits]


# 只放完整段落，避免把条件、单位或否定词截掉。
def collect(ctx: ToolContext, documents: list[Document]) -> list[dict]:
    passages = []
    used_chars = 0
    for doc in documents:
        title = doc.metadata["title"]
        cost = len(title) + len(doc.page_content)
        if used_chars + cost > EVIDENCE_BUDGET:
            continue
        number = len(ctx.evidence) + 1
        ctx.evidence[doc.metadata["chunk_id"]] = {
            **doc.metadata,
            "number": number,
            "excerpt": doc.page_content,
        }
        used_chars += cost
        passages.append({"id": number, "title": title, "text": doc.page_content})
    return passages


async def search_knowledge(ctx: ToolContext, args: KnowledgeArgs) -> ToolOutput:
    try:
        async with asyncio.timeout(SEARCH_TIMEOUT):
            if ctx.release is None:
                ctx.release = await read_release()
            if ctx.release is None:
                return ToolOutput({"error": "暂无可用的已发布资料。"})
            retriever = PhotoRetriever(document_ids=ctx.release.document_ids)
            hits = await retriever.ainvoke(args.query)
    except TimeoutError:
        raise  # 统一由工具执行器处理，保留其他成功的工具结果。
    except Exception as exc:
        # 数据库或本地模型异常不能中断预报问答，也不把 SQL、路径或用户原话回显到页面。
        logger.warning("知识库检索失败 (%s)", type(exc).__name__)
        return ToolOutput({"error": "知识库暂时不可用，无法核实资料。"})
    passages = collect(ctx, hits)
    metrics = {**asdict(retriever.stats), "release": ctx.release.id, "selected": len(passages)}
    # 正常查完但没有合适的证据时返回空列表。页面可区分未命中和服务失败。
    return ToolOutput({"passages": passages}, metrics)


# 仅承认这次检索实际交给模型的编号。无效编号移除，页面不把候选资料全部当成引用。
def resolve_citations(text: str, ctx: ToolContext) -> tuple[str, list[dict]]:
    available = {str(item["number"]): item for item in ctx.evidence.values()}
    cited = {}

    def resolve(match: re.Match) -> str:
        key = match[1]
        if key not in available:
            return ""
        cited[key] = available[key]
        return match[0]

    answer = CITATION.sub(resolve, text)
    return answer, sorted(cited.values(), key=lambda item: item["number"])

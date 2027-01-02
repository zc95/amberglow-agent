"""切分、出处、混合检索与重排。使用临时文档，不依赖本地手册或模型缓存。"""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.agent.rag import keywords, search
from app.agent.rag.chunking import load_chunks, split_ranges
from app.agent.tools import ToolContext
from app.agent.tools.knowledge import collect, document, resolve_citations


def test_markdown_and_plain_text_sources(tmp_path):
    folder = tmp_path / "guides"
    folder.mkdir()
    md = folder / "manual.md"
    md.write_text("# 机身\n## 拍照\n[按键](https://example.org/guide)\n## 视频\n录制")
    (tmp_path / "manual.txt").write_bytes("\ufeff# 原文\r\n拍摄".encode())
    (tmp_path / ".draft.md").write_text("草稿")
    (tmp_path / "alias.md").symlink_to(md)
    photo, video, plain = load_chunks(tmp_path)
    assert (photo.title, photo.section_line, photo.source) == ("机身 / 拍照", 2, "guides/manual.md")
    assert photo.text == "按键" and photo.references == ("https://example.org/guide",)
    assert video.title == "机身 / 视频" and not video.references
    assert plain.text == "# 原文\n拍摄" and plain.title == "manual"
    assert photo.version == video.version == load_chunks(md)[0].version
    md.write_text("无标题的修订版")
    assert load_chunks(md)[0].version != photo.version
    md.write_text("# 只有标题")
    with pytest.raises(ValueError, match="没有可提取"):
        load_chunks(md)


@pytest.mark.parametrize(
    "text,size,overlap,ranges,parts",
    [
        (
            "拍远山。用长焦。注意防抖。",
            9,
            4,
            [(0, 8), (4, 13)],
            ["拍远山。用长焦。", "用长焦。注意防抖。"],
        ),
        ("abcdefghij", 6, 2, [(0, 6), (4, 10)], ["abcdef", "efghij"]),
    ],
)
def test_overlap_on_sentence_and_character_boundaries(text, size, overlap, ranges, parts):
    actual = list(split_ranges(text, size=size, overlap=overlap))
    assert actual == ranges
    assert [text[start:end] for start, end in actual] == parts


def test_overlap_must_be_smaller_than_chunk():
    with pytest.raises(ValueError, match="重叠长度"):
        list(split_ranges("abc", size=3, overlap=3))


def test_native_pdf_cleaning_cross_page_and_citation(tmp_path):
    # 生成两页原生文本，包含重复页眉、递增页码和可区分的正文。
    path = tmp_path / "guide.pdf"
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for n, body in enumerate(("Focus", "Exposure"), 1):
        page = writer.add_blank_page(width=300, height=400)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            f"BT /F1 12 Tf 10 330 Td (Manual) Tj 0 -35 Td ({body}) Tj 0 -35 Td (Page {n}) Tj ET".encode()
        )
        page.replace_contents(stream)
    writer.add_outline_item(title="Camera", page_number=0)
    writer.write(path)
    (chunk,) = load_chunks(path)
    assert chunk.text == "Focus\n\nExposure" and chunk.title == "guide / Camera"
    assert (chunk.page_start, chunk.page_end) == (1, 2)
    split = load_chunks(path, size=8, overlap=0)
    assert [(c.page_start, c.page_end) for c in split] == [(1, 1), (2, 2)]
    ctx = ToolContext(None, None, scene=None)
    hit = SimpleNamespace(
        chunk_id=10,
        document_id=20,
        title=chunk.title,
        body=chunk.text,
        section_line=None,
        page_start=chunk.page_start,
        page_end=chunk.page_end,
        source_urls=[
            "https://example.org/manual",
            "javascript:alert(1)",
            "https://example.org/manual",
        ],
    )
    collect(ctx, [document(hit)])
    text, refs = resolve_citations("参考【1】【1】【3】", ctx)
    assert text == "参考【1】【1】" and len(refs) == 1
    assert refs[0]["urls"] == ["https://example.org/manual"]
    assert (refs[0]["document_id"], refs[0]["page_start"], refs[0]["page_end"]) == (20, 1, 2)


def test_keyword_normalization_and_rank_fusion():
    index = keywords.build_index((1,), [(11, "镜头", "腾龙 A065"), (22, "相机", "A7M4")])
    assert list(keywords.score(index, keywords.tokenize("Ａ０６５"), 3)) == [11]
    assert not keywords.score(index, keywords.tokenize("Contax"), 3)
    ranking = search.reciprocal_rank_fusion({22: 0.01, 11: 0.1}, {11: 5, 33: 4})
    assert list(ranking) == [11, 22, 33]


def test_rerank_after_similarity_filter(monkeypatch):
    monkeypatch.setattr(
        search, "engine", SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    vector = AsyncMock(return_value=({1: 0.1, 2: 0.2, 3: 0.3}, [0.5]))
    keyword = AsyncMock(return_value={1: 1.0, 2: 0.1})
    monkeypatch.setattr(search, "vector_search", vector)
    monkeypatch.setattr(search, "keyword_search", keyword)

    async def fetch(ids, embedding, threshold, limit):
        assert limit == search.RERANK_LIMIT
        assert ids == [1, 2, 3] and embedding == [0.5] and threshold == 0.5
        return {
            i: dict(
                chunk_id=i,
                document_id=4,
                source="test.md",
                section_line=i,
                page_start=None,
                page_end=None,
                title="镜头",
                body=str(i),
                source_urls=[],
            )
            for i in (1, 2)
        }

    def rerank(query, passages, *, local_only):
        assert local_only and list(passages) == [1, 2]
        return {2: 0.9, 1: 0.4}

    monkeypatch.setattr(search, "fetch_chunks", fetch)
    monkeypatch.setattr(search, "rerank", rerank)
    stats = search.RetrievalStats()
    hits = asyncio.run(
        search.search("拍花", 1, mode="rerank", document_ids=(4,), stats=stats, min_similarity=0.5)
    )
    assert keyword.await_args.args[1] == vector.await_args.args[1] == (4,)
    assert stats == search.RetrievalStats(vector=3, keyword=2, fused=3, reranked=2)
    assert [(hit.chunk_id, hit.vector_rank, hit.rerank_score) for hit in hits] == [(2, 2, 0.9)]


def test_hybrid_prefers_exact_identifier_after_filter(monkeypatch):
    monkeypatch.setattr(
        search, "engine", SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    monkeypatch.setattr(
        search, "vector_search", AsyncMock(return_value=({1: 0.1, 2: 0.2, 3: 0.3, 4: 0.4}, [0.5]))
    )
    monkeypatch.setattr(search, "keyword_search", AsyncMock(return_value={1: 2.0, 2: 1.0}))
    assert search.model_terms("2026 年 70mm，ＡＢ１２ 和 ab123") == {"ab12", "ab123"}

    async def fetch(ids, vector, threshold, limit):
        assert limit == 4 and threshold == 0.47
        # 第三条同型号，但未通过相似度阈值。
        return {
            i: dict(
                chunk_id=i,
                document_id=1,
                source="test.md",
                section_line=i,
                page_start=None,
                page_end=None,
                title=title,
                body="",
                source_urls=[],
            )
            for i, title in [(1, "AB123"), (2, "AB11"), (4, "（AB12）")]
        }

    monkeypatch.setattr(search, "fetch_chunks", fetch)
    hits = asyncio.run(search.search("ab12 对焦", 2, document_ids=(1,), min_similarity=0.47))
    assert [h.chunk_id for h in hits] == [4, 1]

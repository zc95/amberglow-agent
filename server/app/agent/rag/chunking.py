"""建索引前读取摄影气象文档，按主题切分并保留出处。"""

import re
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from app.agent.rag.loader import document_paths, parse_sections
from app.core.config import ROOT

KNOWLEDGE_DIR = ROOT / "data/knowledge"
SIZE, OVERLAP = 500, 60
PARSER_VERSION = f"v1:size={SIZE}:overlap={OVERLAP}"


# text 是文本块正文，其余字段用于定位原文。同一章节的文本块按 part 从 1 开始编号。
@dataclass(frozen=True)
class KnowledgeChunk:
    section_line: int | None
    title: str
    part: int
    text: str
    source: str
    version: str
    references: tuple[str, ...]
    page_start: int | None = None
    page_end: int | None = None


# 只在同一章节内切分。size 和 overlap 都按字符计算，包含标点和空格。
def split_body(text: str, *, size: int, overlap: int) -> Iterator[str]:
    text = text.strip()
    for start, end in split_ranges(text, size=size, overlap=overlap):
        yield text[start:end]


# 切分时记住字符范围 [start, end)，相同句子在不同页出现时也能准确定位。
def split_ranges(text: str, *, size: int, overlap: int) -> Iterator[tuple[int, int]]:
    if not 0 <= overlap < size:
        raise ValueError("重叠长度必须非负且小于块长")

    start = 0
    while start < len(text):
        window = text[start : start + size]
        # 整个章节或剩余正文能放下时，直接交出最后一块，不再重复切尾部。
        if start + size >= len(text):
            yield start, len(text)
            return

        # 从窗口末尾往前找空行，优先保留完整段落。切口要越过重叠区才能向前推进。
        cut = window.rfind("\n\n")
        if cut <= overlap:
            # 单个段落太长就找句末标点，连一句都放不下才按字符数切。
            last = max(window.rfind(mark) for mark in "。！？")
            cut = last + 1 if last >= overlap else size

        end = start + cut
        yield start, start + len(text[start:end].rstrip())

        # 例如在第 100 个字符处切开，重叠 20 个字符，下一块从下标 80 开始。
        start = end - overlap
        # 如果回退后落在半句话中，尽量只带上完整的句子，避免把「100」读成「00」。
        # 遇到没有标点的长文本时，保留原来的字符重叠。
        if overlap and not text[start - 1].isspace() and text[start - 1] not in "。！？":
            boundary = re.search(r"[。！？\n]", text[start:end])
            if boundary:
                start += boundary.end()
        # 切口附近的空行不单独成块。
        while start < len(text) and text[start].isspace():
            start += 1


# 先按章节组织资料，再切分过长的正文。相对路径能区分不同子目录里的同名文件。
def load_chunks(
    path: Path = KNOWLEDGE_DIR, *, size: int = SIZE, overlap: int = OVERLAP
) -> list[KnowledgeChunk]:
    root = path if path.is_dir() else path.parent
    chunks = []
    for file in document_paths(path):
        # 从同一份内容计算版本并解析，后续入库可以用版本判断原文是否变化。
        raw = file.read_bytes()
        version = sha256(raw).hexdigest()
        source = file.relative_to(root).as_posix()
        before = len(chunks)
        for section in parse_sections(file, raw):
            parts = split_ranges(section.text, size=size, overlap=overlap)
            for part, (start, end) in enumerate(parts, start=1):
                page_start = page_end = None
                if section.first_page is not None:
                    # 查找首字符和末字符分别落在哪页。重叠的内容也计入引用范围。
                    page_start = section.first_page + bisect_right(section.page_offsets, start) - 1
                    page_end = section.first_page + bisect_right(section.page_offsets, end - 1) - 1
                chunks.append(
                    KnowledgeChunk(
                        section_line=section.line,
                        title=section.title,
                        part=part,
                        text=section.text[start:end],
                        page_start=page_start,
                        page_end=page_end,
                        source=source,
                        version=version,
                        references=section.references,
                    )
                )
        # 导入失败时明确指出问题文件，避免把意外清空的文档当成正常更新。
        if len(chunks) == before:
            raise ValueError(f"{source} 中没有可提取的正文")
    if not chunks:
        raise ValueError(f"{path} 中未找到 Markdown、纯文本或 PDF 文档")
    return chunks

"""按文件页序读取原生文本 PDF。只提取文字，不运行附件或访问外部链接。"""

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO

from pypdf import PdfReader


@dataclass(frozen=True)
class PdfPage:
    number: int
    title: str
    text: str


# 书签可能指向同一页的多个小节。只保留这一页共有的标题层级，避免错标为最后一节。
def bookmark_titles(reader: PdfReader) -> dict[int, str]:
    paths: dict[int, list[tuple[str, ...]]] = {}

    def visit(items, parents=()):
        path = parents
        for item in items:
            if isinstance(item, list):
                visit(item, path)
                continue
            path = (*parents, item.title)
            index = reader.get_destination_page_number(item)
            if index is not None and index >= 0:
                paths.setdefault(index + 1, []).append(path)

    visit(reader.outline)
    titles = {}
    for page, entries in paths.items():
        common = []
        for level in zip(*entries, strict=False):
            if len(set(level)) > 1:
                break
            common.append(level[0])
        titles[page] = " / ".join(common)
    return titles


# 页眉页脚只在页面边缘识别。去掉末尾的页码后再统计，正文中的数字保持原样。
def margin_key(line: str, number: int) -> str:
    if len(line) > 90:
        return ""
    match = re.search(
        r"(?:^|\s)(?:第\s*|page\s*)?(\d{1,6})(?:\s*(?:/|of)\s*\d+)?\s*页?$", line, re.I
    )
    if not match:
        return line
    # 印刷页码和物理页码的差通常固定。保留差值，降低把 ISO 100、ISO 200 当页码的风险。
    return f"{line[: match.start()]} #{int(match[1]) - number}"


def read_pages(raw: bytes, fallback_title: str) -> Iterator[PdfPage]:
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError("加密 PDF 需要先解密")
    title = (reader.metadata.title if reader.metadata else None) or fallback_title
    headings = bookmark_titles(reader)

    # 先看整份文件，才能判断首尾行是重复的页眉页脚，还是这一页独有的正文。
    pages = []
    for number, page in enumerate(reader.pages, 1):
        try:
            lines = [line.strip() for line in page.extract_text().splitlines() if line.strip()]
        except Exception as exc:
            raise ValueError(f"第 {number} 页提取失败：{exc}") from exc
        if not lines or any("\ufffd" in line or "\x00" in line for line in lines):
            raise ValueError(f"第 {number} 页无可用文字或存在乱码，请检查原文或先做 OCR")
        # 有些文件把页码单列在页眉之前或页脚之后。
        if len(lines) > 1 and lines[0] == str(number):
            lines.pop(0)
        elif len(lines) > 1 and lines[-1] == str(number):
            lines.pop()
        pages.append(lines)

    headers = Counter(margin_key(lines[0], n) for n, lines in enumerate(pages, 1))
    footers = Counter(margin_key(lines[-1], n) for n, lines in enumerate(pages, 1))
    heading = ""
    for number, lines in enumerate(pages, 1):
        header, footer = margin_key(lines[0], number), margin_key(lines[-1], number)
        # 固定页眉页脚须出现在多数页面。随章节变化的带页码页脚至少出现两次。
        if header and headers[header] >= max(2, len(pages) * 0.5):
            lines = lines[1:]
        if footer and (
            footers[footer] >= max(2, len(pages) * 0.5) or (" #" in footer and footers[footer] >= 2)
        ):
            lines = lines[:-1]
        if not lines:
            raise ValueError(f"第 {number} 页去掉页眉页脚后无正文，请检查原文或先做 OCR")

        # 页码使用阅读器中的物理页序，封面也算第一页，不能拿印刷页码反推。
        heading = headings.get(number, heading)
        yield PdfPage(number, f"{title} / {heading}" if heading else title, "\n".join(lines))

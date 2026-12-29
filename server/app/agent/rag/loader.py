"""离线读取知识库文档，保留章节层级、原文位置和参考链接。"""

from collections.abc import Iterator
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

from markdown_it import MarkdownIt
from markdown_it.token import Token

from app.agent.rag.pdf import read_pages


@dataclass(frozen=True)
class Section:
    title: str
    line: int | None
    text: str
    references: tuple[str, ...] = ()
    # PDF 同一章节的连续页面拼成正文，记录每页第一个字符在正文中的位置。
    first_page: int | None = None
    page_offsets: tuple[int, ...] = ()


# 允许传单个文件试读，也可以递归导入整个目录。固定顺序方便复核两次导入结果。
def document_paths(path: Path) -> Iterator[Path]:
    folder = path.is_dir()
    paths = sorted(path.rglob("*")) if folder else [path]
    for file in paths:
        # 扫描目录时跳过隐藏内容和符号链接，避免把目录外的资料误收进来。
        if folder and (
            file.is_symlink() or any(part.startswith(".") for part in file.relative_to(path).parts)
        ):
            continue
        if file.is_file() and file.suffix.lower() in {".md", ".txt", ".pdf"}:
            yield file


# 保留能读懂的链接文字和行内代码。网址单独保存，避免切分时截断，也不主动访问外部网站。
def inline_text(token: Token, links: list[str]) -> str:
    parts = []
    for child in token.children or []:
        if child.type == "link_open":
            url = child.attrGet("href")
            if url and url.startswith(("https://", "http://")):
                links.append(url)
        elif child.type in {"softbreak", "hardbreak"}:
            parts.append("\n")
        elif child.type in {"text", "code_inline", "image"}:
            parts.append(child.content)
    return "".join(parts)


# 文件名仅作为无标题文档的默认标题。纯文本中的 # 号原样保留。
def parse_sections(file: Path, raw: bytes) -> Iterator[Section]:
    if file.suffix.lower() == ".pdf":
        try:
            pages = read_pages(raw, file.stem)
            for title, group in groupby(pages, key=lambda page: page.title):
                section_pages = list(group)
                texts, offsets = [], []
                position = 0
                for page in section_pages:
                    offsets.append(position)
                    texts.append(page.text)
                    position += len(page.text) + 2  # 两页之间用两个换行分隔
                yield Section(
                    title,
                    None,
                    "\n\n".join(texts),
                    first_page=section_pages[0].number,
                    page_offsets=tuple(offsets),
                )
        except Exception as exc:
            raise ValueError(f"{file.name} 解析失败：{exc}") from exc
        return

    text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if file.suffix.lower() == ".txt":
        if text.strip():
            yield Section(file.stem, 1, text.strip())
        return

    # Markdown 解析器能区分真正的标题和代码示例里的 #，也能识别下划线形式的标题。
    tokens = MarkdownIt().parse(text)
    headings: list[tuple[int, str]] = []
    title, line = file.stem, 1
    paragraphs: list[str] = []
    links: list[str] = []
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            if paragraphs:
                yield Section(title, line, "\n\n".join(paragraphs), tuple(dict.fromkeys(links)))
            paragraphs, links = [], []

            # 进入同级或更高级标题时退出上一节，保留父标题，避免不同产品下的同名小节混淆。
            level = int(token.tag[1:])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, inline_text(tokens[index + 1], links)))
            title = " / ".join(name for _, name in headings)
            line = token.map[0] + 1
        elif token.type == "inline" and tokens[index - 1].type != "heading_open":
            if content := inline_text(token, links).strip():
                paragraphs.append(content)
        elif token.type in {"fence", "code_block"} and token.content.strip():
            paragraphs.append(token.content.rstrip())

    if paragraphs:
        yield Section(title, line, "\n\n".join(paragraphs), tuple(dict.fromkeys(links)))

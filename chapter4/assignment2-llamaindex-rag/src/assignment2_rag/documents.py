"""文档读取、清洗、分块和确定性节点 ID。

节点的 ID 由“文件路径 + 标题 + 正文哈希”共同决定：
资料内容变化后，旧节点会得到不同 ID，更新验证可以直接证明旧分块退出索引。
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import shutil
from pathlib import Path
from typing import Iterable

from bs4 import BeautifulSoup
from llama_index.core import Document
from llama_index.core.node_parser import MarkdownNodeParser, SentenceSplitter
from llama_index.core.schema import TextNode
from pypdf import PdfReader

EXT_TO_TYPE = {
    ".md": "doc",
    ".py": "code",
    ".html": "web",
    ".csv": "table",
    ".pdf": "pdf",
}


def clean_text(text: str) -> str:
    text = re.sub(r"<!--\s*page\s*\d+\s*-->", "", text)
    text = text.replace("\u3000", " ")
    text = "\n".join(line.rstrip() for line in text.splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        return {}, text
    metadata: dict[str, str] = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip()
    return metadata, "\n".join(lines[end + 1 :]).lstrip("\n")


def _relative(path: Path, corpus: Path) -> str:
    return path.relative_to(corpus).as_posix()


def _load_html(path: Path) -> str:
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "lxml")
    lines: list[str] = []
    for tag in soup.find_all(["h1", "h2", "h3", "p", "li"]):
        text = tag.get_text(" ", strip=True)
        if not text:
            continue
        lines.append(f"{'#' * int(tag.name[1])} {text}" if tag.name.startswith("h") else text)
    return "\n\n".join(lines)


def _load_csv(path: Path) -> str:
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8"))))
    return "\n".join(
        "；".join(f"{key}是{value}" for key, value in row.items() if value) + "。"
        for row in rows
    )


def _load_pdf(path: Path) -> str:
    pages = []
    for number, page in enumerate(PdfReader(str(path)).pages, 1):
        pages.append(f"<!-- page {number} -->\n{(page.extract_text() or '').strip()}")
    return "\n\n".join(pages)


def load_documents(corpus: Path) -> list[Document]:
    """读取 md/py/html/csv/pdf，并保留文件级元数据。"""
    documents: list[Document] = []
    for path in sorted(corpus.rglob("*")):
        if path.suffix.lower() not in EXT_TO_TYPE or path.name.startswith("."):
            continue
        base = {
            "file_path": _relative(path, corpus),
            "doc_type": EXT_TO_TYPE[path.suffix.lower()],
            "source": path.suffix.lower().lstrip("."),
        }
        if path.suffix.lower() in {".md", ".py"}:
            metadata, body = parse_front_matter(path.read_text(encoding="utf-8"))
            documents.append(
                Document(
                    text=body,
                    metadata={**base, **metadata},
                    id_=base["file_path"],
                )
            )
        else:
            text = _load_html(path) if path.suffix.lower() == ".html" else (
                _load_csv(path) if path.suffix.lower() == ".csv" else _load_pdf(path)
            )
            documents.append(Document(text=clean_text(text), metadata=base, id_=base["file_path"]))
    return documents


def _heading_of(text: str, header_path: str) -> str:
    first = text.strip().splitlines()[0] if text.strip() else ""
    match = re.match(r"^#{1,6}\s+(.*)$", first)
    own = match.group(1).strip() if match else ""
    parents = header_path.strip("/").replace("/", " > ")
    if parents and own:
        return f"{parents} > {own}"
    return own or parents


def _stamp_node(node: TextNode, document: Document, source_hash: str) -> TextNode:
    metadata = {
        **document.metadata,
        "heading": _heading_of(node.text, str(node.metadata.get("header_path", "") or "")),
        "source_hash": source_hash,
    }
    raw_id = f"{metadata['file_path']}:{metadata['heading']}:{node.text}".encode("utf-8")
    node.id_ = hashlib.sha256(raw_id).hexdigest()[:24]
    node.metadata = metadata
    node.excluded_embed_metadata_keys = list(metadata)
    node.excluded_llm_metadata_keys = list(metadata)
    return node


def chunk_documents(
    documents: Iterable[Document], chunk_size: int = 384, overlap: int = 0
) -> list[TextNode]:
    """Markdown 按标题切分，代码整文件一个节点，其余格式按句子切分。"""
    markdown_parser = MarkdownNodeParser()
    splitter = SentenceSplitter(chunk_size=chunk_size, chunk_overlap=overlap)
    nodes: list[TextNode] = []
    for document in documents:
        source_hash = hashlib.sha256(document.text.encode("utf-8")).hexdigest()
        if document.metadata.get("doc_type") == "code":
            nodes.append(_stamp_node(TextNode(text=document.text), document, source_hash))
            continue
        if document.metadata.get("source") == "md":
            sections = markdown_parser.get_nodes_from_documents([document])
        else:
            sections = [TextNode(text=document.text, metadata=document.metadata)]
        for section in sections:
            for node in splitter.get_nodes_from_documents([section]) or [section]:
                nodes.append(_stamp_node(node, document, source_hash))
    return nodes


def rewrite_login_ttl(source: Path, target: Path, minutes: int = 20) -> dict:
    """生成更新后的资料副本，并返回变更清单。

    PDF 不适合直接原地改文本：提取 PDF 文字，生成一个带新 TTL 的 Markdown
    源文件，并让 v2 不再索引旧 PDF。这样旧 PDF 分块不会继续进入当前检索。
    """
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)
    changes: list[dict[str, str]] = []
    old_ttl = re.compile(r"(?<!\d)30\s*分钟")
    old_seconds = re.compile(r"(?<!\d)30\s*\*\s*60")
    for path in sorted(target.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".md", ".py", ".csv", ".html"}:
            continue
        original = path.read_text(encoding="utf-8")
        updated = old_ttl.sub(f"{minutes} 分钟", original)
        updated = old_seconds.sub(f"{minutes} * 60", updated)
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            changes.append({"file": path.relative_to(target).as_posix(), "from": "30", "to": str(minutes)})

    pdf = target / "pdf" / "PRD-login-2.5.0.pdf"
    if pdf.exists():
        pdf_text = clean_text(_load_pdf(pdf)).replace("30 分钟", f"{minutes} 分钟")
        updated_pdf_source = pdf.with_suffix(".updated.md")
        updated_pdf_source.write_text(
            "---\n"
            "doc_type: pdf-updated\n"
            "source: pdf\n"
            "---\n\n"
            "# PRD 登录文档（更新副本）\n\n"
            f"{pdf_text}\n",
            encoding="utf-8",
        )
        pdf.unlink()
        changes.append({"file": "pdf/PRD-login-2.5.0.pdf", "replacement": updated_pdf_source.name, "from": "30", "to": str(minutes)})
    return {"minutes": minutes, "changes": changes}

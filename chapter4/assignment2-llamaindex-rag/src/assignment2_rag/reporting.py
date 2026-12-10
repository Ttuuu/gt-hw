"""CLI 输出和 JSON 报告的轻量辅助。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from llama_index.core.schema import NodeWithScore


def hit_to_dict(hit: NodeWithScore, *, rank: int | None = None) -> dict[str, Any]:
    node = hit.node
    metadata = node.metadata or {}
    result = {
        "node_id": node.node_id,
        "file_path": metadata.get("file_path") or "(未知文件)",
        "heading": metadata.get("heading") or "(正文)",
        "doc_type": metadata.get("doc_type"),
        "score": float(hit.score) if hit.score is not None else None,
        "text": node.get_content(),
    }
    if rank is not None:
        result["rank"] = rank
    return result


def print_hits(
    title: str,
    hits: Sequence[NodeWithScore],
    *,
    excerpt_chars: int = 240,
) -> None:
    print(f"\n{title}")
    for rank, hit in enumerate(hits, 1):
        metadata = hit.node.metadata or {}
        score = "-" if hit.score is None else f"{float(hit.score):.6f}"
        text = " ".join(hit.node.get_content().split())
        excerpt = text[:excerpt_chars] + ("…" if len(text) > excerpt_chars else "")
        print(
            f"[{rank}] score={score} "
            f"{metadata.get('file_path', '(未知文件)')} "
            f"§ {metadata.get('heading', '(正文)')}"
        )
        print(f"    node_id={hit.node.node_id}")
        print(f"    {excerpt}")


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

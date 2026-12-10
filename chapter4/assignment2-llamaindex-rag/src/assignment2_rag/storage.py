"""LlamaIndex SimpleVectorStore 与 BM25 节点同步落盘。"""

from __future__ import annotations

import json
import pickle
from datetime import datetime, timezone
from pathlib import Path

from llama_index.core import Settings, StorageContext, VectorStoreIndex, load_index_from_storage
from llama_index.core.schema import TextNode
from llama_index.core.vector_stores import SimpleVectorStore

from .config import EMBED_BASE_URL, EMBED_DIM, EMBED_MODEL, EMBED_PROVIDER, ROOT
from .embeddings import SiliconFlowEmbedding

BM25_FILE = "bm25_nodes.pkl"
MANIFEST_FILE = "manifest.json"


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.name


def get_embedding() -> SiliconFlowEmbedding:
    return SiliconFlowEmbedding()


def bm25_path(store_dir: Path) -> Path:
    return store_dir / BM25_FILE


def save_bm25_nodes(nodes: list[TextNode], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(pickle.dumps(nodes))


def load_bm25_nodes(path: Path) -> list[TextNode]:
    return pickle.loads(path.read_bytes())


def build_store(
    nodes: list[TextNode],
    store_dir: Path,
    *,
    corpus: Path,
    corpus_manifest: dict,
) -> dict:
    """向量与 BM25 共用同一批节点，并写入可审计的 manifest。"""
    embed_model = get_embedding()
    Settings.embed_model = embed_model
    vector_store = SimpleVectorStore()
    index = VectorStoreIndex(
        nodes,
        storage_context=StorageContext.from_defaults(vector_store=vector_store),
        embed_model=embed_model,
        show_progress=True,
    )
    store_dir.mkdir(parents=True, exist_ok=True)
    index.storage_context.persist(str(store_dir))
    save_bm25_nodes(nodes, bm25_path(store_dir))
    manifest = {
        "schema_version": "assignment2.v2",
        "built_at": datetime.now(timezone.utc).isoformat(),
        "embedding_provider": EMBED_PROVIDER,
        "embedding_model": EMBED_MODEL,
        "embedding_base_url": EMBED_BASE_URL,
        "embedding_dim": EMBED_DIM,
        "corpus": _display_path(corpus),
        "corpus_manifest": corpus_manifest,
        "nodes": len(nodes),
        "node_ids": [node.node_id for node in nodes],
        "sample": node_to_dict(nodes[0]) if nodes else None,
    }
    (store_dir / MANIFEST_FILE).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def load_index(store_dir: Path):
    embed_model = get_embedding()
    Settings.embed_model = embed_model
    context = StorageContext.from_defaults(persist_dir=str(store_dir))
    return load_index_from_storage(context, embed_model=embed_model)


def node_to_dict(node: TextNode) -> dict:
    return {
        "node_id": node.node_id,
        "file_path": node.metadata.get("file_path"),
        "heading": node.metadata.get("heading"),
        "doc_type": node.metadata.get("doc_type"),
        "text": node.text,
    }


def corpus_hashes(corpus: Path) -> dict[str, str]:
    import hashlib

    return {
        path.relative_to(corpus).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(corpus.rglob("*"))
        if path.is_file()
    }

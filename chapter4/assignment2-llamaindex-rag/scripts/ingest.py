#!/usr/bin/env python3
"""建立同一批节点上的向量索引与 BM25 索引。"""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from assignment2_rag.config import DEFAULT_CORPUS, DEFAULT_STORE
from assignment2_rag.documents import chunk_documents, load_documents
from assignment2_rag.storage import build_store, corpus_hashes, get_embedding


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--chunk-size", type=int, default=384)
    parser.add_argument("--overlap", type=int, default=0)
    parser.add_argument("--overwrite", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    get_embedding().validate_configuration()
    if args.overwrite and args.store.exists():
        shutil.rmtree(args.store)
    if args.store.exists() and any(args.store.iterdir()):
        raise SystemExit(f"索引目录非空：{args.store}；如需重建请加 --overwrite")
    if not args.corpus.is_dir():
        raise SystemExit(f"语料目录不存在：{args.corpus}")

    documents = load_documents(args.corpus)
    nodes = chunk_documents(documents, chunk_size=args.chunk_size, overlap=args.overlap)
    if not nodes:
        raise SystemExit("没有生成任何分块，请检查语料目录和文件类型")

    manifest = build_store(
        nodes,
        args.store,
        corpus=args.corpus,
        corpus_manifest=corpus_hashes(args.corpus),
    )
    print(f"[建库] 文档数={len(documents)} 节点数={len(nodes)}")
    print(
        f"[建库] Embedding={manifest['embedding_provider']} / "
        f"{manifest['embedding_model']} 维度={manifest['embedding_dim']}"
    )
    print(f"[建库] 向量索引={args.store}")
    print(f"[建库] BM25索引={args.store / 'bm25_nodes.pkl'}")
    print("[建库] 分块样例：")
    print(json.dumps(manifest["sample"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""把登录会话有效期改为 20 分钟，重建双索引并验证旧分块退出。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from assignment2_rag.answer import assemble_evidence, generate_answer
from assignment2_rag.config import (
    DEFAULT_CORPUS,
    DEFAULT_REPORT_DIR,
    LLM_BASE_URL,
    LLM_MODEL,
    ROOT,
)
from assignment2_rag.documents import chunk_documents, load_documents, rewrite_login_ttl
from assignment2_rag.reporting import hit_to_dict, print_hits, write_json
from assignment2_rag.retrieval import BM25Retriever, retrieve
from assignment2_rag.storage import (
    bm25_path,
    build_store,
    corpus_hashes,
    load_bm25_nodes,
    load_index,
)
from compare import DEFAULT_QUESTION, parse_weights


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--corpus", type=Path, default=ROOT / "artifacts" / "corpus-v2")
    parser.add_argument("--store", type=Path, default=ROOT / "artifacts" / "storage-v2")
    parser.add_argument("--question", "-q", default=DEFAULT_QUESTION)
    parser.add_argument("--minutes", type=int, default=20)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--candidate-k", type=int, default=20)
    parser.add_argument("--weights", type=parse_weights, default=[0.7, 0.3])
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_DIR / "update-verification.json",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    change_report = rewrite_login_ttl(args.source, args.corpus, minutes=args.minutes)
    old_nodes = chunk_documents(load_documents(args.source))
    documents = load_documents(args.corpus)
    nodes = chunk_documents(documents)
    new_ids = {node.node_id for node in nodes}
    old_ttl_ids = {node.node_id for node in old_nodes if "30 分钟" in node.text}
    leaked_old_ttl_ids = sorted(old_ttl_ids & new_ids)
    if leaked_old_ttl_ids:
        raise SystemExit(f"更新后仍有旧 TTL 节点：{leaked_old_ttl_ids}")
    if not any("20 分钟" in node.text for node in nodes):
        raise SystemExit("更新语料中没有找到 20 分钟，更新验证失败")

    manifest = build_store(
        nodes,
        args.store,
        corpus=args.corpus,
        corpus_manifest=corpus_hashes(args.corpus),
    )
    print(
        f"[更新] TTL={args.minutes} 分钟 文档数={len(documents)} "
        f"节点数={len(nodes)} 旧TTL节点退出={len(old_ttl_ids - new_ids)}"
    )
    print(f"[更新] 变更文件数={len(change_report['changes'])} 索引={args.store}")

    index = load_index(args.store)
    bm25 = BM25Retriever(load_bm25_nodes(bm25_path(args.store)))
    hits = retrieve(
        index,
        bm25,
        args.question,
        mode="rrf",
        top_k=args.top_k,
        candidate_k=args.candidate_k,
        weights=args.weights,
    )
    print_hits(f"[更新后 RRF] Top-{args.top_k}", hits, excerpt_chars=300)

    evidence = assemble_evidence(hits, max_items=args.top_k)
    print("\n[更新后证据]")
    for item in evidence:
        print(f"[{item.evidence_id}] {item.file_path} § {item.heading}")

    answer_result = None
    if args.no_llm:
        print("\n[回答] SKIPPED_NO_LLM（仅展示更新后的检索结果）")
    else:
        answer_result = generate_answer(
            args.question,
            evidence,
            base_url=LLM_BASE_URL,
            model=LLM_MODEL,
        )
        if answer_result.status == "SKIPPED_NO_MODEL_KEY":
            print("\n[回答] SKIPPED_NO_MODEL_KEY（索引已更新，未调用真实模型）")
        else:
            print(f"\n[回答] {answer_result.answer}")
            print(f"[引用] {answer_result.citation_check.as_dict()}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "question": args.question,
        "minutes": args.minutes,
        "changes": change_report["changes"],
        "old_ttl_node_count": len(old_ttl_ids),
        "old_ttl_nodes_removed": len(old_ttl_ids - new_ids),
        "new_node_count": len(nodes),
        "manifest_nodes": manifest["nodes"],
        "hits": [hit_to_dict(hit, rank=i) for i, hit in enumerate(hits, 1)],
        "evidence": [item.as_dict() for item in evidence],
        "answer": answer_result.as_dict() if answer_result else None,
        "old_pdf_retired": not (args.corpus / "pdf" / "PRD-login-2.5.0.pdf").exists(),
        "limitations": [
            "旧 TTL 节点退出已做结构校验，未验证全部业务语义。",
            "引用编号合法只表示编号属于本轮证据。",
        ],
    }
    write_json(args.output, report)
    print(f"\n[报告] {args.output}")


if __name__ == "__main__":
    main()

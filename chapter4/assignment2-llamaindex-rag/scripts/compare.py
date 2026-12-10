#!/usr/bin/env python3
"""一次比较向量、BM25 与 RRF，并生成带引用回答。"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path

from assignment2_rag.answer import assemble_evidence, generate_answer
from assignment2_rag.config import DEFAULT_REPORT_DIR, DEFAULT_STORE, LLM_BASE_URL, LLM_MODEL
from assignment2_rag.reporting import hit_to_dict, print_hits, write_json
from assignment2_rag.retrieval import BM25Retriever, retrieve
from assignment2_rag.storage import bm25_path, load_bm25_nodes, load_index
from query import parse_weights

DEFAULT_QUESTION = "登录会话的有效期是多少分钟？"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--question", "-q", default=DEFAULT_QUESTION)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--candidate-k", type=int, default=20)
    parser.add_argument("--weights", type=parse_weights, default=[0.7, 0.3])
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_REPORT_DIR / "query-comparison.json",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    index = load_index(args.store)
    bm25 = BM25Retriever(load_bm25_nodes(bm25_path(args.store)))

    results = {}
    for mode in ("vector", "bm25", "rrf"):
        hits = retrieve(
            index,
            bm25,
            args.question,
            mode=mode,
            top_k=args.top_k,
            candidate_k=args.candidate_k,
            weights=args.weights,
        )
        results[mode] = hits
        print_hits(f"[{mode}] Top-{args.top_k}", hits, excerpt_chars=220)

    evidence = assemble_evidence(results["rrf"], max_items=args.top_k)
    print("\n[RRF 证据]")
    for item in evidence:
        print(f"[{item.evidence_id}] {item.file_path} § {item.heading}")

    answer_result = None
    if args.no_llm:
        print("\n[回答] SKIPPED_NO_LLM（仅展示三路检索对比）")
    else:
        answer_result = generate_answer(
            args.question,
            evidence,
            base_url=LLM_BASE_URL,
            model=LLM_MODEL,
        )
        if answer_result.status == "SKIPPED_NO_MODEL_KEY":
            print("\n[回答] SKIPPED_NO_MODEL_KEY（检索已完成，未调用真实模型）")
        else:
            print(f"\n[回答] {answer_result.answer}")
            print(f"[引用] {answer_result.citation_check.as_dict()}")

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "question": args.question,
        "top_k": args.top_k,
        "candidate_k": args.candidate_k,
        "rrf_weights": {"vector": args.weights[0], "bm25": args.weights[1]},
        "results": {
            mode: [hit_to_dict(hit, rank=i) for i, hit in enumerate(hits, 1)]
            for mode, hits in results.items()
        },
        "rrf_evidence": [item.as_dict() for item in evidence],
        "answer": answer_result.as_dict() if answer_result else None,
        "limitations": [
            "引用编号合法只表示编号属于本轮证据，未验证语义支持。",
            "混合检索的权重来自 4.4 课件实验，不是本项目的通用最优参数。",
        ],
    }
    write_json(args.output, report)
    print(f"\n[报告] {args.output}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""查询向量、BM25 或 RRF 混合检索结果，并按需生成带引用回答。"""

from __future__ import annotations

import argparse
from pathlib import Path

from assignment2_rag.answer import assemble_evidence, generate_answer
from assignment2_rag.config import DEFAULT_STORE, LLM_BASE_URL, LLM_MODEL
from assignment2_rag.reporting import hit_to_dict, print_hits, write_json
from assignment2_rag.retrieval import BM25Retriever, retrieve
from assignment2_rag.storage import bm25_path, load_bm25_nodes, load_index


def parse_weights(value: str) -> list[float]:
    weights = [float(item.strip()) for item in value.split(",") if item.strip()]
    if len(weights) != 2 or any(weight < 0 for weight in weights):
        raise argparse.ArgumentTypeError("权重格式应为两个非负数，例如 0.7,0.3")
    return weights


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--store", type=Path, default=DEFAULT_STORE)
    parser.add_argument("--question", "-q", required=True)
    parser.add_argument("--mode", choices=["vector", "bm25", "rrf"], default="rrf")
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--candidate-k", type=int, default=20)
    parser.add_argument("--weights", type=parse_weights, default=[0.7, 0.3])
    parser.add_argument("--no-llm", action="store_true")
    parser.add_argument("--show-evidence", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    index = load_index(args.store)
    bm25 = BM25Retriever(load_bm25_nodes(bm25_path(args.store)))
    hits = retrieve(
        index,
        bm25,
        args.question,
        mode=args.mode,
        top_k=args.top_k,
        candidate_k=args.candidate_k,
        weights=args.weights,
    )
    print(f"[问题] {args.question}")
    print_hits(f"[{args.mode}] Top-{args.top_k}", hits, excerpt_chars=600 if args.show_evidence else 240)

    evidence = assemble_evidence(hits, max_items=args.top_k)
    print("\n[证据]")
    for item in evidence:
        print(f"[{item.evidence_id}] {item.file_path} § {item.heading}")

    answer_result = None
    if args.no_llm:
        print("\n[回答] SKIPPED_NO_LLM（仅展示检索结果）")
    else:
        answer_result = generate_answer(
            args.question,
            evidence,
            base_url=LLM_BASE_URL,
            model=LLM_MODEL,
        )
        if answer_result.status == "SKIPPED_NO_MODEL_KEY":
            print("\n[回答] SKIPPED_NO_MODEL_KEY（未配置真实模型，不伪装生成成功）")
        else:
            print(f"\n[回答] {answer_result.answer}")
            print(f"[引用] {answer_result.citation_check.as_dict()}")

    if args.output:
        write_json(
            args.output,
            {
                "question": args.question,
                "mode": args.mode,
                "weights": args.weights if args.mode == "rrf" else None,
                "hits": [hit_to_dict(hit, rank=i) for i, hit in enumerate(hits, 1)],
                "evidence": [item.as_dict() for item in evidence],
                "answer": answer_result.as_dict() if answer_result else None,
            },
        )


if __name__ == "__main__":
    main()

"""向量、BM25 与 RRF 三种检索方式。"""

from __future__ import annotations

import re
from typing import Iterable, Sequence

import jieba
from llama_index.core.schema import NodeWithScore, TextNode
from rank_bm25 import BM25Okapi

jieba.setLogLevel(60)


def tokenize(text: str) -> list[str]:
    lowered = text.lower()
    tokens = [token for token in jieba.lcut(lowered) if token.strip()]
    # jieba 会把 SESSION_TTL_SECONDS 切成多个片段；额外保留完整标识符，
    # 这样代码名和命令仍然可以做精确的关键词匹配。
    tokens.extend(re.findall(r"[a-z_][a-z0-9_.-]*", lowered))
    return tokens


class BM25Retriever:
    def __init__(self, nodes: Sequence[TextNode]):
        self.nodes = list(nodes)
        self.corpus = [tokenize(node.text) for node in self.nodes]
        self.bm25 = BM25Okapi(self.corpus)

    def retrieve(self, query: str, top_k: int = 5) -> list[NodeWithScore]:
        scores = self.bm25.get_scores(tokenize(query))
        order = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)[:top_k]
        return [NodeWithScore(node=self.nodes[i], score=float(scores[i])) for i in order]


def vector_retrieve(index, query: str, top_k: int) -> list[NodeWithScore]:
    return index.as_retriever(similarity_top_k=top_k).retrieve(query)


def rrf_fuse(
    result_lists: Iterable[Sequence[NodeWithScore]],
    top_k: int = 5,
    k: int = 60,
    weights: Sequence[float] | None = None,
) -> list[NodeWithScore]:
    lists = list(result_lists)
    if weights is None:
        weights = [1.0] * len(lists)
    fused: dict[str, float] = {}
    keep: dict[str, TextNode] = {}
    for weight, results in zip(weights, lists):
        for rank, item in enumerate(results, 1):
            key = item.node.node_id
            fused[key] = fused.get(key, 0.0) + weight / (k + rank)
            keep.setdefault(key, item.node)
    order = sorted(fused.items(), key=lambda item: item[1], reverse=True)[:top_k]
    return [NodeWithScore(node=keep[key], score=score) for key, score in order]


def retrieve(
    index,
    bm25: BM25Retriever,
    query: str,
    mode: str = "rrf",
    top_k: int = 5,
    candidate_k: int = 20,
    weights: Sequence[float] | None = None,
) -> list[NodeWithScore]:
    if mode == "vector":
        return vector_retrieve(index, query, top_k)
    if mode == "bm25":
        return bm25.retrieve(query, top_k)
    if mode not in {"rrf", "hybrid"}:
        raise ValueError(f"未知检索模式：{mode}")
    vector_hits = vector_retrieve(index, query, candidate_k)
    bm25_hits = bm25.retrieve(query, candidate_k)
    return rrf_fuse([vector_hits, bm25_hits], top_k=top_k, weights=weights)

from __future__ import annotations

from llama_index.core.schema import NodeWithScore, TextNode

from assignment2_rag.retrieval import BM25Retriever, rrf_fuse, tokenize


def _node(node_id: str, text: str) -> TextNode:
    return TextNode(id_=node_id, text=text)


def _hit(node: TextNode, score: float) -> NodeWithScore:
    return NodeWithScore(node=node, score=score)


def test_jieba_tokenization_keeps_chinese_and_code_identifiers() -> None:
    tokens = tokenize("登录会话 SESSION_TTL_SECONDS 是 30 分钟")

    assert "登录" in tokens
    assert "session_ttl_seconds" in tokens
    assert "30" in tokens


def test_bm25_prefers_keyword_matching_node() -> None:
    login = _node("login", "登录会话有效期为 30 分钟，可以续期。")
    payment = _node("payment", "支付会话有效期为 5 分钟，不可续期。")
    code = _node("code", "SESSION_TTL_SECONDS = 30 * 60")
    hits = BM25Retriever([login, payment, code]).retrieve("登录会话 有效期", top_k=2)

    assert hits[0].node.node_id == "login"
    assert len(hits) == 2


def test_weighted_rrf_fuses_by_rank_not_raw_score_scale() -> None:
    a = _node("a", "A")
    b = _node("b", "B")
    c = _node("c", "C")
    vector_hits = [_hit(a, 0.99), _hit(b, 0.10)]
    bm25_hits = [_hit(b, 120.0), _hit(c, 5.0)]

    hits = rrf_fuse(
        [vector_hits, bm25_hits],
        top_k=3,
        weights=[0.7, 0.3],
    )

    assert [hit.node.node_id for hit in hits] == ["b", "a", "c"]
    assert hits[0].score == 0.7 / 62 + 0.3 / 61

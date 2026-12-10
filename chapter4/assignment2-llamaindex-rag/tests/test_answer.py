from __future__ import annotations

from types import SimpleNamespace

from llama_index.core.schema import NodeWithScore, TextNode

from assignment2_rag.answer import (
    assemble_evidence,
    generate_answer,
    validate_citations,
)


def _hit(node_id: str, text: str, score: float = 0.8) -> NodeWithScore:
    node = TextNode(
        id_=node_id,
        text=text,
        metadata={
            "file_path": f"docs/{node_id}.md",
            "heading": "登录会话有效期规则 > 有效期长度",
        },
    )
    return NodeWithScore(node=node, score=score)


def test_assemble_evidence_adds_stable_source_labels() -> None:
    evidence = assemble_evidence(
        [
            _hit("rules", "登录会话有效期为 30 分钟。", 0.91),
            _hit("same", "登录会话有效期为 30 分钟。", 0.88),
            _hit("matrix", "login_demo；登录会话；30 分钟。", 0.72),
        ]
    )

    assert [item.evidence_id for item in evidence] == ["E1", "E2"]
    assert evidence[0].file_path == "docs/rules.md"
    assert evidence[0].heading == "登录会话有效期规则 > 有效期长度"
    assert evidence[0].node_id == "rules"
    assert evidence[0].score == 0.91


def test_citation_validation_reports_out_of_range_ids() -> None:
    evidence = assemble_evidence([_hit("rules", "登录会话有效期为 30 分钟。")])

    valid = validate_citations("答案是 30 分钟 [E1]。", evidence)
    invalid = validate_citations("答案是 30 分钟 [E2]。", evidence)
    missing = validate_citations("答案是 30 分钟。", evidence)

    assert valid.status == "VALID_CITATIONS"
    assert valid.citation_ids == ["E1"]
    assert invalid.status == "INVALID_CITATIONS"
    assert invalid.invalid_ids == ["E2"]
    assert missing.status == "NO_CITATIONS"


def test_generate_answer_without_model_key_is_explicitly_skipped() -> None:
    evidence = assemble_evidence([_hit("rules", "登录会话有效期为 30 分钟。")])

    result = generate_answer("登录会话有效期是多少分钟？", evidence, api_key="")

    assert result.status == "SKIPPED_NO_MODEL_KEY"
    assert result.answer == ""
    assert result.citation_check.status == "NO_CITATIONS"


def test_generate_answer_passes_numbered_evidence_and_checks_citations() -> None:
    evidence = assemble_evidence([_hit("rules", "登录会话有效期为 30 分钟。")])
    captured: dict = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="登录会话有效期为 30 分钟 [E1]。")
                )
            ]
        )

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    result = generate_answer(
        "登录会话有效期是多少分钟？",
        evidence,
        client=client,
        model="fake-model",
    )

    assert result.status == "ANSWERED"
    assert result.citation_check.status == "VALID_CITATIONS"
    assert "登录会话有效期为 30 分钟 [E1]。" == result.answer
    assert captured["model"] == "fake-model"
    assert "E1" in captured["messages"][1]["content"]
    assert "app/session.py" not in captured["messages"][1]["content"]

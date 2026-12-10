from __future__ import annotations

from pathlib import Path

from assignment2_rag.config import DEFAULT_CORPUS
from assignment2_rag.documents import chunk_documents, load_documents, rewrite_login_ttl


def test_real_corpus_is_chunked_with_traceable_metadata() -> None:
    documents = load_documents(DEFAULT_CORPUS)
    nodes = chunk_documents(documents)

    assert len(documents) >= 10
    assert len(nodes) >= len(documents)
    assert all(node.node_id for node in nodes)
    assert all(node.metadata.get("file_path") for node in nodes)
    assert all(node.metadata.get("source_hash") for node in nodes)


def test_node_ids_are_stable_for_the_same_corpus() -> None:
    first = chunk_documents(load_documents(DEFAULT_CORPUS))
    second = chunk_documents(load_documents(DEFAULT_CORPUS))

    assert [node.node_id for node in first] == [node.node_id for node in second]


def test_ttl_update_removes_old_pdf_and_old_chunks(tmp_path: Path) -> None:
    target = tmp_path / "corpus-v2"
    report = rewrite_login_ttl(DEFAULT_CORPUS, target, minutes=20)

    assert report["minutes"] == 20
    assert report["changes"]
    assert not (target / "pdf" / "PRD-login-2.5.0.pdf").exists()
    assert (target / "pdf" / "PRD-login-2.5.0.updated.md").exists()

    old_nodes = chunk_documents(load_documents(DEFAULT_CORPUS))
    new_nodes = chunk_documents(load_documents(target))
    old_ids = {node.node_id for node in old_nodes}
    new_ids = {node.node_id for node in new_nodes}

    assert old_ids - new_ids
    assert not any("30 分钟" in node.text for node in new_nodes if node.metadata.get("source") != "pdf")
    assert any("20 分钟" in node.text for node in new_nodes)

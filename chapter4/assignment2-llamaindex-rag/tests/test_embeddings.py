from __future__ import annotations

from types import SimpleNamespace

import pytest

from assignment2_rag.embeddings import (
    EmbeddingConfigurationError,
    SiliconFlowEmbedding,
)
from assignment2_rag.config import EMBED_DIM, EMBED_MODEL


def test_assignment_embedding_configuration_is_fixed_to_siliconflow_bge_m3() -> None:
    assert EMBED_MODEL == "BAAI/bge-m3"
    assert EMBED_DIM == 1024


def test_siliconflow_embedding_batches_and_preserves_input_order() -> None:
    captured: dict = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=1, embedding=[0.3, 0.4]),
                SimpleNamespace(index=0, embedding=[0.1, 0.2]),
            ]
        )

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    embedding = SiliconFlowEmbedding(
        client=client,
        api_key=None,
        model_name="BAAI/bge-m3",
        dimension=2,
    )

    vectors = embedding._get_text_embeddings(["第一段", "第二段"])

    assert vectors == [[0.1, 0.2], [0.3, 0.4]]
    assert captured == {"model": "BAAI/bge-m3", "input": ["第一段", "第二段"]}


def test_siliconflow_embedding_requires_explicit_key() -> None:
    embedding = SiliconFlowEmbedding(
        api_key="",
        model_name="BAAI/bge-m3",
    )

    with pytest.raises(EmbeddingConfigurationError, match="SILICONFLOW_API_KEY"):
        embedding._get_query_embedding("登录会话有效期")


def test_siliconflow_embedding_uses_same_endpoint_for_query_and_documents() -> None:
    calls: list[list[str]] = []

    def create(**kwargs):
        calls.append(kwargs["input"])
        vector = [1.0, 2.0]
        return SimpleNamespace(
            data=[
                SimpleNamespace(index=index, embedding=vector)
                for index, _ in enumerate(kwargs["input"])
            ]
        )

    client = SimpleNamespace(embeddings=SimpleNamespace(create=create))
    embedding = SiliconFlowEmbedding(
        client=client,
        model_name="BAAI/bge-m3",
        dimension=2,
    )

    assert embedding._get_query_embedding("问题") == [1.0, 2.0]
    assert embedding._get_text_embedding("文档") == [1.0, 2.0]
    assert calls == [["问题"], ["文档"]]

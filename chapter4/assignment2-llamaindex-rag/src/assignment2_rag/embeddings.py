"""硅基流动 OpenAI-compatible Embedding：BAAI/bge-m3。"""

from __future__ import annotations

import asyncio
from typing import Any, List

from llama_index.core.base.embeddings.base import BaseEmbedding
from pydantic import PrivateAttr

from .config import EMBED_API_KEY, EMBED_BASE_URL, EMBED_DIM, EMBED_MODEL


class EmbeddingConfigurationError(RuntimeError):
    """Embedding 凭据或响应不满足运行要求。"""


class SiliconFlowEmbedding(BaseEmbedding):
    """通过 SiliconFlow `/embeddings` 编码查询和文档。

    BGE-M3 的查询与文档共用同一个 OpenAI-compatible embeddings 接口，
    不需要本地模型缓存，也不读取其他供应商的密钥。
    """

    _client: Any = PrivateAttr(default=None)
    _api_key: str | None = PrivateAttr(default=None)
    _dimension: int = PrivateAttr(default=EMBED_DIM)

    def __init__(
        self,
        *,
        client: Any | None = None,
        api_key: str | None = None,
        model_name: str | None = None,
        dimension: int = EMBED_DIM,
    ) -> None:
        super().__init__(model_name=model_name or EMBED_MODEL)
        self._client = client
        self._api_key = api_key
        self._dimension = dimension

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        key = self._api_key if self._api_key is not None else EMBED_API_KEY
        if not key:
            raise EmbeddingConfigurationError(
                "未配置 SILICONFLOW_API_KEY；请在当前终端临时 export 后运行，"
                "Codex 不会主动读取 .env 或其他项目密钥。"
            )
        from openai import OpenAI

        self._client = OpenAI(
            api_key=key,
            base_url=EMBED_BASE_URL,
            timeout=60,
            max_retries=2,
        )
        return self._client

    def validate_configuration(self) -> None:
        """在删除旧索引前确认凭据可用。"""
        self._get_client()

    def _embed(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        response = self._get_client().embeddings.create(
            model=self.model_name,
            input=texts,
        )
        items = sorted(response.data, key=lambda item: item.index)
        if len(items) != len(texts):
            raise EmbeddingConfigurationError(
                f"Embedding 数量不匹配：请求 {len(texts)} 条，返回 {len(items)} 条"
            )
        vectors = [[float(value) for value in item.embedding] for item in items]
        if any(len(vector) != self._dimension for vector in vectors):
            dimensions = sorted({len(vector) for vector in vectors})
            raise EmbeddingConfigurationError(
                f"Embedding 维度不符合预期：期望 {self._dimension}，实际 {dimensions}"
            )
        return vectors

    def _get_query_embedding(self, query: str) -> List[float]:
        return self._embed([query])[0]

    def _get_text_embedding(self, text: str) -> List[float]:
        return self._embed([text])[0]

    def _get_text_embeddings(self, texts: List[str]) -> List[List[float]]:
        return self._embed(texts)

    async def _aget_query_embedding(self, query: str) -> List[float]:
        return await asyncio.to_thread(self._get_query_embedding, query)

    async def _aget_text_embedding(self, text: str) -> List[float]:
        return await asyncio.to_thread(self._get_text_embedding, text)

    async def _aget_text_embeddings(self, texts: List[str]) -> List[List[float]]:
        return await asyncio.to_thread(self._get_text_embeddings, texts)

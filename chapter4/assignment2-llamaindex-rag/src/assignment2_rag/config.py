"""作业二的路径、模型和运行参数。

资料、索引和报告都相对项目根目录解析，避免把本机绝对路径写进产物。
"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CORPUS = ROOT / "corpus"
DEFAULT_STORE = ROOT / "artifacts" / "storage-v1"
DEFAULT_REPORT_DIR = ROOT / "artifacts" / "reports"

EMBED_PROVIDER = "siliconflow"
EMBED_MODEL = "BAAI/bge-m3"
EMBED_BASE_URL = os.getenv("SILICONFLOW_BASE_URL", "https://api.siliconflow.cn/v1")
EMBED_DIM = 1024
EMBED_API_KEY = os.getenv("SILICONFLOW_API_KEY")

LLM_MODEL = os.getenv("RAG_LLM_MODEL", "deepseek-ai/DeepSeek-V3")
LLM_BASE_URL = os.getenv("RAG_LLM_BASE_URL", "https://api.siliconflow.cn/v1")
LLM_API_KEY = os.getenv("RAG_LLM_API_KEY") or EMBED_API_KEY


def require_model_key() -> str:
    if not LLM_API_KEY:
        raise RuntimeError(
            "未配置真实模型密钥。请显式设置 SILICONFLOW_API_KEY；"
            "如需使用独立生成密钥，再设置 RAG_LLM_API_KEY。"
        )
    return LLM_API_KEY

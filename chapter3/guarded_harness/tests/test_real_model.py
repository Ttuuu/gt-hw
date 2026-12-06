from __future__ import annotations

import os

import pytest

from guarded_harness.model import build_model


@pytest.mark.skipif(
    not (os.getenv("GUARDED_HARNESS_MODEL_ID") and (os.getenv("GUARDED_HARNESS_API_KEY") or os.getenv("DEEPSEEK_API_KEY"))),
    reason="SKIPPED_NO_MODEL_KEY",
)
def test_openai_compatible_model_can_be_constructed():
    model = build_model("openai")
    assert model is not None

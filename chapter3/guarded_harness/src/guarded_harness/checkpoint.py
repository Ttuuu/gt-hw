from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

from .state_store import canonical_json, sha256_text
from .types import RunState


class CheckpointStore:
    SCHEMA_VERSION = 1

    def __init__(self, run_dir: str | Path):
        self.run_dir = Path(run_dir)
        self.directory = self.run_dir / "checkpoints"
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, state: RunState, memory_steps: list[dict[str, Any]]) -> Path:
        payload = {
            "schema_version": self.SCHEMA_VERSION,
            "run_id": state.run_id,
            "step": state.step,
            "state": state.to_dict(),
            "memory_steps": memory_steps,
        }
        payload["checksum"] = sha256_text(canonical_json(payload))
        path = self.directory / f"step-{state.step:04d}.json"
        _atomic_write(path, payload)
        _atomic_write(self.directory / "latest.json", payload)
        return path

    def load(self, run_id: str, step: int | None = None) -> dict[str, Any]:
        if step is None:
            candidates = sorted(self.directory.glob("step-*.json"))
            if not candidates:
                raise FileNotFoundError(f"No checkpoints for run {run_id}")
            path = candidates[-1]
        else:
            path = self.directory / f"step-{step:04d}.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("run_id") != run_id:
            return payload
        return payload

    def verify(self, payload: dict[str, Any]) -> bool:
        checksum = payload.get("checksum")
        if checksum is None:
            return False
        actual = dict(payload)
        actual.pop("checksum", None)
        return checksum == sha256_text(canonical_json(actual))

    def latest(self, run_id: str) -> dict[str, Any] | None:
        path = self.directory / "latest.json"
        if not path.exists():
            return None
        payload = self.load(run_id)
        return payload if self.verify(payload) else None


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        import os

        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, sort_keys=True, default=str)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_path, path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)

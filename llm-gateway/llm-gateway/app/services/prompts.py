"""Prompt Bundle 管理：名称 + 语义化版本 + 受限渲染 + 变量校验 + 版本 hash（PPT5 07 / PPT6 七节 / 1.4 章）。
含 SQLite 持久化 PromptRepository（参考 1-7：自动版本号 + activate 切换）。"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from typing import Any

import jsonschema

from ..core.errors import ErrorCode, GatewayError
from ..domain.model_profile import GenerationParams

_VAR_PATTERN = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


@dataclass
class PromptBundle:
    name: str
    version: str  # 语义化版本 1.0.0 / 1.1.0 / 2.0.0
    system_template: str
    input_schema: dict[str, Any] | None = None
    few_shot: list[dict[str, Any]] = field(default_factory=list)
    output_schema: dict[str, Any] | None = None
    tool_defs: list[dict[str, Any]] | None = None
    generation: GenerationParams | None = None
    context_budget: int | None = None
    changelog: str = ""
    status: str = "active"  # draft / active / archived

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "PromptBundle":
        gen = d.get("generation")
        return cls(
            name=d["name"],
            version=d["version"],
            system_template=d["system_template"],
            input_schema=d.get("input_schema"),
            few_shot=d.get("few_shot", []),
            output_schema=d.get("output_schema"),
            tool_defs=d.get("tool_defs"),
            generation=GenerationParams(**gen) if gen else None,
            context_budget=d.get("context_budget"),
            changelog=d.get("changelog", ""),
            status=d.get("status", "active"),
        )

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "version": self.version,
            "system_template": self.system_template,
            "input_schema": self.input_schema,
            "few_shot": self.few_shot,
            "output_schema": self.output_schema,
            "tool_defs": self.tool_defs,
            "generation": asdict(self.generation) if self.generation else None,
            "context_budget": self.context_budget,
            "changelog": self.changelog,
            "status": self.status,
        }
        return d


_PROMPT_SCHEMA = """
CREATE TABLE IF NOT EXISTS prompt_versions (
  name TEXT NOT NULL,
  version TEXT NOT NULL,
  system_template TEXT NOT NULL,
  input_schema TEXT,
  output_schema TEXT,
  few_shot TEXT,
  tool_defs TEXT,
  generation TEXT,
  context_budget INTEGER,
  changelog TEXT,
  status TEXT NOT NULL DEFAULT 'active',
  is_active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT,
  PRIMARY KEY (name, version)
);
CREATE INDEX IF NOT EXISTS idx_prompt_active ON prompt_versions(name, is_active);
"""


class PromptRepository:
    """SQLite 持久化 Prompt 版本（参考 1-7 的 PromptRepository：自动版本号 + activate 切换）。"""

    def __init__(self, path: str = ":memory:"):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        with self._lock:
            self._conn.executescript(_PROMPT_SCHEMA)
            self._conn.commit()

    def create_version(self, bundle: PromptBundle, activate: bool = True) -> PromptBundle:
        version = bundle.version or self._next_version(bundle.name)
        bundle = replace(bundle, version=version)
        with self._lock:
            if activate:
                self._conn.execute("UPDATE prompt_versions SET is_active = 0 WHERE name = ?", (bundle.name,))
            self._conn.execute(
                """INSERT INTO prompt_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(name, version) DO UPDATE SET
                     system_template=excluded.system_template, input_schema=excluded.input_schema,
                     output_schema=excluded.output_schema, few_shot=excluded.few_shot,
                     tool_defs=excluded.tool_defs, generation=excluded.generation,
                     context_budget=excluded.context_budget, changelog=excluded.changelog,
                     status=excluded.status, is_active=excluded.is_active, created_at=excluded.created_at""",
                self._row(bundle, activate),
            )
            self._conn.commit()
        return bundle

    def _next_version(self, name: str) -> str:
        row = self._conn.execute(
            "SELECT MAX(CAST(version AS INTEGER)) FROM prompt_versions WHERE name=?", (name,)
        ).fetchone()
        return str((row[0] or 0) + 1)

    def _row(self, bundle: PromptBundle, activate: bool) -> tuple:
        return (
            bundle.name, bundle.version, bundle.system_template,
            json.dumps(bundle.input_schema, ensure_ascii=False) if bundle.input_schema else None,
            json.dumps(bundle.output_schema, ensure_ascii=False) if bundle.output_schema else None,
            json.dumps(bundle.few_shot, ensure_ascii=False),
            json.dumps(bundle.tool_defs, ensure_ascii=False) if bundle.tool_defs else None,
            json.dumps(bundle.generation, ensure_ascii=False) if bundle.generation else None,
            bundle.context_budget, bundle.changelog, bundle.status,
            int(activate), datetime.now(timezone.utc).isoformat(),
        )

    def get(self, name: str, version: str | None = None) -> PromptBundle | None:
        if version is None:
            row = self._conn.execute(
                "SELECT * FROM prompt_versions WHERE name=? AND is_active=1 ORDER BY created_at DESC LIMIT 1",
                (name,),
            ).fetchone()
        else:
            row = self._conn.execute(
                "SELECT * FROM prompt_versions WHERE name=? AND version=?", (name, version)
            ).fetchone()
        if row is None:
            return None
        return self._parse(row)

    def list(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT name, version, status, is_active, created_at FROM prompt_versions ORDER BY name, created_at DESC"
        ).fetchall()
        return [
            {"name": r[0], "version": r[1], "status": r[2], "is_active": bool(r[3]), "created_at": r[4]}
            for r in rows
        ]

    def load_all(self) -> list[PromptBundle]:
        rows = self._conn.execute("SELECT * FROM prompt_versions").fetchall()
        return [self._parse(r) for r in rows]

    @staticmethod
    def _parse(row: sqlite3.Row | tuple) -> PromptBundle:
        if isinstance(row, sqlite3.Row):
            d = dict(row)
        else:
            cols = ["name", "version", "system_template", "input_schema", "output_schema", "few_shot",
                    "tool_defs", "generation", "context_budget", "changelog", "status", "is_active", "created_at"]
            d = dict(zip(cols, row))
        return PromptBundle(
            name=d["name"],
            version=d["version"],
            system_template=d["system_template"],
            input_schema=json.loads(d["input_schema"]) if d.get("input_schema") else None,
            output_schema=json.loads(d["output_schema"]) if d.get("output_schema") else None,
            few_shot=json.loads(d.get("few_shot") or "[]"),
            tool_defs=json.loads(d["tool_defs"]) if d.get("tool_defs") else None,
            generation=GenerationParams(**json.loads(d["generation"])) if d.get("generation") else None,
            context_budget=d.get("context_budget"),
            changelog=d.get("changelog", ""),
            status=d.get("status", "active"),
        )


@dataclass
class RenderedPrompt:
    system_prompt: str
    name: str
    version: str
    hash: str
    bundle: PromptBundle


class PromptBundleRegistry:
    def __init__(self):
        self._bundles: dict[str, dict[str, PromptBundle]] = {}

    def register(self, bundle: PromptBundle) -> None:
        self._bundles.setdefault(bundle.name, {})[bundle.version] = bundle

    def get(self, name: str, version: str | None = None) -> PromptBundle | None:
        versions = self._bundles.get(name)
        if not versions:
            return None
        if version:
            return versions.get(version)
        active = [b for b in versions.values() if b.status == "active"]
        return sorted(active, key=lambda b: b.version)[-1] if active else None

    def list_versions(self, name: str) -> list[str]:
        return sorted(self._bundles.get(name, {}).keys())


class PromptService:
    def __init__(self, registry: PromptBundleRegistry | None = None):
        self.registry = registry or PromptBundleRegistry()

    def render(self, name: str, version: str | None, variables: dict[str, Any]) -> RenderedPrompt:
        bundle = self.registry.get(name, version)
        if bundle is None:
            raise GatewayError(
                ErrorCode.UNKNOWN_PROMPT_TEMPLATE,
                f"prompt template not found: {name}@{version or 'active'}",
                http_status=404,
            )
        self._validate_variables(bundle, variables)
        system_prompt = self._render_template(bundle.system_template, variables)
        rendered = self._assemble(bundle, system_prompt)
        digest = hashlib.sha256(
            f"{bundle.name}@{bundle.version}|{rendered}".encode("utf-8")
        ).hexdigest()[:16]
        return RenderedPrompt(system_prompt=rendered, name=bundle.name, version=bundle.version, hash=digest, bundle=bundle)

    def _validate_variables(self, bundle: PromptBundle, variables: dict[str, Any]) -> None:
        if not bundle.input_schema:
            return
        try:
            jsonschema.validate(variables, bundle.input_schema)
        except jsonschema.ValidationError as e:
            path = ".".join(str(p) for p in e.path) or "(root)"
            if e.validator == "required":
                raise GatewayError(
                    ErrorCode.MISSING_PROMPT_VARIABLE,
                    f"missing prompt variable: {e.message}",
                    http_status=422,
                ) from e
            raise GatewayError(
                ErrorCode.MISSING_PROMPT_VARIABLE,
                f"invalid prompt variable at {path}: {e.message}",
                http_status=422,
            ) from e

    def _render_template(self, template: str, variables: dict[str, Any]) -> str:
        """受限渲染：仅 {{var}} 替换，无 eval/exec、无任意表达式（PPT6 七节：模板引擎沙箱化）。"""
        def repl(m: re.Match) -> str:
            name = m.group(1)
            if name not in variables:
                raise GatewayError(
                    ErrorCode.MISSING_PROMPT_VARIABLE,
                    f"missing prompt variable: {name}",
                    http_status=422,
                )
            return str(variables[name])

        return _VAR_PATTERN.sub(repl, template)

    def _assemble(self, bundle: PromptBundle, system_prompt: str) -> str:
        parts = [system_prompt]
        if bundle.few_shot:
            data = "\n".join(json.dumps(fs, ensure_ascii=False) for fs in bundle.few_shot)
            parts.append(f"\n<few_shot>\n{data}\n</few_shot>")
        if bundle.output_schema:
            parts.append(f"\n输出必须符合如下 JSON Schema：\n{json.dumps(bundle.output_schema, ensure_ascii=False)}")
        if bundle.tool_defs:
            parts.append(f"\n可用工具：\n{json.dumps(bundle.tool_defs, ensure_ascii=False)}")
        return "\n".join(parts)

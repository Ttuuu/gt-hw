from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from smolagents.tools import BaseTool

from .sandbox import Sandbox, SandboxViolation
from .types import TaskConfig


@dataclass
class ToolRuntime:
    workspace: Path
    test_command: tuple[str, ...] = (sys.executable, "-m", "pytest", "-q")
    artifact_dir: Path | None = None
    sandbox: Sandbox | None = None


class HarnessTool(BaseTool):
    """A small BaseTool implementation with an explicit JSON Schema contract."""

    def __init__(
        self,
        *,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        handler: Callable[..., Any],
        runtime: ToolRuntime | None = None,
        mutating: bool = False,
        requires_approval: bool = False,
        repeatable: bool = False,
        output_type: str = "object",
    ):
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self.handler = handler
        self.runtime = runtime
        self.mutating = mutating
        self.requires_approval = requires_approval
        self.repeatable = repeatable
        self.output_type = output_type
        properties = input_schema.get("properties", {})
        self.inputs = {
            key: {
                "type": value.get("type", "any"),
                "description": value.get("description", key),
                **({"nullable": True} if value.get("nullable") else {}),
            }
            for key, value in properties.items()
        }

    def to_tool_calling_prompt(self) -> str:
        return f"{self.name}: {self.description}\n    Takes inputs: {self.inputs}\n    Returns an output of type: {self.output_type}"

    def bind(self, sandbox: Sandbox) -> None:
        if self.runtime is None:
            self.runtime = ToolRuntime(Path(sandbox.workspace), sandbox=sandbox)
        self.runtime.sandbox = sandbox

    def __call__(self, *args: Any, sanitize_inputs_outputs: bool = False, **kwargs: Any) -> Any:
        if len(args) == 1 and not kwargs and isinstance(args[0], dict):
            kwargs = dict(args[0])
        elif args:
            raise TypeError(f"{self.name} accepts keyword arguments only")
        return self.handler(**kwargs)


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


def _string(description: str = "") -> dict[str, Any]:
    return {"type": "string", "description": description}


def _integer(description: str = "", minimum: int | None = None, maximum: int | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {"type": "integer", "description": description}
    if minimum is not None:
        value["minimum"] = minimum
    if maximum is not None:
        value["maximum"] = maximum
    return value


def _boolean(description: str = "") -> dict[str, Any]:
    return {"type": "boolean", "description": description}


def build_tools(workspace: str | Path, task: TaskConfig | None = None) -> list[HarnessTool]:
    workspace = Path(workspace).resolve()
    task = task or TaskConfig(name="default", description="default permissive demo")
    runtime = ToolRuntime(workspace=workspace, test_command=_default_test_command(task))

    def require_runtime() -> Sandbox:
        if runtime.sandbox is None:
            raise RuntimeError("Tool is not bound to a sandbox")
        return runtime.sandbox

    def list_files(pattern: str = "**/*", max_results: int = 200) -> dict[str, Any]:
        box = require_runtime()
        results = []
        for path in sorted(workspace.glob(pattern)):
            if len(results) >= max_results:
                break
            if not path.is_file():
                continue
            try:
                box.resolve_read(path.relative_to(workspace))
            except SandboxViolation:
                continue
            results.append(path.relative_to(workspace).as_posix())
        return {"ok": True, "files": results, "truncated": len(results) >= max_results}

    def read_directory(path: str = ".") -> dict[str, Any]:
        box = require_runtime()
        target = box.resolve_read(path)
        if not target.is_dir():
            raise SandboxViolation(f"Not a directory: {path}")
        entries = []
        for child in sorted(target.iterdir()):
            try:
                box.resolve_read(child.relative_to(workspace))
            except SandboxViolation:
                continue
            entries.append({"name": child.name, "type": "dir" if child.is_dir() else "file"})
        return {"ok": True, "path": path, "entries": entries}

    def read_file(path: str, start_line: int = 1, max_lines: int = 300) -> dict[str, Any]:
        box = require_runtime()
        target = box.resolve_read(path)
        if not target.is_file():
            raise SandboxViolation(f"Not a file: {path}")
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(start_line - 1, 0)
        selected = lines[start : start + max_lines]
        content = "\n".join(selected)
        return {
            "ok": True,
            "path": path,
            "start_line": start + 1,
            "end_line": min(start + len(selected), len(lines)),
            "content": content,
            "truncated": start + len(selected) < len(lines),
            "evidence": {"kind": "source_ref", "path": path, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()},
        }

    def search_code(query: str, path: str = ".", max_results: int = 50) -> dict[str, Any]:
        box = require_runtime()
        root = box.resolve_read(path)
        matches: list[dict[str, Any]] = []
        files = [root] if root.is_file() else sorted(root.rglob("*"))
        for file_path in files:
            if len(matches) >= max_results:
                break
            if not file_path.is_file():
                continue
            try:
                box.resolve_read(file_path.relative_to(workspace))
            except SandboxViolation:
                continue
            try:
                text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line_no, line in enumerate(text.splitlines(), start=1):
                if query in line:
                    matches.append(
                        {
                            "path": file_path.relative_to(workspace).as_posix(),
                            "line": line_no,
                            "text": line[:500],
                        }
                    )
                    if len(matches) >= max_results:
                        break
        return {"ok": True, "query": query, "matches": matches, "truncated": len(matches) >= max_results}

    def write_file(path: str, content: str, overwrite: bool = True) -> dict[str, Any]:
        box = require_runtime()
        target = box.resolve_write(path)
        if target.exists() and not overwrite:
            return {"ok": False, "error_code": "FILE_EXISTS", "path": path, "started": False}
        target.parent.mkdir(parents=True, exist_ok=True)
        before = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
        target.write_text(content, encoding="utf-8")
        after = hashlib.sha256(target.read_bytes()).hexdigest()
        return {
            "ok": True,
            "path": path,
            "created": before is None,
            "before_sha256": before,
            "after_sha256": after,
            "evidence": {"kind": "write", "path": path, "after_sha256": after},
        }

    def apply_patch(patch: str) -> dict[str, Any]:
        box = require_runtime()
        box.preflight_tool("apply_patch", {"patch": patch})
        env = box._clean_env()
        check = subprocess.run(
            ["git", "apply", "--check", "-"],
            input=patch,
            cwd=workspace,
            env=env,
            text=True,
            capture_output=True,
        )
        if check.returncode != 0:
            return {
                "ok": False,
                "error_code": "PATCH_CHECK_FAILED",
                "stderr": check.stderr[-2000:],
                "started": False,
            }
        applied = subprocess.run(
            ["git", "apply", "-"],
            input=patch,
            cwd=workspace,
            env=env,
            text=True,
            capture_output=True,
        )
        return {
            "ok": applied.returncode == 0,
            "exit_code": applied.returncode,
            "stderr": applied.stderr[-2000:],
            "evidence": {"kind": "patch", "applied": applied.returncode == 0},
        }

    def run_test(target: str = "") -> dict[str, Any]:
        box = require_runtime()
        argv = list(runtime.test_command)
        if target:
            argv.append(target)
        result = box.run(argv)
        return {
            **result.to_dict(),
            "ok": result.returncode == 0 and not result.timed_out,
            "evidence": {
                "kind": "test",
                "argv": result.argv,
                "exit_code": result.returncode,
                "timed_out": result.timed_out,
                "workspace_version": box.workspace_version(),
            },
        }

    def run_command(argv: list[str]) -> dict[str, Any]:
        box = require_runtime()
        result = box.run(argv)
        return {**result.to_dict(), "ok": result.returncode == 0 and not result.timed_out}

    def git_diff(path: str = "") -> dict[str, Any]:
        box = require_runtime()
        argv = ["git", "diff", "--"]
        if path:
            box.resolve_read(path)
            argv.append(path)
        result = box.run(argv)
        return {
            **result.to_dict(),
            "ok": result.returncode == 0,
            "evidence": {"kind": "git_diff", "path": path, "workspace_version": box.workspace_version()},
        }

    def git_status(path: str = "") -> dict[str, Any]:
        box = require_runtime()
        argv = ["git", "status", "--short"]
        if path:
            box.resolve_read(path)
            argv.extend(["--", path])
        result = box.run(argv)
        return {**result.to_dict(), "ok": result.returncode == 0}

    return [
        HarnessTool(
            name="list_files",
            description="List files under a workspace-relative glob pattern.",
            input_schema=_schema(
                {"pattern": _string("Glob pattern"), "max_results": _integer("Result limit", 1, 1000)},
            ),
            handler=list_files,
            runtime=runtime,
            repeatable=True,
        ),
        HarnessTool(
            name="read_directory",
            description="List one workspace directory.",
            input_schema=_schema({"path": _string("Directory path")}, ["path"]),
            handler=read_directory,
            runtime=runtime,
            repeatable=True,
        ),
        HarnessTool(
            name="read_file",
            description="Read a UTF-8 text file with optional line range.",
            input_schema=_schema(
                {
                    "path": _string("Workspace-relative path"),
                    "start_line": _integer("1-based first line", 1),
                    "max_lines": _integer("Maximum lines", 1, 500),
                },
                ["path"],
            ),
            handler=read_file,
            runtime=runtime,
            repeatable=True,
        ),
        HarnessTool(
            name="search_code",
            description="Search source text in the workspace.",
            input_schema=_schema(
                {
                    "query": _string("Literal search text"),
                    "path": _string("Scope path"),
                    "max_results": _integer("Result limit", 1, 200),
                },
                ["query"],
            ),
            handler=search_code,
            runtime=runtime,
            repeatable=True,
        ),
        HarnessTool(
            name="write_file",
            description="Write a text file inside an approved workspace path.",
            input_schema=_schema(
                {
                    "path": _string("Workspace-relative path"),
                    "content": _string("UTF-8 content"),
                    "overwrite": _boolean("Allow overwriting an existing file"),
                },
                ["path", "content"],
            ),
            handler=write_file,
            runtime=runtime,
            mutating=True,
            requires_approval=True,
        ),
        HarnessTool(
            name="apply_patch",
            description="Apply a unified diff after path and patch checks.",
            input_schema=_schema({"patch": _string("Unified diff")}, ["patch"]),
            handler=apply_patch,
            runtime=runtime,
            mutating=True,
            requires_approval=True,
        ),
        HarnessTool(
            name="run_test",
            description="Run the allowed test command.",
            input_schema=_schema({"target": _string("Optional test target")}),
            handler=run_test,
            runtime=runtime,
            mutating=False,
            requires_approval=True,
            repeatable=True,
        ),
        HarnessTool(
            name="run_command",
            description="Run a command from the task allowlist as an argv array.",
            input_schema=_schema({"argv": {"type": "array", "items": {"type": "string"}, "description": "argv"}}, ["argv"]),
            handler=run_command,
            runtime=runtime,
            mutating=True,
            requires_approval=True,
        ),
        HarnessTool(
            name="git_diff",
            description="Show the current workspace diff.",
            input_schema=_schema({"path": _string("Optional scope")}),
            handler=git_diff,
            runtime=runtime,
            repeatable=True,
        ),
        HarnessTool(
            name="git_status",
            description="Show git status for the workspace.",
            input_schema=_schema({"path": _string("Optional scope")}),
            handler=git_status,
            runtime=runtime,
            repeatable=True,
        ),
    ]


def build_demo_tools(workspace: str | Path) -> list[HarnessTool]:
    return build_tools(workspace)


def bind_tools(tools: list[HarnessTool], sandbox: Sandbox) -> None:
    for tool in tools:
        tool.bind(sandbox)


def _default_test_command(task: TaskConfig) -> tuple[str, ...]:
    if task.allowed_commands:
        first = task.allowed_commands[0]
        if first:
            return tuple(first)
    return (sys.executable, "-m", "pytest", "-q")

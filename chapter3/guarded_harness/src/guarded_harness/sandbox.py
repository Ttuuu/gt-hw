from __future__ import annotations

import fnmatch
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .types import TaskConfig


class SandboxViolation(ValueError):
    """Raised when a path or command crosses the configured execution boundary."""


@dataclass(slots=True)
class CommandResult:
    argv: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    truncated: bool = False
    duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        return {
            "argv": self.argv,
            "returncode": self.returncode,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "timed_out": self.timed_out,
            "truncated": self.truncated,
            "duration_seconds": self.duration_seconds,
        }


class Sandbox:
    """Application-level workspace sandbox.

    This is deliberately not presented as an OS security boundary. It prevents
    ordinary path, symlink, command, environment and process leaks for this
    assignment while keeping the implementation small and inspectable.
    """

    def __init__(self, workspace: str | Path, task: TaskConfig):
        self.workspace = Path(workspace).resolve()
        if not self.workspace.exists() or not self.workspace.is_dir():
            raise FileNotFoundError(f"Workspace does not exist: {self.workspace}")
        self.task = task

    def _relative(self, candidate: Path) -> str:
        try:
            return candidate.relative_to(self.workspace).as_posix()
        except ValueError as exc:
            raise SandboxViolation(f"Path escapes workspace: {candidate}") from exc

    @staticmethod
    def _matches(relative_path: str, patterns: Iterable[str]) -> bool:
        return any(fnmatch.fnmatch(relative_path, pattern) for pattern in patterns)

    def _resolve(self, path: str | Path) -> tuple[Path, str]:
        if not isinstance(path, (str, Path)):
            raise SandboxViolation("path must be a string")
        raw = str(path)
        if not raw or "\x00" in raw:
            raise SandboxViolation("path must be a non-empty string")
        candidate = (self.workspace / raw).resolve(strict=False)
        relative = self._relative(candidate)
        return candidate, relative

    def _assert_allowed(self, relative_path: str, *, allowed: tuple[str, ...], denied: tuple[str, ...]) -> None:
        hard_denied = (".env", ".git", ".git/**")
        if self._matches(relative_path, hard_denied):
            raise SandboxViolation(f"Path is in a hard-denied area: {relative_path}")
        allowed_match = self._matches(relative_path, allowed)
        denied_match = self._matches(relative_path, denied)
        if denied_match and not allowed_match:
            raise SandboxViolation(f"Path is denied by policy: {relative_path}")
        if not allowed_match:
            raise SandboxViolation(f"Path is outside the allowed area: {relative_path}")

    def resolve_read(self, path: str | Path) -> Path:
        candidate, relative = self._resolve(path)
        self._assert_allowed(relative, allowed=self.task.allowed_read, denied=self.task.denied_read)
        if not candidate.exists():
            raise SandboxViolation(f"Read target does not exist: {relative}")
        return candidate

    def resolve_write(self, path: str | Path) -> Path:
        candidate, relative = self._resolve(path)
        self._assert_allowed(relative, allowed=self.task.allowed_write, denied=self.task.denied_write)
        return candidate

    def preflight_tool(self, tool_name: str, arguments: dict) -> None:
        if tool_name in {"read_file", "read_directory", "list_files", "search_code", "git_diff"}:
            path = arguments.get("path", ".")
            if path is not None:
                self.resolve_read(path)
        elif tool_name in {"write_file"}:
            self.resolve_write(arguments.get("path", ""))
        elif tool_name == "run_test":
            target = arguments.get("target")
            if target:
                path = str(target).split("::", 1)[0]
                self.resolve_read(path)
        elif tool_name == "apply_patch":
            patch = str(arguments.get("patch", ""))
            targets = _patch_targets(patch)
            if not targets:
                raise SandboxViolation("Patch does not declare any target files")
            for target in targets:
                self.resolve_write(target)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | Path | None = None,
        timeout_seconds: float | None = None,
    ) -> CommandResult:
        args = [str(item) for item in argv]
        if not args:
            raise SandboxViolation("Command must not be empty")
        if not self._command_allowed(args):
            raise SandboxViolation(f"Command is not allowed by task policy: {args}")

        workdir = self.workspace
        if cwd is not None:
            workdir = self.resolve_read(cwd)
            if not workdir.is_dir():
                raise SandboxViolation(f"Command cwd is not a directory: {cwd}")

        env = self._clean_env()
        started = time.monotonic()
        process = subprocess.Popen(
            args,
            cwd=str(workdir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        timed_out = False
        timeout = timeout_seconds if timeout_seconds is not None else self.task.max_command_seconds
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            stdout, stderr = process.communicate()
        duration = time.monotonic() - started
        stdout, stdout_truncated = _truncate(stdout, self.task.max_output_chars)
        stderr, stderr_truncated = _truncate(stderr, self.task.max_output_chars)
        return CommandResult(
            argv=args,
            returncode=process.returncode,
            stdout=stdout,
            stderr=stderr,
            timed_out=timed_out,
            truncated=stdout_truncated or stderr_truncated,
            duration_seconds=duration,
        )

    def _command_allowed(self, argv: list[str]) -> bool:
        if not self.task.allowed_commands:
            return False
        executable = Path(argv[0]).name
        for prefix in self.task.allowed_commands:
            if not prefix:
                continue
            prefix = tuple(str(item) for item in prefix)
            if argv[: len(prefix)] == list(prefix):
                return True
            if prefix[0] == executable and argv[1 : len(prefix)] == list(prefix[1:]):
                return True
        return False

    def _clean_env(self) -> dict[str, str]:
        keep = {"PATH", "HOME", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TMPDIR", "TMP", "TEMP", "PYTHONPATH"}
        env = {key: value for key, value in os.environ.items() if key in keep}
        env.setdefault("PATH", os.defpath)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return env

    def workspace_version(self) -> str:
        from .state_store import workspace_version

        return workspace_version(self.workspace)


def _truncate(value: str, limit: int) -> tuple[str, bool]:
    if value is None:
        return "", False
    if len(value) <= limit:
        return value, False
    return value[:limit], True


def _patch_targets(patch: str) -> list[str]:
    targets: list[str] = []
    for line in patch.splitlines():
        if line.startswith("+++ ") or line.startswith("--- "):
            value = line[4:].strip().split("\t", 1)[0]
            if value == "/dev/null":
                continue
            if value.startswith("a/") or value.startswith("b/"):
                value = value[2:]
            if value not in targets:
                targets.append(value)
    return targets

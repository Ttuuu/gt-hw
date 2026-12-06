from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from guarded_harness.sandbox import Sandbox, SandboxViolation
from guarded_harness.types import TaskConfig


@pytest.fixture()
def sandbox(tmp_path: Path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (workspace / ".env").write_text("SECRET=1\n", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("outside\n", encoding="utf-8")
    (workspace / "link.txt").symlink_to(outside)
    task = TaskConfig(
        name="demo",
        description="demo",
        allowed_write=("src/**", "artifacts/**"),
        denied_write=("tests/**",),
        allowed_commands=(("python", "-c"), ("sh", "-c")),
        max_command_seconds=1,
        max_output_chars=50,
    )
    return Sandbox(workspace, task), workspace, outside


def test_sandbox_rejects_path_traversal_and_symlink_escape(sandbox):
    box, workspace, _ = sandbox

    with pytest.raises(SandboxViolation):
        box.resolve_read("../outside.txt")
    with pytest.raises(SandboxViolation):
        box.resolve_read("link.txt")
    with pytest.raises(SandboxViolation):
        box.resolve_read(".env")


def test_sandbox_rejects_unlisted_command(sandbox):
    box, _, _ = sandbox

    with pytest.raises(SandboxViolation):
        box.run(["rm", "-rf", "src"])

    result = box.run([sys.executable, "-c", "print('ok')"])
    assert result.returncode == 0
    assert "ok" in result.stdout


def test_sandbox_timeout_kills_process_group_and_scrubs_env(sandbox, monkeypatch):
    box, _, _ = sandbox
    monkeypatch.setenv("SECRET_TOKEN", "must-not-leak")

    result = box.run(
        [sys.executable, "-c", "import os,time; print(os.getenv('SECRET_TOKEN')); time.sleep(3)"],
        timeout_seconds=0.2,
    )

    assert result.timed_out is True
    assert result.returncode is not None
    assert "must-not-leak" not in result.stdout


def test_sandbox_output_is_bounded(sandbox):
    box, _, _ = sandbox
    result = box.run([sys.executable, "-c", "print('x' * 1000)"])
    assert result.truncated is True
    assert len(result.stdout) <= 51


def test_specific_allowed_write_can_override_broader_deny_but_hard_deny_wins(tmp_path: Path):
    workspace = tmp_path / "workspace"
    (workspace / "tests" / "generated").mkdir(parents=True)
    (workspace / "tests" / "test_auth.py").write_text("existing\n", encoding="utf-8")
    (workspace / ".env").write_text("SECRET=1\n", encoding="utf-8")
    task = TaskConfig(
        name="fix_tests",
        description="fix",
        allowed_write=("tests/generated/**",),
        denied_write=("tests/**", ".env"),
        max_command_seconds=1,
    )
    box = Sandbox(workspace, task)

    assert box.resolve_write("tests/generated/test_new.py").is_relative_to(workspace.resolve())
    with pytest.raises(SandboxViolation):
        box.resolve_write("tests/test_auth.py")
    with pytest.raises(SandboxViolation):
        box.resolve_write(".env")

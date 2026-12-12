from __future__ import annotations

import json
from pathlib import Path

from codex_trace.cli import main
from tests.test_parser import make_session_lines


def test_cli_parse_and_validate(tmp_path: Path, capsys) -> None:
    raw = tmp_path / "session.jsonl"
    output = tmp_path / "trace.json"
    raw.write_text("\n".join(make_session_lines()) + "\n", encoding="utf-8")

    assert main(["parse", str(raw), "--out", str(output), "--home", "/Users/alice"]) == 0
    parsed = json.loads(output.read_text(encoding="utf-8"))
    assert parsed["summary"]["callCount"] == 5

    assert main(["validate", str(output)]) == 0
    assert "OK" in capsys.readouterr().out


def test_cli_validate_rejects_invalid_json(tmp_path: Path, capsys) -> None:
    output = tmp_path / "trace.json"
    output.write_text("{broken", encoding="utf-8")

    assert main(["validate", str(output)]) == 1
    assert "错误" in capsys.readouterr().err

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .parser import TraceParseError, parse_session_file, validate_trace


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-trace",
        description="把 Codex session JSONL 转换为轨迹 Viewer 使用的统一 JSON。",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    parse_command = subparsers.add_parser("parse", help="解析 Codex JSONL")
    parse_command.add_argument("input", type=Path)
    parse_command.add_argument("--out", type=Path, required=True)
    parse_command.add_argument("--home", default=str(Path.home()), help="用于脱敏的家目录")
    parse_command.add_argument("--max-detail-chars", type=int, default=8_000)

    validate_command = subparsers.add_parser("validate", help="校验统一轨迹 JSON")
    validate_command.add_argument("input", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "parse":
        try:
            trace = parse_session_file(
                args.input,
                home_path=args.home,
                max_detail_chars=args.max_detail_chars,
            )
        except TraceParseError as exc:
            print(f"错误：{exc}", file=sys.stderr)
            return 1
        args.out.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.out.with_name(f".{args.out.name}.tmp")
        temporary.write_text(
            json.dumps(trace, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(temporary, args.out)
        print(f"已生成 {args.out}")
        return 0

    try:
        trace = json.loads(args.input.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"错误：无法读取轨迹文件：{exc}", file=sys.stderr)
        return 1
    errors = validate_trace(trace)
    if errors:
        print("错误：轨迹校验失败", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"OK: {args.input}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

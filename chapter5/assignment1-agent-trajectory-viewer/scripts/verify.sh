#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export UV_CACHE_DIR="${UV_CACHE_DIR:-$ROOT/.uv-cache}"

cd "$ROOT"
bash -n scripts/pull_latest_session.sh
uv run pytest -q
uv run codex-trace validate frontend/public/data/sample-trace.json

cd "$ROOT/frontend"
npm test
npm run build

echo "全部验证通过。"

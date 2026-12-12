from __future__ import annotations

import re
from pathlib import Path


_SECRET_PATTERNS = (
    re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s]+"),
    re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|token|secret|password)\s*[=:]\s*[\"']?)[^\s\"']+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{6,}\b"),
)
_TEMP_PATH_PATTERN = re.compile(
    r"(?:/private)?/var/folders/[^/\s]+/[^/\s]+/T/(codex-trace-sample\.[A-Za-z0-9]+)"
)


def redact_text(text: str, home_path: str | Path | None = None) -> str:
    """Remove common credentials and normalize the current home directory."""
    result = text
    if home_path:
        home = str(home_path).rstrip("/")
        if home:
            result = result.replace(home, "~")
    result = _TEMP_PATH_PATTERN.sub(r"$TMPDIR/\1", result)
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            result = pattern.sub(r"\1[REDACTED]", result)
        else:
            result = pattern.sub("[REDACTED]", result)
    return result

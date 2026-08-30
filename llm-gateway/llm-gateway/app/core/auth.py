"""API Key 鉴权：只保留短指纹，密钥不离开网关。"""
from __future__ import annotations

import hashlib

from .errors import ErrorCode, GatewayError


class AuthService:
    def __init__(self, api_keys: list[str] | None = None, enabled: bool = True):
        self.api_keys = set(api_keys or [])
        self.enabled = enabled

    def fingerprint(self, key: str) -> str:
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]

    def authenticate(self, key: str | None) -> str:
        if not self.enabled:
            return "anonymous"
        if not key:
            raise GatewayError(ErrorCode.AUTH_ERROR, "missing api key", http_status=401)
        if key not in self.api_keys:
            raise GatewayError(ErrorCode.AUTH_ERROR, "invalid api key", http_status=401)
        return self.fingerprint(key)

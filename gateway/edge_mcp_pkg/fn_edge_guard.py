"""Shared pure-stdlib ASGI edge guard, 0600 secret loader, and X-FN-Identity verifier.

Contract canonical mirror: mcp-edge/python/fn-edge-guard/src/fn_edge_guard/__init__.py.
Keep synced copies across downstream Python MCP upstreams byte-identical via
`mcp-edge/python/fn-edge-guard/scripts/verify-guard-sync.py`.
"""
from __future__ import annotations

import base64
from collections.abc import Awaitable, Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass, field
import hmac
import hashlib
import json
from pathlib import Path
import re
import time
from typing import Any

ASGIApp = Callable[[dict[str, Any], Callable[[], Awaitable[dict[str, Any]]], Callable[[dict[str, Any]], Awaitable[None]]], Awaitable[None]]

LOCAL_HOST_RE = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:\d+)?")
LOCAL_ORIGIN_RE = re.compile(r"https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?")
LOOPBACK_CLIENTS = frozenset({"127.0.0.1", "::1", "::ffff:127.0.0.1"})

_CURRENT_IDENTITY: ContextVar[dict[str, Any] | None] = ContextVar("fn_edge_identity", default=None)


class EdgeGuardError(Exception):
    """Structured error raised by EdgeGuard secret or identity verification."""

    def __init__(self, status_code: int, code: str, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(raw: str) -> bytes:
    pad = "=" * ((4 - (len(raw) % 4)) % 4)
    return base64.urlsafe_b64decode(raw + pad)


def get_fn_identity() -> dict[str, Any] | None:
    """Return verified X-FN-Identity claims for the current async request context."""
    return _CURRENT_IDENTITY.get()


def load_private_secret(
    path: Path,
    *,
    min_length: int = 16,
    pattern: str | None = None,
    enforce_0600: bool = True,
) -> str:
    """Read a secret/token file after verifying 0600 permissions and minimum entropy."""
    if not path.exists():
        raise ValueError(f"Secret file not found: {path.name}")
    if enforce_0600 and (path.stat().st_mode & 0o077):
        raise ValueError(f"Secret file must be mode 0600: {path.name}")
    val = path.read_text(encoding="utf-8", errors="replace").strip()
    if len(val) < min_length:
        raise ValueError(f"Secret file content too short (<{min_length} chars): {path.name}")
    if pattern is not None and not re.fullmatch(pattern, val):
        raise ValueError(f"Secret file content failed format policy: {path.name}")
    return val


def sign_fn_identity(claims: dict[str, Any], secret: str) -> str:
    """Sign an X-FN-Identity payload compatible with mcp-edge/src/identity.ts."""
    if not secret or len(secret) < 16:
        raise ValueError("Identity signing secret must be at least 16 characters")
    payload_b64 = _b64url_encode(json.dumps(claims, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    sig = hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_b64}.{_b64url_encode(sig)}"


def verify_fn_identity(
    header_value: str,
    secret: str,
    *,
    expected_audience: str | None = None,
    now_sec: int | None = None,
    clock_skew_sec: int = 5,
) -> dict[str, Any]:
    """Verify X-FN-Identity HMAC-SHA256 signature, required claims, and exp/iat bounds."""
    if not secret or len(secret) < 16:
        raise EdgeGuardError(401, "identity_key_unavailable", "Identity signing key missing")
    parts = header_value.strip().split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise EdgeGuardError(401, "invalid_identity_token", "Malformed X-FN-Identity token")

    payload_b64, sig_b64 = parts
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64.encode("utf-8"), expected_sig.encode("utf-8")):
        raise EdgeGuardError(401, "invalid_identity_token", "Invalid X-FN-Identity signature")

    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise EdgeGuardError(401, "invalid_identity_token", "Invalid X-FN-Identity JSON payload") from exc

    if (
        not isinstance(claims, dict)
        or isinstance(claims.get("v"), bool)
        or claims.get("v") != 1
        or claims.get("iss") != "mcp-edge"
    ):
        raise EdgeGuardError(401, "invalid_identity_token", "Unsupported X-FN-Identity version or issuer")
    for req_key in ("tenantId", "keyId", "subject", "requestId"):
        if not claims.get(req_key):
            raise EdgeGuardError(401, "invalid_identity_token", "Incomplete X-FN-Identity claims")

    now = int(time.time()) if now_sec is None else now_sec
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or now > exp + clock_skew_sec:
        raise EdgeGuardError(401, "invalid_identity_token", "Expired X-FN-Identity token")
    if not isinstance(iat, (int, float)) or isinstance(iat, bool) or iat > now + clock_skew_sec:
        raise EdgeGuardError(401, "invalid_identity_token", "X-FN-Identity issued in the future")
    if expected_audience and claims.get("aud") != expected_audience:
        raise EdgeGuardError(401, "invalid_identity_token", f"X-FN-Identity audience mismatch: expected {expected_audience}")
    return claims


def _default_error_body(status: int, code: str, message: str) -> dict[str, Any]:
    return {"error": code, "message": message}


@dataclass(frozen=True)
class EdgeGuardConfig:
    loopback_only: bool = True
    allow_testclient: bool = True
    allowed_hosts: frozenset[str] | None = None
    allowed_origins: frozenset[str] | None = None
    extra_allowed_origins: frozenset[str] = field(default_factory=frozenset)
    bearer_token: str | None = None
    authorize_request: Callable[[dict[str, Any], dict[str, str]], bool] | None = None
    exempt_auth_paths: frozenset[str] = field(default_factory=frozenset)
    health_responses: dict[str, bytes] = field(default_factory=dict)
    identity_secret: str | None = None
    identity_audience: str | None = None
    require_identity: bool = False
    identity_exempt_paths: frozenset[str] = field(default_factory=frozenset)
    max_body_bytes: int | None = None
    response_headers: tuple[tuple[bytes, bytes], ...] = (
        (b"cache-control", b"private, no-store"),
        (b"x-content-type-options", b"nosniff"),
    )
    error_formatter: Callable[[int, str, str], dict[str, Any]] = _default_error_body


def _scope_headers_dict(scope: dict[str, Any]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in scope.get("headers") or ():
        key = k.decode("latin-1").lower()
        val = v.decode("latin-1")
        out[key] = f"{out[key]}, {val}" if key in out else val
    return out


async def _send_json(
    send: Callable[[dict[str, Any]], Awaitable[None]],
    status: int,
    payload: dict[str, Any],
    extra_headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers: list[tuple[bytes, bytes]] = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    if extra_headers:
        headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class EdgeGuardMiddleware:
    """Zero-dependency ASGI 3.0 middleware enforcing Contract v0 transport, secret, and identity guards."""

    def __init__(self, app: ASGIApp, config: EdgeGuardConfig):
        if config.require_identity and not config.identity_secret:
            raise ValueError("require_identity=True requires identity_secret")
        self.app = app
        self.config = config
        self._allowed_hosts = frozenset(h.strip().lower() for h in config.allowed_hosts) if config.allowed_hosts is not None else None
        self._allowed_origins = frozenset(o.strip().lower() for o in config.allowed_origins) if config.allowed_origins is not None else None
        self._extra_allowed_origins = frozenset(o.strip().lower() for o in config.extra_allowed_origins)
        self._bearer_token_bytes = config.bearer_token.encode("utf-8") if config.bearer_token else None
        self._identity_enabled = bool(config.identity_secret or config.identity_audience or config.require_identity)

    async def __call__(self, scope: dict[str, Any], receive: Callable[[], Awaitable[dict[str, Any]]], send: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        cfg = self.config
        headers = _scope_headers_dict(scope)
        path = scope.get("path", "")
        method = scope.get("method", "GET")

        if cfg.loopback_only:
            client = scope.get("client")
            allowed_peers = LOOPBACK_CLIENTS | ({"testclient"} if cfg.allow_testclient else set())
            if client and client[0] not in allowed_peers:
                await _send_json(send, 403, cfg.error_formatter(403, "local_access_only", "仅允许本机回环访问"))
                return
            host = headers.get("host", "").strip().lower()
            host_ok = (host in self._allowed_hosts) if self._allowed_hosts is not None else bool(LOCAL_HOST_RE.fullmatch(host))
            if not host_ok:
                await _send_json(send, 403, cfg.error_formatter(403, "local_access_only", "仅允许本机 Host 访问"))
                return

        origin = headers.get("origin")
        if origin is not None:
            origin_norm = origin.strip().lower()
            origin_ok = origin_norm in self._extra_allowed_origins or (
                (origin_norm in self._allowed_origins) if self._allowed_origins is not None else bool(LOCAL_ORIGIN_RE.fullmatch(origin_norm))
            )
            if not origin_ok:
                await _send_json(send, 403, cfg.error_formatter(403, "origin_not_allowed", "请求 Origin 未获允许"))
                return

        auth_exempt = path in cfg.exempt_auth_paths
        if not auth_exempt and (self._bearer_token_bytes is not None or cfg.authorize_request is not None):
            authed = False
            if self._bearer_token_bytes is not None:
                scheme, sep, token = headers.get("authorization", "").strip().partition(" ")
                if sep and scheme.lower() == "bearer":
                    authed = hmac.compare_digest(token.strip().encode("utf-8", errors="replace"), self._bearer_token_bytes)
            if not authed and cfg.authorize_request is not None:
                authed = cfg.authorize_request(scope, headers)
            if not authed:
                await _send_json(
                    send,
                    401,
                    cfg.error_formatter(401, "authentication_required", "需要有效内部上游凭证"),
                    extra_headers=[(b"www-authenticate", b"Bearer")],
                )
                return

        if method == "GET" and path in cfg.health_responses:
            raw_health = cfg.health_responses[path]
            resp_headers = list(cfg.response_headers) + [
                (b"content-type", b"application/json; charset=utf-8"),
                (b"content-length", str(len(raw_health)).encode("ascii")),
            ]
            await send({"type": "http.response.start", "status": 200, "headers": resp_headers})
            await send({"type": "http.response.body", "body": raw_health})
            return

        identity_token: Token[dict[str, Any] | None] | None = None
        try:
            if self._identity_enabled and path not in cfg.identity_exempt_paths:
                raw_ident = headers.get("x-fn-identity", "").strip()
                if raw_ident:
                    try:
                        claims = verify_fn_identity(raw_ident, cfg.identity_secret or "", expected_audience=cfg.identity_audience)
                    except EdgeGuardError as exc:
                        await _send_json(send, exc.status_code, cfg.error_formatter(exc.status_code, exc.code, exc.message))
                        return
                    identity_token = _CURRENT_IDENTITY.set(claims)
                elif cfg.require_identity:
                    await _send_json(send, 401, cfg.error_formatter(401, "identity_required", "缺少 X-FN-Identity 内部身份头"))
                    return

            effective_receive = receive
            if cfg.max_body_bytes is not None and method in {"POST", "PUT", "PATCH"}:
                body = bytearray()
                while True:
                    event = await receive()
                    if event.get("type") == "http.disconnect":
                        return
                    body.extend(event.get("body", b""))
                    if len(body) > cfg.max_body_bytes:
                        await _send_json(
                            send,
                            413,
                            cfg.error_formatter(413, "body_too_large", f"请求体超过 {cfg.max_body_bytes} 字节上限"),
                        )
                        return
                    if not event.get("more_body"):
                        break

                delivered = False

                async def _replayed_receive() -> dict[str, Any]:
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": bytes(body), "more_body": False}
                    return await receive()

                effective_receive = _replayed_receive

            async def _guarded_send(event: dict[str, Any]) -> None:
                if event.get("type") == "http.response.start" and cfg.response_headers:
                    orig_headers = list(event.get("headers") or [])
                    existing = {k.lower() for k, _ in orig_headers}
                    extra = [pair for pair in cfg.response_headers if pair[0].lower() not in existing]
                    event = {**event, "headers": orig_headers + extra}
                await send(event)

            await self.app(scope, effective_receive, _guarded_send)
        finally:
            if identity_token is not None:
                _CURRENT_IDENTITY.reset(identity_token)

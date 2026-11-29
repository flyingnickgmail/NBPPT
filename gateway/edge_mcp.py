"""Thin Stateless Streamable HTTP MCP adapter for NB-PPT compliant with MCP-INTEGRATION-CONTRACT-v0.

Isolated from legacy ``gateway/main.py`` and ``gateway/mcp_server.py``. Default listener is
loopback-only ``127.0.0.1:18775``. Domain logic, engines, and shared ASGI edge guard live in
``gateway/edge_mcp_pkg/``.
"""
from __future__ import annotations

import json
import os
from contextlib import asynccontextmanager
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import ValidationError

from gateway.config import DEFAULT_DEMO_API_KEY
from gateway.edge_mcp_pkg.engines import RenderEngines, default_production_engines
from gateway.edge_mcp_pkg.fn_edge_guard import (
    EdgeGuardConfig,
    EdgeGuardError,
    EdgeGuardMiddleware,
    get_fn_identity,
    verify_fn_identity as _guard_verify_fn_identity,
)
from gateway.edge_mcp_pkg.runtime import (
    ARTIFACT_ID_RE,
    EdgeMcpConfig,
    EdgeMcpRuntime,
    JOB_ID_RE,
)
from gateway.edge_mcp_pkg.tools import (
    DECK_PREVIEW_HTML,
    EDGE_RESOURCES_MANIFEST,
    EDGE_TOOLS_MANIFEST,
    GetJobStatusArgs,
    ListTemplatesArgs,
    MAX_BODY_BYTES,
    MAX_CONTENT_CHARS,
    MotionVideoScene,
    PINNED_RESOURCES_DIGEST,
    PINNED_TOOLS_DIGEST,
    RenderDeckArgs,
    RenderInteractiveWebArgs,
    RenderMotionVideoArgs,
    SUPPORTED_PROTOCOL_VERSIONS,
    SubmitReportJobArgs,
    UI_DECK_URI,
    UI_MIME_TYPE,
    VISUAL_CATALOG,
    ValidateSpecArgs,
    compute_manifest_digests,
)
from tools.report_studio.evidence import EvidenceIssues

_ARTIFACT_MEDIA_TYPES = {
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".html": "text/html; charset=utf-8",
    ".png": "image/png",
    ".mp4": "video/mp4",
}

_RESPONSE_SECURITY_HEADERS = (
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"cache-control", b"no-store"),
)

__all__ = [
    "ARTIFACT_ID_RE",
    "DECK_PREVIEW_HTML",
    "EDGE_RESOURCES_MANIFEST",
    "EDGE_TOOLS_MANIFEST",
    "EdgeMcpConfig",
    "EdgeMcpRuntime",
    "GetJobStatusArgs",
    "JOB_ID_RE",
    "ListTemplatesArgs",
    "MAX_BODY_BYTES",
    "MAX_CONTENT_CHARS",
    "MotionVideoScene",
    "PINNED_RESOURCES_DIGEST",
    "PINNED_TOOLS_DIGEST",
    "RenderDeckArgs",
    "RenderEngines",
    "RenderInteractiveWebArgs",
    "RenderMotionVideoArgs",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "SubmitReportJobArgs",
    "UI_DECK_URI",
    "UI_MIME_TYPE",
    "VISUAL_CATALOG",
    "ValidateSpecArgs",
    "_ensure_safe_prod_config",
    "compute_manifest_digests",
    "create_edge_app",
    "default_production_engines",
    "verify_fn_identity",
]


def verify_fn_identity(
    header_value: str,
    secret: str,
    *,
    expected_audience: str = "nb-ppt-mcp",
    now_sec: Optional[int] = None,
    clock_skew_sec: int = 5,
) -> Dict[str, Any]:
    """Compatibility wrapper mapping EdgeGuardError to PermissionError."""
    try:
        return _guard_verify_fn_identity(
            header_value,
            secret,
            expected_audience=expected_audience,
            now_sec=now_sec,
            clock_skew_sec=clock_skew_sec,
        )
    except EdgeGuardError as exc:
        raise PermissionError(exc.message) from exc


def _rpc_error(rpc_id: Any, code: int, message: str, err_code: str, status_code: int = 200) -> JSONResponse:
    return JSONResponse(
        {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": code, "message": message, "data": {"code": err_code}},
        },
        status_code=status_code,
        headers={"Cache-Control": "no-store"},
    )


def _negotiate_protocol(requested: Any) -> str:
    if isinstance(requested, str) and requested in SUPPORTED_PROTOCOL_VERSIONS:
        return requested
    return SUPPORTED_PROTOCOL_VERSIONS[0]


def _guard_error_body(_status: int, code: str, message: str) -> Dict[str, Any]:
    mapped = "loopback_only" if code == "local_access_only" else "payload_too_large" if code == "body_too_large" else code
    return {"error": mapped, "message": message}


def _allow_probe_methods(scope: Dict[str, Any], _headers: Dict[str, str]) -> bool:
    return scope.get("path") == "/mcp" and scope.get("method") in {"GET", "DELETE"}


def create_edge_app(config: Optional[EdgeMcpConfig] = None, *, engines: Optional[RenderEngines] = None) -> FastAPI:
    """Create the Contract v0 FastAPI app wrapped in the shared fn_edge_guard ASGI boundary."""
    cfg = config or EdgeMcpConfig.from_env()
    runtime = EdgeMcpRuntime(cfg, engines=engines)

    @asynccontextmanager
    async def _lifespan(_: FastAPI):
        try:
            yield
        finally:
            await runtime.shutdown()

    app = FastAPI(title="NB-PPT MCP Edge Upstream", docs_url=None, redoc_url=None, lifespan=_lifespan)
    app.state.edge_config = cfg
    app.state.edge_runtime = runtime

    @app.get("/healthz")
    async def healthz() -> Dict[str, Any]:
        return {
            "status": "ok",
            "service": "nb-ppt-mcp",
            "version": "1.0.0",
            "stateless": True,
            "tools": len(EDGE_TOOLS_MANIFEST),
        }

    @app.get("/mcp")
    async def mcp_get() -> JSONResponse:
        return JSONResponse({"error": "method_not_allowed", "message": "无状态 Streamable HTTP 上游仅支持 POST/DELETE /mcp"}, status_code=405)

    @app.delete("/mcp")
    async def mcp_delete() -> Response:
        return Response(status_code=204)

    @app.post("/mcp")
    async def mcp_post(request: Request) -> Response:
        if not cfg.allow_anonymous and not cfg.upstream_token:
            return JSONResponse({"error": "upstream_token_not_configured"}, status_code=503, headers={"Cache-Control": "no-store"})

        try:
            envelope = json.loads((await request.body()).decode("utf-8"))
        except Exception:
            return _rpc_error(None, -32700, "请求体不是合法的 JSON-RPC 2.0 报文", "parse_error", status_code=400)
        if not isinstance(envelope, dict):
            return _rpc_error(None, -32600, "无效的 JSON-RPC 请求对象", "invalid_request", status_code=400)

        rpc_id = envelope.get("id")
        method = str(envelope.get("method") or "")
        params = envelope.get("params") or {}
        if not isinstance(params, dict):
            return _rpc_error(rpc_id, -32602, "params 必须为 JSON 对象", "invalid_params", status_code=400)

        claims = get_fn_identity()
        if request.headers.get("x-fn-identity") and claims is None:
            return JSONResponse({"error": "invalid_identity", "message": "未配置合法的 X-FN-Identity 验签密钥"}, status_code=401, headers={"Cache-Control": "no-store"})
        if claims is None:
            if method == "tools/call" and cfg.require_identity:
                return JSONResponse({"error": "identity_required", "message": "tools/call 必须携带有效 X-FN-Identity 签名头"}, status_code=401, headers={"Cache-Control": "no-store"})
            claims = {"tenantId": "direct-probe", "subject": "direct-probe", "keyId": "direct-probe"}

        if method.startswith("notifications/"):
            return Response(status_code=202)

        if method == "initialize":
            return JSONResponse({
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": _negotiate_protocol(params.get("protocolVersion")),
                    "capabilities": {"tools": {"listChanged": False}, "resources": {"subscribe": False, "listChanged": False}},
                    "serverInfo": {"name": "nb-ppt-mcp", "version": "1.0.0"},
                },
            })

        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {}})
        if method == "tools/list":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": EDGE_TOOLS_MANIFEST}})
        if method == "resources/list":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"resources": EDGE_RESOURCES_MANIFEST}})

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri != UI_DECK_URI:
                return _rpc_error(rpc_id, -32602, f"未知 UI 资源 URI: {uri}", "resource_not_found", status_code=200)
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {"contents": [{"uri": UI_DECK_URI, "mimeType": UI_MIME_TYPE, "text": DECK_PREVIEW_HTML}]}})

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _rpc_error(rpc_id, -32602, "tools/call.arguments 必须为 JSON 对象", "invalid_params", status_code=200)
            try:
                tool_res = await runtime.call_tool(tool_name, arguments, str(claims["tenantId"]))
            except KeyError:
                return _rpc_error(rpc_id, -32601, f"未注册工具: {tool_name}", "tool_not_found", status_code=200)
            except EvidenceIssues as exc:
                tool_res = {"content": [{"type": "text", "text": f"证据或引文校验未通过：{exc}"}], "structuredContent": {"valid": False, "error": "evidence_issues", "issues": exc.issues}, "isError": True}
            except ValidationError as exc:
                errs = [{"loc": ".".join(str(x) for x in e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()[:10]]
                tool_res = {"content": [{"type": "text", "text": f"输入字段校验失败：{errs}"}], "structuredContent": {"valid": False, "error": "validation_error", "errors": errs}, "isError": True}
            except Exception as exc:
                tool_res = {"content": [{"type": "text", "text": f"执行失败：{exc}"}], "structuredContent": {"valid": False, "error": type(exc).__name__, "message": str(exc)}, "isError": True}
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": tool_res})

        return _rpc_error(rpc_id, -32601, f"未知方法: {method}", "method_not_found", status_code=200)

    @app.get("/internal/artifacts/{artifact_id}")
    async def internal_artifact(artifact_id: str) -> Response:
        if not cfg.allow_anonymous and not cfg.upstream_token:
            raise HTTPException(503, "上游未配置鉴权密钥")
        if not ARTIFACT_ID_RE.fullmatch(artifact_id):
            raise HTTPException(400, "非法图件编号")
        target = runtime.resolve_artifact(artifact_id)
        if not target:
            raise HTTPException(404, "图件不存在")
        media_type = _ARTIFACT_MEDIA_TYPES.get(target.suffix.lower(), "application/octet-stream")
        return FileResponse(
            target,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{artifact_id}"', "Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
        )

    guard_cfg = EdgeGuardConfig(
        loopback_only=True,
        allow_testclient=True,
        bearer_token=None if cfg.allow_anonymous else (cfg.upstream_token or None),
        authorize_request=_allow_probe_methods if (not cfg.allow_anonymous and cfg.upstream_token) else None,
        exempt_auth_paths=frozenset({"/healthz"}),
        identity_exempt_paths=frozenset({"/healthz"}),
        identity_secret=cfg.identity_key or None,
        identity_audience=cfg.identity_audience,
        require_identity=False,
        max_body_bytes=MAX_BODY_BYTES,
        response_headers=_RESPONSE_SECURITY_HEADERS,
        error_formatter=_guard_error_body,
    )
    app.add_middleware(EdgeGuardMiddleware, config=guard_cfg)
    app.state.edge_guard_config = guard_cfg
    return app


def _ensure_safe_prod_config(cfg: EdgeMcpConfig, host: str) -> None:
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise SystemExit(f"Refusing to expose nb-ppt-mcp on non-loopback host: {host}")
    if not cfg.upstream_token or cfg.upstream_token == DEFAULT_DEMO_API_KEY:
        raise SystemExit("Refusing to start nb-ppt-mcp without a private NBPPT_EDGE_UPSTREAM_TOKEN(_FILE)")
    if cfg.require_identity and (not cfg.identity_key or len(cfg.identity_key) < 16):
        raise SystemExit("Refusing to start nb-ppt-mcp with NBPPT_EDGE_REQUIRE_IDENTITY=1 and invalid NBPPT_EDGE_IDENTITY_KEY(_FILE)")


if __name__ == "__main__":
    import uvicorn

    host = os.getenv("NBPPT_EDGE_HOST", "127.0.0.1").strip()
    port = int(os.getenv("NBPPT_EDGE_PORT", "18775"))
    cfg = EdgeMcpConfig.from_env()
    _ensure_safe_prod_config(cfg, host)
    uvicorn.run(create_edge_app(cfg), host=host, port=port)

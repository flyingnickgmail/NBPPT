"""Contract & isolation tests for NB-PPT MCP Edge Upstream (gateway.edge_mcp)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import time
from dataclasses import replace
from typing import Any, Dict

import httpx
import pytest
from PIL import Image

from gateway.edge_mcp import (
    DECK_PREVIEW_HTML,
    EDGE_RESOURCES_MANIFEST,
    EDGE_TOOLS_MANIFEST,
    EdgeMcpConfig,
    PINNED_RESOURCES_DIGEST,
    PINNED_TOOLS_DIGEST,
    UI_DECK_URI,
    _ensure_safe_prod_config,
    compute_manifest_digests,
    create_edge_app,
    default_production_engines,
)
from gateway.edge_mcp_pkg.runtime import _TenantRenderCache

UPSTREAM_TOKEN = "upstream-secret-token-" + "x" * 24
IDENTITY_SECRET = "edge-identity-signing-key-" + "y" * 24


def sign_test_identity(
    *,
    tenant_id: str = "t_demo",
    key_id: str = "k_01",
    subject: str = "analyst@demo.cn",
    package_id: str = "ppt",
    aud: str = "nb-ppt-mcp",
    secret: str = IDENTITY_SECRET,
    iat_offset: int = 0,
    exp_offset: int = 60,
    request_id: str = "req_test_001",
) -> str:
    now = int(time.time())
    claims = {
        "v": 1,
        "iss": "mcp-edge",
        "aud": aud,
        "tenantId": tenant_id,
        "keyId": key_id,
        "subject": subject,
        "packageId": package_id,
        "tier": "enterprise",
        "dataScope": {},
        "requestId": request_id,
        "iat": now + iat_offset,
        "exp": now + exp_offset,
    }
    payload_b64 = base64.urlsafe_b64encode(json.dumps(claims, separators=(",", ":")).encode("utf-8")).rstrip(b"=").decode("ascii")
    sig_b64 = base64.urlsafe_b64encode(
        hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    ).rstrip(b"=").decode("ascii")
    return f"{payload_b64}.{sig_b64}"


def _sample_grounded_spec() -> Dict[str, Any]:
    quote_s1 = "来源S1（2026-11-28）：试点门店次日预检率由8.1%提升至34.2%，有效服务163场，零车间延误。"
    quote_s2 = "来源S2（2026-11-28）：待续保客户962台，自费实收由979元增至3217元。"
    content = quote_s1 + "\n" + quote_s2
    return {
        "content": content,
        "template_id": "abu9-exec-report",
        "compact": True,
        "report": {
            "title": "试点门店到店运营简报",
            "title_lines": ["试点门店", "到店运营简报"],
            "subtitle": "两日实测跑通核心动作与自费结构改善",
            "summary": "试点门店次日预检率从8.1%提升至34.2%，有效服务163场，自费实收由979元增至3217元。",
            "metrics": [
                {"label": "次日预检率", "value": "34.2%", "quote": "次日预检率由8.1%提升至34.2%", "source_ids": ["S1"]},
                {"label": "自费实收", "value": "3217元", "quote": "自费实收由979元增至3217元", "source_ids": ["S2"]},
            ],
            "sections": [
                {
                    "label": "两日对比",
                    "title": "关键服务动作覆盖率较首日翻四倍以上",
                    "layout": "split",
                    "source_ids": ["S1"],
                    "paragraphs": ["试点次日预检率由8.1%提升至34.2%，服务台与车间衔接更加紧凑。"],
                    "bullets": ["次日有效服务163场。", "零车间延误收尾。"],
                    "visuals": [
                        {
                            "kind": "comparison",
                            "title": "首日与次日预检对比",
                            "unit": "%",
                            "before_label": "首日",
                            "after_label": "次日",
                            "source_ids": ["S1"],
                            "rows": [
                                {
                                    "label": "预检落地率",
                                    "before": {"label": "首日", "value": 8.1, "quote": quote_s1, "source_ids": ["S1"]},
                                    "after": {"label": "次日", "value": 34.2, "quote": quote_s1, "source_ids": ["S1"]},
                                }
                            ],
                        }
                    ],
                },
                {
                    "label": "产值改善",
                    "title": "自费与续保入口同步形成正向收益支撑",
                    "layout": "split",
                    "source_ids": ["S2"],
                    "paragraphs": ["单日自费实收由979元增至3217元，同时盘出962台待续保客户基盘。"],
                    "bullets": ["自费结构改善。", "续保窗口962台待激活。"],
                    "visuals": [
                        {
                            "kind": "bar",
                            "title": "自费实收金额对比",
                            "unit": "元",
                            "steps": [],
                            "source_ids": ["S2"],
                            "points": [
                                {"label": "首日自费", "value": 979, "quote": quote_s2, "source_ids": ["S2"]},
                                {"label": "次日自费", "value": 3217, "quote": quote_s2, "source_ids": ["S2"]},
                            ],
                        }
                    ],
                },
            ],
            "sources": [
                {"id": "S1", "label": "门店现场两天对比记录", "url": "", "date": "2026-11-28", "category": "实测", "version": "V1"},
                {"id": "S2", "label": "门店收现与续保盘点", "url": "", "date": "2026-11-28", "category": "账本", "version": "V1"},
            ],
        },
    }


def _client(app, base_url: str = "http://127.0.0.1:18775") -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base_url)


def _rpc(method: str, params: Dict[str, Any] | None = None, rpc_id: int = 1) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params or {}}


@pytest.fixture
def edge_app(tmp_path):
    cfg = EdgeMcpConfig(
        upstream_token=UPSTREAM_TOKEN,
        identity_key=IDENTITY_SECRET,
        require_identity=True,
        artifacts_dir=tmp_path / "artifacts",
        jobs_dir=tmp_path / "jobs",
    )
    return create_edge_app(cfg)


@pytest.fixture
def probe_app(tmp_path):
    cfg = EdgeMcpConfig(
        upstream_token=UPSTREAM_TOKEN,
        identity_key=IDENTITY_SECRET,
        require_identity=False,
        artifacts_dir=tmp_path / "artifacts_probe",
        jobs_dir=tmp_path / "jobs_probe",
    )
    return create_edge_app(cfg)


def test_protocol_handshake_and_loopback_guard(edge_app):
    async def check():
        async with _client(edge_app, "http://127.0.0.1:18775") as c:
            assert (await c.get("/healthz")).json()["service"] == "nb-ppt-mcp"
            assert (await c.get("/mcp")).status_code == 405
            assert (await c.delete("/mcp")).status_code == 204

            auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
            init_r = await c.post(
                "/mcp",
                headers=auth_h,
                json=_rpc("initialize", {"protocolVersion": "2026-07-28", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}),
            )
            assert init_r.status_code == 200
            assert init_r.json()["result"]["protocolVersion"] == "2026-07-28"
            assert init_r.json()["result"]["serverInfo"]["name"] == "nb-ppt-mcp"

            notif_r = await c.post("/mcp", headers=auth_h, json={"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}})
            assert notif_r.status_code == 202

            ping_r = await c.post("/mcp", headers=auth_h, json=_rpc("ping"))
            assert ping_r.status_code == 200 and ping_r.json()["result"] == {}

        async with _client(edge_app, "http://evil.example.com") as bad_host:
            assert (await bad_host.get("/healthz")).status_code == 403

    asyncio.run(check())


def test_auth_and_x_fn_identity_boundaries(edge_app):
    async def check():
        async with _client(edge_app) as c:
            # Missing / invalid upstream Bearer
            assert (await c.post("/mcp", json=_rpc("tools/list"))).status_code == 401
            assert (await c.post("/mcp", headers={"Authorization": "Bearer wrong"}, json=_rpc("tools/list"))).status_code == 401

            auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
            # tools/call requires X-FN-Identity when require_identity=True
            no_id = await c.post("/mcp", headers=auth_h, json=_rpc("tools/call", {"name": "nbppt_list_templates", "arguments": {}}))
            assert no_id.status_code == 401

            # Forged signature / wrong audience / expired token rejected
            bad_sig = sign_test_identity(secret="another-completely-wrong-secret-123")
            assert (await c.post("/mcp", headers={**auth_h, "X-FN-Identity": bad_sig}, json=_rpc("tools/list"))).status_code == 401

            bad_aud = sign_test_identity(aud="other-upstream")
            assert (await c.post("/mcp", headers={**auth_h, "X-FN-Identity": bad_aud}, json=_rpc("tools/list"))).status_code == 401

            expired = sign_test_identity(iat_offset=-120, exp_offset=-60)
            assert (await c.post("/mcp", headers={**auth_h, "X-FN-Identity": expired}, json=_rpc("tools/list"))).status_code == 401

            # Valid identity allows tools/call
            good_id = sign_test_identity()
            ok = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": good_id}, json=_rpc("tools/call", {"name": "nbppt_list_templates", "arguments": {}}))
            assert ok.status_code == 200
            assert ok.json()["result"]["isError"] is False

    asyncio.run(check())


def test_tools_and_resources_contract_manifest(edge_app):
    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
        async with _client(edge_app) as c:
            tl = (await c.post("/mcp", headers=auth_h, json=_rpc("tools/list"))).json()["result"]["tools"]
            assert tl == EDGE_TOOLS_MANIFEST
            assert len(tl) == 7
            for t in tl:
                assert t["name"].startswith("nbppt_")
                ann = t["annotations"]
                for k in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
                    assert k in ann and isinstance(ann[k], bool)

            rl = (await c.post("/mcp", headers=auth_h, json=_rpc("resources/list"))).json()["result"]["resources"]
            assert rl == EDGE_RESOURCES_MANIFEST

            rr = (await c.post("/mcp", headers=auth_h, json=_rpc("resources/read", {"uri": UI_DECK_URI}))).json()["result"]["contents"]
            assert len(rr) == 1
            assert rr[0]["mimeType"] == "text/html;profile=mcp-app"
            assert rr[0]["text"] == DECK_PREVIEW_HTML
            assert "127.0.0.1" not in rr[0]["text"]
            assert "/Users/" not in rr[0]["text"]

    asyncio.run(check())


def test_list_validate_render_cache_and_fidelity_parity(edge_app, probe_app):
    spec = _sample_grounded_spec()

    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
        id_a = sign_test_identity(tenant_id="t_alpha", request_id="req_1")
        id_b = sign_test_identity(tenant_id="t_beta", request_id="req_2")

        # 1. Templates catalog strips local filesystem paths
        async with _client(edge_app) as c:
            tpl_res = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_list_templates", "arguments": {}}))
            tpl_body = tpl_res.text
            assert "/Users/" not in tpl_body
            assert "127.0.0.1" not in tpl_body
            assert len(tpl_res.json()["result"]["structuredContent"]["visual_catalog"]) == 21

            # 2. Validate spec passes cleanly
            val_res = await c.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_a},
                json=_rpc("tools/call", {"name": "nbppt_validate_spec", "arguments": {"report": spec["report"], "content": spec["content"]}}),
            )
            assert val_res.json()["result"]["structuredContent"]["valid"] is True

            # Invalid quote rejected cleanly as MCP isError=True (not HTTP 500)
            bad_spec = json.loads(json.dumps(spec))
            bad_spec["report"]["metrics"][0]["quote"] = "完全不存在的原句"
            bad_res = await c.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_a},
                json=_rpc("tools/call", {"name": "nbppt_validate_spec", "arguments": {"report": bad_spec["report"], "content": spec["content"]}}),
            )
            assert bad_res.status_code == 200
            assert bad_res.json()["result"]["isError"] is True

            # 3. Render deck: first call bills 2 credits; repeat by SAME tenant returns cacheHit=True, 0 credits
            r1 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_deck", "arguments": spec}))
            res1 = r1.json()["result"]
            assert res1["isError"] is False
            assert res1["_meta"]["flyingnick.com/usage"]["cacheHit"] is False
            assert res1["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 2
            assert res1["structuredContent"]["audit"]["passed"] is True
            assert len(res1["_meta"]["flyingnick.com/artifacts"]) == 2
            assert all(a["sensitive"] is True for a in res1["_meta"]["flyingnick.com/artifacts"])
            assert UPSTREAM_TOKEN not in r1.text and "/Users/" not in r1.text and "127.0.0.1" not in r1.text

            r2 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_deck", "arguments": spec}))
            res2 = r2.json()["result"]
            assert res2["_meta"]["flyingnick.com/usage"]["cacheHit"] is True
            assert res2["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 0
            assert res2["structuredContent"]["pptx_artifact_id"] == res1["structuredContent"]["pptx_artifact_id"]

            # Different tenant first call gets cacheHit=False & identical artifact IDs
            r_b = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_b}, json=_rpc("tools/call", {"name": "nbppt_render_deck", "arguments": spec}))
            res_b = r_b.json()["result"]
            assert res_b == res1

            # 4. Internal artifact endpoint serves valid Bearer, blocks unauthorized & traversal
            pptx_id = res1["structuredContent"]["pptx_artifact_id"]
            html_id = res1["structuredContent"]["html_artifact_id"]
            assert (await c.get(f"/internal/artifacts/{pptx_id}")).status_code == 401
            assert (await c.get("/internal/artifacts/..%2Fetc%2Fpasswd", headers=auth_h)).status_code in (400, 404)

            dl_pptx = await c.get(f"/internal/artifacts/{pptx_id}", headers=auth_h)
            assert dl_pptx.status_code == 200
            assert dl_pptx.content[:2] == b"PK"
            assert f'filename="{pptx_id}"' in dl_pptx.headers.get("content-disposition", "")

            dl_html = await c.get(f"/internal/artifacts/{html_id}", headers=auth_h)
            assert dl_html.status_code == 200
            assert "<!doctype html>" in dl_html.text.lower()

        # 5. Direct probe (require_identity=False) matches Gateway tenant first-run byte-exact
        async with _client(probe_app) as cp:
            r_direct = await cp.post("/mcp", headers=auth_h, json=_rpc("tools/call", {"name": "nbppt_render_deck", "arguments": spec}))
            assert r_direct.json()["result"] == res1

    asyncio.run(check())


def test_async_job_and_tenant_isolation(edge_app):
    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
        id_a = sign_test_identity(tenant_id="tenant_one", request_id="r_one")
        id_b = sign_test_identity(tenant_id="tenant_two", request_id="r_two")

        async with _client(edge_app) as c:
            sub = await c.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_a},
                json=_rpc(
                    "tools/call",
                    {
                        "name": "nbppt_submit_report_job",
                        "arguments": {
                            "title": "租户A现场调研",
                            "content": "# 门店核查\n## 依据\n保留原文，完成首轮核对。",
                            "mode": "local",
                        },
                    },
                ),
            )
            sub_res = sub.json()["result"]
            assert sub_res["isError"] is False
            job_id = sub_res["structuredContent"]["job_id"]
            assert sub_res["structuredContent"]["state"] == "queued"

            await edge_app.state.edge_runtime.wait_for_job(job_id, timeout=8.0)
            st = await c.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_a},
                json=_rpc("tools/call", {"name": "nbppt_get_job_status", "arguments": {"job_id": job_id}}),
            )
            final_res = st.json()["result"]
            assert final_res["structuredContent"]["state"] == "completed"
            assert final_res["structuredContent"]["audit"]["passed"] is True
            assert len(final_res["_meta"]["flyingnick.com/artifacts"]) == 2

            # Tenant B must NOT see Tenant A's job
            cross = await c.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_b},
                json=_rpc("tools/call", {"name": "nbppt_get_job_status", "arguments": {"job_id": job_id}}),
            )
            assert cross.json()["result"]["isError"] is True
            assert cross.json()["result"]["structuredContent"]["error"] == "job_not_found"

        # Fail cleanly via explicit RenderEngines seam when AI CLI is unavailable
        no_ai_engines = replace(default_production_engines(), report_provider=lambda: None)
        no_ai_app = create_edge_app(edge_app.state.edge_config, engines=no_ai_engines)
        async with _client(no_ai_app) as c_no_ai:
            no_ai = await c_no_ai.post(
                "/mcp",
                headers={**auth_h, "X-FN-Identity": id_a},
                json=_rpc("tools/call", {"name": "nbppt_submit_report_job", "arguments": {"content": "# 测试", "mode": "ai"}}),
            )
            assert no_ai.json()["result"]["isError"] is True

    asyncio.run(check())


def test_interactive_web_and_motion_video_tools(edge_app):
    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}"}
        id_a = sign_test_identity(tenant_id="t_media", request_id="req_media_1")

        async with _client(edge_app) as c:
            # 1. One-click interactive web from raw Markdown (zero-model lossless mode)
            web_args = {
                "title": "新能源汽车 Q4 渠道升级方案",
                "content": "# 渠道升级\n## 核心结论\n一线城市置换率提升至 34.2%，重点加密核心商超体验店。\n- 动作一：保留原文事实，零幻觉渲染。\n- 动作二：支持演示、阅读与一页总览三态切换。",
                "template_id": "guizang-swiss-html",
            }
            w1 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_interactive_web", "arguments": web_args}))
            wr1 = w1.json()["result"]
            assert wr1["isError"] is False
            assert wr1["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 1
            assert wr1["_meta"]["flyingnick.com/usage"]["cacheHit"] is False
            web_id = wr1["structuredContent"]["html_artifact_id"]
            assert web_id.startswith("nbppt_web_") and web_id.endswith(".html")

            # Repeat call hits cache for 0 credits
            w2 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_interactive_web", "arguments": web_args}))
            assert w2.json()["result"]["_meta"]["flyingnick.com/usage"]["cacheHit"] is True
            assert w2.json()["result"]["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 0

            dl_web = await c.get(f"/internal/artifacts/{web_id}", headers=auth_h)
            assert dl_web.status_code == 200
            assert "<!doctype html>" in dl_web.text.lower()

            # 2. One-click deterministic procedural motion video (.mp4 + cover .png)
            vid_args = {
                "title_cn": "九寻 9X 智能汽车出海动效汇报",
                "video_scenes": [
                    {
                        "title_cn": "63 格区间洞察引擎",
                        "subtitle_cn": "从原始上险零售到反攻机会格自动推演",
                        "motion_template": "kinetic_network",
                        "duration_sec": 2,
                        "data_nodes_cn": ["口径校准", "63格扫描", "竞品拆解", "一键交付"],
                        "metric_highlight": "3.0x 提速",
                    }
                ],
            }
            v1 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_motion_video", "arguments": vid_args}))
            vr1 = v1.json()["result"]
            assert vr1["isError"] is False
            assert vr1["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 3
            assert vr1["_meta"]["flyingnick.com/usage"]["cacheHit"] is False
            mp4_id = vr1["structuredContent"]["mp4_artifact_id"]
            assert mp4_id.startswith("nbppt_video_") and mp4_id.endswith(".mp4")

            v2 = await c.post("/mcp", headers={**auth_h, "X-FN-Identity": id_a}, json=_rpc("tools/call", {"name": "nbppt_render_motion_video", "arguments": vid_args}))
            assert v2.json()["result"]["_meta"]["flyingnick.com/usage"]["cacheHit"] is True
            assert v2.json()["result"]["_meta"]["flyingnick.com/usage"]["suggestedCredits"] == 0

            dl_mp4 = await c.get(f"/internal/artifacts/{mp4_id}", headers=auth_h)
            assert dl_mp4.status_code == 200
            assert "video/mp4" in dl_mp4.headers.get("content-type", "")
            assert b"ftyp" in dl_mp4.content[:32]

    asyncio.run(check())


def test_prod_guard_refuses_public_host_or_missing_secrets():
    with pytest.raises(SystemExit):
        _ensure_safe_prod_config(EdgeMcpConfig(upstream_token="tok", identity_key="k" * 16), "0.0.0.0")
    with pytest.raises(SystemExit):
        _ensure_safe_prod_config(EdgeMcpConfig(upstream_token="", identity_key="k" * 16), "127.0.0.1")
    with pytest.raises(SystemExit):
        _ensure_safe_prod_config(EdgeMcpConfig(upstream_token="tok", identity_key="short", require_identity=True), "127.0.0.1")


def test_manifest_digests_match_mcp_edge_pin():
    tools_digest, resources_digest = compute_manifest_digests()
    assert tools_digest == PINNED_TOOLS_DIGEST == "9c5f8790aee8d91741933536b6136c284f1456b7e85a5c087de659a0de4b6a1c"
    assert resources_digest == PINNED_RESOURCES_DIGEST == "322def45b3da10aefbb2547010585c844040fcb43b9133a96e0be3248fcc95cf"


def test_origin_rejection_and_0600_secret_enforcement(edge_app, tmp_path, monkeypatch):
    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}", "Origin": "https://evil.example.com"}
        async with _client(edge_app, "http://127.0.0.1:18775") as c:
            r_bad = await c.post("/mcp", headers=auth_h, json=_rpc("tools/list"))
            assert r_bad.status_code == 403
            assert r_bad.json()["error"] == "origin_not_allowed"

            r_ok = await c.post("/mcp", headers={"Authorization": f"Bearer {UPSTREAM_TOKEN}", "Origin": "http://127.0.0.1:18775"}, json=_rpc("tools/list"))
            assert r_ok.status_code == 200
            assert r_ok.headers.get("x-content-type-options") == "nosniff"
            assert r_ok.headers.get("referrer-policy") == "no-referrer"

    asyncio.run(check())

    tok_file = tmp_path / "upstream.token"
    id_file = tmp_path / "identity.key"
    tok_file.write_text(UPSTREAM_TOKEN, encoding="utf-8")
    id_file.write_text(IDENTITY_SECRET, encoding="utf-8")
    os.chmod(tok_file, 0o644)
    os.chmod(id_file, 0o600)
    monkeypatch.setenv("NBPPT_EDGE_UPSTREAM_TOKEN_FILE", str(tok_file))
    monkeypatch.setenv("NBPPT_EDGE_IDENTITY_KEY_FILE", str(id_file))
    with pytest.raises(RuntimeError, match="0600"):
        EdgeMcpConfig.from_env()

    os.chmod(tok_file, 0o600)
    loaded = EdgeMcpConfig.from_env()
    assert loaded.upstream_token == UPSTREAM_TOKEN
    assert loaded.identity_key == IDENTITY_SECRET


def test_stub_engines_video_and_cache_lru(tmp_path):
    tiny_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 24

    def fake_synth(_spec: Dict[str, Any], out_mp4):
        out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
        return {"engine": "stub-video", "scene_count": 2, "total_frames_rendered": 40, "cover_bytes": tiny_png}

    engines = replace(
        default_production_engines(),
        export_pptx=lambda _data, **_kw: b"PK\x03\x04stub",
        audit_pptx=lambda _raw: {"slide_count": 3, "slides_with_titles": 3, "slides_with_notes": 3, "embedded_images": 0, "native_tables": 1, "passed": True},
        render_cover_png=lambda _raw, _scratch: tiny_png,
        synthesize_video=fake_synth,
    )
    cfg = EdgeMcpConfig(
        upstream_token=UPSTREAM_TOKEN,
        identity_key=IDENTITY_SECRET,
        require_identity=True,
        artifacts_dir=tmp_path / "stub_art",
        jobs_dir=tmp_path / "stub_jobs",
    )
    stub_app = create_edge_app(cfg, engines=engines)
    spec = _sample_grounded_spec()
    spec["include_cover_png"] = True

    async def check():
        auth_h = {"Authorization": f"Bearer {UPSTREAM_TOKEN}", "X-FN-Identity": sign_test_identity(tenant_id="t_stub")}
        async with _client(stub_app) as c:
            deck = await c.post("/mcp", headers=auth_h, json=_rpc("tools/call", {"name": "nbppt_render_deck", "arguments": spec}))
            res = deck.json()["result"]
            assert res["isError"] is False
            assert res["structuredContent"]["cover_png_artifact_id"].endswith(".png")
            assert len(res["_meta"]["flyingnick.com/artifacts"]) == 3

            vid = await c.post("/mcp", headers=auth_h, json=_rpc("tools/call", {"name": "nbppt_render_motion_video", "arguments": {"title_cn": "桩引擎测试视频"}}))
            vres = vid.json()["result"]
            assert vres["isError"] is False
            assert vres["structuredContent"]["cover_png_artifact_id"].endswith(".png")
            assert vres["structuredContent"]["mp4_bytes"] == 44

    asyncio.run(check())

    cache = _TenantRenderCache(max_tenants=2, max_hashes_per_tenant=2)
    assert cache.mark_and_check_hit("t1", "h1") is False
    assert cache.mark_and_check_hit("t1", "h2") is False
    assert cache.mark_and_check_hit("t1", "h3") is False  # evicts h1
    assert cache.mark_and_check_hit("t1", "h1") is False  # h1 was evicted
    assert cache.mark_and_check_hit("t1", "h3") is True   # h3 remains cached
    assert cache.mark_and_check_hit("t2", "x1") is False
    assert cache.mark_and_check_hit("t3", "y1") is False  # evicts least-recent tenant t1
    assert cache.mark_and_check_hit("t1", "h3") is False  # t1 was evicted


def test_case_insensitive_headers_and_identity_reject_on_all_non_exempt_routes(tmp_path):
    no_key_app = create_edge_app(
        EdgeMcpConfig(
            upstream_token=UPSTREAM_TOKEN,
            identity_key="",
            require_identity=False,
            artifacts_dir=tmp_path / "nokey_art",
            jobs_dir=tmp_path / "nokey_jobs",
        )
    )

    async def check():
        async with _client(no_key_app, "http://127.0.0.1:18775") as c:
            ok_case = await c.post(
                "/mcp",
                headers={"Host": "LOCALHOST:18775", "Authorization": f"bearer {UPSTREAM_TOKEN}"},
                json=_rpc("ping"),
            )
            assert ok_case.status_code == 200

            bad_art = await c.get(
                "/internal/artifacts/missing.pptx",
                headers={"Authorization": f"Bearer {UPSTREAM_TOKEN}", "X-FN-Identity": sign_test_identity()},
            )
            assert bad_art.status_code == 401

    asyncio.run(check())

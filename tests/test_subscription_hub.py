"""Offline tests for zero-API subscription routing, per-channel concurrency, asset hub, and prototype routes."""
import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from gateway import asset_hub, main, subscription_router
from gateway.billing_tcc import BillingManager
from tools.report_studio import generator

KEY_USER = "hub-test-user-" + "u" * 40


class DummyPlan(BaseModel):
    title: str
    score: int


def run(coro):
    return asyncio.run(coro)


def _make_fake_cli(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def test_detect_subscription_channels_no_secret_leak(tmp_path, monkeypatch):
    fake_home = tmp_path / "home"
    (fake_home / ".gemini").mkdir(parents=True)
    (fake_home / ".codex").mkdir(parents=True)
    (fake_home / ".codex" / "auth.json").write_text('{"tokens":{"access":"SECRET_SHOULD_NOT_LEAK"}}')
    (fake_home / ".claude").mkdir(parents=True)
    (fake_home / ".claude" / ".credentials.json").write_text('{"token":"SECRET_SHOULD_NOT_LEAK"}')
    (fake_home / ".cc-switch").mkdir(parents=True)
    conn = sqlite3.connect(str(fake_home / ".cc-switch" / "cc-switch.db"))
    conn.execute("CREATE TABLE providers (name TEXT, settings_config TEXT)")
    conn.execute(
        "INSERT INTO providers VALUES (?, ?)",
        ("Zhipu GLM", json.dumps({"env": {"ANTHROPIC_AUTH_TOKEN": "SECRET_SHOULD_NOT_LEAK", "ANTHROPIC_BASE_URL": "https://open.bigmodel.cn/api/anthropic"}})),
    )
    conn.commit()
    conn.close()

    monkeypatch.setattr(Path, "home", lambda: fake_home)
    monkeypatch.setenv("AGY_BIN", str(_make_fake_cli(tmp_path / "bin" / "agy")))
    monkeypatch.setenv("GEMINI_BIN", str(_make_fake_cli(tmp_path / "bin" / "gemini")))
    monkeypatch.setenv("CODEX_BIN", str(_make_fake_cli(tmp_path / "bin" / "codex")))
    monkeypatch.setenv("CLAUDE_BIN", str(_make_fake_cli(tmp_path / "bin" / "claude")))

    detected = subscription_router.detect_subscription_channels()
    serialized = json.dumps(detected, ensure_ascii=False)
    assert "SECRET_SHOULD_NOT_LEAK" not in serialized
    for key in ("agy", "gemini", "codex", "claude", "glm_coding"):
        assert detected[key]["available"] is True
        assert detected[key]["logged_in"] is True
        assert detected[key]["cost_mode"] == "subscription"


def test_role_routing_locks_slide_image_to_codex_and_falls_back():
    all_ready = {
        "agy": {"channel": "agy", "available": True, "logged_in": True},
        "gemini": {"channel": "gemini", "available": True, "logged_in": True},
        "codex": {"channel": "codex", "available": True, "logged_in": True},
        "claude": {"channel": "claude", "available": True, "logged_in": True},
    }
    assert subscription_router.select_channel("slide_image", detected=all_ready) == "codex"
    assert subscription_router.select_channel("framing", detected=all_ready) == "agy"
    assert subscription_router.select_channel("web_deliverable", detected=all_ready) == "agy"
    assert subscription_router.select_channel("vision_qa", detected=all_ready) == "agy"

    no_google = {
        **all_ready,
        "agy": {"channel": "agy", "available": False, "logged_in": False},
        "gemini": {"channel": "gemini", "available": False, "logged_in": False},
    }
    assert subscription_router.select_channel("framing", detected=no_google) == "codex"
    assert subscription_router.select_channel("web_deliverable", detected=no_google) == "claude"

    no_codex = {**all_ready, "codex": {"channel": "codex", "available": False, "logged_in": False}}
    with pytest.raises(RuntimeError, match="slide_image"):
        subscription_router.select_channel("slide_image", detected=no_codex)


def test_channel_pool_isolation_and_concurrency():
    async def scenario():
        pool = subscription_router.SubscriptionChannelPool(slot_overrides={"codex": 1, "agy": 1, "claude": 1})
        events = []
        codex_active_peak = 0
        codex_active_now = 0

        async def codex_job(name):
            nonlocal codex_active_peak, codex_active_now
            async with pool.acquire("codex"):
                codex_active_now += 1
                codex_active_peak = max(codex_active_peak, codex_active_now)
                events.append(f"{name}:start")
                await asyncio.sleep(0.08)
                events.append(f"{name}:end")
                codex_active_now -= 1

        async def agy_job():
            await asyncio.sleep(0.01)
            async with pool.acquire("agy"):
                events.append("agy:done")

        async def claude_job():
            await asyncio.sleep(0.01)
            async with pool.acquire("claude"):
                events.append("claude:done")

        await asyncio.gather(codex_job("c1"), codex_job("c2"), agy_job(), claude_job())
        assert codex_active_peak == 1
        # agy & claude must finish BEFORE c2 finishes (they do not wait behind codex)
        assert events.index("agy:done") < events.index("c2:end")
        assert events.index("claude:done") < events.index("c2:end")

    run(scenario())


def test_extract_json_payload_variants():
    bare = subscription_router.extract_json_payload('{"title":"A","score":90}', DummyPlan)
    assert bare == DummyPlan(title="A", score=90)

    fenced = subscription_router.extract_json_payload(
        json.dumps({"response": '说明如下：\n```json\n{"title":"B","score":88}\n```'}),
        DummyPlan,
    )
    assert fenced == DummyPlan(title="B", score=88)

    structured = subscription_router.extract_json_payload(
        json.dumps({"structured_output": {"title": "C", "score": 95}}),
        DummyPlan,
    )
    assert structured == DummyPlan(title="C", score=95)

    with pytest.raises(ValueError):
        subscription_router.extract_json_payload("not json at all", DummyPlan)


def test_invoke_structured_subscription_clis(tmp_path, monkeypatch):
    img = tmp_path / "slide_1.png"
    img.write_bytes(b"png")
    fake_agy = _make_fake_cli(tmp_path / "agy")
    fake_gemini = _make_fake_cli(tmp_path / "gemini")
    fake_codex = _make_fake_cli(tmp_path / "codex")

    monkeypatch.setattr(
        subscription_router,
        "detect_subscription_channels",
        lambda: {
            "agy": {"channel": "agy", "binary": str(fake_agy), "available": True, "logged_in": True, "slots": 1},
            "gemini": {"channel": "gemini", "binary": str(fake_gemini), "available": True, "logged_in": True, "slots": 1},
            "codex": {"channel": "codex", "binary": str(fake_codex), "available": True, "logged_in": True, "slots": 1},
        },
    )

    recorded_cmds = []

    class FakeProc:
        def __init__(self, cmd):
            self.pid = 999999
            self.returncode = 0
            self.cmd = cmd

        async def communicate(self, stdin_bytes):
            if "--output-last-message" in self.cmd:
                out_path = Path(self.cmd[self.cmd.index("--output-last-message") + 1])
                out_path.write_text('{"title":"CodexOK","score":99}', encoding="utf-8")
                return b"", b""
            return json.dumps({"response": '{"title":"CliOK","score":92}'}).encode("utf-8"), b""

    async def fake_exec(*cmd, **kwargs):
        recorded_cmds.append(list(cmd))
        return FakeProc(list(cmd))

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)

    async def scenario():
        res_agy = await subscription_router.invoke_structured_subscription(
            "analyze", DummyPlan, provider="agy", images=[img]
        )
        assert res_agy == DummyPlan(title="CliOK", score=92)
        assert "--json-schema" in recorded_cmds[-1]
        assert "--print" in recorded_cmds[-1]
        assert "--add-dir" in recorded_cmds[-1]

        res_gem = await subscription_router.invoke_structured_subscription("analyze", DummyPlan, provider="gemini")
        assert res_gem == DummyPlan(title="CliOK", score=92)
        assert "-o" in recorded_cmds[-1] and "json" in recorded_cmds[-1]

        res_codex = await subscription_router.invoke_structured_subscription(
            "draw", DummyPlan, provider="codex", images=[img]
        )
        assert res_codex == DummyPlan(title="CodexOK", score=99)
        assert "--output-schema" in recorded_cmds[-1]
        assert "--image" in recorded_cmds[-1]

        with pytest.raises(ValueError, match="图片不存在"):
            await subscription_router.invoke_structured_subscription("draw", DummyPlan, images=[tmp_path / "missing.png"])

    run(scenario())


def test_report_generator_provider_switch(monkeypatch):
    called = []

    async def fake_sub(prompt, model, **kwargs):
        called.append(kwargs.get("provider"))
        return DummyPlan(title="FromSub", score=100)

    monkeypatch.setattr(subscription_router, "invoke_structured_subscription", fake_sub)
    monkeypatch.setenv("REPORT_PROVIDER", "agy")
    res = run(generator.invoke("hello", DummyPlan, 30))
    assert res == DummyPlan(title="FromSub", score=100)
    assert called == ["agy"]

    monkeypatch.setenv("REPORT_PROVIDER", "codex")
    monkeypatch.setattr(generator.shutil, "which", lambda _: None)
    with pytest.raises(Exception) as exc_info:
        run(generator.invoke("hello", DummyPlan, 30))
    assert "Codex" in str(exc_info.value)


def test_asset_hub_sanitizes_host_paths_and_loads_custom_packs(tmp_path, monkeypatch):
    assets_dir = tmp_path / "assets"
    tpl_dir = assets_dir / "templates" / "demo-pack"
    tpl_dir.mkdir(parents=True)
    (tpl_dir / "manifest.json").write_text(
        json.dumps(
            {
                "id": "demo-pack",
                "name": "自定义演示母版",
                "palette": {"bg": "#FAF9F5", "primary": "#1D4ED8", "accent": "#242522", "text": "#111827"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    skill_dir = assets_dir / "skills" / "custom-consulting"
    skill_dir.mkdir(parents=True)
    (skill_dir / "manifest.json").write_text(
        json.dumps({"id": "custom-consulting", "name": "定制咨询技能"}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setenv("NBPPT_ASSETS_DIR", str(assets_dir))

    templates = asset_hub.list_template_packs()
    serialized_tpl = json.dumps(templates, ensure_ascii=False)
    assert "/Users/flyignick" not in serialized_tpl
    assert all("real_pptx_path" not in t for t in templates)
    custom_tpl = next(t for t in templates if t["id"] == "demo-pack")
    assert custom_tpl["theme_tokens"]["primary"] == "#1D4ED8"
    assert "interactive_web" in custom_tpl["deliverable_modes"]

    skills = asset_hub.list_skill_packages()
    assert any(s["id"] == "custom-consulting" and s["origin_type"] == "custom_pack" for s in skills)
    gorden = next(s for s in skills if s["id"] == "gorden-ppt-skill")
    assert gorden["installed"] is False
    assert gorden["status"] == "missing_link"


def test_gateway_prototype_and_hub_routes(tmp_path, monkeypatch):
    monkeypatch.delenv("NBPPT_ADMIN_API_KEY", raising=False)
    mgr = BillingManager(str(tmp_path / "hub.db"), tmp_path / "jobs")
    run(mgr.initialize())
    with sqlite3.connect(mgr.db_path) as db:
        db.execute("INSERT INTO users(id,phone_or_email,tier,credits_available,created_at) VALUES (?,?,?,?,?)", ("u1", "u1", "studio", 1000, "now"))
        db.execute("INSERT INTO mcp_api_keys(api_key,user_id,created_at) VALUES (?,?,?)", (KEY_USER, "u1", "now"))
    monkeypatch.setattr(main, "billing", mgr)

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://testserver") as c:
            proto = await c.get("/prototype")
            assert proto.status_code == 200
            assert "NBPPT · 知识技能中台" in proto.text

            assert (await c.get("/api/hub/subscriptions")).status_code == 401
            assert (await c.get("/api/hub/assets")).status_code == 401

            headers = {"Authorization": f"Bearer {KEY_USER}"}
            subs = await c.get("/api/hub/subscriptions", headers=headers)
            assert subs.status_code == 200
            sub_data = subs.json()
            assert sub_data["cost_mode"] == "subscription_only"
            assert sub_data["estimated_api_cost_usd"] == 0.0
            assert "codex" in sub_data["channels"] and "agy" in sub_data["channels"]

            assets = await c.get("/api/hub/assets", headers=headers)
            assert assets.status_code == 200
            assets_data = assets.json()
            assert "/Users/flyignick" not in assets.text
            assert len(assets_data["skills"]) >= 4
            assert len(assets_data["templates"]) >= 4

    run(check())

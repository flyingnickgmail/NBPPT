"""Full-stack integration tests for unified Skill Hub, multi-subscription reports, brand propagation, coproduce, and WeChat read-only shortlinks."""
import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from gateway import main, report_shares, reports
from gateway.billing_tcc import BillingManager
from tools.report_studio.models import ExportInput

KEY_A = "hub-fs-a-" + "a" * 40
KEY_B = "hub-fs-b-" + "b" * 40
HEADERS_A = {"Authorization": "Bearer " + KEY_A}
HEADERS_B = {"Authorization": "Bearer " + KEY_B}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def env_setup(tmp_path, monkeypatch):
    monkeypatch.delenv("NBPPT_ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("NBPPT_SHARE_SECRET", "test-share-hmac-secret-2026")
    manager = BillingManager(str(tmp_path / "platform.db"), tmp_path / "media")
    run(manager.initialize())
    with sqlite3.connect(manager.db_path) as db:
        for user, key in (("alice", KEY_A), ("bob", KEY_B)):
            db.execute(
                "INSERT INTO users(id,phone_or_email,tier,credits_available,created_at) VALUES (?,?,?,?,?)",
                (user, user, "studio", 2000, "now"),
            )
            db.execute(
                "INSERT INTO mcp_api_keys(api_key,user_id,created_at) VALUES (?,?,?)",
                (key, user, "now"),
            )
    ws = reports.ReportWorkspace(tmp_path / "reports")
    shares = report_shares.ShareStore(tmp_path / "report_shares")
    monkeypatch.setattr(main, "billing", manager)
    monkeypatch.setattr(reports, "workspace", ws)
    monkeypatch.setattr(main, "report_workspace", ws)
    monkeypatch.setattr(reports, "share_store", shares)
    return ws, shares


def _client():
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app),
        base_url="https://testserver",
        headers=HEADERS_A,
    )


def test_brands_and_frontend_entrypoints_wired(env_setup):
    async def check():
        async with _client() as c:
            assert (await c.get("/api/reports/brands", headers={"Authorization": ""})).status_code == 401
            r = await c.get("/api/reports/brands")
            assert r.status_code == 200
            ids = [b["id"] for b in r.json()["brands"]]
            assert "" in ids and "yonyou-ci-bg" in ids

            home = await c.get("/")
            assert home.status_code == 200
            for needle in (
                'href="/reports"',
                "/api/hub/subscriptions",
                "/api/hub/assets",
                "/api/hub/coproduce",
                "hubShareModal",
                "coProduceHtmlCheck",
            ):
                assert needle in home.text

            rep_ui = await c.get("/reports")
            assert rep_ui.status_code == 200
            for needle in ('id="brand"', 'id="share-report"', 'id="share-dialog"'):
                assert needle in rep_ui.text

    run(check())


def test_multi_subscription_provider_fallback_and_brand_propagation(env_setup, monkeypatch):
    ws, _ = env_setup
    sample = json.loads((reports.STATIC.parent / "sample.json").read_text())

    # Simulate host where codex is absent and only agy is installed
    monkeypatch.delenv("REPORT_PROVIDER", raising=False)
    monkeypatch.setattr(reports.shutil, "which", lambda name: "/usr/local/bin/agy" if name == "agy" else None)

    async def fake_ai_report(content, title):
        return ExportInput.model_validate(sample).report

    async def fake_noop(report, content):
        return report

    monkeypatch.setattr(reports, "ai_report", fake_ai_report)
    monkeypatch.setattr(reports, "design_reading", fake_noop)
    monkeypatch.setattr(reports, "design_editorial", fake_noop)

    async def check():
        async with _client() as c:
            health = (await c.get("/api/reports/health")).json()
            assert health["codex_installed"] is False
            assert health["provider"] == "agy"
            assert health["ai_ready"] is True

            started = await c.post(
                "/api/reports/generate",
                json={
                    "content": sample["content"],
                    "title": "品牌定制与多订阅校验",
                    "mode": "ai",
                    "brand_id": "yonyou-ci-bg",
                },
            )
            assert started.status_code == 202
            key = started.json()["id"]
            await asyncio.gather(*list(ws.tasks.values()))

            saved = (await c.get(f"/api/reports/jobs/{key}/result")).json()
            assert saved["brand_id"] == "yonyou-ci-bg"

            dl = await c.get(f"/api/reports/jobs/{key}/download")
            assert dl.status_code == 200
            assert "#0052D9" in dl.text
            assert "ReportPresentation" in dl.text

    run(check())


def test_coproduce_endpoint_creates_html_job_with_inherited_brand(env_setup):
    ws, _ = env_setup

    async def check():
        async with _client() as c:
            assert (await c.post("/api/hub/coproduce", json={"content": "原文"}, headers={"Authorization": ""})).status_code == 401
            resp = await c.post(
                "/api/hub/coproduce",
                json={
                    "content": "# 试点诊断\n工位利用率 61.4%，漏损 40 万元。",
                    "template_id": "yonyou-ci-bg",
                    "report_mode": "local",
                    "produce_html": True,
                    "produce_ppt": False,
                },
            )
            assert resp.status_code == 202
            body = resp.json()
            job_id = body["html_job"]["id"]
            await asyncio.gather(*list(ws.tasks.values()))
            saved = (await c.get(f"/api/reports/jobs/{job_id}/result")).json()
            assert saved["brand_id"] == "yonyou-ci-bg"

    run(check())


def test_wechat_readonly_shortlink_full_lifecycle(env_setup):
    ws, shares = env_setup

    async def check():
        async with _client() as c:
            started = await c.post(
                "/api/reports/generate",
                json={
                    "content": "# 经营复盘\n单车产值基准 2000 元。",
                    "title": "经管只读短链报告",
                    "mode": "local",
                    "brand_id": "yonyou-ci-bg",
                },
            )
            key = started.json()["id"]
            await asyncio.gather(*list(ws.tasks.values()))

            # 1. Public share (no passcode)
            created = await c.post(f"/api/reports/jobs/{key}/share", json={"ttl_hours": 24, "passcode": ""})
            assert created.status_code == 200
            s_open = created.json()
            assert s_open["has_passcode"] is False

            # Non-owner cannot view list or revoke
            assert (await c.get(f"/api/reports/jobs/{key}/shares", headers=HEADERS_B)).status_code == 404
            assert (await c.delete(f"/api/reports/shares/{s_open['token']}", headers=HEADERS_B)).status_code == 404

            # Unauthenticated WeChat viewer gets standalone HTML with strict CSP
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="https://testserver") as pub:
                view = await pub.get(s_open["share_url"])
                assert view.status_code == 200
                assert "经管只读短链报告" in view.text
                assert "全屏路演" in view.text
                assert "window.ReportStudioConfig={apiBase:" not in view.text
                assert "connect-src 'none'" in view.headers["content-security-policy"]
                assert "frame-ancestors 'none'" in view.headers["content-security-policy"]

                listed = (await c.get(f"/api/reports/jobs/{key}/shares")).json()["items"]
                assert any(x["token"] == s_open["token"] and x["views"] == 1 for x in listed)

                # 2. Passcode-locked share
                locked_resp = await c.post(f"/api/reports/jobs/{key}/share", json={"ttl_hours": 24, "passcode": "nb8899"})
                assert locked_resp.status_code == 200
                s_lock = locked_resp.json()
                assert s_lock["has_passcode"] is True

                gate = await pub.get(s_lock["share_url"])
                assert gate.status_code == 200
                assert "访问口令" in gate.text
                assert "single-file" not in gate.text and "单车产值基准 2000 元" not in gate.text

                bad = await pub.post(f"{s_lock['share_url']}/verify", data={"passcode": "wrong"})
                assert bad.status_code == 403
                assert "访问口令不正确" in bad.text

                good = await pub.post(f"{s_lock['share_url']}/verify", data={"passcode": "nb8899"}, follow_redirects=False)
                assert good.status_code == 303
                unlocked = await pub.get(s_lock["share_url"])
                assert unlocked.status_code == 200
                assert "单车产值基准 2000 元" in unlocked.text

                # 3. Expired share returns 410
                rec = shares.get_share(s_open["token"])
                rec["expires_at"] = time.time() - 10
                shares._atomic_write(shares._safe_path(s_open["token"]), rec)
                assert (await pub.get(s_open["share_url"])).status_code == 410

                # 4. Revoke returns 410 for both GET and verify POST
                rev = await c.delete(f"/api/reports/shares/{s_lock['token']}")
                assert rev.status_code == 200 and rev.json()["revoked"] is True
                assert (await pub.get(s_lock["share_url"])).status_code == 410
                assert (await pub.post(f"{s_lock['share_url']}/verify", data={"passcode": "nb8899"})).status_code == 410

                # 5. Tampered underlying report fails closed with 410 on active share
                s_tamper = (await c.post(f"/api/reports/jobs/{key}/share", json={"ttl_hours": 24, "passcode": ""})).json()
                rpath = ws.folder(key) / "report.json"
                rpath.write_text(rpath.read_text() + " ")
                assert (await pub.get(s_tamper["share_url"])).status_code == 410

    run(check())


def test_planner_prompt_includes_consulting_visual_kinds():
    prompt = (reports.STATIC.parent / "planner_prompt.txt").read_text(encoding="utf-8")
    for kind in ("concentration", "cohort", "scenario_range", "measured_flow", "scenario_calculator"):
        assert kind in prompt

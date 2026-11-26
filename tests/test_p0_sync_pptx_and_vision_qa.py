"""P0 Upgrade Tests: Single-Source Dual Output (Report -> PPTX & Spec) + Vision QA & Repair Loop."""
from __future__ import annotations

import asyncio
import json
import pathlib
import re
import sqlite3
from typing import Any, Dict, List

import httpx
import pytest
from PIL import Image, ImageDraw

from gateway import main, report_shares, reports
from gateway.billing_tcc import BillingManager
import gateway.subscription_router as sub_router
from tools.report_studio import app as studio_app
from tools.report_studio.models import ExportInput
from tools.report_studio.pptx_exporter import audit_pptx_bytes, export_pptx_bytes, report_to_slide_spec
from worker import visual_qa, worker_api

KEY_A = "p0-test-a-" + "a" * 40
KEY_B = "p0-test-b-" + "b" * 40
HEADERS_A = {"Authorization": "Bearer " + KEY_A}
HEADERS_B = {"Authorization": "Bearer " + KEY_B}


def run(coro):
    return asyncio.run(coro)


def _rich_export_input() -> ExportInput:
    content = (
        "# 华东标杆门店售后经营诊断\n"
        "来源 S01（2026年10月台账）：全月进厂 1000 台，结算成交 350 台，未成交流失 650 台，其中报价前离店 210 台。\n"
        "来源 S02（毛利排查）：配件错配与替代方案漏推 40 万元，工时标准未开足 30 万元，脱保未触达 20 万元，索赔超期 10 万元。\n"
        "来源 S03（留存队列）：Q1 首修 500 台第3月留存 64%、第6月留存 48%；Q2 首修 520 台第3月留存 69%、第6月留存 53%。\n"
        "来源 S04（收益推演）：第1月保守 65 万元/月、中性 80 万元/月、乐观 95 万元/月；第2月扩面保守 80 万元/月、中性 105 万元/月、乐观 125 万元/月。\n"
        "来源 S05（工位与单车产值）：单车产值基准 2000 元，工位利用率 61.4%，午后分流比例 10% 至 30%。\n"
    )
    payload = {
        "content": content,
        "theme": "paper",
        "mode": "ai",
        "brand_id": "yonyou-ci-bg",
        "hero_style": "3d",
        "report": {
            "title": "华东标杆门店售后漏损诊断与智慧车间落地方案",
            "cover_style": "automotive",
            "subtitle": "以同一组门店台账贯通进厂转化、毛利止损与次月扩面测算",
            "summary": "全月进厂 1000 台仅结算 350 台，四大毛利漏损合计 100 万元，智能工牌与午后分流可在两个月内分档改善。",
            "metrics": [],
            "sources": [
                {"id": "S01", "label": "进厂台次与流失漏斗", "url": "", "date": "2026年10月", "category": "门店台账", "version": "V1"},
                {"id": "S02", "label": "售后毛利漏损排查", "url": "", "date": "2026年10月", "category": "诊断估计", "version": "V1"},
                {"id": "S03", "label": "首修留存批次追踪", "url": "", "date": "2026年10月", "category": "CRM台账", "version": "V1"},
                {"id": "S04", "label": "智慧车间月度收益推演", "url": "", "date": "2026年10月", "category": "方案测算", "version": "V1"},
                {"id": "S05", "label": "工位利用率与单车产值", "url": "", "date": "2026年10月", "category": "车间基准", "version": "V1"},
            ],
            "sections": [
                {
                    "label": "进厂流失",
                    "title": "先查报价前后流失节点：1000台进厂仅350台成交",
                    "paragraphs": ["全月进厂 1000 台，结算成交 350 台，未成交流失 650 台，报价前离店 210 台。"],
                    "bullets": ["报价前离店 210 台需优先前置接车规范", "未成交流失 650 台占比达六成五"],
                    "source_ids": ["S01"],
                    "visuals": [
                        {
                            "kind": "measured_flow",
                            "title": "进厂至成交与流失分流",
                            "unit": "台",
                            "basis": "按门店10月结算台账统计进厂车辆流向。",
                            "source_ids": ["S01"],
                            "nodes": [
                                {"id": "arrived", "label": "进厂基盘", "stage": 0},
                                {"id": "settled", "label": "结算成交", "stage": 1},
                                {"id": "lost", "label": "未成交流失", "stage": 1},
                                {"id": "prequote", "label": "报价前离店", "stage": 2},
                            ],
                            "links": [
                                {"source": "arrived", "target": "settled", "value": 350, "quote": "结算成交 350 台", "source_ids": ["S01"]},
                                {"source": "arrived", "target": "lost", "value": 650, "quote": "未成交流失 650 台", "source_ids": ["S01"]},
                                {"source": "lost", "target": "prequote", "value": 210, "quote": "报价前离店 210 台", "source_ids": ["S01"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "毛利漏损",
                    "title": "配件错配与工时未开足占前七成可挽回毛利",
                    "paragraphs": ["四项漏损合计 100 万元，配件错配与替代方案漏推居首。"],
                    "bullets": ["配件错配与替代方案漏推 40 万元", "工时标准未开足 30 万元"],
                    "source_ids": ["S02"],
                    "visuals": [
                        {
                            "kind": "concentration",
                            "title": "毛利漏损帕累托排序",
                            "unit": "万元",
                            "basis": "按诊断估计的可挽回金额降序排列。",
                            "source_ids": ["S02"],
                            "items": [
                                {"label": "配件错配与替代方案漏推", "value": 40, "quote": "配件错配与替代方案漏推 40 万元", "source_ids": ["S02"]},
                                {"label": "工时标准未开足", "value": 30, "quote": "工时标准未开足 30 万元", "source_ids": ["S02"]},
                                {"label": "脱保未触达", "value": 20, "quote": "脱保未触达 20 万元", "source_ids": ["S02"]},
                                {"label": "索赔超期", "value": 10, "quote": "索赔超期 10 万元", "source_ids": ["S02"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "首修留存",
                    "title": "首修第3个月留存逐季回升，需按同窗口对比",
                    "paragraphs": ["Q1 到 Q2 第3个月留存由 64% 升至 69%，但观察期仍须对齐。"],
                    "bullets": ["Q1 首修 500 台第3月留存 64%", "Q2 首修 520 台第3月留存 69%"],
                    "source_ids": ["S03"],
                    "visuals": [
                        {
                            "kind": "cohort",
                            "title": "首修客户留存队列",
                            "unit": "%",
                            "basis": "按首修季度及第3个月和第6个月观察窗口统计。",
                            "periods": ["第3个月", "第6个月"],
                            "source_ids": ["S03"],
                            "rows": [
                                {
                                    "label": "Q1 首修",
                                    "size": "500 台",
                                    "cells": [
                                        {"label": "第3个月", "value": 64, "quote": "Q1 首修 500 台第3月留存 64%", "source_ids": ["S03"]},
                                        {"label": "第6个月", "value": 48, "quote": "第6月留存 48%", "source_ids": ["S03"]},
                                    ],
                                },
                                {
                                    "label": "Q2 首修",
                                    "size": "520 台",
                                    "cells": [
                                        {"label": "第3个月", "value": 69, "quote": "Q2 首修 520 台第3月留存 69%", "source_ids": ["S03"]},
                                        {"label": "第6个月", "value": 53, "quote": "第6月留存 53%", "source_ids": ["S03"]},
                                    ],
                                },
                            ],
                        }
                    ],
                },
                {
                    "label": "收益与机制",
                    "title": "午后分流与智能工牌协同推动月度增量改善",
                    "paragraphs": ["单车产值基准 2000 元，第2月全店扩面中性收益 105 万元/月。"],
                    "bullets": ["单车产值基准 2000 元，工位利用率 61.4%", "第2月全店扩面中性收益 105 万元/月"],
                    "source_ids": ["S04", "S05"],
                    "visuals": [
                        {
                            "kind": "scenario_range",
                            "title": "试点两月增量收益情景区间",
                            "unit": "万元/月",
                            "basis": "按原方案执行纪律测算的三档增量区间。",
                            "source_ids": ["S04"],
                            "points": [
                                {"label": "第1月试点", "low": 65, "base": 80, "high": 95, "quote": "第1月保守 65 万元/月、中性 80 万元/月、乐观 95 万元/月", "source_ids": ["S04"]},
                                {"label": "第2月扩面", "low": 80, "base": 105, "high": 125, "quote": "第2月扩面保守 80 万元/月、中性 105 万元/月、乐观 125 万元/月", "source_ids": ["S04"]},
                            ],
                        }
                    ],
                },
            ],
        },
    }
    return ExportInput.model_validate(payload)


def test_export_pptx_and_spec_bridge_preserve_grounding_and_structure():
    data = _rich_export_input()
    raw = export_pptx_bytes(data)
    assert raw[:4] == b"PK\x03\x04"

    audit = audit_pptx_bytes(raw)
    assert audit["passed"] is True
    assert audit["slide_count"] == 1 + 1 + len(data.report.sections) + 1
    assert audit["slides_with_notes"] == audit["slide_count"]
    assert audit["embedded_images"] >= 3  # measured_flow, concentration, scenario_range
    assert audit["native_tables"] >= 2  # cohort + sources audit table
    assert audit["empty_slides"] == []

    # Verify OOXML <a:ea> & theme Hans patch are present (prevents invisible CJK in LibreOffice)
    import zipfile
    import io as _io
    with zipfile.ZipFile(_io.BytesIO(raw)) as zf:
        slide1_xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
        theme_xml = zf.read("ppt/theme/theme1.xml").decode("utf-8")
    assert 'a:ea typeface="Noto Sans CJK SC"' in slide1_xml
    assert 'script="Hans" typeface="Noto Sans CJK SC"' in theme_xml
    assert 'script="Hans" typeface="宋体"' not in theme_xml

    spec = report_to_slide_spec(data, template_id="yonyou-ci-bg")
    assert spec["source_report_title"] == data.report.title
    assert spec["template_id"] == "yonyou-ci-bg"
    assert spec["slide_count"] == len(spec["slide_outline"])
    assert "CODEX_IMAGES_DONE" in spec["codex_direct_prompt"]
    assert "同源报告直译引擎" in spec["compiler_engine"]
    page_types = {s["page_type"] for s in spec["slide_outline"]}
    assert {"funnel-sankey-breakdown", "pareto-diagnosis", "heatmap-matrix", "scenario-projection"}.issubset(page_types)

    # Mutated/ungrounded quote must raise ValueError before rendering PPTX
    bad = data.model_copy(deep=True)
    bad.report.sections[0].visuals[0].links[0].quote = "原文不存在的虚构成交 999 台"
    with pytest.raises(ValueError):
        export_pptx_bytes(bad)
    with pytest.raises(ValueError):
        report_to_slide_spec(bad)


def test_multichapter_consulting_dividers_and_equation_workbench():
    import io as _io
    from pptx import Presentation

    base = _rich_export_input().model_dump()
    secs = base["report"]["sections"]
    extra_calc = {
        "label": "午后分流",
        "title": "把早高峰候选车辆往午后分流可释放闲置工位产值",
        "paragraphs": [
            "单车产值基准 2000 元，工位利用率 61.4%，午后分流比例 10% 至 30%。",
            "测算以每百台早高峰候选车辆为基盘展示对应产值。",
        ],
        "bullets": ["午后分流比例 10% 至 30% 可按周核对"],
        "source_ids": ["S05"],
        "visuals": [
            {
                "kind": "scenario_calculator",
                "title": "调节分流比例测算条件产值",
                "note": "仅按原文基线与分流区间推演。",
                "source_ids": ["S05"],
                "disclaimer": "模拟推演仅基于已披露单车产值基准与分流比例区间。",
                "baselines": [
                    {"id": "val_car", "label": "单车产值基准", "value": 2000.0, "unit": "元/台", "quote": "单车产值基准 2000 元", "source_ids": ["S05"]}
                ],
                "levers": [
                    {"id": "shift_pct", "label": "午后分流比例", "unit": "%", "min_value": 10.0, "max_value": 30.0, "default_value": 10.0, "step": 1.0, "assumption_note": "每百台候选中按 10% 至 30% 分流。"}
                ],
                "outputs": [
                    {"label": "条件产值", "unit": "元", "base_ref": "val_car", "lever_ref": "shift_pct", "formula": "multiply_lever", "factor": 1.0}
                ],
            }
        ],
    }
    extra_prose = {
        "label": "口径边界",
        "title": "材料与核对边界说明",
        "paragraphs": [
            "全月进厂 1000 台与毛利漏损 100 万元均须结合台账复核。",
            "首修留存队列须在观察窗口对齐后再横向比较。",
            "试点收益区间与结算实绩每月核对一次。",
        ],
        "bullets": [],
        "source_ids": ["S01", "S04"],
        "visuals": [],
    }
    base["report"]["sections"] = [*secs, extra_calc, extra_prose]
    rich6 = ExportInput.model_validate(base)
    raw = export_pptx_bytes(rich6)
    audit = audit_pptx_bytes(raw)
    # 1 Cover + 1 Exec Summary + 3 Chapter Dividers + 6 Content + 1 Sources = 12
    assert audit["passed"] is True
    assert audit["slide_count"] == 1 + 1 + 3 + 6 + 1

    prs = Presentation(_io.BytesIO(raw))
    all_texts = "\n".join(
        shp.text_frame.text for sl in prs.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False)
    )
    assert "第一篇" in all_texts
    assert "第三篇" in all_texts
    assert "20,000 元" in all_texts
    assert "40,000 元" in all_texts
    assert "60,000 元" in all_texts
    assert "情景情景" not in all_texts
    assert "材料方法 · 材料与方法" not in all_texts
    for slop_tok in ("EXECUTIVE JUDGMENT", "COHORT VERDICT", "EVIDENCE BOARD", "MATERIALS & EVIDENCE AUDIT"):
        assert slop_tok not in all_texts

    # Opt-in compact mode omits chapter dividers and top chapter tabs
    raw_compact = export_pptx_bytes(rich6, compact=True)
    audit_compact = audit_pptx_bytes(raw_compact)
    assert audit_compact["passed"] is True
    assert audit_compact["slide_count"] == 1 + 1 + 6 + 1
    prs_compact = Presentation(_io.BytesIO(raw_compact))
    compact_texts = "\n".join(
        shp.text_frame.text for sl in prs_compact.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False)
    )
    assert "第一篇导览" not in compact_texts
    assert "第三篇导览" not in compact_texts
    assert "01 诊断" not in compact_texts


def test_report_studio_export_pptx_endpoint():
    data = _rich_export_input()

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=studio_app.app), base_url="http://testserver"
        ) as client:
            resp = await client.post("/api/export-pptx", json=data.model_dump())
            assert resp.status_code == 200
            assert "presentationml" in resp.headers.get("content-type", "")
            assert resp.content[:4] == b"PK\x03\x04"

            resp_c = await client.post("/api/export-pptx?compact=true", json=data.model_dump())
            assert resp_c.status_code == 200
            assert resp_c.content[:4] == b"PK\x03\x04"

            bad = data.model_dump()
            bad["content"] = "不相关的短文本"
            err = await client.post("/api/export-pptx", json=bad)
            assert err.status_code == 422

    run(check())


@pytest.fixture
def gateway_env(tmp_path, monkeypatch):
    monkeypatch.delenv("NBPPT_ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("NBPPT_SHARE_SECRET", "p0-test-share-secret-2026")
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
    return ws, manager


def test_gateway_sync_pptx_coproduce_stream_and_mcp(gateway_env, monkeypatch):
    ws, _ = gateway_env
    data = _rich_export_input()

    async def no_llm_allowed(*args, **kwargs):
        raise AssertionError("report_job_id stream must not call LLM compiler")

    monkeypatch.setattr(main, "compile_cn_request_to_english_spec", no_llm_allowed)

    captured_worker_payloads: List[Dict[str, Any]] = []

    class FakeWorkerStreamResponse:
        def __init__(self, json_body: Dict[str, Any]):
            captured_worker_payloads.append(json_body)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        async def aiter_lines(self):
            done = {
                "type": "completed",
                "pct": 100,
                "total_cost_usd": 0.05,
                "used_real_claude_cli": False,
                "cdn_urls": {},
                "qa_report": {"status": "PASSED", "content_status": "NOT_REVIEWED"},
            }
            yield "data: " + json.dumps(done, ensure_ascii=False)

    RealAsyncClient = httpx.AsyncClient

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, **kwargs):
            return FakeWorkerStreamResponse(kwargs.get("json", {}))

    monkeypatch.setattr(main.httpx, "AsyncClient", FakeAsyncClient)

    async def check():
        async with RealAsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="https://testserver", headers=HEADERS_A
        ) as c:
            prev = await c.post("/api/reports/preview", json=data.model_dump())
            assert prev.status_code == 200
            job_id = prev.json()["id"]

            # 1. Authenticated download.pptx caches & serves PK\x03\x04
            dl = await c.get(f"/api/reports/jobs/{job_id}/download.pptx")
            assert dl.status_code == 200
            assert dl.content[:4] == b"PK\x03\x04"
            assert (ws.folder(job_id) / "report.pptx").is_file()

            # Cross-owner isolation
            bob_dl = await c.get(f"/api/reports/jobs/{job_id}/download.pptx", headers=HEADERS_B)
            assert bob_dl.status_code == 404

            # 2. Direct export-pptx
            exp = await c.post("/api/reports/export-pptx", json=data.model_dump())
            assert exp.status_code == 200 and exp.content[:4] == b"PK\x03\x04"

            # 3. hub/coproduce exposes pptx_download_url
            co = await c.post(
                "/api/hub/coproduce",
                json={"content": data.content, "report_mode": "local", "produce_html": True, "produce_ppt": False},
            )
            assert co.status_code == 202
            co_body = co.json()
            assert co_body["pptx_download_url"].endswith("/download.pptx")
            await asyncio.gather(*list(ws.tasks.values()))

            # 4. stream_create_job with report_job_id bypasses LLM compiler & forwards enable_vision_qa
            st = await c.post(
                "/api/jobs/stream",
                json={
                    "prompt_cn": "ignored",
                    "report_job_id": job_id,
                    "template_id": "yonyou-ci-bg",
                    "enable_vision_qa": True,
                },
            )
            assert st.status_code == 200
            assert len(captured_worker_payloads) == 1
            sent = captured_worker_payloads[0]
            assert sent["enable_vision_qa"] is True
            assert sent["english_spec"]["source_report_title"] == data.report.title

            # 5. MCP get_research_report + export_report_pptx
            mcp_get = await c.post(
                "/mcp",
                json={"id": 1, "method": "tools/call", "params": {"name": "get_research_report", "arguments": {"job_id": job_id}}},
            )
            res_get = json.loads(mcp_get.json()["result"]["content"][0]["text"])
            assert res_get["pptx_url"].endswith("/download.pptx")

            mcp_exp = await c.post(
                "/mcp",
                json={"id": 2, "method": "tools/call", "params": {"name": "export_report_pptx", "arguments": {"job_id": job_id}}},
            )
            res_exp = json.loads(mcp_exp.json()["result"]["content"][0]["text"])
            assert res_exp["audit"]["passed"] is True

    run(check())


def _draw_nonblank_slide(path: pathlib.Path, label_color=(30, 80, 180)) -> None:
    im = Image.new("RGB", (1672, 941), (250, 249, 246))
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, 1672, 16), fill=label_color)
    d.rectangle((80, 90, 640, 220), fill=(20, 30, 50))
    d.rectangle((720, 200, 1540, 820), fill=(235, 240, 248), outline=label_color, width=4)
    im.save(path)


def test_visual_qa_deterministic_vlm_repair_and_real_libreoffice_render(tmp_path, monkeypatch):
    good = tmp_path / "good.png"
    blank = tmp_path / "blank.png"
    squished = tmp_path / "squished.png"
    _draw_nonblank_slide(good)
    Image.new("RGB", (1672, 941), (255, 255, 255)).save(blank)
    bad_im = Image.new("RGB", (1000, 1000), (240, 240, 240))
    ImageDraw.Draw(bad_im).rectangle((100, 100, 800, 800), fill=(20, 40, 80))
    bad_im.save(squished)

    assert visual_qa.deterministic_slide_checks([good], expected_count=1)["passed"] is True
    bad_det = visual_qa.deterministic_slide_checks([good, blank, squished], expected_count=3)
    assert bad_det["passed"] is False
    assert bad_det["failed_slide_indices"] == [2, 3]

    spec = {"slide_outline": [{"action_title_cn": "标题1", "subtitle_cn": "副标题1"}, {"action_title_cn": "标题2", "subtitle_cn": "副标题2"}], "palette": {}}
    det_only = run(visual_qa.run_slide_visual_qa(spec, [good, good], enable_vlm=False))
    assert det_only["mode"] == "deterministic_only"
    assert det_only["vlm_enabled"] is False
    assert det_only["passed"] is True

    async def fake_vlm(*args, **kwargs):
        return visual_qa.SlideVisualAudit(
            overall_score=6.2,
            passed=False,
            summary_cn="第2页存在排版重叠",
            pages=[
                visual_qa.SlidePageFinding(slide_index=1, status="pass"),
                visual_qa.SlidePageFinding(
                    slide_index=2,
                    status="fail",
                    p0_issues=["文字重叠"],
                    repair_instruction="增大字间距并压缩左侧框高度",
                ),
            ],
        )

    monkeypatch.setattr(sub_router, "invoke_structured_subscription", fake_vlm)
    vlm_res = run(visual_qa.run_slide_visual_qa(spec, [good, good], enable_vlm=True))
    assert vlm_res["vlm_status"] == "ok"
    assert vlm_res["passed"] is False
    assert vlm_res["failed_slide_indices"] == [2]

    rep_prompt = visual_qa.build_single_slide_repair_prompt(
        spec, 2, ["文字重叠"], "增大字间距", tmp_path / "slide_preview_2.png"
    )
    assert "REPAIRING ONLY SLIDE 2".lower() in rep_prompt.lower()
    assert "文字重叠" in rep_prompt

    # Real LibreOffice + pdftoppm check if installed
    data = _rich_export_input()
    pptx_file = tmp_path / "sample.pptx"
    pptx_file.write_bytes(export_pptx_bytes(data))
    rendered = visual_qa.render_pptx_to_pngs(pptx_file, tmp_path / "rendered", max_slides=10)
    if rendered:
        assert len(rendered) >= 4
        assert visual_qa.deterministic_slide_checks(rendered, expected_count=len(rendered), pptx_path=pptx_file)["passed"] is True
        # Simulated invisible-CJK regression: erase top header pixels on slide 1 while keeping non-blank body
        tampered = tmp_path / "rendered" / "slide_tampered.png"
        with Image.open(rendered[0]) as im_ok:
            im_bad = im_ok.copy()
            ImageDraw.Draw(im_bad).rectangle((0, 0, im_bad.width, int(im_bad.height * 0.25)), fill=(246, 245, 241))
            im_bad.save(tampered)
        bad_cjk = visual_qa.deterministic_slide_checks([tampered, *rendered[1:]], expected_count=len(rendered), pptx_path=pptx_file)
        assert bad_cjk["passed"] is False
        assert 1 in bad_cjk["failed_slide_indices"]
        assert any(i["code"] == "invisible_cjk_text" for i in bad_cjk["issues"])


def test_worker_stage3_targeted_single_slide_repair_loop(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_api, "WORKSPACE_JOBS_DIR", tmp_path)
    monkeypatch.setattr(worker_api, "WORKER_SECRET", "s" * 40)
    monkeypatch.setattr(worker_api, "CODEX_BIN", __file__)

    class Process:
        returncode = 0

        async def communicate(self):
            return b"", b""

        async def wait(self):
            return 0

    calls = {"subproc": 0, "vlm": 0}

    async def fake_exec(*args, **kwargs):
        calls["subproc"] += 1
        assets = pathlib.Path(kwargs["cwd"]) / "staging" / "assets"
        if calls["subproc"] == 1:
            _draw_nonblank_slide(assets / "slide_preview_1.png")
            _draw_nonblank_slide(assets / "slide_preview_2.png")
        else:
            # Targeted single-page repair of slide 2
            _draw_nonblank_slide(assets / "slide_preview_2.png", label_color=(10, 150, 80))
        return Process()

    async def fake_vlm(*args, **kwargs):
        calls["vlm"] += 1
        if calls["vlm"] == 1:
            return visual_qa.SlideVisualAudit(
                overall_score=6.0,
                passed=False,
                summary_cn="第2页文字裁切",
                pages=[
                    visual_qa.SlidePageFinding(slide_index=1, status="pass"),
                    visual_qa.SlidePageFinding(
                        slide_index=2, status="fail", p0_issues=["右框裁切"], repair_instruction="缩减文字字数"
                    ),
                ],
            )
        return visual_qa.SlideVisualAudit(
            overall_score=9.2,
            passed=True,
            summary_cn="全部页面清晰完整",
            pages=[
                visual_qa.SlidePageFinding(slide_index=1, status="pass"),
                visual_qa.SlidePageFinding(slide_index=2, status="pass"),
            ],
        )

    monkeypatch.setattr(worker_api.asyncio, "create_subprocess_exec", fake_exec)
    monkeypatch.setattr(sub_router, "invoke_structured_subscription", fake_vlm)

    spec = {
        "slide_count": 2,
        "slide_outline": [
            {"action_title_cn": "P1", "subtitle_cn": "S1"},
            {"action_title_cn": "P2", "subtitle_cn": "S2"},
        ],
        "requested_slide_count": 2,
    }

    async def scenario():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=worker_api.app), base_url="http://testserver"
        ) as c:
            r = await c.post(
                "/internal/execute-stream",
                headers={"X-Worker-Secret": "s" * 40},
                json={
                    "job_id": "ppt_abcdef1234",
                    "english_spec": spec,
                    "runtime_keys": {"account_safe_mode": False},
                    "enable_vision_qa": True,
                    "max_qa_repair_rounds": 1,
                },
            )
            assert r.status_code == 200, r.text
            events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
            done = events[-1]
            assert done["type"] == "completed", events
            qa = done["qa_report"]
            assert qa["content_status"] == "VISION_QA_PASSED"
            assert qa["visual_qa"]["repair_rounds"] == 1
            assert calls["subproc"] == 2  # initial gen + 1 single-slide repair
            assert calls["vlm"] == 2

    run(scenario())


def test_cross_domain_dehardcoding_all_charts_and_multi_templates():
    import io as _io
    import zipfile
    from pptx import Presentation

    quotes = [
        "本年度企业云订阅总签约 2,400 万元，其中续约与增购交付回款 1,800 万元，因实施周期延期与需求变更退回或搁置 600 万元。",
        "年度营业利润从去年基期 320 万元出发，续约放量新增毛利 180 万元，交付人效提升降本 75 万元，算力采购成本上涨 -55 万元，研发扩编投入 -90 万元，期末净利达成 430 万元。",
        "华东大区人均单产由改革前 48 万元升至 68 万元；华南大区由 44 万元升至 61 万元；华北大区由 41 万元升至 52 万元；西南大区由 35 万元升至 46 万元。",
        "2026年3月至12月产品净留存率：旗舰版依次为 122%、124%、126%、131%；标准版依次为 109%、110%、112%、114%；定制项目制为 94%。",
        "华东团队投入研发与交付资源 82 人月，年化毛利贡献 980 万元（核心高产标杆）；华南团队 64 人月贡献 720 万元；华北 58 人月贡献 560 万元；西北 32 人月贡献 240 万元；华中 48 人月贡献 490 万元。",
        "五大行业线年度回款对比：金融政企 680 万元、制造装备 540 万元、能源央企 420 万元、消费零售 310 万元、医疗健康 250 万元、教育科研 180 万元。",
        "第一季度净现金流 65 万元，第二季度 92 万元，第三季度 118 万元，第四季度 154 万元。",
        "订阅增长引擎（中枢事实）以产品续约与高效交付带动净利提升；高净留存支撑：旗舰标准产品已核验 126% 净留存压舱石；拟压降交付成本：自动化实施链拟推进压降定制人天消耗。",
        "所有财务与合同归因口径均取自集团年度审计底稿与 CRM 签约系统，跨区调拨成本与税前口径须在季度经营例会对齐，研发资本化规则以财务制度文件为准。",
    ]
    content = "\n".join(quotes)
    payload = {
        "content": content,
        "theme": "paper",
        "mode": "import",
        "brand_id": "",
        "report": {
            "title": "企业级软件业务年度盈利结构与人效提升复盘",
            "subtitle": "围绕续约净留存、交付人效与成本结构的跨区对标及下年度策略边界",
            "summary": "年度签约 2,400 万元带动利润升至 430 万元，提升旗舰版续约与标准化交付是下年主要增利杠杆。",
            "metrics": [
                {"label": "年度签约额", "value": "2,400 万元", "quote": quotes[0], "source_ids": ["F01"]},
                {"label": "期末净利润", "value": "430 万元", "quote": quotes[1], "source_ids": ["F02"]},
            ],
            "sources": [
                {"id": "F01", "label": "集团年度 CRM 签约与回款结算台账", "url": "", "category": "经营台账", "date": ""},
                {"id": "F02", "label": "集团合并利润与成本费用审计底稿", "url": "", "category": "财务审计", "date": ""},
            ],
            "sections": [
                {
                    "label": "签约回款",
                    "title": "签约转化为实际回款的结构拆解",
                    "paragraphs": [quotes[0], "实施延期退回占未转化部分主要权重。"],
                    "bullets": ["签约 2,400 万元中 1,800 万元顺利回款"],
                    "source_ids": ["F01"],
                    "visuals": [
                        {
                            "kind": "measured_flow",
                            "title": "签约至回款转化流向",
                            "unit": "万元",
                            "basis": "依据年度合同台账统计签约后各节点实际结算情况。",
                            "source_ids": ["F01"],
                            "nodes": [
                                {"id": "signed", "label": "总签约额", "stage": 0},
                                {"id": "collected", "label": "按期回款", "stage": 1},
                                {"id": "returned", "label": "退回或搁置", "stage": 1},
                            ],
                            "links": [
                                {"source": "signed", "target": "collected", "value": 1800, "quote": quotes[0], "source_ids": ["F01"]},
                                {"source": "signed", "target": "returned", "value": 600, "quote": quotes[0], "source_ids": ["F01"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "利润桥梁",
                    "title": "年度净利润由 320 万元增至 430 万元的驱动拆解",
                    "paragraphs": [quotes[1], "续约与交付降本合计贡献 +255 万元，抵消算力与研发新增支出。"],
                    "bullets": ["续约增利 180 万元与交付降本 75 万元为主要正向贡献"],
                    "source_ids": ["F02"],
                    "visuals": [
                        {
                            "kind": "waterfall",
                            "title": "营业利润增减拆解桥",
                            "unit": "万元",
                            "basis": "按集团年度损益表归集各主要科目同比变动额。",
                            "source_ids": ["F02"],
                            "start": {"label": "上年净利", "value": 320, "quote": quotes[1], "source_ids": ["F02"]},
                            "changes": [
                                {"label": "续约增利", "value": 180, "quote": quotes[1], "source_ids": ["F02"]},
                                {"label": "交付降本", "value": 75, "quote": quotes[1], "source_ids": ["F02"]},
                                {"label": "算力涨价", "value": -55, "quote": quotes[1], "source_ids": ["F02"]},
                                {"label": "研发扩编", "value": -90, "quote": quotes[1], "source_ids": ["F02"]},
                            ],
                            "end": {"label": "本年净利", "value": 430, "quote": quotes[1], "source_ids": ["F02"]},
                        }
                    ],
                },
                {
                    "label": "区域人效",
                    "title": "标准化实施改革后各大区人均单产显著跃升",
                    "paragraphs": [quotes[2], "华东与华南提升幅度领先，均突破人均 60 万元门槛。"],
                    "bullets": ["华东单产提升 +20 万元居首"],
                    "source_ids": ["F01"],
                    "visuals": [
                        {
                            "kind": "comparison",
                            "title": "改革前后人均产值对比",
                            "unit": "万元/人",
                            "before_label": "改革前",
                            "after_label": "改革后",
                            "source_ids": ["F01"],
                            "rows": [
                                {
                                    "label": "华东大区",
                                    "before": {"label": "改革前", "value": 48, "quote": quotes[2], "source_ids": ["F01"]},
                                    "after": {"label": "改革后", "value": 68, "quote": quotes[2], "source_ids": ["F01"]},
                                },
                                {
                                    "label": "华南大区",
                                    "before": {"label": "改革前", "value": 44, "quote": quotes[2], "source_ids": ["F01"]},
                                    "after": {"label": "改革后", "value": 61, "quote": quotes[2], "source_ids": ["F01"]},
                                },
                                {
                                    "label": "华北大区",
                                    "before": {"label": "改革前", "value": 41, "quote": quotes[2], "source_ids": ["F01"]},
                                    "after": {"label": "改革后", "value": 52, "quote": quotes[2], "source_ids": ["F01"]},
                                },
                            ],
                        }
                    ],
                },
                {
                    "label": "续约序列",
                    "title": "旗舰版产品净留存持续高于标准版与项目制",
                    "paragraphs": [quotes[3]],
                    "bullets": ["旗舰版净留存达 126%–131%"],
                    "source_ids": ["F01"],
                    "visuals": [
                        {
                            "kind": "multiseries",
                            "title": "两类产品线2026年分季净留存走势",
                            "display": "line",
                            "unit": "%",
                            "categories": ["2026-03", "2026-06", "2026-09", "2026-12"],
                            "basis": "按季度追踪三类订阅与项目制客户净金额留存率。",
                            "observation": "observed",
                            "source_ids": ["F01"],
                            "series": [
                                {
                                    "label": "旗舰版",
                                    "definition": "高客单价企业版客户",
                                    "points": [
                                        {"label": "2026-03", "value": 122, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-06", "value": 124, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-09", "value": 126, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-12", "value": 131, "quote": quotes[3], "source_ids": ["F01"]},
                                    ],
                                },
                                {
                                    "label": "标准版",
                                    "definition": "标准订阅客户",
                                    "points": [
                                        {"label": "2026-03", "value": 109, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-06", "value": 110, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-09", "value": 112, "quote": quotes[3], "source_ids": ["F01"]},
                                        {"label": "2026-12", "value": 114, "quote": quotes[3], "source_ids": ["F01"]},
                                    ],
                                },
                            ],
                        }
                    ],
                },
                {
                    "label": "投入产出",
                    "title": "大区人月投入与毛利贡献呈强正相关",
                    "paragraphs": [quotes[4]],
                    "bullets": ["华东处于高投入高回报象限"],
                    "source_ids": ["F02"],
                    "visuals": [
                        {
                            "kind": "scatter",
                            "title": "各大区投入人月 vs 毛利贡献",
                            "x_label": "投入人月",
                            "y_label": "毛利贡献",
                            "x_unit": "人月",
                            "y_unit": "万元",
                            "source_ids": ["F02"],
                            "analysis": {"reference": "median", "x_high_label": "高投入", "y_high_label": "高产出"},
                            "points": [
                                {"label": "华东区域", "x": 82, "y": 980, "emphasis": True, "quote": quotes[4], "source_ids": ["F02"]},
                                {"label": "华南区域", "x": 64, "y": 720, "emphasis": False, "quote": quotes[4], "source_ids": ["F02"]},
                                {"label": "华北区域", "x": 58, "y": 560, "emphasis": False, "quote": quotes[4], "source_ids": ["F02"]},
                                {"label": "华中区域", "x": 48, "y": 490, "emphasis": False, "quote": quotes[4], "source_ids": ["F02"]},
                                {"label": "西北区域", "x": 32, "y": 240, "emphasis": False, "quote": quotes[4], "source_ids": ["F02"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "行业分布",
                    "title": "金融政企与制造装备贡献过半数年度回款",
                    "paragraphs": [quotes[5]],
                    "bullets": ["前两大行业合计超 1,200 万元"],
                    "source_ids": ["F01"],
                    "visuals": [
                        {
                            "kind": "bar",
                            "title": "六大行业线年度回款额",
                            "unit": "万元",
                            "steps": [],
                            "source_ids": ["F01"],
                            "points": [
                                {"label": "金融政企线", "value": 680, "quote": quotes[5], "source_ids": ["F01"]},
                                {"label": "制造装备线", "value": 540, "quote": quotes[5], "source_ids": ["F01"]},
                                {"label": "能源央企线", "value": 420, "quote": quotes[5], "source_ids": ["F01"]},
                                {"label": "消费零售线", "value": 310, "quote": quotes[5], "source_ids": ["F01"]},
                                {"label": "医疗健康线", "value": 250, "quote": quotes[5], "source_ids": ["F01"]},
                                {"label": "教育科研线", "value": 180, "quote": quotes[5], "source_ids": ["F01"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "协同机制",
                    "title": "标准产品线与自动化实施工具构成双轮增长枢纽",
                    "paragraphs": [quotes[7], quotes[6]],
                    "bullets": ["已核验旗舰产品高留存与拟推进实施自动化工具"],
                    "source_ids": ["F01", "F02"],
                    "visuals": [
                        {
                            "kind": "diagram",
                            "form": "hub",
                            "title": "双轮增长协同机制",
                            "question": "核心产品与实施自动化如何协同提升利润？",
                            "rationale": "将已验证留存与拟推进提效工具关联对照。",
                            "source_ids": ["F01", "F02"],
                            "nodes": [
                                {"label": "订阅增长引擎", "detail": "以产品续约与高效交付带动净利提升", "nature": "recorded", "quote": quotes[7], "source_ids": ["F01"]},
                                {"label": "旗舰标准产品", "detail": "已核验 126% 净留存压舱石", "nature": "recorded", "quote": quotes[7], "source_ids": ["F01"]},
                                {"label": "自动化实施链", "detail": "拟推进压降定制人天消耗", "nature": "proposed", "quote": quotes[7], "source_ids": ["F02"]},
                            ],
                            "edges": [
                                {"origin": 0, "target": 1, "label": "高净留存支撑", "meaning": "related", "quote": quotes[7], "source_ids": ["F01"]},
                                {"origin": 0, "target": 2, "label": "拟压降交付成本", "meaning": "related", "quote": quotes[7], "source_ids": ["F02"]},
                            ],
                        }
                    ],
                },
                {
                    "label": "统计口径",
                    "title": "材料与方法",
                    "paragraphs": [
                        "审计底稿范围：所有利润与费用数据取自集团合并审计底稿。",
                        "合同确认原则：按权责发生制与实际回款双口径分别统计。",
                        "跨区核算边界：跨区域研发协同与公摊费用需每季对齐。",
                    ],
                    "bullets": [],
                    "source_ids": ["F02"],
                    "visuals": [],
                },
            ],
        },
    }
    data = ExportInput.model_validate(payload)

    # 1. Neutral generic mode must have ZERO automotive leaks
    raw_default = export_pptx_bytes(data)
    audit_default = audit_pptx_bytes(raw_default)
    assert audit_default["passed"] is True
    prs = Presentation(_io.BytesIO(raw_default))
    txt_default = "\n".join(shp.text_frame.text for sl in prs.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False))
    for leaked_tok in ("友车科技", "进厂基盘", "台账口径", "试点边界", "核心漏损定位"):
        assert leaked_tok not in txt_default

    # 2. Company & preset templates adapt palette & clean brand tag accurately
    for tpl_id, expected_tag, expected_hex in (
        ("abu9-exec-report", "友车科技 · 经营研究", "C8102E"),
        ("yonyou-ci-bg", "用友网络 · 政企方案", "0052D9"),
        ("obsidian-roadshow", "科技路演 · 深度方案", "0D111A"),
    ):
        raw_tpl = export_pptx_bytes(data, compact=True, template_id=tpl_id)
        assert audit_pptx_bytes(raw_tpl)["passed"] is True
        with zipfile.ZipFile(_io.BytesIO(raw_tpl)) as zf:
            slide1_xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
        assert expected_hex in slide1_xml
        prs_t = Presentation(_io.BytesIO(raw_tpl))
        txt_t = "\n".join(shp.text_frame.text for sl in prs_t.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False))
        assert expected_tag in txt_t
        assert "（" not in "\n".join(re.findall(r"（[^）]*…", txt_t))

    # 3. Clean quote captions, divider first-sentence extraction & non-duplicate notes
    from tools.report_studio.pptx_exporter import _clean_quote_caption, _clean_sec_desc, _split_lead_clause

    cap1 = _clean_quote_caption("印尼车市潜在容量 95 万辆且渠道竞争得分 78（核心优先突破），泰国容量 62 万辆得分 84。", "95万辆", "优先市场容量")
    cap2 = _clean_quote_caption("预测单店赋能提效幅度在 15% 至 45% 之间（默认测算 30%）。", "15%–45%", "赋能提效空间")
    for cap in (cap1, cap2):
        assert "…" not in cap
        assert cap.count("（") == cap.count("）")

    h_nodup, b_nodup = _split_lead_clause("核心正向驱动为标准订阅放量 +260 万元与交付自动化 +115 万元", max_head=22)
    assert h_nodup == "核心正向驱动为标准订阅放量 +260 万元与交付自动化 +115 万元"
    assert b_nodup == ""

    sec_method = data.report.sections[-1].model_copy(
        update={
            "paragraphs": ["本报告依据所给门店材料编制。进厂与结算采用材料标注的 2026 年 10 月区间，工时与备件口径按同源底表核验。"],
        }
    )
    assert _clean_sec_desc(sec_method) == "本报告依据所给门店材料编制"



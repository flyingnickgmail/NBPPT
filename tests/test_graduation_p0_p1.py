"""Graduation Verification Tests: P0 passthrough/limit/ABU9-logo & P1 offline doc_parser + audit endpoints."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import pathlib
import sqlite3
import zipfile

import httpx
import matplotlib
import pytest

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
from pptx import Presentation

from gateway import main, report_shares, reports
from gateway.billing_tcc import BillingManager
from tools.report_studio import app as studio_app
from tools.report_studio.doc_parser import parse_uploaded_document
from tools.report_studio.models import ExportInput, QualifiedDot, QualifiedPoint, Report
from tools.report_studio.overview import report_digest
from tools.report_studio.pptx_exporter import (
    _render_mpl_qualified_dot,
    _resolve_palette,
    _split_lead_clause,
    audit_pptx_bytes,
    export_pptx_bytes,
    extract_cover_metrics,
)

ROOT = pathlib.Path("/Users/wangliang/00-CODE/NB-Work/NB-PPT")
KEY_G = "grad-test-a-" + "a" * 40
HEADERS_G = {"Authorization": "Bearer " + KEY_G}


def _run(coro):
    return asyncio.run(coro)


def _sample_export_input() -> ExportInput:
    raw = json.loads((ROOT / "tools" / "report_studio" / "sample.json").read_text(encoding="utf-8"))
    return ExportInput.model_validate(raw)


def _make_docx_bytes() -> bytes:
    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>2026年第四季度经营复盘</w:t></w:r></w:p>
    <w:p><w:r><w:t>华东大区实现回款 3,200 万元，同比增长 18.5%。</w:t></w:r></w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>区域</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>回款（万元）</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>华东</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>3200</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
  </w:body>
</w:document>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def _make_xlsx_bytes() -> bytes:
    ss_xml = """<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" count="3" uniqueCount="3">
  <si><t>地区</t></si>
  <si><t>签约额</t></si>
  <si><t>华北</t></si>
</sst>"""
    wb_xml = """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="季度明细" sheetId="1" r:id="rId1"/></sheets>
</workbook>"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>"""
    sheet_xml = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData>
    <row r="1">
      <c r="A1" t="s"><v>0</v></c>
      <c r="C1" t="s"><v>1</v></c>
    </row>
    <row r="2">
      <c r="A2" t="s"><v>2</v></c>
      <c r="B2" t="inlineStr"><is><t>已完成</t></is></c>
      <c r="C2"><v>1450</v></c>
    </row>
  </sheetData>
</worksheet>"""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", ss_xml.encode("utf-8"))
        zf.writestr("xl/workbook.xml", wb_xml.encode("utf-8"))
        zf.writestr("xl/_rels/workbook.xml.rels", rels_xml.encode("utf-8"))
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml.encode("utf-8"))
    return buf.getvalue()


def _make_pptx_bytes_with_order() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for idx in (1, 2, 10):
            s_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
       xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld><p:spTree>
    <p:sp><p:txBody><a:p><a:r><a:t>SlideMarker-{idx} 指标</a:t></a:r></a:p></p:txBody></p:sp>
  </p:spTree></p:cSld>
</p:sld>"""
            zf.writestr(f"ppt/slides/slide{idx}.xml", s_xml.encode("utf-8"))
        rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>
</Relationships>"""
        notes_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
         xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld><p:spTree><p:sp><p:txBody><a:p><a:r><a:t>口播备注：先保高毛利回款</a:t></a:r></a:p></p:txBody></p:sp></p:spTree></p:cSld>
</p:notes>"""
        zf.writestr("ppt/slides/_rels/slide2.xml.rels", rels_xml.encode("utf-8"))
        zf.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml.encode("utf-8"))
    return buf.getvalue()


def _make_pdf_bytes(*, blank: bool = False) -> bytes:
    fig, ax = plt.subplots(figsize=(5, 2))
    ax.axis("off")
    if not blank:
        ax.text(0.05, 0.6, "Q4 Revenue 6450000 Margin 42.5%", fontsize=12)
        ax.text(0.05, 0.2, "ABU9 Operations Summary Line", fontsize=11)
    buf = io.BytesIO()
    fig.savefig(buf, format="pdf")
    plt.close(fig)
    return buf.getvalue()


def test_doc_parser_formats_and_safety():
    d = parse_uploaded_document("q4.docx", _make_docx_bytes())
    assert d["format"] == "docx"
    assert "# 2026年第四季度经营复盘" in d["text"]
    assert "| 区域 | 回款（万元） |" in d["text"]
    assert "| 华东 | 3200 |" in d["text"]

    x = parse_uploaded_document("sheet.xlsx", _make_xlsx_bytes())
    assert x["format"] == "xlsx"
    assert "## 工作表：季度明细" in x["text"]
    assert "| 地区 |  | 签约额 |" in x["text"]
    assert "| 华北 | 已完成 | 1450 |" in x["text"]

    p = parse_uploaded_document("deck.pptx", _make_pptx_bytes_with_order())
    pos1, pos2, pos10 = (
        p["text"].index("## 第 1 页"),
        p["text"].index("## 第 2 页"),
        p["text"].index("## 第 10 页"),
    )
    assert pos1 < pos2 < pos10
    assert "讲稿备注：口播备注：先保高毛利回款" in p["text"]

    gb_csv = "区域,金额\n华东,645\n".encode("gb18030")
    c = parse_uploaded_document("data.csv", gb_csv)
    assert "| 区域 | 金额 |" in c["text"] and "| 华东 | 645 |" in c["text"]

    pdf_res = parse_uploaded_document("q4.pdf", _make_pdf_bytes(blank=False))
    assert "6450000" in pdf_res["text"]

    with pytest.raises(ValueError, match="扫描图片版"):
        parse_uploaded_document("scan.pdf", _make_pdf_bytes(blank=True))

    with pytest.raises(ValueError, match="暂不支持"):
        parse_uploaded_document("bad.exe", b"mz")

    with pytest.raises(ValueError, match="15 MB"):
        parse_uploaded_document("big.txt", b"a" * (15_000_000 + 10))


def test_studio_parse_file_and_10mb_export_pptx_passthrough():
    data = _sample_export_input()
    # Build > 2.2 MB OverviewImage payload so old 2MB limit would return HTTP 413
    noise = os.urandom(900 * 900 * 3)
    img = Image.frombytes("RGB", (900, 900), noise)
    png_buf = io.BytesIO()
    img.save(png_buf, format="PNG")
    data_url = "data:image/png;base64," + base64.b64encode(png_buf.getvalue()).decode("ascii")
    assert len(data_url) > 2_100_000
    payload = data.model_dump()
    payload["overview"] = {
        "report_digest": report_digest(data.report),
        "data_url": data_url,
        "alt": "自动化测试全景图附带体积大于二兆的有效字节验证",
        "caption": "测试附图",
    }
    raw_json = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    assert len(raw_json) > 2_100_000

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=studio_app.app), base_url="http://testserver"
        ) as client:
            resp = await client.post(
                "/api/export-pptx?template_id=abu9-exec-report&compact=true",
                content=raw_json,
                headers={"Content-Type": "application/json", "Content-Length": str(len(raw_json))},
            )
            assert resp.status_code == 200
            assert resp.content[:4] == b"PK\x03\x04"

            r_docx = await client.post(
                "/api/parse-file",
                files={"file": ("brief.docx", _make_docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
            )
            assert r_docx.status_code == 200
            assert "华东大区实现回款" in r_docx.json()["text"]

            r_bad = await client.post(
                "/api/parse-file",
                files={"file": ("scan.pdf", _make_pdf_bytes(blank=True), "application/pdf")},
            )
            assert r_bad.status_code == 422

    _run(check())


@pytest.fixture
def grad_gateway_env(tmp_path, monkeypatch):
    monkeypatch.delenv("NBPPT_ADMIN_API_KEY", raising=False)
    monkeypatch.setenv("NBPPT_SHARE_SECRET", "grad-share-secret-2026")
    manager = BillingManager(str(tmp_path / "platform.db"), tmp_path / "media")
    _run(manager.initialize())
    with sqlite3.connect(manager.db_path) as db:
        db.execute(
            "INSERT INTO users(id,phone_or_email,tier,credits_available,created_at) VALUES (?,?,?,?,?)",
            ("alice", "alice", "studio", 2000, "now"),
        )
        db.execute("INSERT INTO mcp_api_keys(api_key,user_id,created_at) VALUES (?,?,?)", (KEY_G, "alice", "now"))
    ws = reports.ReportWorkspace(tmp_path / "reports")
    shares = report_shares.ShareStore(tmp_path / "report_shares")
    monkeypatch.setattr(main, "billing", manager)
    monkeypatch.setattr(reports, "workspace", ws)
    monkeypatch.setattr(main, "report_workspace", ws)
    monkeypatch.setattr(reports, "share_store", shares)
    return ws


def test_gateway_coproduce_passthrough_audit_parse_and_mcp(grad_gateway_env):
    ws = grad_gateway_env
    data = _sample_export_input()

    async def check():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://testserver"
        ) as client:
            st = ws.create("alice", data.report.title, "ai")
            ws.save(st, data)
            job_id = st["id"]

            # Audit endpoint
            ar = await client.get(
                f"/api/reports/jobs/{job_id}/pptx-audit?template_id=abu9-exec-report&compact=true",
                headers=HEADERS_G,
            )
            assert ar.status_code == 200
            aj = ar.json()
            assert aj["audit"]["passed"] is True
            assert aj["template_id"] == "abu9-exec-report"
            assert aj["compact"] is True

            # Gateway parse-file endpoint
            pr = await client.post(
                "/api/reports/parse-file",
                headers=HEADERS_G,
                files={"file": ("table.xlsx", _make_xlsx_bytes(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            )
            assert pr.status_code == 200
            assert "已完成" in pr.json()["text"]

            # MCP export_report_pptx with template_id & compact
            mcp_res = await reports.execute_report_tool(
                "alice",
                "export_report_pptx",
                {"job_id": job_id, "template_id": "yonyou-ci-bg", "compact": True},
            )
            assert "template_id=yonyou-ci-bg" in mcp_res["pptx_url"]
            assert "compact=true" in mcp_res["pptx_url"]
            assert mcp_res["audit"]["passed"] is True

            # Hub coproduce preserves template_id + compact query params in pptx_download_url
            async def fake_submit(gen_in, user):
                return {"id": "a" * 32, "status_url": f"/api/reports/jobs/{'a'*32}"}

            old_submit = main.submit_report_generation
            main.submit_report_generation = fake_submit
            try:
                cp = await client.post(
                    "/api/hub/coproduce",
                    headers=HEADERS_G,
                    json={
                        "content": "测试材料文本",
                        "template_id": "abu9-exec-report",
                        "compact": True,
                        "produce_html": True,
                    },
                )
                assert cp.status_code == 202
                body = cp.json()
                assert "template_id=abu9-exec-report" in body["pptx_download_url"]
                assert "compact=true" in body["pptx_download_url"]
                assert body["ppt_request"]["compact"] is True
            finally:
                main.submit_report_generation = old_submit

    _run(check())


def test_abu9_official_logo_embedded_on_light_and_dark_slides():
    light_logo = ROOT / "tools" / "report_studio" / "assets" / "brands" / "abu9_logo.png"
    dark_logo = ROOT / "tools" / "report_studio" / "assets" / "brands" / "abu9_logo_dark.png"
    assert light_logo.is_file() and dark_logo.is_file()
    light_sha = hashlib.sha256(light_logo.read_bytes()).hexdigest()
    dark_sha = hashlib.sha256(dark_logo.read_bytes()).hexdigest()

    data = _sample_export_input()
    raw_abu9 = export_pptx_bytes(data, compact=False, template_id="abu9-exec-report")
    audit = audit_pptx_bytes(raw_abu9)
    assert audit["passed"] is True
    with zipfile.ZipFile(io.BytesIO(raw_abu9)) as zf:
        media_hashes = {hashlib.sha256(zf.read(n)).hexdigest() for n in zf.namelist() if n.startswith("ppt/media/")}
    assert light_sha in media_hashes

    # Night theme (and dark chapter dividers when >=2 chapters) must embed the dark-mode logo
    night_data = data.model_copy(update={"theme": "night"})
    raw_abu9_dark = export_pptx_bytes(night_data, compact=False, template_id="abu9-exec-report")
    assert audit_pptx_bytes(raw_abu9_dark)["passed"] is True
    with zipfile.ZipFile(io.BytesIO(raw_abu9_dark)) as zf:
        dark_hashes = {hashlib.sha256(zf.read(n)).hexdigest() for n in zf.namelist() if n.startswith("ppt/media/")}
    assert dark_sha in dark_hashes

    prs = Presentation(io.BytesIO(raw_abu9))
    txt = "\n".join(shp.text_frame.text for sl in prs.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False))
    assert "友车科技 · 经营研究" in txt

    # Non-ABU9 templates must not accidentally embed ABU9 logos
    raw_yy = export_pptx_bytes(data, compact=True, template_id="yonyou-ci-bg")
    with zipfile.ZipFile(io.BytesIO(raw_yy)) as zf:
        yy_hashes = {hashlib.sha256(zf.read(n)).hexdigest() for n in zf.namelist() if n.startswith("ppt/media/")}
    assert light_sha not in yy_hashes and dark_sha not in yy_hashes


def test_frontend_wiring_contracts():
    studio_html = (ROOT / "tools" / "report_studio" / "static" / "index.html").read_text(encoding="utf-8")
    studio_js = (ROOT / "tools" / "report_studio" / "static" / "studio.js").read_text(encoding="utf-8")
    gw_html = (ROOT / "gateway" / "static" / "index.html").read_text(encoding="utf-8")

    assert 'id="pptx-compact"' in studio_html
    assert ".docx,.xlsx,.pptx,.pdf,.csv,.tsv" in studio_html
    assert "/api/parse-file" in studio_js
    assert "startsWith('/api/export-pptx')" in studio_js
    assert "template_id" in studio_js and "compact" in studio_js

    assert 'id="coProduceCompactCheck"' in gw_html
    assert ".docx,.xlsx,.pptx,.pdf,.csv,.tsv" in gw_html
    assert "buildReportPptxUrl" in gw_html
    assert "/api/reports/parse-file" in gw_html


def test_subscription_router_env_whitelist_and_auto_fallback(monkeypatch):
    from pydantic import BaseModel
    from gateway import subscription_router

    assert "USER" in subscription_router.ALLOWED_ENV_KEYS
    assert "SHELL" in subscription_router.ALLOWED_ENV_KEYS

    class _Ping(BaseModel):
        ok: bool

    monkeypatch.setattr(
        subscription_router,
        "detect_subscription_channels",
        lambda: {
            "agy": {"channel": "agy", "binary": "/fake/agy", "available": True, "logged_in": True, "slots": 1},
            "codex": {"channel": "codex", "binary": "/fake/codex", "available": True, "logged_in": True, "slots": 1},
            "channels": {
                "agy": {"channel": "agy", "binary": "/fake/agy", "available": True, "logged_in": True, "slots": 1},
                "codex": {"channel": "codex", "binary": "/fake/codex", "available": True, "logged_in": True, "slots": 1},
            },
        },
    )

    tried = []

    async def fake_run_once(channel, binary, prompt, model_cls, **kwargs):
        tried.append(channel)
        if channel == "agy":
            raise TimeoutError("simulated agy timeout")
        return model_cls(ok=True)

    monkeypatch.setattr(subscription_router, "_run_channel_once", fake_run_once)
    res = _run(
        subscription_router.invoke_structured_subscription(
            "ping", _Ping, role="framing", provider="auto", timeout=60
        )
    )
    assert res.ok is True
    assert tried == ["agy", "codex"]


def test_editorial_cover_metrics_and_pipe_fallback():
    base = {
        "title": "经营复盘示例",
        "subtitle": "回款与高风险项目核实",
        "summary": "保底回款 3901.7 万元，冲刺目标 4200 万元。",
        "metrics": [],
        "sources": [{"id": "S01", "label": "经营汇报", "url": "", "date": "2026-11-05", "category": "汇报", "version": "V1"}],
        "sections": [
            {
                "label": "回款结构",
                "title": "回款口径对比与高风险待收清单",
                "paragraphs": ["保底已剔除高风险待收，冲刺按年度目标安排。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "matrix",
                        "title": "业绩口径",
                        "note": "单位万元",
                        "source_ids": ["S01"],
                        "width": "full",
                        "columns": [
                            {"label": "全年目标", "unit": "万元", "direction": "none", "comparison_note": ""},
                            {"label": "保底金额", "unit": "万元", "direction": "none", "comparison_note": ""},
                        ],
                        "rows": [
                            {
                                "label": "合同签约",
                                "emphasis": False,
                                "cells": [
                                    {"value": "5300", "quote": "| 合同签约 | 5300 | 4181.8 |", "source_ids": ["S01"], "comparable": False},
                                    {"value": "4181.8", "quote": "| 合同签约 | 5300 | 4181.8 |", "source_ids": ["S01"], "comparable": False},
                                ],
                            },
                            {
                                "label": "收款",
                                "emphasis": True,
                                "cells": [
                                    {"value": "4200", "quote": "| 收款 | 4200 | 3901.7 |", "source_ids": ["S01"], "comparable": False},
                                    {"value": "3901.7", "quote": "| 收款 | 4200 | 3901.7 |", "source_ids": ["S01"], "comparable": False},
                                ],
                            },
                        ],
                    },
                    {
                        "kind": "qualified_dot",
                        "title": "高风险待收事项",
                        "note": "含约值估算",
                        "source_ids": ["S01"],
                        "width": "full",
                        "unit": "万元",
                        "basis": "截至11月5日项目清单金额口径",
                        "points": [
                            {
                                "label": "北现系统上云｜高风险",
                                "value": 396.6,
                                "relation": "exact",
                                "qualifier_quote": "396.6",
                                "quote": "| 余长虹 | 北现系统上云 | 高风险 | 396.6 | 核实验收与付款条件，跟进付款节点 |",
                                "source_ids": ["S01"],
                                "emphasis": True,
                            },
                            {
                                "label": "北汽鹏龙等｜中风险",
                                "value": 260,
                                "relation": "approx",
                                "qualifier_quote": "约260",
                                "quote": "| 孙旭 | 北汽鹏龙 | 中风险 | 约260 | 按产品和实施节点催收 |",
                                "source_ids": ["S01"],
                                "emphasis": False,
                            },
                        ],
                    },
                ],
            }
        ],
    }

    r_no_ed = Report.model_validate(base)
    kpis_fb = extract_cover_metrics(r_no_ed)
    assert len(kpis_fb) >= 3
    for km in kpis_fb:
        assert not km["quote"].startswith("|")
        assert km["quote"] not in ("396.6。", "4200。")

    with_ed = dict(
        base,
        editorial={
            "layout": "contrast",
            "question": "哪些款项能补上缺口？",
            "selection_reason": "聚焦年度收款目标与高风险待收项目估算核对。",
            "items": [
                {"ref": "sections/0/visuals/0/rows/1/cells/1", "caption": "预测已剔除高风险待收"},
                {"ref": "sections/0/visuals/1/points/0", "caption": "先核实验收与付款条件"},
            ],
            "takeaway": "逐笔核实到账日期。",
            "boundary": "估算不作承诺。",
        },
    )
    kpis_ed = extract_cover_metrics(Report.model_validate(with_ed))
    assert kpis_ed[0]["label"] == "收款 · 保底金额"
    assert kpis_ed[0]["value"] == "3901.7万元"
    assert kpis_ed[0]["quote"] == "预测已剔除高风险待收。"
    assert kpis_ed[1]["quote"] == "先核实验收与付款条件。"


def test_split_lead_clause_prefers_sentence_over_comma():
    txt = "公司评估时可结合团队实际承担的协调职责，以及历史投入记录与归属规则判断如何体现贡献。汇报提出了考核支持请求，具体调整方式仍待明确。"
    head, body = _split_lead_clause(txt)
    assert "。" not in head
    assert head.endswith("判断如何体现贡献")
    assert body.startswith("汇报提出了考核支持请求")


def test_render_mpl_qualified_dot_mixed_legend():
    qdot = QualifiedDot(
        kind="qualified_dot",
        title="待收项目",
        note="测试",
        source_ids=["S01"],
        width="full",
        unit="万元",
        basis="project amounts",
        points=[
            QualifiedPoint(label="北现上云", value=396.6, relation="exact", qualifier_quote="396.6", quote="396.6", source_ids=["S01"], emphasis=True),
            QualifiedPoint(label="北汽鹏龙", value=260.0, relation="approx", qualifier_quote="约260", quote="约260", source_ids=["S01"], emphasis=False),
        ],
    )
    png = _render_mpl_qualified_dot(qdot, _resolve_palette(_sample_export_input(), template_id="abu9-exec-report"))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 4000


def test_editorial_prose_two_column_no_boilerplate():
    report = Report.model_validate(
        {
            "title": "北汽项目群考核支持请示",
            "subtitle": "专项协调投入评估",
            "summary": "请求评估团队额外商务协调投入。",
            "metrics": [{"label": "支持事项", "value": "1 项", "quote": "北汽项目群支持事项 1 项", "source_ids": ["S01"]}],
            "sources": [{"id": "S01", "label": "汇报材料", "url": "", "date": "2026-11-05", "category": "内部汇报", "version": "V1"}],
            "sections": [
                {
                    "label": "公司支持",
                    "title": "请公司在业绩考核中评估北汽项目群的商务投入",
                    "paragraphs": [
                        "北汽项目群的商务协调投入由公司在业绩考核中单独评估。现有业绩划分对其体现不足。",
                        "公司评估时可结合协调职责和投入记录判断如何体现贡献。具体调整方式仍待明确。",
                    ],
                    "bullets": [],
                    "chart": None,
                    "visuals": [],
                    "layout": "editorial",
                    "source_ids": ["S01"],
                }
            ],
        }
    )
    raw = export_pptx_bytes(ExportInput(report=report, content="北汽项目群支持事项 1 项 日期 2026-11-05", mode="ai", theme="paper", brand_id="abu9-exec-report"), compact=True, template_id="abu9-exec-report")
    assert audit_pptx_bytes(raw)["passed"] is True
    prs = Presentation(io.BytesIO(raw))
    slide_texts = "\n".join(shp.text_frame.text for sl in prs.slides for shp in sl.shapes if getattr(shp, "has_text_frame", False))
    assert "评价尺度须由负责人" not in slide_texts
    assert "本节依据：S01" in slide_texts
    assert "评估维度与落地依据" in slide_texts


def test_refine_report_retries_on_extra_number_and_ai_report_preserves_validated(monkeypatch):
    from fastapi import HTTPException
    from tools.report_studio import business_question, diagrams, generator
    from tools.report_studio.generator import Refinement

    sample = _sample_export_input()
    long_content = (sample.content + "\n") * 80
    assert len(long_content) >= 12000

    # 1) refine_report retries once when attempt 0 introduces an ungrounded numeral, and succeeds on attempt 1
    seen_prompts = []

    async def fake_invoke_retry(prompt, model_cls, timeout, **kwargs):
        seen_prompts.append(prompt)
        if len(seen_prompts) == 1:
            return Refinement(patches=[{"path": "/sections/0/paragraphs/0", "text": "新增未披露数值999999元。"}], additions=[], notes=[])
        return Refinement(patches=[], additions=[], notes=[])

    monkeypatch.setattr(generator, "invoke", fake_invoke_retry)
    refined = _run(generator.refine_report(sample.report, long_content))
    assert len(seen_prompts) == 2
    assert "999999" in seen_prompts[1]
    assert refined.sections[0].paragraphs[0] == sample.report.sections[0].paragraphs[0]

    # 2) ai_report preserves already-validated report if refine_report returns HTTP 422
    bad_report = sample.report.model_copy(deep=True)
    bad_report.summary = "摘要擅自引入未登记数值888888元。"

    async def fake_frame(content, title, sub_invoke):
        return business_question.BusinessQuestion(
            reading_task="research_judgment",
            question="哪些关键数值有充分原文依据支撑？",
            decision="管理层据此核对推进优先级与风险边界。",
            normal_baseline="正常经营复盘需对照历史基线与合同签署节点判断进展。",
            evidence_status="source_assessment",
            supported_signal="现有材料披露了项目金额与推进期限，但缺少客户回款承诺。",
            alternative_explanations=["部分金额为内部估算，可能存在跨期验收调整。"],
            missing_evidence=["逐项目客户盖章验收确认日期及账期明细。"],
            action_if_confirmed="逐笔核实验收节点并动态更新年内回款预测。",
            rejected_premise="不能将内部推进节点等同于客户已确认的到账承诺。",
        )

    async def fake_invoke_ai(prompt, model_cls, timeout, **kwargs):
        if model_cls is Report:
            return sample.report.model_copy(deep=True)
        return model_cls.model_construct()

    async def fake_repair(rep, content, deadline=None, **kwargs):
        return rep

    async def fake_refine_422(rep, content, deadline=None, **kwargs):
        raise HTTPException(422, "simulated refine failure")

    async def fake_diagrams(rep, content, sub_invoke, deadline=None):
        return rep

    async def fake_reading(rep, content, deadline=None):
        return rep

    async def fake_editorial(rep, content, deadline=None):
        return rep

    monkeypatch.setattr(business_question, "frame_question", fake_frame)
    monkeypatch.setattr(generator, "invoke", fake_invoke_ai)
    monkeypatch.setattr(generator, "repair_report", fake_repair)
    monkeypatch.setattr(generator, "polish_chinese_narrative", fake_repair)
    monkeypatch.setattr(generator, "review_report", lambda rep, content: {"findings": [{"code": "dummy"}]})
    monkeypatch.setattr(generator, "refine_report", fake_refine_422)
    monkeypatch.setattr(diagrams, "design_diagrams", fake_diagrams)
    monkeypatch.setattr(generator, "design_reading", fake_reading)
    monkeypatch.setattr(generator, "design_editorial", fake_editorial)

    final_rep = _run(generator.ai_report(long_content, "", engine_mode="dual"))
    assert final_rep.title == sample.report.title
    assert final_rep.sections == sample.report.sections


def test_contrast_visual_native_table_and_metrics_editorial_ref():
    report = Report.model_validate(
        {
            "title": "产出与购买分歧对比",
            "subtitle": "口径拆解",
            "summary": "一季度产出下降0.2%而私人购买增长2.5%。",
            "metrics": [{"label": "失业率", "value": "4.2%", "quote": "unemployment rate 4.2%", "source_ids": ["S01"]}],
            "sources": [{"id": "S01", "label": "官方报告", "url": "", "date": "2025-06-20", "category": "披露", "version": "V1"}],
            "editorial": {
                "layout": "contrast",
                "question": "两项指标为何走向相反？",
                "selection_reason": "对比总体产出与私人需求统计口径及一次性影响因素。",
                "items": [
                    {"ref": "metrics/0", "caption": "失业率维持在低位"},
                    {"ref": "sections/0/visuals/0/rows/0/left", "caption": "库存波动拖累读数"},
                ],
                "takeaway": "私人内需仍有韧性。",
                "boundary": "统计定义不同不直接做差。",
            },
            "sections": [
                {
                    "label": "口径对照",
                    "title": "产出读数与私人购买发生分化",
                    "paragraphs": ["一季度读数出现背离，主要来自库存漏计与进口激增。"],
                    "bullets": [],
                    "chart": None,
                    "layout": "feature",
                    "source_ids": ["S01"],
                    "visuals": [
                        {
                            "kind": "contrast",
                            "title": "产出 vs 私人购买",
                            "note": "同季读数对比",
                            "source_ids": ["S01"],
                            "width": "full",
                            "left_label": "实际GDP",
                            "right_label": "私人国内购买",
                            "rows": [
                                {
                                    "label": "一季度读数",
                                    "left": {"label": "下降0.2%", "detail": "含净出口与库存变动", "nature": "recorded", "quote": "0.2", "source_ids": ["S01"]},
                                    "right": {"label": "增长2.5%", "detail": "消费与投资维持增长", "nature": "recorded", "quote": "2.5", "source_ids": ["S01"]},
                                },
                                {
                                    "label": "统计扰动",
                                    "left": {"label": "库存漏计风险", "detail": "进口激增后源数据未必全捕获", "nature": "unresolved", "quote": "0.2", "source_ids": ["S01"]},
                                    "right": {"label": "提前采购前置", "detail": "部分投资抢在关税前释放", "nature": "unresolved", "quote": "2.5", "source_ids": ["S01"]},
                                },
                            ],
                        }
                    ],
                }
            ],
        }
    )
    kpis = extract_cover_metrics(report)
    assert kpis[0]["label"] == "失业率"
    assert kpis[0]["quote"] == "失业率维持在低位。"
    raw = export_pptx_bytes(
        ExportInput(report=report, content="unemployment rate 4.2% 0.2 2.5 2025-06-20", mode="ai", theme="paper", brand_id="yonyou-ci-bg"),
        compact=True,
        template_id="yonyou-ci-bg",
    )
    audit = audit_pptx_bytes(raw)
    assert audit["passed"] is True
    assert audit["native_tables"] >= 1





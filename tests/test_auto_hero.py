"""Tests for interactive 3D/Cockpit/X-Ray automotive Hero integration and hero_style API contracts."""
import json
from pydantic import ValidationError
import pytest

from gateway.main import CoProduceRequest
from tools.report_studio.app import export_html
from tools.report_studio.models import ExportInput, GenerateInput, Report, Section, Source


CONTENT = (
    "某华东汽车门店经营诊断材料：进厂1000台，其中成交350台，流失650台。"
    "配件错配漏损40万元，工时未开足30万元，续保脱保10万元。"
)


def _auto_report() -> Report:
    return Report(
        title="华东汽车标杆店售后增效方案",
        cover_style="automotive",
        subtitle="围绕配件、工时与智能工牌推进两期增效。",
        summary="先堵配件40万元漏损，再拉升350台进厂成交率。",
        metrics=[],
        sources=[Source(id="S1", label="门店诊断台账", url="")],
        sections=[
            Section(
                label="诊断",
                title="漏损构成与流向",
                paragraphs=["进厂1000台成交350台，流失650台；配件错配漏损40万元，工时未开足30万元。"],
                bullets=["配件错配漏损40万元", "工时未开足30万元"],
                visuals=[
                    {
                        "kind": "concentration",
                        "title": "毛利漏损帕累托",
                        "unit": "万元",
                        "basis": "同一诊断口径下的月度漏损金额",
                        "items": [
                            {"label": "配件错配", "value": 40, "quote": "配件错配漏损40万元", "source_ids": ["S1"]},
                            {"label": "工时未开足", "value": 30, "quote": "工时未开足30万元", "source_ids": ["S1"]},
                            {"label": "续保脱保", "value": 10, "quote": "续保脱保10万元", "source_ids": ["S1"]},
                        ],
                        "source_ids": ["S1"],
                    },
                    {
                        "kind": "measured_flow",
                        "title": "进厂车辆转化流向",
                        "unit": "台",
                        "basis": "10月全量进厂台次流向统计",
                        "nodes": [
                            {"id": "arrived", "label": "进厂基盘", "stage": 0},
                            {"id": "settled", "label": "结算成交", "stage": 1},
                            {"id": "lost", "label": "流失未成交", "stage": 1},
                        ],
                        "links": [
                            {"source": "arrived", "target": "settled", "value": 350, "quote": "其中成交350台", "source_ids": ["S1"]},
                            {"source": "arrived", "target": "lost", "value": 650, "quote": "流失650台", "source_ids": ["S1"]},
                        ],
                        "source_ids": ["S1"],
                    },
                ],
                source_ids=["S1"],
            )
        ],
    )


def test_hero_style_model_validation():
    for style in ("auto", "3d", "cockpit", "xray", "editorial"):
        gi = GenerateInput(content=CONTENT, hero_style=style)
        ei = ExportInput(report=_auto_report(), content=CONTENT, hero_style=style)
        cp = CoProduceRequest(content=CONTENT, hero_style=style)
        assert gi.hero_style == style
        assert ei.hero_style == style
        assert cp.hero_style == style

    assert GenerateInput(content=CONTENT).hero_style == "auto"
    assert ExportInput(report=_auto_report(), content=CONTENT).hero_style == "auto"
    assert CoProduceRequest(content=CONTENT).hero_style == "auto"

    for cls in (GenerateInput, CoProduceRequest):
        with pytest.raises(ValidationError):
            cls(content=CONTENT, hero_style="invalid_hero")


def test_export_html_bundles_auto_hero_offline_and_escapes_xss():
    report = _auto_report()
    for style in ("3d", "cockpit", "xray", "editorial"):
        html = export_html(
            ExportInput(
                report=report,
                content=CONTENT,
                mode="ai",
                brand_id="yonyou-ci-bg",
                hero_style=style,
            )
        )
        assert '<script src=' not in html
        assert '<link rel="stylesheet"' not in html
        assert 'ReportAutoHero' in html
        assert '.auto-hero-studio' in html
        assert f'"hero_style": "{style}"' in html

    xss_report = _auto_report()
    xss_report.sections[0].title = '</script><img src=x onerror="alert(1)">'
    html_xss = export_html(ExportInput(report=xss_report, content=CONTENT, hero_style="cockpit"))
    assert '</script><img' not in html_xss
    assert '\\u003c/script>' in html_xss

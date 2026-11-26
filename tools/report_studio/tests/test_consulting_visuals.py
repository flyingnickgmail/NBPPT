"""Tests for the 5 consulting visuals, strict anti-hallucination bounds, brand override, and presentation mode."""
import json
import pytest
from pydantic import ValidationError

from tools.report_studio.app import export_html
from tools.report_studio.chart_design import recommend_design
from tools.report_studio.models import ExportInput, Report, Section, Source


CONTENT = (
    "门店诊断材料：A项漏损40万元，B项漏损30万元，C项漏损10万元。"
    "Q1批次3个月留存64%，Q2批次3个月留存69%。"
    "中性预测80万元，保守65万元，乐观95万元。"
    "进厂1000台，其中成交350台，流失650台。"
    "当前工位利用率61.4%，单车产值基准2000元。"
)


def _base_report(visuals):
    return Report(
        title="咨询诊断动态报告",
        subtitle="五类新增交互图种与双态演播测试",
        summary="基于原文基线的多维分析与受控推演。",
        metrics=[],
        sources=[Source(id="S1", label="原始诊断台账", url="")],
        sections=[
            Section(
                label="诊断",
                title="核心漏损与敏感性推演",
                paragraphs=["本节校验新增五类图种。"],
                bullets=["逐字引文校验", "支持全屏路演与品牌换肤"],
                visuals=visuals,
                source_ids=["S1"],
            )
        ],
    )


def _all_five_visuals():
    return [
        {
            "kind": "concentration",
            "title": "漏损来源帕累托分布",
            "unit": "万元",
            "basis": "同一诊断口径下的月度漏损金额",
            "items": [
                {"label": "A项漏损", "value": 40, "quote": "A项漏损40万元", "source_ids": ["S1"]},
                {"label": "B项漏损", "value": 30, "quote": "B项漏损30万元", "source_ids": ["S1"]},
                {"label": "C项漏损", "value": 10, "quote": "C项漏损10万元", "source_ids": ["S1"]},
            ],
            "source_ids": ["S1"],
        },
        {
            "kind": "cohort",
            "title": "批次留存队列热图",
            "unit": "%",
            "basis": "同批次首修车主第3个月返厂率",
            "periods": ["M3", "M6"],
            "rows": [
                {
                    "label": "Q1批次",
                    "size": "500台",
                    "cells": [
                        {"label": "M3", "value": 64, "quote": "Q1批次3个月留存64%", "source_ids": ["S1"]},
                        None,
                    ],
                },
                {
                    "label": "Q2批次",
                    "size": "520台",
                    "cells": [
                        {"label": "M3", "value": 69, "quote": "Q2批次3个月留存69%", "source_ids": ["S1"]},
                        None,
                    ],
                },
            ],
            "source_ids": ["S1"],
        },
        {
            "kind": "scenario_range",
            "title": "试点月度改善区间",
            "unit": "万元",
            "basis": "不同执行率下的月度改善情景范围",
            "points": [
                {"label": "基线", "low": 40, "base": 40, "high": 40, "observed": True, "quote": "A项漏损40万元", "source_ids": ["S1"]},
                {"label": "试点M1", "low": 65, "base": 80, "high": 95, "observed": False, "quote": "中性预测80万元，保守65万元，乐观95万元", "source_ids": ["S1"]},
            ],
            "source_ids": ["S1"],
        },
        {
            "kind": "measured_flow",
            "title": "进厂车辆转化流向",
            "unit": "台",
            "basis": "10月全量进厂台次流向统计",
            "nodes": [
                {"id": "intake", "label": "进厂基盘", "stage": 0},
                {"id": "won", "label": "成交", "stage": 1},
                {"id": "lost", "label": "流失", "stage": 1},
            ],
            "links": [
                {"source": "intake", "target": "won", "value": 350, "quote": "其中成交350台", "source_ids": ["S1"]},
                {"source": "intake", "target": "lost", "value": 650, "quote": "流失650台", "source_ids": ["S1"]},
            ],
            "source_ids": ["S1"],
        },
        {
            "kind": "scenario_calculator",
            "title": "工位调度与产值 What-If 测算器",
            "baselines": [
                {"id": "util", "label": "工位利用率", "value": 61.4, "unit": "%", "quote": "当前工位利用率61.4%", "source_ids": ["S1"]},
                {"id": "arpu", "label": "单车产值", "value": 2000, "unit": "元", "quote": "单车产值基准2000元", "source_ids": ["S1"]},
            ],
            "levers": [
                {"id": "divert", "label": "午后预约分流比例", "unit": "%", "min_value": 0, "max_value": 30, "default_value": 10, "step": 1},
                {"id": "lift", "label": "标准话术提升幅度", "unit": "%", "min_value": 0, "max_value": 25, "default_value": 5, "step": 1},
            ],
            "outputs": [
                {"label": "模拟工位利用率", "unit": "%", "base_ref": "util", "lever_ref": "divert", "formula": "linear_add", "factor": 0.6},
                {"label": "模拟单车产值", "unit": "元", "base_ref": "arpu", "lever_ref": "lift", "formula": "percent_lift", "factor": 1.0},
            ],
            "source_ids": ["S1"],
        },
    ]


def test_all_five_consulting_visuals_export_offline_with_brand_and_presentation():
    report = _base_report(_all_five_visuals())
    data = ExportInput(report=report, content=CONTENT, mode="ai", brand_id="yonyou-ci-bg")
    html = export_html(data)

    assert '<script src=' not in html
    assert '<link rel="stylesheet"' not in html
    assert 'ReportConsulting' in html
    assert 'ReportPresentation' in html
    assert '全屏路演' in html
    assert '#0052D9' in html
    assert '/Users/flyignick' not in html

    designs = recommend_design(report)
    assert [d["recipe"] for d in designs] == [
        "pareto_concentration",
        "cohort_heatmap",
        "scenario_fan",
        "sankey_flow",
        "what_if_sandbox",
    ]


def test_consulting_visuals_reject_bad_bounds_quotes_and_refs():
    # 1. Negative concentration value
    v_conc = _all_five_visuals()[0]
    v_conc["items"][0]["value"] = -5
    with pytest.raises(ValueError, match="非负"):
        export_html(ExportInput(report=_base_report([v_conc]), content=CONTENT))

    # 2. Cohort row length mismatch (3 periods vs 2 cells)
    v_coh = _all_five_visuals()[1]
    v_coh["periods"].append("M9")
    with pytest.raises(ValueError, match="时间列数一致"):
        export_html(ExportInput(report=_base_report([v_coh]), content=CONTENT))

    # 3. Scenario ordering violation (low > base)
    v_sc = _all_five_visuals()[2]
    v_sc["points"][1]["low"] = 90
    with pytest.raises(ValueError, match="下限 <= 中性 <= 上限"):
        export_html(ExportInput(report=_base_report([v_sc]), content=CONTENT))

    # 4. Measured flow backward stage
    v_flow = _all_five_visuals()[3]
    v_flow["links"][0]["source"], v_flow["links"][0]["target"] = "won", "intake"
    with pytest.raises(ValueError, match="更后阶段"):
        export_html(ExportInput(report=_base_report([v_flow]), content=CONTENT))

    # 5. Calculator bad base_ref or arbitrary field
    v_calc = _all_five_visuals()[4]
    v_calc["outputs"][0]["base_ref"] = "missing_ref"
    with pytest.raises(ValueError, match="不存在的基线"):
        export_html(ExportInput(report=_base_report([v_calc]), content=CONTENT))

    v_calc_js = _all_five_visuals()[4]
    v_calc_js["js"] = "alert(1)"
    with pytest.raises(ValidationError):
        _base_report([v_calc_js])

    # 6. Fabricated baseline quote
    v_calc_bad_q = _all_five_visuals()[4]
    v_calc_bad_q["baselines"][0]["value"] = 88.8
    with pytest.raises(ValueError, match="引文"):
        export_html(ExportInput(report=_base_report([v_calc_bad_q]), content=CONTENT))


def test_xss_escaping_in_new_visuals():
    v = _all_five_visuals()[0]
    attack = '</script><img src=x onerror="alert(1)">'
    v["title"] = attack
    html = export_html(ExportInput(report=_base_report([v]), content=CONTENT))
    assert attack not in html
    assert '\\u003c/script>' in html

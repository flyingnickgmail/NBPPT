"""Comprehensive Unit & Export Tests for Rich Visuals (pptx_visuals + pptx_exporter)."""
from __future__ import annotations

import io
import json
import pathlib
import zipfile

from pptx import Presentation

from tools.report_studio.models import ExportInput, Report
from tools.report_studio.pptx_exporter import _resolve_palette, audit_pptx_bytes, export_pptx_bytes
from tools.report_studio.pptx_visuals import (
    render_mpl_bar_smart,
    render_mpl_comparison_smart,
    render_mpl_matrix_companion,
    render_mpl_mechanism_swimlane,
    render_mpl_multiseries_smart,
    render_mpl_process_flow,
    render_mpl_relation_graph,
    render_mpl_roadmap_gantt,
    render_mpl_targets_bullet,
    render_mpl_worldmap_geo,
)

ROOT = pathlib.Path("/Users/wangliang/00-CODE/NB-Work/NB-PPT")


def build_rich_gallery_export_input(theme: str = "paper", brand_id: str = "abu9-exec-report") -> ExportInput:
    """Build a fully evidence-grounded ExportInput exercising all new chart & diagram forms."""
    quotes = [
        "发布日期：2026-11-18。",
        "年度售后产值目标从基线 3,800 万元提升至 4,500 万元。",
        "一次性工单流失率目标从基线 18.5% 压降至 12.0%。",
        "高风险客户回访覆盖率目标 95%，现状未单列。",
        "2026Q1 由张敏负责智能工牌全员配发与录音质检上线（已有实绩）。",
        "2026Q1 至 2026Q2 由李强牵头完成备件预测模型试点及闭环跟踪（规划建议）。",
        "2026Q2 由李强组织 4S 店长月度复盘机制落地（规划建议）。",
        "2026Q3 由王磊完成重点门店二期扩面与绩效绑定（规划建议）。",
        "智能工牌拾音已上线并稳定采集对话，语音转写与语义质检（拟推进）输出未成交原因标签，待验证环节核对离店挽回真实转化率。",
        "俄罗斯市场 2025 年终端交付 48,000 台；巴西市场 2025 年零售 36,500 台；泰国市场罗勇工厂本地化产能 22,000 台/年；澳大利亚市场 2025 年销售 19,200 台。",
        "进厂登记后依次完成环车检查、透明报价单确认、施工派工与离店回访闭环。",
        "对比去年12月与今年4月：华东区回款完成率从 78.2% 升至 92.4%；华北区从 74.0% 升至 85.5%；西南区从 68.5% 升至 81.2%；华南区从 82.0% 降至 79.4%。",
        "同比增量表现：新能源售后 +420 万元，配件精品 +185 万元，传统机修 -130 万元，延保续保 -65 万元。",
        "四家门店 2026-01 至 2026-05 月度一次修复率(%)：旗舰店 88.2、89.5、90.1、91.8、93.0；华东二店 82.0、83.5、缺测、86.4、87.9；华北中心 79.5、80.8、81.2、82.6、84.0；西南旗舰 76.4、78.0、79.1、80.5、82.1。",
        "经营全局入口连接回款抓手与锁定转签；回款抓手覆盖高风险清单，但线索阶段不纳入保底统计（明确排除）。",
        "职责清单与集合：工牌终端负责前端拾音（排除自动审批）；质检引擎涵盖合规筛查与异议提取；店长看板覆盖督办追踪（不替代财务对账）。",
        "关键结论分面：工牌录音已累计覆盖 86% 工单（材料记载）；拟在 Q2 建立红黄牌督办（方案建议）；跨年到账边界仍待客户盖章确认（待核实）。",
        "整车经营体征：实测进厂 12,400 台次，单车产值 3,180 元，脱保回流率 28.4%，高客诉率 1.9%。",
        "三步闭环顺序明确：先做录音触发识别，再做 48 小时主动跟进，最后完成复购回厂核销。",
        "三层能力架构：最顶层为集团经营驾驶舱，中间层为店长工单中枢，底层为一线工牌声纹采集端。",
        "权限治理三阶成熟梯队：第一阶试点门店单店观察，第二阶区域中心双周对标，第三阶全网推广纳入考核。",
        "| 项目组 | 全年目标 | 保底金额 | 保底占目标 | 冲刺金额 | 冲刺占目标 | 较上月变动 |\n"
        "| 华东大区 | 5000 | 4200 | 84.0% | 4650 | 93.0% | +320.5 |\n"
        "| 华北大区 | 3000 | 2350 | 78.3% | 2600 | 86.7% | -85.0 |\n"
        "| 西南大区 | 2000 | 1840 | 92.0% | 1980 | 99.0% | +142.0 |",
    ]
    content = "\n".join(quotes)
    s01 = [{"id": "S01", "label": "综合业务实测汇编与复盘底表", "url": "", "date": "2026-11-18", "category": "经营实测", "version": "V1"}]

    report_dict = {
        "title": "全场景智能图表与语义图解能力验证集",
        "subtitle": "涵盖目标轨、泳道甘特、小多图分面、哑铃位移与全部五类图解形态",
        "summary": "年度售后产值目标 4,500 万元（基线 3,800 万元），新能源售后同比增量 +420 万元，高风险回访覆盖率目标 95%。",
        "metrics": [
            {"label": "售后产值目标", "value": "4,500万元", "quote": quotes[1], "source_ids": ["S01"]},
            {"label": "工牌覆盖工单", "value": "86%", "quote": quotes[16], "source_ids": ["S01"]},
            {"label": "新能源增量", "value": "+420万元", "quote": quotes[12], "source_ids": ["S01"]},
            {"label": "高客诉率", "value": "1.9%", "quote": quotes[17], "source_ids": ["S01"]},
        ],
        "sources": s01,
        "sections": [
            {
                "label": "目标差距",
                "title": "产值上冲、流失压降与覆盖缺口同步锁定",
                "paragraphs": [
                    "年度售后产值目标从基线 3,800 万元提升至 4,500 万元，同时压降工单流失并补齐回访盲区。",
                    "产值提升锚点清晰：高价值新能源与回厂维修共同支撑全年增量缺口收口。",
                ],
                "bullets": ["缺口管理口径：每项核心指标独立标尺对照基线，避免不同单位混轴误读。"],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "targets",
                        "title": "三项核心年度目标各自锚定独立尺度",
                        "note": "含可量化基线项与待补基线（未单列）项目，不跨单位混轴。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "items": [
                            {"label": "售后总产值", "baseline": "3,800", "target": "4,500", "unit": "万元", "direction": "up", "quote": quotes[1], "source_ids": ["S01"]},
                            {"label": "工单流失率", "baseline": "18.5%", "target": "12.0%", "unit": "比例", "direction": "down", "quote": quotes[2], "source_ids": ["S01"]},
                            {"label": "高风险回访", "baseline": "未单列", "target": "95%", "unit": "覆盖率", "direction": "up", "quote": quotes[3], "source_ids": ["S01"]},
                        ],
                    }
                ],
            },
            {
                "label": "泳道甘特",
                "title": "分责任人里程碑区隔已实绩动作与拟规划节点",
                "paragraphs": [
                    "2026Q1 起由张敏先落工牌质检，李强与王磊分跨 Q1-Q3 推进试点与扩面。",
                    "实施节奏前后衔接：先跑通单店录音拾取，再推进预测备件与月度督办闭环。",
                ],
                "bullets": ["实绩与规划边界：实心节点代表已上线事实，虚框与虚线带为后续规划建议。"],
                "chart": None,
                "layout": "editorial",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "roadmap",
                        "title": "Q1-Q3 跨团队分泳道推进路线",
                        "note": "区分已有实绩（实心）与规划建议（空心虚框），支持跨期条带。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "periods": ["2026Q1", "2026Q2", "2026Q3"],
                        "milestones": [
                            {"lane": "张敏", "period": "2026Q1", "end_period": "", "label": "智能工牌全员上线", "status": "observed", "quote": quotes[4], "source_ids": ["S01"]},
                            {"lane": "李强", "period": "2026Q1", "end_period": "2026Q2", "label": "备件预测模型试点跟踪", "status": "proposal", "quote": quotes[5], "source_ids": ["S01"]},
                            {"lane": "李强", "period": "2026Q2", "end_period": "", "label": "店长月度复盘落地", "status": "proposal", "quote": quotes[6], "source_ids": ["S01"]},
                            {"lane": "王磊", "period": "2026Q3", "end_period": "", "label": "重点门店二期扩面", "status": "proposal", "quote": quotes[7], "source_ids": ["S01"]},
                        ],
                    }
                ],
            },
            {
                "label": "双向增量",
                "title": "新能源与精品增长拉动，机修延保承压分化",
                "paragraphs": ["同比增量分项中，新能源售后 (+420 万元) 领涨，机修 (-130 万元) 需专项拆解。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "bar",
                        "title": "各业务线同比增减分化明显",
                        "note": "正负混排自动切分零轴双向水平条图。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "unit": "万元",
                        "steps": [],
                        "points": [
                            {"label": "新能源售后", "value": 420.0, "quote": quotes[12], "source_ids": ["S01"]},
                            {"label": "配件精品", "value": 185.0, "quote": quotes[12], "source_ids": ["S01"]},
                            {"label": "延保续保", "value": -65.0, "quote": quotes[12], "source_ids": ["S01"]},
                            {"label": "传统机修", "value": -130.0, "quote": quotes[12], "source_ids": ["S01"]},
                        ],
                    },
                    {
                        "kind": "comparison",
                        "title": "四大区域回款完成率位移对比",
                        "note": "超过3行自动切换水平哑铃位移图并右列直标 Δ。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "unit": "%",
                        "before_label": "去年12月",
                        "after_label": "今年4月",
                        "rows": [
                            {"label": "华东区", "before": {"label": "去年12月", "value": 78.2, "quote": quotes[11], "source_ids": ["S01"]}, "after": {"label": "今年4月", "value": 92.4, "quote": quotes[11], "source_ids": ["S01"]}},
                            {"label": "华北区", "before": {"label": "去年12月", "value": 74.0, "quote": quotes[11], "source_ids": ["S01"]}, "after": {"label": "今年4月", "value": 85.5, "quote": quotes[11], "source_ids": ["S01"]}},
                            {"label": "西南区", "before": {"label": "去年12月", "value": 68.5, "quote": quotes[11], "source_ids": ["S01"]}, "after": {"label": "今年4月", "value": 81.2, "quote": quotes[11], "source_ids": ["S01"]}},
                            {"label": "华南区", "before": {"label": "去年12月", "value": 82.0, "quote": quotes[11], "source_ids": ["S01"]}, "after": {"label": "今年4月", "value": 79.4, "quote": quotes[11], "source_ids": ["S01"]}},
                        ],
                    },
                ],
            },
            {
                "label": "小多图面",
                "title": "四家门店连续五个月一次修复率稳步上行",
                "paragraphs": [
                    "四家门店五个月一次修复率稳步抬升，其中旗舰店 5 月达 93.0% 领跑全网。",
                    "华东二店缺测月份真实断线留白，不做平滑插值，兼顾跨店参照与细节分辨。",
                ],
                "bullets": ["共同基准对照：各分面共享 75%~95% 同尺度纵轴，淡灰参照线标出全网水平。"],
                "chart": None,
                "layout": "feature",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "multiseries",
                        "title": "四店 2026-01~05 一次修复率分面走势",
                        "note": "同尺度共享 Y 轴 + 灰线背景参照，缺失点真实断线不插值。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "display": "line",
                        "unit": "%",
                        "categories": ["2026-01", "2026-02", "2026-03", "2026-04", "2026-05"],
                        "basis": "各门店月度实绩一次性修复占比",
                        "observation": "observed",
                        "series": [
                            {"label": "旗舰店", "definition": "标杆直营旗舰店", "points": [{"label": "2026-01", "value": 88.2, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-02", "value": 89.5, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-03", "value": 90.1, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-04", "value": 91.8, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-05", "value": 93.0, "quote": quotes[13], "source_ids": ["S01"]}]},
                            {"label": "华东二店", "definition": "华东试点店", "points": [{"label": "2026-01", "value": 82.0, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-02", "value": 83.5, "quote": quotes[13], "source_ids": ["S01"]}, None, {"label": "2026-04", "value": 86.4, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-05", "value": 87.9, "quote": quotes[13], "source_ids": ["S01"]}]},
                            {"label": "华北中心", "definition": "华北区域中心", "points": [{"label": "2026-01", "value": 79.5, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-02", "value": 80.8, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-03", "value": 81.2, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-04", "value": 82.6, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-05", "value": 84.0, "quote": quotes[13], "source_ids": ["S01"]}]},
                            {"label": "西南旗舰", "definition": "西南重点门店", "points": [{"label": "2026-01", "value": 76.4, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-02", "value": 78.0, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-03", "value": 79.1, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-04", "value": 80.5, "quote": quotes[13], "source_ids": ["S01"]}, {"label": "2026-05", "value": 82.1, "quote": quotes[13], "source_ids": ["S01"]}]},
                        ],
                    }
                ],
            },
            {
                "label": "泳道机理",
                "title": "语音采集、AI质检与店长复盘三道防线耦合运转",
                "paragraphs": ["跨部门泳道图清晰标注已披露实绩、拟建议动作与待验证环节之间的业务传递链。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "mechanism",
                        "title": "工牌拾音到离店挽回因果泳道图",
                        "note": "区分实框已披露、虚框拟建议、点框待验证。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "lanes": ["一线工牌", "AI质检", "店长闭环"],
                        "nodes": [
                            {"label": "智能工牌拾音", "lane": 0, "stage": 0, "status": "observed", "detail": "稳定采集对话", "quote": quotes[8], "source_ids": ["S01"]},
                            {"label": "语音转写质检", "lane": 1, "stage": 1, "status": "proposal", "detail": "未成交标签提取", "quote": quotes[8], "source_ids": ["S01"]},
                            {"label": "离店挽回转化", "lane": 2, "stage": 2, "status": "unknown", "detail": "待核对真实转化", "quote": quotes[8], "source_ids": ["S01"]},
                        ],
                        "links": [
                            {"from": 0, "to": 1, "label": "实时推流", "quote": quotes[8], "source_ids": ["S01"]},
                            {"from": 1, "to": 2, "label": "输出标签", "quote": quotes[8], "source_ids": ["S01"]},
                        ],
                    },
                    {
                        "kind": "worldmap",
                        "title": "海外四国交付与本地产能分布",
                        "note": "离线矢量轮廓 + 等大节点标示。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "places": [
                            {"country": "RUS", "label": "终端交付", "value": "48,000 台", "quote": quotes[9], "source_ids": ["S01"]},
                            {"country": "BRA", "label": "终端零售", "value": "36,500 台", "quote": quotes[9], "source_ids": ["S01"]},
                            {"country": "THA", "label": "罗勇产能", "value": "22,000 台/年", "quote": quotes[9], "source_ids": ["S01"]},
                            {"country": "AUS", "label": "年度销售", "value": "19,200 台", "quote": quotes[9], "source_ids": ["S01"]},
                        ],
                    },
                ],
            },
            {
                "label": "矩阵附图",
                "title": "华东西南贡献正向增长，华北回调拖累整体达成",
                "paragraphs": [
                    "保底率分化明显：西南大区 92.0% 接近满额，华东 84.0% 稳居核心，华北 78.3% 仍存差距。",
                    "月度环比分化加剧：华东 +320.5 万元与西南 +142.0 万元形成净增量，华北回调 -85.0 万元需专项复盘。",
                ],
                "bullets": ["三大战区较上月变动由右侧双向差值附图直观标示正负方向。"],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "matrix",
                        "title": "三大战区目标达成与较上月变动",
                        "note": "右侧自动派生较上月变动双向附图。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "columns": [
                            {"label": "全年目标", "unit": "万元", "direction": "none", "comparison_note": ""},
                            {"label": "保底占目标", "unit": "%", "direction": "higher", "comparison_note": "同口径目标达成比例，越高越好。"},
                            {"label": "较上月变动", "unit": "万元", "direction": "none", "comparison_note": ""},
                        ],
                        "rows": [
                            {"label": "华东大区", "emphasis": True, "cells": [{"value": "5000", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "84.0%", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "+320.5", "quote": quotes[21], "source_ids": ["S01"]}]},
                            {"label": "华北大区", "emphasis": False, "cells": [{"value": "3000", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "78.3%", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "-85.0", "quote": quotes[21], "source_ids": ["S01"]}]},
                            {"label": "西南大区", "emphasis": False, "cells": [{"value": "2000", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "92.0%", "quote": quotes[21], "source_ids": ["S01"]}, {"value": "+142.0", "quote": quotes[21], "source_ids": ["S01"]}]},
                        ],
                    }
                ],
            },
            {
                "label": "归属证据",
                "title": "组件归属点阵与分面证据牌明确职责及边界",
                "paragraphs": ["用●/✕/○区分涉及、排除与未明确职责，不以沉默臆测排除。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "membership",
                        "title": "三大组件能力与排除边界点阵",
                        "note": "仅明确排除写✕，未及处保留○。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "sets": ["前端拾音", "合规质检", "财务对账"],
                        "items": [
                            {"label": "工牌终端", "detail": "负责前端拾音", "relations": [{"set_index": 0, "relation": "included", "quote": quotes[15], "source_ids": ["S01"]}, {"set_index": 2, "relation": "excluded", "quote": quotes[15], "source_ids": ["S01"]}]},
                            {"label": "质检引擎", "detail": "合规筛查", "relations": [{"set_index": 1, "relation": "included", "quote": quotes[15], "source_ids": ["S01"]}]},
                            {"label": "店长看板", "detail": "督办追踪", "relations": [{"set_index": 2, "relation": "excluded", "quote": quotes[15], "source_ids": ["S01"]}]},
                        ],
                    },
                    {
                        "kind": "evidence_strip",
                        "title": "关键结论分面核验卡",
                        "note": "严格标注已记载、建议与待核实。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "items": [
                            {"label": "工牌覆盖率 86%", "detail": "工牌录音已累计覆盖 86% 工单", "nature": "recorded", "quote": quotes[16], "source_ids": ["S01"]},
                            {"label": "建立红黄牌督办", "detail": "拟在 Q2 建立红黄牌督办机制", "nature": "proposed", "quote": quotes[16], "source_ids": ["S01"]},
                            {"label": "跨年到账边界", "detail": "跨年到账边界仍待客户盖章确认", "nature": "unresolved", "quote": quotes[16], "source_ids": ["S01"]},
                        ],
                    },
                ],
            },
            {
                "label": "五维图解",
                "title": "语义层级架构与成熟度阶梯完整落图",
                "paragraphs": ["分层剖面视图与三阶成熟度阶梯清晰区隔集团驾驶舱、门店调度与一线采集边界。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "diagram",
                        "form": "layers",
                        "title": "三层数字化经营架构",
                        "note": "严格依据原文分层口径标示上下归属。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "question": "各系统分别处于哪一层？",
                        "rationale": "清晰区分集团决策层、门店调度层与一线声纹采集层。",
                        "order_quote": quotes[19],
                        "nodes": [
                            {"label": "集团经营驾驶舱", "detail": "最顶层经营决策视图", "nature": "recorded", "quote": quotes[19], "source_ids": ["S01"], "scope": "决策层"},
                            {"label": "店长工单中枢", "detail": "中间层工单派发调度", "nature": "proposed", "quote": quotes[19], "source_ids": ["S01"], "scope": "管理层"},
                            {"label": "一线工牌采集端", "detail": "底层一线声纹数据采集", "nature": "recorded", "quote": quotes[19], "source_ids": ["S01"], "scope": "采集层"},
                        ],
                        "edges": [],
                    },
                    {
                        "kind": "diagram",
                        "form": "ladder",
                        "title": "权限推广三阶梯队",
                        "note": "逐级递升，本期试点不跃阶。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "question": "治理机制如何分阶推进？",
                        "rationale": "以渐进梯级展示单店试点到全网推广的递进路径。",
                        "order_quote": quotes[20],
                        "nodes": [
                            {"label": "试点单店观察", "detail": "第一阶单店验证跑通", "nature": "recorded", "quote": quotes[20], "source_ids": ["S01"], "scope": "一阶"},
                            {"label": "区域双周对标", "detail": "第二阶区域中心对标", "nature": "proposed", "quote": quotes[20], "source_ids": ["S01"], "scope": "二阶"},
                            {"label": "全网纳入考核", "detail": "第三阶全网推广并考核", "nature": "proposed", "quote": quotes[20], "source_ids": ["S01"], "scope": "三阶"},
                        ],
                        "edges": [],
                    },
                ],
            },
            {
                "label": "车载流程",
                "title": "进厂顺序闭环与核心经营体征一目了然",
                "paragraphs": ["同页串联录音触发跟进复购的三步闭环与单店售后核心经营体征指标。"],
                "bullets": [],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "diagram",
                        "form": "sequence",
                        "title": "线索识别到复购核销三步闭环",
                        "note": "严格按原文顺序串联识别、跟进与核销环节。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "question": "工牌如何闭环促回流？",
                        "rationale": "顺次呈现识别、跟进与核销的因果顺序。",
                        "order_quote": quotes[18],
                        "nodes": [
                            {"label": "录音触发识别", "detail": "先做录音识别关键诉求", "nature": "recorded", "quote": quotes[18], "source_ids": ["S01"], "scope": "步骤一"},
                            {"label": "主动跟进回访", "detail": "48小时内主动跟进触达", "nature": "proposed", "quote": quotes[18], "source_ids": ["S01"], "scope": "步骤二"},
                            {"label": "复购回厂核销", "detail": "最后完成复购回厂核销", "nature": "proposed", "quote": quotes[18], "source_ids": ["S01"], "scope": "步骤三"},
                        ],
                        "edges": [
                            {"origin": 0, "target": 1, "label": "派单", "meaning": "sequence", "quote": quotes[18], "source_ids": ["S01"]},
                            {"origin": 1, "target": 2, "label": "核销", "meaning": "sequence", "quote": quotes[18], "source_ids": ["S01"]},
                        ],
                    },
                    {
                        "kind": "car",
                        "title": "整车售后核心经营体征",
                        "note": "集中展示单店进厂台次、单车产值与客诉体征。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "metrics": [
                            {"label": "实测进厂台次", "value": "12,400 台次", "quote": quotes[17], "source_ids": ["S01"]},
                            {"label": "单车产值", "value": "3,180 元", "quote": quotes[17], "source_ids": ["S01"]},
                            {"label": "脱保回流率", "value": "28.4%", "quote": quotes[17], "source_ids": ["S01"]},
                            {"label": "高客诉率", "value": "1.9%", "quote": quotes[17], "source_ids": ["S01"]},
                        ],
                    },
                ],
            },
            {
                "label": "关系图谱",
                "title": "经营全局抓手、锁定转签与线索排除边界清晰落网",
                "paragraphs": [
                    "多节点语义网络按连接关系自动分层：全局入口分流至优先回款与锁定转签两路。",
                    "明确划定排除边界：回款抓手剔除早期线索阶段，防止未收敛口径虚增保底盘。",
                ],
                "bullets": ["网络层级清晰区隔已实绩基准（实框）与拟建议动作/排除口径（虚框高亮）。"],
                "chart": None,
                "layout": "split",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "diagram",
                        "form": "relation",
                        "title": "经营抓手与排除口径网络",
                        "note": "基于节点连接自动拓扑分层。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "question": "哪些抓手进入保底、哪些排除？",
                        "rationale": "节点网络直观对比纳入与排除关系。",
                        "order_quote": "",
                        "nodes": [
                            {"label": "经营全局入口", "detail": "总览年度目标结构", "nature": "recorded", "quote": quotes[14], "source_ids": ["S01"], "scope": "入口"},
                            {"label": "回款抓手", "detail": "高风险清单优先回款", "nature": "proposed", "quote": quotes[14], "source_ids": ["S01"], "scope": "优先"},
                            {"label": "锁定转签", "detail": "推进锁定合同落签", "nature": "recorded", "quote": quotes[14], "source_ids": ["S01"], "scope": "保底"},
                            {"label": "线索排除", "detail": "明确排除出保底统计", "nature": "recorded", "quote": quotes[14], "source_ids": ["S01"], "scope": "排除"},
                        ],
                        "edges": [
                            {"origin": 0, "target": 1, "label": "优先推进", "meaning": "related", "quote": quotes[14], "source_ids": ["S01"]},
                            {"origin": 0, "target": 2, "label": "同步转签", "meaning": "related", "quote": quotes[14], "source_ids": ["S01"]},
                            {"origin": 1, "target": 3, "label": "剔除线索", "meaning": "related", "quote": quotes[14], "source_ids": ["S01"]},
                        ],
                    },
                ],
            },
            {
                "label": "接车流程",
                "title": "进厂登记、环车检查到离店回访五步标准闭环",
                "paragraphs": [
                    "标准接车动线将进厂建档、环车体检、透明报价、派工施工与离店回访串联成闭环。",
                    "跨排换向采用规整通道连线引导阅读，确保首尾衔接顺滑且无文字遮挡。",
                ],
                "bullets": ["五个接车步骤均对应标准化操作节点，强化进店首触达与离店复盘。"],
                "chart": None,
                "layout": "editorial",
                "source_ids": ["S01"],
                "visuals": [
                    {
                        "kind": "flow",
                        "title": "单车进厂标准接车流程",
                        "note": "五步顺序流程卡片，正交转折箭头衔接上下两排。",
                        "source_ids": ["S01"],
                        "width": "full",
                        "unit": "步骤",
                        "points": [],
                        "steps": ["进厂登记建档", "环车完整检查", "透明报价确认", "智能派工施工", "离店回访闭环"],
                    },
                ],
            },
        ],
    }
    return ExportInput(
        report=Report.model_validate(report_dict),
        content=content,
        mode="ai",
        theme=theme,
        brand_id=brand_id,
    )


def test_all_10_matplotlib_renderers_produce_valid_pngs():
    data = build_rich_gallery_export_input()
    pal_light = _resolve_palette(data, template_id="abu9-exec-report")
    pal_dark = _resolve_palette(data.model_copy(update={"theme": "night"}), template_id="yonyou-ci-bg")

    secs = data.report.sections
    # Map section visuals to each specialized Matplotlib renderer
    pngs = [
        render_mpl_targets_bullet(secs[0].visuals[0], pal_light),
        render_mpl_roadmap_gantt(secs[1].visuals[0], pal_light),
        render_mpl_bar_smart(secs[2].visuals[0], pal_light),
        render_mpl_comparison_smart(secs[2].visuals[1], pal_dark),
        render_mpl_multiseries_smart(secs[3].visuals[0], pal_light),
        render_mpl_mechanism_swimlane(secs[4].visuals[0], pal_dark),
        render_mpl_worldmap_geo(secs[4].visuals[1], pal_light),
        render_mpl_relation_graph(secs[9].visuals[0], pal_light),
        render_mpl_process_flow(secs[10].visuals[0], pal_dark),
    ]
    for raw in pngs:
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"
        assert len(raw) > 5000

    # Matrix companion: signed delta + % achievement -> image; mixed text -> None
    comp = render_mpl_matrix_companion(secs[5].visuals[0], pal_light)
    assert comp is not None
    assert "变动" in comp[0] and comp[1][:8] == b"\x89PNG\r\n\x1a\n"


def test_rich_gallery_full_pptx_export_across_themes():
    for tpl, thm in [("abu9-exec-report", "paper"), ("yonyou-ci-bg", "night"), ("editorial-paper", "paper")]:
        data = build_rich_gallery_export_input(theme=thm, brand_id=tpl)
        pptx_bytes = export_pptx_bytes(data, compact=False, template_id=tpl)
        audit = audit_pptx_bytes(pptx_bytes)
        assert audit["passed"] is True
        # Should contain rich embedded Matplotlib images & native tables (matrix + membership + sources)
        assert audit["embedded_images"] >= 8
        assert audit["native_tables"] >= 3
        prs = Presentation(io.BytesIO(pptx_bytes))
        assert len(prs.slides) == audit["slide_count"]

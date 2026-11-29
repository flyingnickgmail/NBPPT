"""MCP Contract v0 schemas, declarative tool manifest, UI resource, and pinned digests for NB-PPT."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

SUPPORTED_PROTOCOL_VERSIONS = ("2026-07-28", "2025-06-18", "2025-03-26")
UI_DECK_URI = "ui://nbppt/deck-preview.html"
UI_MIME_TYPE = "text/html;profile=mcp-app"
MAX_CONTENT_CHARS = 60_000
MAX_BODY_BYTES = 10_000_000

PINNED_TOOLS_DIGEST = "9c5f8790aee8d91741933536b6136c284f1456b7e85a5c087de659a0de4b6a1c"
PINNED_RESOURCES_DIGEST = "322def45b3da10aefbb2547010585c844040fcb43b9133a96e0be3248fcc95cf"

VISUAL_CATALOG: List[Dict[str, str]] = [
    {"kind": "comparison", "name": "前后对比条", "use_case": "两时点同单位核心指标对比", "key_fields": "unit, before_label, after_label, rows[].before/after"},
    {"kind": "bar", "name": "单序列柱图", "use_case": "分类横向比较或排序", "key_fields": "unit, points[], steps=[]"},
    {"kind": "line", "name": "趋势折线图", "use_case": "连续有序时间变化（>=2点）", "key_fields": "unit, points[], steps=[]"},
    {"kind": "multiseries", "name": "多序列分组/折线", "use_case": "2-5组指标对比（折线需>=3个升序年月）", "key_fields": "display, unit, categories[], series[]"},
    {"kind": "waterfall", "name": "增减瀑布桥", "use_case": "起点到终点严格十进制加总拆解", "key_fields": "unit, basis, start, changes[], end"},
    {"kind": "matrix", "name": "多维对照矩阵", "use_case": "方案对比、资产清点或分项评分", "key_fields": "columns[], rows[].cells[]"},
    {"kind": "targets", "name": "目标基线卡", "use_case": "现状基线 vs 阶段目标对照", "key_fields": "items[].baseline/target/unit/direction"},
    {"kind": "roadmap", "name": "分期路线图", "use_case": "多泳道阶段里程碑排期", "key_fields": "periods[], milestones[].period/lane/status"},
    {"kind": "diagram", "name": "逻辑语义图解", "use_case": "sequence/layers/hub/relation/ladder 关系图", "key_fields": "form, question, rationale, order_quote, nodes[], edges[]"},
    {"kind": "mechanism", "name": "分泳道机理链", "use_case": "不超过3泳道4阶段的机制链路", "key_fields": "lanes[], nodes[], links[]"},
    {"kind": "contrast", "name": "定性双栏对照", "use_case": "旧方式 vs 新机制定性对比", "key_fields": "left_label, right_label, rows[].left/right"},
    {"kind": "membership", "name": "集合归属矩阵", "use_case": "能力项与集合映射点阵", "key_fields": "sets[], items[].relations[]"},
    {"kind": "evidence_strip", "name": "证据分层卡带", "use_case": "区分>=2种证据性质（recorded/proposed/unresolved）", "key_fields": "items[].label/detail/nature"},
    {"kind": "qualified_dot", "name": "带口径点图", "use_case": "带上下界或比较符号的样本点读数", "key_fields": "unit, basis, points[].relation"},
    {"kind": "scatter", "name": "双轴散点象限", "use_case": "两维连续指标分布对照", "key_fields": "x_label, y_label, x_unit, y_unit, points[]"},
    {"kind": "worldmap", "name": "重点市场地图", "use_case": "RUS/BRA/THA/AUS/ZAF/CHN 市场指标", "key_fields": "places[].country/value"},
    {"kind": "concentration", "name": "帕累托集中度图", "use_case": "识别头部漏损或收入集中来源", "key_fields": "unit, basis, items[]"},
    {"kind": "cohort", "name": "留存队列热图", "use_case": "多期同期群留存与转化追踪", "key_fields": "unit, basis, periods[], rows[].cells[]"},
    {"kind": "scenario_range", "name": "三档情景区间", "use_case": "保守<=中性<=乐观敏感性区间", "key_fields": "unit, basis, points[].low/base/high"},
    {"kind": "measured_flow", "name": "实测流向桑基图", "use_case": "进店/转化分流链路计量", "key_fields": "unit, basis, nodes[], links[]"},
    {"kind": "scenario_calculator", "name": "杠杆推演计算器", "use_case": "固定基线+滑块假设联动推演", "key_fields": "baselines[], levers[], outputs[]"},
]


def load_deck_preview_html() -> str:
    """Load offline MCP Apps preview card HTML matching the baseline Contract v0 resource."""
    raw = (Path(__file__).resolve().parent / "templates" / "deck_preview.html").read_text(encoding="utf-8")
    return raw if raw.endswith("\n") else raw + "\n"


DECK_PREVIEW_HTML = load_deck_preview_html()


class ListTemplatesArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: Optional[str] = Field(default=None, description="可选分类过滤，如 gorden-ppt-skill、brand")


class ValidateSpecArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report: Dict[str, Any] = Field(..., description="NB-PPT Report 结构化 JSON 对象")
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS, description="逐字引文来源材料全文")
    mode: str = Field(default="ai", pattern="^(ai|local)$")
    theme: str = Field(default="paper", max_length=40)
    brand_id: str = Field(default="", max_length=80)


class RenderDeckArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    report: Dict[str, Any] = Field(..., description="已核对数字与引文的 Report JSON 对象")
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS, description="对应材料原文（逐字校验依据）")
    template_id: str = Field(default="abu9-exec-report", max_length=80, description="导出色板/母版ID")
    brand_id: str = Field(default="", max_length=80)
    theme: str = Field(default="paper", max_length=40)
    compact: bool = Field(default=True, description="是否启用紧凑高密商务布局")
    include_cover_png: bool = Field(default=False, description="是否同步生成封面 PNG 图件（<500KB）")


class SubmitReportJobArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS, description="输入研究材料或 Markdown 原文")
    title: str = Field(default="", max_length=160, description="可选报告标题")
    mode: str = Field(default="local", pattern="^(local|ai)$", description="local 确定性无模型分段 | ai 模型深度编排")
    template_id: str = Field(default="abu9-exec-report", max_length=80)
    brand_id: str = Field(default="", max_length=80)
    theme: str = Field(default="paper", max_length=40)
    compact: bool = Field(default=True)


class GetJobStatusArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: str = Field(..., pattern=r"^[a-f0-9]{32}$", description="nbppt_submit_report_job 返回的 32 位任务ID")


class RenderInteractiveWebArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(..., min_length=1, max_length=MAX_CONTENT_CHARS, description="研究原文、分析结论或 Markdown 材料（逐字证据依据）")
    title: str = Field(default="", max_length=160, description="网页主标题（不传则自动提取原文首标题）")
    report: Optional[Dict[str, Any]] = Field(
        default=None,
        description="可选：已结构化的 Report JSON（含 21 种咨询图表/editorial/story）；省略时自动无模型无损结构化直出灵动网页",
    )
    template_id: str = Field(default="guizang-swiss-html", max_length=80, description="品牌色板/视觉风格ID，如 guizang-swiss-html、abu9-exec-report、obsidian-tech-dark")
    brand_id: str = Field(default="", max_length=80, description="可选显式品牌色板覆盖ID")
    theme: str = Field(default="paper", max_length=40, description="主题模式（paper / dark 等）")


class MotionVideoScene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title_cn: str = Field(..., min_length=1, max_length=60, description="分镜主标题")
    subtitle_cn: str = Field(default="", max_length=100, description="分镜副标题/底部旁白字幕")
    motion_template: str = Field(
        default="kinetic_network",
        pattern="^(kinetic_network|animated_bar_race|radial_kpi_matrix)$",
        description="动效模板：kinetic_network（逻辑拓扑网络）| animated_bar_race（动态缓动柱折图）| radial_kpi_matrix（环形KPI矩阵）",
    )
    duration_sec: int = Field(default=3, ge=2, le=5, description="单分镜时长秒数（2–5 秒）")
    data_nodes_cn: List[str] = Field(default_factory=list, max_length=4, description="拓扑节点文案（最多 4 个）")
    metric_highlight: str = Field(default="", max_length=32, description="右上角高亮指标，如 +47% YoY")


class RenderMotionVideoArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title_cn: str = Field(..., min_length=1, max_length=80, description="视频主标题与总览文案")
    video_scenes: List[MotionVideoScene] = Field(
        default_factory=list,
        max_length=6,
        description="可选：自定义 1–6 个动效分镜（留空则自动生成 3 段式：逻辑拓扑 → 动态增长柱图 → KPI 环形总览）",
    )
    chart_config: Dict[str, Any] = Field(
        default_factory=dict,
        description="可选：供 animated_bar_race 使用的数据，如 {\"categories\":[\"Q1\",\"Q2\",\"Q3\"],\"series_a\":[120,240,410]}",
    )
    kpis: List[Dict[str, str]] = Field(
        default_factory=list,
        max_length=3,
        description="可选：供 radial_kpi_matrix 使用的 1–3 个核心 KPI（每项含 label/value/delta）",
    )


def _schema_without_defs(model_cls: type[BaseModel]) -> Dict[str, Any]:
    return model_cls.model_json_schema()


@dataclass(frozen=True)
class ToolSpec:
    """Declarative specification pairing MCP manifest entry with runtime dispatch metadata."""

    name: str
    description: str
    args_model: type[BaseModel]
    annotations: Dict[str, bool]
    handler_attr: str
    is_async: bool = False
    passes_tenant: bool = False
    ui_resource_uri: Optional[str] = None

    def to_manifest(self) -> Dict[str, Any]:
        entry: Dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "inputSchema": _schema_without_defs(self.args_model),
            "annotations": dict(self.annotations),
        }
        if self.ui_resource_uri:
            entry["_meta"] = {"ui": {"resourceUri": self.ui_resource_uri}}
        return entry


_READONLY_ANN = {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}
_JOB_ANN = {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False}

TOOL_SPECS: Tuple[ToolSpec, ...] = (
    ToolSpec(
        name="nbppt_list_templates",
        description="查询 NB-PPT 支持的品牌色板、演示母版与 21 种数据/关系可视化图种目录及字段指引（零算力、只读）。",
        args_model=ListTemplatesArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_list_templates",
    ),
    ToolSpec(
        name="nbppt_validate_spec",
        description="校验 Report + 原文材料是否满足 NB-PPT 结构 Schema、逐字引文匹配、数字边界及表达规范（不调用外部模型）。",
        args_model=ValidateSpecArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_validate_spec",
    ),
    ToolSpec(
        name="nbppt_render_deck",
        description="确定性零大模型直出：将已核对引文的结构化 Report 直接导出可编辑 16:9 .pptx 演示文稿、静态质量审计与离线交互网页（支持同类结果缓存免单与防泄漏图件签名）。",
        args_model=RenderDeckArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_render_deck",
        passes_tenant=True,
        ui_resource_uri=UI_DECK_URI,
    ),
    ToolSpec(
        name="nbppt_submit_report_job",
        description="从原始 Markdown 或研究材料异步提交报告与 PPT 生成任务（立即返回 job_id 防长耗时断流；ai 模式需节点配置模型账户，local 模式确定性无模型）。",
        args_model=SubmitReportJobArgs,
        annotations=_JOB_ANN,
        handler_attr="handle_submit_report_job",
        is_async=True,
        passes_tenant=True,
    ),
    ToolSpec(
        name="nbppt_get_job_status",
        description="按当前租户身份查询异步简报任务状态，完成后返回 .pptx/.html 不可变图件标识、审计读数与 Markdown 摘要。",
        args_model=GetJobStatusArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_get_job_status",
        passes_tenant=True,
        ui_resource_uri=UI_DECK_URI,
    ),
    ToolSpec(
        name="nbppt_render_interactive_web",
        description="一键生成灵动商业交互网页（纯离线单文件 .html）：支持传完整 Report JSON（含 21 种动态咨询图表/故事叙事/自动封面插画/演示与总览模式），也支持仅传 Markdown 原文 1 秒无模型无损直出高审美交互网页。",
        args_model=RenderInteractiveWebArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_render_interactive_web",
        passes_tenant=True,
        ui_resource_uri=UI_DECK_URI,
    ),
    ToolSpec(
        name="nbppt_render_motion_video",
        description="一键确定性生成商业数据动效短视频（1280×720 20fps H.264 .mp4 + 封面 PNG）：零外部大模型消耗，支持逻辑拓扑流、缓动柱折图与环形 KPI 矩阵三分镜动效及中文字幕音轨。",
        args_model=RenderMotionVideoArgs,
        annotations=_READONLY_ANN,
        handler_attr="handle_render_motion_video",
        is_async=True,
        passes_tenant=True,
        ui_resource_uri=UI_DECK_URI,
    ),
)

TOOL_SPECS_BY_NAME: Dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}
EDGE_TOOLS_MANIFEST: List[Dict[str, Any]] = [spec.to_manifest() for spec in TOOL_SPECS]
EDGE_RESOURCES_MANIFEST: List[Dict[str, Any]] = [
    {
        "uri": UI_DECK_URI,
        "name": "NB-PPT 简报产出与审计预览卡",
        "description": "展示 .pptx 审计页数、原生表格、缓存命中状态与图件标识的离线交互卡。",
        "mimeType": UI_MIME_TYPE,
    }
]


def compute_manifest_digests(
    tools: Optional[List[Dict[str, Any]]] = None,
    resources: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[str, str]:
    """Compute SHA-256 digests identical to mcp-edge `computeToolsDigest` / `computeResourcesDigest`."""
    tool_list = EDGE_TOOLS_MANIFEST if tools is None else tools
    res_list = EDGE_RESOURCES_MANIFEST if resources is None else resources
    norm_tools = sorted(
        (
            {
                "name": t.get("name"),
                "inputSchema": t.get("inputSchema"),
                "outputSchema": t.get("outputSchema"),
                "annotations": t.get("annotations"),
                "ui": (t.get("_meta") or {}).get("ui"),
            }
            for t in tool_list
        ),
        key=lambda item: str(item["name"]),
    )
    norm_resources = sorted(
        ({"uri": r.get("uri"), "mimeType": r.get("mimeType")} for r in res_list),
        key=lambda item: str(item["uri"]),
    )
    tools_json = json.dumps(norm_tools, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    res_json = json.dumps(norm_resources, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return (
        hashlib.sha256(tools_json.encode("utf-8")).hexdigest(),
        hashlib.sha256(res_json.encode("utf-8")).hexdigest(),
    )

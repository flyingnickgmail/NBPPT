"""Stateless Streamable HTTP MCP upstream for NB-PPT compliant with MCP-INTEGRATION-CONTRACT-v0.

Isolated from legacy ``gateway/main.py`` and ``gateway/mcp_server.py`` so existing
endpoints stay untouched. Default listener is loopback-only ``127.0.0.1:18775``.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import inspect
import json
import os
import pathlib
import re
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from gateway.config import BASE_DIR, DEFAULT_DEMO_API_KEY
from gateway.reports import _available_report_provider
from gateway.template_registry import list_available_templates
from tools.report_studio.app import _list_brand_packs, export_html, local_report
from tools.report_studio.evidence import EvidenceIssues, validate_evidence
from tools.report_studio.generator import ai_report, design_editorial, design_reading
from tools.report_studio.models import ExportInput, Report
from tools.report_studio.overview import validate_overview
from tools.report_studio.pptx_exporter import audit_pptx_bytes, export_pptx_bytes
from tools.report_studio.quality import review_report

SUPPORTED_PROTOCOL_VERSIONS = ("2026-07-28", "2025-06-18", "2025-03-26")
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,128}$")
JOB_ID_RE = re.compile(r"^[a-f0-9]{32}$")
UI_DECK_URI = "ui://nbppt/deck-preview.html"
UI_MIME_TYPE = "text/html;profile=mcp-app"
MAX_CONTENT_CHARS = 60_000
MAX_BODY_BYTES = 10_000_000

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

DECK_PREVIEW_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="referrer" content="no-referrer" />
<title>NB-PPT 简报生成结果</title>
<style>
  :root {
    --bg: #0f131a;
    --surface: rgba(255, 255, 255, 0.05);
    --border: rgba(255, 255, 255, 0.12);
    --ink: #f4f4f5;
    --muted: #a1a1aa;
    --accent: #e06c3b;
    --ok: #34d399;
    --warn: #f59e0b;
  }
  @media (prefers-color-scheme: light) {
    :root {
      --bg: #f8f6f2;
      --surface: #ffffff;
      --border: rgba(15, 23, 42, 0.10);
      --ink: #111827;
      --muted: #6b7280;
      --accent: #a34f2d;
      --ok: #059669;
      --warn: #d97706;
    }
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    background: var(--bg);
    color: var(--ink);
    font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;
    padding: 16px;
    line-height: 1.5;
  }
  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 16px;
  }
  .eyebrow {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.4px;
    color: var(--accent);
    text-transform: uppercase;
    margin-bottom: 6px;
  }
  h1 { font-size: 17px; font-weight: 700; margin-bottom: 6px; }
  .summary { font-size: 13px; color: var(--muted); margin-bottom: 12px; }
  .stats {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
    margin-bottom: 12px;
  }
  .stat {
    background: rgba(127, 127, 127, 0.08);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 8px 10px;
  }
  .stat-k { font-size: 11px; color: var(--muted); }
  .stat-v { font-size: 15px; font-weight: 700; margin-top: 2px; }
  .stat-v.ok { color: var(--ok); }
  .chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }
  .chip {
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .cover {
    width: 100%;
    border-radius: 8px;
    border: 1px solid var(--border);
    margin-top: 8px;
    display: none;
  }
</style>
</head>
<body>
  <div class="card">
    <div class="eyebrow" id="eyebrow">NB-PPT · 契约 v0 直出结果</div>
    <h1 id="title">等待工具结果加载…</h1>
    <p class="summary" id="summary">请在支持 MCP Apps 的宿主中通过 tools/call 传入 structuredContent。</p>
    <div class="stats" id="stats"></div>
    <div class="chips" id="artifacts"></div>
    <img class="cover" id="coverImg" alt="封面缩略图" />
  </div>
<script>
  function renderPayload(payload) {
    if (!payload || typeof payload !== "object") return;
    document.getElementById("title").textContent = payload.title || payload.job_id || "NB-PPT 产出已就绪";
    document.getElementById("summary").textContent = payload.summary || payload.message || "已通过证据与结构核验。";
    const stats = document.getElementById("stats");
    stats.innerHTML = "";
    const audit = payload.audit || {};
    const items = [
      ["幻灯页数", audit.slide_count ?? payload.slide_count ?? "—", false],
      ["审计核验", audit.passed === true ? "已通过" : (payload.status || "处理中"), audit.passed === true],
      ["原生表格", audit.native_tables ?? "0", false],
      ["缓存命中", payload.cache_hit === true ? "命中(0点)" : "首次生成", payload.cache_hit === true]
    ];
    items.forEach(([k, v, isOk]) => {
      const box = document.createElement("div");
      box.className = "stat";
      box.innerHTML = `<div class="stat-k">${k}</div><div class="stat-v ${isOk ? 'ok' : ''}"></div>`;
      box.querySelector(".stat-v").textContent = String(v);
      stats.appendChild(box);
    });
    const chips = document.getElementById("artifacts");
    chips.innerHTML = "";
    ["pptx_artifact_id", "html_artifact_id", "cover_png_artifact_id"].forEach(k => {
      if (payload[k]) {
        const el = document.createElement("span");
        el.className = "chip";
        el.textContent = `${k.replace("_artifact_id", "").toUpperCase()}: ${payload[k]}`;
        chips.appendChild(el);
      }
    });
    if (payload.cover_png_data_url && String(payload.cover_png_data_url).startsWith("data:image/png;base64,")) {
      const img = document.getElementById("coverImg");
      img.src = payload.cover_png_data_url;
      img.style.display = "block";
    }
  }
  window.addEventListener("message", ev => {
    const d = ev.data;
    if (d && d.method === "ui/notifications/tool-result" && d.params && d.params.structuredContent) {
      renderPayload(d.params.structuredContent);
    }
  });
</script>
</body>
</html>
"""


def _b64url_decode(data: str) -> bytes:
    pad = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + pad)


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_hex(value: Any) -> str:
    text = value if isinstance(value, str) else _stable_json(value)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_secret_value(file_path: str, direct_val: str) -> str:
    if file_path:
        p = Path(file_path)
        if not p.is_file():
            raise RuntimeError(f"密钥文件不存在: {file_path}")
        return p.read_text(encoding="utf-8").strip()
    return direct_val.strip()


def verify_fn_identity(
    header_value: str,
    secret: str,
    *,
    expected_audience: str = "nb-ppt-mcp",
    now_sec: Optional[int] = None,
    clock_skew_sec: int = 5,
) -> Dict[str, Any]:
    """Verify mcp-edge HMAC-SHA256 X-FN-Identity token (matches src/identity.ts byte-for-byte)."""
    if not secret or len(secret) < 16:
        raise PermissionError("未配置合法的 X-FN-Identity 验签密钥")
    parts = header_value.split(".")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise PermissionError("X-FN-Identity 格式非法")
    payload_b64, sig_b64 = parts
    expected_sig = _b64url_encode(
        hmac.new(secret.encode("utf-8"), payload_b64.encode("ascii"), hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise PermissionError("X-FN-Identity 签名无效")
    try:
        claims = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise PermissionError("X-FN-Identity 载荷解析失败") from exc
    if not isinstance(claims, dict):
        raise PermissionError("X-FN-Identity 载荷结构非法")
    if claims.get("v") != 1 or claims.get("iss") != "mcp-edge":
        raise PermissionError("X-FN-Identity 版本或签发方不匹配")
    for req_field in ("tenantId", "keyId", "subject", "requestId"):
        val = claims.get(req_field)
        if not isinstance(val, str) or not val:
            raise PermissionError(f"X-FN-Identity 缺少必填字段: {req_field}")
    now = now_sec if now_sec is not None else int(time.time())
    exp = claims.get("exp")
    iat = claims.get("iat")
    if not isinstance(exp, (int, float)) or isinstance(exp, bool) or now > exp + clock_skew_sec:
        raise PermissionError("X-FN-Identity 已过期")
    if not isinstance(iat, (int, float)) or isinstance(iat, bool) or iat > now + clock_skew_sec:
        raise PermissionError("X-FN-Identity 签发时间超前")
    if expected_audience and claims.get("aud") != expected_audience:
        raise PermissionError("X-FN-Identity 受众不匹配")
    return claims


@dataclass
class EdgeMcpConfig:
    upstream_token: str = ""
    identity_key: str = ""
    identity_audience: str = "nb-ppt-mcp"
    require_identity: bool = True
    allow_anonymous: bool = False
    artifacts_dir: Path = field(default_factory=lambda: BASE_DIR / "workspace" / "edge_artifacts")
    jobs_dir: Path = field(default_factory=lambda: BASE_DIR / "workspace" / "edge_jobs")
    job_concurrency: int = 2

    @classmethod
    def from_env(cls) -> "EdgeMcpConfig":
        token = _read_secret_value(
            os.getenv("NBPPT_EDGE_UPSTREAM_TOKEN_FILE", ""),
            os.getenv("NBPPT_EDGE_UPSTREAM_TOKEN", ""),
        )
        identity_key = _read_secret_value(
            os.getenv("NBPPT_EDGE_IDENTITY_KEY_FILE", ""),
            os.getenv("NBPPT_EDGE_IDENTITY_KEY", ""),
        )
        require_identity = os.getenv("NBPPT_EDGE_REQUIRE_IDENTITY", "1").strip().lower() not in {"0", "false", "no"}
        artifacts_dir = Path(os.getenv("NBPPT_EDGE_ARTIFACTS_DIR") or (BASE_DIR / "workspace" / "edge_artifacts"))
        jobs_dir = Path(os.getenv("NBPPT_EDGE_JOBS_DIR") or (BASE_DIR / "workspace" / "edge_jobs"))
        return cls(
            upstream_token=token,
            identity_key=identity_key,
            identity_audience=os.getenv("NBPPT_EDGE_IDENTITY_AUDIENCE", "nb-ppt-mcp"),
            require_identity=require_identity,
            allow_anonymous=False,
            artifacts_dir=artifacts_dir,
            jobs_dir=jobs_dir,
        )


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


EDGE_TOOLS_MANIFEST: List[Dict[str, Any]] = [
    {
        "name": "nbppt_list_templates",
        "description": "查询 NB-PPT 支持的品牌色板、演示母版与 21 种数据/关系可视化图种目录及字段指引（零算力、只读）。",
        "inputSchema": _schema_without_defs(ListTemplatesArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "nbppt_validate_spec",
        "description": "校验 Report + 原文材料是否满足 NB-PPT 结构 Schema、逐字引文匹配、数字边界及表达规范（不调用外部模型）。",
        "inputSchema": _schema_without_defs(ValidateSpecArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "nbppt_render_deck",
        "description": "确定性零大模型直出：将已核对引文的结构化 Report 直接导出可编辑 16:9 .pptx 演示文稿、静态质量审计与离线交互网页（支持同类结果缓存免单与防泄漏图件签名）。",
        "inputSchema": _schema_without_defs(RenderDeckArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"resourceUri": UI_DECK_URI}},
    },
    {
        "name": "nbppt_submit_report_job",
        "description": "从原始 Markdown 或研究材料异步提交报告与 PPT 生成任务（立即返回 job_id 防长耗时断流；ai 模式需节点配置模型账户，local 模式确定性无模型）。",
        "inputSchema": _schema_without_defs(SubmitReportJobArgs),
        "annotations": {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": False,
            "openWorldHint": False,
        },
    },
    {
        "name": "nbppt_get_job_status",
        "description": "按当前租户身份查询异步简报任务状态，完成后返回 .pptx/.html 不可变图件标识、审计读数与 Markdown 摘要。",
        "inputSchema": _schema_without_defs(GetJobStatusArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"resourceUri": UI_DECK_URI}},
    },
    {
        "name": "nbppt_render_interactive_web",
        "description": "一键生成灵动商业交互网页（纯离线单文件 .html）：支持传完整 Report JSON（含 21 种动态咨询图表/故事叙事/自动封面插画/演示与总览模式），也支持仅传 Markdown 原文 1 秒无模型无损直出高审美交互网页。",
        "inputSchema": _schema_without_defs(RenderInteractiveWebArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"resourceUri": UI_DECK_URI}},
    },
    {
        "name": "nbppt_render_motion_video",
        "description": "一键确定性生成商业数据动效短视频（1280×720 20fps H.264 .mp4 + 封面 PNG）：零外部大模型消耗，支持逻辑拓扑流、缓动柱折图与环形 KPI 矩阵三分镜动效及中文字幕音轨。",
        "inputSchema": _schema_without_defs(RenderMotionVideoArgs),
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
        "_meta": {"ui": {"resourceUri": UI_DECK_URI}},
    },
]

EDGE_RESOURCES_MANIFEST: List[Dict[str, Any]] = [
    {
        "uri": UI_DECK_URI,
        "name": "NB-PPT 简报产出与审计预览卡",
        "description": "展示 .pptx 审计页数、原生表格、缓存命中状态与图件标识的离线交互卡。",
        "mimeType": UI_MIME_TYPE,
    }
]


class EdgeMcpRuntime:
    def __init__(self, config: EdgeMcpConfig):
        self.config = config
        self.config.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.config.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._tenant_render_seen: Dict[str, Set[str]] = {}
        self._tasks: Dict[str, asyncio.Task[Any]] = {}
        self._sem = asyncio.Semaphore(max(1, config.job_concurrency))

    @staticmethod
    def tenant_folder_name(tenant_id: str) -> str:
        return _sha256_hex(tenant_id)[:16]

    def write_artifact(self, artifact_id: str, data: bytes) -> Path:
        if not ARTIFACT_ID_RE.fullmatch(artifact_id):
            raise ValueError(f"非法图件 ID: {artifact_id}")
        root = self.config.artifacts_dir.resolve()
        target = (root / artifact_id).resolve()
        if not target.is_relative_to(root):
            raise ValueError("非法图件路径")
        if not target.exists():
            tmp = root / f".{artifact_id}.{uuid.uuid4().hex[:8]}.tmp"
            tmp.write_bytes(data)
            tmp.replace(target)
        return target

    def resolve_artifact(self, artifact_id: str) -> Optional[Path]:
        if not ARTIFACT_ID_RE.fullmatch(artifact_id):
            return None
        root = self.config.artifacts_dir.resolve()
        candidate = root / artifact_id
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root) or not resolved.is_file():
            return None
        return resolved

    def _safe_templates(self, category: Optional[str]) -> Dict[str, Any]:
        brands = []
        for pack in _list_brand_packs():
            cleaned = {
                k: v
                for k, v in pack.items()
                if not (isinstance(v, str) and ("/Users/" in v or v.startswith("/")))
            }
            brands.append(cleaned)
        brands.sort(key=lambda x: str(x.get("id", "")))

        templates = []
        for tpl in list_available_templates():
            if category and tpl.get("category") != category:
                continue
            item: Dict[str, Any] = {}
            for key in ("id", "name", "category", "badge", "skill_engine", "template_total_slides", "featured", "description", "keywords", "palette"):
                val = tpl.get(key)
                if isinstance(val, str) and ("/Users/" in val or val.startswith("/")):
                    continue
                item[key] = val
            templates.append(item)
        templates.sort(key=lambda x: str(x.get("id", "")))
        return {
            "brands": brands,
            "templates": templates,
            "visual_catalog": VISUAL_CATALOG,
        }

    def _build_export_artifacts(
        self,
        data: ExportInput,
        *,
        compact: bool,
        template_id: str,
        spec_hash: str,
        include_cover_png: bool = False,
    ) -> Tuple[str, str, Optional[str], Optional[str], Dict[str, Any]]:
        raw_pptx = export_pptx_bytes(data, compact=compact, template_id=template_id)
        html_str = export_html(data)
        audit = audit_pptx_bytes(raw_pptx)

        short_hash = spec_hash[:32]
        pptx_id = f"nbppt_pptx_{short_hash}.pptx"
        html_id = f"nbppt_html_{short_hash}.html"
        self.write_artifact(pptx_id, raw_pptx)
        self.write_artifact(html_id, html_str.encode("utf-8"))

        cover_id: Optional[str] = None
        cover_b64_url: Optional[str] = None
        if include_cover_png:
            try:
                import io
                from PIL import Image
                from worker.visual_qa import render_pptx_to_pngs

                tmp_dir = self.config.artifacts_dir / f".render_{short_hash}_{uuid.uuid4().hex[:6]}"
                tmp_dir.mkdir(parents=True, exist_ok=True)
                try:
                    tmp_pptx = tmp_dir / "deck.pptx"
                    tmp_pptx.write_bytes(raw_pptx)
                    pngs = render_pptx_to_pngs(tmp_pptx, tmp_dir / "pngs", max_slides=1)
                    if pngs:
                        with Image.open(pngs[0]) as im:
                            im.thumbnail((1280, 720))
                            buf = io.BytesIO()
                            im.save(buf, format="PNG", optimize=True)
                            png_bytes = buf.getvalue()
                        if len(png_bytes) < 512_000:
                            cover_id = f"nbppt_cover_{short_hash}.png"
                            self.write_artifact(cover_id, png_bytes)
                            cover_b64_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")
                finally:
                    import shutil

                    shutil.rmtree(tmp_dir, ignore_errors=True)
            except Exception:
                cover_id = None
                cover_b64_url = None

        return pptx_id, html_id, cover_id, cover_b64_url, audit

    def handle_list_templates(self, raw_args: Dict[str, Any]) -> Dict[str, Any]:
        args = ListTemplatesArgs.model_validate(raw_args)
        catalog = self._safe_templates(args.category)
        result_hash = _sha256_hex({"tool": "nbppt_list_templates", "category": args.category or "", "catalog": catalog})[:24]
        lines = [
            "### NB-PPT 商业母版、品牌色板与图种能力清单",
            f"- 品牌色板：**{len(catalog['brands'])} 套**（{', '.join(str(b.get('id') or 'default') for b in catalog['brands'])}）",
            f"- 演示母版：**{len(catalog['templates'])} 套**",
            f"- 结构化咨询图种：**{len(catalog['visual_catalog'])} 类**（全量引文核验 + 零幻觉数值检查）",
            "",
            "| 图种 | 中文名 | 适用场景 | 关键必填字段 |",
            "|---|---|---|---|",
        ]
        for v in catalog["visual_catalog"][:12]:
            lines.append(f"| `{v['kind']}` | {v['name']} | {v['use_case']} | `{v['key_fields']}` |")
        if len(catalog["visual_catalog"]) > 12:
            lines.append(f"| ... | 其余 {len(catalog['visual_catalog']) - 12} 类图种 | 见 `structuredContent.visual_catalog` | 完整字段均已返回 |")
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": catalog,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": True,
                    "resultHash": result_hash,
                    "receiptId": f"rcpt_nbppt_{result_hash[:12]}",
                    "suggestedCredits": 0,
                }
            },
            "isError": False,
        }

    def handle_validate_spec(self, raw_args: Dict[str, Any]) -> Dict[str, Any]:
        args = ValidateSpecArgs.model_validate(raw_args)
        report = Report.model_validate(args.report)
        data = ExportInput(
            report=report,
            content=args.content,
            mode=args.mode,  # type: ignore[arg-type]
            theme=args.theme,  # type: ignore[arg-type]
            brand_id=args.brand_id,
        )
        validate_evidence(data.report, data.content)
        validate_overview(data)
        review = review_report(data.report, data.content)
        result_hash = _sha256_hex(
            {"tool": "nbppt_validate_spec", "report": args.report, "content": args.content, "review": review}
        )[:24]
        structured = {
            "valid": True,
            "quality_status": review.get("status"),
            "findings": review.get("findings", []),
            "stats": review.get("stats", {}),
            "result_hash": result_hash,
        }
        findings_cnt = len(structured["findings"])
        lines = [
            f"### NB-PPT 规格与引文校验结果：{'全部通过' if findings_cnt == 0 else f'结构有效（含 {findings_cnt} 条表达提醒）'}",
            f"- 标题：{data.report.title}",
            f"- 章节数：{structured['stats'].get('sections', len(data.report.sections))} ｜ 图表数：{structured['stats'].get('visuals', 0)} ｜ 状态：`{structured['quality_status']}`",
            f"- 内容摘要指纹：`{result_hash}`",
        ]
        for f in structured["findings"][:5]:
            lines.append(f"- 提醒 [{f.get('code')}]: {f.get('detail')}")
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": structured,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": True,
                    "resultHash": result_hash,
                    "receiptId": f"rcpt_nbppt_{result_hash[:12]}",
                    "suggestedCredits": 0,
                }
            },
            "isError": False,
        }

    def handle_render_deck(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = RenderDeckArgs.model_validate(raw_args)
        report = Report.model_validate(args.report)
        data = ExportInput(
            report=report,
            content=args.content,
            mode="ai",
            theme=args.theme,  # type: ignore[arg-type]
            brand_id=args.brand_id or (args.template_id if args.template_id in {"abu9-exec-report", "yonyou-ci-bg"} else ""),
        )
        validate_evidence(data.report, data.content)
        validate_overview(data)

        spec_hash = _sha256_hex(
            {
                "report": args.report,
                "content": args.content,
                "template_id": args.template_id,
                "brand_id": data.brand_id,
                "theme": args.theme,
                "compact": args.compact,
                "include_cover_png": args.include_cover_png,
            }
        )
        pptx_id, html_id, cover_id, cover_b64_url, audit = self._build_export_artifacts(
            data,
            compact=args.compact,
            template_id=args.template_id,
            spec_hash=spec_hash,
            include_cover_png=args.include_cover_png,
        )

        seen_set = self._tenant_render_seen.setdefault(tenant_id, set())
        cache_hit = spec_hash in seen_set
        seen_set.add(spec_hash)
        suggested_credits = 0 if cache_hit else 2

        artifacts_meta: List[Dict[str, Any]] = [
            {"artifactId": pptx_id, "purpose": "pptx_download", "sensitive": True},
            {"artifactId": html_id, "purpose": "interactive_html_download", "sensitive": True},
        ]
        if cover_id:
            artifacts_meta.append({"artifactId": cover_id, "purpose": "cover_preview_png", "sensitive": True})

        structured: Dict[str, Any] = {
            "ok": True,
            "title": data.report.title,
            "summary": data.report.summary,
            "template_id": args.template_id,
            "compact": args.compact,
            "slide_count": audit.get("slide_count"),
            "audit": audit,
            "pptx_artifact_id": pptx_id,
            "html_artifact_id": html_id,
            "cache_hit": cache_hit,
            "result_hash": spec_hash[:24],
        }
        if cover_id:
            structured["cover_png_artifact_id"] = cover_id
        if cover_b64_url:
            structured["cover_png_data_url"] = cover_b64_url

        source_dates = ", ".join(s.date for s in data.report.sources if s.date) or "以原文为准"
        lines = [
            f"### NB-PPT 已确定性直出 16:9 演示文稿：{data.report.title}",
            f"- 结论摘要：{data.report.summary or '（未提供执行摘要）'}",
            f"- 版式与页数：模板 `{args.template_id}`（{'紧凑' if args.compact else '标准'}）｜共 **{audit.get('slide_count')}** 页（有标题 {audit.get('slides_with_titles')} 页、有备注 {audit.get('slides_with_notes')} 页、嵌入图 {audit.get('embedded_images')} 张、原生表 {audit.get('native_tables')} 个）｜质量检查：`{'PASS' if audit.get('passed') else 'WARN'}`",
            f"- 来源与期间：{len(data.report.sources)} 份登记材料（日期：{source_dates}）；缺失或未披露字段按原文留白不补造。",
            f"- 不可变图件标识（由 `mcp-edge` 签发限时下载）：PPTX=`{pptx_id}` ｜ 交互HTML=`{html_id}`",
        ]
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": structured,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": cache_hit,
                    "resultHash": spec_hash[:24],
                    "receiptId": f"rcpt_nbppt_{spec_hash[:12]}",
                    "suggestedCredits": suggested_credits,
                },
                "flyingnick.com/artifacts": artifacts_meta,
            },
            "isError": False,
        }

    def _job_dir(self, tenant_id: str, job_id: str) -> Path:
        root = (self.config.jobs_dir / self.tenant_folder_name(tenant_id)).resolve()
        target = (root / job_id).resolve()
        if not target.is_relative_to(root):
            raise ValueError("非法任务目录")
        return target

    @staticmethod
    def _write_json(path: Path, data: Dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)

    async def _run_background_job(self, job_dir: Path, args: SubmitReportJobArgs, req_hash: str) -> None:
        status_path = job_dir / "status.json"
        status = json.loads(status_path.read_text(encoding="utf-8"))
        async with self._sem:
            try:
                status.update(state="running", message="正在组织结构并生成 PPTX / HTML")
                self._write_json(status_path, status)

                if args.mode == "local":
                    report = local_report(args.content, args.title)
                else:
                    if "engine_mode" in inspect.signature(ai_report).parameters:
                        report = await ai_report(args.content, args.title, engine_mode="dual")
                    else:
                        report = await ai_report(args.content, args.title)
                    if len(args.content) < 12000:
                        report = await design_reading(report, args.content)
                        report = await design_editorial(report, args.content)

                brand = args.brand_id or (args.template_id if args.template_id in {"abu9-exec-report", "yonyou-ci-bg"} else "")
                data = ExportInput(
                    report=report,
                    content=args.content,
                    mode=args.mode,  # type: ignore[arg-type]
                    theme=args.theme,  # type: ignore[arg-type]
                    brand_id=brand,
                )
                spec_hash = _sha256_hex(
                    {
                        "job_request_hash": req_hash,
                        "report": data.report.model_dump(),
                        "template_id": args.template_id,
                        "compact": args.compact,
                    }
                )
                pptx_id, html_id, _, _, audit = await asyncio.to_thread(
                    self._build_export_artifacts,
                    data,
                    compact=args.compact,
                    template_id=args.template_id,
                    spec_hash=spec_hash,
                    include_cover_png=False,
                )
                status.update(
                    state="completed",
                    message="报告与 .pptx 已生成并通过证据与结构校验",
                    title=data.report.title,
                    summary=data.report.summary,
                    slide_count=audit.get("slide_count"),
                    audit=audit,
                    pptx_artifact_id=pptx_id,
                    html_artifact_id=html_id,
                    result_hash=spec_hash[:24],
                )
                self._write_json(status_path, status)
            except Exception as exc:
                status.update(state="failed", message=f"生成未通过: {exc}")
                self._write_json(status_path, status)

    async def handle_submit_report_job(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = SubmitReportJobArgs.model_validate(raw_args)
        if not args.content.strip():
            raise ValueError("content 不能为空白字符")
        if args.mode == "ai" and not _available_report_provider():
            raise RuntimeError("当前服务节点未配置可用的订阅模型 CLI（mode='ai' 不可用），请改用 mode='local' 或 nbppt_render_deck")

        job_id = uuid.uuid4().hex
        tenant_dir = (self.config.jobs_dir / self.tenant_folder_name(tenant_id)).resolve()
        tenant_dir.mkdir(parents=True, exist_ok=True)
        job_dir = self._job_dir(tenant_id, job_id)
        job_dir.mkdir(parents=True, exist_ok=False)

        req_hash = _sha256_hex({"tenant_id": tenant_id, "job_id": job_id, "args": args.model_dump()})
        status = {
            "job_id": job_id,
            "state": "queued",
            "mode": args.mode,
            "title": args.title or "未命名简报",
            "template_id": args.template_id,
            "created_at": int(time.time()),
            "message": "任务已进入异步队列，请调用 nbppt_get_job_status 查询结果",
        }
        self._write_json(job_dir / "status.json", status)
        task = asyncio.create_task(self._run_background_job(job_dir, args, req_hash))
        self._tasks[job_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(job_id, None))

        credits = 1 if args.mode == "local" else 5
        text = (
            f"### 已创建异步简报生成任务\n"
            f"- `job_id`: `{job_id}`\n"
            f"- 状态：`queued`（模式：`{args.mode}`，模板：`{args.template_id}`）\n"
            f"- 下一步：调用 `nbppt_get_job_status` 传入 `{{\"job_id\": \"{job_id}\"}}` 查询进度并领取不可变 `.pptx` / `.html` 图件。"
        )
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": status,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": False,
                    "resultHash": req_hash[:24],
                    "receiptId": f"rcpt_job_{job_id[:12]}",
                    "suggestedCredits": credits,
                }
            },
            "isError": False,
        }

    def handle_get_job_status(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = GetJobStatusArgs.model_validate(raw_args)
        job_dir = self._job_dir(tenant_id, args.job_id)
        status_path = job_dir / "status.json"
        if not status_path.is_file() or status_path.is_symlink():
            return {
                "content": [{"type": "text", "text": f"任务 `{args.job_id}` 不存在或无权访问。"}],
                "structuredContent": {"error": "job_not_found", "job_id": args.job_id},
                "isError": True,
            }
        status = json.loads(status_path.read_text(encoding="utf-8"))
        if status.get("state") in {"queued", "running"} and args.job_id not in self._tasks:
            status.update(state="failed", message="服务已重启，异步任务中断；请重新提交。")
            self._write_json(status_path, status)

        meta: Dict[str, Any] = {
            "flyingnick.com/usage": {
                "cacheHit": True,
                "resultHash": status.get("result_hash") or args.job_id[:24],
                "receiptId": f"rcpt_stat_{args.job_id[:12]}",
                "suggestedCredits": 0,
            }
        }
        artifacts_meta: List[Dict[str, Any]] = []
        if status.get("state") == "completed":
            if status.get("pptx_artifact_id"):
                artifacts_meta.append({"artifactId": status["pptx_artifact_id"], "purpose": "pptx_download", "sensitive": True})
            if status.get("html_artifact_id"):
                artifacts_meta.append({"artifactId": status["html_artifact_id"], "purpose": "interactive_html_download", "sensitive": True})
            if artifacts_meta:
                meta["flyingnick.com/artifacts"] = artifacts_meta

        lines = [
            f"### 简报任务 `{args.job_id}` 状态：`{status.get('state')}`",
            f"- 标题：{status.get('title', '—')}",
            f"- 说明：{status.get('message', '')}",
        ]
        if status.get("state") == "completed":
            lines.append(f"- 幻灯页数：{status.get('slide_count')} 页 ｜ 审计：`{'PASS' if (status.get('audit') or {}).get('passed') else 'WARN'}`")
            lines.append(f"- 不可变图件标识：PPTX=`{status.get('pptx_artifact_id')}` ｜ HTML=`{status.get('html_artifact_id')}`")

        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": status,
            "_meta": meta,
            "isError": status.get("state") == "failed",
        }

    def handle_render_interactive_web(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = RenderInteractiveWebArgs.model_validate(raw_args)
        if not args.content.strip():
            raise ValueError("content 不能为空白字符")
        if args.report is not None:
            report = Report.model_validate(args.report)
            mode = "ai"
        else:
            report = local_report(args.content, args.title)
            mode = "local"

        brand_id = args.brand_id or args.template_id
        data = ExportInput(
            report=report,
            content=args.content,
            mode=mode,  # type: ignore[arg-type]
            theme=args.theme,  # type: ignore[arg-type]
            brand_id=brand_id,
        )
        validate_evidence(data.report, data.content)
        validate_overview(data)
        html_str = export_html(data)
        html_bytes = html_str.encode("utf-8")

        spec_hash = _sha256_hex(
            {
                "tool": "nbppt_render_interactive_web",
                "report": data.report.model_dump(),
                "content": args.content,
                "brand_id": brand_id,
                "theme": args.theme,
            }
        )
        web_id = f"nbppt_web_{spec_hash[:32]}.html"
        self.write_artifact(web_id, html_bytes)

        seen_set = self._tenant_render_seen.setdefault(tenant_id, set())
        cache_hit = spec_hash in seen_set
        seen_set.add(spec_hash)
        suggested_credits = 0 if cache_hit else 1

        visual_count = sum(len(s.visuals) for s in data.report.sections)
        structured = {
            "ok": True,
            "title": data.report.title,
            "summary": data.report.summary,
            "mode": mode,
            "brand_id": brand_id,
            "theme": args.theme,
            "section_count": len(data.report.sections),
            "visual_count": visual_count,
            "html_bytes": len(html_bytes),
            "html_artifact_id": web_id,
            "cache_hit": cache_hit,
            "result_hash": spec_hash[:24],
        }
        lines = [
            f"### NB-PPT 已直出灵动交互网页：{data.report.title}",
            f"- 核心摘要：{data.report.summary or '（按原文结构呈现）'}",
            f"- 交互特性：{len(data.report.sections)} 个章节、{visual_count} 个动态图组件、品牌色板 `{brand_id}`、纯离线单文件（{len(html_bytes) // 1024} KB），内置演示/阅读/一页总览模式与动态图表入场动效。",
            f"- 不可变图件标识（由 `mcp-edge` 签发限时下载）：交互网页=`{web_id}`",
        ]
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": structured,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": cache_hit,
                    "resultHash": spec_hash[:24],
                    "receiptId": f"rcpt_nbweb_{spec_hash[:12]}",
                    "suggestedCredits": suggested_credits,
                },
                "flyingnick.com/artifacts": [
                    {"artifactId": web_id, "purpose": "interactive_web_download", "sensitive": True}
                ],
            },
            "isError": False,
        }

    def _build_motion_video_artifacts(self, video_spec: Dict[str, Any], spec_hash: str) -> Tuple[str, Optional[str], Dict[str, Any]]:
        import importlib.util
        import shutil
        import tempfile

        short_hash = spec_hash[:32]
        mp4_id = f"nbppt_video_{short_hash}.mp4"
        cover_id: Optional[str] = f"nbppt_vcover_{short_hash}.png"
        existing_mp4 = self.resolve_artifact(mp4_id)
        if existing_mp4 is not None:
            existing_cover = self.resolve_artifact(cover_id)
            return (
                mp4_id,
                cover_id if existing_cover is not None else None,
                {
                    "status": "ok",
                    "engine": "nbppt-graphical-motion-video-20fps",
                    "scene_count": len(video_spec.get("video_scenes") or []) or 3,
                    "bytes": existing_mp4.stat().st_size,
                    "reused_artifact": True,
                },
            )

        script_path = BASE_DIR / "worker" / "agent_skills" / ".claude" / "skills" / "jimeng-video" / "scripts" / "jimeng_pipeline.py"
        if not script_path.is_file():
            raise RuntimeError("视频动效引擎脚本不存在")
        mod_spec = importlib.util.spec_from_file_location("nbppt_jimeng_pipeline", script_path)
        if not mod_spec or not mod_spec.loader:
            raise RuntimeError("无法加载视频动效引擎模块")
        mod = importlib.util.module_from_spec(mod_spec)
        mod_spec.loader.exec_module(mod)

        tmp_root = Path(tempfile.mkdtemp(prefix="nbppt_vid_"))
        try:
            spec_file = tmp_root / "video_spec.json"
            out_mp4 = tmp_root / "out.mp4"
            spec_file.write_text(json.dumps(video_spec, ensure_ascii=False), encoding="utf-8")
            render_info = mod.synthesize_video_from_spec(spec_file, out_mp4)
            if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
                raise RuntimeError("视频渲染完成但未产出有效 .mp4 文件")
            mp4_bytes = out_mp4.read_bytes()
            self.write_artifact(mp4_id, mp4_bytes)

            final_cover_id: Optional[str] = None
            kfs = render_info.get("keyframes") or []
            if kfs and Path(kfs[0]).is_file():
                kf_bytes = Path(kfs[0]).read_bytes()
                if len(kf_bytes) < 512_000:
                    self.write_artifact(cover_id, kf_bytes)
                    final_cover_id = cover_id

            return (
                mp4_id,
                final_cover_id,
                {
                    "status": "ok",
                    "engine": render_info.get("engine", "nbppt-graphical-motion-video-20fps"),
                    "scene_count": render_info.get("scene_count", 3),
                    "total_frames_rendered": render_info.get("total_frames_rendered", 0),
                    "bytes": len(mp4_bytes),
                    "reused_artifact": False,
                },
            )
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)

    async def handle_render_motion_video(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = RenderMotionVideoArgs.model_validate(raw_args)
        video_spec: Dict[str, Any] = {
            "task_summary_cn": args.title_cn,
            "video_scenes": [s.model_dump() for s in args.video_scenes],
            "chart_config": args.chart_config,
            "kpis": args.kpis,
        }
        spec_hash = _sha256_hex({"tool": "nbppt_render_motion_video", "spec": video_spec})
        mp4_id, cover_id, info = await asyncio.to_thread(self._build_motion_video_artifacts, video_spec, spec_hash)

        seen_set = self._tenant_render_seen.setdefault(tenant_id, set())
        cache_hit = spec_hash in seen_set
        seen_set.add(spec_hash)
        suggested_credits = 0 if cache_hit else 3

        artifacts_meta: List[Dict[str, Any]] = [
            {"artifactId": mp4_id, "purpose": "motion_video_mp4_download", "sensitive": True}
        ]
        if cover_id:
            artifacts_meta.append({"artifactId": cover_id, "purpose": "video_cover_png", "sensitive": True})

        structured: Dict[str, Any] = {
            "ok": True,
            "title": args.title_cn,
            "scene_count": info.get("scene_count"),
            "total_frames_rendered": info.get("total_frames_rendered"),
            "mp4_bytes": info.get("bytes"),
            "mp4_artifact_id": mp4_id,
            "cover_png_artifact_id": cover_id,
            "cache_hit": cache_hit,
            "result_hash": spec_hash[:24],
        }
        lines = [
            f"### NB-PPT 已确定性生成商业动效视频：{args.title_cn}",
            f"- 规格：1280×720 H.264 `.mp4`（含 AAC 音轨与中文字幕）｜共 **{info.get('scene_count')}** 个动效分镜｜体积 **{max(1, int(info.get('bytes', 0)) // 1024)} KB**",
            f"- 不可变图件标识（由 `mcp-edge` 签发限时下载）：MP4=`{mp4_id}`" + (f" ｜ 封面PNG=`{cover_id}`" if cover_id else ""),
        ]
        return {
            "content": [{"type": "text", "text": "\n".join(lines)}],
            "structuredContent": structured,
            "_meta": {
                "flyingnick.com/usage": {
                    "cacheHit": cache_hit,
                    "resultHash": spec_hash[:24],
                    "receiptId": f"rcpt_nbvid_{spec_hash[:12]}",
                    "suggestedCredits": suggested_credits,
                },
                "flyingnick.com/artifacts": artifacts_meta,
            },
            "isError": False,
        }

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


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


def _verify_auth(request: Request, config: EdgeMcpConfig, rpc_method: str, rpc_id: Any) -> Optional[Tuple[Optional[JSONResponse], Dict[str, Any]]]:
    """Authenticate upstream Bearer and optional/required X-FN-Identity header."""
    if not config.allow_anonymous:
        if not config.upstream_token:
            return JSONResponse({"error": "upstream_token_not_configured"}, status_code=503, headers={"Cache-Control": "no-store"}), {}
        auth_header = request.headers.get("authorization", "")
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), config.upstream_token):
            return JSONResponse({"error": "unauthorized", "message": "无效的上游鉴权凭据"}, status_code=401, headers={"Cache-Control": "no-store"}), {}

    id_header = request.headers.get("x-fn-identity")
    if id_header:
        try:
            claims = verify_fn_identity(id_header.strip(), config.identity_key, expected_audience=config.identity_audience)
            return None, claims
        except PermissionError as exc:
            return JSONResponse({"error": "invalid_identity", "message": str(exc)}, status_code=401, headers={"Cache-Control": "no-store"}), {}

    if rpc_method == "tools/call" and config.require_identity:
        return JSONResponse({"error": "identity_required", "message": "tools/call 必须携带有效 X-FN-Identity 签名头"}, status_code=401, headers={"Cache-Control": "no-store"}), {}

    return None, {"tenantId": "direct-probe", "subject": "direct-probe", "keyId": "direct-probe"}


def create_edge_app(config: Optional[EdgeMcpConfig] = None) -> FastAPI:
    cfg = config or EdgeMcpConfig.from_env()
    runtime = EdgeMcpRuntime(cfg)

    @asynccontextmanager
    async def _lifespan(_: FastAPI):
        try:
            yield
        finally:
            await runtime.shutdown()

    app = FastAPI(title="NB-PPT MCP Edge Upstream", docs_url=None, redoc_url=None, lifespan=_lifespan)
    app.state.edge_config = cfg
    app.state.edge_runtime = runtime

    @app.middleware("http")
    async def _loopback_and_security(request: Request, call_next: Any) -> Response:
        host = (request.url.hostname or "").lower()
        if host not in LOOPBACK_HOSTS:
            return JSONResponse({"error": "loopback_only", "message": "仅允许本机回环或私网直连访问"}, status_code=403)
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers.setdefault("Cache-Control", "no-store")
        return resp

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
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > MAX_BODY_BYTES:
                return _rpc_error(None, -32000, "请求体过大", "payload_too_large", status_code=413)
        try:
            envelope = json.loads(bytes(raw).decode("utf-8"))
        except Exception:
            return _rpc_error(None, -32700, "请求体不是合法的 JSON-RPC 2.0 报文", "parse_error", status_code=400)

        if not isinstance(envelope, dict):
            return _rpc_error(None, -32600, "无效的 JSON-RPC 请求对象", "invalid_request", status_code=400)

        rpc_id = envelope.get("id")
        method = str(envelope.get("method") or "")
        params = envelope.get("params") or {}
        if not isinstance(params, dict):
            return _rpc_error(rpc_id, -32602, "params 必须为 JSON 对象", "invalid_params", status_code=400)

        auth_res = _verify_auth(request, cfg, method, rpc_id)
        assert auth_res is not None
        err_resp, claims = auth_res
        if err_resp is not None:
            return err_resp

        if method.startswith("notifications/"):
            return Response(status_code=202)

        if method == "initialize":
            version = _negotiate_protocol(params.get("protocolVersion"))
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "protocolVersion": version,
                        "capabilities": {
                            "tools": {"listChanged": False},
                            "resources": {"subscribe": False, "listChanged": False},
                        },
                        "serverInfo": {"name": "nb-ppt-mcp", "version": "1.0.0"},
                    },
                },
                headers={"Cache-Control": "no-store"},
            )

        if method == "ping":
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": {}}, headers={"Cache-Control": "no-store"})

        if method == "tools/list":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": rpc_id, "result": {"tools": EDGE_TOOLS_MANIFEST}},
                headers={"Cache-Control": "no-store"},
            )

        if method == "resources/list":
            return JSONResponse(
                {"jsonrpc": "2.0", "id": rpc_id, "result": {"resources": EDGE_RESOURCES_MANIFEST}},
                headers={"Cache-Control": "no-store"},
            )

        if method == "resources/read":
            uri = str(params.get("uri") or "")
            if uri != UI_DECK_URI:
                return _rpc_error(rpc_id, -32602, f"未知 UI 资源 URI: {uri}", "resource_not_found", status_code=200)
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "contents": [{"uri": UI_DECK_URI, "mimeType": UI_MIME_TYPE, "text": DECK_PREVIEW_HTML}]
                    },
                },
                headers={"Cache-Control": "no-store"},
            )

        if method == "tools/call":
            tool_name = str(params.get("name") or "")
            arguments = params.get("arguments") or {}
            if not isinstance(arguments, dict):
                return _rpc_error(rpc_id, -32602, "tools/call.arguments 必须为 JSON 对象", "invalid_params", status_code=200)
            tenant_id = str(claims["tenantId"])
            try:
                if tool_name == "nbppt_list_templates":
                    tool_res = runtime.handle_list_templates(arguments)
                elif tool_name == "nbppt_validate_spec":
                    tool_res = runtime.handle_validate_spec(arguments)
                elif tool_name == "nbppt_render_deck":
                    tool_res = runtime.handle_render_deck(arguments, tenant_id)
                elif tool_name == "nbppt_submit_report_job":
                    tool_res = await runtime.handle_submit_report_job(arguments, tenant_id)
                elif tool_name == "nbppt_get_job_status":
                    tool_res = runtime.handle_get_job_status(arguments, tenant_id)
                elif tool_name == "nbppt_render_interactive_web":
                    tool_res = runtime.handle_render_interactive_web(arguments, tenant_id)
                elif tool_name == "nbppt_render_motion_video":
                    tool_res = await runtime.handle_render_motion_video(arguments, tenant_id)
                else:
                    return _rpc_error(rpc_id, -32601, f"未注册工具: {tool_name}", "tool_not_found", status_code=200)
            except EvidenceIssues as exc:
                tool_res = {
                    "content": [{"type": "text", "text": f"证据或引文校验未通过：{exc}"}],
                    "structuredContent": {"valid": False, "error": "evidence_issues", "issues": exc.issues},
                    "isError": True,
                }
            except ValidationError as exc:
                errs = [{"loc": ".".join(str(x) for x in e.get("loc", ())), "msg": e.get("msg")} for e in exc.errors()[:10]]
                tool_res = {
                    "content": [{"type": "text", "text": f"输入字段校验失败：{errs}"}],
                    "structuredContent": {"valid": False, "error": "validation_error", "errors": errs},
                    "isError": True,
                }
            except Exception as exc:
                tool_res = {
                    "content": [{"type": "text", "text": f"执行失败：{exc}"}],
                    "structuredContent": {"valid": False, "error": type(exc).__name__, "message": str(exc)},
                    "isError": True,
                }
            return JSONResponse({"jsonrpc": "2.0", "id": rpc_id, "result": tool_res}, headers={"Cache-Control": "no-store"})

        return _rpc_error(rpc_id, -32601, f"未知方法: {method}", "method_not_found", status_code=200)

    @app.get("/internal/artifacts/{artifact_id}")
    async def internal_artifact(artifact_id: str, request: Request) -> Response:
        if not cfg.allow_anonymous:
            if not cfg.upstream_token:
                raise HTTPException(503, "上游未配置鉴权密钥")
            auth_header = request.headers.get("authorization", "")
            scheme, _, token = auth_header.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(token.strip(), cfg.upstream_token):
                raise HTTPException(401, "未授权访问内部图件")

        if not ARTIFACT_ID_RE.fullmatch(artifact_id):
            raise HTTPException(400, "非法图件编号")
        target = runtime.resolve_artifact(artifact_id)
        if not target:
            raise HTTPException(404, "图件不存在")

        suffix = target.suffix.lower()
        if suffix == ".pptx":
            media_type = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        elif suffix == ".html":
            media_type = "text/html; charset=utf-8"
        elif suffix == ".png":
            media_type = "image/png"
        elif suffix == ".mp4":
            media_type = "video/mp4"
        else:
            media_type = "application/octet-stream"

        return FileResponse(
            target,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{artifact_id}"',
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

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

"""Pure runtime & tenant/artifact orchestration seam for NB-PPT MCP Edge Upstream."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from gateway.config import BASE_DIR
from gateway.template_registry import list_available_templates
from tools.report_studio.app import _list_brand_packs
from tools.report_studio.models import ExportInput, Report
from tools.report_studio.overview import validate_overview
from tools.report_studio.evidence import validate_evidence
from tools.report_studio.quality import review_report

from .engines import RenderEngines, default_production_engines
from .fn_edge_guard import EdgeGuardError, load_private_secret
from .tools import (
    GetJobStatusArgs,
    ListTemplatesArgs,
    RenderDeckArgs,
    RenderInteractiveWebArgs,
    RenderMotionVideoArgs,
    SubmitReportJobArgs,
    TOOL_SPECS_BY_NAME,
    VISUAL_CATALOG,
    ValidateSpecArgs,
)

ARTIFACT_ID_RE = re.compile(r"^[A-Za-z0-9._-]{4,128}$")
JOB_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_BRAND_TEMPLATE_IDS = frozenset({"abu9-exec-report", "yonyou-ci-bg"})


def _stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_hex(value: Any) -> str:
    text = value if isinstance(value, str) else _stable_json(value)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_secret_value(file_path: str, direct_val: str) -> str:
    if file_path:
        try:
            return load_private_secret(Path(file_path), min_length=16, enforce_0600=True)
        except (EdgeGuardError, ValueError) as exc:
            raise RuntimeError(str(exc)) from exc
    return direct_val.strip()


class _TenantRenderCache:
    """Bounded per-tenant LRU cache of spec digests so long-lived daemons stay memory-safe."""

    def __init__(self, *, max_tenants: int = 512, max_hashes_per_tenant: int = 512):
        self._max_tenants = max(1, max_tenants)
        self._max_hashes = max(1, max_hashes_per_tenant)
        self._by_tenant: OrderedDict[str, OrderedDict[str, None]] = OrderedDict()

    def mark_and_check_hit(self, tenant_id: str, spec_hash: str) -> bool:
        bucket = self._by_tenant.get(tenant_id)
        if bucket is None:
            if len(self._by_tenant) >= self._max_tenants:
                self._by_tenant.popitem(last=False)
            bucket = OrderedDict()
            self._by_tenant[tenant_id] = bucket
        else:
            self._by_tenant.move_to_end(tenant_id)

        hit = spec_hash in bucket
        if hit:
            bucket.move_to_end(spec_hash)
        else:
            if len(bucket) >= self._max_hashes:
                bucket.popitem(last=False)
            bucket[spec_hash] = None
        return hit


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


class EdgeMcpRuntime:
    """Isolated runtime managing tenant artifacts, LRU usage dedup, and background jobs."""

    def __init__(self, config: EdgeMcpConfig, engines: Optional[RenderEngines] = None):
        self.config = config
        self.engines = engines or default_production_engines()
        self.config.artifacts_dir.mkdir(parents=True, exist_ok=True)
        self.config.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._render_cache = _TenantRenderCache()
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

    def _usage_meta(
        self,
        *,
        result_hash: str,
        receipt_prefix: str,
        base_credits: int,
        tenant_id: Optional[str] = None,
        cache_key: Optional[str] = None,
        receipt_suffix: Optional[str] = None,
    ) -> Tuple[bool, Dict[str, Any]]:
        if tenant_id is not None and cache_key is not None:
            cache_hit = self._render_cache.mark_and_check_hit(tenant_id, cache_key)
        else:
            cache_hit = base_credits == 0
        credits = 0 if cache_hit else base_credits
        suffix = receipt_suffix or result_hash[:12]
        return cache_hit, {
            "cacheHit": cache_hit,
            "resultHash": result_hash,
            "receiptId": f"{receipt_prefix}{suffix}",
            "suggestedCredits": credits,
        }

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
        return {"brands": brands, "templates": templates, "visual_catalog": VISUAL_CATALOG}

    def _build_export_artifacts(
        self,
        data: ExportInput,
        *,
        compact: bool,
        template_id: str,
        spec_hash: str,
        include_cover_png: bool = False,
    ) -> Tuple[str, str, Optional[str], Optional[str], Dict[str, Any]]:
        raw_pptx = self.engines.export_pptx(data, compact=compact, template_id=template_id)
        html_str = self.engines.export_html(data)
        audit = self.engines.audit_pptx(raw_pptx)

        short_hash = spec_hash[:32]
        pptx_id = f"nbppt_pptx_{short_hash}.pptx"
        html_id = f"nbppt_html_{short_hash}.html"
        self.write_artifact(pptx_id, raw_pptx)
        self.write_artifact(html_id, html_str.encode("utf-8"))

        cover_id: Optional[str] = None
        cover_b64_url: Optional[str] = None
        if include_cover_png:
            png_bytes = self.engines.render_cover_png(raw_pptx, self.config.artifacts_dir)
            if png_bytes and len(png_bytes) < 512_000:
                cover_id = f"nbppt_cover_{short_hash}.png"
                self.write_artifact(cover_id, png_bytes)
                cover_b64_url = "data:image/png;base64," + base64.b64encode(png_bytes).decode("ascii")

        return pptx_id, html_id, cover_id, cover_b64_url, audit

    def handle_list_templates(self, raw_args: Dict[str, Any]) -> Dict[str, Any]:
        args = ListTemplatesArgs.model_validate(raw_args)
        catalog = self._safe_templates(args.category)
        result_hash = _sha256_hex({"tool": "nbppt_list_templates", "category": args.category or "", "catalog": catalog})[:24]
        _, usage = self._usage_meta(result_hash=result_hash, receipt_prefix="rcpt_nbppt_", base_credits=0)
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
            "_meta": {"flyingnick.com/usage": usage},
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
        _, usage = self._usage_meta(result_hash=result_hash, receipt_prefix="rcpt_nbppt_", base_credits=0)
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
            "_meta": {"flyingnick.com/usage": usage},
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
            brand_id=args.brand_id or (args.template_id if args.template_id in _BRAND_TEMPLATE_IDS else ""),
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

        cache_hit, usage = self._usage_meta(
            result_hash=spec_hash[:24],
            receipt_prefix="rcpt_nbppt_",
            base_credits=2,
            tenant_id=tenant_id,
            cache_key=spec_hash,
        )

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
            "_meta": {"flyingnick.com/usage": usage, "flyingnick.com/artifacts": artifacts_meta},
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
                    report = self.engines.local_report(args.content, args.title)
                else:
                    report = await self.engines.ai_report(args.content, args.title)

                brand = args.brand_id or (args.template_id if args.template_id in _BRAND_TEMPLATE_IDS else "")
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

    async def wait_for_job(self, job_id: str, timeout: float = 5.0) -> None:
        """Deterministically await an in-flight background job (primarily for fast tests)."""
        task = self._tasks.get(job_id)
        if task is not None:
            await asyncio.wait_for(asyncio.shield(task), timeout=timeout)

    async def handle_submit_report_job(self, raw_args: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        args = SubmitReportJobArgs.model_validate(raw_args)
        if not args.content.strip():
            raise ValueError("content 不能为空白字符")
        if args.mode == "ai" and not self.engines.report_provider():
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
        _, usage = self._usage_meta(
            result_hash=req_hash[:24],
            receipt_prefix="rcpt_job_",
            base_credits=credits,
            receipt_suffix=job_id[:12],
        )
        usage["cacheHit"] = False
        text = (
            f"### 已创建异步简报生成任务\n"
            f"- `job_id`: `{job_id}`\n"
            f"- 状态：`queued`（模式：`{args.mode}`，模板：`{args.template_id}`）\n"
            f"- 下一步：调用 `nbppt_get_job_status` 传入 `{{\"job_id\": \"{job_id}\"}}` 查询进度并领取不可变 `.pptx` / `.html` 图件。"
        )
        return {
            "content": [{"type": "text", "text": text}],
            "structuredContent": status,
            "_meta": {"flyingnick.com/usage": usage},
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

        _, usage = self._usage_meta(
            result_hash=status.get("result_hash") or args.job_id[:24],
            receipt_prefix="rcpt_stat_",
            base_credits=0,
            receipt_suffix=args.job_id[:12],
        )
        meta: Dict[str, Any] = {"flyingnick.com/usage": usage}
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
            report = self.engines.local_report(args.content, args.title)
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
        html_str = self.engines.export_html(data)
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

        cache_hit, usage = self._usage_meta(
            result_hash=spec_hash[:24],
            receipt_prefix="rcpt_nbweb_",
            base_credits=1,
            tenant_id=tenant_id,
            cache_key=spec_hash,
        )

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
                "flyingnick.com/usage": usage,
                "flyingnick.com/artifacts": [
                    {"artifactId": web_id, "purpose": "interactive_web_download", "sensitive": True}
                ],
            },
            "isError": False,
        }

    def _build_motion_video_artifacts(self, video_spec: Dict[str, Any], spec_hash: str) -> Tuple[str, Optional[str], Dict[str, Any]]:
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

        tmp_root = Path(tempfile.mkdtemp(prefix="nbppt_vid_"))
        try:
            out_mp4 = tmp_root / "out.mp4"
            render_info = self.engines.synthesize_video(video_spec, out_mp4)
            if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
                raise RuntimeError("视频渲染完成但未产出有效 .mp4 文件")
            mp4_bytes = out_mp4.read_bytes()
            self.write_artifact(mp4_id, mp4_bytes)

            final_cover_id: Optional[str] = None
            cover_bytes = render_info.get("cover_bytes")
            if isinstance(cover_bytes, (bytes, bytearray)) and len(cover_bytes) < 512_000:
                self.write_artifact(cover_id, bytes(cover_bytes))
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

        cache_hit, usage = self._usage_meta(
            result_hash=spec_hash[:24],
            receipt_prefix="rcpt_nbvid_",
            base_credits=3,
            tenant_id=tenant_id,
            cache_key=spec_hash,
        )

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
            "_meta": {"flyingnick.com/usage": usage, "flyingnick.com/artifacts": artifacts_meta},
            "isError": False,
        }

    async def call_tool(self, tool_name: str, arguments: Dict[str, Any], tenant_id: str) -> Dict[str, Any]:
        """Dispatch an MCP tools/call invocation using the declarative TOOL_SPECS_BY_NAME table."""
        spec = TOOL_SPECS_BY_NAME.get(tool_name)
        if spec is None:
            raise KeyError(tool_name)
        handler = getattr(self, spec.handler_attr)
        args = (arguments, tenant_id) if spec.passes_tenant else (arguments,)
        if spec.is_async:
            return await handler(*args)
        return handler(*args)

    async def shutdown(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

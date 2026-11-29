"""Engine adapter seam isolating deterministic exporters, AI providers, cover rendering, and video pipelines."""
from __future__ import annotations

import importlib.util
import inspect
import io
import json
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from gateway.config import BASE_DIR
from gateway.reports import _available_report_provider
from tools.report_studio.app import export_html, local_report
from tools.report_studio.generator import ai_report, design_editorial, design_reading
from tools.report_studio.models import ExportInput, Report
from tools.report_studio.pptx_exporter import audit_pptx_bytes, export_pptx_bytes


@dataclass(frozen=True)
class RenderEngines:
    """Explicit dependency seam so runtime logic stays pure and testable without monkeypatching."""

    export_pptx: Callable[..., bytes]
    audit_pptx: Callable[[bytes], Dict[str, Any]]
    export_html: Callable[[ExportInput], str]
    local_report: Callable[[str, str], Report]
    ai_report: Callable[[str, str], Awaitable[Report]]
    report_provider: Callable[[], Any]
    render_cover_png: Callable[[bytes, Path], Optional[bytes]]
    synthesize_video: Callable[[Dict[str, Any], Path], Dict[str, Any]]


def _prod_render_cover_png(raw_pptx: bytes, scratch_dir: Path) -> Optional[bytes]:
    try:
        from PIL import Image
        from worker.visual_qa import render_pptx_to_pngs
    except ImportError:
        return None

    tmp_dir = scratch_dir / f".render_{uuid.uuid4().hex[:10]}"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    try:
        tmp_pptx = tmp_dir / "deck.pptx"
        tmp_pptx.write_bytes(raw_pptx)
        pngs = render_pptx_to_pngs(tmp_pptx, tmp_dir / "pngs", max_slides=1)
        if not pngs:
            return None
        with Image.open(pngs[0]) as im:
            im.thumbnail((1280, 720))
            buf = io.BytesIO()
            im.save(buf, format="PNG", optimize=True)
            png_bytes = buf.getvalue()
        return png_bytes if len(png_bytes) < 512_000 else None
    except Exception:
        return None
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


async def _prod_ai_report(content: str, title: str) -> Report:
    if "engine_mode" in inspect.signature(ai_report).parameters:
        report = await ai_report(content, title, engine_mode="dual")
    else:
        report = await ai_report(content, title)
    if len(content) < 12000:
        report = await design_reading(report, content)
        report = await design_editorial(report, content)
    return report


def _prod_synthesize_video(video_spec: Dict[str, Any], out_mp4: Path) -> Dict[str, Any]:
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
        spec_file.write_text(json.dumps(video_spec, ensure_ascii=False), encoding="utf-8")
        info = mod.synthesize_video_from_spec(spec_file, out_mp4)
        if not out_mp4.is_file() or out_mp4.stat().st_size == 0:
            raise RuntimeError("视频渲染完成但未产出有效 .mp4 文件")
        out_info = dict(info)
        kfs = info.get("keyframes") or []
        if kfs and Path(kfs[0]).is_file():
            kf_bytes = Path(kfs[0]).read_bytes()
            if len(kf_bytes) < 512_000:
                out_info["cover_bytes"] = kf_bytes
        return out_info
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def default_production_engines() -> RenderEngines:
    return RenderEngines(
        export_pptx=export_pptx_bytes,
        audit_pptx=audit_pptx_bytes,
        export_html=export_html,
        local_report=local_report,
        ai_report=_prod_ai_report,
        report_provider=_available_report_provider,
        render_cover_png=_prod_render_cover_png,
        synthesize_video=_prod_synthesize_video,
    )

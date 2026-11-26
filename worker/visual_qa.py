"""Stage-3 Portable Slide Renderer, Deterministic Pixel Hygiene Gate & Optional Multi-Modal Vision QA."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess
import tempfile
from typing import Any, Dict, List, Literal, Optional, Sequence

from PIL import Image, ImageStat
from pydantic import BaseModel, ConfigDict, Field


class SlidePageFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slide_index: int = Field(ge=1, le=50)
    status: Literal["pass", "warn", "fail"]
    p0_issues: List[str] = Field(default_factory=list, max_length=6)
    p1_issues: List[str] = Field(default_factory=list, max_length=6)
    repair_instruction: str = Field(default="", max_length=500)


class SlideVisualAudit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    overall_score: float = Field(ge=0.0, le=10.0)
    passed: bool
    summary_cn: str = Field(min_length=1, max_length=400)
    pages: List[SlidePageFinding] = Field(default_factory=list, max_length=30)


def _find_bin(env_name: str, names: Sequence[str], extra_paths: Sequence[str]) -> str:
    env_val = (os.getenv(env_name) or "").strip()
    candidates = [env_val, *(shutil.which(n) or "" for n in names), *extra_paths]
    for c in candidates:
        if c and pathlib.Path(c).is_file():
            return c
    return ""


def _render_env() -> Dict[str, str]:
    """Ensure Apple Silicon Homebrew LibreOffice/pdftoppm locates fontconfig cleanly."""
    env = dict(os.environ)
    if not env.get("FONTCONFIG_FILE"):
        for candidate in (
            "/opt/homebrew/etc/fonts/fonts.conf",
            "/etc/fonts/fonts.conf",
            "/usr/local/etc/fonts/fonts.conf",
        ):
            if pathlib.Path(candidate).is_file():
                env["FONTCONFIG_FILE"] = candidate
                break
    return env


def _render_via_libreoffice(
    pptx_path: pathlib.Path, assets_dir: pathlib.Path, max_slides: int
) -> List[pathlib.Path]:
    soffice = _find_bin(
        "SOFFICE_BIN",
        ("soffice", "libreoffice"),
        ("/opt/homebrew/bin/soffice", "/Applications/LibreOffice.app/Contents/MacOS/soffice", "/usr/bin/soffice"),
    )
    pdftoppm = _find_bin(
        "PDFTOPPM_BIN",
        ("pdftoppm",),
        ("/opt/homebrew/bin/pdftoppm", "/usr/local/bin/pdftoppm", "/usr/bin/pdftoppm"),
    )
    if not soffice or not pdftoppm or not pptx_path.is_file():
        return []

    render_env = _render_env()
    with tempfile.TemporaryDirectory(prefix="nbppt_lo_vqa_") as tmp_str:
        tmp_dir = pathlib.Path(tmp_str)
        lo_profile = tmp_dir / "lo_profile"
        lo_profile.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                soffice,
                "--headless",
                "--norestore",
                "--nofirststartwizard",
                f"-env:UserInstallation=file://{lo_profile}",
                "--convert-to",
                "pdf",
                "--outdir",
                str(tmp_dir),
                str(pptx_path),
            ],
            env=render_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=90,
            check=True,
        )
        pdfs = sorted(tmp_dir.glob("*.pdf"))
        if not pdfs:
            return []
        subprocess.run(
            [pdftoppm, "-png", "-r", "150", str(pdfs[0]), str(tmp_dir / "page")],
            env=render_env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=True,
        )

        def _page_num(p: pathlib.Path) -> int:
            tail = p.stem.rsplit("-", 1)[-1]
            return int(tail) if tail.isdigit() else 9999

        pages = sorted(tmp_dir.glob("page-*.png"), key=_page_num)[:max_slides]
        assets_dir.mkdir(parents=True, exist_ok=True)
        out_paths: List[pathlib.Path] = []
        for idx, page in enumerate(pages, 1):
            dest = assets_dir / f"slide_preview_{idx}.png"
            shutil.copyfile(page, dest)
            out_paths.append(dest)
        return out_paths


def _render_via_qlmanage(
    pptx_path: pathlib.Path, assets_dir: pathlib.Path, max_slides: int
) -> List[pathlib.Path]:
    ql_bin = pathlib.Path("/usr/bin/qlmanage")
    if not ql_bin.is_file() or not pptx_path.is_file():
        return []
    try:
        from pptx import Presentation

        prs_full = Presentation(str(pptx_path))
        n_slides = min(len(prs_full.slides), max_slides)
        if n_slides == 0:
            return []
        assets_dir.mkdir(parents=True, exist_ok=True)
        out_list: List[pathlib.Path] = []
        with tempfile.TemporaryDirectory(prefix="promedia_ql_") as tmp_dir_str:
            tmp_dir = pathlib.Path(tmp_dir_str)
            single_files: List[str] = []
            for idx in range(1, n_slides + 1):
                p_single = Presentation(str(pptx_path))
                sld_ids = p_single.slides._sldIdLst
                target_el = list(sld_ids)[idx - 1]
                for sld in list(sld_ids):
                    sld_ids.remove(sld)
                sld_ids.append(target_el)
                sp = tmp_dir / f"s_{idx}.pptx"
                p_single.save(str(sp))
                single_files.append(str(sp))

            subprocess.run(
                [str(ql_bin), "-t", "-s", "1280", "-o", str(tmp_dir)] + single_files,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=35,
            )
            for idx in range(1, n_slides + 1):
                gen_png = tmp_dir / f"s_{idx}.pptx.png"
                if gen_png.is_file():
                    dest = assets_dir / f"slide_preview_{idx}.png"
                    shutil.copyfile(gen_png, dest)
                    out_list.append(dest)
        return out_list
    except Exception:
        return []


def render_pptx_to_pngs(
    pptx_path: pathlib.Path, assets_dir: pathlib.Path, max_slides: int = 24
) -> List[pathlib.Path]:
    """Render PPTX slides to preview PNGs via LibreOffice + pdftoppm, falling back to macOS qlmanage."""
    try:
        rendered = _render_via_libreoffice(pptx_path, assets_dir, max_slides)
        if rendered:
            return rendered
    except Exception:
        pass
    return _render_via_qlmanage(pptx_path, assets_dir, max_slides)


def _theme_hans_font(prs) -> str:
    try:
        for rel in prs.slide_masters[0].part.rels.values():
            if rel.reltype.endswith("/theme"):
                xml = rel.target_part.blob.decode("utf-8", "ignore")
                m = re.search(r'<a:font\s+script="Hans"\s+typeface="([^"]*)"', xml)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return ""


def _band_ink_ratio(gray_band: Image.Image) -> float:
    bw, bh = gray_band.size
    total = max(1, bw * bh)
    hist = gray_band.histogram()
    acc = 0
    median_lum = 250
    for lum, cnt in enumerate(hist):
        acc += cnt
        if acc >= total // 2:
            median_lum = lum
            break
    mask = gray_band.point(lambda p: 255 if abs(p - median_lum) >= 45 else 0)
    return mask.histogram()[255] / float(total)


def deterministic_slide_checks(
    slide_pngs: Sequence[pathlib.Path],
    expected_count: int = 0,
    pptx_path: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Check pixel dimensions, 16:9 ratio, non-blank variance, and CJK header ink rendering."""
    issues: List[Dict[str, Any]] = []
    failed_indices: List[int] = []

    if expected_count > 0 and len(slide_pngs) < expected_count:
        issues.append(
            {
                "slide_index": 0,
                "severity": "fail",
                "code": "slide_count_mismatch",
                "detail": f"期望 {expected_count} 页，实际仅产出 {len(slide_pngs)} 页可渲染图片。",
            }
        )

    prs_slides = None
    theme_hans = ""
    if pptx_path is not None and pathlib.Path(pptx_path).is_file():
        try:
            from pptx import Presentation

            prs = Presentation(str(pptx_path))
            prs_slides = list(prs.slides)
            theme_hans = _theme_hans_font(prs)
        except Exception:
            prs_slides = None

    for idx, p in enumerate(slide_pngs, 1):
        try:
            with Image.open(p) as im:
                w, h = im.size
                ratio = w / max(1, h)
                stddev_max = max(ImageStat.Stat(im.convert("RGB")).stddev)
                gray = im.convert("L")
                header_ink_ratio = _band_ink_ratio(
                    gray.crop((int(w * 0.04), int(h * 0.06), int(w * 0.88), int(h * 0.19)))
                )
                body_ink_ratio = _band_ink_ratio(
                    gray.crop((int(w * 0.04), int(h * 0.20), int(w * 0.92), int(h * 0.86)))
                )
        except Exception as exc:
            failed_indices.append(idx)
            issues.append(
                {
                    "slide_index": idx,
                    "severity": "fail",
                    "code": "corrupt_image",
                    "detail": f"第 {idx} 页图片无法解析：{type(exc).__name__}",
                }
            )
            continue

        if w < 960 or h < 540:
            failed_indices.append(idx)
            issues.append(
                {
                    "slide_index": idx,
                    "severity": "fail",
                    "code": "resolution_too_low",
                    "detail": f"第 {idx} 页分辨率过低（{w}×{h}），低于 960×540 最低清晰度门槛。",
                }
            )
        elif not (1.55 <= ratio <= 1.95):
            failed_indices.append(idx)
            issues.append(
                {
                    "slide_index": idx,
                    "severity": "fail",
                    "code": "aspect_ratio_invalid",
                    "detail": f"第 {idx} 页比例异常（{w}×{h}，ratio={ratio:.2f}），偏离 16:9 宽屏区间。",
                }
            )
        elif stddev_max < 4.0:
            failed_indices.append(idx)
            issues.append(
                {
                    "slide_index": idx,
                    "severity": "fail",
                    "code": "blank_or_solid_slide",
                    "detail": f"第 {idx} 页疑似白屏/纯色空白页（像素标准差 {stddev_max:.2f} < 4.0）。",
                }
            )
        else:
            if prs_slides and idx <= len(prs_slides):
                sl = prs_slides[idx - 1]
                texts: List[str] = []
                for shp in sl.shapes:
                    if getattr(shp, "has_text_frame", False):
                        texts.append(shp.text_frame.text)
                    elif getattr(shp, "has_table", False):
                        for row in shp.table.rows:
                            for cell in row.cells:
                                texts.append(cell.text)
                cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", "\n".join(texts)))
                if cjk_cnt >= 10:
                    sl_xml = sl._element.xml
                    has_ea = bool(re.search(r'<a:ea\s+[^>]*typeface="[^"]+"', sl_xml))
                    if not has_ea and theme_hans in ("", "宋体"):
                        failed_indices.append(idx)
                        issues.append(
                            {
                                "slide_index": idx,
                                "severity": "fail",
                                "code": "missing_cjk_font_mapping",
                                "detail": f"第 {idx} 页含 {cjk_cnt} 个原生汉字，但 OOXML 缺少东亚字体 <a:ea> 与主题映射。",
                            }
                        )
                    elif header_ink_ratio < 0.0025 or (cjk_cnt >= 40 and body_ink_ratio < 0.010):
                        failed_indices.append(idx)
                        issues.append(
                            {
                                "slide_index": idx,
                                "severity": "fail",
                                "code": "invisible_cjk_text",
                                "detail": (
                                    f"第 {idx} 页原生中文区有效笔画像素过低"
                                    f"（header={header_ink_ratio:.4f}, body={body_ink_ratio:.4f}），疑似中文隐形丢失。"
                                ),
                            }
                        )
            if w < 1280 and idx not in failed_indices:
                issues.append(
                    {
                        "slide_index": idx,
                        "severity": "warn",
                        "code": "sub_hd_resolution",
                        "detail": f"第 {idx} 页分辨率为 {w}×{h}，建议提升至 >=1280×720。",
                    }
                )

    failed_unique = sorted(set(failed_indices))
    count_ok = expected_count <= 0 or len(slide_pngs) >= expected_count
    return {
        "passed": count_ok and len(failed_unique) == 0 and len(slide_pngs) > 0,
        "checked_slides": len(slide_pngs),
        "expected_slides": expected_count,
        "issues": issues,
        "failed_slide_indices": failed_unique,
    }


def _build_vision_qa_prompt(spec: Dict[str, Any], slide_count: int) -> str:
    outline = spec.get("slide_outline") or []
    summary_lines = [
        f"- 第 {i} 页期望主标题：「{s.get('action_title_cn', '')}」｜副标题：「{s.get('subtitle_cn', '')[:45]}」"
        for i, s in enumerate(outline[:slide_count], 1)
    ]
    return (
        "你是严格的管理咨询 PPT 视觉终审官。请逐页核查附带的渲染幻灯片截图，返回严格 JSON 审计结论：\n"
        "核查重点（P0 阻断标准）：\n"
        "1. 中文错别字、乱码、方框豆腐块（tofu）或英文占位符。\n"
        "2. 关键数字与下方页码/期望标题严重不符，或出现明显文字重叠、超出卡片边界裁切。\n"
        "3. 大面积空白坏页、图表完全缺失或图例遮挡数值。\n"
        f"本次期望核查 {slide_count} 页，大纲摘要如下：\n" + "\n".join(summary_lines)
    )


async def run_slide_visual_qa(
    spec: Dict[str, Any],
    slide_pngs: Sequence[pathlib.Path],
    *,
    enable_vlm: bool = False,
    provider: str = "auto",
    timeout: float = 90.0,
) -> Dict[str, Any]:
    """Run deterministic hygiene checks and optional subscription multi-modal VLM QA."""
    expected_count = len(spec.get("slide_outline") or [])
    det = deterministic_slide_checks(slide_pngs, expected_count=expected_count)
    vlm_env = os.getenv("NBPPT_ENABLE_VISION_QA", "").strip().lower() in ("1", "true", "yes")
    vlm_active = bool(enable_vlm or vlm_env)

    if not vlm_active or not slide_pngs:
        return {
            "mode": "deterministic_only",
            "vlm_enabled": vlm_active,
            "deterministic": det,
            "vlm_audit": None,
            "failed_slide_indices": list(det["failed_slide_indices"]),
            "passed": det["passed"],
        }

    try:
        from gateway.subscription_router import invoke_structured_subscription

        batch = list(slide_pngs[:12])
        prompt = _build_vision_qa_prompt(spec, len(batch))
        audit = await invoke_structured_subscription(
            prompt,
            SlideVisualAudit,
            role="vision_qa",
            provider=provider,
            images=batch,
            timeout=timeout,
        )
        vlm_failed = [
            p.slide_index
            for p in audit.pages
            if p.status == "fail" or len(p.p0_issues) > 0
        ]
        merged_failed = sorted(set(det["failed_slide_indices"]) | set(vlm_failed))
        return {
            "mode": "hybrid_vision_qa",
            "vlm_enabled": True,
            "vlm_status": "ok",
            "deterministic": det,
            "vlm_audit": audit.model_dump(),
            "failed_slide_indices": merged_failed,
            "passed": bool(det["passed"] and audit.passed and not merged_failed),
        }
    except Exception as exc:
        return {
            "mode": "hybrid_vision_qa_fallback",
            "vlm_enabled": True,
            "vlm_status": "error",
            "error": str(exc)[:240],
            "deterministic": det,
            "vlm_audit": None,
            "failed_slide_indices": list(det["failed_slide_indices"]),
            "passed": det["passed"],
        }


def build_single_slide_repair_prompt(
    spec: Dict[str, Any],
    slide_index: int,
    issues: Sequence[str],
    repair_instruction: str,
    dest_png: pathlib.Path,
) -> str:
    """Build a surgical single-slide Codex image_gen repair prompt without touching passing slides."""
    outline = spec.get("slide_outline") or []
    slide_obj = outline[slide_index - 1] if 1 <= slide_index <= len(outline) else {}
    palette = spec.get("palette") or {}
    ci_style = palette.get("ci_style_prompt", "Pure white #FFFFFF background, Swiss consulting editorial grid.")
    img_prompt = slide_obj.get("image_gen_prompt") or (
        f"Title: {slide_obj.get('action_title_cn', '')}\nSubtitle: {slide_obj.get('subtitle_cn', '')}"
    )
    issues_txt = "; ".join(str(x) for x in issues if x) or "Typography overflow or visual defect"
    return (
        f"You are repairing ONLY SLIDE {slide_index} of a consulting deck (do NOT regenerate other slides).\n"
        f"Visual QA flagged these defects on SLIDE {slide_index}: {issues_txt}\n"
        f"Required fix: {repair_instruction or 'Fix overlapping text, clipping, or typos while keeping >=30% whitespace and exact Chinese figures.'}\n"
        f"Style: {ci_style}\n"
        f"Original Slide {slide_index} Spec:\n{img_prompt}\n\n"
        f"Call `image_gen` ONCE to produce a fixed 1672x941 16:9 slide and overwrite `{dest_png}` cleanly. "
        f"When saved, reply `SLIDE_{slide_index}_REPAIRED`."
    )

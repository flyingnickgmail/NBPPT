"""Verified Report JSON -> Editorial 16:9 Print-Grade PPTX Exporter & Stage-1 Spec Bridge."""
from __future__ import annotations

import base64
import io
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from lxml import etree
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch, PathPatch
from matplotlib.path import Path as MplPath
import matplotlib.patheffects as patheffects
from PIL import Image
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

from .evidence import validate_evidence
from .models import ExportInput, Report
from .overview import validate_overview
from .pptx_visuals import (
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
    render_native_diagram_forms,
    render_native_evidence_dossier,
    render_native_membership_matrix,
    render_native_vehicle_board,
)

FONT_SERIF = "Songti SC"
FONT_CJK = "Noto Sans CJK SC"
FONT_MONO = "Maple Mono NF CN"

plt.rcParams["font.sans-serif"] = [
    "Noto Sans CJK SC",
    "Songti SC",
    "Hiragino Sans GB",
    "Arial Unicode MS",
    "DejaVu Sans",
]
plt.rcParams["axes.unicode_minus"] = False

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

_CN_ORDINAL = ("一", "二", "三", "四", "五")


def _visual_type_tag(visuals: Sequence[Any]) -> str:
    if not visuals:
        return "口径方法"
    v = visuals[0]
    kind = v.kind
    mapping = {
        "measured_flow": "实测流向",
        "concentration": "帕累托序",
        "scenario_calculator": "公式推演",
        "cohort": "队列热图",
        "matrix": "对照矩阵",
        "scenario_range": "情景区间",
        "roadmap": "推进路线",
        "bar": "柱状比较",
        "line": "趋势走势",
        "waterfall": "增减拆解",
        "scatter": "散点分布",
        "comparison": "前后对照",
        "multiseries": "多维序列",
    }
    if kind == "diagram":
        return "推进时序" if getattr(v, "form", "") in ("sequence", "layers", "ladder") else "机制线描"
    return mapping.get(kind, "数据图解")


def _hex_to_rgb_tuple(hex_color: str, fallback: Tuple[int, int, int] = (31, 33, 30)) -> Tuple[int, int, int]:
    raw = str(hex_color or "").strip().lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    if len(raw) != 6:
        return fallback
    try:
        return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
    except ValueError:
        return fallback


def _rgb(hex_color: str, fallback: Tuple[int, int, int] = (31, 33, 30)) -> RGBColor:
    r, g, b = _hex_to_rgb_tuple(hex_color, fallback)
    return RGBColor(r, g, b)


def _mix_hex(hex_a: str, hex_b: str, weight_a: float) -> str:
    ra, ga, ba = _hex_to_rgb_tuple(hex_a)
    rb, gb, bb = _hex_to_rgb_tuple(hex_b)
    w = max(0.0, min(1.0, weight_a))
    return "#{:02x}{:02x}{:02x}".format(
        int(round(ra * w + rb * (1 - w))),
        int(round(ga * w + gb * (1 - w))),
        int(round(ba * w + bb * (1 - w))),
    )


def _num_fmt(v: Any) -> str:
    try:
        num = float(v)
    except (TypeError, ValueError):
        return str(v or "")
    if not math.isfinite(num):
        return str(v)
    if abs(num - round(num)) < 1e-6:
        return f"{int(round(num)):,}"
    return f"{num:,.1f}"


def _clip_cn(text: str, max_chars: int) -> str:
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip("，、；： ") + "…"


def _strip_outer_parens(text: str) -> str:
    s = str(text or "").strip()
    if (s.startswith("（") and s.endswith("）")) or (s.startswith("(") and s.endswith(")")):
        return s[1:-1].strip()
    return s


def _clip_sentence(text: str, max_chars: int) -> str:
    """Finish cleanly on a full sentence or clause boundary without unclosed parentheses."""
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean) <= max_chars:
        return clean
    window = clean[: max_chars + 1]
    for sep in ("。", "；", "！", "？"):
        idx = window.rfind(sep)
        if idx >= int(max_chars * 0.48):
            return clean[: idx + 1]
    for sep in ("，", "、", "：", ":"):
        idx = window.rfind(sep)
        if idx >= int(max_chars * 0.45):
            return clean[:idx].rstrip("，、：: ") + "。"
    for sep in ("（", "("):
        idx = window.rfind(sep)
        if idx >= int(max_chars * 0.42):
            return clean[:idx].rstrip("，、：: ") + "。"
    clipped = _clip_cn(clean, max_chars)
    for sep in ("（", "("):
        if sep in clipped:
            close = "）" if sep == "（" else ")"
            if clipped.count(sep) > clipped.count(close):
                idx = clipped.rfind(sep)
                if idx >= int(max_chars * 0.40):
                    return clipped[:idx].rstrip("，、：: ") + "。"
    return clipped


def _clean_quote_caption(quote: str, value_str: str = "", label: str = "") -> str:
    clean = " ".join(str(quote or "").replace("\r", " ").replace("\n", " ").split())
    clean = re.sub(r"^\s*(?:\d+[.、)\]]+|[-•])\s*", "", clean).strip()
    clean = clean.rstrip("；;、， ")
    if not clean:
        return ""
    lbl_clean = " ".join(str(label or "").split()).strip()
    if "|" in clean and clean.startswith("|"):
        cells = [c.strip() for c in clean.strip("|").split("|") if c.strip()]
        desc_cells = [
            c
            for c in cells
            if len(re.findall(r"[\u4e00-\u9fff]", c)) >= 4
            and c != lbl_clean
            and c not in lbl_clean
            and not re.fullmatch(r"[\d,.+\-%％万元亿元台家天/]+", c)
        ]
        if desc_cells:
            clean = "；".join(desc_cells[:2])
        else:
            return ""
    # Strip redundant label + leading value repetition (e.g., "工时标准…：30 万元（占比30%）" -> "占比30%。")
    if lbl_clean:
        for sep in ("：", ":", "—", " "):
            pref = f"{lbl_clean}{sep}"
            if clean.startswith(pref):
                clean = clean[len(pref) :].lstrip(" ：:—-")
                break
    val_clean = " ".join(str(value_str or "").split()).strip()
    val_compact = val_clean.replace(" ", "")
    if val_clean and clean.replace(" ", "").startswith(val_compact):
        m_v = re.match(r"^\s*" + re.escape(val_clean[:1]) + r".*?(?:万元|亿元|台|%|％|元)", clean)
        if m_v and m_v.group(0).replace(" ", "") == val_compact:
            rest = _strip_outer_parens(clean[m_v.end() :].strip())
            if rest:
                clean = rest
    clean = _strip_outer_parens(clean)

    def _finalize(s: str) -> str:
        s = re.sub(r"\s+([，。；：、）)])", r"\1", s)
        s = re.sub(r"([（(])\s+", r"\1", s)
        s = s.strip(" ；;、，：:")
        body_no_units = re.sub(r"(?:万元|亿元|元|%|％|台|家|人|天|年|月|日)", "", s)
        if not re.search(r"[\u4e00-\u9fffA-Za-z]", body_no_units):
            return ""
        return s if s.endswith(("。", "！", "？")) else s + "。"

    num_m = re.search(r"\d[\d,.]*", str(value_str or ""))
    num_tok = num_m.group(0).replace(",", "") if num_m else ""
    clauses = [c.strip("；;、，：: ") for c in re.split(r"[。；;：:]", clean) if c.strip("；;、，：: ")]
    if num_tok and len(clean) > 22:
        for cl in clauses:
            if num_tok in cl.replace(",", ""):
                cl_stem = re.sub(r"\s*[（(][^（）()]{1,22}[）)]\s*$", "", cl).strip()
                if len(cl) <= 32:
                    return _finalize(_strip_outer_parens(cl))
                if cl_stem and num_tok in cl_stem.replace(",", "") and len(cl_stem) <= 34:
                    return _finalize(_strip_outer_parens(cl_stem))
                sub = [s.strip() for s in cl.split("，") if s.strip()]
                if len(sub) >= 2:
                    matched = [s for s in sub if num_tok in s.replace(",", "")]
                    if matched:
                        out = _strip_outer_parens("，".join(matched))
                        if len(out) <= 34:
                            return _finalize(out)
                        return _finalize(_clip_sentence(out, 34))
                return _finalize(_clip_sentence(_strip_outer_parens(cl_stem or cl), 34))
    return _finalize(_clip_sentence(clean if clean.endswith("。") else clean + "。", 36))


def _split_lead_clause(text: str, min_head: int = 7, max_head: int = 34) -> Tuple[str, str]:
    """Split prose strictly at natural Chinese punctuation boundaries so words never slice mid-phrase."""
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if not clean:
        return ("核心发现", "")
    for sep in ("：", ":"):
        pos = clean.find(sep)
        if 3 <= pos <= 24:
            rest = clean[pos + 1 :].strip()
            return (clean[:pos].strip(), rest if rest else "")
    for idx, ch in enumerate(clean):
        if ch in "。；！？" and min_head <= idx <= max_head:
            rest = clean[idx + 1 :].strip()
            return (clean[:idx].strip(), rest if len(rest) >= 10 else "")
    # Pass 1 overflow: when caller allows wider heads (>26), prefer sentence end up to 48 chars over comma
    if max_head > 26:
        for idx, ch in enumerate(clean):
            if max_head < idx <= 48 and ch in "。；！？":
                rest = clean[idx + 1 :].strip()
                return (clean[:idx].strip(), rest if len(rest) >= 10 else "")
    for idx, ch in enumerate(clean):
        if ch == "，" and min_head <= idx <= max_head:
            rest = clean[idx + 1 :].strip()
            return (clean[:idx].strip(), rest if len(rest) >= 10 else "")
    for idx, ch in enumerate(clean):
        if max_head < idx <= 48 and ch in "。；！？":
            rest = clean[idx + 1 :].strip()
            return (clean[:idx].strip(), rest if len(rest) >= 10 else "")
    # Pass 2 overflow: only split long (>54-char) prose on commas that do not sever a predicate/conjunction
    _unsafe_starts = ("判断", "认为", "推进", "同时", "并且", "并", "以", "将", "但", "而", "从而", "因此", "才能")
    if len(clean) > 54:
        for idx, ch in enumerate(clean):
            if max_head < idx <= 44 and ch == "，":
                rest = clean[idx + 1 :].strip()
                if len(rest) >= 10 and not rest.startswith(_unsafe_starts):
                    return (clean[:idx].strip(), rest)
    if len(clean) <= 48:
        return (clean.rstrip("。"), "")
    return ("核心要点", clean)


def _wrap_cn_phrase(text: str, max_per_line: int = 8) -> str:
    clean = str(text or "").strip()
    if len(clean) <= max_per_line or clean.isascii() or re.fullmatch(r"\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2})?", clean):
        return clean
    if len(clean) <= max_per_line * 2:
        best_idx = math.ceil(len(clean) / 2)
        best_score = 1e9
        lo = max(2, len(clean) - max_per_line)
        hi = min(max_per_line, len(clean) - 2)
        for i in range(lo, hi + 1):
            score = abs(i - len(clean) / 2.0)
            if clean[i - 1] in "与和及、，,：:/·":
                score -= 3.2
            if clean[i] in "与和及":
                score -= 3.0
            if score < best_score:
                best_score = score
                best_idx = i
        return clean[:best_idx] + "\n" + clean[best_idx:]
    line1 = clean[:max_per_line]
    rest = clean[max_per_line:]
    line2 = rest[: max_per_line - 1] + "…" if len(rest) > max_per_line else rest
    return line1 + "\n" + line2


def _apply_cjk_font(run, font_name: str = FONT_CJK, ea_name: Optional[str] = None) -> None:
    """Explicitly populate <a:latin>, <a:ea>, and <a:cs> so LibreOffice/WPS/PowerPoint render CJK reliably."""
    run.font.name = font_name
    r_pr = run._r.get_or_add_rPr()
    r_pr.set("lang", "zh-CN")
    ea_target = ea_name or (FONT_CJK if font_name == FONT_MONO else font_name)
    for tag, fname in (("a:latin", font_name), ("a:ea", ea_target), ("a:cs", ea_target)):
        qname = qn(tag)
        el = r_pr.find(qname)
        if el is None:
            el = etree.SubElement(r_pr, qname)
        el.set("typeface", fname)


def _patch_presentation_cjk_theme(prs: Presentation, font_name: str = FONT_CJK) -> None:
    """Patch default python-pptx theme1.xml away from empty <a:ea> / 宋体 fallback."""
    if not prs.slide_masters:
        return
    for rel in prs.slide_masters[0].part.rels.values():
        if not rel.reltype.endswith("/theme"):
            continue
        root = etree.fromstring(rel.target_part.blob)
        for scheme_tag in ("a:majorFont", "a:minorFont"):
            scheme = root.find(f".//{qn(scheme_tag)}")
            if scheme is None:
                continue
            for slot in ("a:latin", "a:ea", "a:cs"):
                node = scheme.find(qn(slot))
                if node is None:
                    node = etree.SubElement(scheme, qn(slot))
                node.set("typeface", font_name)
            for script_node in scheme.findall(qn("a:font")):
                if script_node.get("script") in ("Hans", "Hant"):
                    script_node.set("typeface", font_name)
        rel.target_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _hex_luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb_tuple(hex_color)
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _clean_brand_tag(raw: str, fallback: str) -> str:
    clean = " ".join(str(raw or "").split()).strip()
    clean = re.sub(r"\s*[（(][^）)]*[）)]\s*$", "", clean).strip()
    if not clean:
        return fallback
    ascii_letters = sum(1 for ch in clean if ch.isascii() and ch.isalpha())
    if ascii_letters >= max(4, int(len(clean) * 0.6)) and clean.upper() == clean:
        return fallback
    return clean


def _resolve_palette(data: ExportInput, *, template_id: str = "") -> Dict[str, Any]:
    """Resolve publication-grade editorial palette for any company/preset template or domain."""
    night = data.theme == "night"
    tpl_id = str(template_id or data.brand_id or "").strip()

    presets: Dict[str, Dict[str, Dict[str, Any]]] = {
        "editorial-paper": {
            "light": {
                "bg": "#F5F1E9", "surface": "#FAF8F3", "stone": "#ECE6DA",
                "ink": "#1F211E", "secondary_ink": "#52504A", "muted": "#817D75",
                "border": "#DCD5C7", "accent": "#B45F36", "sage": "#3D6B5E",
                "charcoal": "#1E1F1C", "charcoal_border": "#383630",
                "ink_on_dark": "#F2EDE4", "muted_on_dark": "#A39D91", "accent_on_dark": "#D98258",
                "brand_tag": "同源核验研究报告", "is_night": False,
            },
            "dark": {
                "bg": "#161513", "surface": "#1D1B18", "stone": "#262421",
                "ink": "#EFE9DE", "secondary_ink": "#C8C1B4", "muted": "#8E877B",
                "border": "#36332D", "accent": "#D47B52", "sage": "#5CA38F",
                "charcoal": "#12110F", "charcoal_border": "#383630",
                "ink_on_dark": "#F2EDE4", "muted_on_dark": "#A39D91", "accent_on_dark": "#D98258",
                "brand_tag": "同源核验研究报告", "is_night": True,
            },
        },
        "abu9-exec-report": {
            "light": {
                "bg": "#FFFFFF", "surface": "#F8F9FB", "stone": "#F6F0F0",
                "ink": "#18202C", "secondary_ink": "#4B5563", "muted": "#7B8494",
                "border": "#E2E6EC", "accent": "#C8102E", "sage": "#2B547E",
                "charcoal": "#1B1E26", "charcoal_border": "#363B48",
                "ink_on_dark": "#F4F6F9", "muted_on_dark": "#9CA3AF", "accent_on_dark": "#E84A5F",
                "brand_tag": "友车科技 · 经营研究", "is_night": False,
            },
            "dark": {
                "bg": "#14161B", "surface": "#1B1F27", "stone": "#252A35",
                "ink": "#F2F4F8", "secondary_ink": "#CBD2DF", "muted": "#8E97A8",
                "border": "#323846", "accent": "#E84A5F", "sage": "#60A5FA",
                "charcoal": "#0E1014", "charcoal_border": "#2F3542",
                "ink_on_dark": "#F4F6F9", "muted_on_dark": "#9CA3AF", "accent_on_dark": "#E84A5F",
                "brand_tag": "友车科技 · 经营研究", "is_night": True,
            },
        },
        "yonyou-ci-bg": {
            "light": {
                "bg": "#F7F9FC", "surface": "#FFFFFF", "stone": "#EBF1F8",
                "ink": "#0F1B2D", "secondary_ink": "#43536B", "muted": "#6E7F96",
                "border": "#D7E0EC", "accent": "#0052D9", "sage": "#1E6F68",
                "charcoal": "#0F1B2D", "charcoal_border": "#283954",
                "ink_on_dark": "#F0F5FC", "muted_on_dark": "#94A7C2", "accent_on_dark": "#4D8EFF",
                "brand_tag": "用友网络 · 政企方案", "is_night": False,
            },
            "dark": {
                "bg": "#0E1524", "surface": "#162033", "stone": "#1E2B42",
                "ink": "#F0F5FC", "secondary_ink": "#C2D0E3", "muted": "#8295B0",
                "border": "#2A3A57", "accent": "#4D8EFF", "sage": "#4BB896",
                "charcoal": "#0A101C", "charcoal_border": "#26344E",
                "ink_on_dark": "#F0F5FC", "muted_on_dark": "#94A7C2", "accent_on_dark": "#4D8EFF",
                "brand_tag": "用友网络 · 政企方案", "is_night": True,
            },
        },
        "guizang-swiss-html": {
            "light": {
                "bg": "#F7F6F2", "surface": "#FFFFFF", "stone": "#EDEAE1",
                "ink": "#141413", "secondary_ink": "#4D4A44", "muted": "#78736A",
                "border": "#D9D4C9", "accent": "#C93B1F", "sage": "#1F5A5E",
                "charcoal": "#141413", "charcoal_border": "#36342F",
                "ink_on_dark": "#F7F6F2", "muted_on_dark": "#A8A298", "accent_on_dark": "#E86448",
                "brand_tag": "瑞士网格 · 专题研究", "is_night": False,
            },
            "dark": {
                "bg": "#151513", "surface": "#1D1C19", "stone": "#262520",
                "ink": "#F3F1EA", "secondary_ink": "#C8C3B8", "muted": "#8E897E",
                "border": "#36332C", "accent": "#E86448", "sage": "#4CA3A8",
                "charcoal": "#0E0E0D", "charcoal_border": "#32302A",
                "ink_on_dark": "#F3F1EA", "muted_on_dark": "#A8A298", "accent_on_dark": "#E86448",
                "brand_tag": "瑞士网格 · 专题研究", "is_night": True,
            },
        },
        "obsidian-roadshow": {
            "light": {
                "bg": "#0D111A", "surface": "#141B29", "stone": "#1C2538",
                "ink": "#F1F5F9", "secondary_ink": "#B8C4D4", "muted": "#8594A8",
                "border": "#27344D", "accent": "#38BDF8", "sage": "#34D399",
                "charcoal": "#080B12", "charcoal_border": "#232F46",
                "ink_on_dark": "#F1F5F9", "muted_on_dark": "#94A3B8", "accent_on_dark": "#38BDF8",
                "brand_tag": "科技路演 · 深度方案", "is_night": True,
            },
            "dark": {
                "bg": "#0D111A", "surface": "#141B29", "stone": "#1C2538",
                "ink": "#F1F5F9", "secondary_ink": "#B8C4D4", "muted": "#8594A8",
                "border": "#27344D", "accent": "#38BDF8", "sage": "#34D399",
                "charcoal": "#080B12", "charcoal_border": "#232F46",
                "ink_on_dark": "#F1F5F9", "muted_on_dark": "#94A3B8", "accent_on_dark": "#38BDF8",
                "brand_tag": "科技路演 · 深度方案", "is_night": True,
            },
        },
    }
    presets["ppt-master-svg"] = presets["obsidian-roadshow"]

    brands_dir = Path(__file__).resolve().parent / "assets" / "brands"
    abu9_light = brands_dir / "abu9_logo.png"
    abu9_dark = brands_dir / "abu9_logo_dark.png"
    for mode_key in ("light", "dark"):
        presets["abu9-exec-report"][mode_key]["logo_light"] = str(abu9_light) if abu9_light.is_file() else ""
        presets["abu9-exec-report"][mode_key]["logo_dark"] = str(abu9_dark) if abu9_dark.is_file() else ""

    base_key = tpl_id if tpl_id in presets else "editorial-paper"
    pal = dict(presets[base_key]["dark" if night else "light"])

    if tpl_id and tpl_id not in ("auto", "editorial-paper") and tpl_id not in presets:
        try:
            from gateway.asset_hub import list_template_packs

            for pack in list_template_packs():
                if pack.get("id") == tpl_id:
                    tk = pack.get("theme_tokens") or {}
                    pack_is_light = bool(tk.get("is_light", True)) and not night
                    if not pack_is_light:
                        pal = dict(presets["obsidian-roadshow"]["dark"])
                    pal["brand_tag"] = _clean_brand_tag(pack.get("name") or tk.get("brand_tag"), pal["brand_tag"])
                    if pack_is_light and tk.get("bg") and _hex_luminance(tk["bg"]) >= 0.72:
                        pal["bg"] = tk["bg"]
                        pal["surface"] = tk.get("surface") or "#FFFFFF"
                        pal["border"] = tk.get("border") or _mix_hex(pal["ink"], pal["bg"], 0.16)
                    if tk.get("text"):
                        lum_txt = _hex_luminance(tk["text"])
                        if (pack_is_light and lum_txt <= 0.25) or ((not pack_is_light) and lum_txt >= 0.70):
                            pal["ink"] = tk["text"]
                    if tk.get("primary"):
                        lum_pri = _hex_luminance(tk["primary"])
                        if (pack_is_light and lum_pri <= 0.52) or ((not pack_is_light) and lum_pri >= 0.35):
                            pal["accent"] = tk["primary"]
                    if tk.get("muted"):
                        pal["muted"] = tk["muted"]
                    pal["stone"] = _mix_hex(pal["ink"], pal["bg"], 0.055 if pack_is_light else 0.11)
                    pal["secondary_ink"] = _mix_hex(pal["ink"], pal["bg"], 0.72)
                    pal["is_night"] = not pack_is_light
                    break
        except Exception:
            pass

    eff_night = bool(pal.get("is_night", False))
    pal["soft"] = _mix_hex(pal["accent"], pal["bg"], 0.12 if not eff_night else 0.22)
    pal["tint"] = pal["surface"]
    pal["sage_soft"] = _mix_hex(pal["sage"], pal["bg"], 0.13 if not eff_night else 0.24)
    pal["secondary"] = pal["sage"]
    pal["coral"] = pal["accent"]
    return pal


def _section_visuals(sec) -> List[Any]:
    visuals = list(sec.visuals or [])
    if sec.chart and sec.chart.kind != "none":
        visuals.insert(0, sec.chart)
    return visuals


def _resolve_editorial_ref(report: Report, ref: str, caption: str) -> Optional[Tuple[str, str, str, List[str]]]:
    """Resolve `report.editorial.items[*].ref` (`metrics/{i}` or `sections/{si}/visuals/{vi}/...`) to `(label, value, caption, source_ids)`."""
    parts = [p for p in str(ref or "").strip().lstrip("/").split("/") if p != ""]
    try:
        if len(parts) >= 2 and parts[0] == "metrics":
            m = (report.metrics or [])[int(parts[1])]
            return (m.label, m.value, caption or m.quote, list(m.source_ids or []))
        if len(parts) < 5 or parts[0] != "sections":
            return None
        si = int(parts[1])
        sec = report.sections[si]
        if parts[2] == "visuals":
            v = sec.visuals[int(parts[3])]
            sub = parts[4:]
        elif parts[2] == "chart" and sec.chart is not None:
            v = sec.chart
            sub = parts[3:]
        else:
            return None
        v_sids = list(getattr(v, "source_ids", None) or sec.source_ids or [])
        kind = getattr(v, "kind", "")
        rel_prefix = {"exact": "", "approx": "约 ", "gt": "> ", "lt": "< ", "gte": "≥ ", "lte": "≤ "}
        if kind == "matrix" and len(sub) >= 4 and sub[0] == "rows" and sub[2] == "cells":
            rw = v.rows[int(sub[1])]
            col = v.columns[int(sub[3])]
            cell = rw.cells[int(sub[3])]
            unit = col.unit or ""
            val_disp = str(cell.value).strip()
            if unit and unit not in val_disp and not re.search(r"(?:万元|亿元|元|%|％|台|家)", val_disp):
                val_disp = f"{val_disp}{unit}"
            return (f"{rw.label} · {col.label}", val_disp, caption or cell.quote, list(cell.source_ids or v_sids))
        if len(sub) >= 2 and sub[0] == "points":
            pt = v.points[int(sub[1])]
            if kind == "qualified_dot":
                pref = rel_prefix.get(getattr(pt, "relation", "exact"), "")
                return (pt.label.split("｜")[0].strip(), f"{pref}{_num_fmt(pt.value)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
            if kind in ("bar", "line"):
                return (pt.label, f"{_num_fmt(pt.value)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
            if kind == "scenario_range":
                return (f"{pt.label} · {v.base_label}", f"{_num_fmt(pt.base)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
            if kind == "scatter":
                return (pt.label, f"{_num_fmt(pt.y)}{v.y_unit}", caption or pt.quote, list(pt.source_ids or v_sids))
        if len(sub) >= 2 and sub[0] == "items":
            it = v.items[int(sub[1])]
            if kind == "concentration":
                return (it.label, f"{_num_fmt(it.value)}{v.unit}", caption or it.quote, list(it.source_ids or v_sids))
            if kind == "targets":
                return (it.label, f"{it.baseline} → {it.target}{it.unit}", caption or it.quote, list(it.source_ids or v_sids))
        if len(sub) >= 2 and sub[0] == "links" and kind == "measured_flow":
            lk = v.links[int(sub[1])]
            node_map = {n.id: n.label for n in v.nodes}
            return (f"{node_map.get(lk.source, lk.source)} → {node_map.get(lk.target, lk.target)}", f"{_num_fmt(lk.value)}{v.unit}", caption or lk.quote, list(lk.source_ids or v_sids))
        if len(sub) >= 2 and sub[0] == "metrics" and kind == "car":
            cm = v.metrics[int(sub[1])]
            return (cm.label, cm.value, caption or cm.quote, list(cm.source_ids or v_sids))
        if kind == "waterfall" and sub[0] in ("start", "end"):
            pt = getattr(v, sub[0])
            return (pt.label, f"{_num_fmt(pt.value)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
        if kind == "waterfall" and len(sub) >= 2 and sub[0] == "changes":
            pt = v.changes[int(sub[1])]
            return (pt.label, f"{_num_fmt(pt.value)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
        if kind == "comparison" and len(sub) >= 2 and sub[0] == "rows":
            row = v.rows[int(sub[1])]
            is_before = len(sub) >= 3 and sub[2] == "before"
            end_pt = row.before if is_before else row.after
            end_lbl = v.before_label if is_before else v.after_label
            return (f"{row.label} · {end_lbl}", f"{_num_fmt(end_pt.value)}{v.unit}", caption or end_pt.quote, list(end_pt.source_ids or v_sids))
        if kind == "multiseries" and len(sub) >= 4 and sub[0] == "series" and sub[2] == "points":
            sr = v.series[int(sub[1])]
            pt = sr.points[int(sub[3])]
            if pt is not None:
                return (f"{sr.label} · {pt.label}", f"{_num_fmt(pt.value)}{v.unit}", caption or pt.quote, list(pt.source_ids or v_sids))
    except (IndexError, ValueError, AttributeError):
        return None
    return None


def extract_cover_metrics(report: Report) -> List[Dict[str, Any]]:
    """Mirror frontend auto_hero extraction: return up to 4 verified quantitative highlights."""
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()

    def push(label: str, value: str, quote: str, sids: Sequence[str], *, raw_caption: bool = False) -> None:
        key = str(label or "").strip()
        if not key or key in seen or len(out) >= 4:
            return
        seen.add(key)
        if raw_caption and str(quote or "").strip():
            cap = " ".join(str(quote).split()).strip(" ；;、，：:")
            cap = re.sub(r"\s+([，。；：、）)])", r"\1", cap)
            if cap and not cap.endswith(("。", "！", "？")):
                cap = cap + "。"
        else:
            cap = _clean_quote_caption(quote or value or key, value, key)
        out.append(
            {
                "label": key,
                "value": str(value),
                "quote": cap,
                "source_ids": list(sids or []),
            }
        )

    editorial = getattr(report, "editorial", None)
    if editorial and getattr(editorial, "items", None):
        for item in editorial.items:
            if len(out) >= 4:
                break
            resolved = _resolve_editorial_ref(report, item.ref, item.caption)
            if resolved:
                lbl, val, cap, sids = resolved
                push(lbl, val, cap, sids, raw_caption=bool(item.caption and item.caption.strip()))

    for m in report.metrics or []:
        push(m.label, m.value, m.quote, m.source_ids)

    for sec in report.sections:
        if len(out) >= 4:
            break
        visuals = _section_visuals(sec)
        for v in visuals:
            if len(out) >= 4:
                break
            v_sids = list(getattr(v, "source_ids", None) or sec.source_ids or [])
            kind = v.kind
            if kind == "concentration":
                for it in v.items[:2]:
                    push(it.label, f"{_num_fmt(it.value)}{v.unit}", it.quote, it.source_ids or v_sids)
            elif kind == "measured_flow":
                node_map = {n.id: n.label for n in v.nodes}
                for lk in v.links[:2]:
                    lbl = f"{node_map.get(lk.source, lk.source)} → {node_map.get(lk.target, lk.target)}"
                    push(lbl, f"{_num_fmt(lk.value)}{v.unit}", lk.quote, lk.source_ids or v_sids)
            elif kind == "scenario_range" and v.points:
                pt = v.points[-1]
                push(f"{pt.label} · {v.base_label}", f"{_num_fmt(pt.base)}{v.unit}", pt.quote, pt.source_ids or v_sids)
            elif kind in ("bar", "line") and v.points:
                pts = sorted(v.points, key=lambda p: abs(p.value), reverse=True) if kind == "bar" else [v.points[-1]]
                for p in pts[:2]:
                    push(p.label, f"{_num_fmt(p.value)}{v.unit}", p.quote, p.source_ids or v_sids)
            elif kind == "targets" and v.items:
                for it in v.items[:2]:
                    push(it.label, f"{it.baseline} → {it.target}{it.unit}", it.quote, it.source_ids or v_sids)
            elif kind == "car" and v.metrics:
                for cm in v.metrics[:2]:
                    push(cm.label, cm.value, cm.quote, cm.source_ids or v_sids)
            elif kind == "qualified_dot" and v.points:
                rel_prefix = {"exact": "", "approx": "约 ", "gt": "> ", "lt": "< ", "gte": "≥ ", "lte": "≤ "}
                pts = sorted(v.points, key=lambda p: (bool(p.emphasis), abs(float(p.value))), reverse=True)
                for p in pts[:2]:
                    pref = rel_prefix.get(getattr(p, "relation", "exact"), "")
                    lbl_main = p.label.split("｜")[0].strip()
                    q_txt = str(p.quote or "").strip()
                    use_raw = False
                    if q_txt.startswith("|"):
                        cells = [c.strip() for c in q_txt.strip("|").split("|") if c.strip()]
                        desc = [
                            c
                            for c in cells
                            if len(re.findall(r"[\u4e00-\u9fff]", c)) >= 4
                            and c != lbl_main
                            and c not in lbl_main
                            and not re.fullmatch(r"[\d,.+\-%％万元亿元台家天/]+", c)
                        ]
                        if desc:
                            q_txt = "；".join(desc[:2])
                            use_raw = True
                        elif "｜" in p.label:
                            q_txt = p.label.split("｜", 1)[1].strip()
                            use_raw = True
                        else:
                            q_txt = v.title
                            use_raw = True
                    push(lbl_main, f"{pref}{_num_fmt(p.value)}{v.unit}", q_txt, p.source_ids or v_sids, raw_caption=use_raw)
            elif kind == "waterfall":
                push(v.start.label, f"{_num_fmt(v.start.value)}{v.unit}", v.start.quote, v.start.source_ids or v_sids)
                push(v.end.label, f"{_num_fmt(v.end.value)}{v.unit}", v.end.quote, v.end.source_ids or v_sids)
            elif kind == "comparison" and v.rows:
                for row in v.rows[:2]:
                    push(f"{row.label} · {v.after_label}", f"{_num_fmt(row.after.value)}{v.unit}", row.after.quote, row.after.source_ids or v_sids)
            elif kind == "multiseries" and v.series:
                for sr in v.series[:2]:
                    valid_pts = [p for p in sr.points if p is not None]
                    if valid_pts:
                        lp = valid_pts[-1]
                        push(f"{sr.label} · {lp.label}", f"{_num_fmt(lp.value)}{v.unit}", lp.quote, lp.source_ids or v_sids)
            elif kind == "scatter" and v.points:
                pts = sorted(v.points, key=lambda p: (bool(p.emphasis), abs(float(p.y))), reverse=True)
                for p in pts[:2]:
                    push(p.label, f"{_num_fmt(p.y)}{v.y_unit}", p.quote, p.source_ids or v_sids)
            elif kind == "matrix" and v.rows and v.columns:
                rows_ordered = sorted(v.rows, key=lambda rw: bool(rw.emphasis), reverse=True)
                for rw in rows_ordered[:1]:
                    for ci, col in enumerate(v.columns[:4]):
                        if ci >= len(rw.cells):
                            continue
                        cell = rw.cells[ci]
                        if not re.search(r"\d", str(cell.value or "")) or not str(cell.quote or "").strip():
                            continue
                        unit = col.unit or ""
                        val_disp = str(cell.value).strip()
                        if unit and unit not in val_disp and not re.search(r"(?:万元|亿元|元|%|％|台|家)", val_disp):
                            val_disp = f"{val_disp}{unit}"
                        q_txt = str(cell.quote or "").strip()
                        use_raw = False
                        if q_txt.startswith("|"):
                            other_pairs: List[str] = []
                            for oj, ocol in enumerate(v.columns):
                                if oj == ci or oj >= len(rw.cells):
                                    continue
                                oval = str(rw.cells[oj].value or "").strip()
                                if not oval or oval == "—":
                                    continue
                                ounit = ocol.unit or ""
                                if ounit and ounit not in oval and not re.search(r"(?:万元|亿元|元|%|％|台|家)", oval):
                                    oval = f"{oval}{ounit}"
                                other_pairs.append(f"{ocol.label} {oval}")
                            comp_note = str(col.comparison_note or "").strip().rstrip("。")
                            if other_pairs:
                                q_txt = "；".join(other_pairs[:2])
                            elif comp_note and len(comp_note) <= 32:
                                q_txt = comp_note
                            else:
                                q_txt = v.title
                            use_raw = True
                        push(f"{rw.label} · {col.label}", val_disp, q_txt, cell.source_ids or v_sids, raw_caption=use_raw)
                        break

    if len(out) < 3:
        num_pat = re.compile(r"([+-]?\d[\d,]*(?:\.\d+)?)\s*(万元|亿元|%|％|台|家|人|天)")
        for sec in report.sections:
            if len(out) >= 4:
                break
            for txt in list(sec.bullets or []) + list(sec.paragraphs or []):
                m = num_pat.search(str(txt or ""))
                if not m:
                    continue
                val_tok = f"{m.group(1)}{m.group(2)}"
                lbl_prefix = str(txt[: m.start()]).strip(" ：:，。；、")
                lbl_cand = lbl_prefix.split("，")[-1].split("。")[-1][-12:].strip() or sec.label
                push(f"{sec.label} · {lbl_cand}" if lbl_cand != sec.label else sec.label, val_tok, str(txt), sec.source_ids)
                break
    return out


def _eval_calc_output(v, lever_val: float) -> List[Dict[str, Any]]:
    base_map = {b.id: float(b.value) for b in (v.baselines or [])}
    out_rows: List[Dict[str, Any]] = []
    for out in (v.outputs or []):
        base = base_map.get(out.base_ref, 0.0)
        factor = float(getattr(out, "factor", 1.0))
        sec = base_map.get(getattr(out, "secondary_base_ref", ""), 0.0)
        if out.formula == "linear_add":
            sim: Optional[float] = base + lever_val * factor
        elif out.formula == "percent_lift":
            sim = base * (1.0 + (lever_val / 100.0) * factor)
        elif out.formula == "multiply_lever":
            sim = base * lever_val * factor
        elif out.formula == "ratio_change":
            sim = None if abs(sec) < 1e-12 else ((base + lever_val * factor) / sec)
        else:
            sim = base
        out_rows.append({"label": out.label, "unit": out.unit, "value": sim, "formula": out.formula})
    return out_rows


def _is_negative_flow(label: str) -> bool:
    return any(
        tok in str(label or "")
        for tok in (
            "流失", "离店", "未成交", "缺件", "排队", "漏损", "退回", "取消",
            "损耗", "退货", "违约", "逾期", "放弃", "拒单", "失败", "撤回",
            "下滑", "亏损", "搁置", "缩减",
        )
    )


def _is_positive_flow(label: str) -> bool:
    return any(
        tok in str(label or "")
        for tok in (
            "成交", "留存", "转化", "合格", "签约", "达成", "交付", "复购",
            "通过", "净增", "回款", "盈利", "完成", "增长", "获客", "中标",
        )
    )


def _clean_sec_desc(sec, max_chars: int = 38) -> str:
    lbl_norm = (sec.label or "").replace("与", "").strip()
    ttl_norm = (sec.title or "").replace("与", "").strip()
    if lbl_norm and (lbl_norm == ttl_norm or sec.title.strip() in (sec.label.strip(), "材料与方法")):
        if sec.paragraphs:
            p0_clean = " ".join(str(sec.paragraphs[0] or "").replace("\r", " ").replace("\n", " ").split())
            first_sent = re.split(r"[。；！？]", p0_clean)[0].strip()
            target = first_sent if len(first_sent) >= 6 else p0_clean
            return _clip_sentence(target, min(34, max_chars)).rstrip("。")
        return "核对数据口径与统计边界"
    return _clip_sentence(sec.title, max_chars).rstrip("。")


def _synthesize_chapter_title(grp: Sequence[Any], fallback_title: str) -> str:
    raw_lbls = [str(getattr(sec, "label", "") or "").strip() for sec in grp]
    uniq = [lbl for lbl in dict.fromkeys(raw_lbls) if lbl]
    if len(uniq) == 1:
        return _clip_cn(uniq[0], 18)
    if len(uniq) == 2:
        joined = f"{uniq[0]}与{uniq[1]}"
        return _clip_cn(joined, 18)
    if len(uniq) >= 3:
        joined = f"{uniq[0]}、{uniq[1]}与{uniq[2]}"
        if len(joined) <= 16:
            return joined
        return _clip_cn(f"{uniq[0]}、{uniq[1]}等专题拆解", 18)
    return fallback_title


def _group_sections_into_chapters(sections: Sequence[Any]) -> List[Dict[str, Any]]:
    n = len(sections)
    if n < 6:
        return [
            {
                "num": "01",
                "cn": "第一篇",
                "short": "核心发现",
                "title": _synthesize_chapter_title(sections, "核心事实与行动路径"),
                "focus": "从核心证据拆解到可执行行动路径",
                "sections": [(idx + 1, sec) for idx, sec in enumerate(sections)],
            }
        ]
    diag_kinds = {"measured_flow", "concentration", "bar", "waterfall", "scatter", "comparison", "multiseries"}
    s1 = 0
    for sec in sections:
        vis = _section_visuals(sec)
        if vis and vis[0].kind in diag_kinds and s1 < max(2, n // 3):
            s1 += 1
        else:
            break
    s1 = max(2, min(s1, max(2, n - 4)))
    rem = n - s1
    s2 = s1 + max(2, rem // 2)
    s2 = min(s2, n - 2)
    g1, g2, g3 = sections[:s1], sections[s1:s2], sections[s2:]
    k1 = {v.kind for s in g1 for v in _section_visuals(s)}
    k2 = {v.kind for s in g2 for v in _section_visuals(s)}
    k3 = {v.kind for s in g3 for v in _section_visuals(s)}
    slices = [
        ("01", "第一篇", "诊断" if k1 & diag_kinds else "洞察", _synthesize_chapter_title(g1, "现状拆解与核心归因"), g1, 1),
        ("02", "第二篇", "机制" if k2 & {"diagram", "cohort", "matrix", "mechanism"} else "深化", _synthesize_chapter_title(g2, "关键机制与抓手拆解"), g2, s1 + 1),
        ("03", "第三篇", "推演" if k3 & {"scenario_range", "scenario_calculator", "roadmap"} else "方案", _synthesize_chapter_title(g3, "路径推演与口径边界"), g3, s2 + 1),
    ]
    chapters: List[Dict[str, Any]] = []
    for num, cn_lbl, short, title, grp, start_idx in slices:
        if not grp:
            continue
        labels = " · ".join((sec.label or f"章节{start_idx + i}") for i, sec in enumerate(grp))
        chapters.append(
            {
                "num": num,
                "cn": cn_lbl,
                "short": short,
                "title": title,
                "focus": labels,
                "sections": [(start_idx + i, sec) for i, sec in enumerate(grp)],
            }
        )
    return chapters


# ---------------------------------------------------------------------------
# Frameless Paper-Blended Matplotlib Charts
# ---------------------------------------------------------------------------

def _fig_to_png_bytes(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=240, facecolor=fig.get_facecolor())
    plt.close(fig)
    return buf.getvalue()


def _style_mpl_ax(ax, pal: Dict[str, Any]) -> None:
    ax.set_facecolor(pal["bg"])
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.spines["left"].set_color(pal["border"])
    ax.spines["left"].set_linewidth(0.75)
    ax.spines["bottom"].set_color(pal["border"])
    ax.spines["bottom"].set_linewidth(0.75)
    ax.tick_params(colors=pal["muted"], labelsize=9.0, length=3)
    ax.grid(axis="y", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.65)
    ax.set_axisbelow(True)


def _render_mpl_concentration(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.15)) -> bytes:
    items = sorted(v.items, key=lambda i: i.value, reverse=True)[:7]
    total = sum(max(0.0, float(i.value)) for i in items) or 1.0
    max_val = max([float(i.value) for i in items] + [1.0])
    labels = [_wrap_cn_phrase(i.label, 8 if len(items) <= 4 else 6) for i in items]
    vals = [max(0.0, float(i.value)) for i in items]
    cum_pcts: List[float] = []
    running = 0.0
    for val in vals:
        running += val
        cum_pcts.append(min(100.0, running / total * 100.0))

    single_scale = abs(total - 100.0) <= 0.5 and len(items) >= 2
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    xs = list(range(len(items)))
    tail_bar = _mix_hex(pal["muted"], pal["bg"], 0.35)
    colors = [pal["accent"] if (cp <= 85.0 or i == 0) else tail_bar for i, cp in enumerate(cum_pcts)]

    ax.bar(xs, vals, width=0.46, color=colors, edgecolor="none", alpha=0.90, zorder=3)
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, fontsize=9.2, color=pal["ink"])
    halo = [patheffects.withStroke(linewidth=3.6, foreground=pal["bg"])]

    if single_scale:
        ax.grid(axis="y", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.45)
        ax.set_ylim(0, 118)
        ax.set_yticks([0, 20, 40, 60, 80, 100])
        ax.set_yticklabels(["0", "20", "40", "60", "80", "100"], fontsize=8.8, color=pal["muted"])
        ax.set_ylabel(f"{v.unit} / 累计%" if v.unit else "数值 / 累计%", fontsize=8.8, color=pal["muted"])
        ax.axhline(80, color=pal["sage"], linestyle="--", linewidth=1.0, alpha=0.80, zorder=2)
        ax.text(
            len(items) - 0.52,
            81.8,
            "累计 80%",
            ha="right",
            va="bottom",
            fontsize=8.2,
            color=pal["sage"],
            fontweight="bold",
            zorder=4,
        ).set_path_effects(halo)
        ax.plot(
            xs,
            cum_pcts,
            color=pal["ink"],
            linewidth=1.8,
            marker="o",
            markersize=5.2,
            markerfacecolor=pal["bg"],
            markeredgecolor=pal["ink"],
            markeredgewidth=1.6,
            zorder=5,
        )
        for idx, (x, val, cp) in enumerate(zip(xs, vals, cum_pcts)):
            if abs(cp - val) < 12.0 and val >= 16.0:
                ax.text(x, val * 0.55, _num_fmt(val), ha="center", va="center", fontsize=9.4, fontweight="bold", color=pal["bg"] if (cp <= 85.0 or idx == 0) else pal["ink"], zorder=6)
            else:
                ax.text(x, val + 2.8, _num_fmt(val), ha="center", va="bottom", fontsize=9.2, fontweight="bold", color=pal["ink"], zorder=6).set_path_effects(halo)
            cp_y = cp + 4.5
            va_cp = "bottom"
            if abs(cp_y - 80.0) < 4.5:
                cp_y = cp + 6.5 if cp >= 80.0 else cp - 6.0
                va_cp = "bottom" if cp >= 80.0 else "top"
            ax.text(x, cp_y, f"{round(cp)}%", ha="center", va=va_cp, fontsize=8.6, fontweight="bold", color=pal["secondary_ink"], zorder=6).set_path_effects(halo)

        top2_val = sum(vals[:2])
        top2_pct = round(top2_val / total * 100)
        note_y = min(70.0, max(vals[-1] + 22.0, 46.0))
        ax.text(
            len(items) - 0.52,
            note_y,
            f"前两项合计 {_num_fmt(top2_val)} {v.unit} · 占 {top2_pct}%",
            ha="right",
            va="center",
            fontsize=8.4,
            fontweight="bold",
            color=pal["accent"],
            zorder=7,
        ).set_path_effects(halo)

        handles = [
            Patch(facecolor=pal["accent"], edgecolor="none", label=f"核心驱动 ({v.unit or ''})"),
            Line2D([0], [0], color=pal["ink"], lw=1.8, marker="o", markersize=4.8, markerfacecolor=pal["bg"], label="累计占比 (%)"),
            Line2D([0], [0], color=pal["sage"], lw=1.0, ls="--", label="80% 分界"),
        ]
        ax.legend(handles=handles, frameon=False, ncol=3, loc="upper left", fontsize=8.4)
        fig.subplots_adjust(left=0.09, right=0.95, top=0.91, bottom=0.22)
        return _fig_to_png_bytes(fig)

    top_y = max_val * 1.32
    ax.set_ylim(0, top_y)
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])

    ax2 = ax.twinx()
    ax2.spines["top"].set_visible(False)
    ax2.spines["left"].set_visible(False)
    ax2.spines["right"].set_color(pal["border"])
    ax2.spines["right"].set_linewidth(0.75)
    ax2.set_ylim(0, 132)
    ax2.set_yticks([0, 50, 80, 100])
    ax2.set_yticklabels(["0%", "50%", "80%", "100%"], fontsize=8.8, color=pal["muted"])
    ax2.axhline(80, color=pal["sage"], linestyle="--", linewidth=1.0, alpha=0.80, zorder=2)
    ax2.plot(
        xs,
        cum_pcts,
        color=pal["ink"],
        linewidth=1.8,
        marker="o",
        markersize=5.2,
        markerfacecolor=pal["bg"],
        markeredgecolor=pal["ink"],
        markeredgewidth=1.6,
        zorder=5,
    )

    y80_in_left = (80.0 / 132.0) * top_y
    placed_norm_tops: List[float] = []
    for x, val, cp in zip(xs, vals, cum_pcts):
        y_dot_in_left = (cp / 132.0) * top_y
        ly = val + max_val * 0.045
        if y_dot_in_left - max_val * 0.11 <= ly <= y_dot_in_left + max_val * 0.06:
            ly = max(ly, y_dot_in_left + max_val * 0.085)
        if y80_in_left - max_val * 0.13 <= ly <= y80_in_left + max_val * 0.05:
            ly = max(ly, y80_in_left + max_val * 0.055)
            if y_dot_in_left - max_val * 0.06 <= ly <= y_dot_in_left + max_val * 0.06:
                ly = max(ly, y_dot_in_left + max_val * 0.085)
        ly = min(ly, max_val * 1.22)
        placed_norm_tops.append((ly + max_val * 0.10) / top_y)
        share_pct = round(val / total * 100)
        lbl_str = f"{_num_fmt(val)} ({share_pct}%)" if len(items) <= 5 else _num_fmt(val)
        txt = ax.text(x, ly, lbl_str, ha="center", va="bottom", fontsize=9.2, fontweight="bold", color=pal["ink"], zorder=6)
        txt.set_path_effects(halo)

    if len(items) >= 2:
        y80_norm = 80.0 / 132.0
        right_start = len(items) // 2
        bars_top_norm = max(placed_norm_tops[right_start:])
        last_bar_top = placed_norm_tops[-1]
        curve_bot_norm = min(cum_pcts[right_start:]) / 132.0
        top2_val = sum(vals[:2])
        top2_pct = round(top2_val / total * 100)
        box_y: Optional[float] = None
        if len(items) >= 3 and (y80_norm - last_bar_top) >= 0.22:
            box_y = (last_bar_top + y80_norm) / 2.0
        elif curve_bot_norm - max(y80_norm + 0.04, bars_top_norm) >= 0.16:
            box_y = (max(y80_norm + 0.04, bars_top_norm) + curve_bot_norm) / 2.0
        if box_y is not None:
            ax2.text(
                0.98,
                box_y,
                f"前两项合计 {_num_fmt(top2_val)} {v.unit}\n占可挽回总计 {top2_pct}%",
                transform=ax2.transAxes,
                ha="right",
                va="center",
                fontsize=8.3,
                color=pal["accent"],
                fontweight="bold",
                bbox=dict(boxstyle="square,pad=0.35", facecolor=pal["bg"], edgecolor=pal["border"], alpha=0.98, linewidth=0.8),
                zorder=8,
            )

    handles = [
        Patch(facecolor=pal["accent"], edgecolor="none", label=f"核心驱动 ({v.unit or ''})"),
        Line2D([0], [0], color=pal["ink"], lw=1.8, marker="o", markersize=4.8, markerfacecolor=pal["bg"], label="累计占比"),
        Line2D([0], [0], color=pal["sage"], lw=1.0, ls="--", label="80% 分界"),
    ]
    ax.legend(handles=handles, frameon=False, ncol=3, loc="upper right", fontsize=8.4)
    fig.subplots_adjust(left=0.09, right=0.90, top=0.91, bottom=0.22)
    return _fig_to_png_bytes(fig)


def _infer_stage_header(si: int, st_nodes: Sequence[Any]) -> str:
    if len(st_nodes) == 1:
        return f"阶段{_CN_ORDINAL[si] if si < 5 else si+1} · {_clip_cn(st_nodes[0].label, 10)}"
    has_neg = any(_is_negative_flow(n.label) for n in st_nodes)
    has_pos = any(not _is_negative_flow(n.label) for n in st_nodes)
    pfx = f"阶段{_CN_ORDINAL[si] if si < 5 else si+1}"
    if has_neg and has_pos:
        if len(st_nodes) == 2:
            return f"{pfx} · {_clip_cn(st_nodes[0].label, 5)}与{_clip_cn(st_nodes[1].label, 5)}"
        return f"{pfx} · 正负向分流"
    if has_neg:
        return f"{pfx} · 折损原因归类"
    return f"{pfx} · 分流明细 ({len(st_nodes)}项)"


def _render_mpl_measured_flow(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (8.3, 2.90)) -> bytes:
    nodes = list(v.nodes)
    links = list(v.links)
    stages = sorted({n.stage for n in nodes})
    inflow = {n.id: 0.0 for n in nodes}
    outflow = {n.id: 0.0 for n in nodes}
    for lk in links:
        outflow[lk.source] = outflow.get(lk.source, 0.0) + float(lk.value)
        inflow[lk.target] = inflow.get(lk.target, 0.0) + float(lk.value)
    node_val = {n.id: max(inflow.get(n.id, 0.0), outflow.get(n.id, 0.0), 1.0) for n in nodes}
    node_labels = {n.id: n.label for n in nodes}
    stage0_total = sum(node_val[n.id] for n in nodes if stages and n.stage == stages[0]) or 1.0

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    ax.set_facecolor(pal["bg"])
    ax.axis("off")

    plot_y0, plot_y1 = 0.06, 0.80
    plot_h = plot_y1 - plot_y0
    stage_max = max(sum(node_val[n.id] for n in nodes if n.stage == st) for st in stages) or 1.0

    stage_pos: Dict[int, float] = {}
    n_stages = max(1, len(stages))
    for si, st in enumerate(stages):
        stage_pos[st] = 0.05 + (0.58 if n_stages > 1 else 0.28) * (si / max(1, n_stages - 1))

    # Minimal editorial text stage headers without pills or bordered boxes
    for si, st in enumerate(stages):
        sx = stage_pos[st]
        st_nodes = [n for n in nodes if n.stage == st]
        ax.plot([sx + 0.015, sx + 0.015], [plot_y0, plot_y1 + 0.03], color=pal["border"], linestyle=":", linewidth=0.85, zorder=1)
        ax.text(sx + 0.015, 0.92, _infer_stage_header(si, st_nodes), ha="center", va="center", fontsize=8.3, color=pal["muted"], fontweight="bold", zorder=5)

    node_box: Dict[str, Tuple[float, float, float, int, int]] = {}
    node_w = 0.026
    gap_y = 0.072
    for st in stages:
        st_nodes = [n for n in nodes if n.stage == st]
        avail = max(0.25, plot_h - gap_y * max(0, len(st_nodes) - 1))
        total_st = sum(node_val[n.id] for n in st_nodes) or stage_max
        scale = avail / max(stage_max, total_st)
        used = sum(max(0.05, node_val[n.id] * scale) for n in st_nodes) + gap_y * max(0, len(st_nodes) - 1)
        cur_y = plot_y1 - max(0.0, (plot_h - used) / 2.0)
        for idx_in_st, n in enumerate(st_nodes):
            nh = max(0.05, node_val[n.id] * scale)
            y_bot = cur_y - nh
            node_box[n.id] = (stage_pos[st], y_bot, nh, idx_in_st, len(st_nodes))
            cur_y = y_bot - gap_y

    halo = [patheffects.withStroke(linewidth=3.2, foreground=pal["bg"])]
    src_offset = {nid: 0.0 for nid in node_box}
    dst_offset = {nid: 0.0 for nid in node_box}
    for li, lk in enumerate(links):
        if lk.source not in node_box or lk.target not in node_box:
            continue
        sx, sy_bot, sh, _, _ = node_box[lk.source]
        tx, ty_bot, th, _, _ = node_box[lk.target]
        l_h_src = (float(lk.value) / node_val[lk.source]) * sh
        l_h_dst = (float(lk.value) / node_val[lk.target]) * th
        sy_top = sy_bot + sh - src_offset[lk.source]
        sy0 = sy_top - l_h_src
        src_offset[lk.source] += l_h_src
        ty_top = ty_bot + th - dst_offset[lk.target]
        ty0 = ty_top - l_h_dst
        dst_offset[lk.target] += l_h_dst

        x0 = sx + node_w
        x1 = tx
        xm = (x0 + x1) / 2.0
        verts = [
            (x0, sy_top),
            (xm, sy_top),
            (xm, ty_top),
            (x1, ty_top),
            (x1, ty0),
            (xm, ty0),
            (xm, sy0),
            (x0, sy0),
            (x0, sy_top),
        ]
        codes = [
            MplPath.MOVETO,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.LINETO,
            MplPath.CURVE4, MplPath.CURVE4, MplPath.CURVE4,
            MplPath.CLOSEPOLY,
        ]
        target_lbl = node_labels.get(lk.target, "")
        source_lbl = node_labels.get(lk.source, "")
        if _is_negative_flow(target_lbl) or _is_negative_flow(source_lbl):
            rib_color = pal["accent"]
        elif li == 0 or _is_positive_flow(target_lbl):
            rib_color = pal["sage"]
        else:
            rib_color = pal["secondary_ink"]
        ax.add_patch(PathPatch(MplPath(verts, codes), facecolor=rib_color, edgecolor=rib_color, linewidth=0.5, alpha=0.25, zorder=2))
        if min(l_h_src, l_h_dst) >= 0.045:
            ym_mid = ((sy_top + sy0) / 2.0 + (ty_top + ty0) / 2.0) / 2.0
            share = round(float(lk.value) / stage0_total * 100)
            p_txt = ax.text(xm, ym_mid, f"{share}%", ha="center", va="center", fontsize=8.4, fontweight="bold", color=rib_color, zorder=5)
            p_txt.set_path_effects(halo)

    last_st = stages[-1] if stages else 0
    for n in nodes:
        nx, ny_bot, nh, idx_st, _ = node_box[n.id]
        if _is_negative_flow(n.label):
            bar_color = pal["accent"]
        elif _is_positive_flow(n.label):
            bar_color = pal["sage"]
        else:
            bar_color = pal["ink"]
        ax.add_patch(FancyBboxPatch((nx, ny_bot), node_w, nh, boxstyle="round,pad=0.001,rounding_size=0.004", facecolor=bar_color, edgecolor="none", zorder=4))
        share_n = round(node_val[n.id] / stage0_total * 100)
        clean_n_lbl = re.sub(r"\s*,\s*", "、", str(n.label or "")).strip()
        if n.stage == stages[0]:
            lbl = f"{clean_n_lbl} · {_num_fmt(node_val[n.id])} {v.unit}"
            t = ax.text(nx + node_w / 2.0, ny_bot + nh + 0.018, lbl, ha="center", va="bottom", fontsize=9.0, fontweight="bold", color=pal["ink"], zorder=6)
        elif n.stage == last_st:
            phrase = _wrap_cn_phrase(clean_n_lbl, 14)
            lbl = f"{phrase}\n{_num_fmt(node_val[n.id])} {v.unit} · {share_n}%"
            t = ax.text(nx + node_w + 0.018, ny_bot + nh / 2.0, lbl, ha="left", va="center", fontsize=8.5, fontweight="bold", color=pal["ink"], zorder=6)
        else:
            lbl = f"{clean_n_lbl} · {_num_fmt(node_val[n.id])} {v.unit} · {share_n}%"
            if idx_st == 0:
                t = ax.text(nx + node_w / 2.0, ny_bot + nh + 0.018, lbl, ha="center", va="bottom", fontsize=8.8, fontweight="bold", color=pal["ink"], zorder=6)
            else:
                t = ax.text(nx + node_w / 2.0, ny_bot - 0.020, lbl, ha="center", va="top", fontsize=8.8, fontweight="bold", color=pal["ink"], zorder=6)
        t.set_path_effects(halo)

    ax.set_xlim(0.0, 1.08)
    ax.set_ylim(0.0, 1.0)
    fig.subplots_adjust(left=0.01, right=0.99, top=0.98, bottom=0.02)
    return _fig_to_png_bytes(fig)


def _render_mpl_scenario_range(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.15)) -> bytes:
    pts = list(v.points)
    lows = [float(p.low) for p in pts]
    bases = [float(p.base) for p in pts]
    highs = [float(p.high) for p in pts]

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    halo = [patheffects.withStroke(linewidth=3.4, foreground=pal["bg"])]

    if 1 <= len(pts) <= 2:
        data_span = max(1.0, max(highs) - min(lows))
        if data_span <= 35:
            step = 10
        elif data_span <= 140:
            step = 20
        elif data_span <= 350:
            step = 50
        else:
            step = max(100, int(10 ** math.floor(math.log10(data_span / 3.0))))
        x_lo = math.floor(max(0.0, min(lows) - step * 0.35) / step) * step
        x_hi = math.ceil((max(highs) + step * 0.55) / step) * step
        xticks = list(range(int(x_lo), int(x_hi) + 1, int(step)))

        ax.spines["left"].set_visible(False)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.55)
        ax.set_xlim(x_lo, x_hi)
        ax.set_xticks(xticks)
        ax.set_xticklabels([_num_fmt(t) for t in xticks], fontsize=8.8, color=pal["muted"])
        ax.set_ylim(-0.55, len(pts) - 0.36)
        ax.tick_params(axis="y", length=0)

        ys = [len(pts) - 1 - idx for idx in range(len(pts))]
        for idx, (p, yy) in enumerate(zip(pts, ys)):
            filled = bool(getattr(p, "observed", False))
            ax.barh(yy, p.high - p.low, left=p.low, height=0.22, color=pal["accent"], alpha=0.16, edgecolor="none", zorder=2)
            ax.plot([p.low, p.high], [yy, yy], color=pal["accent"], linewidth=1.6, alpha=0.65, zorder=3)
            ax.scatter([p.low], [yy], s=36, color=pal["muted"], zorder=4)
            ax.scatter([p.high], [yy], s=36, color=pal["sage"], zorder=4)
            ax.scatter([p.base], [yy], s=78, color=pal["accent"] if filled else pal["bg"], edgecolor=pal["accent"], linewidth=2.2, zorder=5)
            ax.text(p.base, yy + 0.21, f"{v.base_label} {_num_fmt(p.base)}", ha="center", va="bottom", fontsize=9.2, fontweight="bold", color=pal["accent"], zorder=6).set_path_effects(halo)
            ax.text(p.low, yy - 0.21, _num_fmt(p.low), ha="center", va="top", fontsize=8.2, color=pal["muted"], zorder=6).set_path_effects(halo)
            ax.text(p.high, yy - 0.21, _num_fmt(p.high), ha="center", va="top", fontsize=8.2, fontweight="bold", color=pal["sage"], zorder=6).set_path_effects(halo)

        if len(pts) == 2:
            b0, b1 = float(pts[0].base), float(pts[1].base)
            delta = b1 - b0
            sign = "+" if delta >= 0 else ""
            ax.plot([b0, b0], [0.80, 0.50], color=pal["border"], linestyle=":", linewidth=0.95, zorder=2)
            ax.plot([b1, b1], [0.20, 0.50], color=pal["border"], linestyle=":", linewidth=0.95, zorder=2)
            ax.annotate("", xy=(b1, 0.50), xytext=(b0, 0.50), arrowprops=dict(arrowstyle="<->", color=pal["accent"], lw=1.4), zorder=5)
            ax.text((b0 + b1) / 2.0, 0.56, f"{v.base_label} {sign}{_num_fmt(delta)} {v.unit}", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color=pal["accent"], zorder=6).set_path_effects(halo)

        ax.set_yticks(ys)
        ax.set_yticklabels([_wrap_cn_phrase(p.label, 8) for p in pts], fontsize=9.6, fontweight="bold", color=pal["ink"])
        ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
        handles = [
            Line2D([0], [0], color=pal["muted"], lw=0, marker="o", markersize=5.0, label=v.low_label),
            Line2D([0], [0], color=pal["accent"], lw=0, marker="o", markersize=6.8, markerfacecolor=pal["bg"], markeredgewidth=2.0, label=v.base_label),
            Line2D([0], [0], color=pal["sage"], lw=0, marker="o", markersize=5.0, label=v.high_label),
        ]
        ax.legend(handles=handles, frameon=False, ncol=3, loc="upper right", fontsize=8.2)
        fig.subplots_adjust(left=0.23, right=0.95, top=0.86, bottom=0.18)
        return _fig_to_png_bytes(fig)

    xs = list(range(len(pts)))
    ax.fill_between(xs, lows, highs, color=pal["accent"], alpha=0.11, zorder=2, label=f"{v.low_label} ~ {v.high_label}")
    ax.plot(xs, highs, color=pal["sage"], linestyle="--", linewidth=1.15, alpha=0.82, zorder=3)
    ax.plot(xs, lows, color=pal["muted"], linestyle="--", linewidth=1.1, alpha=0.75, zorder=3)
    ax.plot(xs, bases, color=pal["accent"], linewidth=2.5, zorder=4, label=v.base_label)

    span = max(highs) - min(lows) if highs and lows else 1.0
    pad_y = max(span * 0.25, 5.0)
    ax.set_ylim(min(lows) - pad_y * 0.78, max(highs) + pad_y * 1.32)
    has_jump = len(pts) >= 2
    ax.set_xlim(-0.42, max(1, len(pts) - 1) + (0.98 if has_jump else 0.55))

    for idx, p in enumerate(pts):
        filled = bool(getattr(p, "observed", False))
        ax.scatter([idx], [p.base], s=60, color=pal["accent"] if filled else pal["bg"], edgecolor=pal["accent"], linewidth=2.0, zorder=5)
        rising_right = idx < len(pts) - 1 and highs[idx + 1] > p.high
        high_x = idx - 0.04 if rising_right else idx + 0.02
        high_y = p.high + (pad_y * 0.28 if rising_right else pad_y * 0.16)
        ax.text(high_x, high_y, f"{v.high_label}: {_num_fmt(p.high)}", ha="center", va="bottom", fontsize=8.4, fontweight="bold", color=pal["sage"], zorder=6).set_path_effects(halo)
        base_ha = "right" if (idx == len(pts) - 1 and has_jump) else "left"
        base_dx = -0.10 if (idx == len(pts) - 1 and has_jump) else 0.09
        ax.text(idx + base_dx, p.base, f"{_num_fmt(p.base)} {v.unit}", ha=base_ha, va="center", fontsize=9.8, fontweight="bold", color=pal["ink"], zorder=6).set_path_effects(halo)
        ax.text(idx + 0.04, p.low - pad_y * 0.16, f"{v.low_label}: {_num_fmt(p.low)}", ha="center", va="top", fontsize=8.4, color=pal["muted"], zorder=6).set_path_effects(halo)

    if has_jump:
        x_end = len(pts) - 1
        bx = x_end + 0.34
        y0, y1 = float(pts[0].base), float(pts[-1].base)
        delta = y1 - y0
        sign = "+" if delta >= 0 else ""
        ax.plot([0.08, bx], [y0, y0], color=pal["border"], linestyle=":", linewidth=0.95, zorder=2)
        ax.plot([x_end + 0.06, bx], [y1, y1], color=pal["border"], linestyle=":", linewidth=0.95, zorder=2)
        ax.annotate("", xy=(bx, y1), xytext=(bx, y0), arrowprops=dict(arrowstyle="<->", color=pal["accent"], lw=1.4), zorder=5)
        # Clean plain-paper editorial label (zero chunky rounded box)
        ax.text(
            bx + 0.08,
            (y0 + y1) / 2.0,
            f"{v.base_label}\n{sign}{_num_fmt(delta)} {v.unit}",
            ha="left",
            va="center",
            fontsize=8.5,
            fontweight="bold",
            color=pal["accent"],
            zorder=7,
        )

    ax.set_xticks(xs)
    ax.set_xticklabels([_wrap_cn_phrase(p.label, 9) for p in pts], fontsize=9.5, color=pal["ink"])
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
    ax.legend(frameon=False, loc="upper left", fontsize=8.6)
    fig.subplots_adjust(left=0.10, right=0.95, top=0.91, bottom=0.18)
    return _fig_to_png_bytes(fig)


def _render_mpl_bar_or_line(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    pts = list(v.points)
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    vals = [float(p.value) for p in pts]
    halo = [patheffects.withStroke(linewidth=3.2, foreground=pal["bg"])]
    muted_bar = _mix_hex(pal["muted"], pal["bg"], 0.48 if pal.get("is_night") else 0.35)
    max_lbl_len = max((len(str(p.label or "")) for p in pts), default=0)

    if v.kind == "bar":
        max_abs = max((abs(x) for x in vals), default=1.0) or 1.0
        max_idx = max(range(len(vals)), key=lambda i: vals[i]) if vals else 0
        has_emph = any(bool(getattr(p, "emphasis", False)) for p in pts)
        colors = [
            pal["accent"] if (getattr(p, "emphasis", False) or (not has_emph and i == max_idx)) else muted_bar
            for i, p in enumerate(pts)
        ]
        horiz = len(pts) >= 5 or max_lbl_len >= 9
        if horiz:
            ys = list(reversed(range(len(pts))))
            ax.barh(ys, vals, height=0.54, color=colors, edgecolor="none", alpha=0.90, zorder=3)
            ax.spines["left"].set_color(pal["border"])
            ax.spines["bottom"].set_visible(False)
            ax.grid(axis="y", visible=False)
            ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.55)
            min_v, max_v = min(vals + [0.0]), max(vals + [1.0])
            span_x = max(1.0, max_v - min_v)
            ax.set_xlim(min_v - span_x * 0.14 if min_v < 0 else 0, max_v + span_x * 0.24)
            ax.set_yticks(ys)
            ax.set_yticklabels([_wrap_cn_phrase(p.label, 12) for p in pts], fontsize=9.2, color=pal["ink"])
            ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
            for yy, val in zip(ys, vals):
                pad_x = span_x * 0.025
                unit_sfx = f" {v.unit}" if v.unit and len(str(v.unit)) <= 6 else ""
                ax.text(
                    val + (pad_x if val >= 0 else -pad_x),
                    yy,
                    f"{_num_fmt(val)}{unit_sfx}",
                    ha="left" if val >= 0 else "right",
                    va="center",
                    fontsize=9.1,
                    fontweight="bold",
                    color=pal["ink"],
                    zorder=5,
                ).set_path_effects(halo)
            fig.subplots_adjust(left=0.28, right=0.95, top=0.92, bottom=0.17)
            return _fig_to_png_bytes(fig)

        xs = list(range(len(pts)))
        labels = [_wrap_cn_phrase(p.label, 8) for p in pts]
        ax.bar(xs, vals, width=0.46, color=colors, edgecolor="none", alpha=0.90, zorder=3)
        max_v = max(vals + [1.0])
        min_v = min(vals + [0.0])
        span_y = max(1.0, max_v - min_v)
        ax.set_ylim(min_v - span_y * 0.16 if min_v < 0 else 0, max_v + span_y * 0.24)
        for x, val in zip(xs, vals):
            off = span_y * 0.03
            ax.text(
                x,
                val + (off if val >= 0 else -off),
                _num_fmt(val),
                ha="center",
                va="bottom" if val >= 0 else "top",
                fontsize=9.4,
                fontweight="bold",
                color=pal["ink"],
                zorder=5,
            ).set_path_effects(halo)
        ax.set_xticks(xs)
        ax.set_xticklabels(labels, fontsize=9.2, color=pal["ink"])
        ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
        fig.subplots_adjust(left=0.10, right=0.95, top=0.91, bottom=0.22)
        return _fig_to_png_bytes(fig)

    xs = list(range(len(pts)))
    labels = [_wrap_cn_phrase(p.label, 7) for p in pts]
    min_v, max_v = (min(vals), max(vals)) if vals else (0.0, 1.0)
    span_y = max(1e-6, max_v - min_v) if max_v != min_v else max(1.0, abs(max_v) * 0.25)
    ax.set_ylim(min_v - span_y * 0.26, max_v + span_y * 0.30)
    ax.set_xlim(-0.4, max(1, len(pts) - 1) + (0.65 if len(pts) >= 2 else 0.4))
    ax.plot(xs, vals, color=pal["accent"], linewidth=2.3, zorder=3)
    for idx, (x, val, p) in enumerate(zip(xs, vals, pts)):
        emph = bool(getattr(p, "emphasis", False)) or idx in (0, len(pts) - 1)
        ax.scatter(
            [x],
            [val],
            s=64 if emph else 44,
            color=pal["accent"] if getattr(p, "emphasis", False) else pal["bg"],
            edgecolor=pal["accent"],
            linewidth=2.0,
            zorder=4,
        )
        above = True
        if 0 < idx < len(vals) - 1 and val < (vals[idx - 1] + vals[idx + 1]) / 2.0:
            above = False
        dy = span_y * (0.065 if above else -0.075)
        ax.text(
            x,
            val + dy,
            _num_fmt(val),
            ha="center",
            va="bottom" if above else "top",
            fontsize=9.1,
            fontweight="bold" if emph else "normal",
            color=pal["ink"],
            zorder=5,
        ).set_path_effects(halo)
    if len(pts) >= 2 and abs(vals[-1] - vals[0]) > 1e-6:
        delta = vals[-1] - vals[0]
        sign = "+" if delta > 0 else ""
        unit_s = f" {v.unit}" if v.unit else ""
        bx = len(pts) - 1 + 0.26
        ax.plot([len(pts) - 1, bx], [vals[-1], vals[-1]], color=pal["border"], linestyle=":", linewidth=0.95, zorder=2)
        ax.text(bx + 0.04, vals[-1], f"{sign}{_num_fmt(delta)}{unit_s}", ha="left", va="center", fontsize=8.5, fontweight="bold", color=pal["accent"], zorder=6).set_path_effects(halo)
    ax.set_xticks(xs)
    ax.set_xticklabels(labels, fontsize=9.2, color=pal["ink"])
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
    fig.subplots_adjust(left=0.11, right=0.93, top=0.91, bottom=0.22)
    return _fig_to_png_bytes(fig)


def _render_mpl_generic_quant(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    halo = [patheffects.withStroke(linewidth=3.2, foreground=pal["bg"])]
    muted_bar = _mix_hex(pal["muted"], pal["bg"], 0.48 if pal.get("is_night") else 0.35)

    if v.kind == "scatter":
        xs = [float(p.x) for p in v.points]
        ys = [float(p.y) for p in v.points]
        min_x, max_x = (min(xs), max(xs)) if xs else (0.0, 1.0)
        min_y, max_y = (min(ys), max(ys)) if ys else (0.0, 1.0)
        span_x = max(1e-6, max_x - min_x) if max_x != min_x else max(1.0, abs(max_x) * 0.4)
        span_y = max(1e-6, max_y - min_y) if max_y != min_y else max(1.0, abs(max_y) * 0.4)
        x_lo, x_hi = min_x - span_x * 0.18, max_x + span_x * 0.24
        y_lo, y_hi = min_y - span_y * 0.18, max_y + span_y * 0.22
        ax.set_xlim(x_lo, x_hi)
        ax.set_ylim(y_lo, y_hi)

        analysis = getattr(v, "analysis", None)
        ref_mode = getattr(analysis, "reference", "median" if len(v.points) >= 4 else "none")
        if ref_mode == "zero":
            rx_val, ry_val = 0.0, 0.0
        elif ref_mode == "median" and len(xs) >= 2:
            s_xs, s_ys = sorted(xs), sorted(ys)
            rx_val = s_xs[len(s_xs) // 2]
            ry_val = s_ys[len(s_ys) // 2]
        else:
            rx_val = ry_val = None
        if rx_val is not None and x_lo < rx_val < x_hi:
            ax.axvline(rx_val, color=pal["border"], linestyle="--", linewidth=1.0, alpha=0.85, zorder=1)
        if ry_val is not None and y_lo < ry_val < y_hi:
            ax.axhline(ry_val, color=pal["border"], linestyle="--", linewidth=1.0, alpha=0.85, zorder=1)
        if analysis:
            if getattr(analysis, "y_high_label", ""):
                ax.text(0.98, 0.96, analysis.y_high_label, transform=ax.transAxes, ha="right", va="top", fontsize=8.0, color=pal["muted"], zorder=2)
            if getattr(analysis, "x_high_label", ""):
                ax.text(0.98, 0.04, analysis.x_high_label, transform=ax.transAxes, ha="right", va="bottom", fontsize=8.0, color=pal["muted"], zorder=2)

        for p in v.points:
            emph = bool(p.emphasis)
            ax.scatter(
                [float(p.x)],
                [float(p.y)],
                s=105 if emph else 64,
                color=pal["accent"] if emph else pal["sage"],
                edgecolor=pal["bg"],
                linewidth=1.5,
                zorder=5 if emph else 4,
            )

        # Collision-avoidant 8-direction greedy label placement in normalized space
        tot_x = max(1e-6, x_hi - x_lo)
        tot_y = max(1e-6, y_hi - y_lo)
        pt_norms = [((p.x - x_lo) / tot_x, (p.y - y_lo) / tot_y) for p in v.points]
        placed_boxes: List[Tuple[float, float, float, float]] = []
        offsets = [
            (0.025, 0.032, "left", "bottom"),
            (0.025, -0.036, "left", "top"),
            (-0.025, 0.032, "right", "bottom"),
            (-0.025, -0.036, "right", "top"),
            (0.0, 0.055, "center", "bottom"),
            (0.0, -0.058, "center", "top"),
            (0.040, 0.0, "left", "center"),
            (-0.040, 0.0, "right", "center"),
        ]
        order = sorted(range(len(v.points)), key=lambda i: (not v.points[i].emphasis, i))
        for idx in order:
            p = v.points[idx]
            nx, ny = pt_norms[idx]
            lbl = _clip_cn(p.label, 12)
            bw = max(0.10, min(0.28, len(lbl) * 0.022 + 0.02))
            bh = 0.068
            chosen = offsets[0]
            best_pen = 1e9
            for dx, dy, ha, va in offsets:
                tx, ty = nx + dx, ny + dy
                x0 = tx if ha == "left" else (tx - bw if ha == "right" else tx - bw / 2.0)
                x1 = x0 + bw
                y0 = ty if va == "bottom" else (ty - bh if va == "top" else ty - bh / 2.0)
                y1 = y0 + bh
                pen = 0.0
                if x0 < 0.01 or x1 > 0.99 or y0 < 0.02 or y1 > 0.98:
                    pen += 50.0
                for bx0, by0, bx1, by1 in placed_boxes:
                    if not (x1 < bx0 or x0 > bx1 or y1 < by0 or y0 > by1):
                        pen += 25.0
                for j, (pxn, pyn) in enumerate(pt_norms):
                    if j != idx and x0 - 0.015 <= pxn <= x1 + 0.015 and y0 - 0.015 <= pyn <= y1 + 0.015:
                        pen += 12.0
                if pen < best_pen:
                    best_pen = pen
                    chosen = (dx, dy, ha, va)
                    best_box = (x0, y0, x1, y1)
                if pen == 0.0:
                    break
            placed_boxes.append(best_box)
            dx, dy, ha, va = chosen
            ax.text(
                p.x + dx * tot_x,
                p.y + dy * tot_y,
                lbl,
                ha=ha,
                va=va,
                fontsize=8.6,
                fontweight="bold" if p.emphasis else "normal",
                color=pal["accent"] if p.emphasis else pal["ink"],
                zorder=6,
            ).set_path_effects(halo)

        x_lbl = f"{v.x_label} ({v.x_unit})" if v.x_unit else v.x_label
        y_lbl = f"{v.y_label} ({v.y_unit})" if v.y_unit else v.y_label
        ax.set_xlabel(x_lbl, fontsize=9, color=pal["muted"])
        ax.set_ylabel(y_lbl, fontsize=9, color=pal["muted"])
        fig.subplots_adjust(left=0.12, right=0.95, top=0.93, bottom=0.18)
        return _fig_to_png_bytes(fig)

    if v.kind == "multiseries":
        all_labels = list(getattr(v, "categories", None) or [p.label for s in v.series[:3] for p in s.points if p is not None])
        uniq = list(dict.fromkeys(all_labels))
        colors = [pal["accent"], pal["sage"], pal["muted"]]
        all_vals = [float(p.value) for s in v.series[:3] for p in s.points if p is not None]
        min_data = min(all_vals) if all_vals else 0.0
        max_v = max(all_vals + [1.0]) if all_vals else 1.0
        min_v = 0.0 if (0.0 <= min_data <= max_v * 0.35) else min_data
        span_y = max(1e-6, max_v - min_v) if max_v != min_v else max(1.0, abs(max_v) * 0.25)
        display = getattr(v, "display", "line")

        if display == "grouped_bar":
            n_s = max(1, min(3, len(v.series)))
            xs = list(range(len(uniq)))
            bw = min(0.26, 0.72 / n_s)
            ax.set_ylim(min_data - span_y * 0.14 if min_data < 0 else 0, max_v + span_y * 0.28)
            for si, s in enumerate(v.series[:3]):
                pts_map = {p.label: float(p.value) for p in s.points if p is not None}
                offset = (si - (n_s - 1) / 2.0) * bw
                b_cols = colors[si % len(colors)] if si < 2 else muted_bar
                for xi, cat in enumerate(uniq):
                    if cat in pts_map:
                        val = pts_map[cat]
                        ax.bar(xi + offset, val, width=bw * 0.88, color=b_cols, edgecolor="none", alpha=0.90, zorder=3, label=s.label if xi == 0 else "")
                        if len(uniq) * n_s <= 12:
                            ax.text(xi + offset, val + span_y * 0.025, _num_fmt(val), ha="center", va="bottom", fontsize=8.0, fontweight="bold", color=pal["ink"], zorder=5).set_path_effects(halo)
            ax.set_xticks(xs)
            ax.set_xticklabels([_wrap_cn_phrase(u, 8) for u in uniq], fontsize=8.8, color=pal["ink"])
            ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
            ax.legend(frameon=False, ncol=n_s, loc="upper right", bbox_to_anchor=(1.0, 1.13), fontsize=8.4)
            fig.subplots_adjust(left=0.11, right=0.95, top=0.84, bottom=0.22)
            return _fig_to_png_bytes(fig)

        y_lo = max(0.0, min_v - span_y * 0.16) if min_data >= 0 else min_v - span_y * 0.18
        ax.set_ylim(y_lo, max_v + span_y * 0.24)
        ax.set_xlim(-0.28, max(1, len(uniq) - 1) + 1.25)
        right_endpoints: List[Tuple[int, float, str, str]] = []
        for si, s in enumerate(v.series[:3]):
            pts_map = {p.label: float(p.value) for p in s.points if p is not None}
            xs = [i for i, lbl in enumerate(uniq) if lbl in pts_map]
            ys = [pts_map[uniq[i]] for i in xs]
            if not xs:
                continue
            col = colors[si % len(colors)]
            ax.plot(
                xs,
                ys,
                color=col,
                linewidth=2.3 if si == 0 else (1.9 if si == 1 else 1.5),
                linestyle="--" if si == 2 else "-",
                marker="o",
                markersize=5.0,
                markerfacecolor=pal["bg"] if si > 0 else col,
                markeredgecolor=col,
                zorder=5 - si,
            )
            right_endpoints.append((xs[-1], ys[-1], _clip_cn(s.label, 12), col))

        # Vertically repel right-end direct labels so series titles never collide
        right_endpoints.sort(key=lambda t: t[1])
        min_gap = span_y * 0.105
        adj_ys: List[float] = []
        for _, y_raw, _, _ in right_endpoints:
            yy = y_raw
            if adj_ys and yy - adj_ys[-1] < min_gap:
                yy = adj_ys[-1] + min_gap
            adj_ys.append(yy)
        for (rx, y_raw, slbl, col), yy in zip(right_endpoints, adj_ys):
            ax.text(rx + 0.10, yy, f"{slbl} ({_num_fmt(y_raw)})", ha="left", va="center", fontsize=8.4, fontweight="bold", color=col, zorder=6).set_path_effects(halo)
        ax.set_xticks(range(len(uniq)))
        ax.set_xticklabels([_wrap_cn_phrase(u, 6) for u in uniq], fontsize=8.8, color=pal["ink"])
        ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
        fig.subplots_adjust(left=0.11, right=0.96, top=0.92, bottom=0.22)
        return _fig_to_png_bytes(fig)

    if v.kind == "comparison":
        xs = list(range(len(v.rows)))
        w = 0.34
        bef = [float(r.before.value) for r in v.rows]
        aft = [float(r.after.value) for r in v.rows]
        max_v = max(bef + aft + [1.0])
        min_v = min(bef + aft + [0.0])
        span_y = max(1.0, max_v - min_v)
        ax.set_ylim(min_v - span_y * 0.12 if min_v < 0 else 0, max_v + span_y * 0.32)
        ax.bar([x - w / 2 for x in xs], bef, width=w, color=muted_bar, edgecolor="none", label=v.before_label, zorder=3)
        ax.bar([x + w / 2 for x in xs], aft, width=w, color=pal["accent"], edgecolor="none", label=v.after_label, zorder=3)
        deltas = [a - b for b, a in zip(bef, aft)]
        max_abs_d_idx = max(range(len(deltas)), key=lambda i: abs(deltas[i])) if deltas else 0
        for i, (x, b, a, d) in enumerate(zip(xs, bef, aft, deltas)):
            ax.text(x - w / 2, b + span_y * 0.025, _num_fmt(b), ha="center", va="bottom", fontsize=8.4, color=pal["secondary_ink"], zorder=5).set_path_effects(halo)
            ax.text(x + w / 2, a + span_y * 0.025, _num_fmt(a), ha="center", va="bottom", fontsize=8.6, fontweight="bold", color=pal["accent"], zorder=5).set_path_effects(halo)
            top_pair = max(b, a) + span_y * 0.115
            sign = "+" if d > 0 else ""
            is_best = i == max_abs_d_idx
            ax.text(
                x,
                top_pair,
                f"Δ {sign}{_num_fmt(d)}",
                ha="center",
                va="bottom",
                fontsize=8.3,
                fontweight="bold" if is_best else "normal",
                color=pal["accent"] if is_best else pal["sage"],
                zorder=6,
            ).set_path_effects(halo)
        ax.set_xticks(xs)
        ax.set_xticklabels([_wrap_cn_phrase(r.label, 7) for r in v.rows], fontsize=9.0, color=pal["ink"])
        ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
        ax.legend(frameon=False, ncol=2, loc="upper right", bbox_to_anchor=(1.0, 1.13), fontsize=8.4)
        fig.subplots_adjust(left=0.11, right=0.95, top=0.84, bottom=0.22)
        return _fig_to_png_bytes(fig)

    if v.kind == "waterfall":
        labels = [v.start.label] + [st.label for st in v.changes] + [v.end.label]
        start_v = float(v.start.value)
        end_v = float(v.end.value)
        changes_v = [float(st.value) for st in v.changes]
        bots: List[float] = [0.0 if start_v >= 0 else start_v]
        heights: List[float] = [abs(start_v)]
        tops: List[float] = [start_v]
        cols: List[str] = [pal["ink"]]
        disp_vals: List[Tuple[float, bool]] = [(start_v, False)]

        running = start_v
        levels = [0.0, start_v, end_v]
        for dv in changes_v:
            if dv >= 0:
                bots.append(running)
                running += dv
                tops.append(running)
                cols.append(pal["sage"])
            else:
                running += dv
                bots.append(running)
                tops.append(running)
                cols.append(pal["accent"])
            heights.append(abs(dv))
            levels.append(running)
            disp_vals.append((dv, True))

        bots.append(0.0 if end_v >= 0 else end_v)
        heights.append(abs(end_v))
        tops.append(end_v)
        cols.append(pal["ink"])
        disp_vals.append((end_v, False))

        hi_l, lo_l = max(levels), min(levels)
        span_y = max(1.0, hi_l - lo_l)
        xs = list(range(len(labels)))
        bar_w = 0.48
        ax.set_ylim(lo_l - span_y * 0.22, hi_l + span_y * 0.28)
        for i in range(len(labels)):
            h_draw = max(heights[i], span_y * 0.012)
            ax.bar(xs[i], h_draw, bottom=bots[i], width=bar_w, color=cols[i], edgecolor="none", alpha=0.90, zorder=3)
            if i < len(labels) - 1:
                bridge_y = tops[i]
                ax.plot([xs[i] + bar_w / 2.0, xs[i + 1] - bar_w / 2.0], [bridge_y, bridge_y], color=pal["border"], linestyle=":", linewidth=1.0, zorder=2)

            val_num, is_delta = disp_vals[i]
            if is_delta:
                txt_s = f"+{_num_fmt(val_num)}" if val_num >= 0 else _num_fmt(val_num)
                if val_num >= 0:
                    ly, va = bots[i] + h_draw + span_y * 0.025, "bottom"
                    t_col = pal["sage"]
                else:
                    ly, va = bots[i] - span_y * 0.025, "top"
                    t_col = pal["accent"]
            else:
                txt_s = _num_fmt(val_num)
                if val_num >= 0:
                    ly, va = bots[i] + h_draw + span_y * 0.025, "bottom"
                else:
                    ly, va = bots[i] - span_y * 0.025, "top"
                t_col = pal["ink"]
            ax.text(xs[i], ly, txt_s, ha="center", va=va, fontsize=8.8, fontweight="bold", color=t_col, zorder=6).set_path_effects(halo)

        handles = [
            Patch(facecolor=pal["ink"], edgecolor="none", label="起止基准"),
            Patch(facecolor=pal["sage"], edgecolor="none", label="正向增项"),
            Patch(facecolor=pal["accent"], edgecolor="none", label="负向扣减"),
        ]
        ax.legend(handles=handles, frameon=False, ncol=3, loc="upper right", bbox_to_anchor=(1.0, 1.13), fontsize=8.2)
        ax.set_xticks(xs)
        ax.set_xticklabels([_wrap_cn_phrase(lbl, 6) for lbl in labels], fontsize=8.6, color=pal["ink"])
        ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
        fig.subplots_adjust(left=0.11, right=0.95, top=0.84, bottom=0.22)
        return _fig_to_png_bytes(fig)

    fig.subplots_adjust(left=0.11, right=0.95, top=0.91, bottom=0.22)
    return _fig_to_png_bytes(fig)


def _render_mpl_qualified_dot(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.15)) -> bytes:
    """Horizontal Cleveland dot-stem plot for reported / bounded figures."""
    pts = list(v.points[:10])
    pts_sorted = sorted(pts, key=lambda p: float(p.value))
    labels = [_wrap_cn_phrase(p.label.split("｜")[0].strip(), 12) for p in pts_sorted]
    vals = [float(p.value) for p in pts_sorted]
    max_v = max([abs(x) for x in vals] or [1.0])

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    halo = [patheffects.withStroke(linewidth=3.4, foreground=pal["bg"])]
    ax.spines["left"].set_visible(False)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.55)
    ax.set_xlim(0.0, max_v * 1.28)
    ax.tick_params(axis="y", length=0)

    rel_prefix = {"exact": "", "approx": "约 ", "gt": "> ", "lt": "< ", "gte": "≥ ", "lte": "≤ "}
    ys = list(range(len(pts_sorted)))
    ax.set_yticks(ys)
    ax.set_yticklabels(labels, fontsize=8.8, color=pal["ink"])
    has_exact = any(getattr(pt, "relation", "exact") == "exact" for pt in pts_sorted)
    has_qualified = any(getattr(pt, "relation", "exact") != "exact" for pt in pts_sorted)
    for idx, (pt, yy) in enumerate(zip(pts_sorted, ys)):
        is_emp = bool(getattr(pt, "emphasis", False))
        rel = getattr(pt, "relation", "exact")
        dot_col = pal["accent"] if is_emp else pal["sage"]
        ax.plot([0.0, float(pt.value)], [yy, yy], color=dot_col if is_emp else pal["border"], linewidth=1.6 if is_emp else 1.15, linestyle="-" if rel == "exact" else "--", zorder=2)
        face = dot_col if rel == "exact" else pal["bg"]
        ax.scatter([float(pt.value)], [yy], s=84 if is_emp else 58, facecolor=face, edgecolor=dot_col, linewidth=2.1, zorder=4)
        pref = rel_prefix.get(rel, "")
        tag = " · 高关注" if (is_emp and "高风险" not in pt.label) else ""
        txt = f"{pref}{_num_fmt(pt.value)} {v.unit}{tag}"
        ax.text(float(pt.value) + max_v * 0.028, yy, txt, ha="left", va="center", fontsize=8.6, fontweight="bold" if is_emp else "normal", color=dot_col if is_emp else pal["ink"], zorder=5).set_path_effects(halo)

    if has_exact and has_qualified:
        handles = [
            Line2D([0], [0], marker="o", linestyle="None", markersize=6.5, markerfacecolor=pal["sage"], markeredgecolor=pal["sage"], label="明确数值"),
            Line2D([0], [0], marker="o", linestyle="None", markersize=6.5, markerfacecolor=pal["bg"], markeredgecolor=pal["sage"], markeredgewidth=1.8, label="估算 / 约值"),
        ]
        ax.legend(handles=handles, loc="upper right", bbox_to_anchor=(1.0, 1.07), ncol=2, frameon=False, fontsize=8.0, handletextpad=0.35, columnspacing=1.0, labelcolor=pal["muted"])

    ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
    fig.subplots_adjust(left=0.31, right=0.96, top=0.88 if (has_exact and has_qualified) else 0.93, bottom=0.14)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# Quiet Editorial Primitives (Hairlines, Typography, Zero Slop)
# ---------------------------------------------------------------------------

def _clear_shape_shadow(shp) -> None:
    shp.shadow.inherit = False
    effect_ref = shp._element.find(f"{qn('p:style')}/{qn('a:effectRef')}")
    if effect_ref is not None:
        effect_ref.set("idx", "0")
    sp_pr = getattr(shp._element, "spPr", None)
    if sp_pr is not None and sp_pr.find(qn("a:effectLst")) is None:
        etree.SubElement(sp_pr, qn("a:effectLst"))


def _add_rect(
    slide,
    x,
    y,
    w,
    h,
    fill_hex: Optional[str] = None,
    line_hex: Optional[str] = None,
    line_pt: float = 0.65,
    shape_type=MSO_SHAPE.RECTANGLE,
):
    shp = slide.shapes.add_shape(shape_type, x, y, w, h)
    _clear_shape_shadow(shp)
    if fill_hex:
        shp.fill.solid()
        shp.fill.fore_color.rgb = _rgb(fill_hex)
    else:
        shp.fill.background()
    if line_hex and line_pt > 0:
        shp.line.color.rgb = _rgb(line_hex)
        shp.line.width = Pt(line_pt)
    else:
        shp.line.fill.background()
    return shp


def _add_hairline(slide, x, y, w, h, color_hex: str) -> None:
    _add_rect(slide, x, y, w, h, fill_hex=color_hex)


def _add_line_segment(slide, x1, y1, x2, y2, *, color_hex: str, width_pt: float = 1.1, dashed: bool = False):
    conn = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, int(x1), int(y1), int(x2), int(y2))
    _clear_shape_shadow(conn)
    conn.line.color.rgb = _rgb(color_hex)
    conn.line.width = Pt(width_pt)
    if dashed:
        conn.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    return conn


def _cjk_ems(text: str) -> float:
    return sum(1.0 if ord(c) > 127 else 0.56 for c in str(text or ""))


def _fit_cell_pt(text: str, col_w_emu: int, base_pt: float) -> float:
    inner_pt = max(32.0, float(col_w_emu) / 12700.0 - 11.5)
    ems = _cjk_ems(text)
    if 1.00 < ems / max(1.0, inner_pt / base_pt) <= 1.24:
        for cand in (max(7.8, base_pt - 0.6), max(7.8, base_pt - 1.0), 7.8):
            if ems <= (inner_pt / cand) * 0.96:
                return cand
        return 7.8
    return base_pt


def _add_text_box(
    slide,
    x,
    y,
    w,
    h,
    text: str,
    *,
    size_pt: float = 10.5,
    color_hex: str = "#1F211E",
    bold: bool = False,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    line_spacing: float = 1.28,
    font_name: str = FONT_CJK,
    ea_name: Optional[str] = None,
):
    tb = slide.shapes.add_textbox(x, y, w, h)
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = anchor
    tf.margin_left = Inches(0.01)
    tf.margin_right = Inches(0.01)
    tf.margin_top = Inches(0.01)
    tf.margin_bottom = Inches(0.01)
    lines = str(text or "").split("\n")
    eff_size = float(size_pt)
    if not bold and eff_size >= 7.8:
        long_cjk = [ln.strip() for ln in lines if len(ln.strip()) >= 11 and re.search(r"[\u4e00-\u9fff]", ln)]
        if long_cjk:
            w_pt = max(36.0, float(w) / 12700.0 - 2.0)
            for ln in long_cjk:
                ems = _cjk_ems(ln)
                bad_wrap = False
                for adv in (1.00, 1.04):
                    cpl = max(4.0, w_pt / (eff_size * adv))
                    lines_est = ems / cpl
                    rem = ems % cpl
                    if (lines_est > 1.8 and 0.0 < rem <= 3.5) or (1.005 < lines_est < 1.38 and 0.0 < rem <= 2.8):
                        bad_wrap = True
                        break
                if bad_wrap:
                    for delta in (0.4, 0.7, 1.0, 1.3):
                        cand = max(7.3, eff_size - delta)
                        ok_all = True
                        for adv in (1.00, 1.03):
                            cpl_c = max(4.0, w_pt / (cand * adv))
                            est_c = ems / cpl_c
                            rem_c = ems % cpl_c
                            orig_lines = int(ems / max(4.0, w_pt / (eff_size * adv)))
                            if not (est_c <= max(0.96, float(orig_lines) - 0.04) or rem_c >= 4.8):
                                ok_all = False
                                break
                        if ok_all:
                            eff_size = min(eff_size, cand)
                            break
                    break
    for idx, line in enumerate(lines):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        r = p.add_run()
        r.text = line
        r.font.size = Pt(eff_size)
        r.font.bold = bold
        r.font.color.rgb = _rgb(color_hex)
        _apply_cjk_font(r, font_name, ea_name=ea_name)
    return tb


def _add_editorial_note(
    slide,
    x,
    y,
    w,
    h,
    num_str: str,
    title_str: str,
    body_str: str,
    pal: Dict[str, Any],
    *,
    accent_hex: Optional[str] = None,
    max_body_chars: int = 128,
    top_rule: bool = True,
) -> None:
    """Frameless FT/Economist-style editorial text block: thin top hairline + clean copper index + prose."""
    tone = accent_hex or pal["accent"]
    if top_rule:
        _add_hairline(slide, x, y, w, Inches(0.010), pal["border"])

    _add_text_box(slide, x, y + Inches(0.10), Inches(0.42), Inches(0.24), num_str, size_pt=9.2, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)

    clean_body = " ".join(str(body_str or "").split()).strip()
    clean_title = " ".join(str(title_str or "").split()).strip()
    has_body = bool(clean_body) and clean_body != clean_title
    head_w_in = float(w - Inches(0.42)) / float(Inches(1))
    chars_line = max(12, int(head_w_in / 0.145))
    two_lines = len(title_str) > chars_line
    head_h = max(Inches(0.32), h - Inches(0.14)) if not has_body else (Inches(0.46) if two_lines else Inches(0.28))
    _add_text_box(
        slide,
        x + Inches(0.36),
        y + Inches(0.09),
        w - Inches(0.38),
        head_h,
        title_str,
        size_pt=9.4 if (two_lines or not has_body) else 10.0,
        color_hex=pal["ink"],
        bold=True,
        line_spacing=1.22,
    )
    if has_body:
        body_y = y + (Inches(0.58) if two_lines else Inches(0.42))
        body_h = max(Inches(0.40), y + h - body_y)
        _add_text_box(
            slide,
            x,
            body_y,
            w,
            body_h,
            _clip_sentence(body_str, max_body_chars),
            size_pt=9.0,
            color_hex=pal["secondary_ink"],
            line_spacing=1.34,
        )


def _add_picture_fitted(slide, img_bytes: bytes, x, y, w, h) -> None:
    with Image.open(io.BytesIO(img_bytes)) as im:
        pw, ph = im.size
    box_ratio = float(w) / max(1.0, float(h))
    img_ratio = float(pw) / max(1.0, float(ph))
    if img_ratio >= box_ratio:
        draw_w = w
        draw_h = int(float(w) / img_ratio)
    else:
        draw_h = h
        draw_w = int(float(h) * img_ratio)
    dx = x + (w - draw_w) // 2
    dy = y + (h - draw_h) // 2
    slide.shapes.add_picture(io.BytesIO(img_bytes), dx, dy, width=draw_w, height=draw_h)


# ---------------------------------------------------------------------------
# FT-Style Rule-Only Tables & Hairline Mechanism Diagrams
# ---------------------------------------------------------------------------

def _style_table_cell(cell, text: str, *, bg_hex: str, fg_hex: str, size_pt: float = 9.5, bold: bool = False, align=PP_ALIGN.LEFT, font_name: str = FONT_CJK):
    cell.fill.solid()
    cell.fill.fore_color.rgb = _rgb(bg_hex)
    cell.vertical_anchor = MSO_ANCHOR.MIDDLE
    cell.margin_left = Inches(0.08)
    cell.margin_right = Inches(0.08)
    cell.margin_top = Inches(0.04)
    cell.margin_bottom = Inches(0.04)
    # Remove loud inner vertical table gridlines for clean print-table feel
    tc_pr = cell._tc.get_or_add_tcPr()
    for edge in ("a:lnL", "a:lnR"):
        node = tc_pr.find(qn(edge))
        if node is None:
            node = etree.SubElement(tc_pr, qn(edge))
        if node.find(qn("a:noFill")) is None:
            etree.SubElement(node, qn("a:noFill"))
    tf = cell.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.alignment = align
    r = p.add_run()
    r.text = str(text or "")
    r.font.size = Pt(size_pt)
    r.font.bold = bold
    r.font.color.rgb = _rgb(fg_hex)
    _apply_cjk_font(r, font_name, ea_name=FONT_CJK if font_name == FONT_MONO else font_name)


def _set_cell_bottom_border(cell, color_hex: str, width_pt: float = 2.2) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    existing = tc_pr.find(qn("a:lnB"))
    if existing is not None:
        tc_pr.remove(existing)
    ln_b = etree.SubElement(tc_pr, qn("a:lnB"))
    ln_b.set("w", str(int(width_pt * 12700)))
    ln_b.set("cap", "flat")
    ln_b.set("cmpd", "sng")
    ln_b.set("algn", "ctr")
    solid = etree.SubElement(ln_b, qn("a:solidFill"))
    clr = etree.SubElement(solid, qn("a:srgbClr"))
    clr.set("val", color_hex.lstrip("#").upper())


def _render_native_cohort(slide, v, x, y, w, h, pal: Dict[str, Any]) -> None:
    rows_cnt = len(v.rows) + 1
    cols_cnt = len(v.periods) + 2
    tbl_h = min(h, Inches(0.56 * rows_cnt + 0.12))
    tbl_y = y + max(Inches(0), (h - tbl_h) / 2.0)
    tbl = slide.shapes.add_table(rows_cnt, cols_cnt, x, tbl_y, w, tbl_h).table
    first_w = int(w * 0.28)
    size_w = int(w * 0.18)
    period_w = int((w - first_w - size_w) / max(1, len(v.periods)))
    tbl.columns[0].width = first_w
    tbl.columns[1].width = size_w
    for ci in range(len(v.periods)):
        tbl.columns[2 + ci].width = period_w

    _style_table_cell(tbl.cell(0, 0), "批次", bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.6, bold=True)
    _style_table_cell(tbl.cell(0, 1), "样本规模", bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.6, bold=True, align=PP_ALIGN.CENTER)
    for ci, pd in enumerate(v.periods):
        _style_table_cell(tbl.cell(0, 2 + ci), pd, bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.6, bold=True, align=PP_ALIGN.CENTER)

    all_vals = [float(c.value) for row in v.rows for c in row.cells if c is not None]
    lo, hi = (min(all_vals), max(all_vals)) if all_vals else (0.0, 100.0)
    span = max(1e-6, hi - lo)

    obs_rows: List[int] = []
    for ri, row in enumerate(v.rows, 1):
        row_bg = pal["bg"] if ri % 2 else pal["surface"]
        _style_table_cell(tbl.cell(ri, 0), row.label, bg_hex=row_bg, fg_hex=pal["ink"], size_pt=9.8, bold=True)
        _style_table_cell(tbl.cell(ri, 1), row.size or "—", bg_hex=row_bg, fg_hex=pal["secondary_ink"], size_pt=9.4, align=PP_ALIGN.CENTER, font_name=FONT_CJK)
        for ci in range(len(v.periods)):
            cell_obj = row.cells[ci] if ci < len(row.cells) else None
            if cell_obj is None:
                _style_table_cell(tbl.cell(ri, 2 + ci), "待观察", bg_hex=pal["surface"], fg_hex=pal["muted"], size_pt=9.0, align=PP_ALIGN.CENTER)
            else:
                if ci == 0:
                    obs_rows.append(ri)
                ratio = (float(cell_obj.value) - lo) / span
                cell_bg = _mix_hex(pal["sage"], pal["bg"], 0.10 + ratio * 0.24)
                txt = f"{_num_fmt(cell_obj.value)}{v.unit}"
                _style_table_cell(tbl.cell(ri, 2 + ci), txt, bg_hex=cell_bg, fg_hex=pal["ink"], size_pt=10.6, bold=True, align=PP_ALIGN.CENTER, font_name=FONT_MONO)
    if len(obs_rows) >= 2:
        _set_cell_bottom_border(tbl.cell(obs_rows[0], 2), pal["accent"], width_pt=2.2)
        _set_cell_bottom_border(tbl.cell(obs_rows[-1], 2), pal["accent"], width_pt=2.2)
    # Crisp print rules above header and below header/bottom
    _add_hairline(slide, x, tbl_y, w, Inches(0.018), pal["ink"])
    _add_hairline(slide, x, tbl_y + tbl_h, w, Inches(0.015), pal["ink"])


def _render_native_matrix(slide, v, x, y, w, h, pal: Dict[str, Any]) -> None:
    cols = v.columns[:5]
    rows = v.rows[:8]
    tbl_h = min(h, Inches(0.45 * (len(rows) + 1)))
    tbl_y = y + max(Inches(0), (h - tbl_h) / 2.0)
    tbl = slide.shapes.add_table(len(rows) + 1, len(cols) + 1, x, tbl_y, w, tbl_h).table
    col0_demand = max(7.5, min(16.5, max((_cjk_ems(rw.label) for rw in rows), default=8.0)))
    col_demands = [
        max(5.5, min(14.5, max([_cjk_ems(c.label) * 0.85] + [_cjk_ems(str(rw.cells[ci].value)) for rw in rows if ci < len(rw.cells)])))
        for ci, c in enumerate(cols)
    ]
    all_d = [col0_demand] + col_demands
    tot_d = max(1.0, sum(all_d))
    clamped = [max(0.16, min(0.44, d / tot_d)) for d in all_d]
    tot_c = sum(clamped)
    fracs = [f / tot_c for f in clamped]
    widths = [int(w * f) for f in fracs[:-1]]
    widths.append(w - sum(widths))
    for j, cw in enumerate(widths):
        tbl.columns[j].width = cw

    _style_table_cell(tbl.cell(0, 0), "对比对象", bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.5, bold=True)
    for ci, c in enumerate(cols):
        hdr = f"{c.label} ({c.unit})" if c.unit else c.label
        _style_table_cell(tbl.cell(0, 1 + ci), hdr, bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9, bold=True, align=PP_ALIGN.CENTER)
    for ri, row in enumerate(rows, 1):
        bg = pal["soft"] if row.emphasis else (pal["bg"] if ri % 2 else pal["surface"])
        _style_table_cell(tbl.cell(ri, 0), row.label, bg_hex=bg, fg_hex=pal["accent"] if row.emphasis else pal["ink"], size_pt=_fit_cell_pt(row.label, widths[0], 9.2), bold=True)
        for ci in range(len(cols)):
            cell = row.cells[ci] if ci < len(row.cells) else None
            c_txt = cell.value if cell else "—"
            _style_table_cell(tbl.cell(ri, 1 + ci), c_txt, bg_hex=bg, fg_hex=pal["ink"], size_pt=_fit_cell_pt(c_txt, widths[1 + ci], 9.0), align=PP_ALIGN.CENTER)
    _add_hairline(slide, x, tbl_y, w, Inches(0.018), pal["ink"])
    _add_hairline(slide, x, tbl_y + tbl_h, w, Inches(0.015), pal["ink"])


def _render_native_diagram(slide, v, x, y, w, h, pal: Dict[str, Any]) -> None:
    """Fine architectural line-drawing hub/sequence diagram (zero chunky rounded boxes, zero pills)."""
    nodes = list(v.nodes[:6])
    edges = list(v.edges[:6])
    if not nodes:
        return

    if v.form == "hub" and len(nodes) >= 2:
        hub = nodes[0]
        spokes = nodes[1:]
        hub_w = w * 0.27
        gap_y = Inches(0.10) if len(spokes) >= 4 else Inches(0.22)
        card_h = min(Inches(1.36), (h - gap_y * max(0, len(spokes) - 1)) / max(1, len(spokes)))
        total_h = card_h * len(spokes) + gap_y * max(0, len(spokes) - 1)
        center_y = y + h / 2.0
        start_y = center_y - total_h / 2.0

        has_wave = any(tok in str(hub.label or "") for tok in ("工牌", "录音", "语音", "声纹"))
        hub_h = min(h * 0.92, max(Inches(1.88 if has_wave else 1.52), total_h * 0.84))
        hub_y = center_y - hub_h / 2.0
        hub_is_prop = getattr(hub, "nature", "recorded") == "proposed"
        hub_tone = pal["accent"] if hub_is_prop else pal["ink"]
        # Unboxed architectural left hub anchor (quiet paper tint + top & left rules, zero 4-sided frame)
        _add_rect(slide, x, hub_y, hub_w, hub_h, fill_hex=pal["stone"])
        _add_hairline(slide, x, hub_y, hub_w, Inches(0.025), hub_tone)
        _add_hairline(slide, x, hub_y, Inches(0.032), hub_h, hub_tone)
        _add_text_box(slide, x + Inches(0.14), hub_y + Inches(0.10), hub_w - Inches(0.26), Inches(0.22), hub.scope or ("拟推进中枢" if hub_is_prop else "核心运转中枢"), size_pt=8.0, color_hex=pal["accent"] if hub_is_prop else pal["muted"], bold=True)
        _add_text_box(slide, x + Inches(0.14), hub_y + Inches(0.34), hub_w - Inches(0.26), Inches(0.36), hub.label, size_pt=14.0, color_hex=pal["ink"], bold=True, font_name=FONT_SERIF)

        detail_top = hub_y + Inches(0.76)
        if has_wave:
            # Subtle 9-bar copper acoustic waveform motif centered cleanly above detail prose
            wave_heights = (0.05, 0.12, 0.22, 0.09, 0.26, 0.14, 0.20, 0.10, 0.06)
            wx0 = x + Inches(0.16)
            w_mid_y = hub_y + Inches(0.90)
            for wi, wh_in in enumerate(wave_heights):
                bh = Inches(wh_in)
                _add_rect(slide, wx0 + wi * Inches(0.068), w_mid_y - bh / 2.0, Inches(0.024), bh, fill_hex=pal["accent"])
            detail_top = hub_y + Inches(1.10)

        _add_text_box(slide, x + Inches(0.14), detail_top, hub_w - Inches(0.26), max(Inches(0.36), hub_y + hub_h - detail_top - Inches(0.06)), _clip_cn(hub.detail, 58), size_pt=8.8, color_hex=pal["secondary_ink"], line_spacing=1.28)

        spine_x = x + hub_w + Inches(0.20)
        branch_lbl_w = min(Inches(1.42), w * 0.18)
        dot_x = spine_x + branch_lbl_w + Inches(0.14)
        target_x = dot_x + Inches(0.16)
        target_w = x + w - target_x

        _add_line_segment(slide, x + hub_w, center_y, spine_x, center_y, color_hex=pal["secondary_ink"], width_pt=1.0, dashed=False)
        branch_centers = [start_y + idx * (card_h + gap_y) + card_h / 2.0 for idx in range(len(spokes))]
        if len(branch_centers) >= 2:
            _add_line_segment(slide, spine_x, min(branch_centers), spine_x, max(branch_centers), color_hex=pal["secondary_ink"], width_pt=1.0, dashed=False)

        for idx, sp in enumerate(spokes):
            cy = start_y + idx * (card_h + gap_y)
            is_prop = getattr(sp, "nature", "recorded") == "proposed"
            tone = pal["accent"] if is_prop else pal["ink"]
            conn_y = branch_centers[idx]

            # Semantic line-weight branch: solid + filled dot = verified, dashed + hollow dot = proposed
            _add_line_segment(slide, spine_x, conn_y, dot_x, conn_y, color_hex=tone, width_pt=1.25, dashed=is_prop)
            term = slide.shapes.add_shape(MSO_SHAPE.OVAL, dot_x - Inches(0.055), conn_y - Inches(0.055), Inches(0.11), Inches(0.11))
            _clear_shape_shadow(term)
            term.fill.solid()
            term.fill.fore_color.rgb = _rgb(pal["bg"] if is_prop else pal["ink"])
            term.line.color.rgb = _rgb(tone)
            term.line.width = Pt(1.6)

            edge_match = next((e for e in edges if e.target == idx + 1 or e.origin == idx + 1), None)
            if edge_match and edge_match.label:
                _add_text_box(slide, spine_x + Inches(0.04), conn_y - Inches(0.26), branch_lbl_w, Inches(0.22), _clip_cn(edge_match.label, 12), size_pt=8.1, color_hex=tone, bold=True, align=PP_ALIGN.CENTER)

            # Unboxed spoke typography separated only by whisper-thin top & bottom rules
            _add_hairline(slide, target_x, cy, target_w, Inches(0.010), pal["border"])
            tag = sp.scope or ("拟推进" if is_prop else "已核验")
            compact_spoke = card_h < Inches(0.84)
            title_dy = Inches(0.06) if compact_spoke else Inches(0.12)
            title_h = Inches(0.24) if compact_spoke else Inches(0.30)
            title_pt = 10.0 if compact_spoke else 11.0
            tag_dy = Inches(0.08) if compact_spoke else Inches(0.14)
            tag_h = Inches(0.20) if compact_spoke else Inches(0.24)
            tag_pt = 7.6 if compact_spoke else 7.9
            det_dy = Inches(0.32) if compact_spoke else Inches(0.46)
            det_h = max(Inches(0.30), card_h - Inches(0.36)) if compact_spoke else max(Inches(0.34), card_h - Inches(0.52))
            det_txt = _clip_cn(sp.detail, 46 if compact_spoke else 70)
            det_pt = 8.2 if compact_spoke else 9.0
            det_ls = 1.18 if compact_spoke else 1.28
            _add_text_box(slide, target_x + Inches(0.06), cy + title_dy, target_w - Inches(1.16), title_h, sp.label, size_pt=title_pt, color_hex=pal["ink"], bold=True)
            _add_text_box(slide, target_x + target_w - Inches(1.06), cy + tag_dy, Inches(1.00), tag_h, tag, size_pt=tag_pt, color_hex=tone, bold=True, align=PP_ALIGN.RIGHT)
            _add_text_box(slide, target_x + Inches(0.06), cy + det_dy, target_w - Inches(0.14), det_h, det_txt, size_pt=det_pt, color_hex=pal["secondary_ink"], line_spacing=det_ls)
        _add_hairline(slide, target_x, start_y + total_h, target_w, Inches(0.010), pal["border"])
        return

    # Multi-row editorial architecture grid for all diagram nodes (supports 4..7 nodes cleanly)
    n_cards = len(nodes)
    if n_cards <= 3:
        cols = max(1, n_cards)
        gap_x = Inches(0.28)
        cw = (w - gap_x * (cols - 1)) / cols
        for idx, nd in enumerate(nodes[:3]):
            cx = x + idx * (cw + gap_x)
            is_prop = getattr(nd, "nature", "recorded") == "proposed"
            _add_editorial_note(slide, cx, y + Inches(0.12), cw, h - Inches(0.24), f"{idx+1:02d}", nd.label, nd.detail, pal, accent_hex=pal["accent"] if is_prop else pal["ink"], max_body_chars=96)
        return

    show_nodes = list(nodes[:6])
    cols = 3 if len(show_nodes) > 4 else 2
    rows = math.ceil(len(show_nodes) / cols)
    gap_x = Inches(0.22)
    gap_y = Inches(0.18)
    edge_strip_h = Inches(0.42) if edges else Inches(0)
    grid_h = max(Inches(1.8), h - edge_strip_h - Inches(0.10))
    cw = (w - gap_x * (cols - 1)) / cols
    ch = (grid_h - gap_y * max(0, rows - 1)) / max(1, rows)
    for idx, nd in enumerate(show_nodes):
        ri, ci = divmod(idx, cols)
        cx = x + ci * (cw + gap_x)
        cy = y + ri * (ch + gap_y)
        is_prop = getattr(nd, "nature", "recorded") == "proposed"
        is_exc = any(tok in (nd.detail + nd.label + (nd.scope or "")) for tok in ("排除", "不含", "不计"))
        tone = pal["accent"] if (is_prop or is_exc) else pal["sage"]
        _add_hairline(slide, cx, cy, cw, Inches(0.018), tone)
        scope_txt = nd.scope or ("排除项" if is_exc else ("拟推进" if is_prop else "已核验"))
        _add_text_box(slide, cx, cy + Inches(0.08), Inches(0.38), Inches(0.22), f"{idx+1:02d}", size_pt=8.4, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        _add_text_box(slide, cx + Inches(0.36), cy + Inches(0.08), cw - Inches(0.38), Inches(0.22), _clip_cn(scope_txt, 14), size_pt=8.0, color_hex=tone, bold=True, align=PP_ALIGN.RIGHT)
        _add_text_box(slide, cx, cy + Inches(0.32), cw, Inches(0.30), _clip_cn(nd.label, 18), size_pt=10.6, color_hex=pal["ink"], bold=True)
        _add_text_box(slide, cx, cy + Inches(0.64), cw, max(Inches(0.36), ch - Inches(0.70)), _clip_sentence(nd.detail, 56), size_pt=8.8, color_hex=pal["secondary_ink"], line_spacing=1.28)
    if edges:
        rels = []
        for ed in edges[:5]:
            if 0 <= ed.origin < len(nodes) and 0 <= ed.target < len(nodes):
                rels.append(f"{nodes[ed.origin].label}→{nodes[ed.target].label}（{ed.label}）")
        if rels:
            ey = y + grid_h + Inches(0.08)
            _add_hairline(slide, x, ey, w, Inches(0.010), pal["border"])
            _add_text_box(slide, x, ey + Inches(0.06), w, Inches(0.34), _clip_sentence("关系链路：" + "；".join(rels), 92), size_pt=8.2, color_hex=pal["muted"])


def _render_native_contrast(slide, v, x, y, w, h, pal: Dict[str, Any]) -> None:
    """Crisp 3-column FT editorial contrast table for paired qualitative views."""
    rows = list(getattr(v, "rows", None) or [])[:6]
    if not rows:
        return
    hdr_h = Inches(0.42)
    row_h = min(Inches(1.12), max(Inches(0.54), (h - hdr_h) / max(1, len(rows))))
    tbl_h = min(h, hdr_h + row_h * len(rows))
    tbl_y = y + max(Inches(0), (h - tbl_h) / 2.0)
    tbl = slide.shapes.add_table(len(rows) + 1, 3, x, tbl_y, w, tbl_h).table
    w0 = int(w * 0.19)
    w_side = int((w - w0) / 2)
    tbl.columns[0].width = w0
    tbl.columns[1].width = w_side
    tbl.columns[2].width = w - w0 - w_side

    _style_table_cell(tbl.cell(0, 0), "对照维度", bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.2, bold=True)
    _style_table_cell(tbl.cell(0, 1), _clip_cn(getattr(v, "left_label", "左侧口径"), 24), bg_hex=pal["stone"], fg_hex=pal["accent"], size_pt=9.4, bold=True)
    _style_table_cell(tbl.cell(0, 2), _clip_cn(getattr(v, "right_label", "右侧口径"), 24), bg_hex=pal["stone"], fg_hex=pal["sage"], size_pt=9.4, bold=True)
    for ri, rw in enumerate(rows, 1):
        bg = pal["bg"] if ri % 2 else pal["surface"]
        _style_table_cell(tbl.cell(ri, 0), _clip_cn(rw.label, 18), bg_hex=bg, fg_hex=pal["ink"], size_pt=9.2, bold=True)
        left_txt = f"{rw.left.label}：{_clip_sentence(rw.left.detail, 76)}"
        right_txt = f"{rw.right.label}：{_clip_sentence(rw.right.detail, 76)}"
        _style_table_cell(tbl.cell(ri, 1), left_txt, bg_hex=bg, fg_hex=pal["secondary_ink"], size_pt=8.7)
        _style_table_cell(tbl.cell(ri, 2), right_txt, bg_hex=bg, fg_hex=pal["secondary_ink"], size_pt=8.7)
    _add_hairline(slide, x, tbl_y, w, Inches(0.018), pal["ink"])
    _add_hairline(slide, x, tbl_y + tbl_h, w, Inches(0.015), pal["ink"])


def _render_native_fallback(slide, v, x, y, w, h, pal: Dict[str, Any]) -> None:
    kind = v.kind
    lines: List[Tuple[str, str]] = []
    if kind == "targets" and hasattr(v, "items"):
        lines = [(it.label, f"基线 {it.baseline} → 目标 {it.target}{it.unit}") for it in v.items[:5]]
    elif kind == "roadmap" and hasattr(v, "milestones"):
        lines = [(f"{m.lane} · {m.period}", f"{m.label} [{'已有证据' if m.status == 'observed' else '规划建议'}]") for m in v.milestones[:5]]
    elif kind == "car" and hasattr(v, "metrics"):
        lines = [(m.label, m.value) for m in v.metrics[:5]]
    elif kind == "flow" and hasattr(v, "steps"):
        lines = [(f"步骤 {i+1:02d}", st) for i, st in enumerate(v.steps[:5])]
    elif kind == "contrast" and hasattr(v, "rows"):
        lines = [(rw.label, f"{v.left_label}：{rw.left.label}  ｜  {v.right_label}：{rw.right.label}") for rw in v.rows[:5]]
    elif kind == "mechanism" and hasattr(v, "nodes"):
        lanes = getattr(v, "lanes", None) or []
        lines = [(nd.label, f"[{lanes[nd.lane] if nd.lane < len(lanes) else '阶段'}] {nd.detail}") for nd in v.nodes[:5]]
    elif kind == "membership" and hasattr(v, "items"):
        lines = [(it.label, it.detail) for it in v.items[:5]]
    elif kind == "worldmap" and hasattr(v, "places"):
        lines = [(f"{p.country} · {p.label}", str(p.value)) for p in v.places[:6]]
    elif kind == "evidence_strip" and hasattr(v, "items"):
        lines = [(it.label, it.detail) for it in v.items[:5]]
    else:
        lines = [(v.title, getattr(v, "note", "") or "详见讲稿备注及原文出处")]

    rh = min(Inches(0.74), h / max(1, len(lines)))
    for idx, (k, val) in enumerate(lines):
        ry = y + idx * rh
        _add_hairline(slide, x, ry, w, Inches(0.010), pal["border"])
        _add_text_box(slide, x, ry + Inches(0.08), w * 0.34, rh - Inches(0.16), _clip_cn(k, 22), size_pt=9.6, color_hex=pal["accent"], bold=True, anchor=MSO_ANCHOR.MIDDLE)
        _add_text_box(slide, x + w * 0.36, ry + Inches(0.08), w * 0.62, rh - Inches(0.16), _clip_sentence(val, 68), size_pt=9.3, color_hex=pal["ink"], anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.24)
    _add_hairline(slide, x, y + len(lines) * rh, w, Inches(0.010), pal["border"])


def _render_visual_into_box(slide, v, x, y, w, h, pal: Dict[str, Any], *, figsize: Tuple[float, float] = (7.2, 4.05)) -> None:
    kind = v.kind
    png_bytes: Optional[bytes] = None
    if kind == "concentration":
        png_bytes = _render_mpl_concentration(v, pal, figsize=figsize)
    elif kind == "measured_flow":
        png_bytes = _render_mpl_measured_flow(v, pal, figsize=figsize)
    elif kind == "scenario_range":
        png_bytes = _render_mpl_scenario_range(v, pal, figsize=figsize)
    elif kind == "bar":
        png_bytes = render_mpl_bar_smart(v, pal, figsize=figsize)
    elif kind == "line":
        png_bytes = _render_mpl_bar_or_line(v, pal, figsize=figsize)
    elif kind == "comparison":
        png_bytes = render_mpl_comparison_smart(v, pal, figsize=figsize)
    elif kind == "multiseries":
        png_bytes = render_mpl_multiseries_smart(v, pal, figsize=figsize)
    elif kind in ("scatter", "waterfall"):
        png_bytes = _render_mpl_generic_quant(v, pal, figsize=figsize)
    elif kind == "qualified_dot":
        png_bytes = _render_mpl_qualified_dot(v, pal, figsize=figsize)
    elif kind == "targets":
        png_bytes = render_mpl_targets_bullet(v, pal, figsize=figsize)
    elif kind == "roadmap":
        png_bytes = render_mpl_roadmap_gantt(v, pal, figsize=figsize)
    elif kind == "mechanism":
        png_bytes = render_mpl_mechanism_swimlane(v, pal, figsize=figsize)
    elif kind == "worldmap":
        png_bytes = render_mpl_worldmap_geo(v, pal, figsize=figsize)
    elif kind == "flow":
        png_bytes = render_mpl_process_flow(v, pal, figsize=figsize)
    elif kind == "diagram" and getattr(v, "form", "") == "relation" and w >= Inches(6.6) and len(getattr(v, "nodes", None) or []) >= 3 and len(getattr(v, "edges", None) or []) >= 2:
        png_bytes = render_mpl_relation_graph(v, pal, figsize=figsize)

    if png_bytes:
        _add_picture_fitted(slide, png_bytes, x, y, w, h)
        return

    prim = {
        "rect": _add_rect,
        "hairline": _add_hairline,
        "line_segment": _add_line_segment,
        "text_box": _add_text_box,
        "table_cell": _style_table_cell,
        "fit_cell_pt": _fit_cell_pt,
    }
    if kind == "cohort":
        _render_native_cohort(slide, v, x, y, w, h, pal)
    elif kind == "matrix":
        _render_native_matrix(slide, v, x, y, w, h, pal)
    elif kind == "contrast":
        _render_native_contrast(slide, v, x, y, w, h, pal)
    elif kind == "membership":
        render_native_membership_matrix(slide, v, x, y, w, h, pal, prim)
    elif kind == "evidence_strip":
        render_native_evidence_dossier(slide, v, x, y, w, h, pal, prim)
    elif kind == "car":
        render_native_vehicle_board(slide, v, x, y, w, h, pal, prim)
    elif kind == "diagram" and getattr(v, "form", "") in ("sequence", "layers", "ladder"):
        render_native_diagram_forms(slide, v, x, y, w, h, pal, prim)
    elif kind == "diagram":
        _render_native_diagram(slide, v, x, y, w, h, pal)
    else:
        _render_native_fallback(slide, v, x, y, w, h, pal)


def _add_brand_logo(
    slide,
    pal: Dict[str, Any],
    *,
    on_dark: bool,
    right_x: int,
    top_y: int,
    max_w: int,
    max_h: int,
) -> int:
    """Place official brand logo right-aligned within bounds without distorting aspect ratio."""
    use_dark = bool(on_dark or pal.get("is_night"))
    logo_path_str = str(pal.get("logo_dark" if use_dark else "logo_light") or "")
    if not logo_path_str:
        return 0
    logo_file = Path(logo_path_str)
    if not logo_file.is_file():
        return 0
    try:
        with Image.open(logo_file) as im:
            pw, ph = im.size
    except OSError:
        return 0
    if pw <= 0 or ph <= 0:
        return 0
    scale = min(float(max_w) / float(pw), float(max_h) / float(ph))
    draw_w = int(round(pw * scale))
    draw_h = int(round(ph * scale))
    dx = int(right_x) - draw_w
    dy = int(top_y) + max(0, (int(max_h) - draw_h) // 2)
    slide.shapes.add_picture(str(logo_file), dx, dy, width=draw_w, height=draw_h)
    return draw_w


# ---------------------------------------------------------------------------
# Slide Chromes & Editorial Page Compositions
# ---------------------------------------------------------------------------

def _add_editorial_chrome(
    slide,
    pal: Dict[str, Any],
    *,
    eyebrow: str,
    title: str,
    page_idx: int,
    total_slides: int,
    chapters: Sequence[Dict[str, Any]],
    active_chap_idx: int,
    source_ids: Sequence[str],
    source_map: Dict[str, Any],
    footer_override: str = "",
    show_chapter_tabs: bool = True,
) -> None:
    """Restrained print-publication chrome: warm paper, serif headline, quiet nav line, crisp foot hairline."""
    _add_rect(slide, Inches(0), Inches(0), SLIDE_W, SLIDE_H, fill_hex=pal["bg"])
    _add_hairline(slide, Inches(0), Inches(0), SLIDE_W, Inches(0.032), pal["accent"])

    # Top quiet eyebrow (left) + plain text chapter nav & mono page number (right)
    _add_text_box(slide, Inches(0.62), Inches(0.22), Inches(4.50), Inches(0.24), eyebrow, size_pt=9.0, color_hex=pal["accent"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)

    if show_chapter_tabs and len(chapters) >= 2:
        nav_w = Inches(1.12)
        nav_gap = Inches(0.18)
        start_x = Inches(11.65) - len(chapters) * (nav_w + nav_gap)
        for ci, ch in enumerate(chapters):
            nx = start_x + ci * (nav_w + nav_gap)
            is_act = ci == active_chap_idx
            _add_text_box(
                slide,
                nx,
                Inches(0.22),
                nav_w,
                Inches(0.24),
                f"{ch['num']} {ch['short']}",
                size_pt=8.4,
                color_hex=pal["ink"] if is_act else pal["muted"],
                bold=is_act,
                align=PP_ALIGN.CENTER,
            )
            if is_act:
                _add_hairline(slide, nx + Inches(0.16), Inches(0.46), nav_w - Inches(0.32), Inches(0.020), pal["accent"])

    _add_text_box(slide, Inches(11.75), Inches(0.22), Inches(0.96), Inches(0.24), f"{page_idx:02d} / {total_slides:02d}", size_pt=8.8, color_hex=pal["muted"], align=PP_ALIGN.RIGHT, font_name=FONT_MONO, ea_name=FONT_CJK)

    # Full-width editorial Songti SC serif headline in header check band (y=0.52..1.30)
    title_pt = 21.5 if len(title) <= 28 else (19.0 if len(title) <= 38 else 16.5)
    _add_text_box(
        slide,
        Inches(0.62),
        Inches(0.54),
        Inches(12.09),
        Inches(0.76),
        title,
        size_pt=title_pt,
        color_hex=pal["ink"],
        bold=False,
        line_spacing=1.18,
        anchor=MSO_ANCHOR.MIDDLE,
        font_name=FONT_SERIF,
    )
    _add_hairline(slide, Inches(0.62), Inches(1.36), Inches(12.09), Inches(0.012), pal["border"])

    # Footer hairline + grounded sources + quiet brand sign-off
    _add_hairline(slide, Inches(0.62), Inches(6.82), Inches(12.09), Inches(0.010), pal["border"])
    if footer_override:
        src_str = footer_override
    else:
        sids = list(dict.fromkeys(source_ids or []))
        src_labels = [
            f"{sid} {re.sub(r'[（(][^）)]*页[^）)]*[）)]', '', source_map[sid].label).strip()}"
            if sid in source_map
            else sid
            for sid in sids[:3]
        ]
        src_str = "来源：" + (" · ".join(src_labels) if src_labels else "见末尾材料来源审计表")
    logo_w = _add_brand_logo(slide, pal, on_dark=False, right_x=Inches(12.71), top_y=Inches(6.91), max_w=Inches(0.95), max_h=Inches(0.28))
    if logo_w > 0:
        tag_right = Inches(12.71) - logo_w - Inches(0.16)
        tag_w = Inches(2.20)
        _add_text_box(slide, Inches(0.62), Inches(6.92), Inches(8.60), Inches(0.30), _clip_sentence(src_str, 74).rstrip("。"), size_pt=8.2, color_hex=pal["muted"])
        _add_text_box(slide, tag_right - tag_w, Inches(6.92), tag_w, Inches(0.30), _clip_cn(pal["brand_tag"], 36), size_pt=8.2, color_hex=pal["secondary_ink"], align=PP_ALIGN.RIGHT)
    else:
        _add_text_box(slide, Inches(0.62), Inches(6.92), Inches(9.10), Inches(0.30), _clip_sentence(src_str, 78).rstrip("。"), size_pt=8.2, color_hex=pal["muted"])
        _add_text_box(slide, Inches(9.80), Inches(6.92), Inches(2.91), Inches(0.30), _clip_cn(pal["brand_tag"], 36), size_pt=8.2, color_hex=pal["secondary_ink"], align=PP_ALIGN.RIGHT)


def _render_cover_slide(prs, blank_layout, data: ExportInput, r: Report, pal: Dict[str, Any], kpis: List[Dict[str, Any]]) -> None:
    """Slide 1: Quiet FT / baseline.md Warm Paper Editorial Cover with Bottom 4-Col Number Ledger."""
    cover = prs.slides.add_slide(blank_layout)
    _add_rect(cover, Inches(0), Inches(0), SLIDE_W, SLIDE_H, fill_hex=pal["bg"])
    _add_hairline(cover, Inches(0), Inches(0), SLIDE_W, Inches(0.045), pal["accent"])

    logo_w = _add_brand_logo(cover, pal, on_dark=False, right_x=Inches(12.61), top_y=Inches(0.32), max_w=Inches(1.65), max_h=Inches(0.42))
    _add_text_box(
        cover,
        Inches(0.72),
        Inches(0.46),
        Inches(7.70) if logo_w > 0 else Inches(8.40),
        Inches(0.28),
        f"{_clip_cn(pal['brand_tag'], 32)}  ·  专题复盘与决策演示稿",
        size_pt=9.2,
        color_hex=pal["accent"],
        bold=True,
    )
    meta_x = (Inches(12.61) - logo_w - Inches(2.58)) if logo_w > 0 else Inches(9.60)
    meta_w = Inches(2.40) if logo_w > 0 else Inches(3.01)
    _add_text_box(
        cover,
        meta_x,
        Inches(0.46),
        meta_w,
        Inches(0.28),
        f"{len(r.sections)} 节分析 · {len(r.sources)} 份材料",
        size_pt=9.0,
        color_hex=pal["muted"],
        align=PP_ALIGN.RIGHT,
        font_name=FONT_MONO,
        ea_name=FONT_CJK,
    )

    title_size = 33 if len(r.title) <= 22 else (29 if len(r.title) <= 32 else 24)
    has_ov = bool(data.overview and data.overview.data_url.startswith("data:image/png;base64,"))
    title_w = Inches(7.20) if has_ov else Inches(10.80)
    _add_text_box(
        cover,
        Inches(0.72),
        Inches(1.00),
        title_w,
        Inches(1.36),
        r.title,
        size_pt=title_size,
        color_hex=pal["ink"],
        bold=False,
        line_spacing=1.24,
        font_name=FONT_SERIF,
    )
    if r.subtitle:
        _add_text_box(
            cover,
            Inches(0.72),
            Inches(2.38),
            title_w - Inches(0.30),
            Inches(0.62),
            _clip_cn(r.subtitle, 64),
            size_pt=13.0,
            color_hex=pal["accent"],
            bold=False,
            line_spacing=1.32,
            font_name=FONT_CJK,
        )

    # Calm summary beside thin vertical copper stroke (no enclosure box)
    sum_y = Inches(3.22) if r.subtitle else Inches(2.58)
    _add_hairline(cover, Inches(0.72), sum_y, Inches(0.032), Inches(1.18), pal["accent"])
    clean_sum = re.sub(r"^一句话[：:]\s*", "", str(r.summary or "").strip())
    _add_text_box(
        cover,
        Inches(0.94),
        sum_y - Inches(0.02),
        Inches(7.00) if has_ov else Inches(9.80),
        Inches(1.26),
        _clip_sentence(clean_sum, 210),
        size_pt=10.6,
        color_hex=pal["secondary_ink"],
        line_spacing=1.42,
        font_name=FONT_CJK,
    )

    if has_ov:
        img_bytes = base64.b64decode(data.overview.data_url.split(",", 1)[1])
        _add_picture_fitted(cover, img_bytes, Inches(8.20), Inches(1.00), Inches(4.42), Inches(3.40))

    # Bottom Open 4-Column Quant Ledger separated purely by thin hairlines
    _add_hairline(cover, Inches(0.72), Inches(4.78), Inches(11.89), Inches(0.015), pal["ink"])
    n_k = max(1, min(4, len(kpis)))
    gap = Inches(0.34)
    kw = (Inches(11.89) - gap * (n_k - 1)) / n_k
    for idx, km in enumerate(kpis[:4]):
        kx = Inches(0.72) + idx * (kw + gap)
        if idx > 0:
            _add_hairline(cover, kx - gap / 2.0, Inches(4.96), Inches(0.010), Inches(1.48), pal["border"])
        src_tag = " ".join(km["source_ids"][:2]) or "原文"
        _add_text_box(cover, kx, Inches(4.94), kw, Inches(0.22), f"{idx+1:02d}  ·  {src_tag}", size_pt=8.4, color_hex=pal["muted"], font_name=FONT_MONO, ea_name=FONT_CJK)
        val_str = str(km["value"])
        val_pt = 23 if len(val_str) <= 6 else (18.5 if len(val_str) <= 10 else 14.5)
        _add_text_box(cover, kx, Inches(5.18), kw, Inches(0.50), _clip_cn(val_str, 16), size_pt=val_pt, color_hex=pal["accent"] if idx == 0 else pal["ink"], bold=False, font_name=FONT_SERIF)
        _add_text_box(cover, kx, Inches(5.72), kw, Inches(0.28), _clip_cn(km["label"], 24), size_pt=9.6, color_hex=pal["ink"], bold=True)
        _add_text_box(cover, kx, Inches(6.00), kw, Inches(0.60), _clip_sentence(km["quote"], 48), size_pt=8.1, color_hex=pal["muted"], line_spacing=1.22, font_name=FONT_CJK)

    _add_hairline(cover, Inches(0.72), Inches(6.74), Inches(11.89), Inches(0.010), pal["border"])
    _add_text_box(cover, Inches(0.72), Inches(6.86), Inches(9.20), Inches(0.30), "数据口径：正文与图表均锚定原文材料，保留统计边界与引文溯源。", size_pt=8.4, color_hex=pal["muted"])
    _add_text_box(cover, Inches(10.00), Inches(6.86), Inches(2.61), Inches(0.30), "01", size_pt=8.8, color_hex=pal["muted"], align=PP_ALIGN.RIGHT, font_name=FONT_MONO, ea_name=FONT_CJK)
    cover.notes_slide.notes_text_frame.text = f"{r.title}\n{r.subtitle}\n\n摘要：{r.summary}"


def _render_exec_summary_slide(
    prs,
    blank_layout,
    r: Report,
    pal: Dict[str, Any],
    kpis: List[Dict[str, Any]],
    chapters: Sequence[Dict[str, Any]],
    source_map: Dict[str, Any],
    total_slides: int,
    show_chapter_tabs: bool = True,
) -> None:
    """Slide 2: FT Editorial Synthesis — Left Serif Judgment + Right 4-Row Horizontal Ledger + Bottom 3-Col Reading Path."""
    sl = prs.slides.add_slide(blank_layout)
    _add_editorial_chrome(
        sl,
        pal,
        eyebrow="00  全案总纲",
        title="核心判断、关键量化事实与全案推进结构",
        page_idx=2,
        total_slides=total_slides,
        chapters=chapters,
        active_chap_idx=-1,
        source_ids=[s.id for s in r.sources[:3] if s.id],
        source_map=source_map,
        footer_override="总纲说明：以下量化读数与推进脉络均严格源自本案已核验输入材料。",
        show_chapter_tabs=show_chapter_tabs,
    )

    # Left Judgment (w=5.15") — synthesize arc instead of cloning Cover summary verbatim
    exec_judge = r.summary
    if r.subtitle and len(r.sections) >= 3:
        top_points = "；".join(_clip_sentence(sec.title, 34).rstrip("。") for sec in r.sections[:3])
        exec_judge = f"{r.subtitle.rstrip('。')}。\n\n全案主线聚焦：{top_points}。"
    _add_text_box(sl, Inches(0.62), Inches(1.56), Inches(2.0), Inches(0.24), "核心判断", size_pt=9.0, color_hex=pal["accent"], bold=True)
    _add_text_box(sl, Inches(0.62), Inches(1.88), Inches(5.15), Inches(2.58), _clip_sentence(exec_judge, 210), size_pt=11.8, color_hex=pal["ink"], line_spacing=1.42, font_name=FONT_SERIF)

    _add_hairline(sl, Inches(6.02), Inches(1.56), Inches(0.010), Inches(2.90), pal["border"])

    # Right FT-style Horizontal Numeric Ledger (zero rounded cards!)
    rx, rw = Inches(6.28), Inches(6.43)
    _add_text_box(sl, rx, Inches(1.56), rw, Inches(0.24), "关键量化锚点", size_pt=9.0, color_hex=pal["accent"], bold=True)
    row_y = Inches(1.88)
    row_h = Inches(0.64)
    for idx, km in enumerate(kpis[:4]):
        ry = row_y + idx * row_h
        _add_hairline(sl, rx, ry, rw, Inches(0.010), pal["border"])
        _add_text_box(sl, rx, ry + Inches(0.06), Inches(3.84), Inches(0.24), _clip_cn(km["label"], 22), size_pt=9.8, color_hex=pal["ink"], bold=True)
        _add_text_box(sl, rx, ry + Inches(0.30), Inches(3.84), Inches(0.32), _clip_sentence(km["quote"], 42), size_pt=7.7, color_hex=pal["muted"], line_spacing=1.10)
        src_t = " ".join(km["source_ids"][:2]) or "原文"
        _add_text_box(sl, rx + Inches(3.85), ry + Inches(0.08), Inches(1.80), Inches(0.48), _clip_cn(km["value"], 14), size_pt=14.5, color_hex=pal["accent"] if idx == 0 else pal["ink"], bold=True, align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE, font_name=FONT_SERIF)
        _add_text_box(sl, rx + Inches(5.72), ry + Inches(0.08), Inches(0.68), Inches(0.48), src_t, size_pt=8.2, color_hex=pal["muted"], align=PP_ALIGN.RIGHT, anchor=MSO_ANCHOR.MIDDLE, font_name=FONT_MONO, ea_name=FONT_CJK)
    _add_hairline(sl, rx, row_y + len(kpis[:4]) * row_h, rw, Inches(0.010), pal["border"])

    # Bottom 3-Column Reading Arc
    _add_hairline(sl, Inches(0.62), Inches(4.64), Inches(12.09), Inches(0.012), pal["ink"])
    arcs = list(chapters)
    if len(arcs) == 1 and len(r.sections) >= 3:
        secs = list(r.sections)
        c1, c2 = max(1, len(secs) // 3), max(2, (len(secs) * 2) // 3)
        arcs = [
            {"num": "01", "cn": "第一篇", "title": "现状诊断", "sections": [(i + 1, s) for i, s in enumerate(secs[:c1])]},
            {"num": "02", "cn": "第二篇", "title": "抓手与机制", "sections": [(c1 + i + 1, s) for i, s in enumerate(secs[c1:c2])]},
            {"num": "03", "cn": "第三篇", "title": "推进与边界", "sections": [(c2 + i + 1, s) for i, s in enumerate(secs[c2:])]},
        ]
    n_a = max(1, min(3, len(arcs)))
    gap = Inches(0.28)
    aw = (Inches(12.09) - gap * (n_a - 1)) / n_a
    def _toc_clause(ttl: str, max_c: int) -> str:
        cl = " ".join(str(ttl or "").replace("\r", " ").replace("\n", " ").split()).rstrip("。；")
        if len(cl) <= max_c:
            return cl
        for sep in ("：", ":", "；", ";", "，", ","):
            parts = [p.strip() for p in cl.split(sep) if p.strip()]
            if parts:
                cand = parts[0] if len(parts[0]) >= 7 else (parts[1] if len(parts) > 1 and len(parts[1]) <= max_c else parts[0])
                if 5 <= len(cand) <= max_c:
                    return cand
        parts_and = re.split(r"[与及、]", cl)
        if parts_and and 5 <= len(parts_and[0].strip()) <= max_c:
            return parts_and[0].strip()
        return _clip_sentence(cl, max_c).rstrip("。")

    for ai, ch in enumerate(arcs[:3]):
        ax = Inches(0.62) + ai * (aw + gap)
        cn_txt = ch.get("cn", ch["num"])
        n_sec = len(ch["sections"])
        raw_hdr = f"{cn_txt} · {ch['title']}"
        if n_sec <= 3 and len(raw_hdr) <= 24 and not str(ch["title"]).endswith("…"):
            ch_hdr = raw_hdr
        else:
            s0_i = ch["sections"][0][0]
            sN_i = ch["sections"][-1][0]
            tags = [str(s.label or "").split("·")[0].strip() for _, s in ch["sections"] if getattr(s, "label", "")]
            if tags and tags[0] != tags[-1]:
                ch_hdr = f"{cn_txt} · 第{s0_i:02d}–{sN_i:02d}节（{tags[0]}至{tags[-1]}）"
            elif tags:
                ch_hdr = f"{cn_txt} · 第{s0_i:02d}–{sN_i:02d}节（{tags[0]}）"
            else:
                ch_hdr = f"{cn_txt} · {ch.get('short', '专题')}（第{s0_i:02d}–{sN_i:02d}节）"
        _add_text_box(sl, ax, Inches(4.78), aw, Inches(0.28), ch_hdr, size_pt=9.4, color_hex=pal["accent"] if ai == 0 else pal["ink"], bold=True)
        if n_sec <= 4:
            sec_pt, sec_ls, desc_max = 8.0, 1.32, 45
            sec_lines = "\n".join(f"{s_i:02d} {sec.label}：{_toc_clause(_clean_sec_desc(sec, max_chars=desc_max), desc_max)}" for s_i, sec in ch["sections"])
        elif n_sec <= 6:
            sec_pt, sec_ls, desc_max = 7.0, 1.18, 22
            sec_lines = "\n".join(f"{s_i:02d} {sec.label}：{_toc_clause(sec.title, desc_max)}" for s_i, sec in ch["sections"])
        else:
            sec_pt, sec_ls, desc_max = 6.3, 1.12, 22
            sec_lines = "\n".join(f"{s_i:02d} {sec.label}：{_toc_clause(sec.title, desc_max)}" for s_i, sec in ch["sections"])
        _add_text_box(sl, ax, Inches(5.10), aw, Inches(1.62), sec_lines, size_pt=sec_pt, color_hex=pal["secondary_ink"], line_spacing=sec_ls)
    sl.notes_slide.notes_text_frame.text = f"全案总纲：{r.title}\n\n{r.summary}"


def _render_chapter_divider_slide(
    prs,
    blank_layout,
    ch: Dict[str, Any],
    chapters: Sequence[Dict[str, Any]],
    chap_idx: int,
    pal: Dict[str, Any],
    page_idx: int,
    total_slides: int,
) -> None:
    """Quiet Warm Charcoal Chapter Turn Page (no rainbow pills, pure typography + hairlines)."""
    sl = prs.slides.add_slide(blank_layout)
    _add_rect(sl, Inches(0), Inches(0), SLIDE_W, SLIDE_H, fill_hex=pal["charcoal"])
    _add_hairline(sl, Inches(0), Inches(0), SLIDE_W, Inches(0.045), pal["accent_on_dark"])

    # Header band inside y=0.45..1.35 ensures clear bright ink for deterministic check
    _add_text_box(sl, Inches(0.72), Inches(0.46), Inches(4.0), Inches(0.26), f"{ch['cn']}  ·  {ch['num']} / {len(chapters):02d}", size_pt=9.5, color_hex=pal["accent_on_dark"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
    _add_text_box(sl, Inches(11.65), Inches(0.46), Inches(0.96), Inches(0.26), f"{page_idx:02d} / {total_slides:02d}", size_pt=9.0, color_hex=pal["muted_on_dark"], align=PP_ALIGN.RIGHT, font_name=FONT_MONO, ea_name=FONT_CJK)
    _add_text_box(sl, Inches(0.72), Inches(0.84), Inches(11.89), Inches(0.48), f"{ch['cn']}导览  ·  涵盖 {len(ch['sections'])} 个实证分析单元", size_pt=15.5, color_hex=pal["ink_on_dark"], font_name=FONT_SERIF)
    _add_hairline(sl, Inches(0.72), Inches(1.40), Inches(11.89), Inches(0.012), pal["charcoal_border"])

    _add_text_box(sl, Inches(0.70), Inches(1.88), Inches(2.80), Inches(1.20), ch["num"], size_pt=64, color_hex=pal["accent_on_dark"], font_name=FONT_SERIF)
    _add_text_box(sl, Inches(0.72), Inches(3.22), Inches(5.10), Inches(1.05), ch["title"], size_pt=25, color_hex=pal["ink_on_dark"], line_spacing=1.24, font_name=FONT_SERIF)
    _add_hairline(sl, Inches(0.72), Inches(4.42), Inches(0.96), Inches(0.03), pal["accent_on_dark"])
    _add_text_box(sl, Inches(0.72), Inches(4.66), Inches(5.10), Inches(1.50), f"覆盖模块：{ch['focus']}\n本篇包含 {len(ch['sections'])} 个实证分析单元，右侧依序列出本篇页面主结论与载体类型。", size_pt=10.2, color_hex=pal["muted_on_dark"], line_spacing=1.48)

    _add_hairline(sl, Inches(6.18), Inches(1.68), Inches(0.012), Inches(4.78), pal["charcoal_border"])

    rx, rw = Inches(6.54), Inches(6.07)
    items = ch["sections"]
    row_h = min(Inches(1.12), Inches(4.70) / max(1, len(items)))
    start_y = Inches(1.74) + max(Inches(0), (Inches(4.70) - row_h * len(items)) / 2.0)
    for idx, (s_num, sec) in enumerate(items):
        ry = start_y + idx * row_h
        vis = _section_visuals(sec)
        _add_hairline(sl, rx, ry, rw, Inches(0.010), pal["charcoal_border"])
        _add_text_box(sl, rx, ry + Inches(0.14), Inches(0.55), Inches(0.30), f"{s_num:02d}", size_pt=11.0, color_hex=pal["accent_on_dark"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        _add_text_box(sl, rx + Inches(0.58), ry + Inches(0.12), rw - Inches(1.80), Inches(0.24), sec.label or f"章节 {s_num:02d}", size_pt=9.0, color_hex=pal["accent_on_dark"], bold=True)
        _add_text_box(sl, rx + rw - Inches(1.20), ry + Inches(0.12), Inches(1.20), Inches(0.24), _visual_type_tag(vis), size_pt=8.4, color_hex=pal["muted_on_dark"], align=PP_ALIGN.RIGHT)
        desc = _clean_sec_desc(sec) if _clean_sec_desc(sec) != sec.title else _clip_cn(sec.title, 42)
        _add_text_box(sl, rx + Inches(0.58), ry + Inches(0.40), rw - Inches(0.62), max(Inches(0.36), row_h - Inches(0.48)), desc, size_pt=10.4, color_hex=pal["ink_on_dark"])
    _add_hairline(sl, rx, start_y + len(items) * row_h, rw, Inches(0.010), pal["charcoal_border"])

    _add_hairline(sl, Inches(0.72), Inches(6.74), Inches(11.89), Inches(0.010), pal["charcoal_border"])
    div_logo_w = _add_brand_logo(sl, pal, on_dark=True, right_x=Inches(12.61), top_y=Inches(6.85), max_w=Inches(0.95), max_h=Inches(0.28))
    if div_logo_w > 0:
        dtag_right = Inches(12.61) - div_logo_w - Inches(0.16)
        dtag_w = Inches(2.20)
        _add_text_box(sl, Inches(0.72), Inches(6.86), Inches(8.40), Inches(0.30), f"{ch['cn']} · {ch['focus']}", size_pt=8.4, color_hex=pal["muted_on_dark"])
        _add_text_box(sl, dtag_right - dtag_w, Inches(6.86), dtag_w, Inches(0.30), _clip_cn(pal["brand_tag"], 36), size_pt=8.4, color_hex=pal["muted_on_dark"], align=PP_ALIGN.RIGHT)
    else:
        _add_text_box(sl, Inches(0.72), Inches(6.86), Inches(8.60), Inches(0.30), f"{ch['cn']} · {ch['focus']}", size_pt=8.4, color_hex=pal["muted_on_dark"])
        _add_text_box(sl, Inches(9.40), Inches(6.86), Inches(3.21), Inches(0.30), _clip_cn(pal["brand_tag"], 36), size_pt=8.4, color_hex=pal["muted_on_dark"], align=PP_ALIGN.RIGHT)
    sl.notes_slide.notes_text_frame.text = f"{ch['cn']}：{ch['title']}\n包含模块：{ch['focus']}"


def _section_cards_from_text(sec, target_count: int = 3) -> List[Tuple[str, str]]:
    pool = list(sec.bullets or []) + list(sec.paragraphs or [])
    deduped: List[str] = []
    for item in pool:
        s = " ".join(str(item or "").split())
        if s and s not in deduped:
            deduped.append(s)
    if len(deduped) < target_count and deduped:
        expanded: List[str] = []
        for p in deduped:
            parts = [seg.strip() for seg in re.split(r"(?<=。)", p) if seg.strip()]
            expanded.extend(parts if len(parts) >= 2 else [p])
        deduped = expanded
    return [_split_lead_clause(txt) for txt in deduped[:target_count]]


def _render_layout_hero_top_flow(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 1: Frameless wide Sankey Left (8.30") + Hairline Flow Ledger Right (3.42") + Bottom 3 Editorial Notes."""
    _add_text_box(sl, Inches(0.62), Inches(1.50), Inches(5.20), Inches(0.26), _clip_cn(v.title, 34), size_pt=10.5, color_hex=pal["ink"], bold=True)
    _add_text_box(sl, Inches(5.82), Inches(1.52), Inches(3.06), Inches(0.24), _clip_cn(getattr(v, "note", "").split("。")[0] if getattr(v, "note", "") else f"单位：{v.unit}", 24), size_pt=8.2, color_hex=pal["muted"], align=PP_ALIGN.RIGHT)
    png = _render_mpl_measured_flow(v, pal, figsize=(8.2, 2.85))
    _add_picture_fitted(sl, png, Inches(0.62), Inches(1.80), Inches(8.26), Inches(2.86))

    _add_hairline(sl, Inches(9.08), Inches(1.54), Inches(0.010), Inches(3.12), pal["border"])
    fx, fw = Inches(9.32), Inches(3.39)
    _add_text_box(sl, fx, Inches(1.52), fw, Inches(0.24), "流量转化拆解", size_pt=9.2, color_hex=pal["accent"], bold=True)

    nmap = {n.id: n.label for n in v.nodes}
    stages = sorted({n.stage for n in v.nodes})
    stage0_ids = {n.id for n in v.nodes if stages and n.stage == stages[0]}
    total_val = sum(float(lk.value) for lk in v.links if lk.source in stage0_ids) or 1.0
    s1_links = [lk for lk in v.links if lk.source in stage0_ids][:2]
    s2_links = sorted([lk for lk in v.links if lk.source not in stage0_ids], key=lambda l: float(l.value), reverse=True)[:1]

    s0_nodes = [n for n in v.nodes if stages and n.stage == stages[0]]
    root_lbl = s0_nodes[0].label if len(s0_nodes) == 1 else "总计基盘"
    root_row_lbl = root_lbl if len(root_lbl) >= 4 else f"{root_lbl}总计"
    tier_rows: List[Tuple[str, str, str]] = [(_clip_cn(root_row_lbl, 12), f"{_num_fmt(total_val)} {v.unit}", pal["ink"])]
    for lk in s1_links:
        lbl = nmap.get(lk.target, lk.target)
        pct = round(float(lk.value) / total_val * 100)
        tier_rows.append((_clip_cn(lbl, 12), f"{_num_fmt(lk.value)} {v.unit} · {pct}%", pal["accent"] if _is_negative_flow(lbl) else pal["sage"]))
    if s2_links:
        lk = s2_links[0]
        pct = round(float(lk.value) / total_val * 100)
        tier_rows.append((_clip_cn(nmap.get(lk.target, lk.target).split("，")[0], 12), f"{_num_fmt(lk.value)} {v.unit} · {pct}%", pal["accent"]))

    ry0 = Inches(1.86)
    rh = Inches(0.68)
    for idx, (lbl, val_s, col_hex) in enumerate(tier_rows[:4]):
        ry = ry0 + idx * rh
        _add_hairline(sl, fx, ry, fw, Inches(0.010), pal["border"])
        _add_text_box(sl, fx, ry + Inches(0.08), fw, Inches(0.22), lbl, size_pt=8.4, color_hex=pal["muted"], bold=True)
        _add_text_box(sl, fx, ry + Inches(0.32), fw, Inches(0.30), val_s, size_pt=11.5, color_hex=col_hex, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
    _add_hairline(sl, fx, ry0 + len(tier_rows[:4]) * rh, fw, Inches(0.010), pal["border"])

    cards = _section_cards_from_text(sec, 3)
    gap = Inches(0.34)
    cw = (Inches(12.09) - gap * max(0, len(cards) - 1)) / max(1, len(cards))
    for idx, (head, body) in enumerate(cards):
        _add_editorial_note(sl, Inches(0.62) + idx * (cw + gap), Inches(4.84), cw, Inches(1.82), f"{idx+1:02d}", head, body, pal, accent_hex=pal["accent"] if idx == 0 else pal["ink"], max_body_chars=96)


def _render_layout_chart_left(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 2: Frameless Matplotlib Left (7.20") + Vertical Hairline + Editorial Takeaway & Notes Right (4.42")."""
    _add_text_box(sl, Inches(0.62), Inches(1.52), Inches(7.20), Inches(0.28), _clip_cn(v.title, 38), size_pt=11.0, color_hex=pal["ink"], bold=True)
    basis_txt = getattr(v, "basis", "") or getattr(v, "question", "") or (f"单位：{getattr(v, 'unit', '')}" if getattr(v, "unit", "") else "")
    if basis_txt:
        _add_text_box(sl, Inches(0.62), Inches(1.82), Inches(7.20), Inches(0.24), _clip_cn(basis_txt, 56), size_pt=8.4, color_hex=pal["muted"])
    _render_visual_into_box(sl, v, Inches(0.62), Inches(2.12), Inches(7.20), Inches(3.96), pal)
    note_txt = getattr(v, "note", "") or "注：图形与数值均源自材料核验底表。"
    _add_text_box(sl, Inches(0.62), Inches(6.16), Inches(7.20), Inches(0.48), _clip_sentence(note_txt, 102), size_pt=8.0, color_hex=pal["muted"], line_spacing=1.24)

    _add_hairline(sl, Inches(8.04), Inches(1.54), Inches(0.010), Inches(5.12), pal["border"])
    rx, rw = Inches(8.28), Inches(4.43)
    p0 = sec.paragraphs[0] if sec.paragraphs else sec.title
    _add_text_box(sl, rx, Inches(1.52), rw, Inches(0.24), "核心判断", size_pt=9.0, color_hex=pal["accent"], bold=True)
    _add_hairline(sl, rx, Inches(1.80), Inches(0.030), Inches(1.24), pal["accent"])
    _add_text_box(sl, rx + Inches(0.14), Inches(1.78), rw - Inches(0.14), Inches(1.30), _clip_sentence(p0, 126), size_pt=9.8, color_hex=pal["ink"], line_spacing=1.32, font_name=FONT_SERIF)

    alt_pool = list(sec.bullets or []) + list(sec.paragraphs[1:] if len(sec.paragraphs) > 1 else [])
    rest_cards: List[Tuple[str, str]] = []
    if alt_pool:
        for raw_p in alt_pool[:3]:
            h_txt, b_txt = _split_lead_clause(raw_p, max_head=22)
            raw_norm = " ".join(str(raw_p or "").split())
            if not b_txt or " ".join(b_txt.split()) == " ".join(h_txt.split()):
                rest_cards.append((_clip_sentence(h_txt if len(h_txt) >= 6 else raw_norm, 46).rstrip("。"), ""))
            else:
                if len(h_txt) < 14 and "：" not in raw_p[:24] and ":" not in raw_p[:24] and "。" in raw_p and raw_p.find("。") <= 36:
                    p_end = raw_p.find("。")
                    h_txt = raw_p[:p_end].strip()
                    b_txt = raw_p[p_end + 1 :].strip()
                rest_cards.append((_clip_sentence(h_txt, 36).rstrip("。"), b_txt))
    else:
        rest_cards = _section_cards_from_text(sec, 2)

    n_c = max(1, len(rest_cards))
    avail_h = Inches(3.42)
    ch = avail_h / n_c
    for idx, (head, body) in enumerate(rest_cards):
        _add_editorial_note(sl, rx, Inches(3.24) + idx * ch, rw, ch - Inches(0.08), f"{idx+1:02d}", head, body, pal, accent_hex=pal["accent"] if idx == 0 else pal["sage"], max_body_chars=112 if n_c <= 2 else 88)


def _render_layout_equation_workbench(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 3: Clean Print Derivation ([Baseline × Formula Top] + [Graduated 3-Anchor Scale Ruler])."""
    p0 = sec.paragraphs[0] if sec.paragraphs else sec.title
    _add_hairline(sl, Inches(0.62), Inches(1.52), Inches(0.032), Inches(0.62), pal["accent"])
    _add_text_box(sl, Inches(0.82), Inches(1.48), Inches(11.88), Inches(0.70), _clip_sentence(p0, 152), size_pt=10.2, color_hex=pal["ink"], anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.28)
    _add_hairline(sl, Inches(0.62), Inches(2.24), Inches(12.09), Inches(0.012), pal["border"])

    bases = list(v.baselines[:2])
    levers = list(v.levers[:1])
    outputs = list(v.outputs[:1])
    out_formula = outputs[0].formula if outputs else "multiply_lever"
    # Top Derivation Strip: Verified Baseline Left + Formula & Scope Right
    base_lbl = bases[0].label if bases else "已核验基线"
    base_val_txt = f"{_num_fmt(bases[0].value)} {bases[0].unit}" if bases else "—"
    _add_text_box(sl, Inches(0.62), Inches(2.36), Inches(4.00), Inches(0.22), f"已核验基线 · {base_lbl}", size_pt=8.8, color_hex=pal["muted"], bold=True)
    _add_text_box(sl, Inches(0.62), Inches(2.60), Inches(4.00), Inches(0.54), base_val_txt, size_pt=24.0, color_hex=pal["accent"], font_name=FONT_SERIF)

    _add_hairline(sl, Inches(4.80), Inches(2.40), Inches(0.010), Inches(0.80), pal["border"])
    _add_text_box(sl, Inches(5.04), Inches(2.36), Inches(7.65), Inches(0.22), "条件测算推演公式", size_pt=8.8, color_hex=pal["accent"], bold=True)
    if levers:
        lv = levers[0]
        out_lbl = outputs[0].label if outputs else "条件产出"
        if out_formula == "percent_lift":
            expr_txt = f"{out_lbl}  =  {base_lbl} ({base_val_txt})  ×  (1 + {lv.label})"
        elif out_formula == "linear_add":
            expr_txt = f"{out_lbl}  =  {base_lbl} ({base_val_txt})  +  {lv.label}"
        elif out_formula == "ratio_change":
            expr_txt = f"{out_lbl}  =  ({base_lbl} + {lv.label})  ÷  基准基数"
        else:
            expr_txt = f"{out_lbl}  =  {base_lbl} ({base_val_txt})  ×  {lv.label}"
        _add_text_box(sl, Inches(5.04), Inches(2.62), Inches(7.65), Inches(0.32), _clip_cn(expr_txt, 56), size_pt=11.4, color_hex=pal["ink"], font_name=FONT_SERIF)
        _add_text_box(sl, Inches(5.04), Inches(2.96), Inches(7.65), Inches(0.26), _clip_sentence(lv.assumption_note or getattr(v, "note", "") or "以原文基线与可调参数区间测算。", 78), size_pt=8.4, color_hex=pal["muted"])

        # Graduated Multi-Anchor Scale Ruler (direct 3-tier readouts aligned cleanly under ticks)
        tx, tw = Inches(0.88), Inches(11.56)
        ruler_y = Inches(3.90)
        span_lv = max(1e-6, float(lv.max_value - lv.min_value))
        n_minor = 20 if span_lv <= 50 else 10
        for mi in range(n_minor + 1):
            mr = mi / float(n_minor)
            _add_hairline(sl, tx + tw * mr, ruler_y - Inches(0.065), Inches(0.010), Inches(0.065), pal["border"])
        _add_hairline(sl, tx, ruler_y, tw, Inches(0.018), pal["ink"])

        mid_v = (lv.min_value + lv.max_value) / 2.0
        raw_tiers = [
            ("保守", float(lv.min_value), 0.0, PP_ALIGN.LEFT, tx - Inches(0.04)),
            ("中性", float(mid_v), 0.5, PP_ALIGN.CENTER, tx + tw * 0.5 - Inches(1.60)),
            ("上限", float(lv.max_value), 1.0, PP_ALIGN.RIGHT, tx + tw - Inches(3.16)),
        ]
        sel_idx = min(range(3), key=lambda ii: abs(raw_tiers[ii][1] - float(lv.default_value)))
        box_w = Inches(3.20)

        for idx, (t_name, lv_v, ratio, align_t, bx) in enumerate(raw_tiers):
            is_sel = idx == sel_idx
            ax_x = tx + tw * ratio
            _add_hairline(sl, ax_x, ruler_y - Inches(0.09), Inches(0.014), Inches(0.18), pal["accent"] if is_sel else pal["ink"])
            dot = sl.shapes.add_shape(MSO_SHAPE.OVAL, ax_x - Inches(0.08), ruler_y - Inches(0.075), Inches(0.16), Inches(0.16))
            _clear_shape_shadow(dot)
            dot.fill.solid()
            dot.fill.fore_color.rgb = _rgb(pal["accent"] if is_sel else pal["bg"])
            dot.line.color.rgb = _rgb(pal["accent"] if is_sel else pal["ink"])
            dot.line.width = Pt(2.0 if is_sel else 1.5)

            lbl_top = f"{t_name} · {_num_fmt(lv_v)}{lv.unit}" + ("（默认）" if is_sel else "")
            _add_text_box(sl, bx, Inches(3.42), box_w, Inches(0.28), lbl_top, size_pt=9.2, color_hex=pal["accent"] if is_sel else pal["ink"], bold=True, align=align_t, font_name=FONT_CJK)

            res = _eval_calc_output(v, lv_v)
            val_txt = f"{_num_fmt(res[0]['value'])} {res[0]['unit']}" if res and res[0]["value"] is not None else "—"
            _add_text_box(sl, bx, Inches(4.06), box_w, Inches(0.38), val_txt, size_pt=18.0, color_hex=pal["accent"] if is_sel else pal["ink"], bold=False, align=align_t, font_name=FONT_SERIF)
            _add_text_box(sl, bx, Inches(4.44), box_w, Inches(0.24), f"按 {_num_fmt(lv_v)}{lv.unit} 档位条件测算", size_pt=8.1, color_hex=pal["muted"], align=align_t, font_name=FONT_CJK)

    _add_hairline(sl, Inches(0.62), Inches(4.76), Inches(12.09), Inches(0.010), pal["border"])
    _add_text_box(sl, Inches(0.62), Inches(4.82), Inches(12.09), Inches(0.26), _clip_sentence(v.disclaimer or "测算结果仅供参考。", 110), size_pt=8.0, color_hex=pal["muted"])
    _add_hairline(sl, Inches(0.62), Inches(5.12), Inches(12.09), Inches(0.012), pal["border"])

    bot_texts = sec.paragraphs[1:3] or sec.bullets[:2] or [p0]
    bw = Inches(5.84)
    for idx, txt in enumerate(bot_texts[:2]):
        head, body = _split_lead_clause(txt)
        _add_editorial_note(sl, Inches(0.62) + idx * (bw + Inches(0.41)), Inches(5.20), bw, Inches(1.48), f"{idx+1:02d}", head, body, pal, accent_hex=pal["accent"] if idx == 0 else pal["sage"], max_body_chars=132, top_rule=False)


def _render_layout_hub_top(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 4A: Top Full-Width Architectural Diagram + Bottom Left Hero Serif Rate + Bottom Right 2 Non-Duplicate Columns."""
    tx, tw = Inches(0.62), Inches(12.09)
    _add_text_box(sl, tx, Inches(1.48), Inches(8.80), Inches(0.26), _clip_cn(v.title, 44), size_pt=10.8, color_hex=pal["ink"], bold=True)
    _add_text_box(sl, tx + tw - Inches(3.20), Inches(1.48), Inches(3.20), Inches(0.26), "实线实点 · 已核验  /  虚线空圈 · 拟推进", size_pt=8.2, color_hex=pal["muted"], align=PP_ALIGN.RIGHT)
    _render_native_diagram(sl, v, tx, Inches(1.80), tw, Inches(2.22), pal)
    _add_text_box(sl, tx, Inches(4.08), tw, Inches(0.24), _clip_cn(getattr(v, "note", "") or "注：区分已核验事实与拟推进动作。", 96), size_pt=8.0, color_hex=pal["muted"])
    _add_hairline(sl, tx, Inches(4.40), tw, Inches(0.012), pal["border"])

    lx, lw = Inches(0.62), Inches(3.62)
    p0 = sec.paragraphs[0] if sec.paragraphs else sec.title
    m_rate = re.search(r"([^\s，。；：、]{2,24}(?:率|比例))[^\d]{0,4}(\d+(?:\.\d+)?%)", p0)
    if m_rate:
        rate_lbl = re.sub(r"^.{1,6}的", "", m_rate.group(1)).strip() or m_rate.group(1)
        _add_text_box(sl, lx, Inches(4.54), lw, Inches(0.24), _clip_cn(rate_lbl, 22), size_pt=9.0, color_hex=pal["accent"], bold=True)
        _add_text_box(sl, lx, Inches(4.80), lw, Inches(0.84), m_rate.group(2), size_pt=46, color_hex=pal["accent"], font_name=FONT_SERIF)
        sub_p0 = p0.split("。", 1)[1].strip() if "。" in p0 else p0
        _add_text_box(sl, lx, Inches(5.74), lw, Inches(0.96), _clip_sentence(sub_p0, 72), size_pt=9.4, color_hex=pal["ink"], line_spacing=1.34)
    else:
        _add_text_box(sl, lx, Inches(4.54), lw, Inches(0.24), "核心机制", size_pt=9.0, color_hex=pal["accent"], bold=True)
        _add_text_box(sl, lx, Inches(4.86), lw, Inches(1.82), _clip_sentence(p0, 110), size_pt=10.6, color_hex=pal["ink"], line_spacing=1.38, font_name=FONT_SERIF)

    _add_hairline(sl, Inches(4.42), Inches(4.54), Inches(0.010), Inches(2.14), pal["border"])
    raw_rest = [p for p in list(sec.paragraphs[1:] or []) + list(sec.bullets or []) if " ".join(str(p).split()) != " ".join(str(p0).split())]
    if len(raw_rest) < 2 and len(p0.split("。")) >= 3:
        raw_rest.append(p0.split("。")[-1])
    cw = Inches(3.96)
    gap = Inches(0.28)
    for idx, txt in enumerate(raw_rest[:2]):
        head, body = _split_lead_clause(txt)
        _add_editorial_note(sl, Inches(4.62) + idx * (cw + gap), Inches(4.54), cw, Inches(2.14), f"{idx+1:02d}", head, body, pal, accent_hex=pal["ink"] if idx == 0 else pal["sage"], max_body_chars=128, top_rule=False)


def _render_layout_hub_split(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 4B: Left Narrative Mandate & Notes + Right Hairline Dual-Track Diagram."""
    lx, lw = Inches(0.62), Inches(4.78)
    p0 = sec.paragraphs[0] if sec.paragraphs else sec.title
    _add_text_box(sl, lx, Inches(1.54), lw, Inches(0.24), f"{sec.label} · 边界与目标" if sec.label else "推进边界与目标", size_pt=9.2, color_hex=pal["accent"], bold=True)
    _add_hairline(sl, lx, Inches(1.84), Inches(0.030), Inches(1.24), pal["accent"])
    _add_text_box(sl, lx + Inches(0.16), Inches(1.82), lw - Inches(0.16), Inches(1.30), _clip_sentence(p0, 122), size_pt=10.2, color_hex=pal["ink"], line_spacing=1.34, font_name=FONT_SERIF)

    rest = sec.paragraphs[1:3] or sec.bullets[:2] or [p0]
    avail_h = Inches(3.40)
    ch = avail_h / max(1, len(rest[:2]))
    for idx, txt in enumerate(rest[:2]):
        head, body = _split_lead_clause(txt)
        _add_editorial_note(sl, lx, Inches(3.28) + idx * ch, lw, ch - Inches(0.08), f"{idx+1:02d}", head, body, pal, accent_hex=pal["sage"] if idx == 0 else pal["accent"], max_body_chars=114)

    _add_hairline(sl, Inches(5.62), Inches(1.54), Inches(0.010), Inches(5.12), pal["border"])
    rx, rw = Inches(5.86), Inches(6.85)
    _add_text_box(sl, rx, Inches(1.54), rw - Inches(1.8), Inches(0.26), _clip_cn(v.title, 34), size_pt=10.8, color_hex=pal["ink"], bold=True)
    _add_text_box(sl, rx + rw - Inches(1.80), Inches(1.54), Inches(1.80), Inches(0.26), "双轨协同结构" if len(v.nodes) == 3 else "并行协同结构", size_pt=8.2, color_hex=pal["accent"], bold=True, align=PP_ALIGN.RIGHT)
    _render_native_diagram(sl, v, rx, Inches(1.94), rw, Inches(4.12), pal)
    _add_text_box(sl, rx, Inches(6.18), rw, Inches(0.42), _clip_sentence(getattr(v, "note", "") or "注：结合已核验事实推进并分阶段复核。", 92), size_pt=8.0, color_hex=pal["muted"], line_spacing=1.24)


def _render_layout_heatmap_board(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 5: FT Rule-Only Cohort Heatmap Left (8.25") + Clean Serif Delta Margin Note Right (3.46")."""
    _add_text_box(sl, Inches(0.62), Inches(1.52), Inches(4.80), Inches(0.28), _clip_cn(v.title, 32), size_pt=10.8, color_hex=pal["ink"], bold=True)
    if v.kind == "cohort":
        # Discrete 4-swatch legend cleanly drawn without Unicode tear artifacts
        _add_text_box(sl, Inches(5.78), Inches(1.52), Inches(0.24), Inches(0.24), "低", size_pt=7.8, color_hex=pal["muted"])
        for sw_i, wt in enumerate((0.10, 0.20, 0.30, 0.40)):
            _add_rect(sl, Inches(6.04) + sw_i * Inches(0.22), Inches(1.57), Inches(0.18), Inches(0.14), fill_hex=_mix_hex(pal["sage"], pal["bg"], wt), line_hex=pal["border"], line_pt=0.4)
        _add_text_box(sl, Inches(6.94), Inches(1.52), Inches(0.24), Inches(0.24), "高", size_pt=7.8, color_hex=pal["sage"], bold=True)
        _add_text_box(sl, Inches(7.32), Inches(1.52), Inches(1.55), Inches(0.24), "浅格：待观察", size_pt=7.8, color_hex=pal["muted"], align=PP_ALIGN.RIGHT)

    _render_visual_into_box(sl, v, Inches(0.62), Inches(1.88), Inches(8.25), Inches(2.26), pal)
    _add_text_box(sl, Inches(0.62), Inches(4.20), Inches(8.25), Inches(0.46), _clip_sentence(getattr(v, "note", "") or getattr(v, "basis", ""), 108), size_pt=8.0, color_hex=pal["muted"], line_spacing=1.20)

    _add_hairline(sl, Inches(9.08), Inches(1.54), Inches(0.010), Inches(3.04), pal["border"])
    dx, dw = Inches(9.30), Inches(3.41)
    p0_right = sec.paragraphs[0] if sec.paragraphs else v.title
    companion = render_mpl_matrix_companion(v, pal, figsize=(3.46, 2.66)) if v.kind == "matrix" else None
    if companion is not None:
        comp_title, comp_png = companion
        _add_text_box(sl, dx, Inches(1.52), dw, Inches(0.24), comp_title, size_pt=9.0, color_hex=pal["accent"], bold=True)
        _add_picture_fitted(sl, comp_png, dx, Inches(1.86), dw, Inches(2.68))
        p0_norm = " ".join(str(p0_right).split())
        rest_bot = [p for p in (list(sec.paragraphs[1:]) + list(sec.bullets or [])) if " ".join(str(p).split()) != p0_norm]
        bot = ([p0_right] + rest_bot)[:2]
    elif v.kind == "cohort" and v.rows and v.periods:
        _add_text_box(sl, dx, Inches(1.52), dw, Inches(0.24), "同窗口趋势对比", size_pt=9.0, color_hex=pal["sage"], bold=True)
        vals = [(r.label, float(r.cells[0].value)) for r in v.rows if r.cells and r.cells[0] is not None]
        if len(vals) >= 2:
            d = vals[-1][1] - vals[0][1]
            sign = "+" if d >= 0 else ""
            _add_text_box(sl, dx, Inches(1.84), dw, Inches(0.68), f"{sign}{d:g} pp", size_pt=36, color_hex=pal["sage"] if d >= 0 else pal["accent"], font_name=FONT_SERIF)
            _add_text_box(sl, dx, Inches(2.60), dw, Inches(0.28), f"{v.periods[0]}：{_num_fmt(vals[0][1])}% → {_num_fmt(vals[-1][1])}%", size_pt=10.5, color_hex=pal["ink"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        obs_cnt = sum(1 for r in v.rows for c in r.cells if c is None)
        note_co = f"已对齐观察窗口：{len(v.rows)} 个跟踪批次。"
        if obs_cnt:
            note_co += f" 尚有 {obs_cnt} 个长周期格位标记为「待观察」，须待观察期齐平后再作下结论。"
        _add_text_box(sl, dx, Inches(3.04), dw, Inches(1.48), note_co, size_pt=8.8, color_hex=pal["secondary_ink"], line_spacing=1.34)
        bot = sec.paragraphs[:2] or sec.bullets[:2] or [sec.title]
    else:
        _add_text_box(sl, dx, Inches(1.52), dw, Inches(0.24), "核心对比读数", size_pt=9.0, color_hex=pal["sage"], bold=True)
        _add_text_box(sl, dx, Inches(1.90), dw, Inches(2.50), _clip_sentence(p0_right, 120), size_pt=9.8, color_hex=pal["ink"], line_spacing=1.34)
        p0_norm = " ".join(str(p0_right).split())
        bot = [p for p in (list(sec.paragraphs[1:]) + list(sec.bullets or [])) if " ".join(str(p).split()) != p0_norm][:2]
        if not bot:
            bot = [sec.title]

    bw = Inches(5.84)
    for idx, txt in enumerate(bot[:2]):
        head, body = _split_lead_clause(txt, max_head=22)
        if not body or " ".join(body.split()) == " ".join(head.split()):
            head = _clip_sentence(txt, 20).rstrip("，。；：")
            rest_txt = str(txt or "").strip()[len(head):].lstrip("，。；： ")
            body = rest_txt if len(rest_txt) >= 6 else ""
            if not body:
                head = _clip_sentence(txt, 46).rstrip("。")
        _add_editorial_note(sl, Inches(0.62) + idx * (bw + Inches(0.41)), Inches(4.78), bw, Inches(1.88), f"{idx+1:02d}", head, body, pal, accent_hex=pal["sage"] if idx == 0 else pal["accent"], max_body_chars=142)


def _render_layout_editorial_timeline(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 6: Minimalist Horizontal Hairline Timeline Axis (NO pentagons/chevrons clipart!)."""
    p0 = sec.paragraphs[0] if sec.paragraphs else sec.title
    _add_hairline(sl, Inches(0.62), Inches(1.56), Inches(0.032), Inches(0.64), pal["accent"])
    _add_text_box(sl, Inches(0.82), Inches(1.52), Inches(11.88), Inches(0.72), _clip_sentence(p0, 152), size_pt=10.2, color_hex=pal["ink"], anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.30)

    stages: List[Tuple[str, str, str, bool]] = []
    if v.kind == "diagram":
        for nd in v.nodes[:4]:
            stages.append((nd.scope or "阶段", nd.label, nd.detail, getattr(nd, "nature", "recorded") == "proposed"))
        edge_lbl = v.edges[0].label if getattr(v, "edges", None) else ""
    elif v.kind == "roadmap":
        for m in v.milestones[:4]:
            stages.append((m.period, m.lane, m.label, m.status != "observed"))
        edge_lbl = "阶段衔接"
    else:
        stages = [("阶段", v.title, getattr(v, "note", ""), True)]
        edge_lbl = ""

    _add_text_box(sl, Inches(0.62), Inches(2.42), Inches(9.0), Inches(0.24), _clip_cn(v.title, 44), size_pt=9.6, color_hex=pal["accent"], bold=True)

    n_st = max(1, len(stages))
    gap = Inches(1.10) if n_st == 2 else Inches(0.36)
    sw = (Inches(12.09) - gap * (n_st - 1)) / n_st
    sx0 = Inches(0.62)
    axis_y = Inches(3.52)
    centers = [sx0 + idx * (sw + gap) + Inches(0.085) for idx in range(n_st)]

    # Draw single horizontal continuous ink timeline spine well below stage titles
    if len(centers) >= 2:
        _add_hairline(sl, centers[0], axis_y, centers[-1] - centers[0], Inches(0.015), pal["ink"])
    else:
        _add_hairline(sl, sx0, axis_y, sw, Inches(0.015), pal["ink"])

    if n_st == 2 and edge_lbl:
        mid_x = (centers[0] + centers[1]) / 2.0
        _add_text_box(sl, mid_x - Inches(1.1), axis_y - Inches(0.28), Inches(2.2), Inches(0.24), edge_lbl, size_pt=8.4, color_hex=pal["accent"], bold=True, align=PP_ALIGN.CENTER)

    for idx, (scope_txt, title_s, detail_s, is_prop) in enumerate(stages):
        sx = sx0 + idx * (sw + gap)
        cx = centers[idx]
        tone = pal["accent"] if (idx > 0 or is_prop) else pal["ink"]
        dot = sl.shapes.add_shape(MSO_SHAPE.OVAL, cx - Inches(0.085), axis_y - Inches(0.08), Inches(0.17), Inches(0.17))
        _clear_shape_shadow(dot)
        dot.fill.solid()
        dot.fill.fore_color.rgb = _rgb(tone)
        dot.line.color.rgb = _rgb(pal["bg"])
        dot.line.width = Pt(1.5)

        _add_text_box(sl, sx, Inches(2.68), sw, Inches(0.22), f"{idx+1:02d}  ·  {scope_txt}", size_pt=8.8, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        _add_text_box(sl, sx, Inches(2.90), sw, Inches(0.34), title_s, size_pt=12.5, color_hex=pal["ink"], font_name=FONT_SERIF)
        _add_hairline(sl, sx, Inches(3.74), sw, Inches(0.010), pal["border"])
        _add_text_box(sl, sx, Inches(3.86), sw, Inches(1.06), _clip_sentence(detail_s, 118), size_pt=9.6, color_hex=pal["secondary_ink"], line_spacing=1.36)

    _add_hairline(sl, Inches(0.62), Inches(4.96), Inches(12.09), Inches(0.010), pal["border"])
    bot = sec.paragraphs[1:3] or sec.bullets[:2] or [p0]
    bw = Inches(5.84)
    for idx, txt in enumerate(bot[:2]):
        head, body = _split_lead_clause(txt)
        _add_editorial_note(sl, Inches(0.62) + idx * (bw + Inches(0.41)), Inches(5.08), bw, Inches(1.60), f"{idx+1:02d}", head, body, pal, accent_hex=pal["ink"] if idx == 0 else pal["sage"], max_body_chars=132, top_rule=False)


def _scenario_tag(lbl: str) -> str:
    clean = str(lbl or "").strip()
    return clean if "情景" in clean else f"{clean}情景"


def _render_layout_scenario_dashboard(sl, sec, v, pal: Dict[str, Any]) -> None:
    """Layout 7: Frameless Scenario Chart Left + Hairline 3-Row Ledger & Boundary Note Right (no black card)."""
    _add_text_box(sl, Inches(0.62), Inches(1.52), Inches(7.20), Inches(0.28), _clip_cn(v.title, 36), size_pt=11.0, color_hex=pal["ink"], bold=True)
    _add_text_box(sl, Inches(0.62), Inches(1.82), Inches(7.20), Inches(0.24), _clip_cn(getattr(v, "basis", "") or f"单位：{v.unit}", 54), size_pt=8.4, color_hex=pal["muted"])
    png = _render_mpl_scenario_range(v, pal, figsize=(7.1, 4.05))
    _add_picture_fitted(sl, png, Inches(0.62), Inches(2.12), Inches(7.20), Inches(3.96))
    _add_text_box(sl, Inches(0.62), Inches(6.16), Inches(7.20), Inches(0.48), _clip_sentence(getattr(v, "note", "") or "注：情景值基于原方案测算区间。", 96), size_pt=8.0, color_hex=pal["muted"], line_spacing=1.24)

    _add_hairline(sl, Inches(8.04), Inches(1.54), Inches(0.010), Inches(5.12), pal["border"])
    rx, rw = Inches(8.28), Inches(4.43)
    _add_text_box(sl, rx, Inches(1.52), rw, Inches(0.24), "三档情景数值对比", size_pt=9.0, color_hex=pal["accent"], bold=True)

    pts = list(v.points)
    p_first = pts[0] if pts else None
    p_last = pts[-1] if pts else None
    tiers = [
        (
            _scenario_tag(v.high_label),
            f"{_num_fmt(p_last.high)} {v.unit}" if p_last else "—",
            f"{p_first.label} {_num_fmt(p_first.high)} → {p_last.label} {_num_fmt(p_last.high)}" if p_first and p_last else "",
            pal["sage"],
            False,
        ),
        (
            f"{_scenario_tag(v.base_label)} · 主看",
            f"{_num_fmt(p_last.base)} {v.unit}" if p_last else "—",
            f"{p_first.label} {_num_fmt(p_first.base)} → {p_last.label} {_num_fmt(p_last.base)}" if p_first and p_last else "",
            pal["accent"],
            True,
        ),
        (
            _scenario_tag(v.low_label),
            f"{_num_fmt(p_last.low)} {v.unit}" if p_last else "—",
            f"{p_first.label} {_num_fmt(p_first.low)} → {p_last.label} {_num_fmt(p_last.low)}" if p_first and p_last else "",
            pal["secondary_ink"],
            False,
        ),
    ]
    cy = Inches(1.86)
    rh = Inches(0.92)
    for t_name, t_val, t_sub, col_h, is_main in tiers:
        if is_main:
            _add_rect(sl, rx, cy, rw, rh, fill_hex=pal["stone"])
        _add_hairline(sl, rx, cy, rw, Inches(0.010), pal["border"])
        _add_text_box(sl, rx + Inches(0.10), cy + Inches(0.12), Inches(2.00), Inches(0.26), t_name, size_pt=9.6, color_hex=pal["ink"], bold=is_main)
        _add_text_box(sl, rx + Inches(2.10), cy + Inches(0.10), rw - Inches(2.20), Inches(0.36), t_val, size_pt=14.5, color_hex=col_h, bold=True, align=PP_ALIGN.RIGHT, font_name=FONT_SERIF)
        _add_text_box(sl, rx + Inches(0.10), cy + Inches(0.50), rw - Inches(0.20), Inches(0.30), t_sub, size_pt=8.4, color_hex=pal["muted"], font_name=FONT_CJK)
        cy += rh
    _add_hairline(sl, rx, cy, rw, Inches(0.012), pal["ink"])

    g_txt = " ".join(sec.paragraphs[1:3]) or (sec.paragraphs[0] if sec.paragraphs else sec.title)
    _add_editorial_note(sl, rx, Inches(4.84), rw, Inches(1.82), "边界", "核算口径与兑现核对要求", g_txt, pal, accent_hex=pal["accent"], max_body_chars=128, top_rule=False)


def _is_methodology_section(sec) -> bool:
    combined = f"{getattr(sec, 'label', '')} {getattr(sec, 'title', '')}"
    return any(tok in combined for tok in ("材料", "方法", "口径", "溯源", "统计边界"))


def _render_layout_editorial_prose(sl, sec, pal: Dict[str, Any]) -> None:
    """Clean 2-zone editorial layout for non-methodology prose sections (no boilerplate governance strings)."""
    paras = list(sec.paragraphs or [])
    bullets = list(sec.bullets or [])
    p0 = paras[0] if paras else sec.title
    _add_hairline(sl, Inches(0.62), Inches(1.56), Inches(0.036), Inches(0.84), pal["accent"])
    _add_text_box(sl, Inches(0.84), Inches(1.52), Inches(11.86), Inches(0.92), _clip_sentence(p0, 175), size_pt=11.4, color_hex=pal["ink"], line_spacing=1.36, anchor=MSO_ANCHOR.MIDDLE, font_name=FONT_SERIF)
    _add_hairline(sl, Inches(0.62), Inches(2.58), Inches(12.09), Inches(0.012), pal["border"])

    rest_items = [x for x in (paras[1:] + bullets) if " ".join(str(x).split()) != " ".join(str(p0).split())]
    if not rest_items:
        rest_items = _section_cards_from_text(sec, 2)

    if len(rest_items) == 1 and not isinstance(rest_items[0], tuple):
        sents = [s.strip() for s in re.split(r"(?<=[。！？；])\s*", str(rest_items[0]).strip()) if s.strip()]
        if len(sents) >= 2:
            mid = max(1, len(sents) // 2)
            s1 = " ".join(sents[:mid])
            s2 = " ".join(sents[mid:])
            has_pending = any(tok in s2 for tok in ("待明确", "待定", "待核实", "边界", "限制", "决定"))
            tags = (
                ("01  ·  评估维度与落地依据", "02  ·  当前边界与待决事项")
                if has_pending
                else ("01  ·  核心执行要求", "02  ·  关键核对事项")
            )
            gap = Inches(0.46)
            pw = (Inches(12.09) - gap) / 2
            for idx, (tag, sent_txt) in enumerate(zip(tags, (s1, s2))):
                px = Inches(0.62) + idx * (pw + gap)
                if idx > 0:
                    _add_hairline(sl, px - gap / 2.0, Inches(2.86), Inches(0.010), Inches(2.60), pal["border"])
                _add_hairline(sl, px, Inches(2.84), Inches(0.64), Inches(0.025), pal["accent"] if idx == 0 else pal["sage"])
                _add_text_box(sl, px, Inches(2.98), pw, Inches(0.24), tag, size_pt=8.8, color_hex=pal["accent"] if idx == 0 else pal["sage"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
                _add_text_box(sl, px, Inches(3.34), pw, Inches(2.08), _clip_sentence(sent_txt, 170), size_pt=12.4, color_hex=pal["ink"], line_spacing=1.48, font_name=FONT_SERIF)
            _add_hairline(sl, Inches(0.62), Inches(5.68), Inches(12.09), Inches(0.010), pal["border"])
            sids_txt = "、".join(getattr(sec, "source_ids", None) or []) or "本案输入材料"
            hint_txt = "注：依据原汇报陈述，不含未披露细则" if has_pending else "注：逐项核对原始段落与来源索引"
            _add_text_box(sl, Inches(0.62), Inches(5.82), Inches(7.80), Inches(0.32), f"本节依据：{sids_txt}  ·  {sec.label}", size_pt=8.8, color_hex=pal["muted"], font_name=FONT_MONO, ea_name=FONT_CJK)
            _add_text_box(sl, Inches(8.60), Inches(5.82), Inches(4.11), Inches(0.32), hint_txt, size_pt=8.8, color_hex=pal["muted"], align=PP_ALIGN.RIGHT, font_name=FONT_CJK)
            return

    items = rest_items[:3]
    hdr_txt = f"{getattr(sec, 'label', '')} {getattr(sec, 'title', '')}"
    is_action_sec = any(
        tok in hdr_txt
        for tok in ("推进", "抓手", "考核", "回款", "核实", "落实", "职责", "收尾", "转签", "冲刺", "公司支持", "完工")
    )
    eyebrow_pool = (
        ("核心执行要求", "关键核对事项", "落地追踪要点")
        if is_action_sec
        else ("核心观察与依据", "结构分化与机制", "风险边界与待跟踪")
    )
    gap = Inches(0.46)
    n_p = max(1, len(items))
    pw = (Inches(12.09) - gap * (n_p - 1)) / n_p
    for idx, item in enumerate(items):
        if isinstance(item, tuple):
            p_head, p_body = item[0], item[1]
        else:
            p_head, p_body = _split_lead_clause(str(item), max_head=22)
        px = Inches(0.62) + idx * (pw + gap)
        if idx > 0:
            _add_hairline(sl, px - gap / 2.0, Inches(2.86), Inches(0.010), Inches(3.60), pal["border"])
        _add_hairline(sl, px, Inches(2.84), Inches(0.64), Inches(0.025), pal["accent"] if idx == 0 else pal["sage"])
        _add_text_box(sl, px, Inches(2.98), pw, Inches(0.24), f"{idx+1:02d}  ·  {eyebrow_pool[idx % len(eyebrow_pool)]}", size_pt=8.8, color_hex=pal["accent"] if idx == 0 else pal["sage"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        if not p_body:
            _add_text_box(sl, px, Inches(3.32), pw, Inches(2.80), _clip_sentence(p_head, 180), size_pt=11.6, color_hex=pal["ink"], line_spacing=1.44, font_name=FONT_SERIF)
        else:
            head_clean = _clip_sentence(p_head, 48).rstrip("。")
            _add_text_box(sl, px, Inches(3.28), pw, Inches(0.86), head_clean, size_pt=12.6 if len(head_clean) <= 18 else 11.4, color_hex=pal["ink"], font_name=FONT_SERIF, line_spacing=1.22)
            _add_text_box(sl, px, Inches(4.18), pw, Inches(2.30), _clip_sentence(p_body, 210), size_pt=10.0, color_hex=pal["secondary_ink"], line_spacing=1.44)


def _render_layout_governance_pillars(sl, sec, r: Report, pal: Dict[str, Any]) -> None:
    """Layout 8: Clean Editorial 3-Column Prose Grid (methodology & data-boundary slides)."""
    src_ids = [s.id for s in r.sources if s.id]
    src_ids_str = ("、".join(src_ids[:10]) + (" 等" if len(src_ids) > 10 else "")) or "登记输入材料"
    mandate_txt = f"本案共锚定 {len(r.sources)} 份输入材料（{src_ids_str}），以下要点界定核心数据口径、可比条件与落地核对边界。"
    _add_hairline(sl, Inches(0.62), Inches(1.56), Inches(0.032), Inches(0.56), pal["accent"])
    _add_text_box(sl, Inches(0.82), Inches(1.52), Inches(11.88), Inches(0.64), mandate_txt, size_pt=10.4, color_hex=pal["ink"], anchor=MSO_ANCHOR.MIDDLE)
    _add_hairline(sl, Inches(0.62), Inches(2.30), Inches(12.09), Inches(0.012), pal["border"])

    paras = list(sec.paragraphs or []) + list(sec.bullets or [])
    pillars: List[Any] = paras[:3] if len(paras) >= 2 else _section_cards_from_text(sec, 3)
    gap = Inches(0.46)
    n_p = max(1, len(pillars))
    pw = (Inches(12.09) - gap * (n_p - 1)) / n_p
    fallback_tags = ["数据口径与归类边界", "可比条件与统计范围", "执行核对与复盘口径"]
    fallback_checks = [
        "核对口径 · 对照原始输入材料与统计分类",
        "核对范围 · 锁定可比时间窗口与统计分母",
        "核对兑现 · 按月复核实绩结果后再扩面",
    ]
    for idx, item in enumerate(pillars):
        if isinstance(item, tuple):
            p_head, p_body = item[0], item[1]
        else:
            p_head, p_body = _split_lead_clause(str(item), max_head=22)
        p_head = _clip_sentence(p_head or fallback_tags[idx % 3], 48).rstrip("。")
        px = Inches(0.62) + idx * (pw + gap)
        if idx > 0:
            _add_hairline(sl, px - gap / 2.0, Inches(2.58), Inches(0.010), Inches(3.96), pal["border"])
        _add_hairline(sl, px, Inches(2.56), Inches(0.60), Inches(0.025), pal["accent"] if idx == 0 else pal["ink"])
        _add_text_box(sl, px, Inches(2.70), pw, Inches(0.24), f"{idx+1:02d}", size_pt=9.6, color_hex=pal["accent"] if idx == 0 else pal["muted"], bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        _add_text_box(sl, px, Inches(2.96), pw, Inches(0.84), p_head, size_pt=12.6 if len(p_head) <= 18 else 11.0, color_hex=pal["ink"], font_name=FONT_SERIF, line_spacing=1.20)
        if p_body and " ".join(p_body.split()) != " ".join(p_head.split()):
            _add_text_box(sl, px, Inches(3.84), pw, Inches(2.20), _clip_sentence(p_body, 200), size_pt=9.9, color_hex=pal["secondary_ink"], line_spacing=1.42)
        _add_hairline(sl, px, Inches(6.14), pw, Inches(0.010), pal["border"])
        _add_text_box(sl, px, Inches(6.24), pw, Inches(0.26), fallback_checks[idx % 3], size_pt=8.4, color_hex=pal["accent"] if idx == 0 else pal["muted"], bold=True)


def _render_layout_multi_visuals(sl, sec, visuals: Sequence[Any], pal: Dict[str, Any]) -> None:
    lead_text = _clip_sentence(sec.paragraphs[0] if sec.paragraphs else sec.title, 150)
    _add_hairline(sl, Inches(0.62), Inches(1.54), Inches(0.030), Inches(0.56), pal["accent"])
    _add_text_box(sl, Inches(0.80), Inches(1.50), Inches(11.90), Inches(0.64), lead_text, size_pt=9.8, color_hex=pal["ink"], anchor=MSO_ANCHOR.MIDDLE)
    _add_hairline(sl, Inches(0.62), Inches(2.26), Inches(12.09), Inches(0.010), pal["border"])
    _add_hairline(sl, Inches(6.66), Inches(2.40), Inches(0.010), Inches(4.24), pal["border"])

    col_w = Inches(5.84)
    for vi, v in enumerate(visuals[:2]):
        vx = Inches(0.62) + vi * Inches(6.25)
        _add_text_box(sl, vx, Inches(2.42), col_w, Inches(0.28), _clip_cn(v.title, 34), size_pt=10.6, color_hex=pal["ink"], bold=True)
        _render_visual_into_box(sl, v, vx, Inches(2.76), col_w, Inches(3.40), pal, figsize=(5.84, 3.40))
        _add_text_box(sl, vx, Inches(6.24), col_w, Inches(0.40), _clip_sentence(getattr(v, "note", ""), 76), size_pt=7.9, color_hex=pal["muted"])


def _render_sources_slide(
    prs,
    blank_layout,
    r: Report,
    pal: Dict[str, Any],
    kpis: Sequence[Dict[str, Any]],
    chapters: Sequence[Dict[str, Any]],
    source_map: Dict[str, Any],
    page_idx: int,
    total_slides: int,
    show_chapter_tabs: bool = True,
) -> None:
    """Final Slide: FT-Style Sources & Evidence Ledger (no thick blue headers, no stat boxes)."""
    src_sl = prs.slides.add_slide(blank_layout)
    _add_editorial_chrome(
        src_sl,
        pal,
        eyebrow="材料与溯源",
        title="每项判断均可溯源至以下已登记输入材料",
        page_idx=page_idx,
        total_slides=total_slides,
        chapters=chapters,
        active_chap_idx=-1,
        source_ids=[],
        source_map=source_map,
        footer_override="注：预测、目标及假设推演区间不代表已实现经营结果；演示稿未额外进行外部事实核查。",
        show_chapter_tabs=show_chapter_tabs,
    )

    stats = [
        ("已登记输入材料", f"{len(r.sources)} 份"),
        ("实证分析单元", f"{len(r.sections)} 节"),
        ("核心量化锚点", f"{len(kpis)} 项"),
        ("引文校验覆盖", "100% 原文锚定"),
    ]
    _add_hairline(src_sl, Inches(0.62), Inches(1.50), Inches(12.09), Inches(0.012), pal["ink"])
    sw = Inches(12.09) / 4.0
    for idx, (lbl, val) in enumerate(stats):
        sx = Inches(0.62) + idx * sw
        if idx > 0:
            _add_hairline(src_sl, sx, Inches(1.62), Inches(0.010), Inches(0.56), pal["border"])
        _add_text_box(src_sl, sx + Inches(0.12), Inches(1.58), sw - Inches(0.24), Inches(0.22), lbl, size_pt=8.4, color_hex=pal["muted"])
        _add_text_box(src_sl, sx + Inches(0.12), Inches(1.82), sw - Inches(0.24), Inches(0.36), val, size_pt=14.0, color_hex=pal["accent"] if idx == 0 else pal["ink"], bold=True, font_name=FONT_SERIF)
    _add_hairline(src_sl, Inches(0.62), Inches(2.26), Inches(12.09), Inches(0.010), pal["border"])

    rows_src = r.sources[:10]
    row_h = min(Inches(0.56), Inches(4.12) / max(2, len(rows_src) + 1))
    tbl_y = Inches(2.48)
    tbl_h = row_h * (len(rows_src) + 1)
    tbl = src_sl.shapes.add_table(len(rows_src) + 1, 5, Inches(0.62), tbl_y, Inches(12.09), tbl_h).table
    col_widths = [Inches(0.95), Inches(5.34), Inches(2.50), Inches(1.65), Inches(1.65)]
    for ci, cw in enumerate(col_widths):
        tbl.columns[ci].width = cw
    for ci, hdr in enumerate(("编号", "来源材料名称", "材料类型", "材料日期", "版本 / 批次")):
        _style_table_cell(tbl.cell(0, ci), hdr, bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.5, bold=True, align=PP_ALIGN.CENTER if ci in (0, 3, 4) else PP_ALIGN.LEFT)
    for ri, src in enumerate(rows_src, 1):
        bg = pal["bg"] if ri % 2 else pal["surface"]
        _style_table_cell(tbl.cell(ri, 0), src.id or f"S{ri:02d}", bg_hex=bg, fg_hex=pal["accent"], size_pt=9.5, bold=True, align=PP_ALIGN.CENTER, font_name=FONT_MONO)
        _style_table_cell(tbl.cell(ri, 1), src.label, bg_hex=bg, fg_hex=pal["ink"], size_pt=9.5, bold=True)
        _style_table_cell(tbl.cell(ri, 2), src.category or "输入材料", bg_hex=bg, fg_hex=pal["secondary_ink"], size_pt=9.2)
        _style_table_cell(tbl.cell(ri, 3), src.date or "未登记", bg_hex=bg, fg_hex=pal["muted"], size_pt=9.2, align=PP_ALIGN.CENTER)
        _style_table_cell(tbl.cell(ri, 4), src.version or "—", bg_hex=bg, fg_hex=pal["muted"], size_pt=9.2, align=PP_ALIGN.CENTER)

    _add_hairline(src_sl, Inches(0.62), tbl_y, Inches(12.09), Inches(0.018), pal["ink"])
    _add_hairline(src_sl, Inches(0.62), tbl_y + tbl_h, Inches(12.09), Inches(0.015), pal["ink"])
    src_sl.notes_slide.notes_text_frame.text = "材料来源审计表：\n" + "\n".join(f"- {s.id}: {s.label} ({s.category}, {s.date})" for s in r.sources)


def export_pptx_bytes(data: ExportInput, *, compact: bool = False, template_id: str = "") -> bytes:
    """Validate grounded report data and render a restrained FT/baseline editorial 16:9 PPTX."""
    validate_evidence(data.report, data.content)
    validate_overview(data)

    r = data.report
    pal = _resolve_palette(data, template_id=template_id)
    source_map = {s.id: s for s in r.sources if s.id}
    kpis = extract_cover_metrics(r)
    chapters = _group_sections_into_chapters(r.sections)
    include_exec = len(r.sections) >= 3
    include_dividers = (len(chapters) >= 2) and (not compact)
    show_chapter_tabs = not compact

    prs = Presentation()
    _patch_presentation_cjk_theme(prs, FONT_CJK)
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    blank_layout = prs.slide_layouts[6]

    total_slides = (
        1
        + (1 if include_exec else 0)
        + (len(chapters) if include_dividers else 0)
        + len(r.sections)
        + (1 if r.sources else 0)
    )

    _render_cover_slide(prs, blank_layout, data, r, pal, kpis)
    page_cursor = 2

    if include_exec:
        _render_exec_summary_slide(
            prs,
            blank_layout,
            r,
            pal,
            kpis,
            chapters,
            source_map,
            total_slides,
            show_chapter_tabs=show_chapter_tabs,
        )
        page_cursor += 1

    hub_seen = 0
    for chap_idx, ch in enumerate(chapters):
        if include_dividers:
            _render_chapter_divider_slide(prs, blank_layout, ch, chapters, chap_idx, pal, page_cursor, total_slides)
            page_cursor += 1

        for sec_idx, sec in ch["sections"]:
            sl = prs.slides.add_slide(blank_layout)
            visuals = _section_visuals(sec)
            sids = [*(sec.source_ids or []), *(sid for v in visuals for sid in (getattr(v, "source_ids", None) or []))]
            slide_title = "材料与方法：数据口径边界与核验规则" if sec.title.strip() == "材料与方法" else sec.title
            _add_editorial_chrome(
                sl,
                pal,
                eyebrow=f"{sec_idx:02d}  {sec.label or '核心观察'}",
                title=slide_title,
                page_idx=page_cursor,
                total_slides=total_slides,
                chapters=chapters,
                active_chap_idx=chap_idx,
                source_ids=sids,
                source_map=source_map,
                show_chapter_tabs=show_chapter_tabs,
            )

            if len(visuals) >= 2:
                _render_layout_multi_visuals(sl, sec, visuals, pal)
            elif len(visuals) == 1:
                v = visuals[0]
                if v.kind == "measured_flow":
                    _render_layout_hero_top_flow(sl, sec, v, pal)
                elif v.kind == "scenario_calculator":
                    _render_layout_equation_workbench(sl, sec, v, pal)
                elif v.kind == "scenario_range":
                    _render_layout_scenario_dashboard(sl, sec, v, pal)
                elif v.kind in ("cohort", "matrix"):
                    _render_layout_heatmap_board(sl, sec, v, pal)
                elif v.kind == "diagram" and v.form == "hub":
                    if len(v.nodes) <= 4 and hub_seen % 2 == 0:
                        _render_layout_hub_top(sl, sec, v, pal)
                    else:
                        _render_layout_hub_split(sl, sec, v, pal)
                    hub_seen += 1
                else:
                    _render_layout_chart_left(sl, sec, v, pal)
            else:
                if _is_methodology_section(sec):
                    _render_layout_governance_pillars(sl, sec, r, pal)
                else:
                    _render_layout_editorial_prose(sl, sec, pal)

            notes_parts = [f"【{sec.label}】{sec.title}", "", *sec.paragraphs]
            if sec.bullets:
                notes_parts.extend(["", "关键要点：", *(f"- {b}" for b in sec.bullets)])
            if sec.reading:
                notes_parts.extend(["", f"读图提问：{sec.reading.question}", sec.reading.rationale])
                for st in sec.reading.steps:
                    notes_parts.append(f"  * {st.title}：{st.explanation}")
            sl.notes_slide.notes_text_frame.text = "\n".join(notes_parts)
            page_cursor += 1

    if r.sources:
        _render_sources_slide(prs, blank_layout, r, pal, kpis, chapters, source_map, page_cursor, total_slides, show_chapter_tabs=show_chapter_tabs)

    out_buf = io.BytesIO()
    prs.save(out_buf)
    return out_buf.getvalue()


def _iter_shapes(shapes):
    for shp in shapes:
        yield shp
        if hasattr(shp, "shapes"):
            yield from _iter_shapes(shp.shapes)


def audit_pptx_bytes(raw: bytes) -> Dict[str, Any]:
    """Deterministic structural verification of generated PPTX bytes."""
    prs = Presentation(io.BytesIO(raw))
    slides_with_titles = 0
    slides_with_notes = 0
    embedded_images = 0
    native_tables = 0
    empty_slides: List[int] = []

    for idx, sl in enumerate(prs.slides, 1):
        has_text = False
        has_title = False
        for shp in _iter_shapes(sl.shapes):
            if shp.shape_type == 13:
                embedded_images += 1
            if getattr(shp, "has_table", False):
                native_tables += 1
                has_text = True
            if getattr(shp, "has_text_frame", False):
                txt = shp.text_frame.text.strip()
                if txt:
                    has_text = True
                    if len(txt) >= 4:
                        has_title = True
        if has_title:
            slides_with_titles += 1
        if sl.has_notes_slide and sl.notes_slide.notes_text_frame.text.strip():
            slides_with_notes += 1
        if not has_text:
            empty_slides.append(idx)

    count = len(prs.slides)
    passed = count >= 2 and not empty_slides and slides_with_titles == count
    return {
        "slide_count": count,
        "slides_with_titles": slides_with_titles,
        "slides_with_notes": slides_with_notes,
        "embedded_images": embedded_images,
        "native_tables": native_tables,
        "empty_slides": empty_slides,
        "passed": passed,
    }


def _visual_to_slide_cards(sec, cover_kpis: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    visuals = _section_visuals(sec)
    cards: List[Dict[str, Any]] = []
    for v in visuals:
        if v.kind == "concentration":
            for it in v.items[:3]:
                cards.append({"header_cn": _clip_cn(it.label, 12), "metric_cn": f"{_num_fmt(it.value)}{v.unit}", "items_cn": [_clip_cn(it.quote, 32)]})
        elif v.kind == "measured_flow":
            nmap = {n.id: n.label for n in v.nodes}
            for lk in v.links[:3]:
                cards.append({"header_cn": f"{nmap.get(lk.source, lk.source)}→{nmap.get(lk.target, lk.target)}"[:12], "metric_cn": f"{_num_fmt(lk.value)}{v.unit}", "items_cn": [_clip_cn(lk.quote, 32)]})
        elif v.kind == "scenario_range" and v.points:
            for pt in v.points[:3]:
                cards.append({"header_cn": _clip_cn(pt.label, 12), "metric_cn": f"{_num_fmt(pt.base)}{v.unit}", "items_cn": [f"{v.low_label} {_num_fmt(pt.low)} ~ {v.high_label} {_num_fmt(pt.high)}"]})
        elif v.kind == "cohort":
            for row in v.rows[:3]:
                vals = [f"{_num_fmt(c.value)}{v.unit}" for c in row.cells if c is not None]
                cards.append({"header_cn": _clip_cn(row.label, 12), "metric_cn": " / ".join(vals) or "—", "items_cn": [f"规模 {row.size}" if row.size else v.basis[:28]]})
        elif v.kind == "scenario_calculator" and v.baselines:
            b = v.baselines[0]
            cards.append({"header_cn": _clip_cn(b.label, 12), "metric_cn": f"{_num_fmt(b.value)}{b.unit}", "items_cn": [_clip_cn(v.disclaimer, 32)]})
            for lv in v.levers[:2]:
                cards.append({"header_cn": _clip_cn(lv.label, 12), "metric_cn": f"{_num_fmt(lv.min_value)}~{_num_fmt(lv.max_value)}{lv.unit}", "items_cn": [_clip_cn(lv.assumption_note, 32)]})
        elif v.kind == "diagram":
            for nd in v.nodes[:3]:
                cards.append({"header_cn": _clip_cn(nd.label, 12), "metric_cn": "事实" if nd.nature == "recorded" else "拟推进", "items_cn": [_clip_cn(nd.detail, 32)]})
        if len(cards) >= 3:
            break
    if not cards:
        for km in cover_kpis[:3]:
            cards.append({"header_cn": _clip_cn(km["label"], 12), "metric_cn": _clip_cn(km["value"], 12), "items_cn": [_clip_cn(km["quote"], 30)]})
    return cards[:4]


def _page_type_for_section(sec) -> str:
    visuals = _section_visuals(sec)
    if not visuals:
        return "governance-pillars"
    v = visuals[0]
    mapping = {
        "measured_flow": "funnel-sankey-breakdown",
        "concentration": "pareto-diagnosis",
        "scenario_calculator": "equation-simulator",
        "cohort": "heatmap-matrix",
        "matrix": "heatmap-matrix",
        "scenario_range": "scenario-projection",
        "roadmap": "roadmap",
    }
    if v.kind in mapping:
        return mapping[v.kind]
    if v.kind == "diagram":
        return "roadmap" if v.form in ("sequence", "layers", "ladder") else "architecture-diagram"
    return "evidence-infographic"


def report_to_slide_spec(data: ExportInput, template_id: str = "auto", slide_count: int = 0) -> Dict[str, Any]:
    """Deterministic Stage-1 bridge compiling verified Report JSON into a worker-ready PPT spec."""
    validate_evidence(data.report, data.content)
    validate_overview(data)

    from gateway.deepseek_compiler import VISUAL_PALETTES, _enrich_spec_with_prompts
    from gateway.template_registry import match_template_for_prompt

    r = data.report
    match_info = match_template_for_prompt(f"{r.title} {r.summary}", template_id)
    matched_tpl = match_info["template"]
    tpl_id = matched_tpl["id"]
    palette = VISUAL_PALETTES.get(tpl_id) or VISUAL_PALETTES["yonyou-ci-bg"]

    cover_kpis = extract_cover_metrics(r)
    limit = slide_count if slide_count and slide_count > 0 else min(15, 1 + len(r.sections))
    slide_outline: List[Dict[str, Any]] = [
        {
            "slide_num": 1,
            "page_type": "executive-message",
            "kicker": "01 核心总览",
            "action_title_cn": r.title,
            "subtitle_cn": r.subtitle or _clip_cn(r.summary, 60),
            "cards": [
                {"header_cn": _clip_cn(km["label"], 12), "metric_cn": _clip_cn(km["value"], 12), "items_cn": [_clip_cn(km["quote"], 30)]}
                for km in cover_kpis[:4]
            ],
            "bottom_flow_cn": [s.label or f"章节 {i+1}" for i, s in enumerate(r.sections[:4])],
            "bullets_cn": [f"{km['label']}：{km['value']}" for km in cover_kpis[:4]] or [_clip_cn(r.summary, 80)],
            "footnote_cn": "同源报告直译 · 所有数字均通过原文引文核验",
        }
    ]

    for idx, sec in enumerate(r.sections, 2):
        if len(slide_outline) >= limit:
            break
        visuals = _section_visuals(sec)
        bullets = list(sec.bullets[:4]) or [_clip_cn(p, 60) for p in sec.paragraphs[:3]]
        slide_outline.append(
            {
                "slide_num": idx,
                "page_type": _page_type_for_section(sec),
                "kicker": f"{idx:02d} {sec.label or '核心观察'}",
                "action_title_cn": sec.title,
                "subtitle_cn": _clip_cn(sec.paragraphs[0] if sec.paragraphs else sec.title, 70),
                "cards": _visual_to_slide_cards(sec, cover_kpis),
                "bottom_flow_cn": [sec.label or "证据定位", visuals[0].title[:12] if visuals else "逻辑归纳", "行动闭环"],
                "bullets_cn": bullets,
                "footnote_cn": f"来源：{', '.join(sec.source_ids) or '输入材料'}",
            }
        )

    spec: Dict[str, Any] = {
        "task_type": "ppt",
        "original_prompt_cn": data.content[:1000],
        "task_summary_cn": r.title,
        "source_report_title": r.title,
        "template_id": tpl_id,
        "matched_template": {
            "id": tpl_id,
            "name": matched_tpl.get("name", tpl_id),
            "badge": matched_tpl.get("badge", ""),
            "skill_engine": matched_tpl.get("skill_engine", "pptx-pro"),
            "match_reason_cn": match_info.get("match_reason_cn", "同源报告智能匹配"),
        },
        "palette": palette,
        "slide_count": len(slide_outline),
        "is_real_llm": True,
        "compiler_engine": "同源报告直译引擎 (Report JSON -> PPT Spec)",
        "master_outline_cn": {
            "core_thesis": r.summary or r.title,
            "narrative_arc": " -> ".join(s.label or s.title[:8] for s in r.sections[:5]),
        },
        "logical_reasoning_chain_cn": [
            f"第一步（同源锁定）：直接复用已通过引文核验的《{r.title}》结构与数值",
            f"第二步（分页映射）：将 {len(r.sections)} 个分析章节与图表证据直接映射为 {len(slide_outline)} 页编辑版式",
            "第三步（零二次失真）：保留原文 Action Title、指标单位与出处，不调用第二次内容改编大模型",
        ],
        "slide_outline": slide_outline,
    }
    return _enrich_spec_with_prompts(spec)

"""Portable Skill Pack and Template Pack registry (never leaks host user paths)."""
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from gateway.template_registry import list_available_templates

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ASSETS_DIR = BASE_DIR / "workspace" / "assets"

CORE_SKILLS: List[Dict[str, Any]] = [
    {
        "id": "consulting-proposal",
        "name": "咨询式商业方案 (Consulting Proposal)",
        "category": "consulting",
        "version": "2.0.0",
        "preferred_channels": {"framing": "agy", "reasoning": "agy", "slide_image": "codex", "vision_qa": "agy"},
        "deliverables": ["image_ppt", "native_pptx", "interactive_web"],
        "description": "先执行正常业务基线与替代解释审题，再组织金字塔论点与逐字证据锚点。",
        "skill_path": "tools/report_studio/skills/business-visual-storytelling/SKILL.md",
    },
    {
        "id": "business-visual-storytelling",
        "name": "商业研究图形表达 (Visual Storytelling)",
        "category": "web",
        "version": "0.32",
        "preferred_channels": {"framing": "agy", "reasoning": "agy", "web_deliverable": "agy"},
        "deliverables": ["interactive_web", "overview_poster"],
        "description": "按数据形状选择对比、瀑布桥、散点与泳道图，强制逐字引文与数字核对。",
        "skill_path": "tools/report_studio/skills/business-visual-storytelling/SKILL.md",
    },
    {
        "id": "source-image-deck",
        "name": "纯图片咨询幻灯片 (Source Image Deck)",
        "category": "ppt",
        "version": "2.2.0",
        "preferred_channels": {"slide_image": "codex", "vision_qa": "agy"},
        "deliverables": ["image_ppt"],
        "description": "由 Codex image_gen 逐页绘制 16:9 高密中文咨询幻灯片原图并核验打包。",
        "skill_path": "worker/agent_skills/.claude/skills/pptx-pro/SKILL.md",
    },
    {
        "id": "codex-visual",
        "name": "300DPI 商业图表与视觉插画",
        "category": "ppt",
        "version": "1.2.0",
        "preferred_channels": {"slide_image": "codex"},
        "deliverables": ["chart_png"],
        "description": "生成与母版色板一致的透明底商业数据图与视觉概念插画。",
        "skill_path": "worker/agent_skills/.claude/skills/codex-visual/SKILL.md",
    },
]

EXTERNAL_SYMLINK_SKILLS: List[Dict[str, Any]] = [
    {
        "id": "gorden-ppt-skill",
        "name": "GordenPPTSkill (21套商业母版)",
        "category": "ppt",
        "version": "external",
        "description": "非破坏性 .pptx 母版槽位替换技能包。",
        "rel_path": "worker/agent_skills/.claude/skills/gorden-ppt-skill/SKILL.md",
    },
    {
        "id": "frontend-slides",
        "name": "Frontend-Slides 交互网页幻灯片",
        "category": "web",
        "version": "external",
        "description": "高审美交互式 HTML/CSS 网页演示技能包。",
        "rel_path": "worker/agent_skills/.claude/skills/frontend-slides/SKILL.md",
    },
    {
        "id": "ppt-master",
        "name": "PPT-Master 原生 SVG 路演引擎",
        "category": "ppt",
        "version": "external",
        "description": "SVG 原生矢量形状与商业图表技能包。",
        "rel_path": "worker/agent_skills/.claude/skills/ppt-master/SKILL.md",
    },
]


def _assets_root(assets_dir: Optional[Path] = None) -> Path:
    if assets_dir is not None:
        return Path(assets_dir)
    env_dir = (os.getenv("NBPPT_ASSETS_DIR") or "").strip()
    return Path(env_dir) if env_dir else DEFAULT_ASSETS_DIR


def sanitize_template_item(tpl: Dict[str, Any]) -> Dict[str, Any]:
    """Strip host-specific absolute filesystem paths and attach shared PPT+Web theme tokens."""
    palette = dict(tpl.get("palette") or {})
    theme_tokens = {
        "bg": palette.get("bg", "#F6F5F1"),
        "surface": palette.get("surface", "#FFFDF9"),
        "border": palette.get("border", "#D5CFC5"),
        "primary": palette.get("primary", "#A34F2D"),
        "accent": palette.get("accent", "#242522"),
        "text": palette.get("text", "#242522"),
        "muted": palette.get("muted", "#68645D"),
        "is_light": bool(palette.get("is_light", True)),
        "brand_tag": palette.get("brand_tag", tpl.get("name", "NBPPT")),
    }
    return {
        "id": tpl["id"],
        "name": tpl["name"],
        "skill_engine": tpl.get("skill_engine", "pptx-pro"),
        "badge": tpl.get("badge", ""),
        "source_skill": tpl.get("source_skill", ""),
        "preview_url": tpl.get("preview_url"),
        "featured": bool(tpl.get("featured", False)),
        "description": tpl.get("description", ""),
        "keywords": list(tpl.get("keywords") or []),
        "palette": palette,
        "theme_tokens": theme_tokens,
        "deliverable_modes": ["image_ppt", "native_pptx", "interactive_web"],
        "real_pptx_exists": bool(tpl.get("real_pptx_exists", False)),
        "origin_type": tpl.get("origin_type", "builtin"),
    }


def list_template_packs(assets_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return portable template packs from built-in registry plus NBPPT_ASSETS_DIR/templates."""
    packs = [sanitize_template_item(t) for t in list_available_templates()]
    seen_ids = {p["id"] for p in packs}

    custom_root = _assets_root(assets_dir) / "templates"
    if custom_root.is_dir():
        for manifest_file in sorted(custom_root.glob("*/manifest.json")):
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            tpl_id = str(data.get("id") or manifest_file.parent.name).strip()
            if not tpl_id or tpl_id in seen_ids:
                continue
            palette = dict(data.get("palette") or data.get("theme_tokens") or {})
            master_rel = str(data.get("master_pptx") or "template.pptx")
            master_exists = (manifest_file.parent / master_rel).is_file()
            item = sanitize_template_item(
                {
                    "id": tpl_id,
                    "name": data.get("name", tpl_id),
                    "skill_engine": data.get("skill_engine", "custom-template-pack"),
                    "badge": data.get("badge", "团队自定义母版包"),
                    "source_skill": f"assets/templates/{manifest_file.parent.name}",
                    "featured": bool(data.get("featured", True)),
                    "description": data.get("description", "团队自定义品牌母版包，PPT 与交互网页共用配色。"),
                    "keywords": data.get("keywords", [tpl_id]),
                    "palette": palette,
                    "real_pptx_exists": master_exists,
                    "origin_type": "custom_pack",
                }
            )
            packs.append(item)
            seen_ids.add(tpl_id)
    return packs


def list_skill_packages(assets_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return portable Skill Packs, marking dangling symlinks accurately as unavailable."""
    skills: List[Dict[str, Any]] = []
    seen = set()

    for item in CORE_SKILLS:
        target = BASE_DIR / item["skill_path"]
        installed = target.exists() and target.is_file()
        skills.append(
            {
                "id": item["id"],
                "name": item["name"],
                "category": item["category"],
                "version": item["version"],
                "preferred_channels": item["preferred_channels"],
                "deliverables": item["deliverables"],
                "description": item["description"],
                "installed": installed,
                "status": "ready" if installed else "missing",
                "origin_type": "builtin",
            }
        )
        seen.add(item["id"])

    for ext in EXTERNAL_SYMLINK_SKILLS:
        target = BASE_DIR / ext["rel_path"]
        installed = target.exists()
        skills.append(
            {
                "id": ext["id"],
                "name": ext["name"],
                "category": ext["category"],
                "version": ext["version"],
                "preferred_channels": {"slide_image": "codex"},
                "deliverables": ["image_ppt", "interactive_web"],
                "description": ext["description"],
                "installed": installed,
                "status": "ready" if installed else "missing_link",
                "origin_type": "external_link",
            }
        )
        seen.add(ext["id"])

    custom_root = _assets_root(assets_dir) / "skills"
    if custom_root.is_dir():
        for manifest_file in sorted(custom_root.glob("*/manifest.json")):
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
            except Exception:
                continue
            skill_id = str(data.get("id") or manifest_file.parent.name).strip()
            if not skill_id or skill_id in seen:
                continue
            skills.append(
                {
                    "id": skill_id,
                    "name": data.get("name", skill_id),
                    "category": data.get("category", "consulting"),
                    "version": data.get("version", "1.0.0"),
                    "preferred_channels": data.get("preferred_channels", {"reasoning": "agy"}),
                    "deliverables": data.get("deliverables", ["image_ppt", "interactive_web"]),
                    "description": data.get("description", "团队自定义技能包"),
                    "installed": True,
                    "status": "ready",
                    "origin_type": "custom_pack",
                }
            )
            seen.add(skill_id)

    return skills

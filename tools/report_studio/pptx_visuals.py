"""Rich Publication-Grade Chart & Diagram Renderers for NB-PPT Exporter."""
from __future__ import annotations

import io
import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch, Patch, Polygon
import matplotlib.patheffects as patheffects
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches

FONT_SERIF = "Songti SC"
FONT_CJK = "Noto Sans CJK SC"
FONT_MONO = "Maple Mono NF CN"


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


def _mix_hex(hex_a: str, hex_b: str, weight_a: float) -> str:
    ra, ga, ba = _hex_to_rgb_tuple(hex_a)
    rb, gb, bb = _hex_to_rgb_tuple(hex_b)
    w = max(0.0, min(1.0, weight_a))
    return "#{:02x}{:02x}{:02x}".format(
        int(round(ra * w + rb * (1 - w))),
        int(round(ga * w + gb * (1 - w))),
        int(round(ba * w + bb * (1 - w))),
    )


def _parse_float(raw: Any) -> Optional[float]:
    if isinstance(raw, (int, float)) and math.isfinite(float(raw)):
        return float(raw)
    s = str(raw or "").strip().replace(",", "").replace("％", "%")
    m = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)\s*%?", s)
    if not m:
        return None
    try:
        val = float(m.group(1))
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _decimal_precision(values: Sequence[float]) -> int:
    dec = 0
    for val in values:
        if not math.isfinite(val):
            continue
        if abs(val - round(val)) > 1e-6:
            s = f"{val:.2f}".rstrip("0").rstrip(".")
            if "." in s:
                dec = max(dec, len(s.split(".", 1)[1]))
    return min(2, dec)


def _fmt_num(v: Any, decimals: Optional[int] = None) -> str:
    try:
        num = float(v)
    except (TypeError, ValueError):
        return str(v or "")
    if not math.isfinite(num):
        return str(v)
    if decimals is None:
        if abs(num - round(num)) < 1e-6:
            return f"{int(round(num)):,}"
        return f"{num:,.1f}"
    if decimals == 0:
        return f"{int(round(num)):,}"
    return f"{num:,.{decimals}f}"


def _clip_cn(text: str, max_chars: int) -> str:
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean) <= max_chars:
        return clean
    return clean[: max(1, max_chars - 1)].rstrip("，、；： ") + "…"


_NO_LINE_START = "，。、；：！？,.;:!?）)】》」』%"


_ALNUM = set("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_")
_NUM_SEP = set(".,:%+-→–-")


def _is_num_join(text: str, pos: int) -> bool:
    """Return True if splitting at `pos` would break inside a numeric/decimal/%/ASCII token or range."""
    if pos <= 0 or pos >= len(text):
        return False
    prev_ch, next_ch = text[pos - 1], text[pos]
    if prev_ch in _ALNUM and next_ch in _ALNUM:
        return True
    if prev_ch.isdigit() and next_ch in _NUM_SEP:
        return True
    if prev_ch in ".,:+-→–-" and next_ch.isdigit():
        return True
    if prev_ch in "→–-" and next_ch in _ALNUM:
        return True
    if prev_ch in "+-" and next_ch == ".":
        return True
    return False


def _wrap_cn(text: str, max_per_line: int = 8) -> str:
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean) <= max_per_line or clean.isascii() or re.fullmatch(r"[\d.\-–—/年月至]{3,12}(?:至今)?", clean):
        return clean
    if len(clean) <= max_per_line * 2 + 2:
        best_idx = math.ceil(len(clean) / 2)
        best_score = 1e9
        lo = max(2, len(clean) - max_per_line - 1)
        hi = min(max_per_line, len(clean) - 2)
        while hi + 1 <= len(clean) - 2 and (hi - max_per_line) < 2 and clean[hi] in _NO_LINE_START:
            hi += 1

        def _score_idx(idx: int) -> float:
            sc = abs(idx - len(clean) / 2.0)
            if _is_num_join(clean, idx):
                sc += 100.0
            if clean[idx] in _NO_LINE_START:
                sc += 80.0
            if clean[idx - 1] in "与和及、，,：:/·":
                sc -= 3.2
            if clean[idx] in "与和及":
                sc -= 3.0
            return sc

        for i in range(lo, hi + 1):
            score = _score_idx(i)
            if score < best_score:
                best_score = score
                best_idx = i
        if best_score >= 50.0:
            lo_w = max(2, lo - 4)
            hi_w = min(len(clean) - 2, hi + 4)
            for i in range(lo_w, hi_w + 1):
                score = _score_idx(i) + 12.0
                if score < best_score:
                    best_score = score
                    best_idx = i
        return clean[:best_idx] + "\n" + clean[best_idx:]
    cut = max_per_line
    orig_cut = cut
    while cut > 3 and _is_num_join(clean, cut):
        cut -= 1
    if _is_num_join(clean, cut):
        cut = orig_cut
    while cut < len(clean) - 2 and clean[cut] in _NO_LINE_START:
        cut += 1
    line1 = clean[:cut]
    rest = clean[cut:]
    line2 = rest[: max_per_line - 1] + "…" if len(rest) > max_per_line else rest
    return line1 + "\n" + line2


def _wrap_cn_multi(text: str, max_per_line: int = 12, max_lines: int = 3) -> str:
    clean = " ".join(str(text or "").replace("\r", " ").replace("\n", " ").split())
    if len(clean) <= max_per_line:
        return clean
    if max_lines >= 2 and len(clean) <= max_per_line * 2:
        return _wrap_cn(clean, max_per_line=max_per_line)
    lines: List[str] = []
    pos = 0
    while pos < len(clean) and len(lines) < max_lines:
        rem = len(clean) - pos
        if rem <= max_per_line:
            lines.append(clean[pos:])
            pos = len(clean)
            break
        if len(lines) == max_lines - 1:
            end_cut = pos + max_per_line - 1
            orig_end_cut = end_cut
            while end_cut > pos + 3 and _is_num_join(clean, end_cut):
                end_cut -= 1
            if _is_num_join(clean, end_cut):
                end_cut = orig_end_cut
            lines.append(clean[pos:end_cut].rstrip("，、；： ") + "…")
            pos = len(clean)
            break
        cut = pos + max_per_line
        picked_punct = False
        for back in range(0, min(4, max_per_line - 3)):
            idx = cut - back
            if idx < len(clean) and not _is_num_join(clean, idx) and clean[idx - 1] in "，、；：。,. /·":
                cut = idx
                picked_punct = True
                break
        if not picked_punct:
            orig_cut = cut
            while cut > pos + 3 and _is_num_join(clean, cut):
                cut -= 1
            if _is_num_join(clean, cut):
                cut = orig_cut
            elif 0 < len(clean) - cut <= 2 and cut - pos >= 6 and not _is_num_join(clean, cut - 2):
                cut -= 2
        while cut < len(clean) and clean[cut] in _NO_LINE_START:
            cut += 1
        lines.append(clean[pos:cut].strip())
        pos = cut
    return "\n".join(lines)


def _fig_to_png_bytes(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=280, facecolor=fig.get_facecolor())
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
    ax.grid(axis="y", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.60)
    ax.set_axisbelow(True)


def _halo(pal: Dict[str, Any], lw: float = 3.2):
    return [patheffects.withStroke(linewidth=lw, foreground=pal["bg"])]


# ---------------------------------------------------------------------------
# 1. Targets: Independent Per-Row Baseline -> Target Gap Tracks
# ---------------------------------------------------------------------------

def render_mpl_targets_bullet(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """Horizontal independent baseline-to-target gap tracks (never mixes units onto one axis)."""
    items = list(getattr(v, "items", None) or [])[:7]
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    ax.spines["left"].set_visible(False)
    ax.spines["bottom"].set_visible(False)
    ax.grid(visible=False)
    ax.set_xticks([])
    ax.tick_params(axis="y", length=0)

    n = max(1, len(items))
    ys = list(reversed(range(n)))
    ax.set_xlim(0.0, 1.0)
    ax.set_ylim(-0.6, n - 0.35)
    ax.set_yticks(ys)
    ax.set_yticklabels([_wrap_cn(it.label, 10) for it in items], fontsize=8.8, fontweight="bold", color=pal["ink"])
    halo = _halo(pal)

    for yy, it in zip(ys, items):
        direction = getattr(it, "direction", "neutral")
        t_col = pal["sage"] if direction == "up" else (pal["accent"] if direction == "down" else pal["ink"])
        b_num = _parse_float(it.baseline)
        t_num = _parse_float(it.target)

        ax.plot([0.04, 0.56], [yy, yy], color=pal["border"], linewidth=1.1, zorder=1)
        if b_num is not None and t_num is not None:
            if abs(t_num - b_num) < 1e-9:
                bx, tx = 0.24, 0.44
            elif (t_num > b_num and direction != "down") or direction == "up":
                bx, tx = 0.14, 0.48
            else:
                bx, tx = 0.48, 0.14
            ax.annotate(
                "",
                xy=(tx, yy),
                xytext=(bx, yy),
                arrowprops=dict(arrowstyle="-|>", color=t_col, lw=2.0, mutation_scale=12),
                zorder=3,
            )
            ax.scatter([bx], [yy], s=66, facecolor=pal["bg"], edgecolor=pal["muted"], linewidth=1.8, zorder=4)
            ax.scatter([tx], [yy], s=76, marker="D", facecolor=t_col, edgecolor=t_col, zorder=5)
            ax.text(bx, yy - 0.24, _clip_cn(str(it.baseline), 10), ha="center", va="top", fontsize=7.6, color=pal["muted"], zorder=6).set_path_effects(halo)
            ax.text(tx, yy + 0.22, _clip_cn(str(it.target), 10), ha="center", va="bottom", fontsize=7.9, fontweight="bold", color=t_col, zorder=6).set_path_effects(halo)
        else:
            ax.plot([0.14, 0.48], [yy, yy], color=pal["muted"], linestyle="--", linewidth=1.35, zorder=2)
            ax.text(
                0.14,
                yy,
                f" {_clip_cn(str(it.baseline), 8)} ",
                ha="center",
                va="center",
                fontsize=7.6,
                color=pal["muted"],
                bbox=dict(boxstyle="round,pad=0.22", facecolor=pal["surface"], edgecolor=pal["border"], lw=0.8),
                zorder=4,
            )
            ax.scatter([0.48], [yy], s=76, marker="D", facecolor=t_col, edgecolor=t_col, zorder=5)
            ax.text(0.48, yy + 0.22, _clip_cn(str(it.target), 10), ha="center", va="bottom", fontsize=7.9, fontweight="bold", color=t_col, zorder=6).set_path_effects(halo)

        unit_s = f" {it.unit}" if it.unit else ""
        readout = f"{_clip_cn(str(it.baseline), 10)} → {_clip_cn(str(it.target), 10)}{unit_s}"
        ax.text(0.61, yy, readout, ha="left", va="center", fontsize=8.5, fontweight="bold", color=pal["ink"], zorder=6).set_path_effects(halo)

    handles = [
        Line2D([0], [0], marker="o", linestyle="None", markersize=6.2, markerfacecolor=pal["bg"], markeredgecolor=pal["muted"], markeredgewidth=1.7, label="现状基线"),
        Line2D([0], [0], marker="D", linestyle="None", markersize=6.2, markerfacecolor=pal["sage"], markeredgecolor=pal["sage"], label="建议目标"),
    ]
    ax.legend(handles=handles, loc="upper right", bbox_to_anchor=(1.0, 1.13), ncol=2, frameon=False, fontsize=8.1, labelcolor=pal["muted"])
    fig.subplots_adjust(left=0.23, right=0.97, top=0.84, bottom=0.06)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 2. Roadmap: Multi-Lane Swimlane Gantt with Vertical Sub-Row Staggering
# ---------------------------------------------------------------------------

def render_mpl_roadmap_gantt(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """Multi-lane milestone Gantt chart; cleanly staggers crowded period cells."""
    periods = list(getattr(v, "periods", None) or [])
    ms = list(getattr(v, "milestones", None) or [])[:12]
    if not periods:
        periods = list(dict.fromkeys(m.period for m in ms)) or ["阶段一"]
    p_idx = {p: i for i, p in enumerate(periods)}

    lane_order = list(dict.fromkeys(m.lane for m in ms))[:6] or ["推进主线"]
    lane_slots: Dict[str, List[Tuple[Any, int]]] = {ln: [] for ln in lane_order}
    for m in ms:
        if m.lane not in lane_slots:
            continue
        col_key = m.period
        slot = sum(1 for other, _ in lane_slots[m.lane] if other.period == col_key)
        lane_slots[m.lane].append((m, slot))

    lane_heights: Dict[str, int] = {}
    for ln in lane_order:
        max_slot = max((s for _, s in lane_slots[ln]), default=0)
        lane_heights[ln] = max(1, min(4, max_slot + 1))

    y_centers: Dict[Tuple[str, int], float] = {}
    lane_bands: List[Tuple[str, float, float]] = []
    cursor = 0.0
    for ln in reversed(lane_order):
        lh = lane_heights[ln]
        band_h = max(1.0, lh * 0.86)
        y0, y1 = cursor, cursor + band_h
        lane_bands.append((ln, y0, y1))
        for s in range(lh):
            frac = (lh - s - 0.5) / lh
            y_centers[(ln, s)] = y0 + band_h * frac
        cursor = y1 + 0.14

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)
    ax.spines["left"].set_visible(False)
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=pal["border"], linestyle=":", linewidth=0.8, alpha=0.85)
    halo = _halo(pal)

    n_p = len(periods)
    max_x = max(1, n_p - 1)
    # Check whether labels sit to the right of the rightmost column
    needs_right_pad = any(p_idx.get(m.period, 0) >= n_p - 1 for m in ms)
    x_hi = max_x + (1.42 if needs_right_pad else 0.72)
    ax.set_xlim(-0.36, x_hi)
    ax.set_ylim(-0.15, max(1.2, cursor))

    for bi, (ln, y0, y1) in enumerate(lane_bands):
        if bi % 2 == 0:
            ax.axhspan(y0, y1, color=pal["surface"], alpha=0.9, zorder=0)
        ax.axhline(y0, color=pal["border"], linewidth=0.65, zorder=1)
    if lane_bands:
        ax.axhline(lane_bands[-1][2], color=pal["border"], linewidth=0.65, zorder=1)

    ax.set_yticks([(y0 + y1) / 2.0 for _, y0, y1 in lane_bands])
    ax.set_yticklabels([_wrap_cn(ln, 7) for ln, _, _ in lane_bands], fontsize=8.8, fontweight="bold", color=pal["ink"])
    ax.tick_params(axis="y", length=0)

    ax.set_xticks(list(range(n_p)))
    ax.set_xticklabels([_wrap_cn(p, 8) for p in periods], fontsize=8.6, color=pal["ink"])

    obs_col = pal["sage"]
    prop_col = pal["accent"]
    short_cap_max = 18 if n_p <= 3 else 12

    for ln in lane_order:
        lh = lane_heights[ln]
        for m, slot in lane_slots[ln]:
            row_slot = min(slot, lh - 1)
            yy = y_centers[(ln, row_slot)]
            x0 = float(p_idx.get(m.period, 0))
            x1 = float(p_idx[m.end_period]) if (getattr(m, "end_period", "") in p_idx) else x0
            is_obs = getattr(m, "status", "proposal") == "observed"
            col = obs_col if is_obs else prop_col
            cap = _clip_cn(m.label.split("｜")[0].strip(), short_cap_max)

            if x1 > x0 + 0.05:
                bar_h = 0.34
                rect = FancyBboxPatch(
                    (x0, yy - bar_h / 2.0),
                    x1 - x0,
                    bar_h,
                    boxstyle="round,pad=0.02,rounding_size=0.08",
                    facecolor=col if is_obs else pal["bg"],
                    edgecolor=col,
                    linewidth=1.5,
                    linestyle="-" if is_obs else "--",
                    alpha=0.88 if is_obs else 1.0,
                    zorder=4,
                )
                ax.add_patch(rect)
                txt_col = pal["bg"] if is_obs else pal["ink"]
                ax.text((x0 + x1) / 2.0, yy, cap, ha="center", va="center", fontsize=7.6, fontweight="bold", color=txt_col, zorder=5)
            else:
                marker = "o" if is_obs else "D"
                face = col if is_obs else pal["bg"]
                ax.scatter([x0], [yy], s=66, marker=marker, facecolor=face, edgecolor=col, linewidth=1.9, zorder=5)
                has_left_conflict = any(
                    other is not m and min(s2, lh - 1) == row_slot and p_idx.get(other.period, -1) == int(x0) - 1
                    for other, s2 in lane_slots[ln]
                )
                if x0 >= max_x and n_p >= 2 and not has_left_conflict and not needs_right_pad:
                    ax.text(x0 - 0.08, yy, cap, ha="right", va="center", fontsize=7.9, color=pal["ink"], zorder=6).set_path_effects(halo)
                else:
                    ax.text(x0 + 0.075, yy, cap, ha="left", va="center", fontsize=7.9, color=pal["ink"], zorder=6).set_path_effects(halo)

    handles = [
        Line2D([0], [0], marker="o", linestyle="None", markersize=6.2, markerfacecolor=obs_col, markeredgecolor=obs_col, label="已有证据"),
        Line2D([0], [0], marker="D", linestyle="None", markersize=6.2, markerfacecolor=pal["bg"], markeredgecolor=prop_col, markeredgewidth=1.8, label="规划建议"),
    ]
    ax.legend(handles=handles, loc="upper right", bbox_to_anchor=(1.0, 1.13), ncol=2, frameon=False, fontsize=8.1, labelcolor=pal["muted"])
    fig.subplots_adjust(left=0.16, right=0.97, top=0.84, bottom=0.13)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 3. Mechanism: Multi-Lane Causal Swimlane Architecture with Status Encoding
# ---------------------------------------------------------------------------

def render_mpl_mechanism_swimlane(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """Multi-lane stage-indexed causal dependency diagram (observed vs proposal vs unknown)."""
    lanes = list(getattr(v, "lanes", None) or []) or ["业务主线"]
    nodes = list(getattr(v, "nodes", None) or [])[:8]
    links = list(getattr(v, "links", None) or [])[:10]
    n_lanes = max(1, len(lanes))
    max_stage = max([getattr(nd, "stage", 0) for nd in nodes] + [1])

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    ax.set_facecolor(pal["bg"])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])

    is_narrow = figsize[0] < 6.2
    x_left = 1.15
    col_w = (2.48 if links else 2.20) if is_narrow else 2.15
    x_hi = x_left + (max_stage + 1) * col_w + 0.25
    lane_h = 2.0
    y_hi = n_lanes * lane_h
    ax.set_xlim(0.0, x_hi)
    ax.set_ylim(-0.35, y_hi + 0.44)

    for st in range(max_stage + 1):
        cx = x_left + (st + 0.5) * col_w
        ax.text(cx, y_hi + 0.10, f"阶段 {st + 1}", ha="center", va="bottom", fontsize=8.2, fontweight="bold", color=pal["muted"])
        if st > 0:
            ax.plot([x_left + st * col_w, x_left + st * col_w], [0.0, y_hi], color=pal["border"], linestyle=":", linewidth=0.75, zorder=1)

    for li, lname in enumerate(lanes):
        ry = (n_lanes - 1 - li) * lane_h
        if li % 2 == 0:
            ax.add_patch(FancyBboxPatch((0.02, ry + 0.04), x_hi - 0.08, lane_h - 0.08, boxstyle="round,pad=0.0,rounding_size=0.08", facecolor=pal["surface"], edgecolor="none", zorder=0))
        ax.plot([0.02, x_hi - 0.04], [ry, ry], color=pal["border"], linewidth=0.75, zorder=1)
        ax.text(0.56, ry + lane_h / 2.0, _wrap_cn(lname, 5), ha="center", va="center", fontsize=8.8, fontweight="bold", color=pal["ink"], zorder=3)
    ax.plot([0.02, x_hi - 0.04], [y_hi, y_hi], color=pal["border"], linewidth=0.75, zorder=1)

    cell_groups: Dict[Tuple[int, int], List[int]] = {}
    for idx, nd in enumerate(nodes):
        li = max(0, min(n_lanes - 1, getattr(nd, "lane", 0)))
        st = max(0, min(max_stage, getattr(nd, "stage", 0)))
        cell_groups.setdefault((li, st), []).append(idx)

    centers: Dict[int, Tuple[float, float, float, float]] = {}
    box_w = min(1.58 if is_narrow else 1.76, col_w * (0.64 if (is_narrow and links) else 0.80))
    for (li, st), grp in cell_groups.items():
        ry = (n_lanes - 1 - li) * lane_h
        cnt = len(grp)
        box_h = min(1.18, (lane_h - 0.24 - 0.14 * max(0, cnt - 1)) / max(1, cnt))
        total_gh = cnt * box_h + max(0, cnt - 1) * 0.14
        start_y = ry + (lane_h + total_gh) / 2.0 - box_h
        cx = x_left + (st + 0.5) * col_w
        for pos_i, nid in enumerate(grp):
            nd = nodes[nid]
            by = start_y - pos_i * (box_h + 0.14)
            bx = cx - box_w / 2.0
            centers[nid] = (cx, by + box_h / 2.0, box_w, box_h)
            status = getattr(nd, "status", "observed")
            if status == "observed":
                ec, fc, ls = pal["ink"], pal["bg"], "-"
            elif status == "proposal":
                ec, fc, ls = pal["accent"], pal["stone"], "--"
            else:
                ec, fc, ls = pal["muted"], pal["bg"], ":"
            patch = FancyBboxPatch(
                (bx, by),
                box_w,
                box_h,
                boxstyle="round,pad=0.02,rounding_size=0.10",
                facecolor=fc,
                edgecolor=ec,
                linewidth=1.45,
                linestyle=ls,
                zorder=4,
            )
            ax.add_patch(patch)
            lbl_fs = 7.4 if is_narrow else 8.3
            det_fs = 6.3 if is_narrow else 7.0
            ax.text(cx, by + box_h * 0.68, _clip_cn(nd.label, 9 if is_narrow else 11), ha="center", va="center", fontsize=lbl_fs, fontweight="bold", color=pal["ink"], zorder=5)
            ax.text(cx, by + box_h * 0.30, _clip_cn(nd.detail, 11 if is_narrow else 14), ha="center", va="center", fontsize=det_fs, color=pal["secondary_ink"], zorder=5)

    halo = _halo(pal, lw=2.8)
    for lk in links:
        o, t = getattr(lk, "origin", -1), getattr(lk, "to", -1)
        if o not in centers or t not in centers:
            continue
        x0, y0, w0, _ = centers[o]
        x1, y1, w1, _ = centers[t]
        sx, ex = x0 + w0 / 2.0 + 0.04, x1 - w1 / 2.0 - 0.04
        is_prop = getattr(nodes[t], "status", "observed") != "observed"
        acol = pal["accent"] if is_prop else pal["sage"]
        rad = 0.08 if abs(y1 - y0) > 0.2 else 0.0
        arr = FancyArrowPatch(
            (sx, y0),
            (ex, y1),
            arrowstyle="-|>,head_length=5,head_width=3.2",
            connectionstyle=f"arc3,rad={rad}",
            color=acol,
            linewidth=1.35,
            linestyle="--" if is_prop else "-",
            zorder=3,
        )
        ax.add_patch(arr)
        if getattr(lk, "label", ""):
            mx, my = (sx + ex) / 2.0, (y0 + y1) / 2.0 + (0.14 if rad >= 0 else -0.14)
            lk_fs = 6.3 if is_narrow else 7.2
            ax.text(mx, my, _clip_cn(lk.label, 6 if is_narrow else 8), ha="center", va="center", fontsize=lk_fs, fontweight="bold", color=acol, zorder=6).set_path_effects(halo)

    handles = [
        Patch(facecolor=pal["bg"], edgecolor=pal["ink"], linewidth=1.4, label="实框 已披露"),
        Patch(facecolor=pal["stone"], edgecolor=pal["accent"], linewidth=1.4, linestyle="--", label="虚框 拟建议"),
        Patch(facecolor=pal["bg"], edgecolor=pal["muted"], linewidth=1.4, linestyle=":", label="点框 待核实"),
    ]
    ax.legend(handles=handles, loc="lower right", bbox_to_anchor=(1.0, 1.01), ncol=3, frameon=False, fontsize=7.9, labelcolor=pal["muted"])
    fig.subplots_adjust(left=0.02, right=0.98, top=0.86, bottom=0.03)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 4. Worldmap: Clean Offline Geo Silhouette with Equal-Size Callouts
# ---------------------------------------------------------------------------

_WORLD_POLYS = [
    # North America
    [(-126, 52), (-100, 62), (-78, 52), (-74, 39), (-82, 26), (-98, 20), (-106, 26), (-122, 41)],
    # South America
    [(-78, 9), (-62, 10), (-36, -6), (-42, -23), (-58, -38), (-70, -52), (-76, -34), (-80, -6)],
    # Europe
    [(-9, 37), (-4, 53), (12, 59), (28, 66), (42, 62), (38, 46), (26, 39), (12, 42), (2, 37)],
    # Africa
    [(-16, 15), (-5, 35), (12, 36), (32, 31), (42, 12), (50, 11), (39, -11), (28, -32), (18, -34), (11, -16), (6, 4), (-13, 8)],
    # Asia
    [(38, 43), (58, 64), (95, 72), (138, 66), (156, 58), (136, 42), (123, 35), (120, 23), (108, 12), (100, 3), (96, 16), (78, 9), (66, 24), (50, 28), (36, 34)],
    # Australia
    [(114, -22), (129, -13), (144, -14), (153, -27), (148, -38), (136, -35), (116, -34)],
]

_COUNTRY_COORDS = {
    "RUS": (95.0, 60.0, "俄罗斯", (-32, 8)),
    "CHN": (106.0, 35.0, "中国", (18, 12)),
    "THA": (101.0, 15.0, "泰国", (-24, -15)),
    "AUS": (134.0, -25.0, "澳大利亚", (-26, -10)),
    "BRA": (-52.0, -14.0, "巴西", (-22, 12)),
    "ZAF": (25.0, -29.0, "南非", (22, -8)),
}


def render_mpl_worldmap_geo(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """Offline editorial continent silhouette with equal-size country pins & repelled callouts."""
    places = list(getattr(v, "places", None) or [])[:6]
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    ax.set_facecolor(pal["bg"])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.set_xlim(-142, 178)
    ax.set_ylim(-58, 78)

    for lat in (-30, 0, 30, 60):
        ax.axhline(lat, color=pal["border"], linestyle=":", linewidth=0.55, alpha=0.55, zorder=0)

    for pts in _WORLD_POLYS:
        ax.add_patch(Polygon(pts, closed=True, facecolor=pal["stone"], edgecolor=pal["border"], linewidth=0.85, zorder=1))

    for idx, p in enumerate(places):
        code = getattr(p, "country", "CHN")
        cx, cy, cn_name, (dx, dy) = _COUNTRY_COORDS.get(code, (105.0, 35.0, code, (20, 10)))
        ax.scatter([cx], [cy], s=92, facecolor=pal["accent"], edgecolor=pal["bg"], linewidth=1.8, zorder=5)
        tx = max(-126.0, min(145.0, cx + dx))
        ty = max(-48.0, min(68.0, cy + dy))
        ha = "left" if tx >= cx else "right"
        ax.plot([cx, tx], [cy, ty], color=pal["ink"], linewidth=0.95, zorder=4)
        lbl_txt = f"{cn_name} · {_clip_cn(p.label, 8)}\n{_clip_cn(str(p.value), 16)}"
        ax.text(
            tx,
            ty,
            lbl_txt,
            ha=ha,
            va="center",
            fontsize=7.7,
            fontweight="bold",
            color=pal["ink"],
            bbox=dict(boxstyle="round,pad=0.28", facecolor=pal["surface"], edgecolor=pal["accent"] if idx == 0 else pal["border"], lw=0.9),
            zorder=6,
        )

    ax.text(
        -130,
        -54,
        "注：节点等大标示，不同期间与币种数值不加总。",
        ha="left",
        va="bottom",
        fontsize=7.6,
        color=pal["muted"],
    )
    fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.02)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 5. Flow: Structured Process Diagram Cards
# ---------------------------------------------------------------------------

def render_mpl_process_flow(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """Crisp architectural horizontal/2-row step flow with directional arrows."""
    steps = list(getattr(v, "steps", None) or [])[:6]
    n = max(1, len(steps))
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    ax.set_facecolor(pal["bg"])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])

    cols = n if n <= 4 else 3
    rows = math.ceil(n / cols)
    ax.set_xlim(0.0, cols * 2.4 + 0.2)
    ax.set_ylim(0.0, rows * 2.1 + 0.2)

    bw, bh = 1.92, 1.48
    centers: List[Tuple[float, float]] = []
    for idx, st in enumerate(steps):
        ri, ci = divmod(idx, cols)
        cx = 0.2 + ci * 2.4 + bw / 2.0
        cy = (rows - 1 - ri) * 2.1 + 0.35 + bh / 2.0
        centers.append((cx, cy))
        col_top = pal["accent"] if idx == 0 else pal["sage"]
        bx, by = cx - bw / 2.0, cy - bh / 2.0
        ax.add_patch(FancyBboxPatch((bx, by), bw, bh, boxstyle="round,pad=0.02,rounding_size=0.08", facecolor=pal["surface"], edgecolor=pal["border"], linewidth=1.0, zorder=2))
        ax.plot([bx + 0.04, bx + bw - 0.04], [by + bh - 0.03, by + bh - 0.03], color=col_top, linewidth=2.4, zorder=3)
        ax.text(bx + 0.12, by + bh - 0.22, f"{idx + 1:02d}", ha="left", va="center", fontsize=8.8, fontweight="bold", color=col_top, zorder=4)
        ax.text(cx, cy - 0.08, _wrap_cn_multi(str(st), max_per_line=10, max_lines=4), ha="center", va="center", fontsize=8.2, color=pal["ink"], zorder=4)

    for idx in range(len(centers) - 1):
        x0, y0 = centers[idx]
        x1, y1 = centers[idx + 1]
        if abs(y0 - y1) < 0.1:
            ax.add_patch(FancyArrowPatch((x0 + bw / 2.0 + 0.04, y0), (x1 - bw / 2.0 - 0.04, y1), arrowstyle="-|>,head_length=5,head_width=3.2", color=pal["accent"], lw=1.4, zorder=3))
        else:
            # Orthogonal corridor routing between rows so diagonal never crosses intermediate boxes
            y_mid = (y0 - bh / 2.0 + y1 + bh / 2.0) / 2.0
            ax.plot([x0, x0, x1], [y0 - bh / 2.0 - 0.03, y_mid, y_mid], color=pal["accent"], linewidth=1.35, linestyle="-", zorder=3)
            ax.add_patch(FancyArrowPatch((x1, y_mid + 0.01), (x1, y1 + bh / 2.0 + 0.04), arrowstyle="-|>,head_length=5,head_width=3.2", color=pal["accent"], lw=1.35, zorder=3))

    fig.subplots_adjust(left=0.02, right=0.98, top=0.98, bottom=0.02)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 6. Smart Comparison: Horizontal Dumbbell (>=3 rows) OR Paired Column (<=2)
# ---------------------------------------------------------------------------

def render_mpl_comparison_smart(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    rows = list(getattr(v, "rows", None) or [])
    bef = [float(r.before.value) for r in rows]
    aft = [float(r.after.value) for r in rows]
    dec = _decimal_precision(bef + aft)
    halo = _halo(pal)

    max_lbl_len = max((len(str(r.label or "")) for r in rows), default=0)
    use_dumbbell = len(rows) >= 3 or max_lbl_len >= 8

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)

    if use_dumbbell and rows:
        ax.spines["left"].set_visible(False)
        ax.grid(axis="y", color=pal["border"], linestyle=":", linewidth=0.6, alpha=0.55)
        ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.60)
        ax.tick_params(axis="y", length=0)

        min_v = min(bef + aft + [0.0]) if min(bef + aft) < 0 else min(bef + aft)
        max_v = max(bef + aft)
        span_x = max(1e-6, max_v - min_v) if max_v != min_v else max(1.0, abs(max_v) * 0.35)
        ax.set_xlim(min_v - span_x * 0.16, max_v + span_x * 0.44)
        ys = list(reversed(range(len(rows))))
        ax.set_ylim(-0.6, len(rows) - 0.35)
        ax.set_yticks(ys)
        ax.set_yticklabels([_wrap_cn(r.label, 10) for r in rows], fontsize=8.8, fontweight="bold", color=pal["ink"])

        deltas = [a - b for b, a in zip(bef, aft)]
        max_abs_idx = max(range(len(deltas)), key=lambda i: abs(deltas[i])) if deltas else 0

        for i, (yy, b, a, d) in enumerate(zip(ys, bef, aft, deltas)):
            s_col = pal["accent"] if i == max_abs_idx else pal["sage"]
            if abs(a - b) > 1e-6:
                ax.annotate("", xy=(a, yy), xytext=(b, yy), arrowprops=dict(arrowstyle="-|>", color=s_col, lw=2.1, mutation_scale=11), zorder=3)
            ax.scatter([b], [yy], s=66, facecolor=pal["bg"], edgecolor=pal["muted"], linewidth=1.9, zorder=4)
            ax.scatter([a], [yy], s=74, facecolor=s_col, edgecolor=s_col, zorder=5)

            close_pair = abs(a - b) < span_x * 0.16
            if close_pair:
                ax.text(b, yy - 0.22, _fmt_num(b, dec), ha="center", va="top", fontsize=7.8, color=pal["muted"], zorder=6).set_path_effects(halo)
                ax.text(a, yy + 0.22, _fmt_num(a, dec), ha="center", va="bottom", fontsize=8.2, fontweight="bold", color=s_col, zorder=6).set_path_effects(halo)
            else:
                b_ha = "right" if a >= b else "left"
                b_dx = -span_x * 0.03 if a >= b else span_x * 0.03
                a_ha = "left" if a >= b else "right"
                a_dx = span_x * 0.03 if a >= b else -span_x * 0.03
                ax.text(b + b_dx, yy, _fmt_num(b, dec), ha=b_ha, va="center", fontsize=8.0, color=pal["muted"], zorder=6).set_path_effects(halo)
                ax.text(a + a_dx, yy, _fmt_num(a, dec), ha=a_ha, va="center", fontsize=8.3, fontweight="bold", color=s_col, zorder=6).set_path_effects(halo)

            sign = "+" if d > 0 else ""
            d_txt = f"Δ {sign}{_fmt_num(d, dec)}"
            ax.text(
                max_v + span_x * 0.24,
                yy,
                d_txt,
                ha="left",
                va="center",
                fontsize=8.3,
                fontweight="bold" if i == max_abs_idx else "normal",
                color=pal["accent"] if i == max_abs_idx else pal["ink"],
                zorder=6,
            ).set_path_effects(halo)

        handles = [
            Line2D([0], [0], marker="o", linestyle="None", markersize=6.2, markerfacecolor=pal["bg"], markeredgecolor=pal["muted"], markeredgewidth=1.8, label=v.before_label),
            Line2D([0], [0], marker="o", linestyle="None", markersize=6.4, markerfacecolor=pal["accent"], markeredgecolor=pal["accent"], label=v.after_label),
        ]
        ax.legend(handles=handles, frameon=False, ncol=2, loc="upper right", bbox_to_anchor=(1.0, 1.13), fontsize=8.2)
        ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
        fig.subplots_adjust(left=0.25, right=0.96, top=0.84, bottom=0.14)
        return _fig_to_png_bytes(fig)

    xs = list(range(len(rows)))
    w = 0.34
    muted_bar = _mix_hex(pal["muted"], pal["bg"], 0.48 if pal.get("is_night") else 0.35)
    max_v = max(bef + aft + [1.0])
    min_v = min(bef + aft + [0.0])
    span_y = max(1.0, max_v - min_v)
    ax.set_ylim(min_v - span_y * 0.14 if min_v < 0 else 0, max_v + span_y * 0.34)
    ax.bar([x - w / 2 for x in xs], bef, width=w, color=muted_bar, edgecolor="none", label=v.before_label, zorder=3)
    ax.bar([x + w / 2 for x in xs], aft, width=w, color=pal["accent"], edgecolor="none", label=v.after_label, zorder=3)
    deltas = [a - b for b, a in zip(bef, aft)]
    max_abs_d_idx = max(range(len(deltas)), key=lambda i: abs(deltas[i])) if deltas else 0
    for i, (x, b, a, d) in enumerate(zip(xs, bef, aft, deltas)):
        ax.text(x - w / 2, b + span_y * 0.025, _fmt_num(b, dec), ha="center", va="bottom", fontsize=8.4, color=pal["secondary_ink"], zorder=5).set_path_effects(halo)
        ax.text(x + w / 2, a + span_y * 0.025, _fmt_num(a, dec), ha="center", va="bottom", fontsize=8.6, fontweight="bold", color=pal["accent"], zorder=5).set_path_effects(halo)
        top_pair = max(b, a) + span_y * 0.12
        sign = "+" if d > 0 else ""
        is_best = i == max_abs_d_idx
        ax.text(
            x,
            top_pair,
            f"Δ {sign}{_fmt_num(d, dec)}",
            ha="center",
            va="bottom",
            fontsize=8.3,
            fontweight="bold" if is_best else "normal",
            color=pal["accent"] if is_best else pal["sage"],
            zorder=6,
        ).set_path_effects(halo)
    ax.set_xticks(xs)
    ax.set_xticklabels([_wrap_cn(r.label, 7) for r in rows], fontsize=9.0, color=pal["ink"])
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
    ax.legend(frameon=False, ncol=2, loc="upper right", bbox_to_anchor=(1.0, 1.13), fontsize=8.4)
    fig.subplots_adjust(left=0.11, right=0.95, top=0.84, bottom=0.22)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 7. Smart Bar: Diverging +/- Zero-Axis vs Horizontal Ranked vs Vertical
# ---------------------------------------------------------------------------

def render_mpl_bar_smart(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    pts = list(getattr(v, "points", None) or [])
    vals = [float(p.value) for p in pts]
    dec = _decimal_precision(vals)
    halo = _halo(pal)
    muted_bar = _mix_hex(pal["muted"], pal["bg"], 0.48 if pal.get("is_night") else 0.35)
    min_v = min(vals) if vals else 0.0
    max_v = max(vals) if vals else 1.0
    max_lbl_len = max((len(str(p.label or "")) for p in pts), default=0)

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)

    unit_sfx = f" {v.unit}" if v.unit and len(str(v.unit)) <= 6 else ""
    max_val_chars = max((len(_fmt_num(val, dec)) + len(unit_sfx) + (1 if val > 0 else 0) for val in vals), default=4)

    # Diverging bars when both positive and negative magnitudes appear
    if vals and min_v < 0 < max_v:
        ys = list(reversed(range(len(pts))))
        cols = [pal["sage"] if val >= 0 else pal["accent"] for val in vals]
        ax.barh(ys, vals, height=0.54, color=cols, edgecolor="none", alpha=0.90, zorder=3)
        ax.axvline(0.0, color=pal["ink"], linewidth=1.15, zorder=4)
        ax.spines["left"].set_visible(False)
        ax.spines["bottom"].set_visible(False)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.55)
        span_x = max(1.0, max_v - min_v)
        hpad = span_x * min(0.54, 0.24 + max_val_chars * 0.018)
        ax.set_xlim(min_v - hpad, max_v + hpad)
        ax.set_yticks(ys)
        ax.set_yticklabels([_wrap_cn(p.label, 11) for p in pts], fontsize=9.0, color=pal["ink"])
        ax.tick_params(axis="y", length=0)
        for yy, val in zip(ys, vals):
            off = span_x * 0.028
            sign = "+" if val > 0 else ""
            div_sfx = f" {v.unit}" if v.unit and len(str(v.unit)) <= 5 else ""
            ax.text(
                val + (off if val >= 0 else -off),
                yy,
                f"{sign}{_fmt_num(val, dec)}{div_sfx}",
                ha="left" if val >= 0 else "right",
                va="center",
                fontsize=8.9,
                fontweight="bold",
                color=pal["sage"] if val >= 0 else pal["accent"],
                zorder=5,
            ).set_path_effects(halo)
        ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
        fig.subplots_adjust(left=0.27, right=0.96, top=0.92, bottom=0.17)
        return _fig_to_png_bytes(fig)

    has_emph = any(bool(getattr(p, "emphasis", False)) for p in pts)
    max_idx = max(range(len(vals)), key=lambda i: abs(vals[i])) if vals else 0
    colors = [pal["accent"] if (getattr(p, "emphasis", False) or (not has_emph and i == max_idx)) else muted_bar for i, p in enumerate(pts)]
    horiz = len(pts) >= 5 or max_lbl_len >= 9
    if horiz:
        ys = list(reversed(range(len(pts))))
        ax.barh(ys, vals, height=0.54, color=colors, edgecolor="none", alpha=0.90, zorder=3)
        ax.spines["left"].set_color(pal["border"])
        ax.spines["bottom"].set_visible(False)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.55, alpha=0.55)
        lo_v, hi_v = min(vals + [0.0]), max(vals + [1.0])
        span_x = max(1.0, hi_v - lo_v)
        rpad = span_x * min(0.62, 0.24 + max_val_chars * 0.022)
        ax.set_xlim(lo_v - span_x * 0.20 if lo_v < 0 else 0, hi_v + rpad)
        ax.set_yticks(ys)
        ax.set_yticklabels([_wrap_cn(p.label, 12) for p in pts], fontsize=9.1, color=pal["ink"])
        ax.set_xlabel(v.unit or "", fontsize=8.8, color=pal["muted"])
        for yy, val in zip(ys, vals):
            pad_x = span_x * 0.025
            ax.text(
                val + (pad_x if val >= 0 else -pad_x),
                yy,
                f"{_fmt_num(val, dec)}{unit_sfx}",
                ha="left" if val >= 0 else "right",
                va="center",
                fontsize=9.0,
                fontweight="bold",
                color=pal["ink"],
                zorder=5,
            ).set_path_effects(halo)
        fig.subplots_adjust(left=0.28, right=0.96, top=0.92, bottom=0.17)
        return _fig_to_png_bytes(fig)

    xs = list(range(len(pts)))
    ax.bar(xs, vals, width=0.46, color=colors, edgecolor="none", alpha=0.90, zorder=3)
    lo_v, hi_v = min(vals + [0.0]), max(vals + [1.0])
    span_y = max(1.0, hi_v - lo_v)
    ax.set_ylim(lo_v - span_y * 0.16 if lo_v < 0 else 0, hi_v + span_y * 0.24)
    for x, val in zip(xs, vals):
        off = span_y * 0.03
        ax.text(x, val + (off if val >= 0 else -off), _fmt_num(val, dec), ha="center", va="bottom" if val >= 0 else "top", fontsize=9.3, fontweight="bold", color=pal["ink"], zorder=5).set_path_effects(halo)
    ax.set_xticks(xs)
    ax.set_xticklabels([_wrap_cn(p.label, 8) for p in pts], fontsize=9.1, color=pal["ink"])
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
    fig.subplots_adjust(left=0.11, right=0.95, top=0.91, bottom=0.22)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 8. Smart MultiSeries: Shared-Scale Small-Multiples (3-5 lines) + Line + Bar
# ---------------------------------------------------------------------------

def render_mpl_multiseries_smart(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    all_labels = list(getattr(v, "categories", None) or [p.label for s in v.series for p in s.points if p is not None])
    uniq = list(dict.fromkeys(all_labels))
    all_vals = [float(p.value) for s in v.series for p in s.points if p is not None]
    dec = _decimal_precision(all_vals)
    min_data = min(all_vals) if all_vals else 0.0
    max_v = max(all_vals + [1.0]) if all_vals else 1.0
    min_v = 0.0 if (0.0 <= min_data <= max_v * 0.35) else min_data
    span_y = max(1e-6, max_v - min_v) if max_v != min_v else max(1.0, abs(max_v) * 0.25)
    display = getattr(v, "display", "line")
    colors = [pal["accent"], pal["sage"], pal["ink"], pal["secondary_ink"], pal["muted"]]
    muted_bar = _mix_hex(pal["muted"], pal["bg"], 0.48 if pal.get("is_night") else 0.35)
    halo = _halo(pal)

    # Small-Multiples Panel Grid for 3..5 long line series (preserves None gaps & shared Y scale)
    if display == "line" and 3 <= len(v.series) <= 5 and len(uniq) >= 4:
        n_s = len(v.series)
        ncols = 3 if n_s == 3 else (2 if n_s == 4 else 3)
        nrows = math.ceil(n_s / ncols)
        fig, axes = plt.subplots(nrows, ncols, figsize=figsize, facecolor=pal["bg"], squeeze=False)
        flat_axes = [axes[r][c] for r in range(nrows) for c in range(ncols)]
        y_lo = max(0.0, min_v - span_y * 0.16) if min_data >= 0 else min_v - span_y * 0.18
        y_hi = max_v + span_y * 0.28

        # Precompute series xy segment maps (splitting cleanly at None gaps)
        series_maps = []
        for s in v.series[:5]:
            pts_map = {p.label: float(p.value) for p in s.points if p is not None}
            segs: List[Tuple[List[int], List[float]]] = []
            cur_x: List[int] = []
            cur_y: List[float] = []
            for xi, cat in enumerate(uniq):
                if cat in pts_map:
                    cur_x.append(xi)
                    cur_y.append(pts_map[cat])
                elif cur_x:
                    segs.append((cur_x, cur_y))
                    cur_x, cur_y = [], []
            if cur_x:
                segs.append((cur_x, cur_y))
            series_maps.append((s, segs, pts_map))

        tick_idxs = [0, len(uniq) - 1] if len(uniq) >= 2 else [0]
        if len(uniq) >= 5:
            tick_idxs = [0, len(uniq) // 2, len(uniq) - 1]

        for idx, ax in enumerate(flat_axes):
            if idx >= n_s:
                ax.set_visible(False)
                continue
            _style_mpl_ax(ax, pal)
            ax.set_ylim(y_lo, y_hi)
            ax.set_xlim(-0.25, max(1, len(uniq) - 1) + 0.35)
            # Ghost curves of peer series
            for peer_i, (_, psegs, _) in enumerate(series_maps):
                if peer_i == idx:
                    continue
                for sx, sy in psegs:
                    ax.plot(sx, sy, color=pal["border"], linewidth=0.95, alpha=0.80, zorder=2)

            s_obj, active_segs, pts_map = series_maps[idx]
            col = pal["accent"] if idx == 0 else pal["sage"]
            all_px: List[int] = []
            all_py: List[float] = []
            for sx, sy in active_segs:
                ax.plot(sx, sy, color=col, linewidth=2.1, marker="o", markersize=3.8, zorder=4)
                if min_data >= 0 and len(sx) >= 2:
                    ax.fill_between(sx, y_lo, sy, color=col, alpha=0.07, zorder=1)
                all_px.extend(sx)
                all_py.extend(sy)

            if all_px:
                ax.text(all_px[0], all_py[0] + span_y * 0.08, _fmt_num(all_py[0], dec), ha="left", va="bottom", fontsize=7.6, color=pal["muted"], zorder=5).set_path_effects(halo)
                if len(all_px) >= 2:
                    ax.text(all_px[-1], all_py[-1] + span_y * 0.08, _fmt_num(all_py[-1], dec), ha="right", va="bottom", fontsize=8.0, fontweight="bold", color=col, zorder=5).set_path_effects(halo)

            ax.set_title(_clip_cn(s_obj.label, 14), loc="left", fontsize=8.8, fontweight="bold", color=pal["ink"], pad=4)
            ax.set_xticks(tick_idxs)
            ax.set_xticklabels([_clip_cn(uniq[ti], 8) for ti in tick_idxs], fontsize=7.4, color=pal["muted"])
            if idx % ncols != 0:
                ax.tick_params(axis="y", labelleft=False)
            else:
                ax.tick_params(axis="y", labelsize=7.6)

        fig.suptitle(f"共享坐标尺度对比（单位：{v.unit}）", x=0.04, y=0.98, ha="left", fontsize=8.2, color=pal["muted"])
        fig.subplots_adjust(left=0.08, right=0.97, top=0.86, bottom=0.11, wspace=0.16, hspace=0.38)
        return _fig_to_png_bytes(fig)

    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    _style_mpl_ax(ax, pal)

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
                        ax.text(xi + offset, val + span_y * 0.025, _fmt_num(val, dec), ha="center", va="bottom", fontsize=8.0, fontweight="bold", color=pal["ink"], zorder=5).set_path_effects(halo)
        ax.set_xticks(xs)
        ax.set_xticklabels([_wrap_cn(u, 8) for u in uniq], fontsize=8.8, color=pal["ink"])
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
        segs: List[Tuple[List[int], List[float]]] = []
        cx: List[int] = []
        cy: List[float] = []
        last_xy: Optional[Tuple[int, float]] = None
        for i, lbl in enumerate(uniq):
            if lbl in pts_map:
                cx.append(i)
                cy.append(pts_map[lbl])
                last_xy = (i, pts_map[lbl])
            elif cx:
                segs.append((cx, cy))
                cx, cy = [], []
        if cx:
            segs.append((cx, cy))
        if not segs:
            continue
        col = colors[si % len(colors)]
        for xs, ys in segs:
            ax.plot(xs, ys, color=col, linewidth=2.3 if si == 0 else (1.9 if si == 1 else 1.5), linestyle="--" if si == 2 else "-", marker="o", markersize=5.0, markerfacecolor=pal["bg"] if si > 0 else col, markeredgecolor=col, zorder=5 - si)
        if last_xy:
            right_endpoints.append((last_xy[0], last_xy[1], _clip_cn(s.label, 12), col))

    right_endpoints.sort(key=lambda t: t[1])
    min_gap = span_y * 0.11
    adj_ys: List[float] = []
    for _, y_raw, _, _ in right_endpoints:
        yy = y_raw
        if adj_ys and yy - adj_ys[-1] < min_gap:
            yy = adj_ys[-1] + min_gap
        adj_ys.append(yy)
    for (rx, y_raw, slbl, col), yy in zip(right_endpoints, adj_ys):
        ax.text(rx + 0.10, yy, f"{slbl} ({_fmt_num(y_raw, dec)})", ha="left", va="center", fontsize=8.3, fontweight="bold", color=col, zorder=6).set_path_effects(halo)
    ax.set_xticks(range(len(uniq)))
    ax.set_xticklabels([_wrap_cn(u, 6) for u in uniq], fontsize=8.8, color=pal["ink"])
    ax.set_ylabel(v.unit or "", fontsize=9.0, color=pal["muted"])
    fig.subplots_adjust(left=0.11, right=0.96, top=0.92, bottom=0.22)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 9. Relation Graph: Tiered Architectural Node-and-Edge Diagram
# ---------------------------------------------------------------------------

def render_mpl_relation_graph(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (7.2, 4.05)) -> bytes:
    """True visual node-and-edge network for Diagram(form='relation') with >=3 nodes & >=2 edges."""
    nodes = list(getattr(v, "nodes", None) or [])[:7]
    edges = list(getattr(v, "edges", None) or [])[:10]
    n = len(nodes)
    fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
    ax.set_facecolor(pal["bg"])
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])

    # Assign column depth cleanly via BFS from node 0
    adj: Dict[int, List[int]] = {i: [] for i in range(n)}
    for ed in edges:
        if 0 <= ed.origin < n and 0 <= ed.target < n:
            adj[ed.origin].append(ed.target)
            adj[ed.target].append(ed.origin)
    depth: Dict[int, int] = {0: 0}
    queue = [0]
    while queue:
        u = queue.pop(0)
        for w_i in adj[u]:
            if w_i not in depth:
                depth[w_i] = depth[u] + 1
                queue.append(w_i)
    for i in range(n):
        if i not in depth:
            depth[i] = 1

    # Collapse if bipartite or >3 depth tiers
    tiers_raw: Dict[int, List[int]] = {}
    for i in range(n):
        tiers_raw.setdefault(depth[i], []).append(i)
    tier_keys = sorted(tiers_raw)
    if len(tier_keys) > 3:
        merged: Dict[int, List[int]] = {0: tiers_raw[0], 1: [], 2: []}
        for k in tier_keys[1:]:
            merged[1 if k == 1 else 2].extend(tiers_raw[k])
        tiers = [merged[0], merged[1], merged[2]]
    else:
        tiers = [tiers_raw[k] for k in tier_keys]
    tiers = [t for t in tiers if t]
    n_cols = max(1, len(tiers))

    x_span = 10.0
    y_span = 6.2
    ax.set_xlim(0.0, x_span)
    ax.set_ylim(0.0, y_span)

    col_step = x_span / n_cols
    box_w = min(2.65, col_step * (0.62 if n_cols >= 3 else 0.68))
    centers: Dict[int, Tuple[float, float, float, float]] = {}
    halo = _halo(pal, lw=2.6)

    for ci, col_nodes in enumerate(tiers):
        cx = (ci + 0.5) * col_step
        cnt = len(col_nodes)
        box_h = min(1.85, (y_span - 0.55 - 0.35 * max(0, cnt - 1)) / max(1, cnt))
        total_h = cnt * box_h + max(0, cnt - 1) * 0.35
        top_y = (y_span + total_h) / 2.0 - box_h
        for ri, nid in enumerate(col_nodes):
            nd = nodes[nid]
            by = top_y - ri * (box_h + 0.35)
            bx = cx - box_w / 2.0
            cy = by + box_h / 2.0
            centers[nid] = (cx, cy, box_w, box_h)

            is_prop = getattr(nd, "nature", "recorded") == "proposed"
            is_exc = any(tok in (nd.detail + nd.label + (nd.scope or "")) for tok in ("排除", "不含", "不计", "高风险"))
            tone = pal["accent"] if (is_prop or is_exc) else pal["sage"]
            fc = pal["stone"] if (nid == 0 or is_exc) else pal["surface"]
            patch = FancyBboxPatch(
                (bx, by),
                box_w,
                box_h,
                boxstyle="round,pad=0.03,rounding_size=0.10",
                facecolor=fc,
                edgecolor=tone,
                linewidth=1.5 if (nid == 0 or is_exc) else 1.15,
                linestyle="--" if is_prop else "-",
                zorder=4,
            )
            ax.add_patch(patch)
            ax.plot([bx + 0.06, bx + box_w - 0.06], [by + box_h - 0.03, by + box_h - 0.03], color=tone, linewidth=2.4, zorder=5)
            scope_s = _clip_cn(nd.scope or ("排除项" if is_exc else ("拟推进" if is_prop else "已核验")), 8)
            ax.text(bx + 0.12, by + box_h - 0.22, f"{nid + 1:02d} · {scope_s}", ha="left", va="center", fontsize=7.2, fontweight="bold", color=tone, zorder=5)
            ax.text(cx, by + box_h * 0.62, _clip_cn(nd.label, 12), ha="center", va="center", fontsize=9.0, fontweight="bold", color=pal["ink"], zorder=5)
            detail_txt = _wrap_cn_multi(nd.detail, max_per_line=12, max_lines=3)
            ax.text(cx, by + box_h * 0.27, detail_txt, ha="center", va="center", fontsize=7.0, linespacing=1.18, color=pal["secondary_ink"], zorder=5)

    seen_pair_cnt: Dict[Tuple[int, int], int] = {}
    for ei, ed in enumerate(edges):
        o, t = ed.origin, ed.target
        if o not in centers or t not in centers:
            continue
        x0, y0, w0, h0 = centers[o]
        x1, y1, w1, h1 = centers[t]
        if abs(x0 - x1) < 0.25:
            sx, sy = x0, y0 - (h0 / 2.0 + 0.05 if y0 > y1 else -(h0 / 2.0 + 0.05))
            ex, ey = x1, y1 + (h1 / 2.0 + 0.05 if y0 > y1 else -(h1 / 2.0 + 0.05))
            rad = 0.22
        elif x0 < x1:
            sx, sy = x0 + w0 / 2.0 + 0.05, y0
            ex, ey = x1 - w1 / 2.0 - 0.05, y1
            rad = 0.0
        else:
            sx, sy = x0 - w0 / 2.0 - 0.05, y0
            ex, ey = x1 + w1 / 2.0 + 0.05, y1
            rad = 0.0
        pair = (min(o, t), max(o, t))
        seen_pair_cnt[pair] = seen_pair_cnt.get(pair, 0) + 1
        is_seq = getattr(ed, "meaning", "related") == "sequence"
        is_prop_edge = getattr(nodes[t], "nature", "recorded") == "proposed"
        ecol = pal["accent"] if (is_prop_edge or is_seq) else pal["secondary_ink"]
        ax.add_patch(
            FancyArrowPatch(
                (sx, sy),
                (ex, ey),
                arrowstyle="-|>,head_length=5,head_width=3.2" if is_seq or ed.meaning == "authorizes" else "-",
                connectionstyle=f"arc3,rad={rad}",
                color=ecol,
                linewidth=1.35,
                linestyle="--" if is_prop_edge else "-",
                zorder=3,
            )
        )
        if ed.label:
            mx, my = (sx + ex) / 2.0, (sy + ey) / 2.0
            lbl_s = _clip_cn(ed.label, 10)
            lbl_txt = _wrap_cn(lbl_s, max_per_line=5) if len(lbl_s) >= 6 else lbl_s
            ax.text(
                mx,
                my,
                lbl_txt,
                ha="center",
                va="center",
                fontsize=6.9,
                fontweight="bold",
                color=ecol,
                bbox=dict(boxstyle="round,pad=0.14", facecolor=pal["bg"], edgecolor="none", alpha=0.94),
                zorder=6,
            )

    fig.subplots_adjust(left=0.01, right=0.99, top=0.98, bottom=0.02)
    return _fig_to_png_bytes(fig)


# ---------------------------------------------------------------------------
# 10. Matrix Smart Companion Mini-Chart (Diverging Delta or % Bullet Progress)
# ---------------------------------------------------------------------------

def render_mpl_matrix_companion(v, pal: Dict[str, Any], figsize: Tuple[float, float] = (3.46, 2.66)) -> Optional[Tuple[str, bytes]]:
    """Derive a clean companion chart from a numeric matrix when same-column units allow; return None if mixed."""
    cols = list(getattr(v, "columns", None) or [])
    rows = list(getattr(v, "rows", None) or [])
    if not cols or len(rows) < 2:
        return None
    halo = _halo(pal)

    # Pattern A: Signed change/delta column across >=3 rows in identical unit
    for ci in range(len(cols) - 1, -1, -1):
        col = cols[ci]
        parsed: List[Tuple[str, float, bool]] = []
        signed_cnt = 0
        for rw in rows[:6]:
            if ci >= len(rw.cells):
                continue
            raw_s = str(rw.cells[ci].value or "").strip()
            val = _parse_float(raw_s)
            if val is not None:
                if raw_s.startswith(("+", "-")):
                    signed_cnt += 1
                parsed.append((rw.label, val, bool(rw.emphasis)))
        if len(parsed) >= 3 and signed_cnt >= 2:
            dec = _decimal_precision([x[1] for x in parsed])
            vals = [x[1] for x in parsed]
            fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
            _style_mpl_ax(ax, pal)
            ax.spines["left"].set_visible(False)
            ax.spines["bottom"].set_visible(False)
            ax.grid(axis="y", visible=False)
            ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.5, alpha=0.5)
            ys = list(reversed(range(len(parsed))))
            lo_v, hi_v = min(vals + [0.0]), max(vals + [0.0])
            span_x = max(1.0, hi_v - lo_v)
            ax.set_xlim(lo_v - span_x * 0.34, hi_v + span_x * 0.34)
            ax.set_yticks(ys)
            ax.set_yticklabels([_clip_cn(lbl, 6) for lbl, _, _ in parsed], fontsize=8.0, color=pal["ink"])
            ax.tick_params(axis="y", length=0)
            ax.axvline(0.0, color=pal["ink"], linewidth=1.0, zorder=4)
            bar_cols = [pal["sage"] if val >= 0 else pal["accent"] for _, val, _ in parsed]
            ax.barh(ys, vals, height=0.52, color=bar_cols, edgecolor="none", alpha=0.90, zorder=3)
            for yy, (_, val, _) in zip(ys, parsed):
                sign = "+" if val > 0 else ""
                off = span_x * 0.035
                ax.text(val + (off if val >= 0 else -off), yy, f"{sign}{_fmt_num(val, dec)}", ha="left" if val >= 0 else "right", va="center", fontsize=8.0, fontweight="bold", color=pal["sage"] if val >= 0 else pal["accent"], zorder=5).set_path_effects(halo)
            unit_s = f" ({col.unit})" if col.unit else ""
            ax.set_xlabel(f"{col.label}{unit_s}", fontsize=7.8, color=pal["muted"])
            fig.subplots_adjust(left=0.25, right=0.96, top=0.93, bottom=0.19)
            col_lbl_clean = str(col.label or "").strip()
            title_s = f"{col_lbl_clean}图解" if col_lbl_clean.endswith(("变动", "变化", "调整", "增减")) else f"{col_lbl_clean}变动图解"
            return (title_s, _fig_to_png_bytes(fig))

    # Pattern B: Paired/Single '%' progress columns (values in 0..150%)
    pct_cols: List[Tuple[int, Any, List[float]]] = []
    for ci, col in enumerate(cols):
        c_unit = str(getattr(col, "unit", "") or "").strip()
        vals_col: List[float] = []
        ok = True
        for rw in rows[:6]:
            if ci >= len(rw.cells):
                ok = False
                break
            raw_s = str(rw.cells[ci].value or "").strip()
            if c_unit != "%" and "%" not in raw_s:
                ok = False
                break
            val = _parse_float(raw_s)
            if val is None or not (0.0 <= val <= 150.0):
                ok = False
                break
            vals_col.append(val)
        if ok and len(vals_col) >= 2:
            pct_cols.append((ci, col, vals_col))

    if pct_cols:
        use_cols = pct_cols[:2]
        dec = _decimal_precision([v for _, _, vs in use_cols for v in vs])
        fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
        _style_mpl_ax(ax, pal)
        ax.spines["left"].set_visible(False)
        ax.spines["bottom"].set_visible(False)
        ax.grid(axis="y", visible=False)
        ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.5, alpha=0.5)
        n_r = len(rows[:6])
        ys = list(reversed(range(n_r)))
        ax.set_xlim(0.0, 124.0)
        ax.set_yticks(ys)
        ax.set_yticklabels([_clip_cn(rw.label, 6) for rw in rows[:6]], fontsize=8.2, fontweight="bold", color=pal["ink"])
        ax.tick_params(axis="y", length=0)
        ax.axvline(100.0, color=pal["muted"], linestyle="--", linewidth=1.0, zorder=2)

        muted_fill = _mix_hex(pal["muted"], pal["bg"], 0.42 if pal.get("is_night") else 0.25)
        if len(use_cols) == 2:
            c1, col1, vs1 = use_cols[0]
            c2, col2, vs2 = use_cols[1]
            for yy, rw, v1, v2 in zip(ys, rows[:6], vs1, vs2):
                bcol = pal["accent"] if rw.emphasis else pal["sage"]
                ax.barh(yy + 0.16, v1, height=0.28, color=bcol, edgecolor="none", alpha=0.92, zorder=4, label=col1.label if yy == ys[0] else "")
                ax.barh(yy - 0.16, v2, height=0.28, color=muted_fill, edgecolor="none", alpha=0.90, zorder=3, label=col2.label if yy == ys[0] else "")
                ax.text(v1 + 2.0, yy + 0.16, f"{_fmt_num(v1, dec)}%", ha="left", va="center", fontsize=7.6, fontweight="bold", color=bcol, zorder=5).set_path_effects(halo)
                ax.text(v2 + 2.0, yy - 0.16, f"{_fmt_num(v2, dec)}%", ha="left", va="center", fontsize=7.4, color=pal["muted"], zorder=5).set_path_effects(halo)
            ax.legend(frameon=False, ncol=2, loc="upper right", bbox_to_anchor=(1.0, 1.15), fontsize=7.4)
        else:
            _, col1, vs1 = use_cols[0]
            for yy, rw, v1 in zip(ys, rows[:6], vs1):
                bcol = pal["accent"] if rw.emphasis else pal["sage"]
                ax.barh(yy, v1, height=0.48, color=bcol, edgecolor="none", alpha=0.90, zorder=3)
                ax.text(v1 + 2.5, yy, f"{_fmt_num(v1, dec)}%", ha="left", va="center", fontsize=8.0, fontweight="bold", color=bcol, zorder=5).set_path_effects(halo)
        ax.set_xlabel("占目标比例 (%)", fontsize=7.8, color=pal["muted"])
        fig.subplots_adjust(left=0.26, right=0.95, top=0.82 if len(use_cols) == 2 else 0.92, bottom=0.19)
        return ("达成进度对照", _fig_to_png_bytes(fig))

    # Pattern C: Single comparable numeric column across >=3 rows
    for ci, col in enumerate(cols):
        comp_pts: List[Tuple[str, float, bool]] = []
        for rw in rows[:6]:
            if ci >= len(rw.cells):
                continue
            cell = rw.cells[ci]
            if not getattr(cell, "comparable", False):
                continue
            val = _parse_float(cell.value)
            if val is not None:
                comp_pts.append((rw.label, val, bool(rw.emphasis)))
        if len(comp_pts) >= 3:
            dec = _decimal_precision([x[1] for x in comp_pts])
            vals = [x[1] for x in comp_pts]
            fig, ax = plt.subplots(figsize=figsize, facecolor=pal["bg"])
            _style_mpl_ax(ax, pal)
            ax.spines["left"].set_visible(False)
            ax.grid(axis="y", visible=False)
            ax.grid(axis="x", color=pal["border"], linestyle="-", linewidth=0.5, alpha=0.5)
            ys = list(reversed(range(len(comp_pts))))
            hi_v = max([abs(x) for x in vals] + [1.0])
            ax.set_xlim(0.0, hi_v * 1.28)
            ax.set_yticks(ys)
            ax.set_yticklabels([_clip_cn(lbl, 6) for lbl, _, _ in comp_pts], fontsize=8.0, color=pal["ink"])
            ax.tick_params(axis="y", length=0)
            for yy, (_, val, emp) in zip(ys, comp_pts):
                dcol = pal["accent"] if emp else pal["sage"]
                ax.plot([0.0, val], [yy, yy], color=dcol if emp else pal["border"], linewidth=1.4, zorder=2)
                ax.scatter([val], [yy], s=52, facecolor=dcol, edgecolor=dcol, zorder=4)
                ax.text(val + hi_v * 0.03, yy, _fmt_num(val, dec), ha="left", va="center", fontsize=7.9, fontweight="bold" if emp else "normal", color=dcol, zorder=5).set_path_effects(halo)
            ax.set_xlabel(f"{col.label}" + (f" ({col.unit})" if col.unit else ""), fontsize=7.8, color=pal["muted"])
            fig.subplots_adjust(left=0.25, right=0.95, top=0.92, bottom=0.19)
            return (f"{col.label}可比对比", _fig_to_png_bytes(fig))

    return None


# ---------------------------------------------------------------------------
# 11. Native PPTX Renderers (Membership, Evidence Dossier, Car, Diagram Forms)
# ---------------------------------------------------------------------------

def render_native_membership_matrix(slide, v, x, y, w, h, pal: Dict[str, Any], prim: Dict[str, Any]) -> None:
    """Native rule-only dot matrix for Membership(sets, items) without fake heat/scores."""
    sets = list(getattr(v, "sets", None) or [])[:6]
    items = list(getattr(v, "items", None) or [])[:7]
    if not sets or not items:
        return
    text_box = prim["text_box"]
    hairline = prim["hairline"]
    style_cell = prim["table_cell"]
    fit_cell = prim["fit_cell_pt"]

    text_box(slide, x, y, w, Inches(0.24), "● 明确涉及    ✕ 明确排除    ○ 未明确（沉默不作排除）", size_pt=8.0, color_hex=pal["muted"], align=PP_ALIGN.RIGHT)
    ty = y + Inches(0.28)
    avail_h = max(Inches(1.2), h - Inches(0.30))
    tbl_h = min(avail_h, Inches(0.46 * (len(items) + 1)))
    tbl = slide.shapes.add_table(len(items) + 1, len(sets) + 1, x, ty, w, tbl_h).table

    w0 = int(w * 0.34)
    wc = int((w - w0) / len(sets))
    tbl.columns[0].width = w0
    for si in range(len(sets)):
        tbl.columns[1 + si].width = wc

    style_cell(tbl.cell(0, 0), "对象 / 组件", bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=9.0, bold=True)
    for si, sname in enumerate(sets):
        style_cell(tbl.cell(0, 1 + si), _clip_cn(sname, 10), bg_hex=pal["stone"], fg_hex=pal["ink"], size_pt=8.4, bold=True, align=PP_ALIGN.CENTER)

    sym_map = {
        "included": ("●", pal["accent"], True),
        "excluded": ("✕", pal["ink"], True),
        "unknown": ("○", pal["muted"], False),
    }
    for ri, it in enumerate(items, 1):
        bg = pal["bg"] if ri % 2 else pal["surface"]
        lbl_txt = f"{it.label}"
        style_cell(tbl.cell(ri, 0), lbl_txt, bg_hex=bg, fg_hex=pal["ink"], size_pt=fit_cell(lbl_txt, w0, 8.8), bold=True)
        rel_map = {r.set_index: r.relation for r in (getattr(it, "relations", None) or [])}
        for si in range(len(sets)):
            rel = rel_map.get(si, "unknown")
            sym, col_h, bld = sym_map.get(rel, ("○", pal["muted"], False))
            style_cell(tbl.cell(ri, 1 + si), sym, bg_hex=bg, fg_hex=col_h, size_pt=12.0, bold=bld, align=PP_ALIGN.CENTER)

    hairline(slide, x, ty, w, Inches(0.018), pal["ink"])
    hairline(slide, x, ty + tbl_h, w, Inches(0.015), pal["ink"])


def render_native_evidence_dossier(slide, v, x, y, w, h, pal: Dict[str, Any], prim: Dict[str, Any]) -> None:
    """Open faceted card grid distinguishing recorded / proposed / unresolved evidence."""
    items = list(getattr(v, "items", None) or [])[:6]
    if not items:
        return
    rect = prim["rect"]
    hairline = prim["hairline"]
    text_box = prim["text_box"]

    cols = 3 if len(items) >= 5 else (2 if len(items) >= 3 else max(1, len(items)))
    rows = math.ceil(len(items) / cols)
    gap_x = Inches(0.20)
    gap_y = Inches(0.16)
    cw = (w - gap_x * (cols - 1)) / cols
    ch = (h - gap_y * max(0, rows - 1)) / max(1, rows)

    badge_map = {
        "recorded": ("材料记载", pal["sage"]),
        "proposed": ("方案建议", pal["accent"]),
        "unresolved": ("待核实", pal["muted"]),
    }
    for idx, it in enumerate(items):
        ri, ci = divmod(idx, cols)
        cx = x + ci * (cw + gap_x)
        cy = y + ri * (ch + gap_y)
        nat = getattr(it, "nature", "recorded")
        tag, tone = badge_map.get(nat, ("材料记载", pal["sage"]))
        rect(slide, cx, cy, cw, ch, fill_hex=pal["surface"])
        hairline(slide, cx, cy, cw, Inches(0.022), tone)
        text_box(slide, cx + Inches(0.10), cy + Inches(0.08), Inches(0.36), Inches(0.22), f"{idx + 1:02d}", size_pt=8.4, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        text_box(slide, cx + Inches(0.46), cy + Inches(0.08), cw - Inches(0.56), Inches(0.22), tag, size_pt=7.8, color_hex=tone, bold=True, align=PP_ALIGN.RIGHT)
        text_box(slide, cx + Inches(0.10), cy + Inches(0.32), cw - Inches(0.20), Inches(0.32), _clip_cn(it.label, 16), size_pt=10.2, color_hex=pal["ink"], bold=True)
        text_box(slide, cx + Inches(0.10), cy + Inches(0.66), cw - Inches(0.20), max(Inches(0.32), ch - Inches(0.72)), _clip_cn(it.detail, 64), size_pt=8.6, color_hex=pal["secondary_ink"], line_spacing=1.28)


def render_native_vehicle_board(slide, v, x, y, w, h, pal: Dict[str, Any], prim: Dict[str, Any]) -> None:
    """Telemetry metric ledger tiles for Car(metrics)."""
    metrics = list(getattr(v, "metrics", None) or [])[:6]
    if not metrics:
        return
    rect = prim["rect"]
    hairline = prim["hairline"]
    text_box = prim["text_box"]

    cols = 3 if len(metrics) >= 5 else 2
    rows = math.ceil(len(metrics) / cols)
    gap_x = Inches(0.20)
    gap_y = Inches(0.18)
    cw = (w - gap_x * (cols - 1)) / cols
    ch = (h - gap_y * max(0, rows - 1)) / max(1, rows)
    for idx, cm in enumerate(metrics):
        ri, ci = divmod(idx, cols)
        cx = x + ci * (cw + gap_x)
        cy = y + ri * (ch + gap_y)
        tone = pal["accent"] if idx == 0 else pal["sage"]
        rect(slide, cx, cy, cw, ch, fill_hex=pal["surface"])
        hairline(slide, cx, cy, cw, Inches(0.022), tone)
        text_box(slide, cx + Inches(0.12), cy + Inches(0.10), cw - Inches(0.24), Inches(0.22), f"{idx + 1:02d}  ·  {_clip_cn(cm.label, 14)}", size_pt=8.2, color_hex=pal["muted"], bold=True)
        val_s = str(cm.value or "")
        v_pt = 20.0 if len(val_s) <= 8 else (15.5 if len(val_s) <= 14 else 12.5)
        text_box(slide, cx + Inches(0.12), cy + Inches(0.36), cw - Inches(0.24), max(Inches(0.46), ch - Inches(0.48)), _clip_cn(val_s, 22), size_pt=v_pt, color_hex=tone if idx == 0 else pal["ink"], anchor=MSO_ANCHOR.MIDDLE, font_name=FONT_SERIF)


def render_native_diagram_forms(slide, v, x, y, w, h, pal: Dict[str, Any], prim: Dict[str, Any]) -> None:
    """Dedicated geometric layout for Diagram(form='sequence' | 'layers' | 'ladder')."""
    nodes = list(getattr(v, "nodes", None) or [])[:5]
    edges = list(getattr(v, "edges", None) or [])
    if not nodes:
        return
    form = getattr(v, "form", "sequence")
    rect = prim["rect"]
    hairline = prim["hairline"]
    line_seg = prim["line_segment"]
    text_box = prim["text_box"]

    if form == "layers":
        n = len(nodes)
        gap_y = Inches(0.14)
        lh = (h - gap_y * max(0, n - 1)) / max(1, n)
        narrow = w < Inches(6.6)
        scope_w = Inches(0.86) if narrow else Inches(1.10)
        lbl_x = x + Inches(0.12) + scope_w + Inches(0.06)
        lbl_w = Inches(1.52) if narrow else Inches(1.85)
        det_x = lbl_x + lbl_w + Inches(0.08)
        det_w = max(Inches(1.80), x + w - det_x - Inches(0.10))
        lbl_pt = 9.4 if narrow else 10.2
        lbl_max = 10 if narrow else 12
        det_pt = 8.1 if narrow else 8.6
        det_max = 42 if narrow else 54
        for idx, nd in enumerate(nodes):
            ly = y + idx * (lh + gap_y)
            is_prop = getattr(nd, "nature", "recorded") == "proposed"
            tone = pal["accent"] if is_prop else pal["sage"]
            rect(slide, x, ly, w, lh, fill_hex=pal["stone"] if idx == 0 else pal["surface"])
            hairline(slide, x, ly, Inches(0.042), lh, tone)
            scope_s = nd.scope or f"层级 {idx + 1}"
            text_box(slide, x + Inches(0.12), ly + Inches(0.06), scope_w, lh - Inches(0.12), _clip_cn(scope_s, 8), size_pt=8.2, color_hex=tone, bold=True, anchor=MSO_ANCHOR.MIDDLE)
            text_box(slide, lbl_x, ly + Inches(0.06), lbl_w, lh - Inches(0.12), _clip_cn(nd.label, lbl_max), size_pt=lbl_pt, color_hex=pal["ink"], bold=True, anchor=MSO_ANCHOR.MIDDLE)
            text_box(slide, det_x, ly + Inches(0.06), det_w, lh - Inches(0.12), _clip_cn(nd.detail, det_max), size_pt=det_pt, color_hex=pal["secondary_ink"], anchor=MSO_ANCHOR.MIDDLE, line_spacing=1.22)
        return

    if form == "ladder":
        n = len(nodes)
        gap_x = Inches(0.18)
        cw = (w - gap_x * max(0, n - 1)) / max(1, n)
        bot_y = y + h
        for idx, nd in enumerate(nodes):
            frac_h = 0.48 + (0.52 * idx / max(1, n - 1)) if n > 1 else 0.85
            ch = h * frac_h
            cx = x + idx * (cw + gap_x)
            cy = bot_y - ch
            is_prop = getattr(nd, "nature", "recorded") == "proposed"
            tone = pal["accent"] if is_prop else pal["sage"]
            rect(slide, cx, cy, cw, ch, fill_hex=pal["surface"])
            hairline(slide, cx, cy, cw, Inches(0.026), tone)
            text_box(slide, cx + Inches(0.08), cy + Inches(0.08), cw - Inches(0.16), Inches(0.22), f"L{idx + 1} · {nd.scope or '梯级'}", size_pt=7.8, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
            text_box(slide, cx + Inches(0.08), cy + Inches(0.32), cw - Inches(0.16), Inches(0.42), _clip_cn(nd.label, 10), size_pt=10.0, color_hex=pal["ink"], bold=True)
            text_box(slide, cx + Inches(0.08), cy + Inches(0.76), cw - Inches(0.16), max(Inches(0.32), ch - Inches(0.84)), _clip_cn(nd.detail, 42), size_pt=8.2, color_hex=pal["secondary_ink"], line_spacing=1.24)
        return

    # sequence: Responsive horizontal or 2-column Z-flow step cards
    n = len(nodes)
    edge_map = {ed.origin: ed.label for ed in edges}
    if n >= 4 and w < Inches(7.0):
        cols = 2
        rows = math.ceil(n / cols)
        gap_x = Inches(0.70)
        gap_y = Inches(0.40)
        cw = (w - gap_x) / 2.0
        ch = min(Inches(1.56), (h - gap_y * max(0, rows - 1)) / max(1, rows))
        top_pad = max(Inches(0), (h - (ch * rows + gap_y * max(0, rows - 1))) / 2.0)
        for idx, nd in enumerate(nodes):
            ri, ci = divmod(idx, cols)
            cx = x + ci * (cw + gap_x)
            cy = y + top_pad + ri * (ch + gap_y)
            is_prop = getattr(nd, "nature", "recorded") == "proposed"
            tone = pal["accent"] if is_prop else pal["sage"]
            rect(slide, cx, cy, cw, ch, fill_hex=pal["surface"])
            hairline(slide, cx, cy, cw, Inches(0.022), tone)
            text_box(slide, cx + Inches(0.09), cy + Inches(0.06), cw - Inches(0.18), Inches(0.20), f"STEP {idx + 1:02d}", size_pt=7.8, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
            text_box(slide, cx + Inches(0.09), cy + Inches(0.27), cw - Inches(0.18), Inches(0.34), _clip_cn(nd.label, 14), size_pt=9.6, color_hex=pal["ink"], bold=True)
            text_box(slide, cx + Inches(0.09), cy + Inches(0.62), cw - Inches(0.18), max(Inches(0.32), ch - Inches(0.68)), _clip_cn(nd.detail, 46), size_pt=8.1, color_hex=pal["secondary_ink"], line_spacing=1.22)
            if ci == 0 and idx + 1 < n:
                ax0 = cx + cw + Inches(0.04)
                ax1 = cx + cw + gap_x - Inches(0.04)
                mid_y = cy + ch / 2.0
                line_seg(slide, ax0, mid_y, ax1, mid_y, color_hex=pal["accent"], width_pt=1.4, dashed=False)
                text_box(slide, ax0, mid_y - Inches(0.26), gap_x - Inches(0.08), Inches(0.22), "→", size_pt=9.8, color_hex=pal["accent"], bold=True, align=PP_ALIGN.CENTER)
                elbl = edge_map.get(idx, "")
                if elbl:
                    text_box(slide, ax0 - Inches(0.06), mid_y + Inches(0.05), gap_x + Inches(0.04), Inches(0.42), _clip_cn(elbl, 10), size_pt=7.2, color_hex=pal["muted"], align=PP_ALIGN.CENTER, line_spacing=1.15)
            elif ci == 1 and idx + 1 < n:
                mid_corridor_y = cy + ch + (gap_y - Inches(0.26)) / 2.0
                elbl = edge_map.get(idx, "")
                bridge_s = f"↓ {_clip_cn(elbl, 12)}" if elbl else "↓ 接续下一阶段"
                text_box(slide, x, mid_corridor_y, w, Inches(0.26), bridge_s, size_pt=7.8, color_hex=pal["accent"], bold=True, align=PP_ALIGN.CENTER)
        return

    gap_x = Inches(0.38)
    cw = (w - gap_x * max(0, n - 1)) / max(1, n)
    ch = min(Inches(2.40), h * 0.78)
    cy = y + (h - ch) / 2.0
    mid_y = cy + ch / 2.0
    for idx, nd in enumerate(nodes):
        cx = x + idx * (cw + gap_x)
        is_prop = getattr(nd, "nature", "recorded") == "proposed"
        tone = pal["accent"] if is_prop else pal["sage"]
        rect(slide, cx, cy, cw, ch, fill_hex=pal["surface"])
        hairline(slide, cx, cy, cw, Inches(0.024), tone)
        text_box(slide, cx + Inches(0.08), cy + Inches(0.08), cw - Inches(0.16), Inches(0.22), f"STEP {idx + 1:02d}", size_pt=8.0, color_hex=tone, bold=True, font_name=FONT_MONO, ea_name=FONT_CJK)
        text_box(slide, cx + Inches(0.08), cy + Inches(0.32), cw - Inches(0.16), Inches(0.46), _clip_cn(nd.label, 12), size_pt=10.0, color_hex=pal["ink"], bold=True)
        text_box(slide, cx + Inches(0.08), cy + Inches(0.80), cw - Inches(0.16), max(Inches(0.36), ch - Inches(0.88)), _clip_cn(nd.detail, 48), size_pt=8.4, color_hex=pal["secondary_ink"], line_spacing=1.26)
        if idx < n - 1:
            ax0 = cx + cw + Inches(0.03)
            ax1 = cx + cw + gap_x - Inches(0.03)
            line_seg(slide, ax0, mid_y, ax1, mid_y, color_hex=pal["accent"], width_pt=1.5, dashed=False)
            text_box(slide, ax0 - Inches(0.04), mid_y - Inches(0.28), gap_x, Inches(0.24), "→", size_pt=10.5, color_hex=pal["accent"], bold=True, align=PP_ALIGN.CENTER)
            elbl = edge_map.get(idx, "")
            if elbl:
                text_box(slide, ax0 - Inches(0.14), mid_y + Inches(0.06), gap_x + Inches(0.24), Inches(0.36), _clip_cn(elbl, 9), size_pt=7.2, color_hex=pal["muted"], align=PP_ALIGN.CENTER)

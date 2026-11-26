"""Validation, item counting, and design recommendations for advanced consulting visuals."""

CONSULTING_KINDS = {
    "concentration",
    "cohort",
    "scenario_range",
    "measured_flow",
    "scenario_calculator",
}


def consulting_item_count(visual) -> int | None:
    kind = getattr(visual, "kind", "")
    if kind == "concentration":
        return len(visual.items)
    if kind == "cohort":
        return len(visual.rows)
    if kind == "scenario_range":
        return len(visual.points)
    if kind == "measured_flow":
        return len(visual.links)
    if kind == "scenario_calculator":
        return len(visual.outputs)
    return None


def recommend_consulting_visual(section_index: int, visual_index: int, visual) -> dict | None:
    kind = getattr(visual, "kind", "")
    mapping = {
        "concentration": (
            "pareto_concentration",
            "按原始贡献量降序绘制柱条与累计占比折线，识别头部集中漏损或收入来源。",
            "占比由当前清单加总计算；未列出项不隐式补足 100%。",
        ),
        "cohort": (
            "cohort_heatmap",
            "按同期群行与周期列展示留存或转化走势，缺失单元格保持空缺。",
            "不同队列基数不同，颜色深浅不代表绝对规模。",
        ),
        "scenario_range": (
            "scenario_fan",
            "用下限、中性与上限区间带呈现测算分布，避免把区间压缩成伪精确单值。",
            "情景上下界仅表示给定前提下的推演范围，不构成承诺结果。",
        ),
        "measured_flow": (
            "sankey_flow",
            "按实测流向值编码各阶段通道宽度，解释转化或分流结构。",
            "仅包含材料已测量的通道；未闭合流向保持真实留空。",
        ),
        "scenario_calculator": (
            "what_if_sandbox",
            "锁定原文基线与白名单公式，支持调整假设杠杆实时测算推演区间。",
            "模拟推演结果用于敏感性讨论，不视为已实现经营业绩。",
        ),
    }
    if kind not in mapping:
        return None
    recipe, reason, caveat = mapping[kind]
    return {
        "section_index": section_index,
        "visual_index": visual_index,
        "recipe": recipe,
        "reason": reason,
        "caveat": caveat,
    }


def validate_consulting_visual(visual, path: str, check, refs) -> None:
    kind = visual.kind
    if kind == "concentration":
        labels = [item.label.strip() for item in visual.items]
        if len(set(labels)) != len(labels) or any(not x for x in labels):
            raise ValueError("帕累托贡献图项目名称必须非空且不重复。")
        if any(item.value < 0 for item in visual.items):
            raise ValueError("帕累托贡献图只接受非负贡献值。")
        if sum(item.value for item in visual.items) <= 0:
            raise ValueError("帕累托贡献图总贡献量必须大于 0。")
        for idx, item in enumerate(visual.items):
            check(format(item.value, ".15g"), item.quote, path=f"{path}/items/{idx}")
            refs(item.source_ids)

    elif kind == "cohort":
        if len(set(visual.periods)) != len(visual.periods) or any(not p.strip() for p in visual.periods):
            raise ValueError("队列热图时间列必须非空且不重复。")
        non_empty = 0
        for r_idx, row in enumerate(visual.rows):
            if len(row.cells) != len(visual.periods):
                raise ValueError("队列热图每行单元格数必须与时间列数一致。")
            for c_idx, cell in enumerate(row.cells):
                if cell is None:
                    continue
                non_empty += 1
                check(format(cell.value, ".15g"), cell.quote, path=f"{path}/rows/{r_idx}/cells/{c_idx}")
                refs(cell.source_ids)
        if non_empty < 2:
            raise ValueError("队列热图至少需要两个真实观察单元格。")

    elif kind == "scenario_range":
        for idx, pt in enumerate(visual.points):
            if not (pt.low <= pt.base <= pt.high):
                raise ValueError("情景区间图必须满足 下限 <= 中性 <= 上限。")
            for axis in ("low", "base", "high"):
                check(format(getattr(pt, axis), ".15g"), pt.quote, path=f"{path}/points/{idx}", field=axis)
            refs(pt.source_ids)

    elif kind == "measured_flow":
        node_map = {}
        for n in visual.nodes:
            if n.id in node_map:
                raise ValueError("实测流向图节点 ID 不能重复。")
            node_map[n.id] = n
        seen_links = set()
        for idx, link in enumerate(visual.links):
            if link.source not in node_map or link.target not in node_map:
                raise ValueError("实测流向连线必须指向已声明节点。")
            if node_map[link.source].stage >= node_map[link.target].stage:
                raise ValueError("实测流向必须从较早阶段流向更后阶段。")
            pair = (link.source, link.target)
            if pair in seen_links:
                raise ValueError("实测流向存在重复连线。")
            seen_links.add(pair)
            check(format(link.value, ".15g"), link.quote, path=f"{path}/links/{idx}")
            refs(link.source_ids)

    elif kind == "scenario_calculator":
        base_ids = [b.id for b in visual.baselines]
        if len(set(base_ids)) != len(base_ids):
            raise ValueError("测算器基线指标 ID 不能重复。")
        lever_ids = [lv.id for lv in visual.levers]
        if len(set(lever_ids)) != len(lever_ids):
            raise ValueError("测算器假设滑块 ID 不能重复。")

        for idx, base in enumerate(visual.baselines):
            check(format(base.value, ".15g"), base.quote, path=f"{path}/baselines/{idx}")
            refs(base.source_ids)

        for lv in visual.levers:
            if not (lv.min_value <= lv.default_value <= lv.max_value):
                raise ValueError("测算器滑块默认值必须位于最小值与最大值之间。")

        base_set = set(base_ids)
        lever_set = set(lever_ids)
        for out in visual.outputs:
            if out.base_ref not in base_set:
                raise ValueError("测算器输出引用了不存在的基线指标。")
            if out.lever_ref not in lever_set:
                raise ValueError("测算器输出引用了不存在的假设滑块。")
            if out.formula == "ratio_change" and not out.secondary_base_ref:
                raise ValueError("ratio_change 公式必须指定 secondary_base_ref。")
            if out.secondary_base_ref and out.secondary_base_ref not in base_set:
                raise ValueError("测算器输出引用了不存在的辅助基线指标。")

/* Controlled renderers for concentration, cohort, scenario_range, measured_flow, and scenario_calculator. Safe DOM APIs only. */
window.ReportConsulting = (() => {
  const numFmt = v => Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 });

  function concentrationData(c) {
    const sorted = (c.items || [])
      .map((item, rawIndex) => ({ ...item, rawIndex }))
      .sort((a, b) => b.value - a.value);
    const total = sorted.reduce((acc, item) => acc + Math.max(0, Number(item.value) || 0), 0) || 1;
    let running = 0;
    return sorted.map(item => {
      const val = Math.max(0, Number(item.value) || 0);
      running += val;
      return {
        ...item,
        sharePct: (val / total) * 100,
        cumPct: Math.min(100, (running / total) * 100)
      };
    });
  }

  function cohortDomain(c) {
    const vals = [];
    for (const row of c.rows || []) {
      for (const cell of row.cells || []) {
        if (cell && Number.isFinite(Number(cell.value))) vals.push(Number(cell.value));
      }
    }
    if (!vals.length) return { min: 0, max: 100, span: 100 };
    const min = Math.min(...vals);
    const max = Math.max(...vals);
    return { min, max, span: max - min || 1 };
  }

  function scenarioBounds(c) {
    const vals = [];
    for (const pt of c.points || []) {
      vals.push(Number(pt.low), Number(pt.base), Number(pt.high));
    }
    const clean = vals.filter(Number.isFinite);
    if (!clean.length) return [0, 1];
    let lo = Math.min(...clean);
    let hi = Math.max(...clean);
    if (lo > 0 && lo < hi * 0.25) lo = 0;
    const pad = (hi - lo || 1) * 0.1;
    return [lo - (lo === 0 ? 0 : pad), hi + pad];
  }

  function wrapLines(text, maxPerLine = 9, preserveCount = false) {
    const clean = String(text || '').trim();
    if (!clean || clean.length <= maxPerLine) return [clean];
    if (preserveCount) {
      const m = clean.match(/^(.*?)\s*(\([^()]+\))$/);
      if (m) {
        const body = m[1].trim();
        const count = m[2].trim();
        if (body.length <= maxPerLine) return [body, count];
        const l1 = body.slice(0, maxPerLine);
        const l2raw = body.slice(maxPerLine);
        const maxL2 = Math.max(4, maxPerLine - count.length + 1);
        const l2 = l2raw.length > maxL2 ? l2raw.slice(0, maxL2 - 1) + '…' : l2raw;
        return [l1, `${l2} ${count}`];
      }
    }
    if (clean.length <= maxPerLine * 2) {
      let bestIdx = Math.ceil(clean.length / 2);
      let bestScore = Infinity;
      const minI = Math.max(2, clean.length - maxPerLine);
      const maxI = Math.min(maxPerLine, clean.length - 2);
      for (let i = minI; i <= maxI; i++) {
        let score = Math.abs(i - clean.length / 2);
        if ('与和及、，,：:/·'.includes(clean[i - 1])) score -= 3.2;
        if ('与和及'.includes(clean[i])) score -= 3.0;
        if (score < bestScore) {
          bestScore = score;
          bestIdx = i;
        }
      }
      return [clean.slice(0, bestIdx), clean.slice(bestIdx)];
    }
    const line1 = clean.slice(0, maxPerLine);
    const rest = clean.slice(maxPerLine);
    return [line1, rest.length > maxPerLine ? rest.slice(0, maxPerLine - 1) + '…' : rest];
  }

  function appendWrappedText(svg, svgEl, lines, x, y, attrs) {
    const textEl = svgEl('text', { x, y, ...attrs });
    lines.forEach((ln, idx) => {
      const tspan = svgEl('tspan', { x, dy: idx === 0 ? '0' : '1.18em' });
      tspan.textContent = ln;
      textEl.append(tspan);
    });
    svg.append(textEl);
    return textEl;
  }

  function flowLayout(c, width = 660, height = 280) {
    const nodes = c.nodes || [];
    const links = c.links || [];
    const inflow = {};
    const outflow = {};
    nodes.forEach(n => { inflow[n.id] = 0; outflow[n.id] = 0; });
    links.forEach(l => {
      outflow[l.source] = (outflow[l.source] || 0) + l.value;
      inflow[l.target] = (inflow[l.target] || 0) + l.value;
    });

    const stages = [...new Set(nodes.map(n => n.stage))].sort((a, b) => a - b);
    const padL = 136;
    const padR = 166;
    const padY = 44;
    const nodeW = 18;
    const usableW = Math.max(120, width - padL - padR - nodeW);
    const stageX = s => {
      const idx = stages.indexOf(s);
      return stages.length <= 1 ? padL : padL + (idx / (stages.length - 1)) * usableW;
    };

    const maxColTotal = Math.max(
      1,
      ...stages.map(st =>
        nodes.filter(n => n.stage === st).reduce((sum, n) => sum + Math.max(1, inflow[n.id], outflow[n.id]), 0)
      )
    );
    const gapY = 38;
    const maxNodesInStage = Math.max(1, ...stages.map(st => nodes.filter(n => n.stage === st).length));
    const availH = Math.max(96, height - padY * 2 - gapY * (maxNodesInStage - 1));
    const scale = availH / maxColTotal;

    const colMetrics = stages.map(st => {
      const colNodes = nodes.filter(n => n.stage === st);
      const colHeight = colNodes.reduce((s, n) => s + Math.max(24, Math.max(inflow[n.id], outflow[n.id]) * scale), 0) + gapY * Math.max(0, colNodes.length - 1);
      return { st, colNodes, colHeight };
    });
    const finalH = Math.max(height, Math.ceil(Math.max(0, ...colMetrics.map(m => m.colHeight)) + padY * 2));

    const pos = {};
    colMetrics.forEach(({ st, colNodes, colHeight }) => {
      let y = Math.max(padY, (finalH - colHeight) / 2);
      const x = stageX(st);
      const stageIndex = stages.indexOf(st);
      colNodes.forEach((n, idxInStage) => {
        const total = Math.max(1, inflow[n.id], outflow[n.id]);
        const h = Math.max(24, total * scale);
        pos[n.id] = {
          id: n.id,
          label: n.label,
          stage: n.stage,
          stageIndex,
          idxInStage,
          stageLen: colNodes.length,
          stagesCount: stages.length,
          x,
          y,
          width: nodeW,
          height: h,
          total,
          outUsed: 0,
          inUsed: 0
        };
        y += h + gapY;
      });
    });

    const linkShapes = links.map(l => {
      const src = pos[l.source];
      const dst = pos[l.target];
      const thSrc = Math.max(3, (l.value / Math.max(1, outflow[l.source], src.total)) * src.height);
      const thDst = Math.max(3, (l.value / Math.max(1, inflow[l.target], dst.total)) * dst.height);
      const th = Math.min(thSrc, thDst);
      const y0 = src.y + src.outUsed + th / 2;
      const y1 = dst.y + dst.inUsed + th / 2;
      src.outUsed += thSrc;
      dst.inUsed += thDst;
      const x0 = src.x + src.width;
      const x1 = dst.x;
      const mx = (x0 + x1) / 2;
      return {
        ...l,
        thickness: th,
        path: `M${x0} ${y0} C${mx} ${y0}, ${mx} ${y1}, ${x1} ${y1}`
      };
    });

    return { width, height: finalH, nodes: Object.values(pos), links: linkShapes };
  }

  function evaluateCalculator(c, leverValues = {}) {
    const baseMap = {};
    for (const b of c.baselines || []) baseMap[b.id] = Number(b.value);
    const leverMap = {};
    for (const lv of c.levers || []) {
      const val = leverValues[lv.id] !== undefined ? Number(leverValues[lv.id]) : Number(lv.default_value);
      leverMap[lv.id] = Math.min(Number(lv.max_value), Math.max(Number(lv.min_value), val));
    }
    return (c.outputs || []).map(out => {
      const base = baseMap[out.base_ref] ?? 0;
      const lever = leverMap[out.lever_ref] ?? 0;
      const factor = Number(out.factor ?? 1);
      const sec = out.secondary_base_ref ? (baseMap[out.secondary_base_ref] ?? 0) : 0;
      let sim = base;
      if (out.formula === 'linear_add') {
        sim = base + lever * factor;
      } else if (out.formula === 'percent_lift') {
        sim = base * (1 + (lever / 100) * factor);
      } else if (out.formula === 'multiply_lever') {
        sim = base * lever * factor;
      } else if (out.formula === 'ratio_change') {
        sim = sec === 0 ? null : ((base + lever * factor) / sec);
      }
      if (sim !== null && !Number.isFinite(sim)) sim = null;
      const delta = sim === null ? null : sim - base;
      return {
        label: out.label,
        unit: out.unit,
        formula: out.formula,
        baselineValue: base,
        simulatedValue: sim,
        delta
      };
    });
  }

  function renderConcentration(c, env) {
    const { el, svgEl, show } = env;
    const wrap = el('div', 'consulting-wrap');
    wrap.append(el('p', 'chart-sub', `口径：${c.basis} · 单位：${c.unit} · 按贡献量降序`));
    const items = concentrationData(c);
    const W = 580;
    const H = 268;
    const padL = 44;
    const padR = 46;
    const padT = 30;
    const padB = 56;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxVal = Math.max(1, ...items.map(i => i.value));
    const slotW = plotW / items.length;
    const barW = Math.min(46, Math.max(16, slotW * 0.54));

    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, class: 'consulting-svg', role: 'img', 'aria-label': c.title });
    [0, 50, 80, 100].forEach(pct => {
      const y = padT + plotH * (1 - pct / 100);
      svg.append(svgEl('line', {
        x1: padL, x2: W - padR, y1: y, y2: y,
        class: pct === 80 ? 'pareto-ref-80' : 'consulting-grid'
      }));
      const lbl = svgEl('text', { x: W - padR + 6, y: y + 4, class: 'consulting-axis' });
      lbl.textContent = pct + '%';
      svg.append(lbl);
    });
    [0, 0.5, 1].forEach(r => {
      const y = padT + plotH * (1 - r);
      const lAxis = svgEl('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end', class: 'consulting-axis' });
      lAxis.textContent = numFmt(Math.round(maxVal * r));
      svg.append(lAxis);
    });

    const linePts = [];
    const barMeta = [];
    const y80 = padT + plotH * 0.2;
    const maxPerLine = items.length <= 4 ? 8 : items.length <= 5 ? 7 : 6;
    items.forEach((item, idx) => {
      const cx = padL + idx * slotW + slotW / 2;
      const bh = Math.max(0, (item.value / maxVal) * plotH);
      const by = padT + plotH - bh;
      const bar = svgEl('rect', {
        x: cx - barW / 2, y: by, width: barW, height: bh, rx: 3,
        class: 'pareto-bar' + (item.cumPct <= 85 || idx === 0 ? ' is-head' : '')
      });
      bar.onclick = () => show(item.label, `${numFmt(item.value)} ${c.unit}（占 ${item.sharePct.toFixed(1)}%，累计 ${item.cumPct.toFixed(1)}%）`, item.quote, item.source_ids);
      svg.append(bar);

      const xLines = wrapLines(item.label, maxPerLine);
      appendWrappedText(svg, svgEl, xLines, cx, H - 34, { 'text-anchor': 'middle', class: 'consulting-label' });

      const py = padT + plotH * (1 - item.cumPct / 100);
      linePts.push(`${cx},${py}`);
      barMeta.push({ item, cx, by, bh, py });
    });

    const poly = svgEl('polyline', { points: linePts.join(' '), fill: 'none', class: 'series-path pareto-line' });
    svg.append(poly);

    items.forEach((item, idx) => {
      const [cx, py] = linePts[idx].split(',');
      const dot = svgEl('circle', { cx, cy: py, r: 4.5, class: 'series-point pareto-dot', tabindex: 0, role: 'button', 'aria-label': `${item.label} 累计 ${item.cumPct.toFixed(1)}%` });
      const act = () => show(item.label, `${numFmt(item.value)} ${c.unit}（累计 ${item.cumPct.toFixed(1)}%）`, item.quote, item.source_ids);
      dot.onclick = act;
      dot.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); act(); } };
      svg.append(dot);
    });

    barMeta.forEach(({ item, cx, by, py }) => {
      let labelY = Math.max(15, by - 9);
      if (labelY >= y80 - 4 && labelY - 11 <= y80 + 3) {
        labelY = Math.max(13, y80 - 7);
      }
      if (Math.abs(labelY - py) < 13) {
        labelY = Math.max(13, Math.min(labelY, py - 13));
      }
      const valTxt = svgEl('text', { x: cx, y: labelY, 'text-anchor': 'middle', class: 'consulting-val' });
      valTxt.textContent = numFmt(item.value);
      svg.append(valTxt);
    });

    wrap.append(svg);
    return wrap;
  }

  function renderCohort(c, env) {
    const { el, show } = env;
    const wrap = el('div', 'consulting-wrap');
    wrap.append(el('p', 'chart-sub', `口径：${c.basis} · 单位：${c.unit} · 未到观察窗保留“—”`));
    const domain = cohortDomain(c);
    const scroll = el('div', 'matrix-scroll');
    const table = el('table', 'cohort-table');
    const thead = el('thead');
    const htr = el('tr');
    htr.append(el('th', '', '批次队列'));
    (c.periods || []).forEach(p => htr.append(el('th', '', p)));
    thead.append(htr);
    table.append(thead);

    const tbody = el('tbody');
    (c.rows || []).forEach(row => {
      const tr = el('tr', 'cohort-row');
      const th = el('th', '');
      th.append(el('span', '', row.label));
      if (row.size) th.append(el('small', 'cohort-size', '样本 ' + row.size));
      tr.append(th);

      (row.cells || []).forEach((cell, ci) => {
        const td = el('td', 'cohort-cell');
        if (!cell) {
          td.append(el('span', 'missing-value', '—'));
        } else {
          const ratio = Math.max(0.08, Math.min(0.85, (Number(cell.value) - domain.min) / domain.span * 0.72 + 0.12));
          const btn = el('button', 'cohort-btn', `${numFmt(cell.value)}${c.unit === '%' ? '%' : ''}`);
          btn.type = 'button';
          btn.style.background = `color-mix(in srgb, var(--accent) ${Math.round(ratio * 100)}%, var(--surface))`;
          if (ratio > 0.56) btn.classList.add('is-deep');
          btn.onclick = () => show(`${row.label} · ${c.periods[ci]}`, `${numFmt(cell.value)} ${c.unit}`, cell.quote, cell.source_ids);
          td.append(btn);
        }
        tr.append(td);
      });
      tbody.append(tr);
    });
    table.append(tbody);
    scroll.append(table);
    wrap.append(scroll);
    return wrap;
  }

  function renderScenarioRange(c, env) {
    const { el, svgEl, show } = env;
    const wrap = el('div', 'consulting-wrap');
    wrap.append(el('p', 'chart-sub', `口径：${c.basis} · 单位：${c.unit} · 阴影带表示情景区间边界`));
    const [loB, hiB] = scenarioBounds(c);
    const span = hiB - loB || 1;
    const pts = c.points || [];
    const W = 580;
    const H = 225;
    const padL = 48;
    const padR = 24;
    const padT = 22;
    const padB = 36;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const xAt = i => pts.length <= 1 ? padL + plotW / 2 : padL + (i / (pts.length - 1)) * plotW;
    const yAt = v => padT + plotH - ((v - loB) / span) * plotH;

    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, class: 'consulting-svg', role: 'img', 'aria-label': c.title });
    [loB, (loB + hiB) / 2, hiB].forEach(tick => {
      const y = yAt(tick);
      svg.append(svgEl('line', { x1: padL, x2: W - padR, y1: y, y2: y, class: 'consulting-grid' }));
      const txt = svgEl('text', { x: 4, y: y + 4, class: 'consulting-axis' });
      txt.textContent = numFmt(tick);
      svg.append(txt);
    });

    const upper = pts.map((p, i) => `${xAt(i)},${yAt(p.high)}`);
    const lower = pts.map((p, i) => `${xAt(i)},${yAt(p.low)}`).reverse();
    svg.append(svgEl('polygon', { points: [...upper, ...lower].join(' '), class: 'scenario-fan-band' }));

    const baseLine = pts.map((p, i) => `${xAt(i)},${yAt(p.base)}`).join(' ');
    svg.append(svgEl('polyline', { points: baseLine, fill: 'none', class: 'series-path scenario-base-line' }));

    const buttons = el('div', 'line-points');
    pts.forEach((p, i) => {
      const cx = xAt(i);
      const cy = yAt(p.base);
      svg.append(svgEl('line', { x1: cx, x2: cx, y1: yAt(p.high), y2: yAt(p.low), class: 'scenario-whisker' }));
      const dot = svgEl('circle', { cx, cy, r: 5, class: 'series-point ' + (p.observed ? 'is-observed' : 'is-forecast') });
      const act = () => show(p.label, `${c.low_label} ${numFmt(p.low)} / ${c.base_label} ${numFmt(p.base)} / ${c.high_label} ${numFmt(p.high)} ${c.unit}`, p.quote, p.source_ids);
      dot.onclick = act;
      svg.append(dot);

      const xl = svgEl('text', { x: cx, y: H - 16, 'text-anchor': 'middle', class: 'consulting-label' });
      xl.textContent = p.label;
      svg.append(xl);

      const b = el('button', 'chart-toggle', `${p.label} · ${numFmt(p.low)}~${numFmt(p.high)} ${c.unit}`);
      b.type = 'button';
      b.onclick = act;
      buttons.append(b);
    });

    wrap.append(svg, buttons);
    return wrap;
  }

  function renderMeasuredFlow(c, env) {
    const { el, svgEl, show } = env;
    const wrap = el('div', 'consulting-wrap');
    wrap.append(el('p', 'chart-sub', `口径：${c.basis} · 单位：${c.unit} · 通道宽度严格按实测流量绘制`));
    const layout = flowLayout(c);
    const svg = svgEl('svg', { viewBox: `0 0 ${layout.width} ${layout.height}`, class: 'consulting-svg', role: 'img', 'aria-label': c.title });

    layout.links.forEach(l => {
      const p = svgEl('path', {
        d: l.path,
        fill: 'none',
        'stroke-width': l.thickness,
        class: 'flow-ribbon',
        tabindex: 0,
        role: 'button',
        'aria-label': `${l.source} → ${l.target}：${numFmt(l.value)} ${c.unit}`
      });
      const act = () => {
        const sn = (c.nodes || []).find(n => n.id === l.source)?.label || l.source;
        const tn = (c.nodes || []).find(n => n.id === l.target)?.label || l.target;
        show(`${sn} → ${tn}`, `${numFmt(l.value)} ${c.unit}`, l.quote, l.source_ids);
      };
      p.onclick = act;
      p.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); act(); } };
      svg.append(p);
    });

    layout.nodes.forEach(n => {
      svg.append(svgEl('rect', { x: n.x, y: n.y, width: n.width, height: n.height, rx: 3, class: 'flow-node-box' }));
      const rawText = `${n.label} (${numFmt(n.total)})`;
      const lines = wrapLines(rawText, 10, true);
      const isLeft = n.stageIndex === 0 && n.stagesCount > 1;
      const isRight = n.stageIndex === n.stagesCount - 1;
      let textX = n.x + n.width / 2;
      let anchor = 'middle';
      let baseY = n.idxInStage > 0 ? n.y + n.height + 16 : n.y - (lines.length === 2 ? 22 : 9);
      if (isLeft) {
        textX = n.x - 10;
        anchor = 'end';
        baseY = n.y + n.height / 2 + (lines.length === 2 ? -3 : 4);
      } else if (isRight) {
        textX = n.x + n.width + 10;
        anchor = 'start';
        baseY = n.y + n.height / 2 + (lines.length === 2 ? -3 : 4);
      }
      appendWrappedText(svg, svgEl, lines, textX, baseY, { 'text-anchor': anchor, class: 'consulting-label' });
    });

    wrap.append(svg);
    return wrap;
  }

  function renderScenarioCalculator(c, env) {
    const { el, show } = env;
    const wrap = el('div', 'consulting-wrap calc-wrap');
    const banner = el('div', 'calc-disclaimer');
    banner.append(el('span', 'calc-badge', '受控模拟推演 · 非历史实绩'), el('span', '', c.disclaimer));
    wrap.append(banner);

    const state = {};
    (c.levers || []).forEach(lv => { state[lv.id] = Number(lv.default_value); });

    const grid = el('div', 'calc-grid');
    const leverCol = el('div', 'calc-levers');
    const outCol = el('div', 'calc-outputs');
    grid.append(leverCol, outCol);
    wrap.append(grid);

    const baseRow = el('div', 'calc-baselines');
    (c.baselines || []).forEach(b => {
      const btn = el('button', 'calc-base-btn', `基线 · ${b.label}：${numFmt(b.value)} ${b.unit} ↗`);
      btn.type = 'button';
      btn.onclick = () => show(`锁定基线 · ${b.label}`, `${numFmt(b.value)} ${b.unit}`, b.quote, b.source_ids);
      baseRow.append(btn);
    });
    wrap.append(baseRow);

    const updateOutputs = () => {
      outCol.replaceChildren();
      const results = evaluateCalculator(c, state);
      results.forEach(r => {
        const card = el('div', 'calc-out-card');
        card.append(el('span', 'calc-out-label', r.label));
        const valStr = r.simulatedValue === null ? '除数为零' : `${numFmt(r.simulatedValue)} ${r.unit}`;
        card.append(el('strong', 'calc-out-val', valStr));
        if (r.delta !== null) {
          const sign = r.delta >= 0 ? '+' : '';
          card.append(el('small', 'calc-out-delta', `较基线 (${numFmt(r.baselineValue)})：${sign}${numFmt(r.delta)} ${r.unit}`));
        }
        outCol.append(card);
      });
    };

    const inputs = [];
    (c.levers || []).forEach(lv => {
      const row = el('div', 'calc-lever-item');
      const head = el('div', 'calc-lever-head');
      const valTag = el('strong', 'calc-lever-val', `${numFmt(state[lv.id])} ${lv.unit}`);
      head.append(el('span', '', lv.label), valTag);
      const range = el('input', 'calc-slider');
      range.type = 'range';
      range.min = String(lv.min_value);
      range.max = String(lv.max_value);
      range.step = String(lv.step);
      range.value = String(state[lv.id]);
      range.setAttribute('aria-label', lv.label);
      range.oninput = () => {
        state[lv.id] = Number(range.value);
        valTag.textContent = `${numFmt(state[lv.id])} ${lv.unit}`;
        updateOutputs();
      };
      inputs.push({ lv, range, valTag });
      row.append(head, range);
      if (lv.assumption_note) row.append(el('small', 'calc-lever-note', lv.assumption_note));
      leverCol.append(row);
    });

    const reset = el('button', 'chart-toggle', '恢复默认假设');
    reset.type = 'button';
    reset.onclick = () => {
      inputs.forEach(({ lv, range, valTag }) => {
        state[lv.id] = Number(lv.default_value);
        range.value = String(lv.default_value);
        valTag.textContent = `${numFmt(state[lv.id])} ${lv.unit}`;
      });
      updateOutputs();
    };
    leverCol.append(reset);

    updateOutputs();
    return wrap;
  }

  function render(c, env) {
    if (c.kind === 'concentration') return renderConcentration(c, env);
    if (c.kind === 'cohort') return renderCohort(c, env);
    if (c.kind === 'scenario_range') return renderScenarioRange(c, env);
    if (c.kind === 'measured_flow') return renderMeasuredFlow(c, env);
    if (c.kind === 'scenario_calculator') return renderScenarioCalculator(c, env);
    return env.el('p', '', '暂不支持的咨询图形');
  }

  return {
    render,
    concentrationData,
    cohortDomain,
    scenarioBounds,
    flowLayout,
    evaluateCalculator
  };
})();

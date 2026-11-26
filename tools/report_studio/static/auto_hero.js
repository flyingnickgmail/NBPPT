/* Multi-scheme Interactive Automotive Hero Studio (3D WebGL/Canvas PBR, Dynamic Data Cockpit, X-Ray Cutaway, Editorial Board). Safe DOM APIs only. */
window.ReportAutoHero = (() => {
  const TAU = Math.PI * 2;
  const NS = 'http://www.w3.org/2000/svg';
  const clamp = (n, a, b) => Math.max(a, Math.min(b, n));
  const numFmt = v => Number(v).toLocaleString('zh-CN', { maximumFractionDigits: 2 });
  const el = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text !== undefined) n.textContent = text;
    return n;
  };
  const svgEl = (tag, attrs = {}) => {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  };

  const SCHEME_LABELS = [
    ['3d', '3D 实景展厅'],
    ['cockpit', '动态数据图表'],
    ['xray', '工程透视扫描'],
    ['editorial', '极简数据封面'],
  ];

  const KIND_SHORT = {
    concentration: '漏损帕累托',
    measured_flow: '进厂转化流向',
    scenario_range: '月度收益推演',
    cohort: '批次留存队列',
    scenario_calculator: '工位产值测算',
    bar: '柱状对比',
    line: '趋势走势',
    targets: '目标对照',
  };

  function balancedWrap(text, maxPerLine = 6) {
    const clean = String(text || '').trim();
    if (!clean || clean.length <= maxPerLine) return [clean];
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

  function extractHeroMetrics(report) {
    const out = [];
    const seen = new Set();
    const push = item => {
      if (!item || !item.label || item.value === undefined || item.value === null) return;
      const key = String(item.label).trim();
      if (!key || seen.has(key)) return;
      seen.add(key);
      out.push({
        label: key,
        value: String(item.value),
        quote: String(item.quote || item.value || key),
        source_ids: Array.isArray(item.source_ids) ? item.source_ids : [],
      });
    };

    for (const m of (report?.metrics || [])) push(m);

    for (const sec of (report?.sections || [])) {
      const visuals = [...(sec.visuals || [])];
      if (sec.chart && sec.chart.kind && sec.chart.kind !== 'none') visuals.unshift(sec.chart);
      for (const v of visuals) {
        if (out.length >= 4) break;
        const vSrc = Array.isArray(v.source_ids) ? v.source_ids : (sec.source_ids || []);
        if (v.kind === 'concentration' && Array.isArray(v.items)) {
          for (const it of v.items.slice(0, 2)) {
            push({ label: it.label, value: `${numFmt(it.value)}${v.unit || ''}`, quote: it.quote, source_ids: it.source_ids || vSrc });
          }
        } else if (v.kind === 'measured_flow' && Array.isArray(v.links)) {
          const nMap = Object.fromEntries((v.nodes || []).map(n => [n.id, n.label]));
          for (const l of v.links.slice(0, 2)) {
            const lbl = `${nMap[l.source] || l.source} → ${nMap[l.target] || l.target}`;
            push({ label: lbl, value: `${numFmt(l.value)}${v.unit || ''}`, quote: l.quote, source_ids: l.source_ids || vSrc });
          }
        } else if (v.kind === 'scenario_range' && Array.isArray(v.points) && v.points.length) {
          const p = v.points[v.points.length - 1];
          push({
            label: `${p.label}（${v.base_label || '中性'}）`,
            value: `${numFmt(p.base)}${v.unit || ''}`,
            quote: p.quote,
            source_ids: p.source_ids || vSrc,
          });
        } else if (v.kind === 'scenario_calculator' && Array.isArray(v.baselines)) {
          for (const b of v.baselines.slice(0, 2)) {
            push({ label: b.label, value: `${numFmt(b.value)}${v.unit || ''}`, quote: b.quote, source_ids: b.source_ids || vSrc });
          }
        } else if (v.kind === 'cohort' && Array.isArray(v.rows)) {
          for (const row of v.rows.slice(-2)) {
            const cells = (row.cells || []).filter(Boolean);
            const lastCell = cells[cells.length - 1];
            if (lastCell) {
              push({
                label: `${row.label} 留存`,
                value: `${numFmt(lastCell.value)}${v.unit || ''}`,
                quote: lastCell.quote,
                source_ids: lastCell.source_ids || vSrc,
              });
            }
          }
        } else if ((v.kind === 'bar' || v.kind === 'line') && Array.isArray(v.points) && v.points.length) {
          const p = v.points[0];
          push({ label: p.label, value: `${numFmt(p.value)}${v.unit || ''}`, quote: p.quote, source_ids: p.source_ids || vSrc });
        } else if (v.kind === 'car' && Array.isArray(v.metrics)) {
          for (const cm of v.metrics.slice(0, 2)) push(cm);
        } else if (v.kind === 'targets' && Array.isArray(v.items) && v.items.length) {
          const it = v.items[0];
          push({ label: it.label, value: `${it.baseline} → ${it.target}${it.unit || ''}`, quote: it.quote, source_ids: it.source_ids || vSrc });
        }
      }
      if (out.length >= 4) break;
    }
    return out.slice(0, 4);
  }

  function extractHeroChartSpec(report) {
    const priority = ['concentration', 'measured_flow', 'scenario_range', 'cohort', 'bar', 'line', 'targets'];
    const found = [];
    for (const sec of (report?.sections || [])) {
      const visuals = [...(sec.visuals || [])];
      if (sec.chart && sec.chart.kind && sec.chart.kind !== 'none') visuals.unshift(sec.chart);
      for (const v of visuals) {
        if (priority.includes(v.kind)) {
          found.push({ visual: v, sectionTitle: sec.title, sectionSourceIds: sec.source_ids || [] });
        }
      }
    }
    found.sort((a, b) => priority.indexOf(a.visual.kind) - priority.indexOf(b.visual.kind));
    const picked = [];
    const kindsSeen = new Set();
    for (const item of found) {
      if (kindsSeen.has(item.visual.kind)) continue;
      kindsSeen.add(item.visual.kind);
      picked.push(item);
      if (picked.length >= 3) break;
    }
    return { specs: picked, activeIndex: 0 };
  }

  // Sculpted fastback EV sport coupé 3D geometry grounded cleanly on z = 0.0 tire contact plane
  function buildCarMesh() {
    const parts = [];
    const addPart = (group, material, tone, explode, faces, flat = false, opacity = 1) => {
      parts.push({ group, material, tone, explode, faces, flat, opacity });
    };

    const buildLoft = (stations, n = 26) => {
      const rings = stations.map(([x, hw, zb, zt, pow = 2.6, crown = 0.04]) => {
        const midZ = (zb + zt) / 2;
        const hz = Math.max(0.02, (zt - zb) / 2);
        return Array.from({ length: n }, (_, i) => {
          const a = (i / n) * TAU;
          const ca = Math.cos(a);
          const sa = Math.sin(a);
          const pExp = 2 / pow;
          const y = hw * Math.sign(ca) * Math.pow(Math.abs(ca), pExp);
          let z = midZ + hz * Math.sign(sa) * Math.pow(Math.abs(sa), pExp);
          if (sa > 0) z += crown * (1 - Math.abs(ca));
          return [x, y, z];
        });
      });
      const faces = [];
      const capStart = [...rings[0]].reverse();
      const capEnd = [...rings[rings.length - 1]];
      for (let i = 1; i < capStart.length - 1; i++) faces.push([capStart[0], capStart[i], capStart[i + 1]]);
      for (let i = 1; i < capEnd.length - 1; i++) faces.push([capEnd[0], capEnd[i], capEnd[i + 1]]);
      for (let k = 0; k < rings.length - 1; k++) {
        const r0 = rings[k];
        const r1 = rings[k + 1];
        for (let i = 0; i < n; i++) {
          const j = (i + 1) % n;
          faces.push([r0[i], r0[j], r1[j], r1[i]]);
        }
      }
      return faces;
    };

    const rotatePt = (p, rx, ry, rz) => {
      let [x, y, z] = p;
      if (rx) { const c = Math.cos(rx), s = Math.sin(rx); [y, z] = [y * c - z * s, y * s + z * c]; }
      if (ry) { const c = Math.cos(ry), s = Math.sin(ry); [x, z] = [x * c + z * s, -x * s + z * c]; }
      if (rz) { const c = Math.cos(rz), s = Math.sin(rz); [x, y] = [x * c - y * s, x * s + y * c]; }
      return [x, y, z];
    };

    const buildBox = (cx, cy, cz, sx, sy, sz, rot = [0, 0, 0]) => {
      const hx = sx / 2, hy = sy / 2, hz = sz / 2;
      const local = [
        [[-hx, -hy, -hz], [-hx, hy, -hz], [hx, hy, -hz], [hx, -hy, -hz]],
        [[-hx, -hy, hz], [hx, -hy, hz], [hx, hy, hz], [-hx, hy, hz]],
        [[-hx, -hy, -hz], [hx, -hy, -hz], [hx, -hy, hz], [-hx, -hy, hz]],
        [[-hx, hy, -hz], [-hx, hy, hz], [hx, hy, hz], [hx, hy, -hz]],
        [[-hx, -hy, -hz], [-hx, -hy, hz], [-hx, hy, hz], [-hx, hy, -hz]],
        [[hx, -hy, -hz], [hx, hy, -hz], [hx, hy, hz], [hx, -hy, hz]],
      ];
      return local.map(face =>
        face.map(p => {
          const rp = rotatePt(p, rot[0], rot[1], rot[2]);
          return [cx + rp[0], cy + rp[1], cz + rp[2]];
        })
      );
    };

    const buildCylinderY = (cx, cy, cz, radius, width, segs = 24) => {
      const y0 = cy - width / 2;
      const y1 = cy + width / 2;
      const r0 = Array.from({ length: segs }, (_, i) => {
        const a = (i / segs) * TAU;
        return [cx + radius * Math.cos(a), y0, cz + radius * Math.sin(a)];
      });
      const r1 = Array.from({ length: segs }, (_, i) => {
        const a = (i / segs) * TAU;
        return [cx + radius * Math.cos(a), y1, cz + radius * Math.sin(a)];
      });
      const faces = [];
      for (let i = 1; i < segs - 1; i++) {
        faces.push([r0[0], r0[i + 1], r0[i]]);
        faces.push([r1[0], r1[i], r1[i + 1]]);
      }
      for (let i = 0; i < segs; i++) {
        const j = (i + 1) % segs;
        faces.push([r0[i], r1[i], r1[j], r0[j]]);
      }
      return faces;
    };

    // 1. Sculpted Coachwork Shell (framed wheel-arch openings & sleek fastback proportions)
    const bodyStations = [
      [-2.34, 0.70, 0.24, 0.44, 2.2, 0.02], // Low aero nose cone
      [-2.20, 0.87, 0.22, 0.58, 2.7, 0.03], // Aggressive front fascia
      [-1.88, 0.95, 0.22, 0.74, 3.0, 0.05], // Sculpted hood drop
      [-1.70, 0.98, 0.46, 0.80, 3.1, 0.05], // Front wheel arch lead flare
      [-1.42, 0.99, 0.62, 0.84, 3.1, 0.05], // Front wheel arch crown
      [-1.12, 0.98, 0.46, 0.87, 3.1, 0.04], // Front wheel arch trail flare
      [-0.84, 0.95, 0.22, 0.88, 3.2, 0.03], // Door / A-pillar junction
      [-0.25, 0.96, 0.22, 0.90, 3.3, 0.02], // Sculpted door waist
      [0.45, 0.97, 0.22, 0.93, 3.3, 0.02],  // Rising rear beltline
      [0.88, 0.98, 0.24, 0.96, 3.1, 0.03],  // Rear haunch flare start
      [1.12, 0.99, 0.46, 0.97, 3.1, 0.04],  // Rear wheel arch lead flare
      [1.42, 1.00, 0.62, 0.98, 3.0, 0.04],  // Rear wheel arch crown
      [1.72, 0.98, 0.46, 0.98, 3.0, 0.04],  // Rear wheel arch trail flare
      [1.92, 0.94, 0.26, 0.97, 2.9, 0.03],  // Muscular rear quarter
      [2.18, 0.85, 0.30, 0.98, 2.5, 0.02],  // Fastback ducktail lip
      [2.29, 0.72, 0.36, 0.86, 2.2, 0.01],  // Rear fascia taper
    ];
    addPart('body_shell', 'metal', 'chalk', [0, 0, 0.36], buildLoft(bodyStations, 26), false, 0.32);

    // Sculpted Hood Power-Dome Accent Ridge + Side Body Trim Skirts
    addPart('body_shell', 'metal', 'silver', [0, 0, 0.36], buildBox(-1.58, 0, 0.81, 0.88, 0.62, 0.04, [0, -0.14, 0]), true, 0.5);
    addPart('chassis', 'metal', 'ink', [0, 0, -0.18], buildBox(0.0, -0.92, 0.21, 1.72, 0.09, 0.07), true, 1);
    addPart('chassis', 'metal', 'ink', [0, 0, -0.18], buildBox(0.0, 0.92, 0.21, 1.72, 0.09, 0.07), true, 1);

    // 2. Panoramic Cabin Glasshouse + Distinct A/B/C Pillars & Roof Arch Rails
    const cabinStations = [
      [-0.94, 0.72, 0.85, 0.91, 2.6, 0.02],
      [-0.45, 0.68, 0.87, 1.24, 2.7, 0.04],
      [-0.02, 0.66, 0.88, 1.38, 2.8, 0.05],
      [0.52, 0.66, 0.89, 1.37, 2.8, 0.05],
      [1.08, 0.65, 0.91, 1.26, 2.6, 0.03],
      [1.64, 0.64, 0.93, 1.07, 2.4, 0.02],
      [1.96, 0.62, 0.93, 0.98, 2.2, 0.01],
    ];
    addPart('greenhouse', 'glass', 'ink', [0, 0, 0.78], buildLoft(cabinStations, 20), false, 0.88);
    // Crisp metallic A-pillars, roof rails, B-pillars, C-pillars framing the glass
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(-0.46, -0.68, 1.13, 0.92, 0.07, 0.06, [0, -0.45, 0]), true, 1);
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(-0.46, 0.68, 1.13, 0.92, 0.07, 0.06, [0, -0.45, 0]), true, 1);
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(0.32, -0.66, 1.37, 0.86, 0.06, 0.05), true, 1);
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(0.32, 0.66, 1.37, 0.86, 0.06, 0.05), true, 1);
    addPart('greenhouse', 'metal', 'ink', [0, 0, 0.78], buildBox(0.18, -0.68, 1.12, 0.09, 0.05, 0.48), true, 1);
    addPart('greenhouse', 'metal', 'ink', [0, 0, 0.78], buildBox(0.18, 0.68, 1.12, 0.09, 0.05, 0.48), true, 1);
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(1.18, -0.65, 1.18, 0.88, 0.08, 0.06, [0, 0.30, 0]), true, 1);
    addPart('greenhouse', 'metal', 'chalk', [0, 0, 0.78], buildBox(1.18, 0.65, 1.18, 0.88, 0.08, 0.06, [0, 0.30, 0]), true, 1);

    // 3. Sculpted Side Mirrors, Recessed Grille Air Dam, Front Matrix LED DRL & Rear Tailbar
    addPart('lights', 'metal', 'chalk', [0, 0, 0.36], buildBox(-0.62, -0.99, 0.92, 0.16, 0.16, 0.08), true, 1);
    addPart('lights', 'metal', 'chalk', [0, 0, 0.36], buildBox(-0.62, 0.99, 0.92, 0.16, 0.16, 0.08), true, 1);
    addPart('lights', 'glass', 'accent', [0, 0, 0.36], buildBox(-2.27, -0.48, 0.56, 0.14, 0.46, 0.05, [0, 0, 0.12]), true, 1);
    addPart('lights', 'glass', 'accent', [0, 0, 0.36], buildBox(-2.27, 0.48, 0.56, 0.14, 0.46, 0.05, [0, 0, -0.12]), true, 1);
    addPart('lights', 'glass', 'ink', [0, 0, 0.36], buildBox(-2.31, 0, 0.35, 0.08, 1.24, 0.12), true, 1);
    addPart('lights', 'glass', 'negative', [0, 0, 0.36], buildBox(2.24, 0, 0.85, 0.10, 1.48, 0.055), true, 1);
    // Front aero lip + rear finned diffuser
    addPart('lights', 'metal', 'ink', [0, 0, -0.18], buildBox(-2.26, 0, 0.21, 0.22, 1.60, 0.045), true, 1);
    addPart('lights', 'metal', 'ink', [0, 0, -0.18], buildBox(2.20, 0, 0.25, 0.24, 1.52, 0.065), true, 1);

    // 4. Aluminum Skateboard Chassis Platform & Dual Front/Rear E-Drives (brushed metallic frame)
    addPart('chassis', 'metal', 'silver', [0, 0, -0.22], buildBox(0, -0.68, 0.26, 3.60, 0.12, 0.08), true, 1);
    addPart('chassis', 'metal', 'silver', [0, 0, -0.22], buildBox(0, 0.68, 0.26, 3.60, 0.12, 0.08), true, 1);
    addPart('chassis', 'metal', 'silver', [0, 0, -0.22], buildBox(-1.42, 0, 0.36, 0.16, 1.66, 0.07), true, 1);
    addPart('chassis', 'metal', 'silver', [0, 0, -0.22], buildBox(1.42, 0, 0.36, 0.16, 1.66, 0.07), true, 1);
    // Front & rear e-drive stator housings + inverter heatsink tops
    addPart('chassis', 'metal', 'ink', [0, 0, -0.22], buildCylinderY(-1.42, 0, 0.42, 0.19, 0.56, 18), false, 1);
    addPart('chassis', 'metal', 'ink', [0, 0, -0.22], buildCylinderY(1.42, 0, 0.42, 0.22, 0.64, 18), false, 1);
    addPart('chassis', 'metal', 'accent', [0, 0, -0.22], buildBox(1.42, 0, 0.56, 0.34, 0.42, 0.09), true, 1);

    // 5. High-Voltage CTP Battery Tray + 8 Illuminated Cell Modules + Copper HV Conduits
    addPart('battery', 'metal', 'silver', [0, 0, 0.08], buildBox(0, 0, 0.27, 1.94, 1.28, 0.09), true, 1);
    for (let i = 0; i < 8; i++) {
      const mx = -0.80 + i * 0.228;
      addPart('battery', 'metal', 'accent', [0, 0, 0.12], buildBox(mx, 0, 0.34, 0.18, 1.12, 0.055), true, 1);
    }
    addPart('battery', 'metal', 'copper', [0, 0, 0.10], buildBox(-1.12, -0.16, 0.32, 0.48, 0.06, 0.045), true, 1);
    addPart('battery', 'metal', 'copper', [0, 0, 0.10], buildBox(1.12, 0.16, 0.32, 0.48, 0.06, 0.045), true, 1);

    // 6. Four Sculpted 20" Wheels resting strictly on z = 0.0 (radius = 0.42, center z = 0.42) + 5 Twin Spokes + Calipers
    const wheelCoords = [
      [-1.42, -0.92, 0.42, [-0.18, -0.26, -0.24]],
      [-1.42, 0.92, 0.42, [-0.18, 0.26, -0.24]],
      [1.42, -0.93, 0.42, [0.18, -0.26, -0.24]],
      [1.42, 0.93, 0.42, [0.18, 0.26, -0.24]],
    ];
    for (const [wx, wy, wz, exp] of wheelCoords) {
      const side = Math.sign(wy);
      // Dark tire outer barrel
      addPart('wheels', 'rubber', 'ink', exp, buildCylinderY(wx, wy, wz, 0.42, 0.25, 24), false, 1);
      // Bright recessed alloy rim barrel
      addPart('wheels', 'metal', 'silver', exp, buildCylinderY(wx, wy + side * 0.02, wz, 0.29, 0.23, 20), false, 1);
      // Dark ventilated brake rotor behind spokes
      addPart('wheels', 'metal', 'ink', exp, buildCylinderY(wx, wy + side * 0.05, wz, 0.21, 0.04, 16), false, 1);
      // Accent performance brake caliper
      addPart('wheels', 'metal', 'accent', exp, buildBox(wx - 0.14, wy + side * 0.08, wz + 0.06, 0.11, 0.07, 0.17), true, 1);
      // 5 twin-spoke radial blades
      for (let s = 0; s < 5; s++) {
        const ang = (s / 5) * TAU;
        addPart('wheels', 'metal', 'chalk', exp, buildBox(
          wx + 0.14 * Math.cos(ang),
          wy + side * 0.135,
          wz + 0.14 * Math.sin(ang),
          0.24, 0.025, 0.042,
          [0, -ang, 0]
        ), true, 1);
      }
      // Center hub cap
      addPart('wheels', 'metal', 'accent', exp, buildCylinderY(wx, wy + side * 0.145, wz, 0.055, 0.025, 12), false, 1);
    }

    const faces = [];
    parts.forEach((part, partIndex) => {
      part.faces.forEach(points => {
        const a = [points[1][0] - points[0][0], points[1][1] - points[0][1], points[1][2] - points[0][2]];
        const b = [points[2][0] - points[0][0], points[2][1] - points[0][1], points[2][2] - points[0][2]];
        const nx = a[1] * b[2] - a[2] * b[1];
        const ny = a[2] * b[0] - a[0] * b[2];
        const nz = a[0] * b[1] - a[1] * b[0];
        const len = Math.hypot(nx, ny, nz) || 1;
        faces.push({
          part,
          partIndex,
          points,
          normal: [nx / len, ny / len, nz / len],
        });
      });
    });

    const vKey = p => p.map(v => v.toFixed(4)).join(',');
    const vBuckets = new Map();
    faces.forEach(f => {
      if (f.part.flat) return;
      for (const p of f.points) {
        const k = `${f.partIndex}:${vKey(p)}`;
        if (!vBuckets.has(k)) vBuckets.set(k, []);
        vBuckets.get(k).push(f.normal);
      }
    });
    const smoothNormals = faces.map(f =>
      f.points.map(p => {
        if (f.part.flat) return f.normal;
        const list = vBuckets.get(`${f.partIndex}:${vKey(p)}`) || [f.normal];
        const sx = list.reduce((s, n) => s + (n[0] * f.normal[0] + n[1] * f.normal[1] + n[2] * f.normal[2] > 0.45 ? n[0] : 0), 0);
        const sy = list.reduce((s, n) => s + (n[0] * f.normal[0] + n[1] * f.normal[1] + n[2] * f.normal[2] > 0.45 ? n[1] : 0), 0);
        const sz = list.reduce((s, n) => s + (n[0] * f.normal[0] + n[1] * f.normal[1] + n[2] * f.normal[2] > 0.45 ? n[2] : 0), 0);
        const len = Math.hypot(sx, sy, sz) || 1;
        return [sx / len, sy / len, sz / len];
      })
    );

    // Real 3D surface anchor coordinates cleanly affixed to each assembly
    const anchors = {
      chassis: [-1.72, -0.45, 0.56],
      greenhouse: [-0.08, -0.42, 1.35],
      battery: [0.05, 0.62, 0.34],
      wheels: [1.42, -0.95, 0.42],
    };

    return { parts, faces, smoothNormals, anchors };
  }

  function projectPoint(p, yaw, pitch = 0.24, cx = 340, cy = 224, scale = 134) {
    const cyaw = Math.cos(yaw);
    const syaw = Math.sin(yaw);
    const x1 = p[0] * cyaw - p[1] * syaw;
    const y1 = p[0] * syaw + p[1] * cyaw;
    const z1 = p[2] - 0.52;

    const cp = Math.cos(pitch);
    const sp = Math.sin(pitch);
    const depth = y1 * cp - z1 * sp;
    const yUp = y1 * sp + z1 * cp;
    const persp = 10.5 / (10.5 - depth);
    return {
      x: cx + x1 * scale * persp,
      y: cy - yUp * scale * persp,
      depth,
      persp,
    };
  }

  function rotateNormal(n, yaw, pitch = 0.24) {
    const cyaw = Math.cos(yaw);
    const syaw = Math.sin(yaw);
    const x1 = n[0] * cyaw - n[1] * syaw;
    const y1 = n[0] * syaw + n[1] * cyaw;
    const z1 = n[2];
    const cp = Math.cos(pitch);
    const sp = Math.sin(pitch);
    return [x1, y1 * cp - z1 * sp, y1 * sp + z1 * cp];
  }

  function parseCssColor(val, fallback) {
    const raw = String(val || '').trim();
    if (/^#[0-9a-f]{6}$/i.test(raw)) {
      return [parseInt(raw.slice(1, 3), 16), parseInt(raw.slice(3, 5), 16), parseInt(raw.slice(5, 7), 16)];
    }
    if (/^#[0-9a-f]{3}$/i.test(raw)) {
      return [parseInt(raw[1] + raw[1], 16), parseInt(raw[2] + raw[2], 16), parseInt(raw[3] + raw[3], 16)];
    }
    const m = raw.match(/rgba?\((\d+)[,\s]+(\d+)[,\s]+(\d+)/);
    if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
    return fallback;
  }

  function readThemeTones() {
    const style = typeof getComputedStyle === 'function' ? getComputedStyle(document.body) : null;
    const night = document.body?.classList?.contains('night');
    const brandTones = night ? window.ReportBrand?.nightTones : window.ReportBrand?.tones;
    const accent = brandTones?.accent || parseCssColor(style?.getPropertyValue('--accent'), night ? [230, 160, 126] : [163, 79, 45]);
    const ink = brandTones?.ink || parseCssColor(style?.getPropertyValue('--ink'), night ? [242, 240, 235] : [30, 34, 42]);
    const surface = parseCssColor(style?.getPropertyValue('--surface'), night ? [36, 34, 31] : [255, 253, 249]);
    const soft = parseCssColor(style?.getPropertyValue('--soft'), night ? [58, 54, 50] : [232, 228, 220]);
    return {
      night,
      accent,
      copper: accent,
      ink: night ? [26, 28, 34] : ink,
      silver: night ? [174, 180, 190] : [142, 148, 158],
      chalk: night ? [216, 221, 229] : [236, 240, 246],
      negative: night ? [242, 110, 96] : [192, 38, 42],
      surface,
      soft,
    };
  }

  function createWebGLRenderer(canvas, onLost) {
    const gl = canvas.getContext('webgl', { alpha: true, antialias: true, premultipliedAlpha: false, preserveDrawingBuffer: true });
    if (!gl) return null;
    const vs = `
      attribute vec3 aPos;
      attribute vec3 aNorm;
      attribute vec3 aBase;
      attribute vec4 aMat;
      varying vec3 vNorm;
      varying vec3 vBase;
      varying vec4 vMat;
      void main() {
        gl_Position = vec4(aPos, 1.0);
        vNorm = aNorm;
        vBase = aBase;
        vMat = aMat;
      }
    `;
    const fs = `
      precision mediump float;
      varying vec3 vNorm;
      varying vec3 vBase;
      varying vec4 vMat;
      void main() {
        vec3 n = normalize(vNorm);
        vec3 key = normalize(vec3(-0.42, -0.58, 0.70));
        vec3 fill = normalize(vec3(0.55, -0.35, 0.45));
        vec3 view = normalize(vec3(0.0, -0.92, 0.38));
        float diff = max(0.0, dot(n, key)) * 0.72 + max(0.0, dot(n, fill)) * 0.24;
        float fresnel = pow(1.0 - max(0.0, dot(n, view)), 2.4);
        float spec = pow(max(0.0, dot(n, normalize(key + view))), mix(14.0, 96.0, vMat.x));
        float glass = step(0.84, vMat.x);
        float softbox = exp(-pow((dot(n, normalize(vec3(0.12, -0.62, 0.77))) - 0.78) * 10.5, 2.0));
        vec3 lit = vBase * (0.48 + 0.58 * diff) * (1.0 - glass * 0.36);
        lit += vec3(0.98, 0.97, 0.95) * (spec * vMat.y + fresnel * 0.20 + softbox * mix(0.14, 0.36, glass));
        lit += vMat.z * vBase * 0.42;
        gl_FragColor = vec4(clamp(lit, 0.0, 1.0), vMat.w);
      }
    `;
    const compile = (type, src) => {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error('GL shader failed');
      return sh;
    };
    let prog, buf;
    try {
      prog = gl.createProgram();
      const s1 = compile(gl.VERTEX_SHADER, vs);
      const s2 = compile(gl.FRAGMENT_SHADER, fs);
      gl.attachShader(prog, s1);
      gl.attachShader(prog, s2);
      gl.linkProgram(prog);
      gl.deleteShader(s1);
      gl.deleteShader(s2);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error('GL link failed');
      buf = gl.createBuffer();
    } catch (_) {
      return null;
    }
    const locs = ['aPos', 'aNorm', 'aBase', 'aMat'].map(k => gl.getAttribLocation(prog, k));
    let lost = false;
    canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); lost = true; onLost?.(); });

    const matTable = {
      metal: [0.74, 0.42, 0.05],
      glass: [0.92, 0.48, 0.14],
      ceramic: [0.35, 0.14, 0.04],
      rubber: [0.12, 0.05, 0.0],
    };

    function draw(projectedFaces, mesh, yaw, pitch, tones, explodeAmt) {
      if (lost || gl.isContextLost()) return false;
      // Map logical 680x430 stage coordinates cleanly into clip space [-1..+1]: halfW=340, halfH=215
      const halfW = 340, halfH = 215;
      const opaqueVerts = [];
      const transVerts = [];
      for (const item of projectedFaces) {
        if (!item.front) continue;
        const p = item.f.part;
        const rgb = tones[p.tone] || tones.silver;
        const base = [rgb[0] / 255, rgb[1] / 255, rgb[2] / 255];
        const m = matTable[p.material] || matTable.metal;
        const emissive = (p.group === 'battery' && p.tone === 'accent') || p.group === 'lights' ? 0.55 : m[2];
        const alpha = p.group === 'body_shell' ? 1 - explodeAmt * (1 - p.opacity) : 1;
        if (alpha < 0.02) continue;
        const target = alpha < 0.99 ? transVerts : opaqueVerts;

        const pushV = idx => {
          const sp = item.screen[idx];
          const nd = item.depths[idx];
          const rn = rotateNormal(mesh.smoothNormals[item.index][idx], yaw, pitch);
          target.push(
            (sp.x / halfW) - 1,
            1 - (sp.y / halfH),
            clamp(-nd / 6.0, -0.95, 0.95),
            rn[0], rn[1], rn[2],
            base[0], base[1], base[2],
            m[0], m[1], emissive, alpha
          );
        };
        for (let i = 1; i < item.screen.length - 1; i++) {
          pushV(0);
          pushV(i);
          pushV(i + 1);
        }
      }

      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.clearColor(0, 0, 0, 0);
      gl.clearDepth(1);
      gl.depthMask(true);
      gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
      gl.enable(gl.DEPTH_TEST);
      gl.depthFunc(gl.LEQUAL);
      gl.enable(gl.BLEND);
      gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
      gl.useProgram(prog);
      gl.bindBuffer(gl.ARRAY_BUFFER, buf);
      const stride = 13 * 4;
      const bindAttribs = () => {
        gl.enableVertexAttribArray(locs[0]); gl.vertexAttribPointer(locs[0], 3, gl.FLOAT, false, stride, 0);
        gl.enableVertexAttribArray(locs[1]); gl.vertexAttribPointer(locs[1], 3, gl.FLOAT, false, stride, 12);
        gl.enableVertexAttribArray(locs[2]); gl.vertexAttribPointer(locs[2], 3, gl.FLOAT, false, stride, 24);
        gl.enableVertexAttribArray(locs[3]); gl.vertexAttribPointer(locs[3], 4, gl.FLOAT, false, stride, 36);
      };
      if (opaqueVerts.length) {
        gl.depthMask(true);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(opaqueVerts), gl.DYNAMIC_DRAW);
        bindAttribs();
        gl.drawArrays(gl.TRIANGLES, 0, opaqueVerts.length / 13);
      }
      if (transVerts.length) {
        gl.depthMask(false);
        gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(transVerts), gl.DYNAMIC_DRAW);
        bindAttribs();
        gl.drawArrays(gl.TRIANGLES, 0, transVerts.length / 13);
        gl.depthMask(true);
      }
      return true;
    }
    return { draw };
  }

  function renderCanvasFallback(ctx, projectedFaces, yaw, pitch, tones, explodeAmt, opts = {}) {
    const w = 680;
    const h = 430;
    const scale = opts.scale || 134;
    const cyBase = opts.cyBase || h * 0.52;
    ctx.save();
    ctx.setTransform(2, 0, 0, 2, 0, 0);
    ctx.clearRect(0, 0, w, h);

    const xraySplitX = typeof opts.xrayCutRatio === 'number' ? (-2.35 + opts.xrayCutRatio * 4.7) : null;
    const xrayCyan = tones.night ? [86, 204, 242] : [14, 128, 186];
    const xrayGlow = tones.night ? [140, 232, 255] : [8, 92, 148];

    // Optional crisp CAD blueprint grid for X-Ray mode
    if (xraySplitX !== null) {
      ctx.save();
      ctx.strokeStyle = `rgba(${xrayCyan.join(',')}, 0.11)`;
      ctx.lineWidth = 0.7;
      for (let gx = 20; gx < w; gx += 34) {
        ctx.beginPath(); ctx.moveTo(gx, 0); ctx.lineTo(gx, h); ctx.stroke();
      }
      for (let gy = 20; gy < h; gy += 34) {
        ctx.beginPath(); ctx.moveTo(0, gy); ctx.lineTo(w, gy); ctx.stroke();
      }
      ctx.restore();
    }

    // Studio floor turntable ring & soft grounded chassis + tire contact shadows on exact z = 0.0
    const groundPt = projectPoint([0, 0, 0.0], yaw, pitch, w / 2, cyBase, scale);
    ctx.save();
    const grad = ctx.createRadialGradient(groundPt.x, groundPt.y, 20, groundPt.x, groundPt.y, 245);
    grad.addColorStop(0, tones.night ? 'rgba(0,0,0,0.48)' : 'rgba(20,24,33,0.18)');
    grad.addColorStop(0.58, tones.night ? 'rgba(0,0,0,0.14)' : 'rgba(20,24,33,0.06)');
    grad.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.fillStyle = grad;
    ctx.beginPath();
    ctx.ellipse(groundPt.x, groundPt.y, 245, 58, 0, 0, TAU);
    ctx.fill();

    // 4 individual soft contact shadows under exact tire footprints (z = 0.0)
    for (const [wx, wy] of [[-1.42, -0.92], [-1.42, 0.92], [1.42, -0.93], [1.42, 0.93]]) {
      const tp = projectPoint([wx, wy, 0.0], yaw, pitch, w / 2, cyBase, scale);
      ctx.fillStyle = tones.night ? 'rgba(0,0,0,0.55)' : 'rgba(18,22,30,0.28)';
      ctx.beginPath();
      ctx.ellipse(tp.x, tp.y, 34, 10, 0, 0, TAU);
      ctx.fill();
    }

    ctx.strokeStyle = `rgba(${tones.accent.join(',')}, ${tones.night ? 0.34 : 0.24})`;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.ellipse(groundPt.x, groundPt.y + 4, 248, 56, 0, 0.12, Math.PI - 0.12);
    ctx.stroke();
    ctx.setLineDash([4, 5]);
    ctx.strokeStyle = `rgba(${tones.silver.join(',')}, ${tones.night ? 0.24 : 0.32})`;
    ctx.beginPath();
    ctx.ellipse(groundPt.x, groundPt.y + 4, 278, 64, 0, 0, TAU);
    ctx.stroke();
    ctx.restore();

    const drawList = [...projectedFaces].sort((a, b) => a.depth - b.depth);
    for (const item of drawList) {
      const p = item.f.part;
      const inXrayCut = xraySplitX !== null && item.centroidX > xraySplitX;
      const wireOnly = inXrayCut && p.group !== 'battery';
      if (!wireOnly && !item.front) continue;

      const rgb = tones[p.tone] || tones.silver;
      const n = rotateNormal(item.f.normal, yaw, pitch);
      const keyDot = Math.max(0, n[0] * -0.42 + n[1] * -0.58 + n[2] * 0.70);
      const spec = Math.pow(Math.max(0, n[0] * -0.22 + n[1] * -0.78 + n[2] * 0.58), p.material === 'glass' ? 28 : 14);
      const fres = Math.pow(1 - Math.max(0, -n[1] * 0.92 + n[2] * 0.38), 2.3);
      const shadeFactor = p.material === 'glass' ? (0.42 + keyDot * 0.45) : (0.56 + keyDot * 0.46);
      const col = rgb.map(v => Math.round(clamp(v * shadeFactor + 245 * (spec * (p.material === 'glass' ? 0.45 : 0.25) + fres * 0.12), 0, 255)));

      ctx.beginPath();
      item.screen.forEach((sp, i) => (i === 0 ? ctx.moveTo(sp.x, sp.y) : ctx.lineTo(sp.x, sp.y)));
      ctx.closePath();

      if (wireOnly) {
        if (p.group === 'chassis' || p.group === 'wheels') {
          if (item.front) {
            ctx.fillStyle = `rgba(${xrayCyan.join(',')}, 0.06)`;
            ctx.fill();
          }
          ctx.strokeStyle = `rgba(${xrayGlow.join(',')}, ${item.front ? 0.68 : 0.22})`;
          ctx.lineWidth = item.front ? 1.05 : 0.55;
        } else {
          ctx.strokeStyle = `rgba(${xrayCyan.join(',')}, ${item.front ? 0.44 : 0.13})`;
          ctx.lineWidth = item.front ? 0.85 : 0.45;
        }
        ctx.stroke();
      } else {
        let alpha = p.group === 'body_shell' ? 1 - explodeAmt * (1 - p.opacity) : 1;
        if (xraySplitX !== null && (p.group === 'battery' || p.group === 'chassis')) {
          alpha = inXrayCut && p.group === 'battery' ? 0.92 : 1;
        }
        ctx.fillStyle = `rgba(${col.join(',')}, ${alpha.toFixed(2)})`;
        ctx.fill();
        if (inXrayCut && p.group === 'battery') {
          ctx.strokeStyle = `rgba(${xrayGlow.join(',')}, 0.55)`;
          ctx.lineWidth = 0.85;
        } else {
          ctx.strokeStyle = p.material === 'glass'
            ? `rgba(${tones.accent.join(',')}, ${(0.28 * alpha).toFixed(2)})`
            : `rgba(${col.map(v => Math.max(0, v - 24)).join(',')}, ${(0.62 * alpha).toFixed(2)})`;
          ctx.lineWidth = p.material === 'glass' ? 0.85 : 0.45;
        }
        ctx.stroke();
      }
    }

    if (xraySplitX !== null) {
      const scanTop = projectPoint([xraySplitX, 0, 1.56], yaw, pitch, w / 2, cyBase, scale);
      const scanBot = projectPoint([xraySplitX, 0, -0.04], yaw, pitch, w / 2, cyBase, scale);
      ctx.save();
      ctx.strokeStyle = `rgba(${xrayCyan.join(',')}, 0.14)`;
      ctx.lineWidth = 10;
      ctx.beginPath();
      ctx.moveTo(scanTop.x, scanTop.y);
      ctx.lineTo(scanBot.x, scanBot.y);
      ctx.stroke();
      ctx.strokeStyle = `rgba(${xrayGlow.join(',')}, 0.94)`;
      ctx.lineWidth = 2.0;
      ctx.setLineDash([6, 4]);
      ctx.beginPath();
      ctx.moveTo(scanTop.x, scanTop.y);
      ctx.lineTo(scanBot.x, scanBot.y);
      ctx.stroke();
      ctx.restore();
    }
    ctx.restore();
  }

  function renderCockpitChart(specItem, evidenceFn, replayToken) {
    const { visual: v, sectionSourceIds } = specItem;
    const sids = Array.isArray(v.source_ids) && v.source_ids.length ? v.source_ids : sectionSourceIds;
    const box = el('div', 'hero-cockpit-chart');
    const titleRow = el('div', 'hero-cockpit-chart-head');
    titleRow.append(el('span', 'hero-chart-kicker', v.title || '核心业务指标视图'), el('span', 'hero-chart-unit', v.unit ? `单位：${v.unit}` : ''));
    box.append(titleRow);

    const W = 540;
    const H = 236;
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, class: 'hero-cockpit-svg', role: 'img', 'aria-label': v.title || '动态交互图表' });

    if (v.kind === 'concentration' && Array.isArray(v.items) && v.items.length) {
      const sorted = [...v.items].sort((a, b) => b.value - a.value).slice(0, 6);
      const total = sorted.reduce((s, i) => s + Math.max(0, Number(i.value) || 0), 0) || 1;
      const maxVal = Math.max(1, ...sorted.map(i => Number(i.value) || 0));
      const padL = 42, padR = 44, padT = 26, padB = 50;
      const plotW = W - padL - padR, plotH = H - padT - padB;
      const slotW = plotW / sorted.length;
      const barW = Math.min(44, Math.max(18, slotW * 0.52));

      // Both left unit Y-axis ticks & right cumulative % Y-axis ticks
      [0, 50, 80, 100].forEach(pct => {
        const y = padT + plotH * (1 - pct / 100);
        svg.append(svgEl('line', { x1: padL, x2: W - padR, y1: y, y2: y, class: pct === 80 ? 'hero-ref-80' : 'hero-grid-line' }));
        const rt = svgEl('text', { x: W - padR + 6, y: y + 4, class: 'hero-axis-txt' });
        rt.textContent = pct + '%';
        svg.append(rt);
      });
      [0, 0.5, 1].forEach(r => {
        const y = padT + plotH * (1 - r);
        const lt = svgEl('text', { x: padL - 6, y: y + 4, 'text-anchor': 'end', class: 'hero-axis-txt' });
        lt.textContent = numFmt(Math.round(maxVal * r));
        svg.append(lt);
      });

      let running = 0;
      const pts = [];
      const barMeta = [];
      sorted.forEach((it, idx) => {
        const val = Math.max(0, Number(it.value) || 0);
        running += val;
        const cumPct = Math.min(100, (running / total) * 100);
        const cx = padL + idx * slotW + slotW / 2;
        const bh = (val / maxVal) * plotH;
        const by = padT + plotH - bh;
        const rect = svgEl('rect', {
          x: cx - barW / 2,
          y: by,
          width: barW,
          height: bh,
          rx: 4,
          class: 'hero-bar' + (cumPct <= 85 || idx === 0 ? ' is-head' : ''),
          style: `--bar-delay:${idx * 60}ms`,
        });
        rect.onclick = () => evidenceFn(it.label, `${numFmt(val)} ${v.unit || ''}`, it.quote, it.source_ids || sids);
        svg.append(rect);

        const py = padT + plotH * (1 - cumPct / 100);
        pts.push(`${cx},${py}`);
        barMeta.push({ it, val, cx, by, bh, py });

        const lines = balancedWrap(it.label, sorted.length <= 4 ? 8 : sorted.length <= 5 ? 7 : 6);
        const txt = svgEl('text', { x: cx, y: H - 28, 'text-anchor': 'middle', class: 'hero-lbl-txt' });
        lines.forEach((ln, li) => {
          const ts = svgEl('tspan', { x: cx, dy: li === 0 ? '0' : '1.18em' });
          ts.textContent = ln;
          txt.append(ts);
        });
        svg.append(txt);
      });

      const poly = svgEl('polyline', { points: pts.join(' '), fill: 'none', class: 'hero-cum-line' });
      svg.append(poly);
      pts.forEach(pt => {
        const [cx, cy] = pt.split(',');
        svg.append(svgEl('circle', { cx, cy, r: 4, class: 'hero-cum-dot' }));
      });
      const y80 = padT + plotH * 0.2;
      // Keep ALL value labels cleanly above bar tops & out of the 80% dashed line / dot bands
      barMeta.forEach(({ val, cx, by, py }) => {
        let ly = Math.max(15, by - 9);
        if (ly >= y80 - 4 && ly - 11 <= y80 + 3) {
          ly = Math.max(13, y80 - 7);
        }
        if (Math.abs(ly - py) < 13) {
          ly = Math.max(13, Math.min(ly, py - 13));
        }
        const vt = svgEl('text', { x: cx, y: ly, 'text-anchor': 'middle', class: 'hero-val-txt' });
        vt.textContent = numFmt(val);
        svg.append(vt);
      });
    } else if (v.kind === 'measured_flow' && Array.isArray(v.links) && v.links.length) {
      const nodes = v.nodes || [];
      const links = v.links || [];
      const stages = [...new Set(nodes.map(n => n.stage))].sort((a, b) => a - b);
      const inflow = {}, outflow = {};
      nodes.forEach(n => { inflow[n.id] = 0; outflow[n.id] = 0; });
      links.forEach(l => {
        outflow[l.source] = (outflow[l.source] || 0) + l.value;
        inflow[l.target] = (inflow[l.target] || 0) + l.value;
      });
      const padL = 114, padR = 148, padY = 32, gapY = 28, nodeW = 14;
      const usableW = Math.max(100, W - padL - padR - nodeW);
      const maxColTotal = Math.max(1, ...stages.map(st => nodes.filter(n => n.stage === st).reduce((s, n) => s + Math.max(1, inflow[n.id], outflow[n.id]), 0)));
      const maxInStage = Math.max(1, ...stages.map(st => nodes.filter(n => n.stage === st).length));
      const availH = Math.max(70, H - padY * 2 - gapY * (maxInStage - 1));
      const scale = availH / maxColTotal;
      const pos = {};
      stages.forEach((st, si) => {
        const col = nodes.filter(n => n.stage === st);
        const colH = col.reduce((s, n) => s + Math.max(20, Math.max(inflow[n.id], outflow[n.id]) * scale), 0) + gapY * Math.max(0, col.length - 1);
        let y = Math.max(padY, (H - colH) / 2);
        const x = stages.length <= 1 ? padL : padL + (si / (stages.length - 1)) * usableW;
        col.forEach((n, ni) => {
          const total = Math.max(1, inflow[n.id], outflow[n.id]);
          const nh = Math.max(20, total * scale);
          pos[n.id] = { ...n, x, y, width: nodeW, height: nh, total, stageIndex: si, stagesCount: stages.length, idxInStage: ni, outUsed: 0, inUsed: 0 };
          y += nh + gapY;
        });
      });

      links.forEach((l, li) => {
        const src = pos[l.source], dst = pos[l.target];
        if (!src || !dst) return;
        const thSrc = Math.max(3, (l.value / Math.max(1, outflow[l.source], src.total)) * src.height);
        const thDst = Math.max(3, (l.value / Math.max(1, inflow[l.target], dst.total)) * dst.height);
        const th = Math.min(thSrc, thDst);
        const y0 = src.y + src.outUsed + th / 2;
        const y1 = dst.y + dst.inUsed + th / 2;
        src.outUsed += thSrc;
        dst.inUsed += thDst;
        const x0 = src.x + src.width, x1 = dst.x, mx = (x0 + x1) / 2;
        const d = `M${x0} ${y0} C${mx} ${y0}, ${mx} ${y1}, ${x1} ${y1}`;
        const path = svgEl('path', { d, fill: 'none', 'stroke-width': th, class: 'hero-flow-ribbon', style: `--bar-delay:${li * 80}ms` });
        path.onclick = () => evidenceFn(`${src.label} → ${dst.label}`, `${numFmt(l.value)} ${v.unit || ''}`, l.quote, l.source_ids || sids);
        svg.append(path);
      });

      Object.values(pos).forEach(n => {
        svg.append(svgEl('rect', { x: n.x, y: n.y, width: n.width, height: n.height, rx: 3, class: 'hero-flow-node' }));
        const isLeft = n.stageIndex === 0 && n.stagesCount > 1;
        const isRight = n.stageIndex === n.stagesCount - 1;
        const tx = isLeft ? n.x - 8 : isRight ? n.x + n.width + 8 : n.x + n.width / 2;
        const ty = isLeft || isRight ? n.y + n.height / 2 + 4 : (n.idxInStage === 0 ? n.y - 8 : n.y + n.height + 15);
        const lbl = svgEl('text', { x: tx, y: ty, 'text-anchor': isLeft ? 'end' : isRight ? 'start' : 'middle', class: 'hero-lbl-txt' });
        const shortName = n.label.length > 8 ? n.label.slice(0, 7) + '…' : n.label;
        lbl.textContent = `${shortName} (${numFmt(n.total)})`;
        svg.append(lbl);
      });
    } else if (v.kind === 'scenario_range' && Array.isArray(v.points) && v.points.length) {
      const pts = v.points;
      const vals = pts.flatMap(p => [Number(p.low), Number(p.base), Number(p.high)]).filter(Number.isFinite);
      const lo = Math.min(0, ...vals), hi = Math.max(1, ...vals) * 1.1;
      const padL = 44, padR = 24, padT = 22, padB = 34;
      const pw = W - padL - padR, ph = H - padT - padB;
      const xAt = i => pts.length <= 1 ? padL + pw / 2 : padL + (i / (pts.length - 1)) * pw;
      const yAt = val => padT + ph - ((val - lo) / (hi - lo || 1)) * ph;
      [lo, (lo + hi) / 2, hi].forEach(tk => {
        const y = yAt(tk);
        svg.append(svgEl('line', { x1: padL, x2: W - padR, y1: y, y2: y, class: 'hero-grid-line' }));
        const txt = svgEl('text', { x: 4, y: y + 4, class: 'hero-axis-txt' });
        txt.textContent = numFmt(Math.round(tk));
        svg.append(txt);
      });
      const up = pts.map((p, i) => `${xAt(i)},${yAt(p.high)}`);
      const dn = pts.map((p, i) => `${xAt(i)},${yAt(p.low)}`).reverse();
      svg.append(svgEl('polygon', { points: [...up, ...dn].join(' '), class: 'hero-fan-band' }));
      svg.append(svgEl('polyline', { points: pts.map((p, i) => `${xAt(i)},${yAt(p.base)}`).join(' '), fill: 'none', class: 'hero-cum-line' }));
      pts.forEach((p, i) => {
        const cx = xAt(i), cy = yAt(p.base);
        const dot = svgEl('circle', { cx, cy, r: 5, class: 'hero-cum-dot' });
        dot.onclick = () => evidenceFn(p.label, `${p.low}~${p.high} ${v.unit || ''}`, p.quote, p.source_ids || sids);
        svg.append(dot);
        const xl = svgEl('text', { x: cx, y: H - 12, 'text-anchor': 'middle', class: 'hero-lbl-txt' });
        xl.textContent = p.label;
        svg.append(xl);
      });
    } else {
      const pts = Array.isArray(v.points) && v.points.length
        ? v.points.slice(0, 6).map(p => ({ label: p.label, value: Number(p.value) || 0, quote: p.quote, source_ids: p.source_ids }))
        : (v.rows || []).slice(0, 5).map(r => {
            const c = (r.cells || []).filter(Boolean).pop();
            return { label: r.label, value: Number(c?.value) || 0, quote: c?.quote || r.label, source_ids: c?.source_ids || sids };
          });
      const maxVal = Math.max(1, ...pts.map(p => Math.abs(p.value)));
      const padL = 34, padR = 24, padT = 24, padB = 42;
      const pw = W - padL - padR, ph = H - padT - padB;
      const slot = pw / Math.max(1, pts.length);
      const bw = Math.min(44, Math.max(18, slot * 0.52));
      pts.forEach((p, idx) => {
        const cx = padL + idx * slot + slot / 2;
        const bh = (Math.abs(p.value) / maxVal) * ph;
        const by = padT + ph - bh;
        const rect = svgEl('rect', { x: cx - bw / 2, y: by, width: bw, height: bh, rx: 4, class: 'hero-bar is-head', style: `--bar-delay:${idx * 60}ms` });
        rect.onclick = () => evidenceFn(p.label, `${numFmt(p.value)} ${v.unit || ''}`, p.quote, p.source_ids || sids);
        svg.append(rect);
        const vt = svgEl('text', { x: cx, y: Math.max(14, by - 7), 'text-anchor': 'middle', class: 'hero-val-txt' });
        vt.textContent = numFmt(p.value);
        const xl = svgEl('text', { x: cx, y: H - 16, 'text-anchor': 'middle', class: 'hero-lbl-txt' });
        xl.textContent = String(p.label || '').slice(0, 7);
        svg.append(vt, xl);
      });
    }

    box.dataset.replay = String(replayToken);
    box.append(svg);
    return box;
  }

  function create(data, opts = {}) {
    const report = data?.report || {};
    const evidence = typeof opts.evidence === 'function' ? opts.evidence : () => {};
    const initialMode = SCHEME_LABELS.some(([k]) => k === opts.initialMode) ? opts.initialMode : '3d';
    const root = el('div', 'automotive-art auto-hero-studio');
    root.dataset.mode = initialMode;

    const metrics = extractHeroMetrics(report);
    const chartBundle = extractHeroChartSpec(report);
    const mesh = buildCarMesh();
    const mediaReduced = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;

    let currentMode = initialMode;
    let exploded = opts.initialExploded || data?.hero_exploded ? 1 : 0;
    let explodedTarget = exploded;
    let autoCruise = !mediaReduced;
    let yaw = 0.58;
    let pitch = 0.24;
    let dragVel = 0;
    let xrayCutRatio = 0.46;
    let chartTabIdx = 0;
    let cockpitReplay = 1;
    let rafId = 0;
    let webglFailed = false;

    // 1. 3D / X-Ray Shared Interactive Stage with TWO sibling canvases (WebGL + Canvas2D) so X-Ray never hits null context
    const stage3d = el('div', 'auto-hero-stage');
    const stageHdr = el('div', 'auto-hero-stage-hud');
    const stageBadge = el('span', 'auto-hero-badge', '3D 实景展厅 · 拖拽 360° 审视');
    const rendererTag = el('span', 'auto-hero-engine-tag', '');
    stageHdr.append(stageBadge, rendererTag);

    const canvasWrap = el('div', 'auto-hero-canvas-wrap');
    const canvasGl = document.createElement('canvas');
    canvasGl.width = 1360;
    canvasGl.height = 860;
    canvasGl.className = 'auto-hero-canvas';
    canvasGl.setAttribute('aria-label', 'WebGL 三维新能源汽车展示');

    const canvas2d = document.createElement('canvas');
    canvas2d.width = 1360;
    canvas2d.height = 860;
    canvas2d.className = 'auto-hero-canvas';
    canvas2d.setAttribute('aria-label', '二维三维透视新能源汽车展示');

    const anchorSvg = svgEl('svg', { viewBox: '0 0 680 430', class: 'auto-hero-anchors', 'aria-hidden': 'true' });
    canvasWrap.append(canvasGl, canvas2d, anchorSvg);

    const anchorKeys = ['chassis', 'greenhouse', 'battery', 'wheels'];
    const pinDock = el('div', 'auto-hero-pin-dock');
    const pinButtons = metrics.map((m, idx) => {
      const btn = el('button', 'auto-hero-pin');
      btn.type = 'button';
      btn.dataset.anchor = anchorKeys[idx % anchorKeys.length];
      btn.append(el('span', 'pin-dot'), el('strong', 'pin-val', m.value), el('span', 'pin-lbl', m.label));
      btn.onclick = () => evidence(m.label, m.value, m.quote, m.source_ids);
      btn.onmouseenter = () => { btn.classList.add('is-hover'); drawOnce(); };
      btn.onmouseleave = () => { btn.classList.remove('is-hover'); drawOnce(); };
      pinDock.append(btn);
      return { btn, anchor: anchorKeys[idx % anchorKeys.length] };
    });

    const subBar = el('div', 'auto-hero-subbar');
    const btnAssemble = el('button', 'hero-sub-btn' + (explodedTarget === 0 ? ' is-active' : ''), '整车实景');
    btnAssemble.type = 'button';
    const btnExplode = el('button', 'hero-sub-btn' + (explodedTarget === 1 ? ' is-active' : ''), '3D 分层拆解');
    btnExplode.type = 'button';
    const btnCruise = el('button', 'hero-sub-btn' + (autoCruise ? ' is-active' : ''), autoCruise ? '暂停巡展' : '自动巡展');
    btnCruise.type = 'button';
    const btnReset = el('button', 'hero-sub-btn', '复位视角');
    btnReset.type = 'button';

    const xrayControl = el('label', 'hero-xray-slider-wrap');
    xrayControl.append(el('span', '', '透视剖切'));
    const xrayRange = el('input', 'hero-xray-slider');
    xrayRange.type = 'range';
    xrayRange.min = '12';
    xrayRange.max = '88';
    xrayRange.value = String(Math.round(xrayCutRatio * 100));
    const xrayReadout = el('span', 'hero-xray-pct', `${Math.round(xrayCutRatio * 100)}%`);
    xrayRange.oninput = () => {
      xrayCutRatio = Number(xrayRange.value) / 100;
      xrayReadout.textContent = `${xrayRange.value}%`;
      drawOnce();
    };
    xrayControl.append(xrayRange, xrayReadout);

    btnAssemble.onclick = () => {
      explodedTarget = 0;
      btnAssemble.classList.add('is-active');
      btnExplode.classList.remove('is-active');
      ensureLoop();
    };
    btnExplode.onclick = () => {
      explodedTarget = 1;
      btnExplode.classList.add('is-active');
      btnAssemble.classList.remove('is-active');
      ensureLoop();
    };
    btnCruise.onclick = () => {
      autoCruise = !autoCruise;
      btnCruise.textContent = autoCruise ? '暂停巡展' : '自动巡展';
      btnCruise.classList.toggle('is-active', autoCruise);
      ensureLoop();
    };
    btnReset.onclick = () => {
      yaw = 0.58;
      pitch = 0.24;
      dragVel = 0;
      drawOnce();
    };

    subBar.append(btnAssemble, btnExplode, btnCruise, btnReset, xrayControl);
    const caption3d = el('span', 'auto-art-label', '概念结构示意 · 非实车工程尺寸 · 点击下方指标查看材料原文');
    stage3d.append(stageHdr, canvasWrap, pinDock, subBar, caption3d);

    // 2. Dynamic Data Cockpit Stage (zero initial opacity:0 so all cards render at t=0ms)
    const stageCockpit = el('div', 'auto-hero-cockpit');
    const renderCockpit = () => {
      stageCockpit.replaceChildren();
      const head = el('div', 'auto-hero-stage-hud');
      head.append(el('span', 'auto-hero-badge', '动态数据驾驶舱 · 数据源自报告正文'), el('span', 'auto-hero-engine-tag', '点击柱条/节点查原文'));
      const kpiStrip = el('div', 'hero-cockpit-kpis');
      metrics.slice(0, 4).forEach((m, idx) => {
        const card = el('button', 'hero-cockpit-kpi');
        card.type = 'button';
        card.style.setProperty('--bar-delay', `${idx * 45}ms`);
        card.append(el('span', 'kpi-lbl', m.label), el('strong', 'kpi-val', m.value), el('small', 'kpi-src', '原文证据 ↗'));
        card.onclick = () => evidence(m.label, m.value, m.quote, m.source_ids);
        kpiStrip.append(card);
      });
      stageCockpit.append(head, kpiStrip);
      if (chartBundle.specs.length) {
        const activeSpec = chartBundle.specs[chartTabIdx % chartBundle.specs.length];
        stageCockpit.append(renderCockpitChart(activeSpec, evidence, cockpitReplay));
        const ctrl = el('div', 'hero-cockpit-controls');
        if (chartBundle.specs.length > 1) {
          const tabs = el('div', 'hero-cockpit-tabs');
          chartBundle.specs.forEach((sp, i) => {
            const labelText = KIND_SHORT[sp.visual.kind] || sp.visual.title?.slice(0, 8) || `视图 ${i + 1}`;
            const tb = el('button', 'hero-sub-btn' + (i === chartTabIdx ? ' is-active' : ''), labelText);
            tb.type = 'button';
            tb.onclick = () => { chartTabIdx = i; cockpitReplay++; renderCockpit(); };
            tabs.append(tb);
          });
          ctrl.append(tabs);
        }
        const replayBtn = el('button', 'hero-sub-btn', '重播动效');
        replayBtn.type = 'button';
        replayBtn.onclick = () => { cockpitReplay++; renderCockpit(); };
        ctrl.append(replayBtn);
        stageCockpit.append(ctrl);
      } else {
        const empty = el('p', 'hero-cockpit-empty', '点击右侧“查看章节”或上方 KPI 卡片核对原始数据。');
        stageCockpit.append(empty);
      }
    };

    // 3. Minimalist Editorial Cover Stage
    const stageEditorial = el('div', 'auto-hero-editorial');
    const renderEditorial = () => {
      stageEditorial.replaceChildren();
      const edHead = el('div', 'hero-ed-head');
      edHead.append(el('p', 'hero-ed-eyebrow', '关键数据观察 · EVIDENCE BOARD'), el('span', 'auto-hero-engine-tag', `${(report.sections || []).length} 章可溯源`));
      stageEditorial.append(edHead);
      const grid = el('div', 'hero-ed-grid');
      if (metrics.length) {
        metrics.forEach((m, i) => {
          const plate = el('button', 'hero-ed-plate' + (i === 0 ? ' is-primary' : ''));
          plate.type = 'button';
          const meta = el('span', 'plate-meta');
          meta.append(el('span', '', `0${i + 1}`), el('span', '', (m.source_ids?.[0] || 'S01') + ' ↗'));
          const bar = el('span', 'plate-bar');
          const fill = el('span', 'plate-bar-fill');
          fill.style.width = `${Math.max(28, 100 - i * 18)}%`;
          bar.append(fill);
          plate.append(meta, el('span', 'plate-lbl', m.label), el('strong', 'plate-val', m.value), bar);
          plate.onclick = () => evidence(m.label, m.value, m.quote, m.source_ids);
          grid.append(plate);
        });
      } else {
        (report.sections || []).slice(0, 4).forEach((s, i) => {
          const a = el('a', 'hero-ed-chapter', `${String(i + 1).padStart(2, '0')} / ${s.title}`);
          a.href = '#section-' + i;
          grid.append(a);
        });
      }
      stageEditorial.append(grid, el('p', 'hero-ed-foot', '点击任意卡片直接核对报告底层逐字引文，支持无图纯净打印导出。'));
    };

    root.append(stage3d, stageCockpit, stageEditorial);

    let glRenderer = null;
    try {
      glRenderer = createWebGLRenderer(canvasGl, () => { webglFailed = true; drawOnce(); });
    } catch (_) {
      glRenderer = null;
    }

    function drawOnce() {
      if (currentMode !== '3d' && currentMode !== 'xray') return;
      const tones = readThemeTones();
      const w = 680, h = 430;
      const stageScale = 134;
      const cyBase = h * 0.52;

      const projected = mesh.faces.map((f, index) => {
        const ex = f.part.explode;
        const pts = f.points.map(pt => [
          pt[0] + ex[0] * exploded,
          pt[1] + ex[1] * exploded,
          pt[2] + ex[2] * exploded,
        ]);
        const cx3 = (pts[0][0] + pts[1][0] + pts[2][0]) / 3;
        const scr = pts.map(pt => projectPoint(pt, yaw, pitch, w / 2, cyBase, stageScale));
        const rn = rotateNormal(f.normal, yaw, pitch);
        return {
          f,
          index,
          screen: scr,
          centroidX: cx3,
          depths: scr.map(s => s.depth),
          depth: scr.reduce((s, x) => s + x.depth, 0) / scr.length,
          front: -rn[1] * 0.92 + rn[2] * 0.38 > 0.02,
        };
      });

      const useGl = Boolean(glRenderer && !webglFailed && currentMode === '3d');
      canvasGl.hidden = !useGl;
      canvas2d.hidden = useGl;

      if (useGl) {
        const sortedGl = [...projected].sort((a, b) => a.depth - b.depth);
        const ok = glRenderer.draw(sortedGl, mesh, yaw, pitch, tones, exploded);
        if (ok) {
          rendererTag.textContent = exploded > 0.1 ? 'WebGL 3D · 拆解态' : 'WebGL 3D';
          anchorSvg.replaceChildren();
          const cPt = projectPoint([0, 0, 0.0], yaw, pitch, w / 2, cyBase, stageScale);
          // Ground shadow & turntable right under z = 0.0 tires
          anchorSvg.append(svgEl('ellipse', { cx: cPt.x, cy: cPt.y, rx: 245, ry: 56, class: 'hero-gl-shadow' }));
          for (const [wx, wy] of [[-1.42, -0.92], [-1.42, 0.92], [1.42, -0.93], [1.42, 0.93]]) {
            const tp = projectPoint([wx, wy, 0.0], yaw, pitch, w / 2, cyBase, stageScale);
            anchorSvg.append(svgEl('ellipse', { cx: tp.x, cy: tp.y, rx: 32, ry: 9, class: 'hero-gl-tire-shadow' }));
          }
          anchorSvg.append(svgEl('ellipse', { cx: cPt.x, cy: cPt.y + 4, rx: 274, ry: 64, class: 'hero-gl-ring' }));
        } else {
          webglFailed = true;
          canvasGl.hidden = true;
          canvas2d.hidden = false;
          const ctx = canvas2d.getContext('2d');
          if (ctx) renderCanvasFallback(ctx, projected, yaw, pitch, tones, exploded, { scale: stageScale, cyBase, xrayCutRatio: currentMode === 'xray' ? xrayCutRatio : null });
          rendererTag.textContent = currentMode === 'xray' ? 'CAD 透视' : '3D Canvas';
        }
      } else {
        const ctx = canvas2d.getContext('2d');
        if (ctx) {
          renderCanvasFallback(ctx, projected, yaw, pitch, tones, exploded, {
            scale: stageScale,
            cyBase,
            xrayCutRatio: currentMode === 'xray' ? xrayCutRatio : null,
          });
        }
        anchorSvg.replaceChildren();
        rendererTag.textContent = currentMode === 'xray' ? 'CAD 剖切 3D' : '3D Studio';
      }

      // Draw crisp anchor pins tightly affixed to real 3D car assemblies & leading down into dock slots
      pinButtons.forEach(({ btn, anchor }, idx) => {
        const basePt = mesh.anchors[anchor] || [0, 0, 0.5];
        const partExp = mesh.faces.find(f => f.part.group === anchor)?.part.explode || [0, 0, 0];
        const p3 = [
          basePt[0] + partExp[0] * exploded,
          basePt[1] + partExp[1] * exploded,
          basePt[2] + partExp[2] * exploded,
        ];
        const scr = projectPoint(p3, yaw, pitch, w / 2, cyBase, stageScale);
        const dockX = pinButtons.length <= 1 ? 340 : 90 + idx * (500 / (pinButtons.length - 1));
        const elbowY = Math.min(410, Math.max(scr.y + 16, 382));
        const active = btn.classList.contains('is-hover');
        anchorSvg.append(
          svgEl('polyline', {
            points: `${scr.x.toFixed(1)},${scr.y.toFixed(1)} ${scr.x.toFixed(1)},${elbowY.toFixed(1)} ${dockX.toFixed(1)},429`,
            fill: 'none',
            class: 'hero-anchor-line' + (active ? ' is-active' : ''),
          }),
          svgEl('circle', { cx: scr.x, cy: scr.y, r: active ? 5.5 : 3.8, class: 'hero-anchor-dot' + (active ? ' is-active' : '') })
        );
      });
    }

    let dragging = false, lastX = 0, lastY = 0;
    canvasWrap.addEventListener('pointerdown', e => {
      if (currentMode !== '3d' && currentMode !== 'xray') return;
      dragging = true;
      lastX = e.clientX;
      lastY = e.clientY;
      dragVel = 0;
      canvasWrap.setPointerCapture?.(e.pointerId);
      canvasWrap.classList.add('is-dragging');
    });
    canvasWrap.addEventListener('pointermove', e => {
      if (!dragging) return;
      const dx = e.clientX - lastX;
      const dy = e.clientY - lastY;
      lastX = e.clientX;
      lastY = e.clientY;
      yaw += dx * 0.008;
      pitch = clamp(pitch + dy * 0.004, 0.08, 0.68);
      dragVel = dx * 0.008;
      drawOnce();
    });
    const endDrag = () => {
      dragging = false;
      canvasWrap.classList.remove('is-dragging');
      ensureLoop();
    };
    canvasWrap.addEventListener('pointerup', endDrag);
    canvasWrap.addEventListener('pointercancel', endDrag);

    function tick() {
      rafId = 0;
      let moving = false;
      const diffExp = explodedTarget - exploded;
      if (Math.abs(diffExp) > 0.005) {
        exploded += diffExp * 0.16;
        moving = true;
      } else {
        exploded = explodedTarget;
      }
      if (!dragging && Math.abs(dragVel) > 0.0005) {
        yaw += dragVel;
        dragVel *= 0.90;
        moving = true;
      }
      if (!dragging && autoCruise && (currentMode === '3d' || currentMode === 'xray')) {
        yaw += 0.0032;
        moving = true;
      }
      drawOnce();
      if (moving && (currentMode === '3d' || currentMode === 'xray')) {
        rafId = requestAnimationFrame(tick);
      }
    }

    function ensureLoop() {
      if (!rafId && (currentMode === '3d' || currentMode === 'xray')) {
        rafId = requestAnimationFrame(tick);
      }
    }

    function setMode(nextMode) {
      currentMode = SCHEME_LABELS.some(([k]) => k === nextMode) ? nextMode : '3d';
      root.dataset.mode = currentMode;
      stage3d.hidden = !(currentMode === '3d' || currentMode === 'xray');
      stageCockpit.hidden = currentMode !== 'cockpit';
      stageEditorial.hidden = currentMode !== 'editorial';
      const isXray = currentMode === 'xray';
      btnAssemble.hidden = isXray;
      btnExplode.hidden = isXray;
      xrayControl.hidden = !isXray;
      if (isXray) exploded = 0;
      stageBadge.textContent = isXray ? 'CAD 工程透视扫描 · 左实右线剖切' : '3D 实景展厅 · 拖拽 360° 审视';
      if (currentMode === 'cockpit') renderCockpit();
      if (currentMode === 'editorial') renderEditorial();
      if (currentMode === '3d' || currentMode === 'xray') {
        drawOnce();
        ensureLoop();
      } else if (rafId) {
        cancelAnimationFrame(rafId);
        rafId = 0;
      }
    }

    document.addEventListener('report-theme-change', () => {
      drawOnce();
      if (currentMode === 'cockpit') renderCockpit();
    });

    setMode(initialMode);
    return {
      root,
      setMode,
      destroy: () => { if (rafId) cancelAnimationFrame(rafId); },
    };
  }

  return {
    SCHEME_LABELS,
    buildCarMesh,
    projectPoint,
    extractHeroMetrics,
    extractHeroChartSpec,
    create,
  };
})();

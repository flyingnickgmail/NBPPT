const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const heroSrc = fs.readFileSync(path.join(__dirname, '../static/auto_hero.js'), 'utf8');
assert.ok(!heroSrc.includes('innerHTML'), 'auto_hero.js must never use innerHTML');
assert.ok(!/\beval\s*\(/.test(heroSrc) && !heroSrc.includes('new Function'), 'auto_hero.js must never use eval/new Function');

const visualsSrc = fs.readFileSync(path.join(__dirname, '../static/visuals.js'), 'utf8');
const context = { window: {} };
vm.runInNewContext(heroSrc, context);
vm.runInNewContext(visualsSrc, context);

const AH = context.window.ReportAutoHero;
const RV = context.window.ReportVisuals;

// 1. 4 hero schemes registered cleanly
assert.equal(JSON.stringify(AH.SCHEME_LABELS.map(x => x[0])), JSON.stringify(['3d', 'cockpit', 'xray', 'editorial']));

// 2. Sculpted 3D car mesh geometry, normals, and exploded groups
const mesh = AH.buildCarMesh();
assert.ok(mesh.parts.length >= 12, 'mesh must contain multi-part assemblies');
assert.ok(mesh.faces.length >= 400, `sculpted car should have rich face density, got ${mesh.faces.length}`);
assert.equal(mesh.smoothNormals.length, mesh.faces.length);
const groups = new Set(mesh.parts.map(p => p.group));
for (const g of ['body_shell', 'greenhouse', 'chassis', 'battery', 'wheels', 'lights']) {
  assert.ok(groups.has(g), `missing car assembly group: ${g}`);
}
for (const f of mesh.faces) {
  assert.ok(f.normal.every(Number.isFinite), 'all normals must be finite');
  const normLen = Math.hypot(...f.normal);
  assert.ok(normLen > 0.99 && normLen < 1.01, 'normals must be unit length');
}
const roofExp = mesh.parts.find(p => p.group === 'greenhouse').explode;
const chassisExp = mesh.parts.find(p => p.group === 'chassis').explode;
assert.ok(roofExp[2] > 0 && chassisExp[2] < 0, 'exploded assembly separates roof upward and chassis downward');

// 3. Camera projection produces finite 2D points & perspective depth difference
const frontPt = AH.projectPoint([-2.2, 0, 0.5], 0.58, 0.28);
const rearPt = AH.projectPoint([2.2, 0, 0.5], 0.58, 0.28);
assert.ok(Number.isFinite(frontPt.x) && Number.isFinite(frontPt.y));
assert.notEqual(Math.round(frontPt.x), Math.round(rearPt.x));
assert.notEqual(frontPt.persp.toFixed(4), rearPt.persp.toFixed(4));

// 4. Extract grounded metrics and charts from measured_flow + concentration (even when report.metrics is empty)
const sampleReport = {
  title: '华东汽车门店诊断报告',
  metrics: [],
  sections: [
    {
      title: '流失与漏损',
      source_ids: ['S1'],
      visuals: [
        {
          kind: 'measured_flow',
          title: '进厂转化流向',
          unit: '台',
          nodes: [
            { id: 'arrived', label: '进厂基盘', stage: 0 },
            { id: 'settled', label: '结算成交', stage: 1 },
            { id: 'lost', label: '未成交流失', stage: 1 }
          ],
          links: [
            { source: 'arrived', target: 'settled', value: 350, quote: '成交350台', source_ids: ['S1'] },
            { source: 'arrived', target: 'lost', value: 650, quote: '流失650台', source_ids: ['S1'] }
          ]
        },
        {
          kind: 'concentration',
          title: '毛利漏损帕累托',
          unit: '万元',
          items: [
            { label: '配件错配', value: 40, quote: '配件错配40万元', source_ids: ['S1'] },
            { label: '工时漏开', value: 30, quote: '工时漏开30万元', source_ids: ['S1'] }
          ]
        }
      ]
    }
  ]
};

const extractedMetrics = AH.extractHeroMetrics(sampleReport);
assert.ok(extractedMetrics.length === 4);
assert.ok(extractedMetrics.some(m => m.label.includes('配件错配')));
assert.ok(extractedMetrics.some(m => m.label === '进厂基盘 → 结算成交'), `expected Chinese resolved label, got ${JSON.stringify(extractedMetrics)}`);

const chartSpec = AH.extractHeroChartSpec(sampleReport);
assert.equal(chartSpec.specs.length, 2);
assert.equal(chartSpec.specs[0].visual.kind, 'concentration');
assert.equal(chartSpec.specs[1].visual.kind, 'measured_flow');

// 5. Verify visuals.js contextFacts also resolves Chinese labels for measured_flow
const cf = RV.contextFacts(sampleReport.sections[0]);
assert.equal(cf[0].label, '进厂基盘 → 结算成交');
assert.equal(cf[1].label, '进厂基盘 → 未成交流失');

console.log('Auto hero studio & car geometry checks passed');

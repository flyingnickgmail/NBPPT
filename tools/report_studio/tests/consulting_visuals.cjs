const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');

const source = fs.readFileSync(path.join(__dirname, '../static/consulting_visuals.js'), 'utf8');
assert.ok(!source.includes('innerHTML'), 'consulting_visuals.js must never use innerHTML');
assert.ok(!/\beval\s*\(/.test(source) && !source.includes('new Function'), 'consulting_visuals.js must never use eval');

const context = { window: {} };
vm.runInNewContext(source, context);
const RC = context.window.ReportConsulting;

// 1. concentrationData descending sort and cumulative 100%
const conc = RC.concentrationData({
  items: [
    { label: '小项', value: 10, quote: 'q3', source_ids: [] },
    { label: '大项', value: 60, quote: 'q1', source_ids: [] },
    { label: '中项', value: 30, quote: 'q2', source_ids: [] }
  ]
});
assert.deepEqual(conc.map(x => x.label), ['大项', '中项', '小项']);
assert.equal(Math.round(conc[0].sharePct), 60);
assert.equal(Math.round(conc[1].cumPct), 90);
assert.equal(Math.round(conc[2].cumPct), 100);

// 2. cohortDomain ignores null missing cells
const cd = RC.cohortDomain({
  rows: [
    { label: 'Q1', cells: [{ value: 50 }, null] },
    { label: 'Q2', cells: [{ value: 80 }, { value: 65 }] }
  ]
});
assert.equal(cd.min, 50);
assert.equal(cd.max, 80);

// 3. scenarioBounds includes bounds
const sb = RC.scenarioBounds({
  points: [
    { low: 40, base: 50, high: 60 },
    { low: 55, base: 75, high: 95 }
  ]
});
assert.ok(sb[0] <= 40 && sb[1] >= 95);

// 4. flowLayout places stages strictly left-to-right
const fl = RC.flowLayout({
  nodes: [
    { id: 'a', label: 'A', stage: 0 },
    { id: 'b', label: 'B', stage: 1 },
    { id: 'c', label: 'C', stage: 1 }
  ],
  links: [
    { source: 'a', target: 'b', value: 70 },
    { source: 'a', target: 'c', value: 30 }
  ]
});
const na = fl.nodes.find(n => n.id === 'a');
const nb = fl.nodes.find(n => n.id === 'b');
assert.ok(na.x < nb.x);
assert.ok(fl.links[0].thickness > fl.links[1].thickness);
assert.ok(!source.includes("'bar-fill pareto-bar'"), 'pareto-bar must not mix bar-fill CSS height:100%');

// 4b. Large-magnitude flow values must never overflow SVG bounds
const flLarge = RC.flowLayout({
  nodes: [
    { id: 'intake', label: '进厂', stage: 0 },
    { id: 'won', label: '成交', stage: 1 },
    { id: 'lost', label: '流失', stage: 1 }
  ],
  links: [
    { source: 'intake', target: 'won', value: 350 },
    { source: 'intake', target: 'lost', value: 650 }
  ]
}, 580, 240);
flLarge.nodes.forEach(n => {
  assert.ok(n.y >= 0 && n.y + n.height <= flLarge.height, `node ${n.id} must fit inside [0, ${flLarge.height}]`);
});

// 5. evaluateCalculator covers all 4 whitelisted formulas
const calcSpec = {
  baselines: [
    { id: 'base_a', value: 100 },
    { id: 'base_b', value: 50 }
  ],
  levers: [
    { id: 'lv', min_value: 0, max_value: 100, default_value: 20, step: 1 }
  ],
  outputs: [
    { label: '线性', unit: '个', base_ref: 'base_a', lever_ref: 'lv', formula: 'linear_add', factor: 0.5 },
    { label: '提升', unit: '元', base_ref: 'base_a', lever_ref: 'lv', formula: 'percent_lift', factor: 1 },
    { label: '乘法', unit: '元', base_ref: 'base_a', lever_ref: 'lv', formula: 'multiply_lever', factor: 0.1 },
    { label: '比值', unit: 'x', base_ref: 'base_a', lever_ref: 'lv', formula: 'ratio_change', factor: 1, secondary_base_ref: 'base_b' }
  ]
};
const res = RC.evaluateCalculator(calcSpec, { lv: 20 });
assert.equal(res[0].simulatedValue, 110);
assert.equal(res[1].simulatedValue, 120);
assert.equal(res[2].simulatedValue, 200);
assert.equal(res[3].simulatedValue, 2.4);

console.log('Consulting visuals JS checks passed');

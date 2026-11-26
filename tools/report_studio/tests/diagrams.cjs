const fs=require('node:fs'),vm=require('node:vm'),assert=require('node:assert/strict');
const context={window:{}};
vm.runInNewContext(fs.readFileSync(__dirname+'/../static/diagrams.js','utf8'),context);
const d=context.window.ReportDiagrams;
const node=(label)=>({label,detail:'有来源的业务职责，不是实绩。',scope:'拟采用',nature:'proposed',icon:'document',quote:'原文',source_ids:['S']});
for(const form of ['relation','hub','sequence','layers','ladder']){
 const nodes=Array.from({length:form==='hub'?5:4},(_,i)=>node('对象'+i));
 const c={form,nodes,edges:nodes.slice(1).map((_,i)=>({origin:form==='hub'?0:i,target:i+1}))};
 for(const compact of [false,true]){
  const g=d.geometry(c,compact);assert.equal(g.positions.length,nodes.length);
  assert.ok(g.positions.every(p=>p.x>=0&&p.x<=g.w&&p.y>=0&&p.y<g.h));
  assert.equal(g.w,compact?640:1080);
 }
}
assert.ok(d.wrap('客户与车辆的关系',80,26).length>=3,'narrow labels wrap rather than shrink');
const branch={form:'relation',nodes:['客户','车辆','事项','负责人'].map(node),edges:[{origin:0,target:1},{origin:1,target:2},{origin:0,target:3}]};
const g=d.geometry(branch,false);assert.ok(g.positions[2].x>g.positions[1].x&&g.positions[1].x>g.positions[0].x,'source relationships determine depth');
const changed=d.geometry({...branch,edges:[{origin:0,target:1},{origin:0,target:2},{origin:0,target:3}]},false);
assert.equal(changed.positions[1].x,changed.positions[2].x,'changing the relationship changes the layout');
class Element{
 constructor(tag){this.tagName=tag;this.attrs={};this.children=[];this.textContent='';this.className='';}
 append(...items){this.children.push(...items);}
 setAttribute(k,v){this.attrs[k]=String(v);}
 replaceChildren(...items){this.children=items;}
}
const el=(tag,cls,text)=>{const n=new Element(tag);n.className=cls||'';n.textContent=text||'';return n;};
const svgEl=(tag,attrs)=>{const n=new Element(tag);Object.entries(attrs).forEach(([k,v])=>n.setAttribute(k,v));return n;};
const flatten=n=>[n,...n.children.flatMap(flatten)];
const shown=[];
for(const form of ['relation','hub','sequence','layers','ladder']){
 const nodes=Array.from({length:form==='hub'?5:4},(_,i)=>node(i===0?'<script>literal</script>':'对象'+i));
 const c={form,title:'测试图解',question:'这是什么关系？',nodes,edges:nodes.slice(1).map((_,i)=>({origin:form==='hub'?0:i,target:i+1,label:'关联',meaning:form==='sequence'?'sequence':'related',quote:'关系原文',source_ids:['S']}))};
 const root=d.render(c,{el,svgEl,show:(...args)=>shown.push(args),sourceText:'合成材料'}),all=flatten(root);
 const items=all.filter(n=>n.attrs.class==='semantic-node');assert.equal(items.length,nodes.length);
 items[0].onclick();assert.equal(shown.at(-1)[0],'<script>literal</script>');
 assert.ok(all.every(n=>!('innerHTML' in n)),'semantic labels never become executable markup');
 assert.ok(all.some(n=>n.tagName==='tspan'&&n.textContent.includes('<script>')),'labels stay inert SVG text');
 assert.ok(all.some(n=>n.attrs['data-item-index']==='3'),'reading focus binds to real node indices');
}
console.log('semantic diagrams: geometry, source relations and responsive layouts passed');

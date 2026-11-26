/* Source-bound, model-selected semantic diagrams. No executable model SVG/HTML. */
window.ReportDiagrams=(()=>{
  const pal=()=>{
    const isNight=typeof document!=='undefined'&&document.body?.classList?.contains('night');
    const b=typeof window!=='undefined'?window.ReportBrand?.currentPalette?.(isNight):null;
    return {
      paper:b?.paper||'#F5F1E9',
      ink:b?.ink||'#252824',
      muted:b?.muted||'#696C63',
      line:b?.line||'#D1D4C7',
      copper:b?.accent||'#B45F36',
      soft:b?.soft||'#EDE3D5',
      green:'#667C6C'
    };
  };
  const nature={recorded:'材料记载',proposed:'方案建议',unresolved:'待验证'};
  const paths={
    person:'M0-2a10 10 0 1 0 0-20a10 10 0 1 0 0 20M-21 24C-21 0 21 0 21 24',
    vehicle:'M-29 10V-2L-20-7L-13-21H14L24-7L29-2V10ZM-20-7H24M-11-19V-7M14-19V-7M-23 11a5 5 0 1 0 10 0a5 5 0 1 0-10 0M13 11a5 5 0 1 0 10 0a5 5 0 1 0-10 0',
    case:'M-23-19H-5L2-12H24V23H-23ZM-12 0H13M-12 10H6',
    contact:'M-25-21H25V9H3L-13 23V9H-25ZM-14-8H14M-14 1H4',
    calendar:'M-24-21H24V24H-24ZM-24-7H24M-12-28V-15M12-28V-15M-13 4H-7M6 4H12M-13 14H-7M6 14H12',
    shield:'M0-27L24-17V1Q22 17 0 29Q-22 17-24 1V-17ZM-12-1L-2 10L14-10',
    document:'M-21-27H11L24-14V27H-21ZM10-27V-13H24M-11-2H13M-11 9H13M-11 19H5',
    data:'M-25-17C-25-30 25-30 25-17C25-4-25-4-25-17ZM-25-17V19C-25 32 25 32 25 19V-17M-25 1C-25 14 25 14 25 1',
    system:'M-29-22H29V16H-29ZM0 16V28M-14 28H14M-21-12H-3M-21-3H14',
    team:'M-8-7a8 8 0 1 0 0-16a8 8 0 1 0 0 16M-25 21C-25 1 9 1 9 21M18-5a7 7 0 1 0 0-14M15 6Q31 6 31 23',
    service:'M-27 23L9-13M7-25Q-4-18 7-7Q18 4 27-7L15-8L10-15L10-27M-28 16L-18 26',
    target:'M0-28a28 28 0 1 0 0 56a28 28 0 1 0 0-56M0-15a15 15 0 1 0 0 30a15 15 0 1 0 0-30M0-4a4 4 0 1 0 0 8a4 4 0 1 0 0-8'
  };
  const widthOf=t=>Array.from(t).reduce((sum,ch)=>sum+(/[\x00-\xff]/.test(ch)?.55:1),0);
  function wrap(text,width,size){
    const lines=[];let line='';
    for(const ch of Array.from(text||'')){if(ch==='\n'||(line&&widthOf(line+ch)*size>width)){lines.push(line);line=ch==='\n'?'':ch;}else line+=ch;}
    if(line)lines.push(line);return lines;
  }
  function geometry(c,compact=false){
    const w=compact?640:1080,n=c.nodes.length,positions=[];
    const tail=node=>{
      const width=compact?268:236,label=compact?27:24,detail=compact?24:20;
      return 79+wrap(node.label,width,label).length*label*1.5+38+Math.max(0,wrap(node.detail,width,detail).length-1)*detail*1.5+12;
    };
    if(c.form==='layers'){
      let y=66;
      c.nodes.forEach(node=>{const titleHeight=wrap(node.label,w-185,compact?28:27).length*42,detailHeight=wrap(node.detail,w-195,compact?25:22).length*(compact?38:33),height=Math.max(compact?175:130,titleHeight+detailHeight+62);positions.push({x:w/2,y,height,titleHeight,detailHeight});y+=height+28;});
      return {w,h:y+24,positions,mode:'layers'};
    }
    if(((c.form==='sequence'||c.form==='ladder')&&compact)||(c.form==='sequence'&&n>4)){
      let y=85;c.nodes.forEach(node=>{const titleHeight=wrap(node.label,w-180,28).length*42,detailHeight=wrap(node.detail,w-180,25).length*38;positions.push({x:70,y,titleHeight});y+=Math.max(210,titleHeight+detailHeight+108);});
      return {w,h:y+25,positions,mode:'vertical'};
    }
    if(c.form==='ladder'){
      c.nodes.forEach((_,i)=>positions.push({x:110+i*(w-220)/(n-1),y:450-i*58}));
      return {w,h:650+Math.ceil(n/2)*100,positions,mode:'ladder'};
    }
    if(c.form==='sequence'){
      const rowCount=n>4?2:1,perRow=Math.ceil(n/rowCount),rowHeight=310;
      c.nodes.forEach((_,i)=>positions.push({x:180+(i%perRow)*(w-360)/(perRow-1||1),y:100+Math.floor(i/perRow)*rowHeight}));
      return {w,h:rowCount*rowHeight+70,positions,mode:'sequence'};
    }
    if(c.form==='hub'&&!compact){
      const radius=Math.max(270,...c.nodes.map(node=>tail(node)+90)),center=radius+95;
      positions.push({x:w/2,y:center});
      c.nodes.slice(1).forEach((_,i)=>{const angle=-Math.PI/2+i*Math.PI*2/(n-1);positions.push({x:w/2+376*Math.cos(angle),y:center+radius*Math.sin(angle)});});
      return {w,h:center+radius+Math.max(...c.nodes.map(tail))+90,positions,mode:'network'};
    }
    // Graph depth follows only the submitted, validated relationships; no fake stages.
    const depths=Array(n).fill(-1);depths[0]=0;
    for(let pass=0;pass<n;pass++)for(const e of c.edges){if(depths[e.origin]>=0&&depths[e.target]<0)depths[e.target]=depths[e.origin]+1;if(depths[e.target]>=0&&depths[e.origin]<0)depths[e.origin]=depths[e.target]+1;}
    const levels=[...new Set(depths)].sort((a,b)=>a-b),maxRows=Math.max(...levels.map(d=>depths.filter(x=>x===d).length));
    if(compact||levels.length>3){
      let y=95;
      for(const d of levels){const ids=depths.map((x,i)=>x===d?i:-1).filter(i=>i>=0);
        for(let j=0;j<ids.length;j+=2){const row=ids.slice(j,j+2);row.forEach((id,k)=>positions[id]={x:row.length===1?w/2:w/4+w/2*k,y});y+=Math.max(...row.map(id=>tail(c.nodes[id])))+100;}}
      return {w,h:y+25,positions,mode:'network'};
    }
    const rowHeight=Math.max(270,...c.nodes.map(node=>tail(node)+90));
    levels.forEach((d,col)=>{const ids=depths.map((x,i)=>x===d?i:-1).filter(i=>i>=0);ids.forEach((id,row)=>positions[id]={x:144+col*(w-288)/(levels.length-1||1),y:100+row*rowHeight+(maxRows-ids.length)*rowHeight/2});});
    return {w,h:maxRows*rowHeight+120,positions,mode:'network'};
  }
  function draw(c,compact,env){
    const P=pal();
    const {svgEl}=env,g=geometry(c,compact),{w,h,positions,mode}=g;
    const svg=svgEl('svg',{xmlns:'http://www.w3.org/2000/svg',viewBox:`0 0 ${w} ${h}`,class:'semantic-svg',role:'group','aria-label':c.question});
    svg.append(svgEl('rect',{width:w,height:h,fill:P.paper}));
    const text=(parent,x,y,value,size=24,color=P.ink,anchor='start',width=w-96,weight=400,mask=false)=>{
      const lines=wrap(value,width,size);
      if(mask){const bw=Math.min(width,Math.max(...lines.map(widthOf),0)*size)+16,bh=Math.max(1,lines.length)*size*1.5+8;parent.append(svgEl('rect',{x:anchor==='middle'?x-bw/2:anchor==='end'?x-bw:x-8,y:y-size-4,width:bw,height:bh,fill:P.paper,class:'semantic-label-ground'}));}
      const t=svgEl('text',{x,y,fill:color,'font-family':'PingFang SC,Microsoft YaHei,sans-serif','font-size':size,'font-weight':weight,'text-anchor':anchor});
      lines.forEach((line,i)=>{const part=svgEl('tspan',{x,dy:i?size*1.5:0});part.textContent=line;t.append(part);});parent.append(t);return t;
    };
    const path=(parent,d,color=P.line,extra={})=>{const p=svgEl('path',{d,fill:'none',stroke:color,'stroke-width':2,...extra});parent.append(p);return p;};
    const circle=(parent,x,y,r,fill,stroke)=>parent.append(svgEl('circle',{cx:x,cy:y,r,fill,stroke,'stroke-width':1.7}));
    const bind=(node,fn,label)=>{node.setAttribute('role','button');node.setAttribute('tabindex','0');node.setAttribute('aria-label',label);node.onclick=fn;node.onkeydown=e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();fn();}};};
    if(mode==='layers'){
      positions.forEach((p,i)=>{const y=p.y-38;svg.append(svgEl('rect',{x:44,y,width:w-88,height:p.height,rx:4,fill:i===c.nodes.length-1?P.soft:'#E8EAE1'}));path(svg,`M44 ${y+p.height}L62 ${y+p.height+12}H${w-26}V${y+14}`,P.line);});
    }else if(mode==='ladder'){
      let d=`M54 ${positions[0].y+30}`;
      positions.forEach((p,i)=>{d+=`H${p.x+95}`;if(i<nodesCount(c)-1)d+=`V${positions[i+1].y+30}`;});path(svg,d,P.ink);
    }
    c.edges.forEach((e,i)=>{
      const a=positions[e.origin],b=positions[e.target],edge=svgEl('g',{class:'semantic-edge','data-from-index':e.origin,'data-to-index':e.target});
      if(compact&&c.form==='hub'){
        const root=positions[0],n=c.nodes[0],other=positions[e.origin===0?e.target:e.origin];
        const start=root.y+79+wrap(n.label,268,27).length*40.5+38+(wrap(n.detail,268,24).length-1)*36+24;
        // A shared side trunk keeps lower spokes visibly connected to the same
        // center, instead of appearing to continue through an earlier child.
        path(edge,`M${root.x} ${start}H28V${other.y-68}H${other.x}V${other.y-48}`,P.line);
      }else if(mode!=='layers'&&mode!=='ladder'){
        const dx=b.x-a.x,dy=b.y-a.y,l=Math.hypot(dx,dy)||1,r=mode==='vertical'?13:48;
        let x1=a.x+dx/l*r,y1=a.y+dy/l*r,x2=b.x-dx/l*r,y2=b.y-dy/l*r;
        if(compact&&mode==='network'&&b.y>a.y){const n=c.nodes[e.origin],label=wrap(n.label,268,27).length,detail=wrap(n.detail,268,24).length;x1=a.x;y1=a.y+79+label*40.5+38+(detail-1)*36+24;x2=b.x;y2=b.y-48;}
        path(edge,`M${x1} ${y1}L${x2} ${y2}`,e.meaning==='sequence'?P.copper:P.line,{'stroke-dasharray':c.nodes[e.target].nature==='unresolved'?'6 5':''});
        if(['sequence','authorizes','reference'].includes(e.meaning)){
          const ux=dx/l,uy=dy/l;path(edge,`M${x2-ux*11-uy*5} ${y2-uy*11+ux*5}L${x2} ${y2}L${x2-ux*11+uy*5} ${y2-uy*11-ux*5}`,P.copper);
        }
      }
      svg.append(edge);
    });
    c.nodes.forEach((node,i)=>{
      const p=positions[i],group=svgEl('g',{class:'semantic-node','data-item-index':i,'data-motion-order':i});
      const color=node.nature==='unresolved'?P.muted:node.nature==='recorded'?P.green:P.copper;
      const show=()=>env.show(node.label,node.detail+' · '+nature[node.nature],node.quote,node.source_ids);
      bind(group,show,node.label+'：'+node.detail+'；'+nature[node.nature]+'，查看原文');
      const icon=(x,y,s=.75)=>group.append(svgEl('path',{d:paths[node.icon]||paths.document,transform:`translate(${x} ${y}) scale(${s})`,fill:'none',stroke:color,'stroke-width':2,'stroke-linecap':'round','stroke-linejoin':'round'}));
      if(mode==='layers'){
        icon(82,p.y+15,.65);text(group,125,p.y,node.label,compact?28:27,P.ink,'start',w-185,600);
        text(group,125,p.y+p.titleHeight+4,node.detail,compact?25:22,P.muted,'start',w-195);
        text(group,58,p.y+p.titleHeight+p.detailHeight+20,[node.scope,nature[node.nature]].filter(Boolean).join(' · '),18,color,'start',w-110);
      }else if(mode==='vertical'){
        circle(group,p.x,p.y,32,P.soft,P.line);icon(p.x,p.y,.6);
        text(group,132,p.y-13,node.label,28,P.ink,'start',w-180,600);
        text(group,132,p.y+p.titleHeight-10,[node.scope,nature[node.nature]].filter(Boolean).join(' · '),21,color,'start',w-180);
        text(group,132,p.y+p.titleHeight+36,node.detail,25,P.muted,'start',w-180);
      }else if(mode==='ladder'){
        text(group,p.x,p.y-72,node.label,24,color,'middle',174,600);
        text(group,p.x,p.y+63,node.scope||nature[node.nature],18,color,'middle',170);
        circle(group,p.x,p.y-5,18,P.soft,color);icon(p.x,p.y-5,.36);
        const row=Math.floor(i/2),col=i%2,x=54+col*(w/2),y=592+row*100;
        text(group,x,y,node.label+' · '+nature[node.nature],21,color,'start',w/2-80,600);
        text(group,x,y+34,node.detail,20,P.muted,'start',w/2-90);
      }else{
        const nodeW=compact?268:mode==='sequence'?Math.min(280,(w-100)/c.nodes.length-28):c.form==='hub'?220:236;
        circle(group,p.x,p.y,42,node.nature==='recorded'?'#E5EAE2':P.soft,P.line);icon(p.x,p.y,.78);
        text(group,p.x,p.y+79,node.label,compact?27:24,P.ink,'middle',nodeW,600,true);
        const labelLines=wrap(node.label,nodeW,compact?27:24).length;
        const sy=p.y+79+labelLines*(compact?40:36);
        text(group,p.x,sy,node.scope||nature[node.nature],19,color,'middle',nodeW,400,true);
        text(group,p.x,sy+38,node.detail,compact?24:20,P.muted,'middle',nodeW,400,true);
      }
      svg.append(group);
    });
    return svg;
  }
  function nodesCount(c){return c.nodes.length;}
  function downloadableSvg(svg,c,source){
    const P=pal();
    const ns='http://www.w3.org/2000/svg',[,,w,h]=svg.getAttribute('viewBox').split(' ').map(Number),size=w<800?26:24;
    const foot=wrap(c.note||'图形用于解释材料中的关系，不表示规模、效果或完成率。',w-88,size);
    const sourceLines=wrap(source||'来源见原报告',w-88,18),height=h+175+foot.length*size*1.5+sourceLines.length*27;
    const root=document.createElementNS(ns,'svg');root.setAttribute('xmlns',ns);root.setAttribute('viewBox',`0 0 ${w} ${height}`);root.setAttribute('width',w);root.setAttribute('height',height);
    const add=(tag,attrs,text)=>{const n=document.createElementNS(ns,tag);for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);if(text!==undefined)n.textContent=text;root.append(n);return n;};
    add('rect',{width:w,height,fill:P.paper});
    const title=wrap(c.title,w-88,w<800?32:36);title.forEach((line,i)=>add('text',{x:44,y:52+i*42,fill:P.ink,'font-family':'Songti SC,serif','font-size':w<800?32:36,'font-weight':600},line));
    const top=60+title.length*42;const clone=svg.cloneNode(true);clone.setAttribute('y',top);clone.setAttribute('width',w);clone.setAttribute('height',h);root.append(clone);
    let y=top+h+35;foot.forEach(line=>{add('text',{x:44,y,fill:P.muted,'font-size':size,'font-family':'PingFang SC,sans-serif'},line);y+=size*1.5;});y+=15;
    sourceLines.forEach(line=>{add('text',{x:44,y,fill:P.muted,'font-size':18,'font-family':'PingFang SC,sans-serif'},line);y+=27;});
    root.setAttribute('height',y+25);root.setAttribute('viewBox',`0 0 ${w} ${y+25}`);
    return new XMLSerializer().serializeToString(root);
  }
  function render(c,env){
    const {el}=env,root=el('div','semantic-diagram'),stage=el('div','semantic-stage'),tools=el('div','semantic-tools'),status=el('span','semantic-download-status');status.setAttribute('aria-live','polite');
    root.append(el('p','semantic-question',c.question),stage);
    const redraw=()=>{const compact=typeof matchMedia==='function'&&matchMedia('(max-width:600px)').matches;stage.replaceChildren(draw(c,compact,env));};redraw();
    // Full relationships remain readable without hover and in downloaded images.
    if(c.edges.length){const links=el('details','semantic-relations');links.append(el('summary','','查看关系与逐条依据'));
      c.edges.forEach(e=>{const b=el('button','semantic-relation',c.nodes[e.origin].label+' · '+e.label+' · '+c.nodes[e.target].label);b.type='button';b.onclick=()=>env.show(e.label,b.textContent,e.quote,e.source_ids);links.append(b);});root.append(links);}
    const save=(blob,name)=>{const url=URL.createObjectURL(blob),a=document.createElement('a'),dot=name.lastIndexOf('.'),base=dot<0?name:name.slice(0,dot),ext=dot<0?'':name.slice(dot);a.href=url;a.download=Array.from(base.replace(/[\\/:*?"<>|]/g,'-')).slice(0,60).join('')+ext;a.click();setTimeout(()=>URL.revokeObjectURL(url),1500);};
    const vector=el('button','','下载矢量图'),png=el('button','','下载内容图');vector.type=png.type='button';
    vector.onclick=()=>save(new Blob([downloadableSvg(stage.querySelector('svg'),c,env.sourceText)],{type:'image/svg+xml;charset=utf-8'}),c.title+'.svg');
    png.onclick=async()=>{png.disabled=true;status.textContent='正在生成图片…';let url;try{await document.fonts.ready;const xml=downloadableSvg(stage.querySelector('svg'),c,env.sourceText),img=new Image();url=URL.createObjectURL(new Blob([xml],{type:'image/svg+xml;charset=utf-8'}));await new Promise((ok,no)=>{img.onload=ok;img.onerror=no;img.src=url;});const canvas=document.createElement('canvas');canvas.width=img.width*2;canvas.height=img.height*2;canvas.getContext('2d').drawImage(img,0,0,canvas.width,canvas.height);const blob=await new Promise(ok=>canvas.toBlob(ok,'image/png'));if(!blob)throw Error('empty');save(blob,c.title+'.png');status.textContent='图片已生成';}catch(_){status.textContent='导出失败，请下载矢量图';}finally{if(url)URL.revokeObjectURL(url);png.disabled=false;}};
    tools.append(png,vector,status);root.append(tools);
    if(typeof matchMedia==='function'){const media=matchMedia('(max-width:600px)');media.addEventListener?.('change',redraw);}
    if(typeof document!=='undefined'&&document.addEventListener){document.addEventListener('report-theme-change',redraw);}
    return root;
  }
  return {render,geometry,wrap,downloadableSvg};
})();

const $=id=>document.getElementById(id);let current=null,html='',previewUrl='',currentJobId='';
const reportConfig=window.ReportStudioConfig||{},reportAPI=reportConfig.apiBase||'/api';
const reportRoute=path=>reportAPI+path.slice('/api'.length);
let reportStage='';
// Reproducible viewport review without changing the browser's own window.
const reviewWidth=Number(new URLSearchParams(location.search).get('previewWidth'));
if([375,768,1024,1440].includes(reviewWidth)){Object.assign($('preview').style,{width:reviewWidth+'px',maxWidth:'none',flexShrink:'0',transition:'none'});$('preview').parentElement.style.justifyContent='flex-start';}
async function api(path,body,method){const opts=method?{method}:body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{};const res=await fetch(reportRoute(path),opts);if(res.status===401&&reportConfig.platform){location.assign('/?next=reports');throw Error('登录已过期，请重新登录。');}if(!res.ok){let msg='请求失败';try{const data=await res.json();msg=typeof data.detail==='string'?data.detail:'输入格式不符合要求，请检查材料长度和结构。';}catch{}throw Error(msg);}if(path==='/api/export')return res.text();if(path.startsWith('/api/export-pptx'))return res.blob();const data=await res.json();if(res.status===202&&data.status_url&&path!=='/api/overview'){loadReportHistory();for(;;){await new Promise(resolve=>setTimeout(resolve,1800));const job=await ReportOverviewGenerate.request(data.status_url);reportStage=job.message;$('status').textContent=job.message;if(job.state==='failed')throw Error(job.message);if(job.state==='completed')return ReportOverviewGenerate.request(data.status_url+'/result');}}return data;}
async function loadReportHistory(){
  const box=$('report-history');if(!box)return;
  try{
    const data=await api('/api/jobs');box.replaceChildren();
    for(const item of data.items){
      const row=document.createElement('div'),button=document.createElement('button');button.type='button';
      button.textContent=item.title+' · '+(item.state==='completed'?'已保存':item.state==='failed'?'载入并重试':'查看进度');
      button.onclick=async()=>{
        try{
          const state=await api('/api/jobs/'+item.id);
          if(state.state==='completed'){
            const saved=await api('/api/jobs/'+item.id+'/result');await show({...saved,mode:'import'});
            $('content').value=saved.content;$('title').value=saved.report.title;
            $('status').textContent='已载入保存的报告；可继续复审或生成分享图。';
          }else if(state.state==='failed'){
            const input=await api('/api/jobs/'+item.id+'/input');
            if(input.report)await show({...input,mode:'import'});
            $('content').value=input.content;$('title').value=input.report?.title||input.title||'';
            if(input.mode==='local'||input.mode==='ai')$('mode').value=input.mode;
            $('status').textContent='原始输入已恢复。'+state.message;
          }else{$('status').textContent=state.message;}
          count();loadReportHistory();
        }catch(e){$('status').textContent=e.message;}
      };
      row.append(button);
      if(item.preview_url){const link=document.createElement('a');link.href=item.preview_url;link.target='_blank';link.rel='noopener';link.textContent='打开 ↗';row.append(link);}
      box.append(row);
    }
    if(!data.items.length)box.textContent='生成或导入后，报告会保存在这里。';
  }catch(e){box.textContent=e.message;}
}
function save(blob,name){const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);}
async function show(data){
  const next=await api('/api/export',data),preview=await api('/api/preview',data),review=await api('/api/review',data);
  $('review').hidden=false;$('review-summary').textContent=review.findings.length?`本次质量检查 · ${review.findings.length} 项待核对`:'基础检查通过 · 内容仍需审核';
  $('review-items').replaceChildren();for(const item of review.findings){const li=document.createElement('li');li.textContent=item.detail;$('review-items').append(li);}
  current=data;html=next;previewUrl=preview.url;currentJobId=preview.id||'';$('preview').src=previewUrl;
  if($('brand')&&typeof data.brand_id==='string')$('brand').value=data.brand_id;
  if($('hero-style')&&typeof data.hero_style==='string')$('hero-style').value=data.hero_style;
  if($('share-report'))$('share-report').hidden=!(reportConfig.platform&&currentJobId);
  $('preview-label').textContent=data.mode==='ai'?'智能编排 · 内容待审核':data.mode==='local'?'原文排版':data.mode==='import'?'导入报告 · 内容待审核':'演示材料 · 虚构数据';
  $('resume-report').hidden=data.mode!=='import';
  loadReportHistory();
}
function count(){$('count').textContent=$('content').value.length.toLocaleString()+' / 60,000 字';}$('content').oninput=count;
$('mode').onchange=()=>{$('mode-note').textContent=$('mode').value==='ai'?(reportConfig.platform?'按材料组织观点和图表，使用服务端模型账户额度；报告与分享图分别生成。':'模型整理章节、观点和可比数据。材料会发往 Codex 配置的模型服务，使用现有账户额度。'):'按原文标题和列表排版，不生成分析观点，也不自动提取数字图表。';};
$('form').onsubmit=async e=>{e.preventDefault();$('generate').disabled=true;reportStage='';const started=Date.now();$('status').textContent=$('mode').value==='ai'?'正在编排内容、核对材料并设计场景…':'正在排版原文…';const timer=setInterval(()=>{$('status').textContent=reportConfig.platform?`${reportStage||'正在组织材料'} · 已等待 ${Math.floor((Date.now()-started)/1000)} 秒。任务在后台继续，可稍后从“我的报告”查看。`:`正在生成 · 已等待 ${Math.floor((Date.now()-started)/1000)} 秒。包含材料检查、内容复审与视觉设计；长材料可能需要数分钟，请保持页面打开。`;},1000);try{await show(await api('/api/generate',{content:$('content').value,title:$('title').value,mode:$('mode').value,theme:$('theme').value,brand_id:$('brand')?.value||'',engine_mode:$('engine-mode')?.value||'dual',hero_style:$('hero-style')?.value||'auto'}));$('status').textContent='报告已生成。请核对正文与数据，再下载使用。';}catch(err){$('status').textContent=err.message;}finally{clearInterval(timer);$('generate').disabled=false;}};
$('sample').onclick=async()=>{try{const sample=await api('/api/sample');$('content').value=sample.content;$('title').value=sample.report.title;count();await show({...sample,theme:$('theme').value,brand_id:$('brand')?.value||'',hero_style:$('hero-style')?.value||'auto'});$('status').textContent='已载入演示材料。数据为虚构，可修改后重新生成。';}catch(err){$('status').textContent=err.message;}};
$('theme').onchange=async()=>{if(current)try{await show({...current,theme:$('theme').value});}catch(err){$('status').textContent=err.message;}};
if($('brand'))$('brand').onchange=async()=>{if(current)try{await show({...current,brand_id:$('brand').value});}catch(err){$('status').textContent=err.message;}};
if($('hero-style'))$('hero-style').onchange=async()=>{if(current)try{await show({...current,hero_style:$('hero-style').value});}catch(err){$('status').textContent=err.message;}};
$('file').onchange=async e=>{const f=e.target.files[0];if(!f)return;try{const lower=f.name.toLowerCase(),jsonFile=lower.endsWith('.json'),plainFile=lower.endsWith('.txt')||lower.endsWith('.md');if(jsonFile||plainFile){if(f.size>(jsonFile?10000000:500000))throw Error(jsonFile?'结构化报告超过 10 MB，请缩小概览图片后导入。':'文件过大，请使用不超过 60,000 字的文本。');const text=await f.text();if(jsonFile){const parsed=JSON.parse(text);await show({...parsed,mode:'import'});$('content').value=parsed.content;$('title').value=parsed.report.title;}else{if(text.length>60000)throw Error('材料超过 60,000 字，请精简后导入。');$('content').value=text;}}else{if(f.size>15000000)throw Error('文档大小不能超过 15 MB。');const fd=new FormData();fd.append('file',f);$('status').textContent='正在解析文档内容…';const res=await fetch(reportRoute('/api/parse-file'),{method:'POST',body:fd});const out=await res.json().catch(()=>({}));if(!res.ok)throw Error(typeof out.detail==='string'?out.detail:'文档解析失败。');$('content').value=out.text||'';const note=out.notes?.length?'（'+out.notes.join('；')+'）':'';$('status').textContent=`已解析《${f.name}》（${(out.char_count||0).toLocaleString()} 字）${note}`;}count();if(jsonFile||plainFile)$('status').textContent='已导入材料。';}catch(err){$('status').textContent=err.message;}finally{e.target.value='';}};
$('mobile').onclick=()=>{$('preview').classList.add('mobile');$('mobile').classList.add('selected');$('desktop').classList.remove('selected');};$('desktop').onclick=()=>{$('preview').classList.remove('mobile');$('desktop').classList.add('selected');$('mobile').classList.remove('selected');};
$('download').onclick=()=>{if(current)save(new Blob([html],{type:'text/html'}),'交互报告.html');};
if($('download-pptx'))$('download-pptx').onclick=async()=>{if(!current)return;const btn=$('download-pptx');btn.disabled=true;$('status').textContent='正在生成同源 16:9 咨询 PPTX…';try{const tpl=$('brand')?.value||current.brand_id||'';const compact=Boolean($('pptx-compact')?.checked);const qs=new URLSearchParams();if(tpl)qs.set('template_id',tpl);if(compact)qs.set('compact','true');const q=qs.toString();const blob=await api('/api/export-pptx'+(q?'?'+q:''),current);const base=(current.report?.title||'同源报告').replace(/[\\/:*?"<>|]/g,'-').slice(0,48);save(blob,base+(compact?'-compact':'')+'.pptx');$('status').textContent='已导出同源 PPTX 演示稿。';}catch(err){$('status').textContent=err.message;}finally{btn.disabled=false;}};
$('json').onclick=()=>{if(current)save(new Blob([JSON.stringify(current,null,2)],{type:'application/json'}),'报告内容.json');};$('full').onclick=()=>{if(current)window.open(previewUrl,'_blank','noopener');};
async function loadBrands(){const sel=$('brand');if(!sel)return;try{const data=await api('/api/brands');sel.replaceChildren();for(const b of (data.brands||[])){const opt=document.createElement('option');opt.value=b.id;opt.textContent=b.badge?`${b.name} (${b.badge})`:b.name;sel.append(opt);}}catch{}}
async function refreshShares(){const list=$('share-list');if(!list||!currentJobId)return;list.replaceChildren();try{const res=await api('/api/jobs/'+currentJobId+'/shares');const items=res.items||[];if(!items.length){const empty=document.createElement('p');empty.className='field-note';empty.textContent='当前报告暂未生成短链，点击上方按钮可一键生成。';list.append(empty);return;}for(const item of items){const row=document.createElement('div');row.className='share-item'+(item.active?'':' is-inactive');const top=document.createElement('div');top.className='share-item-top';const badge=document.createElement('strong');badge.textContent=(item.active?'有效':'已失效')+(item.has_passcode?' · 口令保护':' · 免口令');const meta=document.createElement('span');meta.textContent=`浏览 ${item.views||0} 次`+(item.expires_at?' · 限时':' · 长期');top.append(badge,meta);const urlBox=document.createElement('div');urlBox.className='share-url';const absUrl=location.origin+item.share_url;urlBox.textContent=absUrl;const acts=document.createElement('div');acts.className='share-actions';const copyBtn=document.createElement('button');copyBtn.type='button';copyBtn.textContent='复制链接';copyBtn.onclick=async()=>{try{await navigator.clipboard?.writeText(absUrl);$('share-status').textContent='已复制分享短链：'+absUrl;}catch{$('share-status').textContent='请手动复制：'+absUrl;}};const openA=document.createElement('a');openA.href=item.share_url;openA.target='_blank';openA.rel='noopener';openA.textContent='新窗打开 ↗';acts.append(copyBtn,openA);if(item.active){const revBtn=document.createElement('button');revBtn.type='button';revBtn.className='danger';revBtn.textContent='撤回失效';revBtn.onclick=async()=>{try{await api('/api/shares/'+item.token,null,'DELETE');$('share-status').textContent='已撤回短链。';await refreshShares();}catch(e){$('share-status').textContent=e.message;}};acts.append(revBtn);}row.append(top,urlBox,acts);list.append(row);}}catch(e){$('share-status').textContent=e.message;}}
if($('share-report'))$('share-report').onclick=()=>{$('share-status').textContent='';$('share-dialog')?.showModal();refreshShares();};
if($('share-close'))$('share-close').onclick=()=>$('share-dialog')?.close();
if($('share-form'))$('share-form').onsubmit=async e=>{e.preventDefault();if(!currentJobId)return;const btn=$('share-create');btn.disabled=true;try{const ttl=$('share-ttl').value;const created=await api('/api/jobs/'+currentJobId+'/share',{ttl_hours:ttl==='0'?null:Number(ttl),passcode:$('share-passcode').value.trim()});$('share-passcode').value='';const absUrl=location.origin+created.share_url;try{await navigator.clipboard?.writeText(absUrl);}catch{}$('share-status').textContent='短链已生成：'+absUrl;await refreshShares();}catch(err){$('share-status').textContent=err.message;}finally{btn.disabled=false;}};
(async()=>{try{await loadBrands();let initial=null;if(reportConfig.platform){const history=await api('/api/jobs'),last=history.items.find(item=>item.state==='completed');if(last){initial=await api('/api/jobs/'+last.id+'/result');initial.mode='import';$('content').value=initial.content;$('title').value=initial.report.title;count();}}await show(initial||await api('/api/sample'));const health=await api('/api/health');const aiReady=Boolean(health.ai_ready??health.codex_installed);if(!aiReady){$('mode').value='local';$('mode').onchange();$('status').textContent='未检测到可用订阅 CLI，可使用本地排版或导入结构化报告。';}else if(!health.codex_installed&&health.provider){$('status').textContent='当前已连接订阅通道 '+health.provider+'，可直接生成报告。';}}catch(err){$('status').textContent=err.message;}})();

$('overview-generate').onclick=async()=>{if(!current)return;const snapshot=current;const b=$('overview-generate');b.disabled=true;try{await ReportOverviewGenerate.run(snapshot,{key:'overview-studio-job',status:t=>{$('status').textContent=t;},complete:async job=>{const result=await api('/api/overview/'+job.id+'/result');if(current!==snapshot){$('status').textContent='全景图已完成，当前材料已改变，请从任务结果查看。';const a=document.createElement('a');a.href=job.preview_url;a.target='_blank';a.textContent='查看完成的全景图报告';$('status').append(a);return;}await show(result);$('status').textContent=job.message;}});}catch(e){$('status').textContent=e.message+'；原报告保留。';}finally{b.disabled=false;}};

$('resume-report').onclick=async()=>{
  if(!current)return;const snapshot=current,b=$('resume-report');b.disabled=true;$('generate').disabled=true;
  $('status').textContent='正在从已保存报告继续复审与读图编排；不会重新生成初稿…';
  try{
    const result=await api('/api/continue',snapshot);
    if(current!==snapshot){const preview=await api('/api/preview',result),a=document.createElement('a');a.href=preview.url;a.target='_blank';a.textContent='查看完成的报告';$('status').textContent='复审已完成，当前材料已改变。';$('status').append(a);return;}
    await show(result);$('status').textContent='报告已继续完成；可以核阅或生成全景图。';
  }catch(e){$('status').textContent=e.message+'；导入的报告保留。';}
  finally{b.disabled=false;$('generate').disabled=false;}
};

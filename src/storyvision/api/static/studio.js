"use strict";
const $ = id => document.getElementById(id);
const el = (tag, str) => Object.assign(document.createElement(tag), str === undefined ? {} : {textContent:str});
const delay = ms => new Promise(r => setTimeout(r,ms));
let task, references = [], refBusy = false, editBusy = false, mode = "novel";
let inferenceReady = false, stageBusy = false;
let historyCache = [], segBinId = "", segFilesKey = "", segItems = [];
const editMode = location.pathname === "/materials";
const q = new URLSearchParams(location.search);
$("edit").hidden = !editMode;
$("sample").hidden = editMode;
$("novel").hidden = editMode;
$(editMode ? "edit-nav" : "novel-nav").setAttribute("aria-current","page");
$("heading").textContent = editMode ? "把素材剪成故事" : "先看分镜，再拍短剧";
$("subhead").textContent = editMode ? "用自己的素材或在线可用素材，自动编排、配声和导出。" :
  "先生成并修改真正送给模型的提示词，确认关键帧之后再让 Tela + pi‑H3 拍摄。";
const status = (id, text, error=false) => {$(id).textContent=text; $(id).classList.toggle("error",error);};
async function api(url, {method="GET",data,blob}={}) {
  const options={method};
  if(blob) Object.assign(options,{body:blob,headers:{"Content-Type":"application/octet-stream"}});
  if(data !== undefined) Object.assign(options,{body:JSON.stringify(data),headers:{"Content-Type":"application/json"}});
  const resp=await fetch(url,options);
  const result=await resp.json();
  if(!resp.ok) throw Error(typeof result.detail==="string" ? result.detail : JSON.stringify(result.detail || result.error));
  return result;
}
function figure(url, caption, video=false) {
  const fig=el("figure"), media=el(video ? "video" : "img");
  media.src=url;
  if(video){media.controls=true;media.playsInline=true;media.preload="metadata";}
  else {media.alt=caption;media.loading="lazy";}
  fig.append(media,el("figcaption",caption));return fig;
}
function link(text,url){const a=el("a",text);a.href=url;return a;}
function details(title, rows) {
  const d=el("details"), list=el("dl"); d.append(el("summary",title),list);
  Object.entries(rows).forEach(([name,val])=>{if(val)list.append(el("dt",name),el("dd",val));});
  return d;
}
function action(text,fn){const b=el("button",text); b.className="secondary"; b.addEventListener("click",fn);return b;}
const ROUTES={auto:"由导演自由设计",drama:"写实短剧",noir:"悬疑电影",animation:"二维动画",stylized3d:"风格化三维",documentary:"自然纪实",collage:"拼贴片头"};
for(const id of ["route","edit-route"]){for(const [key,name] of Object.entries(ROUTES)){const o=el("option",name);o.value=key;$(id).append(o);}}
function setMode(next){
  mode=next;
  $("mode-novel").classList.toggle("active",next==="novel");
  $("mode-prompt").classList.toggle("active",next==="prompt");
  $("novel-fields").hidden=next!=="novel";
  $("prompt-fields").hidden=next!=="prompt";
  $("plan").firstChild.textContent=next==="novel"?"创建分镜与提示词 ":"直接进入镜头预览 ";
}
$("mode-novel").onclick=()=>setMode("novel");
$("mode-prompt").onclick=()=>setMode("prompt");
function selectedReferences(){
  if(refBusy)throw Error("请等参考片分析完成");
  return references.map(({id,role})=>({id,role}));
}
function saveRefs(){sessionStorage.setItem("storyvision-references",JSON.stringify(references));}
async function loadRef(rid, role="overall"){
  refBusy=true;$("ref-start").disabled=true;
  try {
    while(true){
      const state=await api("/api/references/"+rid);
      if(state.status==="failed")throw Error(state.error);
      if(state.status==="done"){
        const a=state.analysis, box=el("div");box.className="ref-card";
        const usable=!!a.visual;
        const bar=el("header"), badge=el("b",usable ? ("参考 "+(references.length+1)) : "参考（仅预览 · 缺视觉分析）");
        const remove=action("移除",()=>{references=references.filter(x=>x.id!==rid);saveRefs();box.remove();});
        bar.append(badge,remove);
        const clips=el("div");clips.className="thumbs";
        for(const f of a.frames)clips.append(figure(`/api/references/${rid}/frames/${f.file}`,f.seconds+"s"));
        const sel=el("select");
        for(const [key,label] of Object.entries({overall:"整体画风",character:"人物造型",lighting:"光影",camera:"运镜节奏",grade:"调色质感"})){
          const o=el("option",label);o.value=key;sel.append(o);
        }
        sel.value=role;sel.disabled=!usable;
        sel.onchange=()=>{const row=references.find(x=>x.id===rid);if(row){row.role=sel.value;saveRefs();}};
        const extras=details("查看提取的细节",{"色盘":Object.values(a.palette).join(" / "),
          "估计切点":a.estimated_cuts, "典型镜长":a.median_shot_seconds||"—",...a.visual});
        box.append(bar,clips,sel,extras);
        $("ref-result").append(box);
        if(usable){
          if(!references.some(x=>x.id===rid))references.push({id:rid,role});
          saveRefs();
        }
        status("ref-status",usable ? references.length+" 段参考已分析，可用于制作" :
          (a.vision_warning||"缺少视觉分析")+"（仅作预览，不会阻塞后续创作）",!usable);
        break;
      }
      status("ref-status","正在分析参考片 "+rid+"…");await delay(1000);
    }
  } finally {refBusy=false;$("ref-start").disabled=false;}
}
$("ref-start").onclick=async()=>{
  const files=[...$("ref-file").files];
  if(!files.length)return status("ref-status","先选 1–4 段参考视频",true);
  if(files.length+references.length>4)return status("ref-status","一次最多四段参考片",true);
  refBusy=true;$("ref-start").disabled=true;
  try{
    for(const [i,file] of files.entries()){
      status("ref-status",`正在上传参考 ${i+1}/${files.length}…`);
      const r=await api("/api/references?vision="+$("vision").checked,{method:"POST",blob:file});
      await loadRef(r.reference_id);
    }
  }catch(err){status("ref-status",err.message,true);}
  finally{refBusy=false;$("ref-start").disabled=false;}
};
$("sample").onclick=()=>{
  $("title").value="灯塔来信";
  $("story").value="海雾吞没了最后一盏岸灯。守塔女孩把一只白纸船放在窗沿，压住船尾的铜钮扣。港外传来两短一长的汽笛，她凝视纸船，指尖发颤。她握住开关，把灯塔点亮。光束扫过漫雾海面，一艘正失去方向的船缓慢转回航道。";
  $("brief").value="悬疑竖屏短剧。首镜从黑暗中只有汽笛的处境切入，白纸船和铜钮扣始终是同一件道具。用动作和表情而不是旁白推进，亮灯才释放紧张感。";
};
if($("new-project")) $("new-project").onclick=()=>{
  if(editMode){location.href="/";return;}
  task=undefined;
  history.replaceState(null,"","/");
  for(const id of ["title","story","brief","prompt","notes"]) if($(id)) $(id).value="";
  $("director").replaceChildren(); $("delivery").replaceChildren();
  $("frames").hidden=$("clips").hidden=$("export").hidden=true;
  [...$("steps").children].forEach((n,i)=>n.classList.toggle("active",i===0));
  status("novel-status","已新建空白项目，输入小说或提示词即可开始。",false);
  renderHistory();
};
function taskFile(tid,path,version=""){return "/api/tasks/"+tid+"/file/"+path.split("/").map(encodeURIComponent).join("/")+(version?"?v="+encodeURIComponent(version):"");}
function renderHistory(){
  const kw=($("history-filter")?.value || "").trim().toLowerCase();
  const rows=kw ? historyCache.filter(r=>(r.title+" "+r.task_id+" "+(ZH[r.status]||r.status)).toLowerCase().includes(kw)) : historyCache;
  $("history").replaceChildren(...rows.map(r=>{
    const a=link(r.title+" · "+(ZH[r.status] || r.status),"/?task="+r.task_id);
    if(r.task_id===task) a.className="active";
    return a;
  }));
}
if($("history-filter")) $("history-filter").addEventListener("input", renderHistory);
async function refreshHistory(){
  try {
    historyCache=await api("/api/studio");
    renderHistory();
  } catch (_) {}
}
for(const id of ["story","prompt"]){
  if($(id)) $(id).addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key==="Enter"&&!$("plan").disabled)$("plan").click();});
}
const ZH={planning:"生成分镜与提示词",prompts:"等待确认提示词",running:"正在处理",draft_failed:"分镜失败",frames:"等待审看关键帧",clips:"等待审看逐镜视频",done:"已导出",qc_failed:"技术质检未通过",
  keyframes:"定妆、场景与关键帧",export:"剪辑、字幕、混音与质检"};
const LABELS={subject:"人物／主体",performance:"神态表演",set_design:"场景",light:"光影",optics:"镜头构图",render:"渲染质感",grade:"调色滤镜",continuity:"连续性",review:"复核意见"};
function fmtTakeTime(ts){
  if(!ts) return "";
  try{return new Date(ts*1000).toLocaleTimeString("zh-CN",{hour12:false});}catch(_){return "";}
}
async function restoreTake(kind, target, takeId){
  stageBusy=true; syncGpuButtons();
  status("novel-status",`正在零 GPU 恢复 ${target} 的历史版本…`,false);
  try{
    await api(`/api/studio/${task}/takes/restore`,{method:"POST",data:{kind,target,take_id:takeId}});
    await watch(task);
  }catch(err){status("novel-status",err.message,true);}
  finally{stageBusy=false; syncGpuButtons();}
}
async function redoAsset(kind, item){
  const label=kind==="character" ? "角色外观/服装补充描述（留空则仅换随机种子重绘）" : "场景空间/光影补充描述（留空则仅换随机种子重绘）";
  const edit=prompt(label, item.summary || "");
  if(edit===null) return;
  const seed=crypto.getRandomValues(new Uint32Array(1))[0] & 2147483647;
  const payload={seed, cascade:false};
  if(edit.trim()){
    if(kind==="character") payload.appearance=edit.trim();
    else payload.description=edit.trim();
  }
  await runStage(`/assets/${kind}/${encodeURIComponent(item.id)}/redo`, payload, false);
}
function buildTakesDrawer(r, kind, target, currentImg, currentVid){
  const list=(r.takes && r.takes[`${kind}-${target}`]) || [];
  if(!list.length) return null;
  const box=el("details"); box.className="takes-box";
  box.append(el("summary",`候选版本对照（已归档 ${list.length} 版 · 支持零 GPU 恢复）`));
  const grid=el("div"); grid.className="takes-grid";
  const cur=el("div"); cur.className="take-card current";
  cur.append(el("b","当前已确认版"));
  if(currentImg) cur.append(figure(taskFile(task,currentImg,r.updated),"当前画面"));
  if(currentVid) cur.append(figure(taskFile(task,currentVid,r.updated),"当前视频",true));
  grid.append(cur);
  for(const t of list){
    const card=el("div"); card.className="take-card";
    card.append(el("b",`${t.reason || "历史版本"} · ${fmtTakeTime(t.created)}`));
    if(t.urls?.keyframe) card.append(figure(taskFile(task,t.urls.keyframe,t.take_id),"历史首帧"));
    if(t.urls?.image) card.append(figure(taskFile(task,t.urls.image,t.take_id),"历史定妆/场景"));
    if(t.urls?.clip) card.append(figure(taskFile(task,t.urls.clip,t.take_id),"历史视频",true));
    if(["frames","clips","done","qc_failed"].includes(r.status)){
      const btn=action("恢复此版（零 GPU）",()=>restoreTake(kind, target, t.take_id));
      btn.type="button";
      card.append(btn);
    }
    grid.append(card);
  }
  box.append(grid);
  return box;
}
function paint(r){
  const phase=r.phase && (ZH[r.phase] || r.phase);
  let liveCount="";
  if(r.status==="running" && r.plan?.bible?.shots?.length){
    const total=r.plan.bible.shots.length;
    if(r.phase==="keyframes"){
      const kfDone=(r.assets?.keyframes || []).length;
      const chDone=(r.assets?.characters || []).length;
      liveCount=`（关键帧 ${kfDone}/${total}`+(chDone?`，定妆 ${chDone}`:"")+"）";
    }else if(r.phase==="clips"){
      liveCount=`（逐镜视频 ${(r.assets?.clips || []).length}/${total}）`;
    }
  }
  status("novel-status",(ZH[r.status] || r.status)+(phase?" · "+phase:"")+liveCount+(r.error?" · "+r.error:""),!!r.error);
  const progress={planning:1,prompts:1,frames:2,clips:3,done:4,qc_failed:4,running:{keyframes:2,clips:3,export:4}[r.phase]}[r.status] || 0;
  [...$("steps").children].forEach((node,i)=>node.classList.toggle("active",i===progress));
  $("frames").hidden = r.status!=="prompts";
  $("clips").hidden = r.status!=="frames";
  $("export").hidden = !["clips","qc_failed"].includes(r.status);
  renderHistory();
  syncGpuButtons();
  if(!r.plan) return;
  const {bible, design, requested_model, usage, warnings}=r.plan;
  const impact=r.impact || {characters:[],scenes:[],shots:{},stale_shots:[]};
  const actual=[...new Set(usage.map(x=>x.model).filter(Boolean))].join(" / ");
  const tokens=usage.reduce((n,x)=>n+(x.total_tokens || 0),0);
  const children=[el("h2",bible.title),el("p",bible.logline),
    el("p",`导演模型：${requested_model}${actual ? " · 接口实际返回："+actual:""} · 已回报 Token：${tokens}`)];
  for(const error of [...warnings,...(r.warnings || [])])children.push(el("p",error));
  const jumpToShot=sid=>{
    const idx=bible.shots.findIndex(x=>x.shot_id===sid);
    const target=[...$("director").querySelectorAll(".shot")][idx];
    if(target){target.open=true;target.scrollIntoView({block:"center"});}
  };
  if(impact.stale_shots?.length && ["frames","clips","done","qc_failed"].includes(r.status)){
    const banner=el("div"); banner.className="impact-banner";
    banner.append(el("span",`资产更新影响提醒：以下镜头的关键帧仍使用旧版定妆/场景图 → ${impact.stale_shots.join("、")}`));
    const btn=action(`仅重绘受影响 ${impact.stale_shots.length} 镜（其余复用缓存）`,
      ()=>runStage("/impact/rerender",{shot_ids:impact.stale_shots},false));
    btn.type="button"; btn.dataset.gpuAction="1";
    banner.append(btn);
    children.push(banner);
  }
  const board=el("div");board.className="storyboard";
  for(const [index,shot] of bible.shots.entries()){
    const sImp=impact.shots?.[shot.shot_id];
    const card=el("button");card.type="button";card.className="board-card"+(sImp?.stale?" stale":"");
    const still="keyframes/"+shot.shot_id+".png";
    if(r.assets.keyframes.includes(still)){
      const picture=el("img");picture.src=taskFile(task,still,r.updated);picture.alt=shot.visual;card.append(picture);
    } else {card.append(el("div",String(index+1).padStart(2,"0")));}
    card.append(el("b",shot.shot_id+(sImp?.stale?" · 需重绘":"")),el("span",shot.visual));
    card.onclick=()=>jumpToShot(shot.shot_id);
    board.append(card);
  }
  children.push(el("h3","分镜画布"),board);
  const allAssets=[...(impact.characters||[]),...(impact.scenes||[])];
  if(allAssets.length){
    children.push(el("h3","角色与场景资产 · 引用影响图"));
    const agrid=el("div"); agrid.className="asset-grid";
    for(const item of allAssets){
      const card=el("div"); card.className="asset-card"+(item.stale_shots?.length?" has-stale":"");
      const hd=el("header");
      hd.append(el("b",`${item.kind==="character"?"角色":"场景"} · ${item.name} (${item.id})`));
      if(["frames","clips","done","qc_failed"].includes(r.status)){
        const rbtn=action("重绘此资产",()=>redoAsset(item.kind, item));
        rbtn.type="button"; rbtn.dataset.gpuAction="1";
        hd.append(rbtn);
      }
      card.append(hd);
      if(item.image){
        const img=el("img"); img.src=taskFile(task,item.image,r.updated); img.alt=item.name; img.loading="lazy";
        card.append(img);
      }
      if(item.summary) card.append(Object.assign(el("p",item.summary),{className:"asset-summary"}));
      const chips=el("div"); chips.className="chip-row";
      chips.append(Object.assign(el("span",`影响 ${item.shots.length} 镜：`),{className:"chip static"}));
      for(const sid of item.shots){
        const isStale=(item.stale_shots||[]).includes(sid);
        const ch=el("button",sid+(isStale?" ⚠":"")); ch.type="button";
        ch.className="chip"+(isStale?" stale":"");
        ch.title=isStale?"该镜头关键帧基于旧版资产，点击跳转":"点击跳转到该镜头";
        ch.onclick=()=>jumpToShot(sid);
        chips.append(ch);
      }
      card.append(chips);
      const drawer=buildTakesDrawer(r, item.kind, item.id, item.image, null);
      if(drawer) card.append(drawer);
      agrid.append(card);
    }
    children.push(agrid);
  }
  children.push(details("全片风格",bible.look || {"美术":bible.style}));
  if(bible.shots.length>1){
    const bar=el("div"); bar.className="toolbar-row";
    bar.append(el("h3",`逐镜提示词与产物（共 ${bible.shots.length} 镜）`));
    const toggleBtn=action("展开全部镜头",()=>{
      const nodes=[...$("director").querySelectorAll(".shot")];
      const shouldOpen=nodes.some(n=>!n.open);
      nodes.forEach(n=>n.open=shouldOpen);
      toggleBtn.textContent=shouldOpen?"收起全部镜头":"展开全部镜头";
    });
    toggleBtn.type="button";
    bar.append(toggleBtn);
    children.push(bar);
  }
  for(const [i,s] of bible.shots.entries()){
    const sImp=impact.shots?.[s.shot_id];
    const d=el("details");d.className="shot"; d.open=i===0 || !!sImp?.stale;
    d.append(el("summary",`${s.shot_id} · ${s.shot_size} · ${s.duration}s · ${s.visual}`+(sImp?.stale?" · ⚠ 依赖资产已更新":"")),el("blockquote",s.source_text));
    if(sImp && (sImp.characters.length || sImp.scene_id || sImp.stale)){
      const refRow=el("div"); refRow.className="chip-row";
      for(const cid of sImp.characters) refRow.append(Object.assign(el("span","角色 "+cid),{className:"chip static"}));
      if(sImp.scene_id) refRow.append(Object.assign(el("span","场景 "+sImp.scene_id),{className:"chip static"}));
      if(sImp.stale) refRow.append(Object.assign(el("span","⚠ 引用的定妆/场景图已更新，建议重做关键帧"),{className:"chip stale static"}));
      d.append(refRow);
    }
    const art=design[s.shot_id] || {};
    d.append(details("导演细节与连续性复核",Object.fromEntries(Object.entries(art).map(([k,v])=>[LABELS[k]||k,v]))));
    const card=el("div");card.dataset.shot=s.shot_id;
    for(const [type,text] of [["image_prompt","图片提示词 · 首帧与美术"],["video_prompt","视频提示词 · 动作与运镜"]]){
      const label=el("label",text), field=el("textarea");field.rows=type==="image_prompt"?7:5;
      field.maxLength=18000;field.name=type; field.value=s[type]; field.dataset.original=s[type];
      field.readOnly=!["prompts","frames","clips","done","qc_failed"].includes(r.status);
      label.append(field);card.append(label);
    }
    d.append(card);
    const wrap=el("div");wrap.className="assets";
    const still="keyframes/"+s.shot_id+".png", clip="generated_clips/"+s.shot_id+".mp4";
    const hasStill=r.assets.keyframes.includes(still), hasClip=r.assets.clips.includes(clip);
    if(hasStill)wrap.append(figure(taskFile(task,still,r.updated),"关键帧"));
    if(hasClip)wrap.append(figure(taskFile(task,clip,r.updated),r.clips[s.shot_id]?.mode || "视频",true));
    d.append(wrap);
    if(["frames","clips","done","qc_failed"].includes(r.status)){
      const redo=kind=>async()=>runStage("/shots/"+s.shot_id+"/redo",
        {...getCard(card),kind,seed:crypto.getRandomValues(new Uint32Array(1))[0] & 2147483647},true);
      const redoKf=action("重做这张关键帧",redo("keyframe"));
      redoKf.dataset.gpuAction="1";
      d.append(redoKf);
      if(["clips","done","qc_failed"].includes(r.status)){
        const redoClip=action("重做这段视频",redo("clip"));
        redoClip.dataset.gpuAction="1";
        d.append(" ",redoClip);
      }
    }
    const shotTakes=buildTakesDrawer(r, "shot", s.shot_id, hasStill?still:null, hasClip?clip:null);
    if(shotTakes) d.append(shotTakes);
    children.push(d);
  }
  if(r.stages.length)children.push(details("查看各环节实际状态",Object.fromEntries(r.stages.map(s=>
    [s.stage+" "+s.shot,`${s.status} · ${s.elapsed}s${s.error ? " · "+s.error:""}`]))));
  $("director").replaceChildren(...children);
  const final=r.report.final;
  $("delivery").replaceChildren();
  if(final && ["done","qc_failed"].includes(r.status)){
    const path="final/"+final.split("/").pop(), url=taskFile(task,path,r.updated);
    const res=r.report.resolution;
    const resText=res ? ` · ${res.gen} → ${res.out}（${res.is_native ? "原生" : "放大"}）` : "";
    const gpuText=r.report.gpu_seconds ? ` · GPU ${r.report.gpu_seconds}s` : "";
    const a=link("下载 MP4",url);a.download="";a.className="dl-btn primary-dl";
    const links=el("div");links.className="dl-row";
    links.append(a);
    if(r.report.edit_bundle){
      const edit=link("下载剪辑工程包 (OTIO)", "/api/studio/"+task+"/edit-handoff");
      edit.download="";edit.className="dl-btn";
      links.append(edit);
    }
    for(const sub of (r.assets?.subtitles || [])){
      const ext=sub.split(".").pop().toUpperCase();
      const sa=link("下载字幕 "+ext, taskFile(task, sub, r.updated)); sa.download=""; sa.className="dl-btn";
      links.append(sa);
    }
    const backBtn=action("↑ 回到分镜与资产影响",()=>$("director").scrollIntoView({block:"start",behavior:"smooth"}));
    backBtn.type="button"; backBtn.className="dl-btn";
    links.append(backBtn);
    $("delivery").append(el("h2","成片"),figure(url,`技术 QC：${r.report.qc}${resText}${gpuText} · 内容待审`,true),links);
  }
}
async function watch(tid){
  task=tid;
  let lastPhase;
  while(task===tid){
    const r=await api("/api/studio/"+tid);
    if(task!==tid)return;
    paint(r);
    if(r.plan && r.status!==lastPhase && ["prompts","frames","clips","done","qc_failed"].includes(r.status)) {
      $(["done","qc_failed"].includes(r.status) ? "delivery" : "novel-status").scrollIntoView({block:"start"});
    }
    lastPhase=r.status;
    if(!["planning","running"].includes(r.status)){refreshHistory();return;}
    await delay(1500);
  }
}
const getCard=card=>Object.fromEntries([...card.querySelectorAll("textarea")].map(field=>[field.name,field.value]));
async function runStage(suffix,body,discard=false){
  const buttons=[...$("novel").querySelectorAll("button")];
  const cards=[...$("director").querySelectorAll("[data-shot]")];
  if(discard && cards.some(c=>c.dataset.shot!==suffix.split("/")[2] &&
      [...c.querySelectorAll("textarea")].some(t=>t.value!==t.dataset.original))){
    if(!confirm("其他镜头的编辑还没提交。这次只重做当前镜头，继续会放弃其他未提交的修改。"))return;
  }
  stageBusy = true;
  buttons.forEach(b=>b.disabled=true);
  status("novel-status","正在提交请求…",false);
  try {
    if(suffix==="/stage" && window.StoryCrawler) Object.assign(body, window.StoryCrawler.novelAudio());
    await api("/api/studio/"+task+suffix,{method:"POST",data:body});await watch(task);
  }
  catch(err){status("novel-status",err.message,true);}
  finally{stageBusy = false; syncGpuButtons();}
}
for(const [id,stage] of [["frames","keyframes"],["clips","clips"],["export","export"]]){
  $(id).onclick=()=>runStage("/stage",{stage,prompts:stage==="export"?{}:Object.fromEntries(
    [...$("director").querySelectorAll("[data-shot]")].map(c=>[c.dataset.shot,getCard(c)]))});
}
$("plan").onclick=async()=>{
  $("plan").disabled=true;
  try{
    const data={...Object.fromEntries(["title","story","brief","prompt","quality","profile","notes"].map(k=>[k,$(k).value])),
      mode,style_route:$("route").value,references:selectedReferences(),
      ...(window.StoryCrawler ? window.StoryCrawler.novelAudio() : {})};
    status("novel-status","正在提交导演分析…");
    const out=await api("/api/studio",{method:"POST",data});history.replaceState(null,"","/?task="+out.task_id);
    await watch(out.task_id);
  }catch(err){status("novel-status",err.message,true);}
  finally{$("plan").disabled=false;}
};
if(!editMode && q.get("task")){
  (async()=>{
    const r=await api("/api/studio/"+q.get("task"));
    for (const k of ["story","prompt","title","brief","notes","quality","profile"]) if (r[k]) $(k).value=r[k];
    if(r.style_route) $("route").value=r.style_route;
    if(window.StoryCrawler && r.audio) window.StoryCrawler.applyNovelAudio(r.audio);
    setMode(r.mode||"novel");
    for(const ref of (r.references?.length?r.references:(r.reference_id?[{id:r.reference_id,role:"overall"}]:[])))
      if(!references.some(x=>x.id===ref.id))await loadRef(ref.id,ref.role).catch(e=>status("ref-status",e.message,true));
    await watch(q.get("task"));
  })().catch(err=>status("novel-status",err.message,true));
}
async function watchEdit(id){
  while(true){
    const r=await api("/api/materials/"+id);
    status("edit-status",r.error || (ZH[r.status] || r.status),!!r.error);
    if(r.report){
      const url=taskFile(id,"material-edit.mp4"), a=link("下载 MP4",url);a.download="";a.className="dl-btn primary-dl";
      const sub=el("div");sub.className="dl-row";
      sub.append(a);
      for(const [text,p] of [["片段来源与时间线 (EDL)","edl.json"],["素材署名","credits.txt"],["下载字幕 SRT","subtitle.srt"]]){
        const l=link(text,taskFile(id,p)); l.className="dl-btn";
        if(p.endsWith(".srt")) l.download="";
        sub.append(l);
      }
      const durText=r.report.duration_s ? ` · ${Number(r.report.duration_s).toFixed(2)}s` : "";
      const shotsText=r.report.shots ? ` · ${r.report.shots} 段` : "";
      $("edit-output").replaceChildren(figure(url,`技术 QC：${r.report.qc}${shotsText}${durText} · 内容待审`,true),sub);
      return;
    }
    if(!["queued","running"].includes(r.status))return;
    await delay(1500);
  }
}
const SEG_SRC={srt:"字幕",embedded:"内嵌字幕",silence:"语音停顿",window:"时间窗"};
function filesFingerprint(files){return files.map(f=>`${f.name}:${f.size}:${f.lastModified}`).join("|");}
async function ensureMediaBin(files, statusId){
  const fp=filesFingerprint(files);
  if(segBinId && segFilesKey===fp) return segBinId;
  if(files.length>24 || files.some(f=>f.size>100*1024*1024)) throw Error("最多 24 个文件，单个最大 100 MiB");
  const bid=(await api("/api/media-bins",{method:"POST"})).bin_id;
  for(const [i,file] of files.entries()){
    status(statusId,`上传素材 ${i+1}/${files.length}…`,false);
    await api("/api/media-bins/"+bid+"?name="+encodeURIComponent(file.name),{method:"POST",blob:file});
  }
  segBinId=bid; segFilesKey=fp;
  return bid;
}
function renderSegments(){
  const box=$("edit-segments"); if(!box) return;
  box.replaceChildren();
  const clearBtn=$("edit-clear-segs");
  if(clearBtn) clearBtn.hidden=!segItems.length;
  for(const item of segItems){
    const head=el("p",`${item.title}（${item.duration}s · 来源：${SEG_SRC[item.source]||item.source}）`);
    head.style.cssText="margin:10px 0 4px;font-size:12px;font-weight:700;color:#e4dcff";
    box.append(head);
    for(const seg of item.segments){
      const row=el("div"); row.className="seg-item"; row.dataset.file=seg.file;
      const chk=el("input"); chk.type="checkbox"; chk.checked=true; chk.className="seg-check"; chk.setAttribute("aria-label","选用此片段");
      const inpS=el("input"); inpS.type="number"; inpS.step="0.1"; inpS.min="0"; inpS.max=String(item.duration); inpS.value=String(seg.start); inpS.className="seg-start"; inpS.title="入点（秒）";
      const inpE=el("input"); inpE.type="number"; inpE.step="0.1"; inpE.min="0.5"; inpE.max=String(item.duration); inpE.value=String(seg.end); inpE.className="seg-end"; inpE.title="出点（秒）";
      const inpT=el("input"); inpT.type="text"; inpT.maxLength=120; inpT.value=seg.text || ""; inpT.placeholder="本段字幕文案（可选）"; inpT.className="seg-text";
      const meta=el("div"); meta.className="seg-meta";
      meta.append(el("span",`入点(s) / 出点(s)`), el("span",seg.speaker ? `说话人：${seg.speaker}` : `来源：${SEG_SRC[item.source]||item.source}`));
      row.append(chk, inpS, inpE, inpT, meta);
      box.append(row);
    }
  }
}
function collectSelectedSegments(){
  const box=$("edit-segments"); if(!box) return [];
  const out=[];
  for(const row of box.querySelectorAll(".seg-item")){
    if(!row.querySelector(".seg-check")?.checked) continue;
    const start=Number(row.querySelector(".seg-start")?.value);
    const end=Number(row.querySelector(".seg-end")?.value);
    const caption=(row.querySelector(".seg-text")?.value || "").trim();
    if(!Number.isFinite(start) || !Number.isFinite(end) || end<=start+0.45){
      throw Error(`片段 ${row.dataset.file} 的出点必须大于入点至少 0.5 秒`);
    }
    out.push({file:row.dataset.file, start, end, caption});
  }
  return out;
}
if($("library")) $("library").addEventListener("change",()=>{
  segBinId=""; segFilesKey=""; segItems=[]; renderSegments();
  if($("edit-seg-status")) status("edit-seg-status","",false);
});
if($("edit-clear-segs")) $("edit-clear-segs").onclick=()=>{
  segItems=[]; renderSegments();
  status("edit-seg-status","已清空选段，导出时将按自动规划执行",false);
};
if($("edit-analyze-segs")) $("edit-analyze-segs").onclick=async()=>{
  const files=[...($("library")?.files || [])];
  if(!files.length) return status("edit-seg-status","请先选择至少 1 个本地视频文件",true);
  $("edit-analyze-segs").disabled=true;
  try{
    const bid=await ensureMediaBin(files, "edit-seg-status");
    status("edit-seg-status","正在提取字幕与音频停顿切点…",false);
    const res=await api(`/api/media-bins/${bid}/segments`,{
      method:"POST", data:{subtitle_text:$("edit-subtitle-text")?.value || ""}
    });
    segItems=res.items || [];
    renderSegments();
    const total=segItems.reduce((n,it)=>n+it.segments.length,0);
    status("edit-seg-status",total ? `已识别 ${total} 个候选片段，可勾选并微调入出点后导出` : "未识别到可切分视频片段",!total);
  }catch(err){status("edit-seg-status",err.message,true);}
  finally{$("edit-analyze-segs").disabled=false;}
};
$("edit-start").onclick=async()=>{
  if(editBusy)return;
  editBusy=true;$("edit-start").disabled=true;$("edit-output").replaceChildren();
  status("edit-status","正在校验并准备素材…",false);
  try{
    const crawlerPayload=window.StoryCrawler?window.StoryCrawler.editPayload():{audio_mode:"original",music_id:"",media_clip_ids:[]};
    const clipIds=crawlerPayload.media_clip_ids||[];
    const refs=selectedReferences(), files=[...$("library").files], own=$("own").checked, commons=$("commons").checked, topic=$("topic").value.trim();
    const aspect=$("edit-aspect")?.value || "9:16";
    const selected_segments=segItems.length ? collectSelectedSegments() : [];
    if(!topic)throw Error("请输入剪辑主题");
    if(files.length && clipIds.length)throw Error("已选电影片段与上传素材请二选一：请取消上传文件，或清除已选片段");
    if(clipIds.length && clipIds.length<2)throw Error("自动剪辑至少需要选择 2 段电影片段");
    if(!files.length && !clipIds.length && !commons)throw Error("上传素材、选择已下载片段或启用 Wikimedia");
    if(files.length && !own)throw Error("请先确认有权使用上传素材");
    let media_bin="";
    if(files.length){
      media_bin=await ensureMediaBin(files, "edit-status");
    }
    const r=await api("/api/materials",{method:"POST",data:{topic,media_bin,own,commons:(clipIds.length||selected_segments.length)?false:commons,planner:$("planner").value,
      aspect, selected_segments,
      references:refs, style_route:$("edit-route").value, style_notes:$("notes").value,...crawlerPayload}});
    history.replaceState(null,"","/materials?task="+r.task_id);
    await watchEdit(r.task_id);
  }catch(err){status("edit-status",err.message,true);}
  finally{editBusy=false;$("edit-start").disabled=false;}
};
if(editMode && q.get("task"))watchEdit(q.get("task")).catch(err=>status("edit-status",err.message,true));
refreshHistory();

function syncGpuButtons(){
  for(const id of ["frames","clips","export"]){
    const b=$(id); if(b) b.disabled = stageBusy || !inferenceReady;
  }
  for(const b of document.querySelectorAll('[data-gpu-action="1"]')){
    b.disabled = stageBusy || !inferenceReady;
  }
}
function fmtBytes(n){
  if(n===null || n===undefined) return "未知";
  const v=Number(n); if(!Number.isFinite(v)) return "未知";
  if(v>=1024**3) return (v/1024**3).toFixed(2)+" GiB";
  if(v>=1024**2) return (v/1024**2).toFixed(1)+" MiB";
  return v+" B";
}
function jobLine(j){
  if(!j) return "";
  const parts=[j.id, j.status, j.progress!==undefined ? j.progress+"%" : null,
    j.elapsed_s!==undefined && j.elapsed_s!==null ? Number(j.elapsed_s).toFixed(1)+"s" : null];
  if(j.error) parts.push("错误："+j.error);
  return parts.filter(x=>x!==null && x!==undefined && x!=="").join(" · ");
}
async function refreshInference(){
  try{
    const s=await api("/api/inference/status");
    const sv=s.tela_service || {}, cfg=s.config || {};
    inferenceReady=!!sv.ready;
    const badge=$("inf-badge");
    badge.textContent=inferenceReady ? "READY" : (sv.available ? String(sv.status || "加载中").toUpperCase() : "OFFLINE");
    badge.className="inf-badge "+(inferenceReady ? "ok" : "bad");
    $("inf-service").textContent=sv.available
      ? `${sv.status}${sv.version ? " · v"+sv.version : ""} · /readyz ${sv.ready ? "200" : "503"} · ${sv.url || ""}`
      : `不可用：${sv.error || s.error || "无响应"} (${cfg.api_url || ""})`;
    const gpu=(s.gpu && s.gpu.gpus && s.gpu.gpus[0]) || null;
    if(gpu){
      $("inf-gpu").textContent=`${gpu.name} · 利用率 ${gpu.utilization_pct ?? "未知"}% · 显存 ${gpu.memory_used_mb}/${gpu.memory_total_mb} MiB`+
        (sv.vram_free_mb!=null ? ` · Tela 报告空闲 ${sv.vram_free_mb} MiB` : "");
    } else {
      $("inf-gpu").textContent=`${sv.gpu || "GPU 未知"} · 利用率未知（nvidia-smi: ${(s.gpu && s.gpu.error) || "不可用"}）`;
    }
    const ck=s.models && s.models.checkpoint || {};
    $("inf-model").textContent=`${cfg.checkpoint || "未配置"} · ${ck.present ? (ck.complete===true ? "文件完整" : ck.complete===false ? "大小不符" : "文件存在") : "文件缺失"} · 模式 ${cfg.mode || "http"}`;
    const ad=s.models && s.models.dwd_adapter || {}, ph=s.pi_h3_adapter || {};
    const loaded=ph.loaded_in_service===true ? "已加载" : ph.loaded_in_service===false ? "未加载" : "未知";
    $("inf-adapter").textContent=`${cfg.dwd_adapter || "未配置"} · 文件${ad.present ? (ad.complete===false ? "大小不符" : "完整") : "缺失"} · 服务加载：${loaded} · steps=${cfg.steps} sampler=${cfg.sampler} cfg=${cfg.cfg} lora=${cfg.lora}`;
    const r=s.residency;
    $("inf-residency").textContent=r
      ? `aux_tier=${r.aux_tier ?? "未知"} · aux_resident=${r.aux_resident ?? "未知"} · host=${fmtBytes(r.host_resident_bytes)} · spill=${fmtBytes(r.spill_bytes)} · preload_codecs=${sv.preload_codecs ?? "未知"}（Tela /health residency；未报告字段即未知）`
      : "未知（Tela /health 未返回 residency）";
    const active=(s.tasks && s.tasks.active) || [];
    $("inf-task").textContent=active.length ? active.map(jobLine).join(" | ") : (inferenceReady ? "空闲" : "服务未就绪，无法提交推理");
    $("inf-queue").textContent=`等待 ${s.tasks && s.tasks.queued!=null ? s.tasks.queued : "未知"} · 推理中 ${s.tasks && s.tasks.in_progress!=null ? s.tasks.in_progress : "未知"}`;
    const latest=s.tasks && s.tasks.latest;
    $("inf-last").textContent=latest ? jobLine(latest) : "暂无任务记录";
    $("inf-error").textContent=s.error || (latest && latest.error) || "无";
    if($("inf-summary")){
      const vram=gpu ? `显存 ${gpu.memory_used_mb}/${gpu.memory_total_mb} MiB` : (sv.vram_free_mb!=null ? `空闲 ${sv.vram_free_mb} MiB` : "");
      const work=active.length ? `推理中 ${active.length}` : (inferenceReady ? "空闲" : "未就绪");
      $("inf-summary").textContent=[vram, work, `队列 ${s.tasks?.queued ?? 0}`].filter(Boolean).join(" · ");
    }
  }catch(err){
    inferenceReady=false;
    $("inf-badge").textContent="OFFLINE"; $("inf-badge").className="inf-badge bad";
    if($("inf-summary")) $("inf-summary").textContent="推理服务连接失败";
    if($("inf-details")) $("inf-details").open=true;
    $("inf-service").textContent="状态接口失败："+err.message;
    $("inf-error").textContent=err.message;
  }finally{
    syncGpuButtons();
    setTimeout(refreshInference, 4000);
  }
}
refreshInference();

if (!(!editMode && q.get("task"))) {
  let old=[];
  try {old=JSON.parse(sessionStorage.getItem("storyvision-references")||"[]");} catch(_){}
  for(const ref of old.slice(0,4))loadRef(ref.id,ref.role).catch(e=>status("ref-status",e.message,true));
}

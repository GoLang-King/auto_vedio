"use strict";
const $ = id => document.getElementById(id);
const el = (tag, str) => Object.assign(document.createElement(tag), str === undefined ? {} : {textContent:str});
const delay = ms => new Promise(r => setTimeout(r,ms));
let task, matTask, references = [], refBusy = false, editBusy = false, mode = "novel";
let inferenceReady = false, stageBusy = false;
let historyCache = [], segBinId = "", segFilesKey = "", segItems = [], platformShots = [];
let briefUserEdited = false, subtitleUserEdited = false;
let detailUi = { task: "", openShots: {}, allShots: null, subOpen: {}, videos: new Map(), drafts: {}, lastSig: "", lastDeliverySig: "" };
let refSearchResults = [];
const editMode = location.pathname === "/materials";
const WS_NOVEL_KEY = "storyvision.ws.novel.v1";
const WS_MAT_KEY = "storyvision.ws.materials.v1";
// 两模块视觉参考完全独立隔离，互不占用 4 段配额
const REFS_KEY = editMode ? "storyvision.references.materials.v1" : "storyvision.references.novel.v1";
const LEGACY_REFS_KEY = "storyvision.references.v1";
let _saveWsTimer = 0;
let _progressTick = { novel: null, edit: null };
let _progressState = { novel: null, edit: null };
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
function figure(url, caption, video=false, videoKey="", poster="") {
  const fig=el("figure"), media=el(video ? "video" : "img");
  media.src=url;
  if(video){
    fig.className="media-fig";
    media.controls=true;media.playsInline=true;media.preload="metadata";
    media.dataset.videoKey=videoKey||url;
    media.setAttribute("playsinline","");media.setAttribute("webkit-playsinline","");
    if(poster) media.poster=poster;
    const pop=el("button","放大预览"); pop.type="button"; pop.className="video-popout";
    pop.addEventListener("click",event=>{event.preventDefault();event.stopPropagation();openVideoModal(url,caption,media.currentTime||0);});
    const err=el("div"), msg=el("span","视频暂时无法播放，可重试或下载原文件。");
    const retry=el("button","重试"); retry.type="button";
    retry.addEventListener("click",()=>{err.hidden=true;media.src=url;media.load();});
    const dl=el("a","下载视频"); dl.href=url; dl.download=""; dl.target="_blank"; dl.rel="noreferrer";
    err.className="video-error"; err.hidden=true; err.append(msg,retry,dl);
    media.addEventListener("error",()=>{err.hidden=false;});
    media.addEventListener("loadeddata",()=>{err.hidden=true;});
    fig.append(media,pop,err,el("figcaption",caption));
    return fig;
  }
  media.alt=caption;media.loading="lazy";
  fig.append(media,el("figcaption",caption));return fig;
}
function openVideoModal(url, title="视频预览", startAt=0){
  const modal=$("video-modal"), player=$("video-modal-player");
  if(!modal||!player) return;
  $("video-modal-title").textContent=title||"视频预览";
  $("video-modal-download").href=url;
  player.src=url; player.dataset.videoKey="modal:"+url;
  modal.hidden=false;
  const begin=()=>{try{if(startAt>0) player.currentTime=startAt;}catch(_){} const p=player.play();if(p&&p.catch)p.catch(()=>{});};
  if(player.readyState>=1) begin(); else player.addEventListener("loadedmetadata",begin,{once:true});
}
function closeVideoModal(){
  const modal=$("video-modal"), player=$("video-modal-player");
  if(!modal||modal.hidden) return;
  if(player){player.pause();player.removeAttribute("src");player.load();}
  modal.hidden=true;
}
if($("video-modal")){
  $("video-modal-close")?.addEventListener("click",closeVideoModal);
  $("video-modal")?.addEventListener("click",event=>{if(event.target===$("video-modal")) closeVideoModal();});
  document.addEventListener("keydown",event=>{if(event.key==="Escape") closeVideoModal();});
}
function resetDetailUi(tid=""){
  detailUi={task:tid,openShots:{},allShots:null,subOpen:{},videos:new Map(),drafts:{},lastSig:"",lastDeliverySig:""};
}
function captureDetailUi(){
  const root=$("director"); if(!root) return;
  for(const d of root.querySelectorAll("details.shot[data-shot-id]")) detailUi.openShots[d.dataset.shotId]=d.open;
  for(const d of root.querySelectorAll("details[data-ui-key]")) detailUi.subOpen[d.dataset.uiKey]=d.open;
  for(const v of root.querySelectorAll("video[data-video-key]")){
    const key=v.dataset.videoKey; if(!key) continue;
    detailUi.videos.set(key,{time:Number(v.currentTime)||0,paused:v.paused,volume:v.volume,muted:v.muted,rate:v.playbackRate||1});
  }
  for(const card of root.querySelectorAll("[data-shot]")){
    for(const field of card.querySelectorAll("textarea")){
      const key=card.dataset.shot+":"+field.name;
      if(field.value!==field.dataset.original) detailUi.drafts[key]=field.value;
      else delete detailUi.drafts[key];
    }
  }
}
function restoreDetailUi(){
  const root=$("director"); if(!root) return;
  for(const card of root.querySelectorAll("[data-shot]")){
    for(const field of card.querySelectorAll("textarea")){
      const draft=detailUi.drafts[card.dataset.shot+":"+field.name];
      if(draft!==undefined && field.value===field.dataset.original) field.value=draft;
    }
  }
  for(const [key,state] of detailUi.videos){
    const video=[...root.querySelectorAll("video[data-video-key]")].find(node=>node.dataset.videoKey===key);
    if(!video) continue;
    const seek=()=>{try{if(state.time>0) video.currentTime=Math.min(state.time,video.duration||state.time);}catch(_){}};
    if(video.readyState>=1) seek(); else video.addEventListener("loadedmetadata",seek,{once:true});
    if(!state.paused){
      video.volume=state.volume; video.muted=state.muted; video.playbackRate=state.rate;
      const p=video.play(); if(p&&p.catch) p.catch(()=>{});
    }
  }
}
function syncExpandButton(){
  const btn=$("director")?.querySelector("[data-expand-shots]"); if(!btn) return;
  const nodes=[...$("director").querySelectorAll("details.shot")];
  const allOpen=nodes.length>0 && nodes.every(node=>node.open);
  btn.textContent=allOpen?"收起全部镜头":"展开全部镜头";
}
function link(text,url){const a=el("a",text);a.href=url;return a;}
function details(title, rows, uiKey="") {
  const d=el("details"), list=el("dl"); d.append(el("summary",title),list);
  if(uiKey){
    d.dataset.uiKey=uiKey; d.open=!!detailUi.subOpen[uiKey];
    d.addEventListener("toggle",()=>{detailUi.subOpen[uiKey]=d.open;});
  }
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
function selectedVisualPatches(){
  return [...document.querySelectorAll("#visual-patches input:checked")].map(x=>x.value);
}
function applyVisualPatches(list){
  const set=new Set(list||[]);
  for(const inp of document.querySelectorAll("#visual-patches input")) inp.checked=set.has(inp.value);
}
function saveWorkspaceNow(){
  try{
    if(!editMode){
      const data={
        taskId: task || "",
        mode,
        title: $("title")?.value || "",
        story: ($("story")?.value || "").slice(0, 120000),
        brief: $("brief")?.value || "",
        briefUserEdited,
        prompt: $("prompt")?.value || "",
        notes: $("notes")?.value || "",
        route: $("route")?.value || "auto",
        quality: $("quality")?.value || "standard",
        profile: $("profile")?.value || "1080p",
        aspect: $("novel-aspect")?.value || "16:9",
        render_mode: $("render-mode")?.value || "hybrid",
        keyframe_backend: $("keyframe-backend")?.value || "comfyui",
        workflow_preset: $("workflow-preset")?.value || "none",
        visual_patches: selectedVisualPatches(),
        target_duration_s: $("novel-target-dur")?.value || "",
        audio_mode: document.querySelector('input[name="novel-audio-mode"]:checked')?.value || "auto",
        savedAt: Date.now(),
      };
      localStorage.setItem(WS_NOVEL_KEY, JSON.stringify(data));
    }else{
      const segs=segItems.length ? collectSelectedSegmentsSafe() : [];
      const data={
        matTaskId: matTask || "",
        topic: $("topic")?.value || "",
        route: $("edit-route")?.value || "auto",
        planner: $("planner")?.value || "llm",
        aspect: $("edit-aspect")?.value || "9:16",
        target_duration_s: $("edit-target-dur")?.value || "",
        dewatermark: $("edit-dewatermark")?.checked !== false,
        own: !!$("own")?.checked,
        commons: !!$("commons")?.checked,
        notes: $("notes")?.value || "",
        subtitle_text: ($("edit-subtitle-text")?.value || "").slice(0, 60000),
        subtitleUserEdited,
        segBinId,
        segItems,
        selectedSegments: segs,
        platformShots,
        audio_mode: document.querySelector('input[name="edit-audio-mode"]:checked')?.value || "original",
        savedAt: Date.now(),
      };
      localStorage.setItem(WS_MAT_KEY, JSON.stringify(data));
    }
  }catch(_){}
}
function scheduleSaveWorkspace(){
  clearTimeout(_saveWsTimer);
  _saveWsTimer=setTimeout(saveWorkspaceNow, 180);
}
function collectSelectedSegmentsSafe(){
  try{return collectSelectedSegments();}catch(_){return [];}
}
function updateRefQuotaBadge(){
  const node=$("ref-quota-badge"); if(!node) return;
  const label=editMode ? "AI 自动剪辑" : "小说生视频";
  const other=editMode ? "小说生视频" : "AI 自动剪辑";
  node.textContent=`${label} · 已选 ${references.length}/4 段（与${other}独立配额，互不占用）`;
}
function saveRefs(){
  const raw=JSON.stringify(references);
  try{localStorage.setItem(REFS_KEY, raw);}catch(_){}
  updateRefQuotaBadge();
}
function fmtClock(sec){
  sec=Math.max(0, Math.round(Number(sec)||0));
  const m=Math.floor(sec/60), s=sec%60;
  return `${String(m).padStart(2,"0")}:${String(s).padStart(2,"0")}`;
}
function fmtEta(sec){
  const n=Math.round(Number(sec)||0);
  if(n<=0) return "即将完成 · 正在收尾";
  if(n>=60){
    const m=Math.floor(n/60), s=n%60;
    return s ? `预计剩余约 ${m} 分 ${s} 秒` : `预计剩余约 ${m} 分钟`;
  }
  return `预计剩余约 ${n} 秒`;
}
function updateProgressUI(prefix, prog, titleText="后台运行中"){
  const box=$(prefix+"-progress"); if(!box) return;
  if(!prog || !prog.active){
    box.hidden=true;
    _progressState[prefix]=null;
    if(_progressTick[prefix]){clearInterval(_progressTick[prefix]); _progressTick[prefix]=null;}
    return;
  }
  box.hidden=false;
  const pct=Math.max(2, Math.min(99, Math.round(Number(prog.pct)||0)));
  $(prefix+"-progress-title").textContent=titleText;
  $(prefix+"-progress-pct").textContent=pct+"%";
  $(prefix+"-progress-bar").style.width=pct+"%";
  const detailText=prog.detail || "后台正常执行中…";
  $(prefix+"-progress-detail").textContent=detailText;
  const rawEta=Number(prog.eta_s);
  const prev=_progressState[prefix];
  let syncedEta=(Number.isFinite(rawEta) && rawEta>0) ? rawEta : -1;
  // 同一子阶段内防止因 1.5s 轮询抖动导致 ETA 反复 +1s/-1s 弹跳
  if(prev && prev.detail===detailText && prev.baseEta>0 && syncedEta>0){
    const prevNow=Math.max(0, prev.baseEta-(Date.now()-prev.syncedAt)/1000);
    if(Math.abs(syncedEta-prevNow)<=3 && syncedEta>prevNow) syncedEta=prevNow;
  }
  _progressState[prefix]={baseElapsed:Number(prog.elapsed_s)||0, baseEta:syncedEta, syncedAt:Date.now(), detail:detailText};
  const renderClock=()=>{
    const st=_progressState[prefix]; if(!st) return;
    const delta=(Date.now()-st.syncedAt)/1000;
    const curElapsed=st.baseElapsed+delta;
    const etaLabel=st.baseEta>0 ? fmtEta(st.baseEta-delta) : "即将完成 · 正在收尾";
    $(prefix+"-progress-time").textContent=`已耗时 ${fmtClock(curElapsed)} · ${etaLabel} · 后台正常运行`;
  };
  renderClock();
  if(!_progressTick[prefix]) _progressTick[prefix]=setInterval(renderClock, 1000);
}
function buildReferenceTraceCard(trace){
  if(!trace || !trace.active) return null;
  const d=el("details"); d.className="trace-card";
  const count=(trace.references||[]).length;
  d.append(el("summary",`参考视频实际生效溯源（已应用 ${count} 段参考 · 点开核验提示词注入与后期调色参数）`));
  const rows={};
  if(count){
    rows["已生效参考片"]=(trace.references||[]).map((x,i)=>`参考 ${i+1} (${x.id} · 职责:${x.role} · VLM 实读 ${x.frames_analyzed||0} 帧)`).join("；");
    const obs=(trace.references||[]).map(x=>x.frame_observations).filter(Boolean).join(" | ");
    if(obs) rows["VLM 逐帧实看依据"]=obs;
  }
  if(trace.measured?.palette){
    const pal=Object.entries(trace.measured.palette).map(([k,v])=>`${k}=${v}`).join(" / ");
    rows["实测色盘与节奏"]=`${pal}${trace.measured.median_shot_seconds ? ` · 典型镜长 ${trace.measured.median_shot_seconds}s` : ""}`;
  }
  if(trace.ffmpeg_filter){
    rows["成片实执行 FFmpeg 调色/补丁滤镜"]=trace.ffmpeg_filter;
  }
  if(trace.prompt_block){
    rows["实际注入 Tela 镜头提示词"]=trace.prompt_block.slice(0, 600)+(trace.prompt_block.length>600?"…":"");
  }
  const dl=el("dl");
  Object.entries(rows).forEach(([k,v])=>{if(v) dl.append(el("dt",k), el("dd",v));});
  d.append(dl);
  return d;
}
async function autoFillDirectorBrief(force=false){
  if(editMode || !$("brief")) return;
  if(!references.length){
    if(force) status("novel-status","请先在右侧“视觉参考”上传或搜索并分析至少 1 段参考视频。",true);
    return;
  }
  if(!force && briefUserEdited && $("brief").value.trim()) return;
  const badge=$("brief-ai-badge"), btn=$("brief-auto-btn");
  if(badge) badge.textContent="AI 正在根据视觉参考生成默认导演要求…";
  if(btn) btn.disabled=true;
  try{
    const res=await api("/api/references/director-brief",{
      method:"POST",
      data:{
        references:references.map(({id,role})=>({id,role})),
        title:$("title")?.value || "",
        story:($("story")?.value || "").slice(0, 1200),
        notes:$("notes")?.value || "",
        style_route:$("route")?.value || "auto",
      },
    });
    if(res.brief && (force || !briefUserEdited || !$("brief").value.trim())){
      $("brief").value=res.brief;
      briefUserEdited=false;
      if(badge) badge.textContent=`AI 已基于 ${res.ref_count} 段视觉参考生成默认值（${res.source==="llm"?"视觉模型提炼":"参考模板"}）· 可自由编辑`;
      scheduleSaveWorkspace();
    }
  }catch(err){
    if(badge) badge.textContent="自动生成导演要求失败，可手动填写："+err.message;
  }finally{
    if(btn) btn.disabled=false;
  }
}
async function autoFillDefaultSegmentsFromRefs(){
  if(!editMode || !references.length || segItems.length) return;
  if(subtitleUserEdited && ($("edit-subtitle-text")?.value || "").trim()) return;
  try{
    const res=await api("/api/material-sources/default-segments",{
      method:"POST",
      data:{reference_ids:references.map(x=>x.id), topic:$("topic")?.value || ""},
    });
    if(res.default_srt && (!subtitleUserEdited || !$("edit-subtitle-text").value.trim())){
      $("edit-subtitle-text").value=res.default_srt;
      status("edit-seg-status",`已按视觉参考节奏（约 ${res.step_seconds}s/镜）生成默认字幕时间线，上传视频后将自动按此切分`,false);
      scheduleSaveWorkspace();
    }
  }catch(_){}
}
async function loadRef(rid, role="overall"){
  refBusy=true;$("ref-start").disabled=true;
  try {
    while(true){
      const state=await api("/api/references/"+rid);
      if(state.status==="failed")throw Error(state.error||"参考片分析失败");
      if(state.status==="running"||state.status==="queued"){
        status("ref-status",state.message || ("正在分析参考片 "+rid+"…"));
        await delay(1000);
        continue;
      }
      if(state.status==="done"){
        const a=state.analysis, box=el("div");box.className="ref-card";box.dataset.refId=rid;
        const usable=!!a.visual;
        const idxLabel=references.findIndex(x=>x.id===rid);
        const displayNum=idxLabel>=0 ? idxLabel+1 : (references.length+1);
        const srcTitle=a.source_video?.title || state.title || "";
        const bar=el("header"), badge=el("b",usable ? (`参考 ${displayNum}`+(srcTitle?` · ${srcTitle.slice(0,14)}`:"")) : "参考（仅预览 · 缺视觉分析）");
        const actGroup=el("div"); actGroup.className="row";
        const videoUrl=`/api/references/${rid}/video`;
        const popBtn=action("放大看视频",()=>openVideoModal(videoUrl, srcTitle || `参考视频 ${rid}`, 0));
        popBtn.type="button"; actGroup.append(popBtn);
        if(!usable){
          const reBtn=action("补跑视觉分析",async()=>{
            reBtn.disabled=true; reBtn.textContent="分析中…";
            try{
              await api(`/api/references/${rid}/reanalyze`,{method:"POST"});
              box.remove();
              await loadRef(rid, role);
            }catch(e){status("ref-status",e.message,true);reBtn.disabled=false;reBtn.textContent="补跑视觉分析";}
          });
          reBtn.type="button"; actGroup.append(reBtn);
        }
        const remove=action("移除",()=>{references=references.filter(x=>x.id!==rid);saveRefs();box.remove();});
        remove.type="button"; actGroup.append(remove);
        bar.append(badge,actGroup);
        const player=el("video"); player.className="ref-player"; player.src=videoUrl;
        player.controls=true; player.playsInline=true; player.preload="metadata";
        if(a.frames?.length) player.poster=`/api/references/${rid}/frames/${a.frames[0].file}`;
        const clips=el("div");clips.className="thumbs";
        for(const f of a.frames)clips.append(figure(`/api/references/${rid}/frames/${f.file}`,f.seconds+"s"));
        const sel=el("select");
        for(const [key,label] of Object.entries({overall:"整体画风",character:"人物造型",lighting:"光影",camera:"运镜节奏",grade:"调色质感"})){
          const o=el("option",label);o.value=key;sel.append(o);
        }
        sel.value=role;sel.disabled=!usable;
        sel.onchange=()=>{const row=references.find(x=>x.id===rid);if(row){row.role=sel.value;saveRefs();}};
        const visLabels={
          medium:"媒介画风",character_design:"人物造型",sets:"场景美术",lighting:"光影布光",
          lens_and_framing:"镜头构图",grade_and_texture:"调色质感",expression:"神态表演",
          pacing_and_cuts:"剪辑节奏",frame_observations:"逐帧真实观察",
        };
        const visRows=Object.fromEntries(Object.entries(a.visual||{}).map(([k,v])=>[visLabels[k]||k,v]));
        const extras=details(`查看提取的视觉细节（VLM 实读 ${a.frames_analyzed || (a.frames||[]).length} 帧）`,{
          "VLM 模型":a.vision_usage?.model || "qwen4-35b-a3b",
          "色盘":Object.values(a.palette).join(" / "),
          "估计切点":a.estimated_cuts, "典型镜长":a.median_shot_seconds?(a.median_shot_seconds+"s"):"—",...visRows},"ref:"+rid+":details");
        if(usable) extras.open=false;
        box.append(bar,player,clips,sel,extras);
        const existing=$("ref-result").querySelector(`.ref-card[data-ref-id="${rid}"]`);
        if(existing) existing.replaceWith(box); else $("ref-result").append(box);
        if(usable){
          if(!references.some(x=>x.id===rid)){
            if(references.length>=4){
              status("ref-status","当前模块最多 4 段参考片；请先移除一段再添加",true);
              break;
            }
            references.push({id:rid,role});
            saveRefs();
          }else{
            updateRefQuotaBadge();
          }
          // 视觉参考分析完毕后自动生成默认导演要求（小说页）或默认参考时间线（素材页）
          autoFillDirectorBrief(false);
          autoFillDefaultSegmentsFromRefs();
        }
        status("ref-status",usable ? `当前模块已采纳 ${references.length}/4 段参考（已完成视觉模型逐帧分析，可直接播放与创作）` :
          (a.vision_warning||"缺少视觉分析")+"（点击“补跑视觉分析”即可调用本机多模态模型补全）",!usable);
        break;
      }
      status("ref-status","正在分析参考片 "+rid+"…");await delay(1000);
    }
  } finally {refBusy=false;$("ref-start").disabled=false;updateRefQuotaBadge();}
}
$("ref-start").onclick=async()=>{
  const files=[...$("ref-file").files];
  if(!files.length){
    if(references.length){
      status("ref-status",`已采纳 ${references.length}/4 段在线参考片并全部完成视觉分析，可直接创作；如需分析本机视频，请先点击上方“选择文件”。`,false);
      if(!editMode && !briefUserEdited) autoFillDirectorBrief(true);
      return;
    }
    return status("ref-status","请先在上方“选择文件”中挑选 1–4 段本机视频，或在搜索框点击“采用为参考”。",true);
  }
  if(files.length+references.length>4)return status("ref-status",`当前模块已有 ${references.length} 段参考，最多共 4 段，请先移除部分后再上传`,true);
  refBusy=true;$("ref-start").disabled=true;
  try{
    for(const [i,file] of files.entries()){
      status("ref-status",`正在上传并分析本机参考 ${i+1}/${files.length}…`);
      const r=await api("/api/references?vision="+$("vision").checked,{method:"POST",blob:file});
      await loadRef(r.reference_id);
    }
    $("ref-file").value="";
  }catch(err){status("ref-status",err.message,true);}
  finally{refBusy=false;$("ref-start").disabled=false;updateRefQuotaBadge();}
};
function setRefSearchStatus(text,kind=""){
  const node=$("ref-search-status"); if(!node) return;
  node.textContent=text||"";
  node.classList.toggle("error",kind==="error");
  node.classList.toggle("crawl-warning",kind==="warn");
}
function fmtRefDuration(sec){
  sec=Math.max(0,Math.round(Number(sec)||0));
  if(!sec) return "";
  const m=Math.floor(sec/60), s=sec%60;
  return `${m}:${String(s).padStart(2,"0")}`;
}
async function searchRefs(){
  const button=$("ref-search-btn"), input=$("ref-search-q");
  if(!button||!input) return;
  const query=input.value.trim();
  if(!query){setRefSearchStatus("请输入画面关键词，或直接粘贴抖音/B站视频链接。","error");input.focus();return;}
  const sources=[...document.querySelectorAll("#ref-search-sources input:checked")].map(x=>x.value);
  if(!sources.length){setRefSearchStatus("请至少勾选哔哩哔哩或抖音。","error");return;}
  button.disabled=true;
  setRefSearchStatus("正在搜索参考视频…（自动识别分享文案里的链接，并同时搜索链接+关键词；B站 WBI 签名 + 抖音 H5 a_bogus 签名与代理池自动重试）");
  $("ref-search-results").replaceChildren();
  try{
    const params=new URLSearchParams({q:query,limit:"10"});
    sources.forEach(src=>params.append("sources",src));
    const res=await api("/api/crawler/references/search?"+params.toString());
    refSearchResults=res.results||[];
    renderRefSearchResults(res);
  }catch(err){setRefSearchStatus(err.message,"error");}
  finally{button.disabled=false;}
}
function renderRefSearchResults(res){
  const box=$("ref-search-results"); box.replaceChildren();
  const providers=res.providers||[], warnings=res.warnings||[], rows=res.results||[];
  const provText=providers.map(p=>`${p.label}${p.status==="ok"?" "+p.count:p.status==="needs_cookie"?" 需登录":p.status==="blocked"?" 自动重试中":p.status==="error"?" 失败":p.status==="empty"?" 无结果":""}`).join(" · ");
  if(!rows.length){
    setRefSearchStatus(`没有找到可用参考视频${provText?"（"+provText+"）":""}。可换个关键词，或直接粘贴视频链接。`,"warn");
  }else{
    setRefSearchStatus(`找到 ${rows.length} 条${provText?"（"+provText+"）":""}。点“采用为参考”后自动下载、抽帧并分析。`,warnings.length?"warn":"");
  }
  for(const warning of warnings){
    const node=el("div","提示："+warning); node.className="crawl-status crawl-warning"; box.append(node);
  }
  for(const item of rows){
    const row=el("div"); row.className="crawl-row";
    if(item.cover){
      const img=document.createElement("img"); img.className="crawl-cover"; img.src=item.cover;
      img.alt=""; img.loading="lazy"; img.referrerPolicy="no-referrer"; img.onerror=()=>{img.style.display="none";};
      row.append(img);
    }
    const main=el("div"); main.className="crawl-row-main";
    const title=el("div",item.title||"未命名视频"); title.className="crawl-row-title"; main.append(title);
    const bits=[item.source_label||item.source, item.duration_text||fmtRefDuration(item.duration), item.uploader].filter(Boolean).join(" · ");
    const meta=el("div",bits); meta.className="crawl-row-meta"; main.append(meta);
    if(item.description){const desc=el("div",item.description); desc.className="crawl-row-desc"; main.append(desc);}
    row.append(main);
    const actions=el("div"); actions.className="crawl-row-actions";
    const use=el("button","采用为参考"); use.type="button"; use.className="crawl-primary";
    use.addEventListener("click",()=>useSearchedRef(item,use));
    actions.append(use);
    if(item.stream_url){
      const watchBtn=el("button","试看视频"); watchBtn.type="button";
      watchBtn.addEventListener("click",()=>openVideoModal(item.stream_url, item.title||"参考视频试看", 0));
      actions.append(watchBtn);
    }
    const origUrl=item.reference_url||item.webpage_url||item.url||"";
    if(origUrl){
      const openOrig=link("原视频 ↗",origUrl); openOrig.target="_blank"; openOrig.rel="noreferrer";
      openOrig.style.cssText="font-size:11px;text-align:center;margin-top:2px";
      actions.append(openOrig);
    }
    row.append(actions); box.append(row);
  }
}
async function useSearchedRef(item, button){
  if(refBusy){setRefSearchStatus("请等待当前参考片分析完成后再采用下一条。","warn");return;}
  if(references.length>=4){setRefSearchStatus("一次最多四段参考片，请先移除一段后再采用。","error");return;}
  const url=item.reference_url||item.webpage_url||item.url||"";
  if(!url){setRefSearchStatus("该结果缺少可下载的视频链接。","error");return;}
  const oldText=button.textContent;
  button.disabled=true; button.textContent="下载并分析中…";
  setRefSearchStatus(`正在下载参考视频：${item.title||url}`);
  try{
    const created=await api("/api/references/from-url",{method:"POST",data:{
      url, source:item.source||item.provider||"", title:item.title||"", duration:Number(item.duration)||0,
      vision:$("vision").checked,
      stream_url:item.stream_url||"", stream_urls:Array.isArray(item.stream_urls)?item.stream_urls:[],
    }});
    await loadRef(created.reference_id);
    button.textContent=references.some(x=>x.id===created.reference_id)?"已采用":"已分析（缺视觉细节）";
    setRefSearchStatus(references.some(x=>x.id===created.reference_id)?"参考视频已下载并分析，可用于创作。":"视频已分析，但缺少视觉模型细节；可换一条参考或检查视觉模型配置。",
      references.some(x=>x.id===created.reference_id)?"":"warn");
  }catch(err){
    button.disabled=false; button.textContent=oldText;
    setRefSearchStatus("采用参考失败："+err.message,"error");
  }
}
if($("ref-search-btn")) $("ref-search-btn").addEventListener("click",searchRefs);
if($("ref-search-q")) $("ref-search-q").addEventListener("keydown",event=>{
  if(event.key==="Enter"){event.preventDefault();searchRefs();}
});
$("sample").onclick=()=>{
  const hasDraft=(($("story")?.value||"").trim().length>0 || ($("title")?.value||"").trim().length>0) && $("title")?.value!=="灯塔来信";
  if(hasDraft && !confirm("当前已有输入内容，确定用内置试拍示例《灯塔来信》覆盖当前片名、正文与导演要求吗？")) return;
  setMode("novel");
  $("title").value="灯塔来信";
  $("story").value="海雾吞没了最后一盏岸灯。守塔女孩把一只白纸船放在窗沿，压住船尾的铜钮扣。港外传来两短一长的汽笛，她凝视纸船，指尖发颤。她握住开关，把灯塔点亮。光束扫过漫雾海面，一艘正失去方向的船缓慢转回航道。";
  $("brief").value="悬疑竖屏短剧。首镜从黑暗中只有汽笛的处境切入，白纸船和铜钮扣始终是同一件道具。用动作和表情而不是旁白推进，亮灯才释放紧张感。";
  briefUserEdited=true;
  updateStoryCount();
  status("novel-status","已载入内置试拍小说《灯塔来信》，可直接点击「创建分镜与提示词」体验完整制作流程。",false);
  $("title").scrollIntoView({block:"center",behavior:"smooth"});
  scheduleSaveWorkspace();
};
function updateStoryCount(){
  const field=$("story"), label=$("story-count");
  if(!field||!label) return;
  label.textContent=`${field.value.trim().length} 字 · 支持整本长文，自动覆盖全文分镜`;
}
if($("story")) $("story").addEventListener("input",()=>{updateStoryCount();scheduleSaveWorkspace();});
if($("brief")){
  $("brief").addEventListener("input",()=>{
    briefUserEdited=!!$("brief").value.trim();
    if($("brief-ai-badge")) $("brief-ai-badge").textContent=briefUserEdited ? "已采用你的手动编辑（不会被参考片自动覆盖）" : "留空时将按“视觉参考”由 AI 自动生成默认值，可随时编辑";
    scheduleSaveWorkspace();
  });
}
if($("brief-auto-btn")) $("brief-auto-btn").addEventListener("click",()=>autoFillDirectorBrief(true));
if($("new-project")) $("new-project").onclick=()=>{
  if(editMode){
    try{localStorage.removeItem(WS_NOVEL_KEY);}catch(_){}
    location.href="/";
    return;
  }
  const hasAnything=!!task || ["title","story","brief","prompt","notes"].some(id=>($($(id)?id:"")?.value||"").trim().length>0);
  if(!hasAnything){
    status("novel-status","当前已经是空白新建状态：直接输入片名与故事、搜小说，或点“载入试拍小说”即可开始。",false);
    $("title")?.focus();
    return;
  }
  if(!task && !confirm("确认清空当前未提交的片名、正文与提示词草稿，重新开始空白项目吗？")) return;
  task=undefined;
  briefUserEdited=false;
  resetDetailUi();
  history.replaceState(null,"","/");
  for(const id of ["title","story","brief","prompt","notes","novel-target-dur"]) if($(id)) $(id).value="";
  syncDurChips("novel-target-dur");
  updateProgressUI("novel", null);
  if($("plan")){$("plan").disabled=false; $("plan").firstChild.textContent=mode==="novel"?"创建分镜与提示词 ":"直接进入镜头预览 ";}
  if($("workflow-preset")) $("workflow-preset").value="none";
  applyVisualPatches(["vlm_continuity_lock"]);
  if($("brief-ai-badge")) $("brief-ai-badge").textContent="留空时将按“视觉参考”由 AI 自动生成默认值，可随时编辑";
  $("director").replaceChildren(); $("delivery").replaceChildren();
  $("frames").hidden=$("clips").hidden=$("export").hidden=true;
  [...$("steps").children].forEach((n,i)=>n.classList.toggle("active",i===0));
  try{localStorage.removeItem(WS_NOVEL_KEY);}catch(_){}
  status("novel-status","已退出历史项目并清空草稿，现在是全新的空白项目。",false);
  updateStoryCount();
  renderHistory();
  $("title")?.focus();
};
function taskFile(tid,path,version=""){return "/api/tasks/"+tid+"/file/"+path.split("/").map(encodeURIComponent).join("/")+(version?"?v="+encodeURIComponent(version):"");}
let historyNoteTimer=0;
function setHistoryNote(text,error=false){
  const node=$("history-note"); if(!node) return;
  node.textContent=text||""; node.classList.toggle("crawl-warning",!!error);
  clearTimeout(historyNoteTimer);
  if(text) historyNoteTimer=setTimeout(()=>{if($("history-note")) $("history-note").textContent="";},4200);
}
function renderHistory(){
  const kw=($("history-filter")?.value || "").trim().toLowerCase();
  const rows=kw ? historyCache.filter(r=>(r.title+" "+r.task_id+" "+(ZH[r.status]||r.status)).toLowerCase().includes(kw)) : historyCache;
  const box=$("history"); box.replaceChildren();
  const count=$("history-count"); if(count) count.textContent=`历史项目 ${historyCache.length}`;
  const currentTask=q.get("task");
  for(const r of rows){
    const row=el("div"); row.className="history-row";
    const a=link(r.title+" · "+(ZH[r.status] || r.status),"/?task="+r.task_id);
    if(r.task_id===task || r.task_id===currentTask) a.className="active";
    const del=el("button","×"); del.type="button"; del.className="history-del";
    del.title="删除此历史项目"; del.setAttribute("aria-label",`删除历史项目 ${r.title}`);
    del.addEventListener("click",event=>{event.preventDefault();event.stopPropagation();deleteHistoryProject(r);});
    row.append(a,del); box.append(row);
  }
  if(!rows.length && historyCache.length) box.append(el("div","没有匹配的历史项目"));
}
if($("history-filter")) $("history-filter").addEventListener("input", renderHistory);
async function deleteHistoryProject(row){
  if(!confirm(`删除历史项目「${row.title}」？\n将删除本机该项目的全部产物，无法恢复。`)) return;
  try{
    await api("/api/studio/"+encodeURIComponent(row.task_id),{method:"DELETE"});
    historyCache=historyCache.filter(item=>item.task_id!==row.task_id);
    const currentTask=q.get("task");
    if(currentTask===row.task_id){
      location.href=editMode?"/materials":"/";
      return;
    }
    renderHistory(); setHistoryNote(`已删除：${row.title}`);
  }catch(err){setHistoryNote("删除失败："+err.message,true);}
}
if($("history-clear")) $("history-clear").addEventListener("click",async()=>{
  if(!historyCache.length){setHistoryNote("暂无历史项目");return;}
  if(!confirm(`清空全部 ${historyCache.length} 个历史项目？\n将删除本机所有已完成项目的文件（正在运行的项目会自动跳过），无法恢复。`)) return;
  const button=$("history-clear"); button.disabled=true;
  try{
    const result=await api("/api/studio/clear-history",{method:"POST"});
    const currentTask=q.get("task");
    if(currentTask && (result.deleted||[]).includes(currentTask)){
      location.href=editMode?"/materials":"/";
      return;
    }
    await refreshHistory();
    const skipped=(result.skipped||[]).length;
    setHistoryNote(`已清空 ${result.deleted_count ?? (result.deleted||[]).length} 个历史项目${skipped?`，${skipped} 个正在运行已跳过`:""}`);
  }catch(err){setHistoryNote("清空失败："+err.message,true);}
  finally{button.disabled=false;}
});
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
  const uiKey="takes:"+kind+":"+target;
  box.dataset.uiKey=uiKey; box.open=!!detailUi.subOpen[uiKey];
  box.addEventListener("toggle",()=>{detailUi.subOpen[uiKey]=box.open;});
  box.append(el("summary",`候选版本对照（已归档 ${list.length} 版 · 支持零 GPU 恢复）`));
  const grid=el("div"); grid.className="takes-grid";
  const cur=el("div"); cur.className="take-card current";
  cur.append(el("b","当前已确认版"));
  if(currentImg) cur.append(figure(taskFile(task,currentImg,r.updated),"当前画面"));
  if(currentVid) cur.append(figure(taskFile(task,currentVid,r.updated),"当前视频",true,`take-current:${kind}:${target}`));
  grid.append(cur);
  for(const t of list){
    const card=el("div"); card.className="take-card";
    card.append(el("b",`${t.reason || "历史版本"} · ${fmtTakeTime(t.created)}`));
    if(t.urls?.keyframe) card.append(figure(taskFile(task,t.urls.keyframe,t.take_id),"历史首帧"));
    if(t.urls?.image) card.append(figure(taskFile(task,t.urls.image,t.take_id),"历史定妆/场景"));
    if(t.urls?.clip) card.append(figure(taskFile(task,t.urls.clip,t.take_id),"历史视频",true,`take:${t.take_id}`));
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
  if(detailUi.task!==task) resetDetailUi(task);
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
  const taskBusy=["planning","running"].includes(r.status);
  updateProgressUI("novel", r.progress, (ZH[r.status] || r.status)+(phase?" · "+phase:""));
  if($("plan")){
    $("plan").disabled=taskBusy;
    const baseText=mode==="novel"
      ? (r.plan ? "重新创建分镜与提示词 " : "创建分镜与提示词 ")
      : (r.plan ? "重新进入镜头预览 " : "直接进入镜头预览 ");
    $("plan").firstChild.textContent=taskBusy
      ? (r.status==="planning" ? "正在生成分镜与提示词… " : "当前任务运行中… ")
      : baseText;
  }
  const progress={planning:1,prompts:1,frames:2,clips:3,done:4,qc_failed:4,running:{keyframes:2,clips:3,export:4}[r.phase]}[r.status] || 0;
  [...$("steps").children].forEach((node,i)=>node.classList.toggle("active",i===progress));
  $("frames").hidden = r.status!=="prompts";
  $("clips").hidden = r.status!=="frames";
  $("export").hidden = !["clips","qc_failed"].includes(r.status);
  renderHistory();
  syncGpuButtons();
  if(!r.plan) return;
  // 防滚动跳顶：计算分镜内容指纹，若仅进度条/心跳变化而分镜与产物未变，严禁重建 DOM！
  const directorSig=JSON.stringify({
    t:task, st:r.status, u:r.updated||"",
    shots:(r.plan.bible?.shots||[]).map(x=>[x.shot_id,x.duration,(x.image_prompt||"").length,(x.video_prompt||"").length]),
    kf:(r.assets?.keyframes||[]).length, cl:(r.assets?.clips||[]).length,
    ch:(r.assets?.characters||[]).length, sc:(r.assets?.scenes||[]).length,
    stgs:(r.stages||[]).length, stale:(r.impact?.stale_shots||[]),
    takes:Object.keys(r.takes||{}).map(k=>k+":"+(r.takes[k]||[]).length),
    warn:(r.warnings||[]).length,
  });
  const deliverySig=JSON.stringify({st:r.status,u:r.updated||"",f:r.report?.final||"",qc:r.report?.qc||"",eb:!!r.report?.edit_bundle,subs:(r.assets?.subtitles||[]).length});
  if(directorSig===detailUi.lastSig && deliverySig===detailUi.lastDeliverySig) return;
  const savedScrollX=window.scrollX, savedScrollY=window.scrollY;
  const activeEl=document.activeElement;
  let focusInfo=null;
  if(activeEl && $("director").contains(activeEl) && activeEl.tagName==="TEXTAREA"){
    const card=activeEl.closest("[data-shot]");
    if(card) focusInfo={shot:card.dataset.shot, name:activeEl.name, start:activeEl.selectionStart, end:activeEl.selectionEnd};
  }
  const {bible, design, requested_model, usage, warnings}=r.plan;
  const impact=r.impact || {characters:[],scenes:[],shots:{},stale_shots:[]};
  const actual=[...new Set(usage.map(x=>x.model).filter(Boolean))].join(" / ");
  const tokens=usage.reduce((n,x)=>n+(x.total_tokens || 0),0);
  const totalShotDur=(bible.shots||[]).reduce((s,x)=>s+(Number(x.duration)||0),0);
  const durHint=r.target_duration_s ? ` · 目标时长 ${r.target_duration_s}s（规划 ${totalShotDur.toFixed(1)}s）` : ` · 规划总长 ${totalShotDur.toFixed(1)}s`;
  const children=[el("h2",bible.title),el("p",bible.logline),
    el("p",`导演模型：${requested_model}${actual ? " · 接口实际返回："+actual:""} · 已回报 Token：${tokens}${durHint}`)];
  const traceCard=buildReferenceTraceCard(r.reference_trace);
  if(traceCard) children.push(traceCard);
  for(const error of [...warnings,...(r.warnings || [])])children.push(el("p",error));
  const gate=r.delivery_gate;
  if(gate){
    const blocked=gate.status==="blocked";
    const rows=Object.fromEntries((gate.findings || []).map((f,i)=>[
      (f.shot_id || "分镜")+" · "+(f.severity==="block"?"阻止":"提示")+" "+(i+1), f.detail
    ]));
    children.push(details("合成前校验 · "+(blocked?"未通过":"通过 ("+gate.shot_count+" 镜)"),
      Object.keys(rows).length ? rows : {"检查结果":"全部镜头具备可读视频流；仍需人工审看内容"}, "delivery-gate"));
  }
  const jumpToShot=sid=>{
    const idx=bible.shots.findIndex(x=>x.shot_id===sid);
    const target=[...$("director").querySelectorAll(".shot")][idx];
    if(target){target.open=true;detailUi.openShots[sid]=true;detailUi.allShots=null;syncExpandButton();target.scrollIntoView({block:"center"});}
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
  children.push(details("全片风格",bible.look || {"美术":bible.style},"global:look"));
  if(bible.shots.length>1){
    const bar=el("div"); bar.className="toolbar-row";
    bar.append(el("h3",`逐镜提示词与产物（共 ${bible.shots.length} 镜）`));
    const toggleBtn=action("展开全部镜头",()=>{
      const nodes=[...$("director").querySelectorAll(".shot")];
      if(!nodes.length) return;
      const shouldOpen=!nodes.every(n=>n.open);
      detailUi.allShots=shouldOpen;
      nodes.forEach(n=>{n.open=shouldOpen;if(n.dataset.shotId) detailUi.openShots[n.dataset.shotId]=shouldOpen;});
      syncExpandButton();
    });
    toggleBtn.type="button";
    toggleBtn.dataset.expandShots="1";
    bar.append(toggleBtn);
    children.push(bar);
  }
  for(const [i,s] of bible.shots.entries()){
    const sImp=impact.shots?.[s.shot_id];
    const d=el("details");d.className="shot"; d.dataset.shotId=s.shot_id;
    const hasStored=Object.prototype.hasOwnProperty.call(detailUi.openShots,s.shot_id);
    d.open = detailUi.allShots===true ? true : detailUi.allShots===false ? false :
      (hasStored ? !!detailUi.openShots[s.shot_id] : (i===0 || !!sImp?.stale));
    d.addEventListener("toggle",()=>{
      detailUi.openShots[s.shot_id]=d.open;
      if(detailUi.allShots!==null){
        const nodes=[...$("director").querySelectorAll("details.shot")];
        if(nodes.length && nodes.every(n=>n.open)!==detailUi.allShots) detailUi.allShots=null;
      }
      syncExpandButton();
    });
    d.append(el("summary",`${s.shot_id} · ${s.shot_size} · ${s.duration}s · ${s.visual}`+(sImp?.stale?" · ⚠ 依赖资产已更新":"")),el("blockquote",s.source_text));
    if(sImp && (sImp.characters.length || sImp.scene_id || sImp.stale)){
      const refRow=el("div"); refRow.className="chip-row";
      for(const cid of sImp.characters) refRow.append(Object.assign(el("span","角色 "+cid),{className:"chip static"}));
      if(sImp.scene_id) refRow.append(Object.assign(el("span","场景 "+sImp.scene_id),{className:"chip static"}));
      if(sImp.stale) refRow.append(Object.assign(el("span","⚠ 引用的定妆/场景图已更新，建议重做关键帧"),{className:"chip stale static"}));
      d.append(refRow);
    }
    const art=design[s.shot_id] || {};
    d.append(details("导演细节与连续性复核",Object.fromEntries(Object.entries(art).map(([k,v])=>[LABELS[k]||k,v])),"shot:"+s.shot_id+":director"));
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
    if(hasClip)wrap.append(figure(taskFile(task,clip,r.updated),r.clips[s.shot_id]?.mode || "视频",true,
      "shot:"+s.shot_id,hasStill?taskFile(task,still,r.updated):""));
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
    [s.stage+" "+s.shot,`${s.status} · ${s.elapsed}s${s.error ? " · "+s.error:""}`])),"global:stages"));
  if(directorSig!==detailUi.lastSig){
    captureDetailUi();
    const dirEl=$("director");
    const prevH=dirEl.offsetHeight;
    if(prevH>0) dirEl.style.minHeight=prevH+"px";
    dirEl.replaceChildren(...children);
    restoreDetailUi();
    syncExpandButton();
    detailUi.lastSig=directorSig;
    if(focusInfo){
      const restored=dirEl.querySelector(`[data-shot="${focusInfo.shot}"] textarea[name="${focusInfo.name}"]`);
      if(restored){
        restored.focus({preventScroll:true});
        try{restored.setSelectionRange(focusInfo.start, focusInfo.end);}catch(_){}
      }
    }
    window.scrollTo(savedScrollX, savedScrollY);
    requestAnimationFrame(()=>{dirEl.style.minHeight=""; window.scrollTo(savedScrollX, savedScrollY);});
  }
  if(deliverySig!==detailUi.lastDeliverySig){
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
      const wf=link("导出工作流 JSON (ComfyUI)", "/api/studio/"+task+"/workflow");
      wf.download=`storyvision-${task}-workflow.json`; wf.className="dl-btn";
      links.append(wf);
      for(const sub of (r.assets?.subtitles || [])){
        const ext=sub.split(".").pop().toUpperCase();
        const sa=link("下载字幕 "+ext, taskFile(task, sub, r.updated)); sa.download=""; sa.className="dl-btn";
        links.append(sa);
      }
      const backBtn=action("↑ 回到分镜与资产影响",()=>$("director").scrollIntoView({block:"start",behavior:"smooth"}));
      backBtn.type="button"; backBtn.className="dl-btn";
      links.append(backBtn);
      $("delivery").append(el("h2","成片"),figure(url,`技术 QC：${r.report.qc}${resText}${gpuText} · 内容待审`,true,"final:"+path),links);
    }
    detailUi.lastDeliverySig=deliverySig;
  }
}
async function watch(tid){
  task=tid;
  if(detailUi.task!==tid) resetDetailUi(tid);
  let lastPhase;
  while(task===tid){
    const r=await api("/api/studio/"+tid);
    if(task!==tid)return;
    paint(r);
    // 仅当用户仍在顶部附近且未在浏览/编辑下方分镜时才平滑定位，绝不抢夺用户滚轮！
    const editingBelow=document.activeElement && $("director").contains(document.activeElement);
    if(r.plan && lastPhase && r.status!==lastPhase && ["prompts","frames","clips","done","qc_failed"].includes(r.status) && !editingBelow && window.scrollY<260) {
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
  $("plan").firstChild.textContent="正在提交导演分析… ";
  try{
    const rawDur=$("novel-target-dur")?.value?.trim();
    const target_duration_s=rawDur ? Number(rawDur) : null;
    if(target_duration_s!==null && (!Number.isFinite(target_duration_s) || target_duration_s<3 || target_duration_s>1200)){
      throw Error("目标成片时长需在 3–1200 秒（最长 20 分钟）之间");
    }
    const data={...Object.fromEntries(["title","story","brief","prompt","quality","profile","notes"].map(k=>[k,$(k).value])),
      mode,style_route:$("route").value,references:selectedReferences(),
      workflow_preset:$("workflow-preset")?.value || "none",
      visual_patches:selectedVisualPatches(),
      target_duration_s,
      aspect:$("novel-aspect")?.value || "16:9",
      render_mode:$("render-mode")?.value || "hybrid",
      keyframe_backend:$("keyframe-backend")?.value || "comfyui",
      ...(window.StoryCrawler ? window.StoryCrawler.novelAudio() : {})};
    status("novel-status","正在提交导演分析…");
    updateProgressUI("novel",{active:true,pct:6,elapsed_s:0,eta_s:55,detail:"已提交任务，正在启动导演分析…"},"生成分镜与提示词");
    const out=await api("/api/studio",{method:"POST",data});history.replaceState(null,"","/?task="+out.task_id);
    task=out.task_id;
    saveWorkspaceNow();
    await watch(out.task_id);
  }catch(err){
    status("novel-status",err.message,true);
    updateProgressUI("novel",null);
    $("plan").disabled=false;
    $("plan").firstChild.textContent=mode==="novel"?"创建分镜与提示词 ":"直接进入镜头预览 ";
  }
};
async function loadStudioTask(tid){
  const r=await api("/api/studio/"+tid);
  task=tid;
  for (const k of ["story","prompt","title","brief","notes","quality","profile"]) if (r[k] && $(k)) $(k).value=r[k];
  if(r.brief) briefUserEdited=true;
  if(r.target_duration_s && $("novel-target-dur")){
    $("novel-target-dur").value=String(r.target_duration_s);
    syncDurChips("novel-target-dur");
  }
  updateStoryCount();
  if(r.style_route && $("route")) $("route").value=r.style_route;
  if(r.aspect && $("novel-aspect")) $("novel-aspect").value=r.aspect;
  if(r.render_mode && $("render-mode")) $("render-mode").value=r.render_mode;
  if(r.keyframe_backend && $("keyframe-backend")) $("keyframe-backend").value=r.keyframe_backend;
  if(r.workflow_preset && $("workflow-preset")) $("workflow-preset").value=r.workflow_preset;
  if(Array.isArray(r.visual_patches)) applyVisualPatches(r.visual_patches);
  if(window.StoryCrawler && r.audio) window.StoryCrawler.applyNovelAudio(r.audio);
  setMode(r.mode||"novel");
  // 先立刻 paint 锁定运行中按钮与显示进度条，再异步补加载参考片，避免切换回来看到按钮短暂亮起！
  paint(r);
  saveWorkspaceNow();
  for(const ref of (r.references?.length?r.references:(r.reference_id?[{id:r.reference_id,role:"overall"}]:[])))
    if(!references.some(x=>x.id===ref.id))await loadRef(ref.id,ref.role).catch(e=>status("ref-status",e.message,true));
  await watch(tid);
}
if(!editMode && q.get("task")){
  loadStudioTask(q.get("task")).catch(err=>status("novel-status",err.message,true));
}
async function watchEdit(id){
  while(true){
    const r=await api("/api/materials/"+id);
    status("edit-status",r.error || (ZH[r.status] || r.status),!!r.error);
    updateProgressUI("edit", r.progress, "AI 自动剪辑导出中");
    if($("edit-start")) $("edit-start").disabled=["queued","running"].includes(r.status);
    if(r.report){
      updateProgressUI("edit", null);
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
      const nodes=[figure(url,`技术 QC：${r.report.qc}${shotsText}${durText} · 内容待审`,true),sub];
      const trace=buildReferenceTraceCard(r.reference_trace);
      if(trace) nodes.push(trace);
      $("edit-output").replaceChildren(...nodes);
      return;
    }
    if(!["queued","running"].includes(r.status))return;
    await delay(1500);
  }
}
const SEG_SRC={srt:"字幕",embedded:"内嵌字幕",silence:"语音停顿",window:"时间窗",shot:"完整镜头（估测）",shot_error:"未读取"};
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
  let selectedCount=0;
  for(const item of segItems){
    if(item.error)box.append(el("p",item.error));
    const head=el("p",`${item.title}（${item.duration}s · 来源：${SEG_SRC[item.source]||item.source}）`);
    head.style.cssText="margin:10px 0 4px;font-size:12px;font-weight:700;color:#e4dcff";
    box.append(head);
    for(const seg of item.segments){
      const row=el("div"); row.className="seg-item"; row.dataset.file=seg.file; row.dataset.whole=item.source==="shot"?"1":"";
      const chk=el("input"); chk.type="checkbox"; chk.checked=selectedCount++<60; chk.className="seg-check"; chk.setAttribute("aria-label","选用此片段");
      const inpS=el("input"); inpS.type="number"; inpS.step="0.1"; inpS.min="0"; inpS.max=String(item.duration); inpS.value=String(seg.start); inpS.className="seg-start"; inpS.title="入点（秒）";
      const inpE=el("input"); inpE.type="number"; inpE.step="0.1"; inpE.min="0.5"; inpE.max=String(item.duration); inpE.value=String(seg.end); inpE.className="seg-end"; inpE.title="出点（秒）";
      const inpT=el("input"); inpT.type="text"; inpT.maxLength=120; inpT.value=seg.text || ""; inpT.placeholder="本段字幕文案（可选）"; inpT.className="seg-text";
      const meta=el("div"); meta.className="seg-meta";
      meta.append(el("span",`入点(s) / 出点(s)`), el("span",seg.speaker ? `说话人：${seg.speaker}` : `来源：${SEG_SRC[item.source]||item.source}`));
      if(seg.preview_text)meta.append(el("span","字幕线索："+seg.preview_text));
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
    out.push({file:row.dataset.file, start, end, caption,keep_whole:row.dataset.whole==="1"});
  }
  return out;
}
function renderPlatformShots(){
  const box=$("edit-platform-shots"); if(!box) return;
  box.replaceChildren();
  for(const shot of platformShots){
    const card=el("div"); card.className="clip-card selected";
    if(shot.thumb && segBinId){
      const img=document.createElement("img"); img.className="clip-thumb";
      img.src=`/api/media-bins/${encodeURIComponent(segBinId)}/thumb/${encodeURIComponent(shot.thumb)}`;
      img.alt=shot.title; img.loading="lazy";
      card.append(img);
    }
    const t=el("div",shot.title); t.className="clip-card-title";
    const meta=el("div",`${shot.source_start}s–${shot.source_end}s · ${shot.duration}s${shot.dewatermarked?" · 已去水印":""}`);
    meta.className="clip-card-meta";
    card.append(t, meta);
    box.append(card);
  }
}
async function searchPlatformEdits(){
  const btn=$("edit-platform-btn"), inp=$("edit-platform-q");
  if(!btn || !inp) return;
  const query=inp.value.trim();
  if(!query){status("edit-platform-status","请输入搜索关键词，或粘贴抖音/B站视频链接。",true);inp.focus();return;}
  const sources=[...document.querySelectorAll("#edit-platform-sources input:checked")].map(x=>x.value);
  if(!sources.length){status("edit-platform-status","请至少勾选一个搜索平台。",true);return;}
  btn.disabled=true;
  status("edit-platform-status","正在搜索他人剪辑视频…（B站 WBI 签名 + 抖音 H5 免登录通道）",false);
  $("edit-platform-results").replaceChildren();
  try{
    const qs=new URLSearchParams({q:query,sources:sources.join(","),limit:"10"});
    const res=await api("/api/material-sources/platform-search?"+qs.toString());
    const rows=res.results||[], provs=res.providers||[], warns=res.warnings||[];
    const ptext=provs.map(p=>`${p.label}${p.status==="ok"?" "+p.count:p.status==="blocked"?" 风控重试":p.status==="needs_cookie"?" 需登录":p.status==="error"?" 失败":""}`).join(" · ");
    status("edit-platform-status",rows.length ? `找到 ${rows.length} 条可拆镜视频（${ptext}）。点“下载、去水印并拆镜”自动拆出独立单镜。` : `未找到视频（${ptext}），可换关键词或直接粘贴视频链接。`,!rows.length);
    const box=$("edit-platform-results");
    for(const w of warns){const n=el("div","提示："+w); n.className="crawl-status crawl-warning"; box.append(n);}
    for(const item of rows){
      const row=el("div"); row.className="crawl-row";
      if(item.cover){
        const img=document.createElement("img"); img.className="crawl-cover"; img.src=item.cover;
        img.alt=""; img.loading="lazy"; img.referrerPolicy="no-referrer"; img.onerror=()=>{img.style.display="none";};
        row.append(img);
      }
      const main=el("div"); main.className="crawl-row-main";
      const title=el("div",item.title||"平台视频"); title.className="crawl-row-title"; main.append(title);
      const meta=el("div",[item.source_label||item.source, item.duration_text, item.uploader].filter(Boolean).join(" · "));
      meta.className="crawl-row-meta"; main.append(meta);
      row.append(main);
      const act=el("div"); act.className="crawl-row-actions";
      const imp=el("button","下载、去水印并拆镜"); imp.type="button"; imp.className="crawl-primary";
      imp.addEventListener("click",()=>importPlatformEdit(item, imp));
      act.append(imp); row.append(act);
      box.append(row);
    }
  }catch(err){status("edit-platform-status",err.message,true);}
  finally{btn.disabled=false;}
}
async function importPlatformEdit(item, button){
  const oldText=button.textContent;
  button.disabled=true; button.textContent="去水印拆镜中…";
  status("edit-platform-status",`正在下载《${item.title}》、自动去水印并按镜头切点拆镜…`,false);
  try{
    const res=await api("/api/material-sources/platform-import",{
      method:"POST",
      data:{
        url:item.url, source:item.source||"", title:item.title||"平台剪辑视频",
        bin_id:segBinId||"", dewatermark:true, max_shots:6,
      },
    });
    segBinId=res.bin_id;
    // 清空 #library 避免再次点击导出时把旧本地选择重建成新 bin 覆盖掉刚拆好的平台单镜
    if($("library")) $("library").value="";
    segFilesKey="";
    platformShots=[...platformShots, ...(res.shots||[])];
    segItems=res.segment_items||[];
    if($("own")) $("own").checked=true;
    if($("commons")) $("commons").checked=false;
    if(!$("topic").value.trim()) $("topic").value=(item.title||"平台拆镜混剪").slice(0,40);
    if(res.default_srt && (!subtitleUserEdited || !$("edit-subtitle-text").value.trim())){
      $("edit-subtitle-text").value=res.default_srt;
    }
    renderPlatformShots();
    renderSegments();
    const dw=res.dewatermark?.applied ? `已去水印（${(res.dewatermark.regions||[]).join("/")||"边角清理"}）` : "已检测清洁画面";
    status("edit-platform-status",`拆镜完成：已从《${item.title}》拆出 ${(res.shots||[]).length} 个独立单镜（${dw}），已在下方自动填入候选片段，可直接勾选并导出！`,false);
    button.textContent="已拆镜入库";
    scheduleSaveWorkspace();
  }catch(err){
    button.disabled=false; button.textContent=oldText;
    status("edit-platform-status","拆镜失败："+err.message,true);
  }
}
if($("edit-platform-btn")) $("edit-platform-btn").addEventListener("click",searchPlatformEdits);
if($("edit-platform-q")) $("edit-platform-q").addEventListener("keydown",e=>{if(e.key==="Enter"){e.preventDefault();searchPlatformEdits();}});
async function analyzeMediaSegments(autoTriggered=false){
  const files=[...($("library")?.files || [])];
  if(!files.length && !segBinId){
    if(!autoTriggered) status("edit-seg-status","请先选择本地视频文件，或从上方平台搜索拆镜导入。",true);
    return;
  }
  const btn=$("edit-analyze-segs");
  if(btn) btn.disabled=true;
  try{
    const bid=files.length ? await ensureMediaBin(files, "edit-seg-status") : segBinId;
    const whole_shots=$("edit-segment-policy")?.value==="shot";
    status("edit-seg-status",whole_shots?"正在检测画面硬切点，并结合字幕线索…":"正在提取字幕与音频停顿切点…",false);
    const res=await api(`/api/media-bins/${bid}/segments`,{
      method:"POST",
      data:{
        whole_shots,
        subtitle_text:subtitleUserEdited ? ($("edit-subtitle-text")?.value || "") : "",
        reference_ids:references.map(x=>x.id),
        topic:$("topic")?.value || "",
      },
    });
    segItems=res.items || [];
    renderSegments();
    if(res.default_srt && (!subtitleUserEdited || !($("edit-subtitle-text")?.value || "").trim())){
      $("edit-subtitle-text").value=res.default_srt;
    }
    const total=segItems.reduce((n,it)=>n+it.segments.length,0);
    status("edit-seg-status",total ? `已识别 ${total} 个候选片段，可调整入出点后导出` : "未识别到可切分视频片段（若仅上传图片将走自动规划）",!total && !autoTriggered);
    scheduleSaveWorkspace();
  }catch(err){status("edit-seg-status",err.message,true);}
  finally{if(btn) btn.disabled=false;}
}
if($("library")) $("library").addEventListener("change",()=>{
  segBinId=""; segFilesKey=""; segItems=[]; platformShots=[]; renderPlatformShots(); renderSegments();
  if($("edit-seg-status")) status("edit-seg-status","",false);
  const files=[...($("library").files||[])];
  if(files.some(f=>(f.type||"").startsWith("video/") || /\.(mp4|mov|webm|mkv|ogv)$/i.test(f.name))){
    if($("own")) $("own").checked=true;
    analyzeMediaSegments(true);
  }
});
if($("edit-subtitle-text")) $("edit-subtitle-text").addEventListener("input",()=>{
  subtitleUserEdited=!!$("edit-subtitle-text").value.trim();
  scheduleSaveWorkspace();
});
if($("edit-segments")) $("edit-segments").addEventListener("input", scheduleSaveWorkspace);
if($("edit-clear-segs")) $("edit-clear-segs").onclick=()=>{
  segItems=[]; renderSegments();
  status("edit-seg-status","已清空选段，导出时将按自动规划执行",false);
  scheduleSaveWorkspace();
};
if($("edit-analyze-segs")) $("edit-analyze-segs").onclick=()=>analyzeMediaSegments(false);
$("edit-start").onclick=async()=>{
  if(editBusy)return;
  editBusy=true;$("edit-start").disabled=true;$("edit-output").replaceChildren();
  status("edit-status","正在校验并准备素材…",false);
  try{
    const crawlerPayload=window.StoryCrawler?window.StoryCrawler.editPayload():{audio_mode:"original",music_id:"",media_clip_ids:[]};
    const clipIds=crawlerPayload.media_clip_ids||[];
    const refs=selectedReferences(), files=[...$("library").files], own=$("own").checked, commons=$("commons").checked, topic=$("topic").value.trim();
    const aspect=$("edit-aspect")?.value || "9:16";
    const dewatermark=$("edit-dewatermark")?.checked !== false;
    const rawMatDur=$("edit-target-dur")?.value?.trim();
    const target_duration_s=rawMatDur ? Number(rawMatDur) : null;
    if(target_duration_s!==null && (!Number.isFinite(target_duration_s) || target_duration_s<3 || target_duration_s>600)){
      throw Error("目标成片时长需在 3–600 秒（最长 10 分钟）之间");
    }
    const selected_segments=segItems.length ? collectSelectedSegments() : [];
    const hasUploadedOrSplit=files.length>0 || !!segBinId;
    if(!topic)throw Error("请输入剪辑主题");
    if(files.length && clipIds.length)throw Error("已选电影片段与上传素材请二选一：请取消上传文件，或清除已选片段");
    if(clipIds.length && clipIds.length<2)throw Error("自动剪辑至少需要选择 2 段电影片段");
    if(!hasUploadedOrSplit && !clipIds.length && !commons)throw Error("上传素材、搜索拆镜导入、选择电影片段或启用 Wikimedia");
    if(hasUploadedOrSplit && !own)throw Error("请先确认有权使用这些素材");
    let media_bin="";
    if(files.length){
      media_bin=await ensureMediaBin(files, "edit-status");
    }else if(segBinId){
      media_bin=segBinId;
    }
    updateProgressUI("edit",{active:true,pct:8,elapsed_s:0,eta_s:16,detail:"正在提交自动剪辑任务…"},"AI 自动剪辑导出中");
    const r=await api("/api/materials",{method:"POST",data:{topic,media_bin,own,commons:(clipIds.length||selected_segments.length)?false:commons,planner:$("planner").value,
      aspect, selected_segments, dewatermark, target_duration_s,
      references:refs, style_route:$("edit-route").value, style_notes:$("notes").value,...crawlerPayload}});
    matTask=r.task_id;
    history.replaceState(null,"","/materials?task="+r.task_id);
    saveWorkspaceNow();
    await watchEdit(r.task_id);
  }catch(err){status("edit-status",err.message,true);updateProgressUI("edit",null);}
  finally{editBusy=false;$("edit-start").disabled=false;}
};
if(editMode && q.get("task")){matTask=q.get("task"); watchEdit(q.get("task")).catch(err=>status("edit-status",err.message,true));}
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

let guardTimer=0;
async function refreshGuard(){
  const node=$("novel-guard-status");
  if(!node) return;
  try{
    const g=await api("/api/crawler/guard/status");
    const labels={ok:"正常",starting:"启动中",checking:"巡检中",remediating:"自动整改中",degraded:"部分书源异常，已自动切换"};
    const stateName=g.checking?"checking":(g.status||"starting");
    const sourceRows=Object.values(g.sources||{});
    const okCount=sourceRows.filter(row=>row&&row.ok).length, total=sourceRows.length;
    let text=`反爬巡检：${labels[stateName]||stateName}`;
    if(g.last_check){
      try{text+=` · 上次 ${new Date(g.last_check*1000).toLocaleTimeString("zh-CN",{hour12:false,hour:"2-digit",minute:"2-digit"})}`;}catch(_){}
    }
    if(total) text+=` · 探针 ${okCount}/${total} 正常`;
    const rem=g.last_remediation;
    if(rem&&rem.actions&&rem.actions.length) text+=` · 最近整改：${rem.actions[0]}`;
    if(g.last_error) text+=` · ${g.last_error}`;
    node.textContent=text;
    node.classList.toggle("crawl-warning",stateName==="degraded"||!!g.last_error);
    node.title=rem?("整改动作："+(rem.actions||[]).join("；")):"启动与每 30 分钟自动巡检小说书源与 go-novel-dl 版本；失效时自动升级/重启/隔离书源。";
  }catch(err){
    node.textContent="反爬巡检：状态接口暂不可用，将在稍后重试";
  }
  clearTimeout(guardTimer);
  guardTimer=setTimeout(refreshGuard,30000);
}
if($("novel-guard-check")) $("novel-guard-check").addEventListener("click",async()=>{
  const button=$("novel-guard-check"); if(!button) return;
  button.disabled=true; const old=button.textContent; button.textContent="巡检中…";
  try{
    await api("/api/crawler/guard/check",{method:"POST",data:{}});
    status("novel-guard-status","反爬巡检：正在检查书源策略与爬虫版本…");
    clearTimeout(guardTimer); guardTimer=setTimeout(refreshGuard,1500);
  }catch(err){
    status("novel-guard-status","反爬巡检启动失败："+err.message,true);
  }finally{setTimeout(()=>{button.disabled=false;button.textContent=old;},2500);}
});
refreshGuard();
updateStoryCount();

function syncDurChips(inputId){
  const val=($(inputId)?.value || "").trim();
  document.querySelectorAll(`.dur-chip[data-dur-target="${inputId}"]`).forEach(btn=>{
    btn.classList.toggle("active", btn.dataset.dur===val);
  });
}
document.querySelectorAll(".dur-chip").forEach(btn=>{
  btn.addEventListener("click",()=>{
    const inp=$(btn.dataset.durTarget); if(!inp) return;
    inp.value=btn.dataset.dur;
    syncDurChips(btn.dataset.durTarget);
    scheduleSaveWorkspace();
  });
});
for(const id of ["novel-target-dur","edit-target-dur"]){
  if($(id)) $(id).addEventListener("input",()=>{syncDurChips(id); scheduleSaveWorkspace();});
}
updateRefQuotaBadge();
if (!(!editMode && q.get("task"))) {
  let old=[];
  try {
    const raw=localStorage.getItem(REFS_KEY) || (!editMode ? (localStorage.getItem(LEGACY_REFS_KEY) || sessionStorage.getItem("storyvision-references")) : null);
    old=JSON.parse(raw || "[]");
  } catch(_){}
  for(const ref of old.slice(0,4))loadRef(ref.id,ref.role).catch(e=>status("ref-status",e.message,true));
}

// ComfyUI 工作流预设联动与工作流 JSON 导入
if($("workflow-preset")){
  $("workflow-preset").addEventListener("change",()=>{
    const map={none:["vlm_continuity_lock"],cinema_film:["vlm_continuity_lock","film_grain"],anime_cel:["vlm_continuity_lock","edge_sharpen"],noir_suspense:["vlm_continuity_lock"],portrait_detail:["vlm_continuity_lock","edge_sharpen"]};
    if(map[$("workflow-preset").value]) applyVisualPatches(map[$("workflow-preset").value]);
    scheduleSaveWorkspace();
  });
}
if($("visual-patches")) $("visual-patches").addEventListener("change", scheduleSaveWorkspace);
if($("workflow-import-btn") && $("workflow-import-file")){
  $("workflow-import-btn").onclick=()=>$("workflow-import-file").click();
  $("workflow-import-file").onchange=async()=>{
    const file=$("workflow-import-file").files?.[0]; if(!file) return;
    try{
      const raw=JSON.parse(await file.text());
      const cfg=await api("/api/workflow/import",{method:"POST",data:raw});
      setMode(cfg.mode||"novel");
      if($("route")) $("route").value=cfg.style_route||"auto";
      if($("quality")) $("quality").value=cfg.quality||"standard";
      if($("profile")) $("profile").value=cfg.profile||"1080p";
      if($("workflow-preset")) $("workflow-preset").value=cfg.workflow_preset||"none";
      applyVisualPatches(cfg.visual_patches||[]);
      if(cfg.brief && $("brief")){$("brief").value=cfg.brief; briefUserEdited=true;}
      if(cfg.notes && $("notes")) $("notes").value=cfg.notes;
      status("novel-status","已导入工作流 JSON 模板，参数与视觉补丁已应用到表单。",false);
      scheduleSaveWorkspace();
    }catch(err){status("novel-status","导入工作流失败："+err.message,true);}
    finally{$("workflow-import-file").value="";}
  };
}
api("/api/workflow/comfy").then(info=>{
  const node=$("comfy-bridge-status"); if(!node || !info) return;
  const br=info.comfyui_bridge||{};
  const apiInfo=info.comfy_api||{};
  const vInfo=br.version ? ` v${br.version}` : "";
  const nInfo=br.total_nodes ? ` · ${br.total_nodes} 节点` : "";
  const apiText=apiInfo.reachable
    ? ` · 实时 API 在线（${(apiInfo.checkpoints||[]).length} 底模 / ${(apiInfo.loras||[]).length} LoRA 补丁）`
    : " · 实时 API 未启动（8188 离线，关键帧默认走 Tela + pi‑H3 1.5）";
  const kfSel=$("keyframe-backend");
  if(kfSel && !apiInfo.reachable && !task){
    kfSel.value="tela";
  }
  node.textContent=br.available
    ? `内建视觉补丁与 2.5D 运镜就绪 · 已连本地 ComfyUI${vInfo}${nInfo}${apiText} · 主渲染保持 Tela + pi‑H3 1.5`
    : `内建视觉理解、2.5D 加速与后处理补丁就绪${apiText}（支持工作流 JSON 导入导出 · 主渲染保持 Tela + pi‑H3 1.5）`;
}).catch(()=>{});

// 绑定跨页持久化监听（小说生视频 ↔ AI 自动剪辑无缝切换不丢草稿和进度）
for(const id of ["title","prompt","notes","route","quality","profile","novel-aspect","render-mode","keyframe-backend","topic","edit-route","planner","edit-aspect","edit-dewatermark","own","commons"]){
  if($(id)){
    $(id).addEventListener("input", scheduleSaveWorkspace);
    $(id).addEventListener("change", scheduleSaveWorkspace);
  }
}
document.querySelectorAll('input[name="novel-audio-mode"],input[name="edit-audio-mode"]').forEach(el=>el.addEventListener("change", scheduleSaveWorkspace));
window.addEventListener("pagehide", saveWorkspaceNow);
document.querySelectorAll("header nav a, aside.side a.side-link").forEach(a=>a.addEventListener("click", saveWorkspaceNow));

// 自动恢复上次离开本工作区前的草稿与活跃任务进度
(function restoreWorkspace(){
  try{
    if(!editMode && !q.get("task")){
      const saved=JSON.parse(localStorage.getItem(WS_NOVEL_KEY)||"null");
      if(!saved) return;
      if(saved.taskId){
        history.replaceState(null,"","/?task="+saved.taskId);
        loadStudioTask(saved.taskId).catch(()=>{
          // 若任务已被删除则降级恢复表单草稿
          if(saved.title && $("title")) $("title").value=saved.title;
          if(saved.story && $("story")) $("story").value=saved.story;
          if(saved.brief && $("brief")){$("brief").value=saved.brief; briefUserEdited=!!saved.briefUserEdited;}
          if(saved.prompt && $("prompt")) $("prompt").value=saved.prompt;
          if(saved.notes && $("notes")) $("notes").value=saved.notes;
          if(saved.route && $("route")) $("route").value=saved.route;
          if(saved.quality && $("quality")) $("quality").value=saved.quality;
          if(saved.profile && $("profile")) $("profile").value=saved.profile;
          if(saved.aspect && $("novel-aspect")) $("novel-aspect").value=saved.aspect;
          if(saved.render_mode && $("render-mode")) $("render-mode").value=saved.render_mode;
          if(saved.keyframe_backend && $("keyframe-backend")) $("keyframe-backend").value=saved.keyframe_backend;
          if(saved.workflow_preset && $("workflow-preset")) $("workflow-preset").value=saved.workflow_preset;
          if(Array.isArray(saved.visual_patches)) applyVisualPatches(saved.visual_patches);
          setMode(saved.mode||"novel");
          updateStoryCount();
        });
        return;
      }
      if(saved.title && $("title")) $("title").value=saved.title;
      if(saved.story && $("story")) $("story").value=saved.story;
      if(saved.brief && $("brief")){$("brief").value=saved.brief; briefUserEdited=!!saved.briefUserEdited;}
      if(saved.prompt && $("prompt")) $("prompt").value=saved.prompt;
      if(saved.notes && $("notes")) $("notes").value=saved.notes;
      if(saved.route && $("route")) $("route").value=saved.route;
      if(saved.quality && $("quality")) $("quality").value=saved.quality;
      if(saved.profile && $("profile")) $("profile").value=saved.profile;
      if(saved.aspect && $("novel-aspect")) $("novel-aspect").value=saved.aspect;
      if(saved.render_mode && $("render-mode")) $("render-mode").value=saved.render_mode;
      if(saved.keyframe_backend && $("keyframe-backend")) $("keyframe-backend").value=saved.keyframe_backend;
      if(saved.workflow_preset && $("workflow-preset")) $("workflow-preset").value=saved.workflow_preset;
      if(saved.target_duration_s && $("novel-target-dur")){$("novel-target-dur").value=saved.target_duration_s; syncDurChips("novel-target-dur");}
      if(Array.isArray(saved.visual_patches)) applyVisualPatches(saved.visual_patches);
      if(saved.audio_mode){
        const r=document.querySelector(`input[name="novel-audio-mode"][value="${saved.audio_mode}"]`);
        if(r) r.checked=true;
      }
      setMode(saved.mode||"novel");
      updateStoryCount();
    }else if(editMode){
      const saved=JSON.parse(localStorage.getItem(WS_MAT_KEY)||"null");
      if(!saved) return;
      if(saved.topic && $("topic")) $("topic").value=saved.topic;
      if(saved.route && $("edit-route")) $("edit-route").value=saved.route;
      if(saved.planner && $("planner")) $("planner").value=saved.planner;
      if(saved.aspect && $("edit-aspect")) $("edit-aspect").value=saved.aspect;
      if(saved.target_duration_s && $("edit-target-dur")){$("edit-target-dur").value=saved.target_duration_s; syncDurChips("edit-target-dur");}
      if($("edit-dewatermark") && typeof saved.dewatermark==="boolean") $("edit-dewatermark").checked=saved.dewatermark;
      if($("own") && typeof saved.own==="boolean") $("own").checked=saved.own;
      if($("commons") && typeof saved.commons==="boolean") $("commons").checked=saved.commons;
      if(saved.notes && $("notes")) $("notes").value=saved.notes;
      if(saved.subtitle_text && $("edit-subtitle-text")){
        $("edit-subtitle-text").value=saved.subtitle_text;
        subtitleUserEdited=!!saved.subtitleUserEdited;
      }
      if(saved.segBinId) segBinId=saved.segBinId;
      if(Array.isArray(saved.platformShots) && saved.platformShots.length){
        platformShots=saved.platformShots; renderPlatformShots();
      }
      if(Array.isArray(saved.segItems) && saved.segItems.length){
        segItems=saved.segItems; renderSegments();
      }
      if(saved.audio_mode){
        const r=document.querySelector(`input[name="edit-audio-mode"][value="${saved.audio_mode}"]`);
        if(r) r.checked=true;
      }
      if(!q.get("task") && saved.matTaskId){
        matTask=saved.matTaskId;
        history.replaceState(null,"","/materials?task="+saved.matTaskId);
        watchEdit(saved.matTaskId).catch(()=>{});
      }
    }
  }catch(_){}
})();

"use strict";
const $=id=>document.getElementById(id);
let current=new URL(location.href).searchParams.get("task") || "";
let searchGeneration=0;
let timer, signature="", requestToken="", requestBody="", lastData=null, assetPage=1;
const PAGE_SIZE=24;
const files=(t,p)=>"/api/tasks/"+encodeURIComponent(t)+"/file/"+p.split("/").map(encodeURIComponent).join("/");
const labels={queued:"排队",running:"制作中",paused:"暂停",canceled:"已取消",done:"已导出",qc_failed:"未通过技术质检",failed:"失败",
  plan:"分镜",keyframes:"人物、场景及关键帧",clips:"真实动态镜头",export:"剪辑与验收",complete:"完成",
  character:"人物",scene:"场景",prop:"道具",keyframe:"关键帧",clip:"镜头",reference:"参考片",
  ready:"可用",pending:"待处理",reference_video:"参考视频",reference_image:"参考图片",
  source_image:"导入图片",source_video:"导入视频",music:"项目配乐"};
const wait=ms=>new Promise(r=>setTimeout(r,ms));
async function api(url,options){
  const r=await fetch(url,options);
  const body=await r.json();
  if(!r.ok)throw Error(typeof body.detail==="string"?body.detail:JSON.stringify(body.detail||body.error));
  return body;
}
function post(url,data){return api(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});}
function node(tag,txt){const e=document.createElement(tag);if(txt)e.textContent=txt;return e;}
async function refreshHistory(){
  const rows=await api("/api/production");
  $("history").replaceChildren(new Option("选择项目",""),...rows.map(r=>new Option(r.title+" · "+(labels[r.status]||r.status),r.task_id)));
  $("history").value=current;
}
function draw(data){
  lastData=data;
  $("job").hidden=false;
  $("job-title").textContent=data.title;
  $("status").textContent=[labels[data.status],labels[data.phase],data.desired!=="run" && data.status==="running" ? "当前阶段结束后生效" : "",
    data.error,data.failures?.length? "保留的失败记录："+data.failures.length:""].filter(Boolean).join(" · ");
  const terminal=["done","qc_failed","canceled"].includes(data.status);
  $("pause").hidden=terminal||data.status==="paused"||data.status==="failed"||data.desired!=="run";
  $("resume").hidden=terminal||(!["paused","failed"].includes(data.status)&&data.desired==="run");
  $("cancel").hidden=terminal||data.desired==="cancel";
  const final=data.final? files(data.task_id,data.final):"";
  if(final!==($("movie").getAttribute("src")||"")){
    if(final)$("movie").src=final;else $("movie").removeAttribute("src");
  }
  $("download").hidden=!final;
  if(final){$("download").href=final;$("download").download="";}
  if($("btn-res-trace"))$("btn-res-trace").hidden=!data.task_id;
  if($("btn-qc-full"))$("btn-qc-full").hidden=!final;
  $("handoff").hidden=!data.handoff;
  if(data.handoff)$("handoff").href="/api/studio/"+encodeURIComponent(data.task_id)+"/edit-handoff";
  $("sidebar-status").textContent=(labels[data.status]||data.status)+" · "+data.title;
  $("planned-assets").textContent=data.planned_assets ? "必要资产："+data.planned_assets+" 项（不含导入文件）":"正在规划必要资产";
  $("shot-plan").replaceChildren(...(data.shots||[]).map(s=>node("li",s.id+" · "+s.seconds+" 秒 · "+(s.text||""))));
  $("asset-music").textContent=data.music?"当前项目配乐："+data.music.name:"";
  const selected=$("asset-filter").value;
  const kw=($("asset-search")?.value||"").trim().toLowerCase();
  const counts={total:data.assets.length,character:0,scene:0,prop:0,keyframe:0,clip:0,ref:0,src:0};
  for(const a of data.assets){
    if(a.origin==="reference_only") counts.ref++;
    else if(a.origin!=="generated_asset") counts.src++;
    if(counts[a.kind]!==undefined) counts[a.kind]++;
  }
  if($("asset-stats")){
    $("asset-stats").textContent=`总资产 ${counts.total} 项（人物 ${counts.character} · 场景 ${counts.scene} · 道具 ${counts.prop} · 关键帧 ${counts.keyframe} · 动态镜头 ${counts.clip} · 导入生产素材 ${counts.src} · 视觉参考 ${counts.ref}）`;
  }
  const shownAll=data.assets.filter(a=>{
    if(selected && (selected==="import"?a.origin==="generated_asset":a.kind!==selected)) return false;
    if(kw && !(String(a.name||"").toLowerCase().includes(kw)||String(a.id||"").toLowerCase().includes(kw))) return false;
    return true;
  });
  const totalPages=Math.max(1,Math.ceil(shownAll.length/PAGE_SIZE));
  if(assetPage>totalPages) assetPage=totalPages;
  const shown=shownAll.slice((assetPage-1)*PAGE_SIZE, assetPage*PAGE_SIZE);
  if($("asset-pager")){
    if(totalPages>1){
      const prev=node("button","上一页");prev.type="button";prev.disabled=assetPage<=1;prev.onclick=()=>{assetPage--;draw(lastData);};
      const next=node("button","下一页");next.type="button";next.disabled=assetPage>=totalPages;next.onclick=()=>{assetPage++;draw(lastData);};
      $("asset-pager").replaceChildren(prev,node("span",`第 ${assetPage} / ${totalPages} 页（共 ${shownAll.length} 项）`),next);
    }else{$("asset-pager").replaceChildren();}
  }
  const sig=JSON.stringify([data.task_id,data.status,assetPage,shown,data.image_qc,data.input_qc]);
  if(signature!==sig){
    signature=sig;
    $("assets").replaceChildren(...shown.map(a=>{
      const li=node("li");
      li.append(node("b",(labels[a.kind]||a.kind)+" · "+a.name),node("p",(a.origin==="reference_only"?"仅供分析":labels[a.status]||a.status)+(a.renderer?" · "+a.renderer:"")));
      if(a.url||a.file){
        const asVideo=["clip","source_video","reference_video"].includes(a.kind);
        const tag=asVideo?"video":a.kind==="music"?"audio":"img";
        const media=node(tag);
        media.src=a.url||files(data.task_id,a.file);
        if(tag!=="img"){media.preload="metadata";media.controls=true;media.playsInline=true;}
        else {
          media.alt=a.name;media.loading="lazy";
          const zoom=node("button","放大");zoom.type="button";
          zoom.onclick=()=>{
            const image=node("img");image.src=media.src;image.alt=a.name;
            $("asset-preview-content").replaceChildren(image);$("asset-preview").showModal();
          };
          li.append(zoom);
        }
        li.append(media);
      }
      const sid=a.id.split(":")[1];
      const qc=(a.kind==="keyframe" && data.image_qc?.[sid]) || data.input_qc?.[a.file];
      if(qc)li.append(node("p","图像技术质检："+qc.detail));
      if(a.file && ["clip","keyframe"].includes(a.kind) && ["done","qc_failed","failed","paused"].includes(data.status)){
        const button=node("button","重生成此项");button.type="button";
        button.onclick=async()=>{
          button.disabled=true;
          try {await post("/api/production/"+data.task_id+"/retake/"+a.kind+"/"+encodeURIComponent(sid),{});await watch(data.task_id);}
          catch(e){$("status").textContent=e.message;button.disabled=false;}
        };
        li.append(button);
      }
      if(a.depends_on.length)li.append(node("small","依赖："+a.depends_on.join("、")));
      return li;
    }));
  }
}
async function watch(id){
  clearTimeout(timer);
  if(!id)return;
  try{
    const r=await api("/api/production/"+encodeURIComponent(id));
    if(id!==current)return;
    draw(r);
    if(["queued","running"].includes(r.status))timer=setTimeout(()=>watch(id),1800);
  }catch(e){
    if(id===current){$("job").hidden=false;$("status").textContent=e.message;}
  }
}
function openTask(id){
  $("prompt-result").textContent="";
  $("prompt-shot").value="";
  $("prompt-frame").value="0";
  $("prompt-stop").value="";
  searchGeneration++;
  $("public-results").replaceChildren();
  current=id;
  const u=new URL(location.href);
  if(id)u.searchParams.set("task",id);else u.searchParams.delete("task");
  history.replaceState(null,"",u);
  if(id)watch(id);else {$("job").hidden=true;clearTimeout(timer);}
}
async function newDraft(selected){
  if(!selected.length)return "";
  const id=(await post("/api/production/drafts",{})).draft_id;
  for(const [role,file] of selected){
    $("upload-status").textContent="项目导入："+file.name;
    const query=new URLSearchParams({role,name:file.name});
    await api("/api/production/drafts/"+id+"/media?"+query,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
  }
  return id;
}
$("create").addEventListener("submit",async event=>{
  event.preventDefault();$("submit").disabled=true;
  try{
    const form={title:$("title").value,concept:$("concept").value,brief:$("brief").value,seconds:Number($("seconds").value),
      profile:$("profile").value,keyframe_backend:$("keyframe-backend").value,style:$("style").value,aspect:$("aspect").value,sound:$("sound").value,palette_guide:$("palette-guide").checked,
      native_hd:Boolean($("native-hd")?.checked),visual_quality_style:$("vq-style")?.value||"auto",
      input_kind:$("input-kind").value,cinematography:$("cinematography").value,reference_role:$("reference-role").value,
      asset_cap:$("asset-cap").value?Number($("asset-cap").value):null};
    const list=[...Array.from($("references").files,f=>["reference_video",f]),
      ...Array.from($("reference-images").files,f=>["reference_image",f]),
      ...Array.from($("source-media").files,f=>[/\.(png|jpe?g)$/i.test(f.name)?"source_image":"source_video",f]),
      ...Array.from($("music").files,f=>["music",f])];
    const sig=JSON.stringify([form,list.map(([role,f])=>[role,f.name,f.size,f.lastModified])]);
    if(sig!==requestBody){
      form.draft_id=await newDraft(list);
      requestToken=JSON.stringify({...form,request_id:crypto.randomUUID().replaceAll("-","")});
      requestBody=sig;
    }
    const out=await api("/api/production",{method:"POST",headers:{"Content-Type":"application/json"},body:requestToken});
    openTask(out.task_id);
    await refreshHistory();
    $("upload-status").textContent="制作已提交；关闭页面不停止任务。";
    requestBody="";
  }catch(e){$("upload-status").textContent=e.message;}
  finally{$("submit").disabled=false;}
});
for(const action of ["pause","resume","cancel"]){
  $(action).onclick=async()=>{
    try{if(current)await post("/api/production/"+encodeURIComponent(current)+"/"+action,{});watch(current);}
    catch(e){$("status").textContent=e.message;}
  };
}
$("history").onchange=()=>openTask($("history").value);
$("asset-filter").onchange=()=>{assetPage=1;if(lastData?.task_id===current)draw(lastData);};
if($("asset-search"))$("asset-search").oninput=()=>{assetPage=1;if(lastData?.task_id===current)draw(lastData);};
if($("btn-res-trace"))$("btn-res-trace").onclick=async()=>{
  if(!current)return;
  const out=$("trace-output");out.hidden=false;out.textContent="正在读取全链路分辨率追踪…";
  try{const r=await api("/api/visual-quality/resolution-trace/"+encodeURIComponent(current));out.textContent=JSON.stringify(r,null,2);}
  catch(e){out.textContent="读取失败："+e.message;}
};
if($("btn-qc-full"))$("btn-qc-full").onclick=async()=>{
  if(!current||!lastData?.final)return;
  const out=$("trace-output");out.hidden=false;out.textContent="正在执行成片质量评估…";
  try{
    const r=await api("/api/visual-quality/resolution-trace/"+encodeURIComponent(current));
    const lastStage=(r.stages||[]).slice(-1)[0];
    if(lastStage?.path){
      const q=await post("/api/visual-quality/evaluate-full",{video_path:lastStage.path});
      out.textContent=JSON.stringify(q,null,2);
    }else{out.textContent=JSON.stringify(r,null,2);}
  }catch(e){out.textContent="评估失败："+e.message;}
};
$("close-preview").onclick=()=>$("asset-preview").close();
$("input-kind").onchange=()=>{$("concept").required=$("input-kind").value!=="media";};
$("music").onchange=()=>{if($("music").files.length)$("sound").value="uploaded";};
$("new-project").onclick=()=>{
  openTask("");$("history").value="";$("create").reset();$("concept").required=true;
  for(const id of ["references","reference-images","music"]){$(id).value="";}
  $("sidebar-status").textContent="新项目";$("upload-status").textContent="";
  requestBody="";$("title").focus();
};
function localSearch(query, kind, message=""){
  const box=$("public-results");
  box.replaceChildren(...(message?[node("li",message)]:[]));
  const term=query.trim().toLowerCase();
  const matches=lastData?.task_id===current
    ? lastData.assets.filter(a=>["reference_"+kind,"source_"+kind].includes(a.kind)
      && a.url && a.name.toLowerCase().includes(term))
    : [];
  if(!matches.length)box.append(node("li","当前项目没有匹配的已导入素材；可在下方上传本地参考。"));
  for(const a of matches){
    const link=node("a",a.name);link.href=a.url;link.target="_blank";link.rel="noopener noreferrer";
    const li=node("li");li.append(link,node("small"," · 已导入当前项目"));box.append(li);
  }
}
$("local-search").onclick=()=>{
  searchGeneration++;
  localSearch($("public-query").value,$("public-kind").value);
};
$("public-search").onclick=async()=>{
  const generation=++searchGeneration;
  const query=$("public-query").value,kind=$("public-kind").value;
  const box=$("public-results");
  box.replaceChildren(node("li","检索中…"));
  try{
    const q=new URLSearchParams({q:query,kind});
    const result=await api("/api/production-public-references?"+q);
    if(generation!==searchGeneration)return;
    box.replaceChildren(...result.items.map(a=>{
      const li=node("li");
      const u=new URL(a.page);
      if(u.protocol==="https:"&&!u.username&&!u.password&&(result.provider==="openverse"||u.hostname==="commons.wikimedia.org")){
        const link=node("a",a.title);link.href=u.href;link.target="_blank";link.rel="noopener noreferrer";li.append(link);
      } else li.append(node("span",a.title));
      li.append(node("small"," · "+a.license+(a.author?" · "+a.author:"")));return li;
    }));
    if(result.fallback)box.prepend(node("li","Commons 未返回可用图片；以下为 Openverse 图片索引。使用前请在原始来源页核对授权。"));
    if(!result.items.length)box.append(node("li","未找到可用结果；可直接导入本地参考。"));
  }catch(e){if(generation===searchGeneration)localSearch(query,kind,e.message);}
};
refreshHistory().catch(e=>$("upload-status").textContent=e.message);
watch(current);

$("prompt-load").onclick=async()=>{
  const id=current,result=$("prompt-result");
  if(!id)return;
  const q=new URLSearchParams({shot_id:$("prompt-shot").value.trim(),frame:$("prompt-frame").value||"0"});
  if($("prompt-stop").value)q.set("stop",$("prompt-stop").value);
  result.textContent="读取中…";
  try {
    const data=await api("/api/production/"+encodeURIComponent(id)+"/prompt-context?"+q);
    if(id===current)result.textContent=JSON.stringify(data,null,2);
  } catch(e) {if(id===current)result.textContent=e.message;}
};

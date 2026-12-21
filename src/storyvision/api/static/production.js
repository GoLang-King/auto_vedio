"use strict";
const $=id=>document.getElementById(id);
let current=new URL(location.href).searchParams.get("task") || "";
let timer, signature="", requestToken="", requestBody="";
const files=(t,p)=>"/api/tasks/"+encodeURIComponent(t)+"/file/"+p.split("/").map(encodeURIComponent).join("/");
const labels={queued:"排队",running:"制作中",paused:"暂停",canceled:"已取消",done:"已导出",qc_failed:"未通过技术质检",failed:"失败",
  plan:"分镜",keyframes:"人物、场景及关键帧",clips:"真实动态镜头",export:"剪辑与验收",complete:"完成",
  character:"人物",scene:"场景",prop:"道具",keyframe:"关键帧",clip:"镜头",reference:"参考片",
  ready:"已生成",pending:"待处理"};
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
  $("handoff").hidden=!data.handoff;
  if(data.handoff)$("handoff").href="/api/studio/"+encodeURIComponent(data.task_id)+"/edit-handoff";
  const sig=JSON.stringify([data.task_id,data.assets]);
  if(signature!==sig){
    signature=sig;
    $("assets").replaceChildren(...data.assets.map(a=>{
      const li=node("li");
      li.append(node("b",(labels[a.kind]||a.kind)+" · "+a.name),node("p",(a.origin==="reference_only"?"仅供分析":labels[a.status]||a.status)+(a.renderer?" · "+a.renderer:"")));
      if(a.file){
        const media=node(a.kind==="clip"?"video":"img");
        media.src=files(data.task_id,a.file);
        if(a.kind==="clip"){media.preload="metadata";media.controls=true;media.playsInline=true;}
        else {media.alt=a.name;media.loading="lazy";}
        li.append(media);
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
  current=id;
  const u=new URL(location.href);
  if(id)u.searchParams.set("task",id);else u.searchParams.delete("task");
  history.replaceState(null,"",u);
  if(id)watch(id);else {$("job").hidden=true;clearTimeout(timer);}
}
async function addRefs(all){
  if(all.length>4)throw Error("一次最多 4 个参考片");
  const ids=[];
  for(const file of all){
    $("upload-status").textContent="本地分析："+file.name;
    const r=await api("/api/references?vision=false",{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
    let ready=false;
    for(let i=0;i<150;i++){
      const state=await api("/api/references/"+encodeURIComponent(r.reference_id));
      if(state.status==="failed")throw Error(state.error||"参考分析失败");
      if(state.status==="done"){ready=true;break;}
      await wait(1200);
    }
    if(!ready)throw Error("参考分析未在 180 秒内结束");
    ids.push(r.reference_id);
  }
  return ids;
}
$("create").addEventListener("submit",async event=>{
  event.preventDefault();$("submit").disabled=true;
  try{
    const form={title:$("title").value,concept:$("concept").value,brief:$("brief").value,seconds:Number($("seconds").value),
      style:$("style").value,aspect:$("aspect").value,sound:$("sound").value,palette_guide:$("palette-guide").checked};
    const list=[...$("references").files];
    const sig=JSON.stringify([form,list.map(f=>[f.name,f.size,f.lastModified])]);
    if(sig!==requestBody){
      form.reference_ids=await addRefs(list);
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
refreshHistory().catch(e=>$("upload-status").textContent=e.message);
watch(current);

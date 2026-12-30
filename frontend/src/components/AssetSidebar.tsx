import React,{useEffect,useRef,useState} from "react";
import {HttpError,req} from "../api/client";
import {action,Asset,base,ensureProject,isCurrent} from "../api/workbench";
import {useWorkbenchStore} from "../store/useWorkbenchStore";
import type {PromptTimelineData} from "../types/studio";
interface Props{tasks:Array<Record<string,unknown>>;onSelectHistoryTask:(id:string)=>void}
type Card=Record<string,any>;
const css="rounded border border-studio-border bg-studio-bg p-2 text-xs w-full";
const btn="rounded border border-studio-border bg-studio-elevated px-2 py-1 text-xs disabled:opacity-40";
const options:Record<string,string[][]>={image:[["openverse_images","Openverse"],["wikimedia_images","Wikimedia"]],video:[["wikimedia_videos","Wikimedia"]],reference:[["bilibili","B站"],["douyin","抖音"]],music:[["openverse_audio","开放音乐"],["wikimedia_audio","Wikimedia"],["netease","网易云"],["qq","QQ音乐"],["soda","汽水音乐"],["bilibili","B站"]]};
const proxyMedia=(url?:string,platform?:string)=>{
 if(!url)return "";
 const raw=String(url).trim();
 if(!raw || raw.startsWith("/") || raw.startsWith("blob:") || raw.startsWith("data:"))return raw;
 const needProxy=/(hdslb\.com|bilibili\.com|bilivideo\.|douyinvod\.com|douyinpic\.com|byteimg\.com|snssdk\.com|zjcdn\.com|ibytedtos\.com)/i.test(raw);
 if(!needProxy)return raw;
 const plat=platform || (/hdslb|bili/i.test(raw)?"bilibili":"douyin");
 return `/api/media/proxy?url=${encodeURIComponent(raw)}&platform=${encodeURIComponent(plat)}`;
};
export const AssetSidebar:React.FC<Props>=()=>{
 const s=useWorkbenchStore();
 const [tab,setTab]=useState("materials"),[kind,setKind]=useState("image"),[query,setQuery]=useState("");
 const [sources,setSources]=useState<string[]>(["openverse_images","wikimedia_images"]);
 const [items,setItems]=useState<Card[]>([]),[library,setLibrary]=useState<Asset[]>([]),[history,setHistory]=useState<Card[]>([]);
 const [error,setError]=useState(""),[searching,setSearching]=useState(false),[busy,setBusy]=useState(false);
 const [rights,setRights]=useState(false),[purpose,setPurpose]=useState("style"),[target,setTarget]=useState("project");
 const [musicLibrary,setMusicLibrary]=useState<Card[]>([]);
 const [preview,setPreview]=useState<Card|null>(null),[attempts,setAttempts]=useState("");
 const [refs,setRefs]=useState<Card[]>([]),[dimensions,setDimensions]=useState(["color","rhythm"]),[report,setReport]=useState<Card|null>(null),[notes,setNotes]=useState("");
 const seq=useRef(0),abort=useRef<AbortController>();
 const historySeq=useRef(0);
 useEffect(()=>()=>{historySeq.current++;},[]);
 const type=tab==="reference"?"reference":tab==="music"?"music":kind;
 const refresh=async(pid:string)=>{
  const [a,r]=await Promise.all([req<Asset[]>(`${base(pid)}/assets`),req<{references:Card[]}>(`${base(pid)}/references`)]);
  if(isCurrent(pid)){setLibrary(a);setRefs(r.references || []);}
 };
 useEffect(()=>{seq.current++;abort.current?.abort();setItems([]);setPreview(null);setError("");setAttempts("");setSearching(false);return()=>{seq.current++;abort.current?.abort();};},[type,s.activeProjectId,sources.join(",")]);
 useEffect(()=>{if(s.activeProjectId)refresh(s.activeProjectId).catch(()=>{});else{setLibrary([]);setRefs([]);}},[s.activeProjectId]);
 useEffect(()=>{req<Card[]>(`/api/workbench/projects?workbench=${s.activeWorkbench}`).then(h=>setHistory(Array.isArray(h)?h:[])).catch(()=>{});},[s.activeWorkbench,s.activeProjectId,tab]);
 const changeTab=(t:string)=>{setTab(t);const ty=t==="reference"?"reference":t==="music"?"music":kind;setSources(options[ty]?.slice(0,ty==="image"?2:1).map(o=>o[0]) || []);};
 const search=async(e:React.FormEvent)=>{
  e.preventDefault();if(!query.trim()||!sources.length){setError("请输入关键词并至少选择一个来源");return;}
  abort.current?.abort();const controller=new AbortController();abort.current=controller;const ticket=++seq.current;
  setSearching(true);setError("");setItems([]);setAttempts("");
  try{
   let data:Card={};let found:Card[]=[];
   if(type==="reference"){
    data=await req<Card>(`/api/crawler/references/search?q=${encodeURIComponent(query)}&${sources.map(v=>`sources=${v}`).join("&")}`,{signal:controller.signal});found=data.results || [];
   }else{
    const open=sources.filter(v=>v.includes("verse") || v.startsWith("wikimedia"));
    const platform=sources.filter(v=>!open.includes(v));
    if(open.length){data=await req<Card>("/api/resilience/search",{method:"POST",signal:controller.signal,body:JSON.stringify({kind:type,query,limit:8,allowed_providers:open})});found=data.items || [];}
    if(platform.length){const more=await req<Card>(`/api/crawler/music/search?q=${encodeURIComponent(query)}&${platform.map(v=>`sources=${v}`).join("&")}`,{signal:controller.signal});found=[...found,...(more.results || [])];data.warnings=more.warnings;}
   }
   if(ticket!==seq.current)return;
   setItems(found);setAttempts(JSON.stringify(data.attempts || data.providers || data.sources || [],null,2));
   setError((data.warnings || []).join("；") || (!found.length?"所选来源没有返回有效结果。可更换关键词、来源或上传本地授权素材。":""));
  }catch(e){if(ticket===seq.current && !controller.signal.aborted)setError(String(e));}finally{if(ticket===seq.current)setSearching(false);}
 };
 const guarded=async(fn:(pid:string)=>Promise<void>)=>{
  setBusy(true);setError("");try{const pid=await ensureProject();await fn(pid);if(isCurrent(pid))await refresh(pid);}catch(e){setError(String(e));}finally{setBusy(false);}
 };
 const adopt=async(card:Card)=>guarded(async pid=>{
  if(!rights)throw new Error("请核对来源授权并勾选使用权确认");
  if(type==="reference"){
   const created=await req<{reference_id:string}>("/api/references/from-url",{method:"POST",body:JSON.stringify({url:card.url || card.page_url || card.reference_url,source:card.source || card.provider || "",title:card.title || "",stream_url:card.stream_url || "",stream_urls:card.stream_urls || [],vision:true})});
   await adoptReference(pid,created.reference_id);
  }else if(type==="music" && card.source && !String(card.provider || "").includes("verse") && !String(card.provider || "").includes("wikimedia")){
   const downloaded=await req<Card>("/api/crawler/music/download",{method:"POST",body:JSON.stringify(card)});
   const a=await req<Asset>(`${base(pid)}/adopt-music`,{method:"POST",body:JSON.stringify({music_id:downloaded.music_id,rights_confirmed:true})});
   await bind(pid,a.id,"music","project");
  }else{
   const a=await action(pid,"/adopt",{url:card.url,name:card.title || card.name,kind:type,license:card.license || "unknown",source:card.page_url || card.provider,creator:card.creator || "",page_url:card.page_url || "",license_url:card.license_url || "",rights_confirmed:true},j=>{if(isCurrent(pid))setError(`下载任务 ${j.status}`);});
   await bind(pid,a.id,type==="music"?"music":purpose,target);setError("");
  }
 });
 const bind=(pid:string,id:string,purpose:string,target:string)=>req(`${base(pid)}/assets/${id}/bind`,{method:"POST",body:JSON.stringify({purpose,target})});
 const adoptReference=async(pid:string,rid:string)=>{
  let detail:Card={status:"queued"};
  for(let i=0;i<400;i++){
   detail=await req<Card>(`/api/references/${rid}`);
   if(["done","failed","error"].includes(detail.status))break;
   if(isCurrent(pid))setError(`参考分析 ${detail.message || detail.status}`);
   await new Promise(r=>setTimeout(r,1800));
  }
  if(detail.status!=="done")throw new Error(detail.error || detail.message || "参考分析尚未完成");
  const existing=await req<{references:Card[]}>(`${base(pid)}/references`);
  await req(`${base(pid)}/references`,{method:"PUT",body:JSON.stringify({references:[...(existing.references || []).filter(r=>r.id!==rid),{id:rid,dimensions}].slice(-4)})});
  if(isCurrent(pid)){setReport({id:rid,...detail.analysis});setError("");}
 };
 const upload=async(file:File)=>guarded(async pid=>{
  const k=file.type.startsWith("audio/")?"music":file.type.startsWith("video/")?"video":"image";
  const a=await req<Asset>(`${base(pid)}/upload?kind=${k}&name=${encodeURIComponent(file.name)}`,{method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
  await bind(pid,a.id,tab==="reference"?"visual_reference":k==="music"?"music":purpose,target);
 });
 const analyze=async(a:Asset)=>guarded(async pid=>{
  const result=await action(pid,`/assets/${a.id}/analyze`,{vision:true});
  await adoptReference(pid,result.reference_id);
 });
 const removeReference=(id:string)=>guarded(async pid=>{await req(`${base(pid)}/references`,{method:"PUT",body:JSON.stringify({references:refs.filter(r=>r.id!==id)})});});
 const openHistory=async(id:string,title:string)=>{
  const ticket=++historySeq.current;
  const stillCurrent=()=>ticket===historySeq.current && useWorkbenchStore.getState().activeWorkbench===s.activeWorkbench;
  let timeline:PromptTimelineData|null=null;
  try{timeline=await req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(id)}`);}
  catch(e){if(!(e instanceof HttpError && e.status===404)){if(stillCurrent())setError(String(e));return;}}
  if(!stillCurrent())return;
  s.setActiveProjectId(id);s.setPromptTimeline(timeline);s.setSelectedShotId(timeline?.state.shots[0]?.shot_id || "");
  s.setSelectedFrame(0);s.setField("previewUrl","");s.setField("projectTitle",title);
  if(s.activeWorkbench==="materials")s.setField("materialTopic",title);
  setError("");s.setField("statusBanner",timeline?`已打开 ${id}`:`已打开 ${id} · 尚无时间轴，可继续采用素材`);
 };
 return <aside className="w-80 shrink-0 border-r border-studio-border bg-studio-panel overflow-y-auto p-3 space-y-3">
  <div className="grid grid-cols-2 gap-1">{[["materials","生产素材"],["reference","视觉参考"],["music","配乐"],["history","历史项目"]].map(([v,l])=><button key={v} className={btn+(tab===v?" border-studio-accent text-studio-accent":"")} onClick={()=>changeTab(v)}>{l}</button>)}</div>
  {tab==="history"?<div className="space-y-2">{history.length?history.map(h=><button key={h.project_id} data-project-id={h.project_id} title={h.project_id} className={css+" text-left"} onClick={()=>openHistory(h.project_id,h.title || h.project_id)}>{h.title || h.project_id}</button>):<p className="text-xs text-studio-muted">当前工作台尚无真实项目</p>}{error && <p role="status">{error}</p>}</div>:<>
   {tab==="materials" && <select aria-label="素材类型" className={css} value={kind} onChange={e=>{setKind(e.target.value);setSources(options[e.target.value].map(o=>o[0]));}}><option value="image">图片素材</option><option value="video">视频素材</option></select>}
   <div className="flex flex-wrap gap-2 text-xs">{options[type]?.map(([v,l])=><label key={v}><input type="checkbox" checked={sources.includes(v)} onChange={e=>setSources(e.target.checked?[...sources,v]:sources.filter(x=>x!==v))}/> {l}</label>)}</div>
   <form onSubmit={search} className="flex gap-1"><input aria-label="素材搜索关键词" className={css} placeholder={type==="reference"?"搜索抖音/B站参考视频，或粘贴视频链接":type==="music"?"中文歌名、作者、关键词":"输入图片/视频素材关键词（如：城市夜景、动画）"} value={query} onChange={e=>setQuery(e.target.value)}/><button className={btn} disabled={searching}>{searching?"搜索中":"搜索"}</button></form>
   <label className="block text-xs text-studio-muted">上传本地授权素材<input aria-label="上传本地素材" type="file" accept={tab==="music"?"audio/*":tab==="reference"?"video/*,image/*":"image/*,video/*"} onChange={e=>{const f=e.target.files?.[0];if(f)upload(f);e.target.value="";}}/></label>
   <label className={`block text-xs p-1.5 rounded border ${rights?"border-studio-emerald/50 bg-studio-emerald/10":"border-studio-amber/50 bg-studio-amber/10"}`}><input type="checkbox" checked={rights} onChange={e=>setRights(e.target.checked)}/> 我已核对来源，具备下载和项目使用权{!rights && <span className="block text-[10px] text-studio-amber mt-0.5">勾选后即可启用「下载并采用」按钮</span>}</label>
   {tab==="materials" && <div className="flex gap-1"><select aria-label="素材用途" className={css} value={purpose} onChange={e=>setPurpose(e.target.value)}>{[["style","画风"],["character","人物外观"],["scene","场景"],["prop","道具"],["lighting","光照"],["keyframe","关键帧"],["source","直接剪辑素材"]].map(([v,l])=><option key={v} value={v}>{l}</option>)}</select><input aria-label="绑定对象" className={css} placeholder="project / C1 / S01" value={target} onChange={e=>setTarget(e.target.value)}/></div>}
   {tab==="music" && <section className="space-y-1"><button className={btn} onClick={async()=>{const d=await req<Card>("/api/crawler/music/library");setMusicLibrary(d.results || []);}}>打开本地音乐库</button>{musicLibrary.map(m=><div key={m.music_id} className={css}><p>{m.name} · {m.artist}</p><audio src={`/api/crawler/music/file/${m.music_id}`} controls className="w-full"/><button className={btn} disabled={!rights || busy} onClick={()=>guarded(async pid=>{const a=await req<Asset>(`${base(pid)}/adopt-music`,{method:"POST",body:JSON.stringify({music_id:m.music_id,rights_confirmed:true})});await bind(pid,a.id,"music","project");})}>采用库中配乐</button></div>)}</section>}
   {tab==="reference" && <div className="text-xs space-y-1"><p>仅继承勾选的维度，参考视频不会自动加入剪辑</p><div className="flex flex-wrap gap-2">{[["camera","摄影语言"],["composition","构图"],["style","画风"],["lighting","光线"],["color","色彩"],["rhythm","节奏"],["motion","运镜"],["character","人物造型"]].map(([v,l])=><label key={v}><input type="checkbox" checked={dimensions.includes(v)} onChange={e=>setDimensions(e.target.checked?[...dimensions,v]:dimensions.filter(x=>x!==v))}/>{l}</label>)}</div></div>}
   {error && <p role="status" className="text-xs text-studio-amber break-words">{error}</p>}
   {attempts && <details className="text-xs"><summary>各来源查询记录</summary><pre className="whitespace-pre-wrap text-[10px]">{attempts}</pre></details>}
   {preview && <div className="rounded bg-black p-1 space-y-1">{type==="image"?<img src={proxyMedia(preview.url || preview.thumbnail,preview.provider || preview.source)} alt={preview.title} className="w-full"/>:type==="music"?<audio src={proxyMedia(preview.url || preview.preview_url || preview.stream_url,preview.provider || preview.source)} controls className="w-full"/>:preview.provider==="bilibili" && preview.id && !preview.stream_url?<iframe title={preview.title || "B站参考视频"} src={`https://player.bilibili.com/player.html?bvid=${encodeURIComponent(preview.id)}&autoplay=0`} allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture" allowFullScreen className="w-full aspect-video"/>:<video key={preview.stream_url || preview.stream_urls?.[0] || preview.url} src={proxyMedia(preview.stream_url || preview.stream_urls?.[0] || preview.url,preview.provider || preview.source)} controls autoPlay playsInline className="w-full max-h-64 bg-black"/>}<button className={btn} onClick={()=>setPreview(null)}>关闭预览</button></div>}
   <div className="space-y-2">{items.map((card,i)=>{const playable=type==="image"?Boolean(card.url || card.thumbnail):type==="music"?Boolean(card.preview_url || card.stream_url || card.url):Boolean(card.stream_url || card.stream_urls?.length || (card.provider==="bilibili" && /^BV/i.test(String(card.id || ""))));const sourceUrl=card.page_url || (type!=="music"?card.reference_url || card.url:"");const platformMusic=type==="music" && Boolean(card.source) && !Boolean(card.url || card.preview_url || card.stream_url);const thumb=proxyMedia(card.thumbnail || card.cover,card.provider || card.source);const stats=[card.play?`播放 ${card.play}`:"",card.digg_count?`赞 ${card.digg_count}`:"",card.comment_count?`评 ${card.comment_count}`:""].filter(Boolean).join(" · ");const badges=[playable?"可预览":"仅看来源",!platformMusic?"可下载":"仅查看来源",!rights?"需勾选授权":""].filter(Boolean);return <article key={String(card.id || card.url)+i} className="rounded border border-studio-border bg-studio-bg p-2 space-y-1">{thumb && <img src={thumb} alt="素材缩略图" className="w-full max-h-36 object-cover rounded" loading="lazy"/>}<h3 className="text-xs font-medium">{card.title || card.name}</h3><div className="flex flex-wrap gap-1">{badges.map(b=><span key={b} className="text-[10px] px-1.5 py-0.5 rounded bg-studio-elevated border border-studio-border text-studio-muted">{b}</span>)}</div><p className="text-[10px] text-studio-muted">{card.provider || card.source_label || card.source} · {card.creator || card.artist || card.uploader} · {card.duration || "时长未知"} {card.width?`${card.width}×${card.height}`:""}{stats?` · ${stats}`:""}</p><p className="text-[10px]">授权 {card.license || "请到来源页面核验"}</p><div className="flex gap-2 flex-wrap"><button className={btn} disabled={!playable} title={playable?undefined:"来源未提供可播放的音频或视频地址"} onClick={()=>setPreview(card)}>{playable?"预览 / 试听":"暂无可用试听"}</button>{sourceUrl?<a className={btn} href={sourceUrl} target="_blank" rel="noreferrer">来源网页</a>:<span className={btn+" opacity-50"}>来源网页不可用</span>}<button className={btn} disabled={busy || !rights || platformMusic} title={!rights?"请先勾选上方「我已核对来源，具备下载和项目使用权」":platformMusic?"平台未提供授权下载地址，请在来源平台核验后上传本地音频":undefined} onClick={()=>adopt(card)}>下载并采用</button></div></article>})}</div>
   <section className="space-y-2 border-t border-studio-border pt-3"><h2 className="text-xs font-semibold">当前项目素材库</h2>{library.filter(a=>tab==="music"?a.kind==="music":tab==="reference"?a.bindings.some(b=>b.purpose==="visual_reference"):a.kind!=="music").map(a=><div key={a.id} className={css+" space-y-1"}><p>{a.name}</p>{a.kind==="image"?<img src={a.url} className="max-h-32"/>:a.kind==="music"?<audio src={a.url} controls className="w-full"/>:<video src={a.url} controls className="w-full"/>}<p className="text-[10px]">{a.bindings.map(b=>`${b.purpose} → ${b.target}`).join(" / ") || "未采用"}</p><div className="flex flex-wrap gap-1"><a className={btn} href={a.url} download>下载文件</a><button className={btn} onClick={()=>guarded(pid=>bind(pid,a.id,a.kind==="music"?"music":purpose,target).then(()=>{}))}>添加用途绑定</button><button className={btn} onClick={()=>guarded(async pid=>{await req(`${base(pid)}/assets/${a.id}/bind`,{method:"DELETE"});})}>取消采用</button>{["video","image"].includes(a.kind) && <button className={btn} disabled={busy} onClick={()=>analyze(a)}>视觉分析 / 视频反向分镜</button>}</div></div>)}</section>
   {tab==="reference" && <section className="text-xs space-y-2">{refs.map(r=><div key={r.id} className={css}><p>{r.id} · {(r.dimensions || []).join(" / ")}</p><video src={`/api/references/${r.id}/video`} controls className="w-full"/><div className="flex gap-1 flex-wrap"><button className={btn} onClick={()=>guarded(async()=>{const d=await req<Card>(`/api/references/${r.id}`);setReport({id:r.id,...d.analysis});})}>查看报告</button><button className={btn} onClick={()=>guarded(async pid=>{await req(`${base(pid)}/references`,{method:"PUT",body:JSON.stringify({references:refs.map(x=>x.id===r.id?{...x,dimensions}:x)})});})}>更新继承维度</button><button className={btn} onClick={()=>guarded(async pid=>{await req(`/api/references/${r.id}/reanalyze`,{method:"POST"});await adoptReference(pid,r.id);})}>重新分析</button><button className={btn} onClick={()=>removeReference(r.id)}>移除</button></div></div>)}{report && <div className="space-y-1"><p className="text-studio-emerald">参考分析完成（可编辑补充，原作品实际提示词未知）</p><details className="rounded border border-studio-border p-1.5"><summary className="cursor-pointer text-[11px] text-studio-muted">查看底层技术分析报告（JSON）</summary><pre className="max-h-48 overflow-auto whitespace-pre-wrap text-[10px] mt-1">{JSON.stringify(report,null,2)}</pre></details><textarea aria-label="参考分析补充" className={css} value={notes} onChange={e=>setNotes(e.target.value)} placeholder="在此补充或纠正分析，仅影响所选继承维度"/><button className={btn} onClick={()=>guarded(async pid=>{await req(`${base(pid)}/reference-report/${report.id}`,{method:"PUT",body:JSON.stringify({notes})});})}>保存分析修订</button></div>}</section>}
  </>}
 </aside>;
};

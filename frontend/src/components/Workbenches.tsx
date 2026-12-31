import React, {useEffect, useState} from "react";
import {req} from "../api/client";
import {action, base, ensureProject, isCurrent, Asset, Take} from "../api/workbench";
import {useWorkbenchStore} from "../store/useWorkbenchStore";
import {EnvironmentScene, EnvironmentTypeSelect} from "./EnvironmentScene";
import type {PromptTimelineData} from "../types/studio";

const field="w-full rounded border border-studio-border bg-studio-bg px-3 py-2 text-xs";
const button="rounded bg-studio-accent px-3 py-2 text-xs disabled:opacity-40";
export const Workbenches:React.FC=()=>{
 const s=useWorkbenchStore();
 const [busy,setBusy]=useState(false),[duration,setDuration]=useState(6),[aspect,setAspect]=useState("16:9");
 const [environmentType,setEnvironmentType]=useState("");
 const [assetTakes,setAssetTakes]=useState<Take[]>([]);
 const [assetPrompts,setAssetPrompts]=useState<Record<string,string>>({});
 const [view,setView]=useState("default");
 const [portrait,setPortrait]=useState(""), [sample,setSample]=useState<any>(null);
 const [segments,setSegments]=useState<any[]>([]),[picked,setPicked]=useState<string[]>([]),[subtitleText,setSubtitleText]=useState("");
 const [refTplId,setRefTplId]=useState("");
 const [v12Plan,setV12Plan]=useState<any>(null);
 const [v12Templates,setV12Templates]=useState<Record<string,any>>({});
 const [directorModel,setDirectorModel]=useState<any>(null);
 const [draftsState,setDraftsState]=useState<{aitoearn?:any;drafts?:any[]}|null>(null);
 const [seriesMap,setSeriesMap]=useState<Record<string,any>>({});
 useEffect(()=>{
  req<{templates?:Record<string,any>}>("/api/v12/reference-templates").then(d=>setV12Templates(d.templates||{})).catch(()=>{});
  req<any>("/api/v15/director/model").then(setDirectorModel).catch(()=>{});
  req<any>("/api/v15/drafts").then(setDraftsState).catch(()=>{});
  req<any>("/api/v15/series").then(d=>setSeriesMap(d.series||{})).catch(()=>{});
 },[]);
 const runV12Director=async()=>{
  const intent=wb==="novel"?s.novelText:s.productionIdea;
  if(!intent.trim()){s.setField("statusBanner","请先输入小说或创意内容");return;}
  setBusy(true);
  try{
   const pid=await ensureProject();
   const res=await req<{director_plan:any;prompt_timeline:PromptTimelineData}>("/api/v12/director/plan",{
    method:"POST",body:JSON.stringify({project_id:pid,title:s.projectTitle||"原创影视短片",story_or_concept:intent,style:s.styleRoute,target_duration_s:Math.max(12,duration),reference_template_id:refTplId||null,use_llm:true})
   });
   if(isCurrent(pid)){setV12Plan(res.director_plan);s.setPromptTimeline(res.prompt_timeline);s.setSelectedShotId(res.prompt_timeline.state.shots[0]?.shot_id||"");s.setSelectedFrame(0);s.setField("statusBanner",`V12.0 11角色AI导演完成：${res.director_plan.shot_count} 镜头 · ${res.director_plan.skill_chain.length} 项 Skills 已追踪`);}
  }catch(e){s.setField("statusBanner",`V12.0 导演规划失败 · ${e instanceof Error?e.message:String(e)}`);}finally{setBusy(false);}
 };
 const wb=s.activeWorkbench;
 const refreshTakes=async(pid:string)=>{const t=await req<{takes:Take[]}>(`${base(pid)}/takes`);if(isCurrent(pid))setAssetTakes(t.takes || []);};
 useEffect(()=>{if(s.activeProjectId)refreshTakes(s.activeProjectId).catch(()=>{});},[s.activeProjectId]);
 useEffect(()=>{setSegments([]);setPicked([]);setSample(null);},[s.activeProjectId]);
 const run=async()=>{
  const intent=wb==="novel"?s.novelText:wb==="materials"?s.materialTopic:s.productionIdea;
  if(!intent.trim()){s.setField("statusBanner","请先输入创作内容");return;}
  setBusy(true);
  try{
   const pid=await ensureProject();
   if(wb==="materials"){
    const items=await req<Asset[]>(`${base(pid)}/assets`);
    const ids=items.filter(a=>["video","image"].includes(a.kind) && a.bindings.some(b=>b.purpose==="source")).map(a=>a.id);
    if(!ids.length)throw new Error("请在上方素材中心搜索或上传视频，并明确采用为剪辑素材");
    if(picked.length>180)throw new Error("单次最多编排 180 个镜头，请缩小选择");
    if(portrait && !segments.length)throw new Error("请先按人物分析并勾选镜头");
    if(segments.length > 0 && picked.length === 0){
      throw new Error("请至少勾选 1 个候选片段后再编排时间轴；全部取消勾选时不会自动采用整段素材");
    }
    const tl=await req<PromptTimelineData>(`${base(pid)}/edit-sources`,{method:"POST",body:JSON.stringify({topic:intent,asset_ids:ids,explicit_selection:segments.length > 0,segments:segments.filter(x=>picked.includes(x.id)).map(x=>({asset_id:x.asset_id,start_s:x.start,end_s:x.end}))})});
    if(isCurrent(pid)){s.setPromptTimeline(tl);s.setField("statusBanner","已将授权素材加入正式时间轴，可调整顺序、入出点和配乐后导出");}
   }else{
    const refs=await req<{references:Array<Record<string,unknown>>}>(`${base(pid)}/references`);
    const res=await action(pid,"/director",{story:intent,title:s.projectTitle,brief:s.directorBrief,
      style:({realistic_cinema:"drama",anime_2d:"animation",landscape_cinema:"documentary",art_house_film:"noir"} as Record<string,string>)[s.styleRoute] || s.styleRoute,
      target_duration_s:duration,aspect,references:refs.references || [],
      ...(environmentType && s.styleRoute!=="anime_2d" ? {environment_scene_type:environmentType} : {})},job=>{if(isCurrent(pid))s.setField("statusBanner",`导演模型任务 ${job.status}，正在进行剧情分析、资产设计和分镜审核`);});
    if(isCurrent(pid)){s.setPromptTimeline(res.timeline);s.setSelectedShotId(res.timeline.state.shots[0]?.shot_id || "");s.setSelectedFrame(0);s.setField("statusBanner",`真实导演规划完成，${res.timeline.state.shots.length} 个镜头。请审核人物、场景和独立图像/视频提示词`);}
   }
  }catch(e){if(useWorkbenchStore.getState().activeWorkbench===wb)s.setField("statusBanner",`流程未完成 · ${e instanceof Error?e.message:String(e)}`);}finally{setBusy(false);}
 };
 const analyzeSources=async()=>{setBusy(true);let pid="";try{pid=await ensureProject();const items=await req<Asset[]>(`${base(pid)}/assets`);const ids=items.filter(a=>a.kind==="video" && a.bindings.some(b=>b.purpose==="source")).map(a=>a.id);if(!ids.length)throw new Error("请先明确采用需要分析的视频素材");const data=await action(pid,"/source-analysis",{asset_ids:ids,topic:s.materialTopic,subtitle_text:subtitleText,portrait},j=>{if(isCurrent(pid))s.setField("statusBanner",`真实镜头边界与字幕分析 ${j.status}`);});if(isCurrent(pid)){setSample(null);setSegments(data.segments);setPicked(data.segments.filter((x:any)=>!portrait || x.person_match).map((x:any)=>x.id));s.setField("statusBanner",`已分析 ${data.segments.length} 个真实候选片段，请预览并选择`);}}catch(e){if(isCurrent(pid))s.setField("statusBanner",String(e));}finally{setBusy(false);}};
 const generateAsset=async(kind:string,id:string,prompt:string)=>{
  const pid=s.activeProjectId;if(!pid)return;
  setBusy(true);
  try{await action(pid,"/visual-assets",{asset_id:id,kind,prompt,view,seed:Math.floor(Math.random()*2147483647),
    ...(kind==="scene" && environmentType ? {environment_scene_type:environmentType} : {})});
   if(isCurrent(pid)){await refreshTakes(pid);s.setField("statusBanner",`${id} 已生成二维视觉设定。关联镜头需检查身份和场景一致性后单独重做。`);}
  }catch(e){if(isCurrent(pid))s.setField("statusBanner",String(e));}finally{setBusy(false);}
 };
 const bible=(s.promptTimeline?.state.layers["4_character_scene_bible"] || {}) as Record<string,Array<Record<string,any>>>;
 return <main className="flex-1 min-h-0 min-w-0 overflow-y-auto bg-studio-bg p-4 space-y-4">
  <header className="flex justify-between items-center"><h1 className="font-semibold text-sm">{wb==="novel"?"小说生成视频":wb==="materials"?"AI 自动剪辑":"素材生成视频"}</h1></header>
  <section className="space-y-2" data-testid={`workbench-${wb}`}>
   <p className="text-xs text-studio-muted">{wb==="novel"?"小说全文 → 导演分析 → 人物与场景 → 定妆与关键帧 → 视频 → 成片":wb==="materials"?"搜索或上传 → 预览并采用剪辑素材 → 片段时间轴 → 配乐 → 导出":"生产素材与视觉参考 → 选择继承维度 → 导演分镜 → 视觉资产与关键帧 → 多参考视频"}</p>
   {wb!=="materials" && <input data-testid="novel-title-input" aria-label="项目片名" className={field} placeholder="片名" value={s.projectTitle} onChange={e=>s.setField("projectTitle",e.target.value)}/>}
   {wb==="novel" && <textarea rows={6} data-testid="novel-story-input" aria-label="小说全文" className={field} placeholder="输入小说全文，导演模型会分析剧情、人物关系和场景" value={s.novelText} onChange={e=>s.setField("novelText",e.target.value)}/>}
   {wb==="production" && <textarea rows={5} data-testid="production-idea-input" aria-label="素材创作构想" className={field} placeholder="输入创作构想，并在上方素材中心采用生产素材或分析视觉参考" value={s.productionIdea} onChange={e=>s.setField("productionIdea",e.target.value)}/>}
   {wb==="materials" && <input data-testid="materials-topic-input" aria-label="剪辑主题" className={field} placeholder="输入剪辑主题，上方素材需明确采用为剪辑素材" value={s.materialTopic} onChange={e=>s.setField("materialTopic",e.target.value)}/>}
   {wb==="materials" && <div className="space-y-2"><textarea aria-label="源素材字幕SRT或VTT" className={field} rows={2} placeholder="可选源字幕，实际用于镜头候选分析" value={subtitleText} onChange={e=>setSubtitleText(e.target.value)}/><label className="block text-xs text-teal-300">按人物找镜头 · 可选单人正脸照（本机匹配，适合真人）
      <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy} onChange={e=>{
        const f=e.target.files?.[0];setPortrait("");setSegments([]);setPicked([]);setSample(null);
        if(!f)return;
        if(f.size>4000000){e.target.value="";s.setField("statusBanner","图片请小于 4 MB");return;}
        const reader=new FileReader();reader.onload=()=>setPortrait(String(reader.result).split(",")[1]);reader.readAsDataURL(f);
      }}/>
   </label>
   <button disabled={busy} className={button} onClick={analyzeSources}>{portrait?"查找此人出现的镜头":"分析完整镜头与字幕候选片段"}</button>
   {!!segments.length && <span className="ml-2 text-xs">已选 {picked.length} / {segments.length} · 逐镜复核后加入时间轴</span>}
   {sample?.url && <video controls autoPlay className="max-h-64 mx-auto" key={sample.id} src={sample.url+"#t="+sample.start+","+sample.end}/>}
   <div className="max-h-60 overflow-auto">{segments.map(seg=><div key={seg.id} className="flex gap-3 text-xs py-1">
     <label className="flex gap-2 flex-1"><input type="checkbox" checked={picked.includes(seg.id)} onChange={e=>setPicked(e.target.checked?[...picked,seg.id]:picked.filter(x=>x!==seg.id))}/>
       {seg.name} · {seg.start}–{seg.end}s · {seg.preview_text || seg.text || "实际切点边界"}
       {portrait && (seg.face_similarity==null?"未检出脸":"相似度 "+seg.face_similarity)}
     </label>
     {seg.url && <button className={button} onClick={()=>setSample(seg)}>预览该镜</button>}
   </div>)}</div></div>}
   {wb!=="materials" && <><textarea className={field} rows={2} aria-label="导演要求" placeholder="导演要求，包括镜头数量、景别、摄影、情绪、视觉构图与连续性" value={s.directorBrief} onChange={e=>s.setField("directorBrief",e.target.value)}/><div className="flex flex-wrap gap-3 items-center text-xs"><label>目标时长（秒） <input type="number" min={3} max={1200} value={duration} onChange={e=>setDuration(Number(e.target.value))} className="bg-studio-panel rounded w-20 p-2"/></label><select aria-label="影视画风" className="bg-studio-panel p-2 rounded border border-studio-border" value={s.styleRoute} onChange={e=>{const val=e.target.value;s.setField("styleRoute",val);if(["xiaren_2d","cgi_comedy"].includes(val)){setAspect("9:16");if(duration<25)setDuration(28);}}}><option value="xiaren_2d">虾仁沙雕二维剧情（V15.2多景别木偶）</option><option value="cgi_comedy">写实CGI反差喜剧（V15.2灭霸小浣熊）</option><option value="realistic_cinema">真人电影</option><option value="art_house_film">悬疑文艺</option><option value="anime_2d">经典二维动画</option><option value="landscape_cinema">自然纪实</option></select><select aria-label="生成画面比例" className="bg-studio-panel p-2 rounded border border-studio-border" value={aspect} onChange={e=>setAspect(e.target.value)}><option value="9:16">9∶16 竖屏自媒体</option><option value="16:9">16∶9 横屏影视</option><option value="1:1">1∶1 方形</option></select>{directorModel && <span data-testid="director-model-select">Qwen 视觉 → DeepSeek 导演 {directorModel.opencode_key_configured ? "" : "（请配置导演密钥）"}</span>}</div>{(s.styleRoute==="xiaren_2d" || s.styleRoute==="cgi_comedy") && <div className="flex flex-wrap gap-1.5 items-center text-xs bg-studio-panel p-2 rounded border border-studio-border"><span className="text-studio-amber font-medium">系列化IP选题库：</span>{((seriesMap[s.styleRoute==="xiaren_2d"?"xiaren_2d_series":"thanos_raccoon_cgi_series"]?.topic_pool)||[]).map((tp:any)=><button key={tp.ep} type="button" className="rounded border border-studio-border bg-studio-bg px-2 py-0.5 hover:border-studio-accent" onClick={()=>{s.setField("projectTitle",`${tp.ep} ${tp.title}`);const storyVal=`${tp.title}。核心戏剧冲突：${tp.conflict}`;s.setField(wb==="novel"?"novelText":"productionIdea",storyVal);setAspect("9:16");setDuration(28);}}>{tp.ep} · {tp.title}</button>)}</div>}</>}
   {wb!=="materials" && <details className="rounded border border-studio-border p-2 text-xs"><summary className="cursor-pointer text-studio-muted">高级导演设置（单场景环境美术与原创参考模板）</summary><div className="pt-2 space-y-2">{s.styleRoute!=="anime_2d" && <label className="block">单场景环境美术 <EnvironmentTypeSelect optional value={environmentType} change={setEnvironmentType}/></label>}<label className="block">原创参考模板（三部参考片反向分析） <select aria-label="原创参考模板" className="bg-studio-panel p-2" value={refTplId} onChange={e=>setRefTplId(e.target.value)}><option value="">不使用参考模板</option>{Object.entries(v12Templates).map(([k,v]:any)=><option key={k} value={k}>{v?.summary?.label || k}（{v?.summary?.shot_count || 0}镜 · 均长{v?.summary?.avg_shot_s || 0}s）</option>)}</select></label></div></details>}
    <div className="flex flex-wrap gap-2 items-center"><button data-testid="compile-director-btn" disabled={busy} className={button} onClick={run}>{busy?"正在处理真实任务…":wb==="materials"?"将已采用素材编排至剪辑时间轴":"开始 AI 导演分镜规划"}</button>{wb!=="materials" && <button data-testid="v12-director-btn" disabled={busy} className="rounded bg-studio-emerald/20 border border-studio-emerald/40 text-studio-emerald px-3 py-2 text-xs disabled:opacity-40" onClick={runV12Director}>11角色导演全流程规划</button>}<span className="text-[11px] text-studio-muted">下一步：{wb==="materials"?"上方素材中心采用素材 → 点击分析/编排 → 底部导出成片":"输入故事/构想 → 生成分镜 → 底部逐镜生成或导出成片"}</span></div>
   </section>
   {draftsState && <details className="rounded border border-studio-border bg-studio-panel p-2.5 text-xs"><summary className="cursor-pointer font-medium">自媒体草稿箱（AI ToEarn · 仅草稿不自动发布 · {draftsState.drafts?.length || 0} 条）</summary><div className="mt-2 space-y-1.5"><p className="text-[11px] text-studio-muted">{draftsState.aitoearn?.message}</p>{(draftsState.drafts || []).slice(0,8).map((d:any)=><div key={d.draft_id} className="flex items-center justify-between gap-2 p-1.5 rounded bg-studio-bg border border-studio-border"><div className="min-w-0"><span className="font-medium">{d.platform_zh} · {d.title}</span><span className="ml-2 text-[10px] px-1.5 py-0.5 rounded bg-studio-elevated text-studio-amber">{d.status}</span></div><button className="rounded border border-studio-border px-2 py-0.5 text-[11px]" onClick={async()=>{try{const r=await req<any>(`/api/v15/drafts/${encodeURIComponent(d.draft_id)}/push-aitoearn`,{method:"POST"});const list=await req<any>("/api/v15/drafts");setDraftsState(list);s.setField("statusBanner",`${r.title}：${r.aitoearn_delivery?.note || r.status}`);}catch(e){s.setField("statusBanner",String(e));}}}>送入草稿箱</button></div>)}</div></details>}
   {v12Plan && <section className="rounded border border-studio-border bg-studio-panel p-3 space-y-2 text-xs" data-testid="v12-skill-chain"><div className="flex justify-between"><span className="font-semibold text-studio-amber">V12.0 11角色 AI 导演 & Skills 调用链（{v12Plan.shot_count} 镜头 · {v12Plan.llm_mode}）</span><span className="font-mono text-studio-muted">{v12Plan.strategy?.label_zh}</span></div><div className="grid grid-cols-2 md:grid-cols-3 gap-1.5">{(v12Plan.skill_chain||[]).map((sc:any)=><div key={sc.role_id} className="p-1.5 rounded bg-studio-bg border border-studio-border"><div className="font-medium text-studio-text">{sc.role_zh}</div><div className="text-[10px] font-mono text-studio-emerald">{sc.skill_id} v{sc.version} · {sc.validation_ok?"校验通过":"异常"}</div></div>)}</div></section>}
  <section className="rounded border border-studio-border bg-black min-h-48 p-2"><div className="text-[10px] text-studio-muted mb-2">视频监视器 · {s.qualityTier} · 生成分辨率与交付分辨率分别记录</div>{s.previewUrl?<video key={s.previewUrl} src={s.previewUrl} controls className="max-h-80 w-full object-contain"/>:<p className="text-center text-studio-muted text-xs py-16">尚无采用视频。真实推理完成或选择授权剪辑素材后可预览。</p>}</section>
  {wb!=="materials" && ["characters","scenes","props"].map((pool,index)=><section key={pool} className="rounded border border-studio-border p-3 space-y-2"><h2 className="text-xs font-semibold">{["人物定妆与视觉设定（二维参考图）","场景资产","道具资产"][index]} · {bible[pool]?.length || 0}</h2>{pool==="characters" && <select aria-label="人物视图" value={view} onChange={e=>setView(e.target.value)} className="bg-studio-panel text-xs p-1"><option value="default">默认设定</option><option value="front">正面</option><option value="side">侧面</option><option value="full">全身</option><option value="expression">表情</option></select>}{(bible[pool] || []).map(item=>{const prompt=assetPrompts[item.id] ?? [item.name,item.appearance,item.hair,item.costume,item.description,item.lighting,item.palette,item.specification].filter(Boolean).join(", ");const versions=assetTakes.filter(t=>t.shot_id===item.id);return <div key={item.id} className="border-t border-studio-border pt-2 space-y-1"><p className="text-xs">{item.id} · {item.name}</p><textarea aria-label={`${item.id}资产提示词`} className={field} rows={2} value={prompt} onChange={e=>setAssetPrompts({...assetPrompts,[item.id]:e.target.value})}/><div className="flex gap-2 overflow-x-auto">{versions.map(t=><button key={t.take_id} title="预览此版本" onClick={()=>window.open(t.url,"_blank","noopener")}><img src={t.url} className="h-28 rounded"/></button>)}</div><select aria-label={`${item.id}采用资产版本`} className={field} defaultValue="" onChange={async e=>{const pid=s.activeProjectId;await req(`${base(pid)}/selection`,{method:"PUT",body:JSON.stringify({take_id:e.target.value})});if(isCurrent(pid))s.setField("statusBanner",`${item.id} 资产版本已采用，关联镜头已标记需重做`);}}><option value="" disabled>选择历史资产版本</option>{versions.map((t,i)=><option key={t.take_id} value={t.take_id}>版本 {i+1} · {t.take_id.slice(0,8)}</option>)}</select><button className={button} disabled={busy} onClick={()=>generateAsset(["character","scene","prop"][index],item.id,prompt)}>独立生成 / 重做</button></div>})}</section>)}
  {wb!=="materials" && s.activeProjectId && (bible.scenes||[]).map(scene=>{
   const shots=(bible.shots||[]).filter(shot=>shot.scene_id===scene.id);
   return <EnvironmentScene key={s.activeProjectId+":"+scene.id} pid={s.activeProjectId}
     scene={{id:scene.id,name:scene.name}} takes={assetTakes} preferredType={environmentType}
     cast={(bible.characters||[]).filter(item=>shots.some(shot=>shot.characters?.includes(item.id))).map(item=>({id:item.id,name:item.name}))}
     props={(bible.props||[]).filter(item=>shots.some(shot=>shot.props?.includes(item.id))).map(item=>({id:item.id,name:item.name}))}
     onStatus={message=>s.setField("statusBanner",message)}/>;
  })}
 </main>;
};

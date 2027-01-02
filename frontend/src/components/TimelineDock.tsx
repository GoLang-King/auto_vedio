import { WorkspaceFeedback } from "./WorkspaceFeedback";
import React,{useEffect,useState} from "react";
import {req} from "../api/client";
import {action,Asset,base,isCurrent,Take} from "../api/workbench";
import {SoundTimeline} from "./SoundTimeline";
import {useWorkbenchStore} from "../store/useWorkbenchStore";
const cls="bg-studio-bg border border-studio-border rounded px-2 py-1 text-xs";
export const TimelineDock:React.FC=()=>{
 const s=useWorkbenchStore(); const pid=s.activeProjectId;
 const sourceOnly = s.activeWorkbench === "materials";
 const [takes,setTakes]=useState<Take[]>([]),[selection,setSelection]=useState<Record<string,string>>({});
 const [busy,setBusy]=useState(""),[download,setDownload]=useState("");
 const [readError, setReadError] = useState("");
 const [actionError, setActionError] = useState("");
 const [retry, setRetry] = useState(0);
 const [ready, setReady] = useState(false);
 const [order,setOrder]=useState<string[]>([]),[trims,setTrims]=useState<Record<string,{in_s:number;out_s:number}>>({});
 const [options,setOptions]=useState(false),[music,setMusic]=useState<Asset[]>([]),[musicId,setMusicId]=useState("");
 const [gain,setGain]=useState(.6),[original,setOriginal]=useState(1),[musicIn,setMusicIn]=useState(0),[musicOut,setMusicOut]=useState(0),[musicStart,setMusicStart]=useState(0),[fadeIn,setFadeIn]=useState(.3),[fadeOut,setFadeOut]=useState(.5),[subtitles,setSubtitles]=useState("");
 const [aspect,setAspect]=useState("16:9"),[enhancement,setEnhancement]=useState("lanczos"),[transition,setTransition]=useState("cut");
 const [impacted,setImpacted]=useState<Record<string,unknown>>({});
 const [soundMixId,setSoundMixId]=useState("");
 const shots=s.promptTimeline?.state.shots || [];const fps=s.promptTimeline?.fps || 24;
 useEffect(()=>{const first=shots[0]?.model_params;if(first && Number(first.height)>Number(first.width))setAspect("9:16");},[pid,shots.length]);
 const refresh=async()=>{if(!pid)return;const data=await req<{takes:Take[];selection:Record<string,string>;impacted:Record<string,unknown>;latest_export?:{preview_url:string;download_url:string}|null}>(`${base(pid)}/takes`);if(isCurrent(pid)){setTakes(data.takes || []);setSelection(data.selection || {});setImpacted(data.impacted || {});if(data.latest_export?.download_url){setDownload(data.latest_export.download_url);if(!useWorkbenchStore.getState().previewUrl)s.setField("previewUrl",data.latest_export.preview_url);}else{const firstSel=Object.entries(data.selection || {}).find(([k])=>k.endsWith(":video"));const matched=(data.takes || []).find(t=>t.take_id===firstSel?.[1]);if(matched && !useWorkbenchStore.getState().previewUrl)s.setField("previewUrl",matched.url);}}};
 const shotKey = shots.map(shot=>shot.shot_id).join(",");
 const materialRevision = s.activeWorkbench === "materials" ? s.promptTimeline?.cursor_version : undefined;
 useEffect(()=>{
  setReady(false);
  setReadError("");
  setActionError("");
  setDownload("");setMusicId("");setSoundMixId("");setMusic([]);setTakes([]);setSelection({});setTrims({});
  setOrder(shotKey ? shotKey.split(",") : []);
  if(!pid)return;
  const abort = new AbortController();
  const opts = { signal: abort.signal };
  const current = () => !abort.signal.aborted && isCurrent(pid);
  Promise.all([
   req<{takes:Take[];selection:Record<string,string>;impacted:Record<string,unknown>;latest_export?:{preview_url:string;download_url:string}|null}>(`${base(pid)}/takes`,opts),
   req<any>(`${base(pid)}/edit`,opts),
  ]).then(([data,e])=>{
   if(!current())return;
   setTakes(data.takes || []);setSelection(data.selection || {});setImpacted(data.impacted || {});
   setDownload(data.latest_export?.download_url || "");
   const selectedVideo = (data.takes || []).find(t=>t.take_id===data.selection?.[shots[0]?.shot_id+":video"]);
   if(!useWorkbenchStore.getState().previewUrl && (data.latest_export || selectedVideo))
    s.setField("previewUrl", data.latest_export?.preview_url || selectedVideo!.url);
   if(e.clips?.length){
    const savedOrder=e.clips.map((clip:any)=>clip.shot_id).filter((id:string)=>shots.some(shot=>shot.shot_id===id));
    const missingShots=shots.filter(shot=>!savedOrder.includes(shot.shot_id)).map(shot=>shot.shot_id);
    setOrder([...savedOrder,...missingShots]);
    setTrims(Object.fromEntries(e.clips.map((x:any)=>[x.shot_id,{in_s:x.in_s,out_s:x.out_s}])));
   }
   setMusicId(e.sound_mix_id?"":e.music_id || "");setSoundMixId(e.sound_mix_id || "");
   setGain(e.music_gain ?? .6);setOriginal(e.original_gain ?? 1);setMusicIn(e.music_in_s || 0);setMusicOut(e.music_out_s || 0);
   setMusicStart(e.music_start_s || 0);setFadeIn(e.fade_in_s ?? .3);setFadeOut(e.fade_out_s ?? .5);setSubtitles(e.subtitles || "");
   const first = shots[0]?.model_params;
   const inferredAspect = first && Number(first.height) > Number(first.width) ? "9:16" : "16:9";
   setAspect(e.aspect || inferredAspect);setEnhancement(e.enhancement || "lanczos");setTransition(e.transition || "cut");
   setReady(true);
  }).catch(error=>{if(current())setReadError(error instanceof Error ? error.message : "时间轴加载失败，请重试");});
  return()=>abort.abort();
 },[pid,shotKey,materialRevision,retry]);
 const run=async(id:string,kind:string)=>{
  if(!pid)return;setBusy(`${id}:${kind}`);
  try{const result=await action(pid,"/render",{shot_id:id,kind},j=>{if(isCurrent(pid))s.setField("statusBanner",`${id} ${kind} · ${j.status}，等待真实模型产物`);});
   if(isCurrent(pid)){await refresh();if(kind==="video")s.setField("previewUrl",result.url);s.setField("statusBanner",`${id} ${kind} 推理及解码校验完成。请继续检查内容质量。`);}
  }catch(e){if(isCurrent(pid))s.setField("statusBanner",`真实生成未完成 · ${String(e)}`);}finally{setBusy("");}
 };
 const runAllVideos=async()=>{
  if(!pid || !order.length)return;
  for(const id of order){
   if(!isCurrent(pid))break;
   setBusy(`${id}:video`);
   try{
    const result=await action(pid,"/render",{shot_id:id,kind:"video"},j=>{if(isCurrent(pid))s.setField("statusBanner",`批量生成 ${id} (${order.indexOf(id)+1}/${order.length}) · ${j.status}`);});
    if(isCurrent(pid)){await refresh();s.setField("previewUrl",result.url);}
   }catch(e){if(isCurrent(pid))s.setField("statusBanner",`${id} 生成中断 · ${String(e)}`);setBusy("");return;}
  }
  setBusy("");if(isCurrent(pid))s.setField("statusBanner",`全部 ${order.length} 个镜头视频已生成完毕，请打开『配乐与导出设置』完成配音或点击『审片』质检`);
 };
 const reviewTake=async(shotId:string,takeId:string)=>{
  if(!pid || !takeId)return;
  try{
   const r=await req<any>(`/api/v15/workbench/${encodeURIComponent(pid)}/takes/${encodeURIComponent(takeId)}/independent-review`,{method:"POST"});
   const rev=r.review || {};
   const score=rev.automated_score_80 ?? rev.total_score ?? "-";
   const rawList=(rev.hard_rejections || rev.defects || []) as Array<any>;
   const notes=rawList.map(x=>typeof x==="string"?x:(x?.detail || x?.reason || x?.code || "")).filter(Boolean).join("；") || "画面清晰连续";
   s.setField("statusBanner",`独立审片 ${shotId}：自动技术分 ${score} / 80（${rev.verdict || "REVIEWED"}）· ${notes}`);
  }catch(e){s.setField("statusBanner",`镜头 ${shotId} 审片提示：${String(e)}`);}
 };
 const sendToSocialDraft=async(platform:"douyin"|"xiaohongshu")=>{
  if(!pid)return;
  try{
   const r=await req<any>(`/api/v15/workbench/${encodeURIComponent(pid)}/draft`,{method:"POST",body:JSON.stringify({platform,title:s.projectTitle})});
   s.setField("statusBanner",`已打包${platform==="douyin"?"抖音":"小红书"}草稿（严禁自动发布）· 状态：${r.status} · ${r.aitoearn_delivery?.note || ""}`);
  }catch(e){s.setField("statusBanner",`草稿创建失败 · ${String(e)}`);}
 };
 const choose=async(t:Take)=>{setActionError("");try{await req(`${base(pid)}/selection`,{method:"PUT",body:JSON.stringify({take_id:t.take_id})});if(isCurrent(pid)){await refresh();if(t.kind==="video")s.setField("previewUrl",t.url);}}catch(error){if(isCurrent(pid))setActionError(error instanceof Error ? error.message : "采用版本失败");}};
 const showOptions=async()=>{setOptions(!options);setActionError("");if(pid && !options)try{const assets=await req<Asset[]>(`${base(pid)}/assets`);if(isCurrent(pid)){const tracks=assets.filter(a=>a.kind==="music" && a.source!=="project_sound_mix");setMusic(tracks);const adopted=tracks.find(a=>a.bindings.length);if(adopted && !musicId)setMusicId(adopted.id);}}catch(error){if(isCurrent(pid))setActionError(error instanceof Error ? error.message : "读取素材失败");}};
 const settings=()=>({clips:order.map(id=>({shot_id:id,take_id:selection[id+":video"] || "",in_s:trims[id]?.in_s || 0,out_s:trims[id]?.out_s || shots.find(x=>x.shot_id===id)?.duration_s})),profile:s.qualityTier,sound_mix_id:soundMixId,music_id:soundMixId?"":musicId,music_gain:gain,original_gain:original,music_in_s:musicIn,music_out_s:musicOut || null,music_start_s:musicStart,fade_in_s:fadeIn,fade_out_s:fadeOut,subtitles,aspect,enhancement,transition});
 const saveTimeline=async()=>{if(!pid)return;try{await req(`${base(pid)}/edit`,{method:"PUT",body:JSON.stringify(settings())});if(isCurrent(pid))s.setField("statusBanner","镜头顺序、入出点、转场与音轨设置已保存至当前项目");}catch(e){if(isCurrent(pid))s.setField("statusBanner",String(e));}};
 const exportMaster=async()=>{
  if(!pid || !ready)return;setActionError("");setBusy("export");
  try{const result=await action(pid,"/export",settings(),j=>{if(isCurrent(pid))s.setField("statusBanner",`成片导出 ${j.status}，正在依据采用版本编码、混音和质量检查`);});
   if(isCurrent(pid)){s.setField("previewUrl",result.preview_url);setDownload(result.download_url);s.setField("statusBanner",`成片解码校验通过 · ${result.quality.quality.width}×${result.quality.quality.height} · ${result.quality.quality.duration_s}s。内容验收仍需人工确认。`);}
  }catch(e){if(isCurrent(pid))setActionError(`导出未完成 · ${e instanceof Error ? e.message : "请重试"}`);}finally{setBusy("");}
 };
 const move=(i:number,d:number)=>{const next=[...order];const j=i+d;if(j<0 || j>=next.length)return;[next[i],next[j]]=[next[j],next[i]];setOrder(next);};
 const numeric=(label:string,value:number,onChange:(n:number)=>void)=><label className="text-xs flex flex-col gap-1">{label}<input type="number" aria-label={label} min={0} step={.1} className={cls+" w-24"} value={value} onChange={e=>onChange(Number(e.target.value))}/></label>;
 return <section aria-label="专业提示词多轨时间轴" className="max-h-[30vh] min-h-32 overflow-y-auto border-t border-studio-border bg-studio-panel shrink-0 p-2 space-y-1.5">
  <header className="flex flex-wrap gap-2 items-center text-xs"><b>时间轴</b><span>F{s.selectedFrame} · {(s.selectedFrame/fps).toFixed(2)}s · {fps}fps</span><input className="flex-1 min-w-10" type="range" aria-label="逐帧时间轴定位" min={0} max={Math.max(0,shots.reduce((a,x)=>a+x.frame_count,0)-1)} value={s.selectedFrame} onChange={e=>{const f=Number(e.target.value);s.setSelectedFrame(f);const shot=shots.find(x=>f>=x.start_frame&&f<=x.end_frame);if(shot)s.setSelectedShotId(shot.shot_id);}}/>{!sourceOnly && <button className={cls} data-testid="render-all-shots-btn" disabled={!!busy || !pid || !shots.length} onClick={runAllVideos}>按序生成全部镜头</button>}<button className={cls} disabled={!pid} onClick={saveTimeline}>保存时间轴</button><button className={cls} data-testid="toggle-sound-export-btn" onClick={showOptions}>配音与导出设置</button><button className={cls} data-testid="export-master-btn" disabled={!!busy || !pid || !ready || !shots.length} onClick={exportMaster}>{busy==="export"?"真实导出中…":"合成完整成片"}</button>{download && <><a className={cls} data-testid="download-master-link" href={download} download>下载成片</a><button className={cls} data-testid="push-douyin-draft-btn" onClick={()=>sendToSocialDraft("douyin")}>存抖音草稿</button><button className={cls} data-testid="push-xhs-draft-btn" onClick={()=>sendToSocialDraft("xiaohongshu")}>存小红书草稿</button></>}</header>
  {(readError || (pid && !ready)) && <WorkspaceFeedback busy={!readError} error={readError} message="正在读取时间轴…" retry={()=>setRetry(v=>v+1)}/>}
  <WorkspaceFeedback error={actionError} busy={!!busy} message={busy === "export" ? "正在编码成片并校验文件…" : busy ? "正在生成所选镜头…" : undefined}/>
  <p className="text-[10px] text-studio-muted">镜头文本原生生效范围为整镜。帧规划和时间区间会编入整镜文本条件，无法保证精确到指定帧。重做关键帧后需重做视频才进入成片。</p>
  <div className="flex gap-2 overflow-x-auto">{!shots.length?<p className="text-xs text-studio-muted p-4">尚无正式时间轴。先完成导演分镜或采用授权剪辑素材。</p>:order.map((id,index)=>{const shot=shots.find(x=>x.shot_id===id);if(!shot)return null;const versions=takes.filter(t=>t.shot_id===id && t.kind==="video");const keyframes=takes.filter(t=>t.shot_id===id && t.kind==="keyframe");const frame=keyframes.find(t=>t.take_id===selection[id+":keyframe"]);return <article key={id} className={`min-w-64 max-w-72 rounded border p-2 space-y-1 text-xs ${s.selectedShotId===id?"border-studio-accent":"border-studio-border"}`} onClick={()=>{s.setSelectedShotId(id);s.setSelectedFrame(shot.start_frame);}}><header className="flex justify-between"><b>{index+1}. {id} · {shot.duration_s}s</b><span><button title="前移镜头" onClick={()=>move(index,-1)}>↑</button> <button title="后移镜头" onClick={()=>move(index,1)}>↓</button></span></header>{!!impacted[id] && <p className="text-studio-amber">参考资产已变化，请检查并独立重做此镜头</p>}<p className="truncate" title={shot.director_note}>{shot.director_note}</p>{!sourceOnly && <><div className="flex gap-1 items-center"><span>关键帧轨</span>{frame && <img src={frame.url} className="h-12"/>}<button className={cls} disabled={!!busy} onClick={()=>run(id,"keyframe")}>独立重做</button></div><select className={cls+" w-full"} aria-label={`${id}关键帧版本`} value={selection[id+":keyframe"] || ""} onChange={e=>{const take=keyframes.find(t=>t.take_id===e.target.value);if(take)choose(take);}}><option value="">尚无采用关键帧</option>{keyframes.map((t,i)=><option key={t.take_id} value={t.take_id}>关键帧 {i+1} · 提示词 v{t.prompt_version}</option>)}</select><div className="flex gap-1 items-center"><span>视频轨</span><button className={cls} data-testid={`regen-shot-${id}`} disabled={!!busy} onClick={()=>run(id,"video")}>{busy===`${id}:video`?"推理中…":"真实生成 / 重做"}</button></div></>}<select aria-label={`${id}采用视频版本`} className={cls+" w-full"} value={selection[id+":video"] || ""} onChange={e=>{const take=versions.find(t=>t.take_id===e.target.value);if(take)choose(take);}}><option value="">尚无有效采用版本</option>{versions.map((t,i)=><option key={t.take_id} value={t.take_id}>版本 {i+1} · 提示词 {t.prompt_version ?? "授权素材"}</option>)}</select><div className="flex gap-1">{numeric("入点秒",trims[id]?.in_s || 0,n=>setTrims({...trims,[id]:{in_s:n,out_s:trims[id]?.out_s || shot.duration_s}}))}{numeric("出点秒",trims[id]?.out_s || shot.duration_s,n=>setTrims({...trims,[id]:{in_s:trims[id]?.in_s || 0,out_s:n}}))}</div><div className="text-[10px] text-studio-muted">提示词轨 · v{s.promptTimeline?.cursor_version} · {shot.intervals.length} 个可编辑区间</div><div className="flex gap-1"><button className={cls} onClick={()=>{const t=versions.find(t=>t.take_id===selection[id+":video"]);if(t)s.setField("previewUrl",t.url);}}>预览采用镜头</button><button className={cls} data-testid={`review-shot-${id}`} disabled={!selection[id+":video"]} onClick={()=>reviewTake(id,selection[id+":video"])}>审片确认</button></div></article>;})}</div>
  {options && <div className="border-t border-studio-border pt-2 space-y-2"><div className="flex flex-wrap gap-2 text-xs"><label>输出比例<select aria-label="输出比例" className={cls} value={aspect} onChange={e=>setAspect(e.target.value)}><option value="16:9">16∶9 横屏</option><option value="9:16">9∶16 竖屏</option><option value="1:1">1∶1 方形</option></select></label><label>高清方法<select aria-label="高清方法" className={cls} value={enhancement} onChange={e=>setEnhancement(e.target.value)}><option value="ai">实际 AI 增强</option><option value="lanczos">Lanczos 重采样（4K仍要求AI）</option></select></label><label>转场<select aria-label="转场" className={cls} value={transition} onChange={e=>setTransition(e.target.value)}><option value="cut">硬切</option><option value="fade_black">淡入淡出至黑场</option></select></label><span>编辑后点“保存时间轴”，导出也会保存。</span></div><div className="flex flex-wrap gap-2"><label className="text-xs">配乐轨<select aria-label="时间轴配乐" className={cls+" ml-2"} value={musicId} onChange={e=>setMusicId(e.target.value)}><option value="">不配乐</option>{music.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}</select></label>{numeric("音乐音量",gain,setGain)}{numeric("原声音量",original,setOriginal)}{numeric("配乐入点",musicIn,setMusicIn)}{numeric("配乐出点（0至结尾）",musicOut,setMusicOut)}{numeric("时间轴起点",musicStart,setMusicStart)}{numeric("淡入秒",fadeIn,setFadeIn)}{numeric("淡出秒",fadeOut,setFadeOut)}</div>{pid && <SoundTimeline key={pid} projectId={pid} clips={settings().clips} characters={(s.promptTimeline?.state.layers?.["4_character_scene_bible"] as any)?.characters || []} bibleShots={(s.promptTimeline?.state.layers?.["4_character_scene_bible"] as any)?.shots || []} music={music} initialMusicId={musicId} saveEdit={()=>req(`${base(pid)}/edit`,{method:"PUT",body:JSON.stringify(settings())})} onAdopt={id=>{setSoundMixId(id);s.setField("statusBanner","已采用完整声音工程。导出将按采用镜头及入出点校验混音。");}} onStatus={message=>s.setField("statusBanner",message)}/>}<label className="block text-xs"><input aria-label="导出采用声音工程" type="checkbox" checked={!!soundMixId} onChange={event=>{if(!event.target.checked)setSoundMixId("");}}/> 导出采用声音工程混音</label>{musicId && <div className="bg-studio-accent/20 border border-studio-accent rounded p-1 text-[10px]">音频轨 · 起于 {musicStart}s · 入点 {musicIn}s · 音量 {gain} · 淡入 {fadeIn}s / 淡出 {fadeOut}s<audio src={music.find(a=>a.id===musicId)?.url} controls className="h-8 w-full"/></div>}<textarea aria-label="成片字幕SRT" rows={2} className={cls+" w-full"} placeholder="可选 SRT 字幕，导出时实际烧录" value={subtitles} onChange={e=>setSubtitles(e.target.value)}/><p className="text-[10px] text-studio-amber">1080p / 2K 可选真实 AI 增强或重采样，4K 调用 AI 超分引擎；完整记录实际方法。全部需要最终解码及人工内容验收。</p></div>}
 </section>;
};

import React, { useEffect, useState } from "react";
import { GitCompare, Redo2, Save, Sparkles, Undo2 } from "lucide-react";
import { api, req } from "../api/client";
import type { FilmSkill, FrameInspection } from "../types/studio";
import {base,isCurrent} from "../api/workbench";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

interface PromptInspectorProps {
  skills: FilmSkill[];
}

export const PromptInspector: React.FC<PromptInspectorProps> = ({ skills }) => {
  const {
    activeProjectId,
    selectedFrame,
    selectedShotId,
    promptTimeline,
    setPromptTimeline,
    setField,
  } = useWorkbenchStore();

  const [tab, setTab] = useState<"prompt" | "skills">("prompt");
  const [inspection, setInspection] = useState<FrameInspection | null>(null);
  const [frameDesc, setFrameDesc] = useState("");
  const [shotPrompt, setShotPrompt] = useState("");
  const [diffText, setDiffText] = useState("");
  const [busy, setBusy] = useState(false);
  const [imagePrompt,setImagePrompt]=useState("");
  const [conditioningMode, setConditioningMode] = useState("first_frame");
  const [intervalPrompt,setIntervalPrompt]=useState("");
  const [intervalStart,setIntervalStart]=useState(0),[intervalEnd,setIntervalEnd]=useState(1);
  const [actual,setActual]=useState<any>(null);
  const [frameUrl,setFrameUrl]=useState("");
  useEffect(()=>{let cancelled=false;
    const hasShots=Boolean(promptTimeline?.state?.shots?.length);
    if(!activeProjectId || !hasShots){setActual(null);setFrameUrl("");return;}
    const load=async()=>{
      const d=await req<any>(`${base(activeProjectId)}/frame-context?frame_index=${selectedFrame}`);
      if(!cancelled){setActual(d.actual_request);setFrameUrl(d.frame_url || "");}
    };
    load().catch(()=>{if(!cancelled){setActual(null);setFrameUrl("");}});
    const timer=setInterval(()=>load().catch(()=>{}),5000);
    return()=>{cancelled=true;clearInterval(timer);};
  },[activeProjectId,selectedFrame,promptTimeline]);

  const activeShot =
    promptTimeline?.state.shots.find((s) => s.shot_id === selectedShotId) ||
    promptTimeline?.state.shots[0] ||
    null;

  useEffect(() => {
    setConditioningMode(String(activeShot?.model_params.conditioning_mode || "first_frame"));
  }, [activeProjectId, selectedShotId, promptTimeline]);

  useEffect(() => {
    if (!activeProjectId || !promptTimeline) {
      setInspection(null);
      setFrameDesc("");
      setShotPrompt("");
      return;
    }
    let cancelled = false;
    api
      .inspectFrame(activeProjectId, selectedFrame)
      .then((res) => {
        if (cancelled) return;
        setInspection(res);
        setFrameDesc(res.expected_frame_description);
        setShotPrompt(res.shot_prompt);
        setImagePrompt(res.image_prompt || "");
        setIntervalPrompt(res.active_interval?.prompt || "");
        setIntervalStart(res.active_interval?.start_s || 0);
        setIntervalEnd(res.active_interval?.end_s || 1);
      })
      .catch(() => {
        if (!cancelled) setInspection(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeProjectId, selectedFrame, promptTimeline]);

  const handleSaveFrame = async () => {
    if (!activeProjectId || !frameDesc.trim()) return;
    setBusy(true);
    try {
      const updated = await api.editFrame(activeProjectId, selectedFrame, frameDesc.trim());
      if(isCurrent(activeProjectId)){setPromptTimeline(updated);
      setField("statusBanner", `已更新第 ${selectedFrame} 帧规划（版本 v${updated.cursor_version}）`);}
    } finally {
      setBusy(false);
    }
  };

  const handleSaveShot = async () => {
    if (!activeProjectId || !activeShot || !shotPrompt.trim()) return;
    setBusy(true);
    try {
      const updated = await api.editShot(activeProjectId, activeShot.shot_id, {
        shot_prompt: shotPrompt.trim(),
        model_params: {...activeShot.model_params, conditioning_mode: conditioningMode},
      });
      if(isCurrent(activeProjectId)){setPromptTimeline(updated);
      setField("statusBanner", `已更新镜头 ${activeShot.shot_id} 提示词（版本 v${updated.cursor_version}）`);}
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = async () => {
    if (!activeProjectId) return;
    const updated = await api.undoPrompt(activeProjectId);
    if(isCurrent(activeProjectId))setPromptTimeline(updated);
    if(isCurrent(activeProjectId))setField("statusBanner", `已撤销至提示词版本 v${updated.cursor_version}`);
  };

  const handleRedo = async () => {
    if (!activeProjectId) return;
    const updated = await api.redoPrompt(activeProjectId);
    if(isCurrent(activeProjectId))setPromptTimeline(updated);
    if(isCurrent(activeProjectId))setField("statusBanner", `已重做至提示词版本 v${updated.cursor_version}`);
  };

  const handleDiff = async () => {
    if (!activeProjectId || !promptTimeline || promptTimeline.cursor_version < 2) return;
    const res = await api.diffPrompt(
      activeProjectId,
      promptTimeline.cursor_version - 1,
      promptTimeline.cursor_version,
    );
    setDiffText(
      res.diffs.length
        ? res.diffs.map((d) => `${d.shot_id}:\n${d.unified_diff.join("\n")}`).join("\n\n")
        : "两个版本编译后的推理请求一致",
    );
  };

  return (
    <aside className="w-80 border-l border-studio-border bg-studio-panel flex flex-col shrink-0 overflow-hidden">
      <div className="p-2 border-b border-studio-border flex items-center gap-1">
        <button
          type="button"
          onClick={() => setTab("prompt")}
          className={`flex-1 py-1.5 rounded text-xs font-medium ${
            tab === "prompt"
              ? "bg-studio-elevated text-studio-text border border-studio-border"
              : "text-studio-muted hover:text-studio-text"
          }`}
        >
          提示词与帧规划
        </button>
        <button
          type="button"
          onClick={() => setTab("skills")}
          className={`flex-1 py-1.5 rounded text-xs font-medium flex items-center justify-center gap-1 ${
            tab === "skills"
              ? "bg-studio-elevated text-studio-text border border-studio-border"
              : "text-studio-muted hover:text-studio-text"
          }`}
        >
          <Sparkles className="w-3.5 h-3.5 text-studio-amber" />
          影视 Skills ({skills.length})
        </button>
      </div>

      {tab === "prompt" ? (
        <div className="flex-1 overflow-y-auto p-3 space-y-3 text-xs">
          {!promptTimeline ? (
            <div className="p-4 rounded bg-studio-bg border border-studio-border text-studio-muted leading-relaxed">
              在中央工作区点击「编译导演分镜与提示词」后，可在此检视任意帧的时间码、修改单帧规划、镜头提示词、对比版本 Diff 并执行撤销/重做。
            </div>
          ) : (
            <>
              <div className="flex items-center justify-between gap-1">
                <span className="font-mono text-[11px] text-studio-amber">
                  v{promptTimeline.cursor_version} / v{promptTimeline.current_version}
                </span>
                <div className="flex items-center gap-1">
                  <button
                    type="button"
                    data-testid="prompt-undo-btn"
                    disabled={!promptTimeline.can_undo}
                    onClick={handleUndo}
                    className="p-1.5 rounded bg-studio-bg border border-studio-border disabled:opacity-40"
                    title="撤销 (Ctrl+Z)"
                  >
                    <Undo2 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    data-testid="prompt-redo-btn"
                    disabled={!promptTimeline.can_redo}
                    onClick={handleRedo}
                    className="p-1.5 rounded bg-studio-bg border border-studio-border disabled:opacity-40"
                    title="重做 (Ctrl+Y)"
                  >
                    <Redo2 className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    data-testid="prompt-diff-btn"
                    disabled={promptTimeline.cursor_version < 2}
                    onClick={handleDiff}
                    className="p-1.5 rounded bg-studio-bg border border-studio-border disabled:opacity-40"
                    title="对比相邻版本 Diff"
                  >
                    <GitCompare className="w-3.5 h-3.5" />
                  </button>
                </div>
              </div>

              {inspection && (
                <div className="p-2.5 rounded bg-studio-bg border border-studio-border space-y-2">
                  <div className="flex items-center justify-between font-mono text-[11px]">
                    <span className="text-studio-accent">
                      Frame #{inspection.frame_index} · {inspection.shot_id}
                    </span>
                    <span className="text-studio-muted">{inspection.timecode}</span>
                  </div>
                  <div className="text-[10px] font-mono text-studio-emerald">
                    控制模式: {inspection.compiled_request.control_mode}
                  </div>
                  <label className="block space-y-1">
                    <span className="text-[11px] text-studio-muted">该帧预期规划（编入整镜文本条件）</span>
                    <textarea
                      rows={3}
                      value={frameDesc}
                      onChange={(e) => setFrameDesc(e.target.value)}
                      className="w-full rounded bg-studio-panel border border-studio-border p-2 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
                    />
                  </label>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleSaveFrame}
                    className="w-full h-7 rounded bg-studio-accent hover:bg-studio-accent/90 text-white text-xs font-medium flex items-center justify-center gap-1"
                  >
                    <Save className="w-3.5 h-3.5" />
                    保存帧规划并重新编译请求
                  </button>
                </div>
              )}

              {frameUrl && <img src={frameUrl} alt="采用镜头的实际帧画面" className="w-full rounded"/>}
              <p className="text-[10px] text-studio-amber">文本控制范围为整镜。帧与区间规划没有模型原生逐帧约束。</p>
              {activeShot && (
                <div className="p-2.5 rounded bg-studio-bg border border-studio-border space-y-2">
                  <label className="block">图片生成提示词<textarea aria-label="图片生成提示词" rows={3} value={imagePrompt} onChange={e=>setImagePrompt(e.target.value)} className="bg-studio-panel border border-studio-border w-full p-2"/></label>
                  <button disabled={busy} className="border border-studio-border rounded p-1" onClick={async()=>{try{const tl=await req<any>(`${base(activeProjectId)}/image-prompt`,{method:"POST",body:JSON.stringify({shot_id:activeShot.shot_id,image_prompt:imagePrompt})});if(isCurrent(activeProjectId))setPromptTimeline(tl);}catch(e){setField("statusBanner",String(e));}}}>保存图片提示词</button>
                  <label className="block space-y-1">
                    <span>视频参考条件</span>
                    <select aria-label="视频参考条件" value={conditioningMode} onChange={event => setConditioningMode(event.target.value)} className="w-full bg-studio-panel border border-studio-border p-1">
                      <option value="first_frame">采用关键帧作为首帧</option>
                      <option value="reference_only">采用关键帧作为参考图</option>
                    </select>
                  </label>
                  <div className="font-mono text-[11px] text-studio-text">
                    镜头 {activeShot.shot_id} 模型提示词（{activeShot.duration_s}s）
                  </div>
                  <textarea
                    rows={4}
                    aria-label="视频生成提示词"
                    value={shotPrompt}
                    onChange={(e) => setShotPrompt(e.target.value)}
                    className="w-full rounded bg-studio-panel border border-studio-border p-2 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
                  />
                  <button
                    type="button"
                    disabled={busy}
                    onClick={handleSaveShot}
                    className="w-full h-7 rounded bg-studio-elevated hover:bg-studio-accent border border-studio-border text-xs font-medium"
                  >
                    保存镜头提示词
                  </button>

                  <div className="pt-1 border-t border-studio-border">
                    <div className="text-[10px] text-studio-muted mb-1">
                      待提交给 {activeShot.compiled_request.engine} 的编译提示词
                    </div>
                    <pre className="p-2 rounded bg-studio-panel text-[10px] font-mono text-studio-text/80 whitespace-pre-wrap break-words max-h-32 overflow-y-auto">
                      {activeShot.compiled_request.positive_prompt}
                    </pre>
                  </div>
                </div>
              )}

              {activeShot && <div className="space-y-1"><label>时间区间规划<textarea aria-label="时间区间提示词" rows={2} className="w-full bg-studio-bg border border-studio-border p-2" value={intervalPrompt} onChange={e=>setIntervalPrompt(e.target.value)}/></label><div className="flex gap-1"><input aria-label="区间开始秒" type="number" className="w-20 bg-studio-bg" value={intervalStart} onChange={e=>setIntervalStart(Number(e.target.value))}/><input aria-label="区间结束秒" type="number" className="w-20 bg-studio-bg" value={intervalEnd} onChange={e=>setIntervalEnd(Number(e.target.value))}/><button className="border p-1 rounded" onClick={async()=>{try{const tl=await api.editInterval(activeProjectId,activeShot.shot_id,intervalStart,intervalEnd,intervalPrompt);if(isCurrent(activeProjectId))setPromptTimeline(tl);}catch(e){setField("statusBanner",String(e));}}}>保存区间</button></div><div className="text-[10px]">参考素材需在左侧绑定到项目或本镜头</div></div>}
              <details><summary>已采用版本实际模型输入</summary><pre className="text-[10px] whitespace-pre-wrap break-all">{actual?JSON.stringify(actual,null,2):"尚无采用版本的实际推理请求"}</pre></details>
              {diffText && (
                <pre className="p-2 rounded bg-studio-bg border border-studio-amber/40 text-[10px] font-mono text-studio-amber whitespace-pre-wrap max-h-40 overflow-y-auto">
                  {diffText}
                </pre>
              )}
            </>
          )}
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto p-3 space-y-1.5">
          {skills.map((s) => (
            <div
              key={s.skill_id}
              className="p-2 rounded bg-studio-bg border border-studio-border flex items-center justify-between gap-2"
            >
              <div className="min-w-0">
                <div className="text-xs font-medium text-studio-text truncate">{s.title_zh}</div>
                <div className="text-[10px] font-mono text-studio-muted truncate">
                  {s.skill_id} · v{s.version} · {s.category}
                </div>
              </div>
              <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-studio-emerald/15 text-studio-emerald shrink-0">
                已注册
              </span>
            </div>
          ))}
        </div>
      )}
    </aside>
  );
};

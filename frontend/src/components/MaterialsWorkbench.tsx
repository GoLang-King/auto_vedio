import { useRef, useState } from "react";
import { req } from "../api/client";
import { action, base, ensureProject, isCurrent, type Asset } from "../api/workbench";
import { useWorkbenchStore } from "../store/useWorkbenchStore";
import type { PromptTimelineData } from "../types/studio";
import { WorkspaceFeedback } from "./WorkspaceFeedback";

type Segment = {
  id: string; asset_id: string; start: number; end: number; name: string;
  preview_text?: string; text?: string; url?: string; person_match?: boolean; face_similarity?: number;
};
const field = "w-full rounded border border-studio-border bg-studio-bg px-3 py-2 text-xs";
const button = "rounded bg-studio-accent px-3 py-2 text-xs disabled:opacity-40";
const fromSource = (asset: Asset) => asset.bindings.some(b => b.purpose === "source");

export function MaterialsWorkbench() {
  const topic = useWorkbenchStore(s => s.materialTopic);
  const project = useWorkbenchStore(s => s.activeProjectId);
  const setField = useWorkbenchStore(s => s.setField);
  const setTimeline = useWorkbenchStore(s => s.setPromptTimeline);
  const [subtitle, setSubtitle] = useState("");
  const [portrait, setPortrait] = useState("");
  const [readingPortrait, setReadingPortrait] = useState(false);
  const reader = useRef<FileReader | null>(null);
  const [selection, setSelection] = useState<{ project: string; clips: Segment[]; chosen: string[] }>();
  const [sample, setSample] = useState<Segment>();
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const clips: Segment[] = selection?.project === project ? selection.clips : [];
  const chosen: string[] = selection?.project === project ? selection.chosen : [];

  const run = async (mode: "analyze" | "timeline") => {
    if (running.current) return;
    if (!topic.trim()) { setError("请先输入剪辑主题。"); return; }
    running.current = true;
    setBusy(true);
    setError("");
    setMessage(mode === "analyze" ? "正在分析素材切点与字幕…" : "正在编排所选片段…");
    let pid = "";
    try {
      pid = await ensureProject();
      if (!isCurrent(pid)) return;
      const assets = (await req<Asset[]>(`${base(pid)}/assets`)).filter(fromSource);
      if (!isCurrent(pid)) return;
      const ids = assets.filter(a => a.kind === "video" || (mode === "timeline" && a.kind === "image")).map(a => a.id);
      if (!ids.length) throw new Error("请先从素材中心上传并采用素材，再继续剪辑。");
      if (mode === "analyze") {
        const result = await action(pid, "/source-analysis", { asset_ids: ids, topic, subtitle_text: subtitle, portrait });
        if (isCurrent(pid)) {
          const candidates: Segment[] = Array.isArray(result.segments) ? result.segments : [];
          setSample(undefined);
          setSelection({ project: pid, clips: candidates, chosen: candidates.filter(s => !portrait || s.person_match).map(s => s.id) });
          setMessage(candidates.length ? `已分析 ${candidates.length} 个候选片段，请预览并选择。` : "未找到候选片段，请检查素材或放宽人物条件。");
        }
      } else {
        if (chosen.length > 180) throw new Error("单次最多编排 180 个镜头，请缩小选择。");
        if (portrait && !clips.length) throw new Error("请先按人物分析并勾选镜头。");
        if (clips.length && !chosen.length) throw new Error("请至少勾选 1 个候选片段；全部取消时不会采用整段素材。");
        const timeline = await req<PromptTimelineData>(`${base(pid)}/edit-sources`, {
          method: "POST", body: JSON.stringify({
            topic, asset_ids: ids, explicit_selection: clips.length > 0,
            segments: clips.filter(s => chosen.includes(s.id)).map(s => ({ asset_id: s.asset_id, start_s: s.start, end_s: s.end })),
          }),
        });
        if (isCurrent(pid)) {
          setTimeline(timeline);
          setMessage("已将素材加入时间轴。可调整顺序和入出点，再导出成片。");
        }
      }
    } catch (cause) {
      if (!pid || isCurrent(pid)) {
        setMessage("");
        setError(cause instanceof Error ? cause.message : "操作未完成，请重试。");
      }
    } finally {
      running.current = false;
      setBusy(false);
    }
  };

  return (
    <section className="space-y-3" aria-busy={busy} data-testid="workbench-materials">
      <p className="text-xs text-studio-muted">上传并采用素材 → 分析和选择片段 → 编排时间轴 → 导出</p>
      <input data-testid="materials-topic-input" aria-label="剪辑主题" className={field} placeholder="输入剪辑主题" value={topic} onChange={event => setField("materialTopic", event.target.value)} />
      <textarea aria-label="源素材字幕SRT或VTT" className={field} rows={2} placeholder="可选源字幕，用于镜头候选分析" value={subtitle} onChange={event => setSubtitle(event.target.value)} />
      <label className="block text-xs text-studio-muted">
        按人物找镜头 · 可选单人正脸照（本机匹配）
        <input type="file" accept="image/jpeg,image/png,image/webp" disabled={busy} onChange={event => {
          reader.current?.abort();
          setPortrait("");
          setSelection(undefined);
          setSample(undefined);
          setError("");
          setMessage("");
          setReadingPortrait(false);
          const file = event.target.files?.[0];
          if (!file) return;
          if (file.size > 4_000_000) { event.target.value = ""; setError("图片请小于 4 MB。"); return; }
          const fileReader = new FileReader();
          reader.current = fileReader;
          setReadingPortrait(true);
          fileReader.onload = () => { setPortrait(String(fileReader.result).split(",")[1]); setReadingPortrait(false); };
          fileReader.onerror = () => { setError("无法读取图片，请重新选择。"); setReadingPortrait(false); };
          fileReader.readAsDataURL(file);
        }} />
      </label>
      <button type="button" disabled={busy || readingPortrait} className={button} onClick={() => run("analyze")}>
        {portrait ? "查找此人出现的镜头" : "分析完整镜头与字幕候选片段"}
      </button>
      {!!clips.length && <span className="ml-2 text-xs">已选 {chosen.length} / {clips.length}</span>}
      {sample?.url && selection?.project === project && <video controls className="mx-auto max-h-64" key={sample.id} src={`${sample.url}#t=${sample.start},${sample.end}`} />}
      <div className="max-h-60 overflow-auto">
        {clips.map(s => (
          <div key={s.id} className="flex gap-3 py-1 text-xs">
            <label className="flex flex-1 gap-2">
              <input type="checkbox" checked={chosen.includes(s.id)} disabled={busy} onChange={event => {
                const select = event.target.checked;
                setSelection(current => current && { ...current, chosen: select ? [...current.chosen, s.id] : current.chosen.filter(id => id !== s.id) });
              }} />
              {s.name} · {s.start}–{s.end}s · {s.preview_text || s.text || "实际切点边界"}
              {portrait && (s.face_similarity == null ? "未检出脸" : `相似度 ${s.face_similarity}`)}
            </label>
            {s.url && <button type="button" className={button} onClick={() => setSample(s)}>预览该镜</button>}
          </div>
        ))}
      </div>
      <button type="button" data-testid="compile-director-btn" disabled={busy || readingPortrait} className={button} onClick={() => run("timeline")}>
        将已采用素材编排至剪辑时间轴
      </button>
      <WorkspaceFeedback busy={busy} message={message} error={error} />
    </section>
  );
}

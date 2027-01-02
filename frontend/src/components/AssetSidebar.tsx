import {HistoryBin,useHistoryBin} from "./HistoryBin";
import {platforms, providerIds, queryText, previewFailure} from "./mediaPolicy";
import React, { useEffect, useRef, useState } from "react";
import { HttpError, req } from "../api/client";
import { action, Asset, base, ensureProject, isCurrent } from "../api/workbench";
import { useWorkbenchStore } from "../store/useWorkbenchStore";
import type { PromptTimelineData } from "../types/studio";

interface Props {
  tasks: Array<Record<string, unknown>>;
  onSelectHistoryTask: (id: string) => void;
}
type Card = Record<string, any>;
const css = "rounded border border-studio-border bg-studio-bg p-2 text-xs w-full";
const btn = "rounded border border-studio-border bg-studio-elevated px-2 py-1 text-xs disabled:opacity-40";

const musicProviders: string[][] = [
  ["openverse_music", "Openverse 开放音乐"],
  ["internet_archive_music", "Internet Archive 音频"],
  ["local_audio_library", "本地音乐库"],
];
const options: Record<string, string[][]> = {
  video: platforms,
  reference: platforms,
  music: musicProviders,
};

const proxyMedia = (url?: string, platform?: string) => {
  if (!url) return "";
  const raw = String(url).trim();
  if (!raw || raw.startsWith("/") || raw.startsWith("blob:") || raw.startsWith("data:")) return raw;
  const needProxy = /(hdslb\.com|bilibili\.com|bilivideo\.|douyinvod\.com|douyinpic\.com|byteimg\.com|snssdk\.com|zjcdn\.com|ibytedtos\.com|ytimg\.com)/i.test(raw);
  if (!needProxy) return raw;
  const plat = platform || (/hdslb|bili/i.test(raw) ? "bilibili" : "douyin");
  return `/api/media/proxy?url=${encodeURIComponent(raw)}&platform=${encodeURIComponent(plat)}`;
};

export const AssetSidebar: React.FC<Props> = () => {
  const s = useWorkbenchStore();
  const [tab, setTab] = useState("materials"),
    kind: string = "video",
    [query, setQuery] = useState("");
  const [sources, setSources] = useState<string[]>(providerIds);
  const [items, setItems] = useState<Card[]>([]),
    [library, setLibrary] = useState<Asset[]>([]),
    [allHistory, setHistory] = useState<Card[]>([]);
  const bin = useHistoryBin(s.activeWorkbench);
  const history = allHistory.filter(h=>!bin.hidden.includes(h.project_id));
  const [error, setError] = useState(""),
    [searching, setSearching] = useState(false),
    [busy, setBusy] = useState(false);
  const [rights, setRights] = useState(false),
    [purpose, setPurpose] = useState("style"),
    [target, setTarget] = useState("project");
  const [musicLibrary, setMusicLibrary] = useState<Card[]>([]);
  const [preview, setPreview] = useState<Card | null>(null),
    [attempts, setAttempts] = useState<Card[]>([]);
  const [refs, setRefs] = useState<Card[]>([]),
    [dimensions, setDimensions] = useState(["color", "rhythm"]),
    [report, setReport] = useState<Card | null>(null),
    [notes, setNotes] = useState("");
  const [directDl, setDirectDl] = useState<Card | null>(null);
  const seq = useRef(0),
    abort = useRef<AbortController>();
  const historySeq = useRef(0);

  useEffect(
    () => () => {
      historySeq.current++;
    },
    [],
  );

  const type = tab === "reference" ? "reference" : tab === "music" ? "music" : kind;
  const refresh = async (pid: string) => {
    const [a, r] = await Promise.all([
      req<Asset[]>(`${base(pid)}/assets`),
      req<{ references: Card[] }>(`${base(pid)}/references`),
    ]);
    if (isCurrent(pid)) {
      setLibrary(a);
      setRefs(r.references || []);
    }
  };

  useEffect(() => {
    seq.current++;
    abort.current?.abort();
    setItems([]);
    setPreview(null);
    setError("");
    setAttempts([]);
    setSearching(false);
    return () => {
      seq.current++;
      abort.current?.abort();
    };
  }, [type, s.activeProjectId, sources.join(",")]);

  useEffect(() => {
    if (s.activeProjectId) refresh(s.activeProjectId).catch(() => {});
    else {
      setLibrary([]);
      setRefs([]);
    }
  }, [s.activeProjectId]);

  useEffect(() => {
    req<Card[]>(`/api/workbench/projects?workbench=${s.activeWorkbench}`)
      .then((h) => setHistory(Array.isArray(h) ? h : []))
      .catch(() => {});
  }, [s.activeWorkbench, s.activeProjectId, tab]);

  useEffect(() => {
    if (!directDl || !["queued", "running"].includes(directDl.status)) return;
    const t = setTimeout(() => {
      req<Card>(`/api/v16/downloads/${directDl.download_id}`).then(setDirectDl).catch(() => {});
    }, 900);
    return () => clearTimeout(t);
  }, [directDl]);

  const changeTab = (t: string) => {
    setTab(t);
    const ty = t === "reference" ? "reference" : t === "music" ? "music" : kind;
    setSources(options[ty]?.slice(0, ty === "music" ? 2 : 3).map((o) => o[0]) || []);
  };

  const search = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim() || !sources.length) {
      setError("请输入关键词并至少选择一个来源（未勾选来源不会发起任何请求）");
      return;
    }
    abort.current?.abort();
    const controller = new AbortController();
    abort.current = controller;
    const ticket = ++seq.current;
    setSearching(true);
    setError("");
    setItems([]);
    setAttempts([]);
    try {
      let data: Card = {};
      let found: Card[] = [];
      if (type === "music") {
        data = await req<Card>("/api/v16/assets/search", {
          method: "POST",
          signal: controller.signal,
          body: JSON.stringify({ asset_type: "music", query, selected_providers: sources, limit_per_provider: 8 }),
        });
        found = data.results || [];
      } else {
        // V16 统一多源意图展开检索（不再错误走到 /api/crawler/music/search！）
        data = await req<Card>("/api/v16/search", {
          method: "POST",
          signal: controller.signal,
          body: JSON.stringify({ kind: type, query: queryText(query), selected_sources: sources, limit_per_source: 8 }),
        });
        found = data.results || data.items || [];
      }
      if (ticket !== seq.current) return;
      setItems(found);
      const reports = data.providers || data.attempts;
      setAttempts(Array.isArray(reports) ? reports : []);
      setError(
        data.notice ||
          (data.warnings || []).join("；") ||
          (!found.length ? (type === "music" ? "所选合法音乐源暂无匹配结果，可切换关键词或上传本地音频。" : "所选来源没有返回匹配结果。可切换抖音/B站/YouTube或粘贴链接。") : ""),
      );
    } catch (e) {
      if (ticket === seq.current && !controller.signal.aborted) setError(String(e));
    } finally {
      if (ticket === seq.current) setSearching(false);
    }
  };

  // 纯下载：绝不调用 ensureProject()，零新建项目！
  const downloadOnly = async (card: Card) => {
    setError("");
    try {
      const j = await req<Card>("/api/v16/downloads", {
        method: "POST",
        body: JSON.stringify({
          url: card.page_url || card.reference_url || card.url,
          provider: card.provider || card.source || "bilibili",
          title: card.title || card.name || "media",
          kind: type === "image" ? "image" : "video",
          quality: type === "image" ? "original" : "720p",
          stream_url: card.stream_url || "",
          stream_urls: card.stream_urls || [],
        }),
      });
      setDirectDl(j);
    } catch (e) {
      setError(String(e));
    }
  };

  const guarded = async (fn: (pid: string) => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      const pid = await ensureProject();
      await fn(pid);
      if (isCurrent(pid)) await refresh(pid);
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const adopt = async (card: Card, forceRef = false) =>
    guarded(async (pid) => {
      if (!rights) throw new Error("请核对来源授权并勾选使用权确认（若仅保存到本地请点『仅下载』）");
      if (type === "reference" || forceRef) {
        const created = await req<{ reference_id: string }>("/api/references/from-url", {
          method: "POST",
          body: JSON.stringify({
            url: card.url || card.page_url || card.reference_url,
            source: card.source || card.provider || "",
            title: card.title || "",
            stream_url: card.stream_url || "",
            stream_urls: card.stream_urls || [],
            vision: true,
          }),
        });
        await adoptReference(pid, created.reference_id);
      } else if (
        type === "music" &&
        card.source &&
        !String(card.provider || "").includes("verse") &&
        !String(card.provider || "").includes("wikimedia")
      ) {
        const downloaded = await req<Card>("/api/crawler/music/download", { method: "POST", body: JSON.stringify(card) });
        const a = await req<Asset>(`${base(pid)}/adopt-music`, {
          method: "POST",
          body: JSON.stringify({ music_id: downloaded.music_id, rights_confirmed: true }),
        });
        await bind(pid, a.id, "music", "project");
      } else if (["bilibili", "douyin", "youtube", "internet_archive_video"].includes(String(card.provider || card.source))) {
        // 先经 V16 下载器下载真实视频文件，再安全导入当前项目资产库
        let dl = await req<Card>("/api/v16/downloads", {
          method: "POST",
          body: JSON.stringify({
            url: card.page_url || card.reference_url || card.url,
            provider: card.provider || card.source,
            title: card.title || "video",
            kind: "video",
            quality: "720p",
            stream_url: card.stream_url || "",
            stream_urls: card.stream_urls || [],
          }),
        });
        for (let i = 0; i < 60 && ["queued", "running"].includes(dl.status); i++) {
          await new Promise((r) => setTimeout(r, 1200));
          dl = await req<Card>(`/api/v16/downloads/${dl.download_id}`);
        }
        if (dl.status !== "completed") throw new Error(dl.error || "平台视频下载未完成");
        const response = await fetch(`/api/v16/downloads/${encodeURIComponent(dl.download_id)}/file`);
        if (!response.ok) throw new HttpError(response.status, `下载文件失败（HTTP ${response.status}），请重试。`);
        const blob = await response.blob();
        const a = await req<Asset>(`${base(pid)}/upload?kind=video&name=${encodeURIComponent(dl.filename || "clip.mp4")}`, {
          method: "POST",
          headers: { "Content-Type": "application/octet-stream" },
          body: blob,
        });
        await bind(pid, a.id, s.activeWorkbench === "materials" ? "source" : purpose, target);
        setError("");
      } else {
        const a = await action(
          pid,
          "/adopt",
          {
            url: card.url,
            name: card.title || card.name,
            kind: type,
            license: card.license || "unknown",
            source: card.page_url || card.provider,
            creator: card.creator || "",
            page_url: card.page_url || "",
            license_url: card.license_url || "",
            rights_confirmed: true,
          },
          (j) => {
            if (isCurrent(pid)) setError(`下载任务 ${j.status}`);
          },
        );
        await bind(pid, a.id, type === "music" ? "music" : purpose, target);
        setError("");
      }
    });

  const bind = (pid: string, id: string, p: string, t: string) =>
    req(`${base(pid)}/assets/${id}/bind`, { method: "POST", body: JSON.stringify({ purpose: p, target: t }) });

  const adoptReference = async (pid: string, rid: string) => {
    let detail: Card = { status: "queued" };
    for (let i = 0; i < 400; i++) {
      detail = await req<Card>(`/api/references/${rid}`);
      if (["done", "failed", "error"].includes(detail.status)) break;
      if (isCurrent(pid)) setError(`参考分析 ${detail.message || detail.status}`);
      await new Promise((r) => setTimeout(r, 1800));
    }
    if (detail.status !== "done") throw new Error(detail.error || detail.message || "参考分析尚未完成");
    const existing = await req<{ references: Card[] }>(`${base(pid)}/references`);
    await req(`${base(pid)}/references`, {
      method: "PUT",
      body: JSON.stringify({ references: [...(existing.references || []).filter((r) => r.id !== rid), { id: rid, dimensions }].slice(-4) }),
    });
    if (isCurrent(pid)) {
      setReport({ id: rid, ...detail.analysis });
      setError("");
    }
  };

  const upload = async (file: File) =>
    guarded(async (pid) => {
      const suffix = file.name.split(".").pop()?.toLowerCase() || "";
      const k = file.type.startsWith("audio/") || ["wav", "mp3", "m4a", "ogg", "flac", "aac"].includes(suffix) ? "music"
        : file.type.startsWith("video/") || ["mp4", "mov", "webm"].includes(suffix) ? "video" : "image";
      const a = await req<Asset>(`${base(pid)}/upload?kind=${k}&name=${encodeURIComponent(file.name)}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      await bind(pid, a.id, tab === "reference" ? "visual_reference" : k === "music" ? "music" : s.activeWorkbench === "materials" ? "source" : purpose, target);
    });

  const analyze = async (a: Asset) =>
    guarded(async (pid) => {
      const result = await action(pid, `/assets/${a.id}/analyze`, { vision: true });
      await adoptReference(pid, result.reference_id);
    });

  const removeReference = (id: string) =>
    guarded(async (pid) => {
      await req(`${base(pid)}/references`, { method: "PUT", body: JSON.stringify({ references: refs.filter((r) => r.id !== id) }) });
    });

  const openHistory = async (id: string, title: string, metaRow?: Card) => {
    const ticket = ++historySeq.current;
    const stillCurrent = () => ticket === historySeq.current && useWorkbenchStore.getState().activeWorkbench === s.activeWorkbench;
    let timeline: PromptTimelineData | null = null;
    try {
      timeline = await req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(id)}`);
    } catch (e) {
      if (!(e instanceof HttpError && e.status === 404)) {
        if (stillCurrent()) setError(String(e));
        return;
      }
    }
    if (!stillCurrent()) return;
    s.setActiveProjectId(id);
    s.setPromptTimeline(timeline);
    s.setSelectedShotId(timeline?.state.shots[0]?.shot_id || "");
    s.setSelectedFrame(0);
    // V16 修复：恢复旧项目的真实画风、故事文案与导出成片预览地址！
    const routeGuess =
      metaRow?.v152_route ||
      (id.startsWith("novel_") && JSON.stringify(timeline || {}).includes("XIAREN")
        ? "xiaren_2d"
        : id.startsWith("production_") && JSON.stringify(timeline || {}).includes("C_THANOS")
          ? "cgi_comedy"
          : "");
    if (routeGuess) s.setField("styleRoute", routeGuess);
    const intentText = String((timeline?.state?.layers as any)?.["1_user_intent"]?.raw_intent || "");
    if (intentText) {
      if (s.activeWorkbench === "novel") s.setField("novelText", intentText);
      else if (s.activeWorkbench === "production") s.setField("productionIdea", intentText);
    }
    s.setField("previewUrl", metaRow?.master_url || "");
    s.setField("projectTitle", title);
    if (s.activeWorkbench === "materials") s.setField("materialTopic", title);
    setError("");
    s.setField("statusBanner", timeline ? `已打开 ${id}（兼容恢复）` : `已打开 ${id} · 尚无时间轴，可继续采用素材`);
  };

  return (
    <aside className="w-full min-w-0 border-b border-studio-border bg-studio-panel overflow-y-auto p-3 space-y-3">
      <div className="grid grid-cols-2 sm:grid-cols-5 gap-1">
        {[
          ["materials", "视频素材"],
          ["reference", "视觉参考"],
          ["music", "配乐(开放音频)"],
          ["history", "历史项目"],
        ].map(([v, l]) => (
          <button key={v} className={btn + (tab === v ? " border-studio-accent text-studio-accent" : "")} onClick={() => changeTab(v)}>
            {l}
          </button>
        ))}
        <button
          type="button"
          className={btn + " border-teal-600/60 text-teal-300"}
          onClick={() => {
            window.history.pushState(null, "", "/studio/media");
            window.dispatchEvent(new Event("sv:navigate"));
          }}
        >
          7类统一素材中心 →
        </button>
      </div>
      {tab === "history" ? (
        <div className="space-y-2">
          <HistoryBin bin={bin} items={allHistory.map(h=>({id:h.project_id,title:h.title||h.project_id}))}/>
          {history.length ? (
            history.map((h) => (
              <button
                key={h.project_id}
                data-project-id={h.project_id}
                title={h.project_id}
                className={css + " text-left"}
                onClick={() => openHistory(h.project_id, h.title || h.project_id, h)}
              >
                {h.title || h.project_id}
              </button>
            ))
          ) : (
            <p className="text-xs text-studio-muted">当前工作台尚无真实项目</p>
          )}
          {error && <p role="status">{error}</p>}
        </div>
      ) : (
        <>
          <div className="flex flex-wrap gap-2 text-xs">
            {options[type]?.map(([v, l]) => (
              <label key={v}>
                <input
                  type="checkbox"
                  checked={sources.includes(v)}
                  onChange={(e) => setSources(e.target.checked ? [...sources, v] : sources.filter((x) => x !== v))}
                />{" "}
                {l}
              </label>
            ))}
          </div>
          <form onSubmit={search} className="flex gap-1">
            <input
              aria-label="素材搜索关键词"
              className={css}
              placeholder={type === "music" ? "中文歌名、作者、关键词" : "搜索抖音/B站/YouTube，或粘贴链接"}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <button className={btn} disabled={searching}>
              {searching ? "搜索中" : "搜索"}
            </button>
          </form>
          <label className="block text-xs text-studio-muted">
            上传本地授权素材
            <input
              aria-label="上传本地素材"
              type="file"
              accept={tab === "music" ? "audio/*" : "video/*,image/*"}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) upload(f);
                e.target.value = "";
              }}
            />
          </label>
          <label
            className={`block text-xs p-1.5 rounded border ${
              rights ? "border-studio-emerald/50 bg-studio-emerald/10" : "border-studio-amber/50 bg-studio-amber/10"
            }`}
          >
            <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} /> 我已核对来源，具备项目使用权
            {!rights && <span className="block text-[10px] text-studio-amber mt-0.5">『仅下载』无需创建项目；加入项目/设为参考前请勾选</span>}
          </label>
          {tab === "materials" && (
            <div className="flex gap-1">
              <select aria-label="素材用途" className={css} value={purpose} onChange={(e) => setPurpose(e.target.value)}>
                {[
                  ["style", "画风"],
                  ["character", "人物外观"],
                  ["scene", "场景"],
                  ["prop", "道具"],
                  ["lighting", "光照"],
                  ["keyframe", "关键帧"],
                  ["source", "直接剪辑素材"],
                ].map(([v, l]) => (
                  <option key={v} value={v}>
                    {l}
                  </option>
                ))}
              </select>
              <input aria-label="绑定对象" className={css} placeholder="project / C1 / S01" value={target} onChange={(e) => setTarget(e.target.value)} />
            </div>
          )}
          {tab === "music" && (
            <section className="space-y-1">
              <button
                className={btn}
                onClick={async () => {
                  const d = await req<Card>("/api/crawler/music/library");
                  setMusicLibrary(d.results || []);
                }}
              >
                打开本地音乐库
              </button>
              {musicLibrary.map((m) => (
                <div key={m.music_id} className={css}>
                  <p>
                    {m.name} · {m.artist}
                  </p>
                  <audio src={`/api/crawler/music/file/${m.music_id}`} controls className="w-full" />
                  <button
                    className={btn}
                    disabled={!rights || busy}
                    onClick={() =>
                      guarded(async (pid) => {
                        const a = await req<Asset>(`${base(pid)}/adopt-music`, {
                          method: "POST",
                          body: JSON.stringify({ music_id: m.music_id, rights_confirmed: true }),
                        });
                        await bind(pid, a.id, "music", "project");
                      })
                    }
                  >
                    采用库中配乐
                  </button>
                </div>
              ))}
            </section>
          )}
          {tab === "reference" && (
            <div className="text-xs space-y-1">
              <p>仅继承勾选的维度，参考视频不会自动加入剪辑</p>
              <div className="flex flex-wrap gap-2">
                {[
                  ["camera", "摄影语言"],
                  ["composition", "构图"],
                  ["style", "画风"],
                  ["lighting", "光线"],
                  ["color", "色彩"],
                  ["rhythm", "节奏"],
                  ["motion", "运镜"],
                  ["character", "人物造型"],
                ].map(([v, l]) => (
                  <label key={v}>
                    <input
                      type="checkbox"
                      checked={dimensions.includes(v)}
                      onChange={(e) => setDimensions(e.target.checked ? [...dimensions, v] : dimensions.filter((x) => x !== v))}
                    />
                    {l}
                  </label>
                ))}
              </div>
            </div>
          )}
          {error && (
            <p role="status" className="text-xs text-studio-amber break-words">
              {error}
            </p>
          )}
          {directDl && (
            <div className="rounded border border-emerald-700/50 bg-emerald-950/30 p-2 text-xs space-y-1">
              <p>
                纯下载 {directDl.status} ({directDl.progress_pct}%) · {directDl.downloaded_bytes} bytes
              </p>
              {directDl.status === "completed" && <video controls preload="none" className="max-h-48" src={`/api/v16/downloads/${directDl.download_id}/preview`}/>}
              {directDl.status === "completed" && (
                <a className={btn + " inline-block"} download={directDl.filename} href={`/api/v16/downloads/${directDl.download_id}/file`}>
                  保存到本地 ({directDl.filename})
                </a>
              )}
            </div>
          )}
          {attempts.length > 0 && (
            <details className="text-xs">
              <summary>各来源查询记录</summary>
              <ul className="space-y-1 p-1">
                {attempts.map((attempt, i) => <li key={`${attempt.provider || attempt.provider_id}-${i}`}>
                  {attempt.label_zh || attempt.provider || attempt.provider_id || "来源"} ·
                  {" "}{attempt.status || "状态未返回"}{typeof attempt.count === "number" ? ` · ${attempt.count} 条` : ""}
                </li>)}
              </ul>
            </details>
          )}
          {preview && (
            <div className="rounded bg-black p-1.5 space-y-1.5">
              {type === "image" ? (
                <img src={proxyMedia(preview.url || preview.thumbnail, preview.provider || preview.source)} alt={preview.title} className="w-full" />
              ) : type === "music" ? (
                <audio src={proxyMedia(preview.url || preview.preview_url || preview.stream_url, preview.provider || preview.source)} controls className="w-full" />
              ) : (
                <video
                  onLoadedMetadata={e=>e.currentTarget.scrollIntoView?.({block:"center"})} key={preview.id || preview.url} onError={e=>previewFailure(e.currentTarget,setError)}
                  src={`/api/v16/preview-stream?url=${encodeURIComponent(preview.page_url || preview.reference_url || preview.url || "")}&provider=${encodeURIComponent(preview.provider || preview.source || "bilibili")}&stream_url=${encodeURIComponent(preview.stream_url || preview.stream_urls?.[0] || "")}`}
                  controls
                  autoPlay
                  playsInline
                  className="w-full max-h-64 bg-black"
                />
              )}
              <div className="flex flex-wrap gap-1">
                {type !== "music" && (
                  <button className={btn} onClick={() => downloadOnly(preview)}>
                    仅下载
                  </button>
                )}
                <button className={btn} disabled={busy || !rights} onClick={() => adopt(preview, false)}>
                  加入项目
                </button>
                {type !== "music" && (
                  <button className={btn} disabled={busy || !rights} onClick={() => adopt(preview, true)}>
                    设为参考
                  </button>
                )}
                <button className={btn} onClick={() => setPreview(null)}>
                  关闭预览
                </button>
              </div>
            </div>
          )}
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
            {items.map((card, i) => {
              const thumb = proxyMedia(card.thumbnail || card.cover, card.provider || card.source);
              const sourceUrl = card.page_url || (type !== "music" ? card.reference_url || card.url : "");
              return (
                <article key={String(card.id || card.url) + i} className="rounded border border-studio-border bg-studio-bg p-2 space-y-1">
                  {thumb && <img src={thumb} alt="素材缩略图" className="w-full max-h-36 object-cover rounded" loading="lazy" />}
                  <h3 className="text-xs font-medium">{card.title || card.name}</h3>
                  <p className="text-[10px] text-studio-muted">
                    {card.source_label || card.provider || card.source} · {card.creator || card.artist || card.uploader} · {card.duration || "时长未知"}
                  </p>
                  <div className="flex gap-1.5 flex-wrap">
                    <button className={btn} onClick={() => setPreview(card)}>
                      预览
                    </button>
                    {type !== "music" && (
                      <button className={btn} onClick={() => downloadOnly(card)}>
                        仅下载
                      </button>
                    )}
                    <button className={btn} disabled={busy || !rights} onClick={() => adopt(card, false)}>
                      加入项目
                    </button>
                    {type !== "music" && (
                      <button className={btn} disabled={busy || !rights} onClick={() => adopt(card, true)}>
                        设为参考
                      </button>
                    )}
                    {type === "video" && (
                      <a className={btn} href="/studio/media">
                        提取素材
                      </a>
                    )}
                    {sourceUrl && (
                      <a className={btn} href={sourceUrl} target="_blank" rel="noreferrer">
                        来源页
                      </a>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
          <section className="space-y-2 border-t border-studio-border pt-3">
            <h2 className="text-xs font-semibold">当前项目素材库</h2>
            {library
              .filter((a) => (tab === "music" ? a.kind === "music" : tab === "reference" ? a.bindings.some((b) => b.purpose === "visual_reference") : a.kind !== "music"))
              .map((a) => (
                <div key={a.id} className={css + " space-y-1"}>
                  <p>{a.name}</p>
                  {a.kind === "image" ? (
                    <img src={a.url} className="max-h-32" />
                  ) : a.kind === "music" ? (
                    <audio src={a.url} controls className="w-full" />
                  ) : (
                    <video src={a.url} controls className="w-full" />
                  )}
                  <p className="text-[10px]">{a.bindings.map((b) => `${b.purpose} → ${b.target}`).join(" / ") || "未采用"}</p>
                  <div className="flex flex-wrap gap-1">
                    <a className={btn} href={a.url} download>
                      下载文件
                    </a>
                    <button className={btn} onClick={() => guarded((pid) => bind(pid, a.id, a.kind === "music" ? "music" : purpose, target).then(() => {}))}>
                      添加用途绑定
                    </button>
                    <button
                      className={btn}
                      onClick={() =>
                        guarded(async (pid) => {
                          await req(`${base(pid)}/assets/${a.id}/bind`, { method: "DELETE" });
                        })
                      }
                    >
                      取消采用
                    </button>
                    {["video", "image"].includes(a.kind) && (
                      <button className={btn} disabled={busy} onClick={() => analyze(a)}>
                        视觉分析 / 视频反向分镜
                      </button>
                    )}
                  </div>
                </div>
              ))}
          </section>
          {tab === "reference" && (
            <section className="text-xs space-y-2">
              {refs.map((r) => (
                <div key={r.id} className={css}>
                  <p>
                    {r.id} · {(r.dimensions || []).join(" / ")}
                  </p>
                  <video src={`/api/references/${r.id}/video`} controls className="w-full" />
                  <div className="flex gap-1 flex-wrap">
                    <button
                      className={btn}
                      onClick={() =>
                        guarded(async () => {
                          const d = await req<Card>(`/api/references/${r.id}`);
                          setReport({ id: r.id, ...d.analysis });
                        })
                      }
                    >
                      查看报告
                    </button>
                    <button className={btn} onClick={() => removeReference(r.id)}>
                      移除
                    </button>
                  </div>
                </div>
              ))}
              {report && (
                <div className="space-y-1">
                  <p className="text-studio-emerald">参考分析完成</p>
                  <textarea
                    aria-label="参考分析补充"
                    className={css}
                    value={notes}
                    onChange={(e) => setNotes(e.target.value)}
                    placeholder="补充分析说明"
                  />
                  <button
                    className={btn}
                    onClick={() =>
                      guarded(async (pid) => {
                        await req(`${base(pid)}/reference-report/${report.id}`, { method: "PUT", body: JSON.stringify({ notes }) });
                      })
                    }
                  >
                    保存分析修订
                  </button>
                </div>
              )}
            </section>
          )}
        </>
      )}
    </aside>
  );
};

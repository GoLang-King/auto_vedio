import { req } from "../api/client";
import React, { useEffect, useState } from "react";
import { MediaFinder } from "./MediaFinder";

export type AssetTypeId =
  | "video"
  | "image"
  | "music"
  | "novel"
  | "movie"
  | "sfx"
  | "character_portrait";

interface ProviderCap {
  provider_id: string;
  label_zh: string;
  asset_types: string[];
  can_search: boolean;
  can_preview: boolean;
  can_download: boolean;
  can_import_local: boolean;
  can_paste_text: boolean;
  requires_auth: boolean;
  auth_env_key: string;
  configured: boolean;
  status: string;
  license_note: string;
  restrictions: string;
  post_actions: string[];
  default_selected: boolean;
}

interface AssetTypeMeta {
  id: AssetTypeId;
  label_zh: string;
  description_zh: string;
  input_modes: string[];
  post_actions: string[];
  ui_layout: string;
  providers: ProviderCap[];
}

interface AssetItem {
  asset_id: string;
  asset_type: AssetTypeId;
  provider_id: string;
  title: string;
  creator: string;
  license: string;
  license_url?: string;
  preview_url: string;
  duration_s: number;
  width: number;
  height: number;
  mood: string;
  category: string;
  character_id: string;
  approval_status: string;
  version: number;
  metadata: Record<string, any>;
}

interface AssetCenterProps {
  embeddedEpisodeId?: string;
  initialType?: AssetTypeId;
  initialEntry?: "materials" | "references";
  onNavigate?: (path: string) => void;
  onBoundAsset?: () => void;
  onUseNovelForStory?: (title: string, text: string) => void;
}

const apiJson = (path: string, init?: RequestInit) => req<any>(`/api/v16/${path}`, init);

const WaveformBars: React.FC<{ peaks?: number[] }> = ({ peaks }) => {
  const bars = peaks && peaks.length ? peaks : Array.from({ length: 32 }, (_, i) => 0.25 + ((i * 7) % 10) * 0.06);
  return (
    <div className="flex items-end gap-[2px] h-9 w-full bg-studio-bg/90 px-2 py-1 rounded border border-studio-border" aria-label="音频波形预览">
      {bars.slice(0, 64).map((v, i) => (
        <span
          key={i}
          className="flex-1 bg-teal-400/80 rounded-t-sm"
          style={{ height: `${Math.max(12, Math.round(Math.min(1, v) * 100))}%` }}
        />
      ))}
    </div>
  );
};

export const AssetCenterV161: React.FC<AssetCenterProps> = ({
  embeddedEpisodeId = "",
  initialType = "video",
  initialEntry,
  onNavigate,
  onBoundAsset,
  onUseNovelForStory,
}) => {
  const [catalog, setCatalog] = useState<AssetTypeMeta[]>([]);
  const [catalogErr, setCatalogErr] = useState("");
  const [loadingCatalog, setLoadingCatalog] = useState(true);
  const [activeType, setActiveType] = useState<AssetTypeId>(initialType);
  const [selectedProviders, setSelectedProviders] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [mood, setMood] = useState("");
  const [category, setCategory] = useState("");
  const [searching, setSearching] = useState(false);
  const [hits, setHits] = useState<any[]>([]);
  const [providerReports, setProviderReports] = useState<any[]>([]);
  const [repoItems, setRepoItems] = useState<AssetItem[]>([]);
  const [notice, setNotice] = useState("");
  const [busyId, setBusyId] = useState("");

  // Novel paste & reader state
  const [novelTitle, setNovelTitle] = useState("");
  const [novelPaste, setNovelPaste] = useState("");
  const [activeNovel, setActiveNovel] = useState<AssetItem | null>(null);
  const [activeChapterIdx, setActiveChapterIdx] = useState(0);

  // Movie studio state
  const [activeMovie, setActiveMovie] = useState<AssetItem | null>(null);
  const [movieSeekTime, setMovieSeekTime] = useState(0);
  const [charSearchRes, setCharSearchRes] = useState<any>(null);

  // Audio edit state
  const [audioTrimStart, setAudioTrimStart] = useState(0);
  const [audioTrimEnd, setAudioTrimEnd] = useState(10);
  const [audioVolDb, setAudioVolDb] = useState(0);

  // Portrait / image state
  const [charBindName, setCharBindName] = useState("C_LEAD");

  const loadCatalog = async () => {
    setLoadingCatalog(true);
    setCatalogErr("");
    try {
      const d = await apiJson("assets/catalog");
      const types: AssetTypeMeta[] = d.asset_types || [];
      setCatalog(types);
    } catch (e: any) {
      setCatalogErr(e.message || String(e));
    } finally {
      setLoadingCatalog(false);
    }
  };

  const loadRepo = async (t: AssetTypeId) => {
    try {
      const rows = await apiJson(`assets/items?asset_type=${encodeURIComponent(t)}`);
      setRepoItems(Array.isArray(rows) ? rows : []);
      if (t === "novel" && rows?.length && !activeNovel) setActiveNovel(rows[0]);
      if (t === "movie" && rows?.length && !activeMovie) setActiveMovie(rows[0]);
    } catch {
      /* ignore transient */
    }
  };

  useEffect(() => {
    loadCatalog();
  }, []);

  const activeMeta = catalog.find((c) => c.id === activeType) || null;

  useEffect(() => {
    if (!activeMeta) return;
    const defaults = activeMeta.providers
      .filter((p) => p.can_search && p.default_selected)
      .map((p) => p.provider_id);
    setSelectedProviders(defaults);
    setHits([]);
    setProviderReports([]);
    setNotice("");
    setCharSearchRes(null);
    loadRepo(activeType);
  }, [activeType, catalog.length]);

  const runSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedProviders.length) {
      setNotice("请至少勾选一个当前素材类型支持的来源。");
      return;
    }
    setSearching(true);
    setNotice("");
    setHits([]);
    try {
      const res = await apiJson("assets/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          asset_type: activeType,
          query: query.trim(),
          selected_providers: selectedProviders,
          limit_per_provider: 8,
          mood,
          category,
        }),
      });
      setHits(res.results || []);
      setProviderReports(res.providers || []);
      setNotice(
        res.count
          ? `检索完成：共返回 ${res.count} 条属于「${activeMeta?.label_zh}」的真实结果`
          : "当前所选来源暂无匹配结果，可更换关键词、勾选其他来源或直接本地导入。",
      );
    } catch (err: any) {
      setNotice(`检索未完成：${err.message}`);
    } finally {
      setSearching(false);
    }
  };

  const uploadLocalFile = async (file: File, extraQuery = "") => {
    setBusyId("upload");
    setNotice(`正在导入本地文件 ${file.name}…`);
    try {
      const qs = new URLSearchParams({
        asset_type: activeType,
        name: file.name,
        title: file.name.replace(/\.[^.]+$/, ""),
        mood,
        category,
        character_id: activeType === "character_portrait" ? charBindName : "",
      });
      const item: AssetItem = await apiJson(`assets/import-local?${qs.toString()}${extraQuery}`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: file,
      });
      await loadRepo(activeType);
      if (activeType === "novel") {
        setActiveNovel(item);
        setActiveChapterIdx(0);
      }
      if (activeType === "movie") {
        setActiveMovie(item);
        setCharSearchRes(null);
      }
      setNotice(`已成功导入「${item.title}」(${item.asset_id})`);
    } catch (err: any) {
      setNotice(`导入失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const downloadRemoteHit = async (hit: any) => {
    setBusyId(String(hit.id || hit.url));
    setNotice(`正在下载「${hit.title}」到本地素材库…`);
    try {
      const item: AssetItem = await apiJson("assets/download-remote", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          asset_type: activeType,
          provider_id: hit.provider,
          url: hit.url || hit.page_url,
          title: hit.title || "",
          creator: hit.creator || "",
          license: hit.license || "",
          license_url: hit.license_url || "",
          mood: hit.mood || mood,
          category: hit.category || category,
        }),
      });
      await loadRepo(activeType);
      if (activeType === "novel") {
        setActiveNovel(item);
        setActiveChapterIdx(0);
      }
      if (activeType === "movie") setActiveMovie(item);
      setNotice(`已下载并入库：「${item.title}」(${item.asset_id})`);
    } catch (err: any) {
      setNotice(`下载失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const submitNovelPaste = async () => {
    if (novelPaste.trim().length < 12) {
      setNotice("请粘贴至少 12 个字的小说正文。");
      return;
    }
    setBusyId("novel-paste");
    try {
      const item: AssetItem = await apiJson("assets/novel/paste", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title: novelTitle.trim(), text: novelPaste, use_llm: false }),
      });
      await loadRepo("novel");
      setActiveNovel(item);
      setActiveChapterIdx(0);
      setNotice(`已完成小说解析：共拆分 ${item.metadata?.chapters?.length || 0} 章，识别 ${item.metadata?.analysis?.characters?.length || 0} 位主要人物`);
    } catch (err: any) {
      setNotice(`小说解析失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const runMovieIndex = async (movie: AssetItem) => {
    setBusyId(movie.asset_id);
    setNotice("正在执行全片镜头切分索引（PySceneDetect / FFmpeg）…");
    try {
      const updated: AssetItem = await apiJson(`assets/movie/${encodeURIComponent(movie.asset_id)}/index`, {
        method: "POST",
      });
      setActiveMovie(updated);
      await loadRepo("movie");
      setNotice(`全片分镜索引完成：共识别 ${updated.metadata?.shot_index?.shot_count || 0} 个镜头 (${updated.metadata?.shot_index?.method})`);
    } catch (err: any) {
      setNotice(`全片索引失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const runMovieCharSearch = async (movie: AssetItem, portraitFile: File) => {
    setBusyId(`char-${movie.asset_id}`);
    setNotice("正在用本机 SFace 人脸特征模型检索该人物在电影中的全部镜头…");
    try {
      const res = await apiJson(`assets/movie/${encodeURIComponent(movie.asset_id)}/find-character`, {
        method: "POST",
        headers: { "Content-Type": "application/octet-stream" },
        body: portraitFile,
      });
      setCharSearchRes(res);
      setNotice(`指定人物镜头检索完成：共扫描 ${res.total_shots_checked} 镜，命中 ${res.matched_count} 镜（阈值 ${res.threshold}）`);
    } catch (err: any) {
      setNotice(`人物镜头检索失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const runAudioEdit = async (item: AssetItem) => {
    setBusyId(item.asset_id);
    try {
      const edited: AssetItem = await apiJson(`assets/audio/${encodeURIComponent(item.asset_id)}/edit`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          start_s: audioTrimStart,
          end_s: audioTrimEnd > audioTrimStart ? audioTrimEnd : null,
          volume_db: audioVolDb,
        }),
      });
      await loadRepo(activeType);
      setNotice(`音频剪辑完成：生成 v${edited.version}「${edited.title}」(${edited.duration_s}s)`);
    } catch (err: any) {
      setNotice(`音频剪辑失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  const runImageProcess = async (item: AssetItem, mode: "crop" | "cutout" | "bind" | "approve") => {
    setBusyId(item.asset_id);
    try {
      const updated: AssetItem = await apiJson(`assets/image/${encodeURIComponent(item.asset_id)}/process`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          mode,
          character_id: charBindName,
          approval_status: mode === "approve" ? "approved" : "",
        }),
      });
      await loadRepo(activeType);
      if (mode === "cutout") await loadRepo("character_portrait");
      setNotice(`处理成功：「${updated.title}」v${updated.version} (${updated.approval_status})`);
    } catch (err: any) {
      setNotice(`图像处理失败：${err.message}`);
    } finally {
      setBusyId("");
    }
  };

  if (loadingCatalog) {
    return (
      <div className="rounded-xl border border-studio-border bg-studio-panel p-6 text-xs text-studio-text">
        正在加载统一素材中心能力目录（7 类业务适配器）…
      </div>
    );
  }

  if (catalogErr) {
    return (
      <div className="rounded-xl border border-rose-700/60 bg-rose-950/30 p-5 text-xs space-y-2">
        <p className="text-rose-200">加载素材目录失败：{catalogErr}</p>
        <button type="button" onClick={loadCatalog} className="px-3 py-1.5 rounded bg-rose-700 text-white">
          重试加载
        </button>
      </div>
    );
  }

  return (
    <div data-testid="asset-center-v161" className="space-y-4">
      {/* 7 大素材类型领域切换栏（严格由后端 /api/v16/assets/catalog 动态驱动） */}
      <section className="rounded-xl border border-studio-border bg-studio-panel p-3 space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-white">统一素材中心（按业务类型隔离来源与工作流）</h2>
            <p className="text-[11px] text-studio-muted">{activeMeta?.description_zh}</p>
          </div>
          <span className="text-[11px] font-mono text-teal-300 bg-studio-bg px-2 py-0.5 rounded border border-studio-border">
            V16.1 动态能力发现 · {catalog.length} 类资产
          </span>
        </div>
        <div role="tablist" aria-label="素材类型分类" className="flex flex-wrap gap-1.5">
          {catalog.map((t) => {
            const active = t.id === activeType;
            return (
              <button
                key={t.id}
                role="tab"
                type="button"
                aria-selected={active}
                data-testid={`asset-tab-${t.id}`}
                onClick={() => setActiveType(t.id)}
                className={`px-3 py-1.5 rounded-lg text-xs font-medium transition-colors border ${
                  active
                    ? "bg-teal-600 border-teal-400 text-white"
                    : "bg-studio-bg border-studio-border text-studio-text hover:bg-studio-elevated"
                }`}
              >
                {t.label_zh}
              </button>
            );
          })}
        </div>
      </section>

      {/* 1. 视频素材：完整保留抖音、B站、YouTube 三平台检索/预览/直下/SAM2 提取 + 本地导入 */}
      {activeType === "video" && (
        <div className="space-y-4">
          <div className="rounded-lg border border-studio-border bg-studio-panel p-3 flex flex-wrap items-center justify-between gap-2 text-xs">
            <span className="text-studio-text">支持本地视频直接导入本机素材库（MP4 / MOV / MKV / WebM）：</span>
            <label className="px-3 py-1.5 rounded bg-studio-elevated hover:bg-studio-hover border border-studio-outline cursor-pointer">
              导入本地视频
              <input
                type="file"
                accept="video/*"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) uploadLocalFile(f);
                  e.target.value = "";
                }}
              />
            </label>
          </div>
          <MediaFinder
            embeddedEpisodeId={embeddedEpisodeId || "hub"}
            initialEntry={initialEntry}
            onNavigate={onNavigate}
            onBoundAsset={onBoundAsset}
          />
        </div>
      )}

      {/* 2–7. 非视频资产类型：完全按后端真实 Provider 能力动态渲染，绝不出现抖音/B站/YouTube！ */}
      {activeType !== "video" && activeMeta && (
        <div className="space-y-4">
          {/* 动态 Provider 选择与搜索/导入条 */}
          <section data-testid={`provider-panel-${activeType}`} className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="font-semibold text-studio-text">
                「{activeMeta.label_zh}」专属来源（后端能力实时声明）：
              </span>
              {activeType === "movie" && (
                <span className="text-[11px] text-amber-300 bg-amber-950/50 border border-amber-700/50 px-2 py-0.5 rounded">
                  严格区分电影原片与预告片/解说 · 不绕过任何 DRM
                </span>
              )}
            </div>

            <div className="flex flex-wrap gap-2">
              {activeMeta.providers.map((p) => (
                <label
                  key={p.provider_id}
                  data-testid={`provider-opt-${p.provider_id}`}
                  title={`${p.license_note}${p.restrictions ? " | " + p.restrictions : ""}`}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border cursor-pointer ${
                    selectedProviders.includes(p.provider_id)
                      ? "border-teal-500 bg-teal-950/50 text-teal-200"
                      : "border-studio-outline bg-studio-bg text-studio-text"
                  }`}
                >
                  {p.can_search && (
                    <input
                      type="checkbox"
                      checked={selectedProviders.includes(p.provider_id)}
                      onChange={(e) =>
                        setSelectedProviders(
                          e.target.checked
                            ? [...selectedProviders, p.provider_id]
                            : selectedProviders.filter((x) => x !== p.provider_id),
                        )
                      }
                    />
                  )}
                  <span>{p.label_zh}</span>
                  {!p.configured && <span className="text-[10px] text-amber-400">({p.status})</span>}
                </label>
              ))}
            </div>

            {/* 在线/库内检索栏（对支持搜索的类型展示） */}
            {activeMeta.providers.some((p) => p.can_search) && (
              <form onSubmit={runSearch} className="flex flex-wrap gap-2 items-center">
                <input
                  aria-label={`${activeMeta.label_zh}搜索关键词`}
                  data-testid={`search-input-${activeType}`}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder={
                    activeType === "music"
                      ? "输入音乐风格/乐器/关键词（如：piano, ambient, acoustic）"
                      : activeType === "novel"
                        ? "输入公版书名或作者（如：sherlock, pride, 三国）"
                        : activeType === "movie"
                          ? "搜索公版完整电影（如：charlie chaplin, metropolis）或下方导入本地电影原片"
                          : activeType === "sfx"
                            ? "输入拟音/环境音关键词（如：rain, footsteps, wind, door）"
                            : "输入素材关键词"
                  }
                  className="flex-1 min-w-[220px] rounded bg-studio-bg border border-studio-outline px-3 py-2 text-xs"
                />
                {activeType === "music" && (
                  <select
                    aria-label="配乐情绪筛选"
                    value={mood}
                    onChange={(e) => setMood(e.target.value)}
                    className="rounded bg-studio-bg border border-studio-outline px-2.5 py-2 text-xs"
                  >
                    <option value="">全部情绪</option>
                    <option value="calm">舒缓 / 治愈 (calm)</option>
                    <option value="dramatic">戏剧 / 紧张 (dramatic)</option>
                    <option value="upbeat">轻快 / 喜剧 (upbeat)</option>
                    <option value="melancholy">文艺 / 忧伤 (melancholy)</option>
                  </select>
                )}
                {activeType === "sfx" && (
                  <select
                    aria-label="音效分类筛选"
                    value={category}
                    onChange={(e) => setCategory(e.target.value)}
                    className="rounded bg-studio-bg border border-studio-outline px-2.5 py-2 text-xs"
                  >
                    <option value="">全部音效分类</option>
                    <option value="rain">雨声 / 天气</option>
                    <option value="footsteps">脚步 / 动作</option>
                    <option value="city">城市 / 交通</option>
                    <option value="door">开关门 / 道具</option>
                  </select>
                )}
                <button
                  type="submit"
                  data-testid={`search-btn-${activeType}`}
                  disabled={searching}
                  className="px-4 py-2 rounded bg-teal-600 hover:bg-teal-500 text-white font-medium disabled:opacity-40"
                >
                  {searching ? "检索中…" : `搜索${activeMeta.label_zh}`}
                </button>
              </form>
            )}

            {/* 本地文件导入按钮（按类型限定 accept） */}
            {activeMeta.providers.some((p) => p.can_import_local) && (
              <div className="flex flex-wrap items-center gap-3 pt-1 border-t border-studio-border">
                <label className="inline-flex items-center gap-2 px-3 py-1.5 rounded bg-studio-elevated hover:bg-studio-hover border border-studio-outline cursor-pointer">
                  <span>
                    {activeType === "music"
                      ? "导入本地配乐 (MP3/WAV/OGG/FLAC)"
                      : activeType === "sfx"
                        ? "导入本地音效 (WAV/MP3/OGG)"
                        : activeType === "novel"
                          ? "导入本地小说文件 (TXT / EPUB / Markdown)"
                          : activeType === "movie"
                            ? "导入本地合法电影原片 (MP4 / MKV / MOV)"
                            : "导入本地图片 / 定妆照 (PNG / JPG / WebP)"}
                  </span>
                  <input
                    data-testid={`upload-input-${activeType}`}
                    type="file"
                    accept={
                      activeType === "music" || activeType === "sfx"
                        ? "audio/*,.mp3,.wav,.ogg,.m4a,.flac"
                        : activeType === "novel"
                          ? ".txt,.md,.epub,text/plain,text/markdown,application/epub+zip"
                          : activeType === "movie"
                            ? "video/*,.mp4,.mkv,.mov,.webm"
                            : "image/*"
                    }
                    className="hidden"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadLocalFile(f);
                      e.target.value = "";
                    }}
                  />
                </label>
                {activeType === "character_portrait" && (
                  <label className="inline-flex items-center gap-1.5">
                    默认绑定角色 ID：
                    <input
                      value={charBindName}
                      onChange={(e) => setCharBindName(e.target.value)}
                      className="w-28 rounded bg-studio-bg border border-studio-outline px-2 py-1"
                    />
                  </label>
                )}
              </div>
            )}

            {notice && (
              <p role="status" data-testid={`notice-${activeType}`} className="text-amber-300">
                {notice}
              </p>
            )}

            {providerReports.length > 0 && (
              <div className="flex flex-wrap gap-2 text-[11px]">
                {providerReports.map((r) => (
                  <span key={r.provider} className="px-2 py-0.5 rounded bg-studio-bg border border-studio-border text-studio-text">
                    <b>{r.label_zh || r.provider}</b>: {r.status} · {r.count} 条 · 请求 {r.requests_sent} 次
                    {r.message ? ` (${r.message})` : ""}
                  </span>
                ))}
              </div>
            )}
          </section>

          {/* 专属界面 1：配乐 / 音效（试听、波形、情绪/分类、下载、截取与音量调整） */}
          {(activeType === "music" || activeType === "sfx") && (
            <div className="space-y-4">
              {hits.length > 0 && (
                <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
                  <h3 className="font-semibold text-white">在线合法检索结果（可直接真实试听与下载入库）</h3>
                  <div className="grid md:grid-cols-2 gap-3">
                    {hits.map((h, i) => (
                      <article key={`${h.provider}_${h.id}_${i}`} data-testid={`audio-hit-${i}`} className="rounded-lg border border-studio-border bg-studio-bg p-3 space-y-2">
                        <div className="flex justify-between gap-2">
                          <div className="font-medium text-studio-text truncate">{h.title}</div>
                          <span className="text-[10px] text-teal-300 shrink-0">{h.source_label}</span>
                        </div>
                        <p className="text-[11px] text-studio-muted">
                          创作者：{h.creator} · 时长：{h.duration_s ? `${h.duration_s}s` : "流式"} · 授权：{h.license}
                        </p>
                        <audio data-testid={`audio-player-hit-${i}`} controls preload="none" src={h.preview_url || h.url} className="w-full h-9" />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={busyId === String(h.id || h.url)}
                            onClick={() => downloadRemoteHit(h)}
                            className="px-2.5 py-1 rounded bg-teal-600 hover:bg-teal-500 text-white disabled:opacity-40"
                          >
                            下载入库并生成波形
                          </button>
                          {h.page_url && (
                            <a href={h.page_url} target="_blank" rel="noreferrer" className="px-2.5 py-1 rounded bg-studio-elevated text-studio-text">
                              查看授权来源页
                            </a>
                          )}
                        </div>
                      </article>
                    ))}
                  </div>
                </section>
              )}

              <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-semibold text-white">本地{activeMeta.label_zh}库（真实试听 · RMS 波形 · 截取与音量调节）</h3>
                  <div className="flex flex-wrap gap-2 items-center text-[11px]">
                    <label>
                      起点(s)
                      <input type="number" min={0} step={0.5} value={audioTrimStart} onChange={(e) => setAudioTrimStart(Number(e.target.value))} className="ml-1 w-14 rounded bg-studio-bg border border-studio-outline px-1.5 py-0.5" />
                    </label>
                    <label>
                      终点(s)
                      <input type="number" min={0.5} step={0.5} value={audioTrimEnd} onChange={(e) => setAudioTrimEnd(Number(e.target.value))} className="ml-1 w-14 rounded bg-studio-bg border border-studio-outline px-1.5 py-0.5" />
                    </label>
                    <label>
                      音量(dB)
                      <input type="number" min={-24} max={18} step={1} value={audioVolDb} onChange={(e) => setAudioVolDb(Number(e.target.value))} className="ml-1 w-14 rounded bg-studio-bg border border-studio-outline px-1.5 py-0.5" />
                    </label>
                  </div>
                </div>
                {repoItems.length === 0 ? (
                  <p className="text-studio-muted">暂无本地{activeMeta.label_zh}，请点击上方搜索下载或导入本地音频文件。</p>
                ) : (
                  <div className="grid md:grid-cols-2 gap-3">
                    {repoItems.map((item) => (
                      <article key={item.asset_id} className="rounded-lg border border-studio-border bg-studio-bg p-3 space-y-2">
                        <div className="flex justify-between gap-2">
                          <span className="font-medium text-white truncate">{item.title}</span>
                          <span className="font-mono text-[10px] text-studio-muted">{item.duration_s}s · v{item.version}</span>
                        </div>
                        <WaveformBars peaks={item.metadata?.waveform} />
                        <audio controls src={item.preview_url} className="w-full h-9" />
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={busyId === item.asset_id}
                            onClick={() => runAudioEdit(item)}
                            className="px-2.5 py-1 rounded bg-sky-700 hover:bg-sky-600 text-white"
                          >
                            按上方参数截取 / 调音量
                          </button>
                          <a href={`${item.preview_url}?download=1`} download className="px-2.5 py-1 rounded bg-studio-elevated text-studio-text">
                            下载文件
                          </a>
                        </div>
                      </article>
                    ))}
                  </div>
                )}
              </section>
            </div>
          )}

          {/* 专属界面 2：小说原文（公版书库 + TXT/EPUB/MD 导入 + 正文粘贴 + 章节目录阅读 + 人物剧情分析） */}
          {activeType === "novel" && (
            <div className="space-y-4">
              {hits.length > 0 && (
                <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-2 text-xs">
                  <h3 className="font-semibold text-white">公版小说检索结果（Project Gutenberg / Internet Archive）</h3>
                  <div className="grid md:grid-cols-2 gap-2.5">
                    {hits.map((h, i) => (
                      <article key={h.id + i} className="rounded border border-studio-border bg-studio-bg p-3 flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="font-medium text-white truncate">{h.title}</div>
                          <div className="text-[11px] text-studio-muted">{h.creator} · {h.license}</div>
                        </div>
                        <button
                          type="button"
                          disabled={busyId === String(h.id)}
                          onClick={() => downloadRemoteHit(h)}
                          className="px-2.5 py-1 rounded bg-teal-600 hover:bg-teal-500 text-white shrink-0"
                        >
                          导入全文并拆章
                        </button>
                      </article>
                    ))}
                  </div>
                </section>
              )}

              <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-2.5 text-xs">
                <h3 className="font-semibold text-white">小说正文粘贴与自动章节拆分</h3>
                <input
                  aria-label="小说书名"
                  data-testid="novel-paste-title"
                  value={novelTitle}
                  onChange={(e) => setNovelTitle(e.target.value)}
                  placeholder="书名（可选，例如：雨夜便利店悬案）"
                  className="w-full rounded bg-studio-bg border border-studio-outline px-3 py-1.5"
                />
                <textarea
                  aria-label="小说正文粘贴区"
                  data-testid="novel-paste-textarea"
                  rows={5}
                  value={novelPaste}
                  onChange={(e) => setNovelPaste(e.target.value)}
                  placeholder={"粘贴完整小说正文（支持「第一章 / Chapter 1 / # 标题」自动拆章）…"}
                  className="w-full rounded bg-studio-bg border border-studio-outline p-2.5"
                />
                <button
                  type="button"
                  data-testid="novel-paste-submit"
                  disabled={busyId === "novel-paste"}
                  onClick={submitNovelPaste}
                  className="px-4 py-1.5 rounded bg-teal-600 hover:bg-teal-500 text-white font-medium"
                >
                  解析章节并分析人物与剧情
                </button>
              </section>

              {/* 小说阅读与章节/人物/剧情分析三栏区 */}
              <section data-testid="novel-reader-workspace" className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-semibold text-white">已导入小说书架 ({repoItems.length})</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {repoItems.map((n) => (
                      <button
                        key={n.asset_id}
                        type="button"
                        onClick={() => {
                          setActiveNovel(n);
                          setActiveChapterIdx(0);
                        }}
                        className={`px-2.5 py-1 rounded border ${
                          activeNovel?.asset_id === n.asset_id
                            ? "border-teal-500 bg-teal-950/60 text-teal-200"
                            : "border-studio-outline bg-studio-bg text-studio-text"
                        }`}
                      >
                        {n.title} ({n.metadata?.chapters?.length || 0}章)
                      </button>
                    ))}
                  </div>
                </div>

                {activeNovel ? (
                  <div className="grid lg:grid-cols-12 gap-3">
                    <div className="lg:col-span-3 rounded border border-studio-border bg-studio-bg p-2.5 space-y-1 max-h-80 overflow-y-auto">
                      <div className="font-semibold text-studio-text mb-1">章节目录 ({activeNovel.metadata?.chapters?.length || 0})</div>
                      {(activeNovel.metadata?.chapters || []).map((ch: any, idx: number) => (
                        <button
                          key={ch.chapter_index}
                          type="button"
                          data-testid={`novel-chapter-btn-${idx}`}
                          onClick={() => setActiveChapterIdx(idx)}
                          className={`w-full text-left px-2 py-1.5 rounded truncate ${
                            activeChapterIdx === idx ? "bg-teal-600 text-white" : "hover:bg-studio-elevated text-studio-text"
                          }`}
                        >
                          {ch.title} ({ch.char_count}字)
                        </button>
                      ))}
                    </div>
                    <div className="lg:col-span-6 rounded border border-studio-border bg-studio-bg p-3 space-y-2 max-h-80 overflow-y-auto">
                      <div className="flex items-center justify-between gap-2">
                        <h4 className="font-semibold text-white">
                          {activeNovel.metadata?.chapters?.[activeChapterIdx]?.title || activeNovel.title}
                        </h4>
                        {onUseNovelForStory && (
                          <button
                            type="button"
                            onClick={() => {
                              const ch = activeNovel.metadata?.chapters?.[activeChapterIdx];
                              onUseNovelForStory(activeNovel.title, ch?.content || "");
                            }}
                            className="px-2.5 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white"
                          >
                            送入故事创作 →
                          </button>
                        )}
                      </div>
                      <pre className="whitespace-pre-wrap font-sans text-studio-text leading-relaxed">
                        {activeNovel.metadata?.chapters?.[activeChapterIdx]?.content || "暂无正文"}
                      </pre>
                    </div>
                    <div className="lg:col-span-3 rounded border border-studio-border bg-studio-bg p-2.5 space-y-2 max-h-80 overflow-y-auto">
                      <div className="font-semibold text-teal-300">人物与剧情分析</div>
                      <p className="text-studio-muted">
                        总字数：{activeNovel.metadata?.analysis?.total_chars || 0} · 对白数：{activeNovel.metadata?.analysis?.dialogue_count || 0}
                      </p>
                      <div>
                        <div className="text-studio-text font-medium mb-1">识别人物：</div>
                        <div className="flex flex-wrap gap-1">
                          {(activeNovel.metadata?.analysis?.characters || []).map((c: any) => (
                            <span key={c.name} className="px-2 py-0.5 rounded bg-studio-elevated text-amber-200">
                              {c.name} ({c.mentions})
                            </span>
                          ))}
                        </div>
                      </div>
                      <div>
                        <div className="text-studio-text font-medium mb-1">场景线索：</div>
                        <div className="flex flex-wrap gap-1">
                          {(activeNovel.metadata?.analysis?.scene_keywords || []).map((s: string) => (
                            <span key={s} className="px-1.5 py-0.5 rounded bg-studio-elevated text-sky-300">
                              {s}
                            </span>
                          ))}
                        </div>
                      </div>
                    </div>
                  </div>
                ) : (
                  <p className="text-studio-muted">请上传本地 TXT/EPUB/Markdown、粘贴正文或从公版小说库导入。</p>
                )}
              </section>
            </div>
          )}

          {/* 专属界面 3：电影原片（播放器 + 全片镜头索引 + 指定人物镜头检索） */}
          {activeType === "movie" && (
            <div className="space-y-4">
              {hits.length > 0 && (
                <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-2 text-xs">
                  <h3 className="font-semibold text-white">公版完整电影库结果（自动排除预告片与解说）</h3>
                  <div className="grid md:grid-cols-2 gap-2.5">
                    {hits.map((h, i) => (
                      <article key={h.id + i} className="rounded border border-studio-border bg-studio-bg p-3 flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="font-medium text-white truncate">{h.title}</div>
                          <div className="text-[11px] text-studio-muted">{h.year || "经典"} · {h.runtime || "完整长片"} · {h.license}</div>
                        </div>
                        <a href={h.page_url} target="_blank" rel="noreferrer" className="px-2.5 py-1 rounded bg-studio-elevated text-sky-300 shrink-0">
                          详情与授权页
                        </a>
                      </article>
                    ))}
                  </div>
                </section>
              )}

              <section data-testid="movie-studio-panel" className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="font-semibold text-white">已导入本地电影原片 ({repoItems.length})</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {repoItems.map((m) => (
                      <button
                        key={m.asset_id}
                        type="button"
                        onClick={() => {
                          setActiveMovie(m);
                          setCharSearchRes(null);
                        }}
                        className={`px-2.5 py-1 rounded border ${
                          activeMovie?.asset_id === m.asset_id
                            ? "border-teal-500 bg-teal-950/60 text-teal-200"
                            : "border-studio-outline bg-studio-bg text-studio-text"
                        }`}
                      >
                        {m.title} ({m.duration_s}s)
                      </button>
                    ))}
                  </div>
                </div>

                {activeMovie ? (
                  <div className="space-y-3">
                    <div className="grid md:grid-cols-2 gap-4">
                      <div className="rounded bg-black p-2 space-y-1.5">
                        <video
                          data-testid="movie-preview-video"
                          key={`${activeMovie.asset_id}:${movieSeekTime}`}
                          controls
                          src={`${activeMovie.preview_url}#t=${movieSeekTime}`}
                          className="w-full max-h-72 bg-black"
                        />
                        <div className="text-[11px] text-studio-muted">
                          {activeMovie.title} · {activeMovie.width}×{activeMovie.height} · 时长 {activeMovie.duration_s}s
                        </div>
                      </div>
                      <div className="space-y-2.5">
                        <button
                          type="button"
                          data-testid="movie-index-btn"
                          disabled={busyId === activeMovie.asset_id}
                          onClick={() => runMovieIndex(activeMovie)}
                          className="w-full px-3 py-2 rounded bg-teal-600 hover:bg-teal-500 text-white font-medium disabled:opacity-40"
                        >
                          {busyId === activeMovie.asset_id ? "正在扫描全片镜头…" : "1. 执行全片镜头索引 (PySceneDetect)"}
                        </button>
                        <label className="block rounded border border-sky-700/60 bg-sky-950/30 p-3 space-y-1.5 cursor-pointer">
                          <span className="font-medium text-sky-200 block">2. 按指定人物正脸检索原片镜头 (本机 SFace 人脸比对)</span>
                          <span className="text-[11px] text-studio-muted block">上传人物正脸参考图，自动返回该人物出现的全部镜头与切出片段：</span>
                          <input
                            data-testid="movie-character-search-input"
                            type="file"
                            accept="image/*"
                            onChange={(e) => {
                              const f = e.target.files?.[0];
                              if (f) runMovieCharSearch(activeMovie, f);
                              e.target.value = "";
                            }}
                          />
                        </label>
                      </div>
                    </div>

                    {activeMovie.metadata?.shot_index?.shots?.length > 0 && (
                      <div className="space-y-2">
                        <div className="font-semibold text-studio-text">
                          全片镜头索引表（{activeMovie.metadata.shot_index.shot_count} 镜 · 点击跳播）：
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-6 gap-2">
                          {activeMovie.metadata.shot_index.shots.map((sh: any) => (
                            <button
                              key={sh.shot_id}
                              type="button"
                              onClick={() => setMovieSeekTime(sh.start_s)}
                              className="rounded border border-studio-border bg-studio-bg hover:border-teal-500 p-1.5 text-left space-y-1"
                            >
                              {sh.keyframe_url && <img src={sh.keyframe_url} alt={sh.shot_id} className="w-full h-20 object-cover rounded" />}
                              <div className="text-[10px] font-mono text-studio-text">
                                {sh.shot_id} · {sh.start_s}s–{sh.end_s}s
                              </div>
                            </button>
                          ))}
                        </div>
                      </div>
                    )}

                    {charSearchRes && (
                      <div data-testid="movie-character-results" className="rounded-lg border border-emerald-700/60 bg-emerald-950/20 p-3 space-y-2">
                        <div className="font-semibold text-emerald-300">
                          指定人物检索结果：命中 {charSearchRes.matched_count} / {charSearchRes.total_shots_checked} 镜（SFace 阈值 {charSearchRes.threshold}）
                        </div>
                        <div className="grid md:grid-cols-3 gap-2">
                          {(charSearchRes.matched_shots?.length ? charSearchRes.matched_shots : charSearchRes.all_shots || []).slice(0, 9).map((sh: any) => (
                            <div key={sh.shot_id} className="rounded border border-studio-border bg-studio-bg p-2 space-y-1">
                              {sh.keyframe_url && <img src={sh.keyframe_url} alt={sh.shot_id} className="w-full h-24 object-cover rounded" />}
                              <div className="text-[11px] font-mono">
                                {sh.shot_id} ({sh.start_s}–{sh.end_s}s) · 相似度 {sh.face_similarity ?? "未检出人脸"} · {sh.matched ? "命中" : "未命中"}
                              </div>
                              {sh.clip_url && <video controls src={sh.clip_url} className="w-full max-h-28 rounded" />}
                            </div>
                          ))}
                        </div>
                      </div>
                    )}
                  </div>
                ) : (
                  <p className="text-studio-muted">尚未导入本地电影原片。请点击上方「导入本地合法电影原片」上传 MP4/MKV/MOV。</p>
                )}
              </section>
            </div>
          )}

          {/* 专属界面 4：图片素材与人物定妆（网格预览、裁剪、主体抠图、角色绑定、定妆审批与版本管理） */}
          {(activeType === "image" || activeType === "character_portrait") && (
            <section className="rounded-xl border border-studio-border bg-studio-panel p-4 space-y-3 text-xs">
              <h3 className="font-semibold text-white">
                {activeType === "image" ? "图片素材网格（裁剪 / 主体提取 / 转为定妆）" : "人物定妆卡与版本管理（角色绑定 / 定妆审批）"}
              </h3>
              {repoItems.length === 0 && hits.length === 0 ? (
                <p className="text-studio-muted">暂无{activeMeta.label_zh}，请上传本地图片或点击上方搜索已有视频抽帧/定妆资产。</p>
              ) : (
                <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
                  {repoItems.map((item) => (
                    <article key={item.asset_id} className="rounded-lg border border-studio-border bg-studio-bg p-2.5 space-y-2">
                      <img src={item.preview_url} alt={item.title} className="w-full h-44 object-contain bg-black rounded" />
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-medium text-white truncate">{item.title}</span>
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-studio-elevated text-teal-300">
                          v{item.version} · {item.approval_status}
                        </span>
                      </div>
                      <div className="text-[11px] text-studio-muted">
                        规格：{item.width}×{item.height} · 绑定角色：{item.character_id || "未绑定"}
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <button type="button" onClick={() => runImageProcess(item, "crop")} className="px-2 py-1 rounded bg-studio-elevated hover:bg-studio-hover">
                          标准裁剪
                        </button>
                        <button type="button" onClick={() => runImageProcess(item, "cutout")} className="px-2 py-1 rounded bg-amber-700 hover:bg-amber-600 text-white">
                          主体抠图
                        </button>
                        <button type="button" onClick={() => runImageProcess(item, "bind")} className="px-2 py-1 rounded bg-sky-700 hover:bg-sky-600 text-white">
                          绑定至 {charBindName}
                        </button>
                        {activeType === "character_portrait" && (
                          <button type="button" onClick={() => runImageProcess(item, "approve")} className="px-2 py-1 rounded bg-emerald-700 hover:bg-emerald-600 text-white">
                            定妆审批通过
                          </button>
                        )}
                      </div>
                    </article>
                  ))}
                  {hits.map((h, i) => (
                    <article key={`${h.id}_${i}`} className="rounded-lg border border-studio-border bg-studio-bg p-2.5 space-y-1.5">
                      <img src={h.preview_url || h.thumbnail || h.url} alt={h.title} className="w-full h-44 object-contain bg-black rounded" />
                      <div className="font-medium text-white truncate">{h.title}</div>
                      <div className="text-[11px] text-studio-muted">{h.source_label}</div>
                    </article>
                  ))}
                </div>
              )}
            </section>
          )}
        </div>
      )}
    </div>
  );
};

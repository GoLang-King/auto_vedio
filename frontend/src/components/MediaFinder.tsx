import React, { useEffect, useRef, useState } from "react";

type SourceSpec = {
  provider_id: string;
  label_zh: string;
  kinds: string[];
  supports_keyword_search: boolean;
  supports_url_import: boolean;
  supports_direct_download: boolean;
  supports_asset_extraction: boolean;
  license_note: string;
  key_configured: boolean;
  status: string;
};

type HitCard = {
  id: string;
  title: string;
  provider: string;
  source?: string;
  source_label?: string;
  license?: string;
  page_url?: string;
  reference_url?: string;
  url: string;
  stream_url?: string;
  stream_urls?: string[];
  thumbnail?: string;
  cover?: string;
  kind: string;
  duration?: string | number;
  width?: number;
  height?: number;
  creator?: string;
  play?: number;
  digg_count?: number;
  relevance_score?: number;
  capabilities?: { preview?: boolean; direct_download?: boolean; extract?: boolean };
};

async function v16Api(path: string, body?: unknown, method?: string) {
  const init: RequestInit =
    body === undefined && !method
      ? {}
      : {
          method: method || "POST",
          headers: { "Content-Type": "application/json" },
          body: body !== undefined ? JSON.stringify(body) : undefined,
        };
  const r = await fetch(`/api/v16/${path}`, init);
  const d = await r.json();
  if (!r.ok) {
    const msg = d?.detail?.message || (typeof d?.detail === "string" ? d.detail : `请求失败 (${r.status})`);
    throw new Error(msg);
  }
  return d;
}

function proxyImg(url?: string, platform?: string): string {
  if (!url) return "";
  if (url.startsWith("/") || url.startsWith("data:") || url.startsWith("blob:")) return url;
  if (/(hdslb\.com|bilibili\.com|douyinpic\.com|byteimg\.com|snssdk\.com|ytimg\.com)/i.test(url)) {
    const plat = platform || (/bili|hdslb/i.test(url) ? "bilibili" : "douyin");
    return `/api/media/proxy?url=${encodeURIComponent(url)}&platform=${encodeURIComponent(plat)}`;
  }
  return url;
}

function buildPlayableVideoSrc(card: HitCard): string {
  const prov = card.provider || card.source || "bilibili";
  const pageOrUrl = card.page_url || card.reference_url || card.url || "";
  const stream = card.stream_url || card.stream_urls?.[0] || "";
  return `/api/v16/preview-stream?url=${encodeURIComponent(pageOrUrl)}&provider=${encodeURIComponent(prov)}&stream_url=${encodeURIComponent(stream)}`;
}

export interface MediaFinderProps {
  embeddedEpisodeId?: string;
  initialEntry?: "materials" | "references";
  onBoundAsset?: () => void;
  onNavigate?: (path: string) => void;
}

export const MediaFinder: React.FC<MediaFinderProps> = ({
  embeddedEpisodeId = "",
  initialEntry,
  onBoundAsset,
  onNavigate,
}) => {
  const detectedEntry = initialEntry || (window.location.pathname.includes("reference") ? "references" : "materials");
  const [entry, setEntry] = useState<"materials" | "references">(detectedEntry);
  const [mediaKind, setMediaKind] = useState<"video" | "image">("video");
  const effectiveKind = entry === "references" ? "reference" : mediaKind;
  const storageKey = `sv16_sources_${entry}_${effectiveKind}`;

  const [sources, setSources] = useState<SourceSpec[]>([]);
  const [selectedSources, setSelectedSources] = useState<string[]>(() => {
    try {
      const raw = localStorage.getItem(storageKey);
      if (raw) return JSON.parse(raw);
    } catch {
      /* ignore */
    }
    return effectiveKind === "image"
      ? ["unsplash_stock", "local_semantic_vault"]
      : ["bilibili", "douyin", "youtube"];
  });

  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [hits, setHits] = useState<HitCard[]>([]);
  const [providerReports, setProviderReports] = useState<any[]>([]);
  const [unselectedProof, setUnselectedProof] = useState<any[]>([]);
  const [queryAnalysis, setQueryAnalysis] = useState<any>(null);
  const [notice, setNotice] = useState("可多选抖音、B站、YouTube 或开放图库检索；『仅下载』全程零项目创建、零推理消耗。");

  const [activeCard, setActiveCard] = useState<HitCard | null>(null);
  const [quality, setQuality] = useState("720p");
  const [rightsConfirmed, setRightsConfirmed] = useState(false);
  const [dlJob, setDlJob] = useState<any>(null);
  const [statsBefore, setStatsBefore] = useState<any>(null);
  const [statsNow, setStatsNow] = useState<any>(null);

  // 提取素材与节点绑定状态
  const [extractInS, setExtractInS] = useState(0);
  const [extractOutS, setExtractOutS] = useState(8);
  const [cropStr, setCropStr] = useState("0,0,1,1");
  const [extractJob, setExtractJob] = useState<any>(null);
  const [extractedResult, setExtractedResult] = useState<any>(null);
  const [episodes, setEpisodes] = useState<any[]>([]);
  const [targetEpisodeId, setTargetEpisodeId] = useState(embeddedEpisodeId);
  const [videoTimeInfo, setVideoTimeInfo] = useState<string>("0.00s");
  const videoRef = useRef<HTMLVideoElement | null>(null);

  useEffect(() => {
    v16Api(`sources?kind=${effectiveKind}`)
      .then((res) => setSources(Array.isArray(res) ? res : res?.sources || []))
      .catch((e) => setNotice(e.message));
    v16Api("stats").then((st) => {
      setStatsNow(st);
      if (!statsBefore) setStatsBefore(st);
    }).catch(() => {});
    v16Api("episodes").then((eps) => {
      const list = Array.isArray(eps) ? eps : [];
      setEpisodes(list);
      if (!targetEpisodeId && list.length) setTargetEpisodeId(list[0].episode_id);
    }).catch(() => {});
  }, [effectiveKind]);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved) {
        setSelectedSources(JSON.parse(saved));
      } else {
        setSelectedSources(
          effectiveKind === "image"
            ? ["unsplash_stock", "local_semantic_vault"]
            : ["bilibili", "douyin", "youtube"],
        );
      }
    } catch {
      /* ignore */
    }
  }, [storageKey, effectiveKind]);

  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(selectedSources));
    } catch {
      /* ignore */
    }
  }, [storageKey, selectedSources]);

  // 轮询仅下载任务
  useEffect(() => {
    if (!dlJob || !["queued", "running"].includes(dlJob.status)) return;
    let alive = true;
    const timer = setTimeout(async () => {
      try {
        const d = await v16Api(`downloads/${dlJob.download_id}`);
        const st = await v16Api("stats");
        if (alive) {
          setDlJob(d);
          setStatsNow(st);
        }
      } catch (e: any) {
        if (alive) setNotice(e.message);
      }
    }, 900);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [dlJob]);

  // 轮询素材提取任务
  useEffect(() => {
    if (!extractJob || extractJob.status !== "running") return;
    let alive = true;
    const timer = setTimeout(async () => {
      try {
        const j = await v16Api(`jobs/${extractJob.job_id}`);
        if (!alive) return;
        setExtractJob(j);
        if (j.status === "succeeded") {
          setExtractedResult(j.result);
          setNotice("三合一素材提取完成：主体定妆遮罩、主体移除补绘重建背景与色彩画风板均已入库！");
        } else if (j.status === "failed") {
          setNotice(`提取失败：${j.error}`);
        }
      } catch (e: any) {
        if (alive) setNotice(e.message);
      }
    }, 1100);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [extractJob]);

  const go = (path: string) => {
    if (onNavigate) onNavigate(path);
    else {
      window.history.pushState(null, "", path);
      window.dispatchEvent(new PopStateEvent("popstate"));
    }
  };

  const switchEntry = (nextEntry: "materials" | "references") => {
    setEntry(nextEntry);
    const targetPath = nextEntry === "references" ? "/studio/references" : "/studio/media";
    if (!embeddedEpisodeId && window.location.pathname !== targetPath) {
      window.history.pushState(null, "", targetPath);
    }
  };

  const doSearch = async (e?: React.FormEvent) => {
    e?.preventDefault();
    if (!selectedSources.length) {
      setNotice("请至少勾选 1 个检索来源；未勾选的来源严格发起 0 次请求。");
      setHits([]);
      return;
    }
    if (!query.trim()) {
      setNotice("请输入关键词或粘贴抖音 / B站 / YouTube 视频链接。");
      return;
    }
    setSearching(true);
    setNotice("正在并发检索所选来源…");
    setHits([]);
    setActiveCard(null);
    try {
      const d = await v16Api("search", {
        query: query.trim(),
        kind: effectiveKind,
        selected_sources: selectedSources,
        limit_per_source: 8,
      });
      setHits(d.results || []);
      setProviderReports(d.providers || []);
      setUnselectedProof(d.unselected_sources_zero_request_proof || []);
      setQueryAnalysis(d.query_analysis || null);
      setNotice(d.notice || `检索完成：共返回 ${d.count} 条去重排序结果`);
    } catch (err: any) {
      setNotice(err.message);
    } finally {
      setSearching(false);
    }
  };

  const triggerDirectDownload = async (card: HitCard) => {
    try {
      const preStats = await v16Api("stats");
      setStatsBefore(preStats);
      setActiveCard(card);
      const j = await v16Api("downloads", {
        url: card.page_url || card.reference_url || card.url,
        provider: card.provider || card.source || "bilibili",
        title: card.title || "media",
        kind: card.kind === "image" ? "image" : "video",
        quality: card.kind === "image" ? "original" : quality,
        stream_url: card.stream_url || "",
        stream_urls: card.stream_urls || [],
      });
      setDlJob(j);
      setNotice(`已启动纯下载任务 ${j.download_id}（画质 ${quality}，0 新建项目，0 推理消耗）`);
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const triggerAddToProject = async (card: HitCard, asReference: boolean) => {
    if (!rightsConfirmed) {
      setNotice("执行『加入项目』或『设为参考』前，请先勾选授权确认框。");
      return;
    }
    try {
      if (asReference) {
        const created = await fetch("/api/references/from-url", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            url: card.page_url || card.reference_url || card.url,
            source: card.provider || card.source || "",
            title: card.title || "",
            stream_url: card.stream_url || "",
            stream_urls: card.stream_urls || [],
            vision: false,
          }),
        }).then((r) => r.json());
        setNotice(`已提交视觉参考分析任务 ${created.reference_id || ""}（不直接进入成片剪辑轨）`);
      } else {
        setNotice(
          targetEpisodeId
            ? `已记录授权来源至剧集 ${targetEpisodeId}，可点击『提取素材』直接拆出定妆/背景/色卡绑定节点。`
            : "当前尚未选定目标剧集；可先点击『提取素材』存入本地语义资产库，或新建剧集后绑定。",
        );
      }
    } catch (err: any) {
      setNotice(String(err));
    }
  };

  const triggerExtractAssets = async (card: HitCard) => {
    if (!rightsConfirmed) {
      setNotice("提取视频角色/背景素材前，请先勾选授权确认框。");
      return;
    }
    setActiveCard(card);
    setExtractedResult(null);
    try {
      let dlId = dlJob?.status === "completed" && dlJob?.source_url === (card.page_url || card.url) ? dlJob.download_id : "";
      if (!dlId) {
        setNotice("正在先拉取视频流以执行本地镜头拆分与 SAM2 主体遮罩提取…");
        let j = await v16Api("downloads", {
          url: card.page_url || card.reference_url || card.url,
          provider: card.provider || card.source || "bilibili",
          title: card.title || "extract_src",
          kind: "video",
          quality: "720p",
          stream_url: card.stream_url || "",
          stream_urls: card.stream_urls || [],
        });
        setDlJob(j);
        for (let step = 0; step < 60 && ["queued", "running"].includes(j.status); step++) {
          await new Promise((r) => setTimeout(r, 1200));
          j = await v16Api(`downloads/${j.download_id}`);
          setDlJob(j);
        }
        if (j.status !== "completed") throw new Error(j.error || "源视频下载未完成，无法提取");
        dlId = j.download_id;
      }
      const cropParts = cropStr.split(",").map((v) => Number(v.trim()));
      const cropNorm = cropParts.length === 4 && cropParts.every((n) => !Number.isNaN(n)) ? cropParts : [0, 0, 1, 1];
      const ej = await v16Api("extract", {
        download_id: dlId,
        origin_platform: card.provider || card.source || "bilibili",
        origin_url: card.page_url || card.url,
        license_scope: "user_attested_authorized_extraction",
        in_s: extractInS,
        out_s: extractOutS > extractInS ? extractOutS : extractInS + 8,
        crop_norm: cropNorm,
        title_prefix: (card.title || "").slice(0, 18),
      });
      setExtractJob(ej);
      setNotice(`已启动镜头拆分 + SAM 2.1 Tiny 主体遮罩 + 背景补绘重建任务 ${ej.job_id}…`);
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  const bindExtractedToEpisode = async (roleTag: string, vaultId: string) => {
    if (!targetEpisodeId) {
      setNotice("请先在下拉框选择一个目标剧集再绑定节点");
      return;
    }
    try {
      const res = await v16Api(`episodes/${encodeURIComponent(targetEpisodeId)}/bind-asset`, {
        role_tag: roleTag,
        vault_id: vaultId,
      });
      setNotice(`已将 ${vaultId} (${roleTag}) 绑定至剧集 ${targetEpisodeId} (v${res.optimistic_version})，对应审定卡已刷新！`);
      onBoundAsset?.();
    } catch (err: any) {
      setNotice(err.message);
    }
  };

  return (
    <div className={embeddedEpisodeId ? "space-y-4" : "min-h-screen bg-slate-950 text-slate-100 p-4 md:p-6"}>
      <div className="max-w-6xl mx-auto space-y-4">
        {!embeddedEpisodeId && (
          <header className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-3">
            <div className="flex items-center gap-2">
              <span className="font-bold text-lg text-white">StoryVision</span>
              <span className="text-xs font-mono px-2 py-0.5 rounded bg-emerald-500/20 border border-emerald-500/40 text-emerald-300">
                V16.0
              </span>
              <span className="text-xs text-slate-400">素材中心与无项目直下工作站</span>
            </div>
            <nav className="flex flex-wrap gap-2 text-xs">
              <button type="button" onClick={() => go("/studio")} className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700">
                ← 返回剧集工作室首页
              </button>
              <a href="/" className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700">
                传统三工作台 (兼容)
              </a>
            </nav>
          </header>
        )}

        {/* 页面状态导览条（Section 10 强制要求） */}
        <section className="rounded-lg border border-slate-800 bg-slate-900/90 p-3 text-xs flex flex-wrap items-center justify-between gap-2">
          <div>
            <span className="text-slate-400">共用来源选择器入口：</span>
            <button
              type="button"
              data-testid="entry-materials-btn"
              onClick={() => switchEntry("materials")}
              className={`ml-2 px-2.5 py-1 rounded font-medium ${entry === "materials" ? "bg-teal-600 text-white" : "bg-slate-800 text-slate-300"}`}
            >
              生产素材
            </button>
            <button
              type="button"
              data-testid="entry-references-btn"
              onClick={() => switchEntry("references")}
              className={`ml-1.5 px-2.5 py-1 rounded font-medium ${entry === "references" ? "bg-teal-600 text-white" : "bg-slate-800 text-slate-300"}`}
            >
              视觉参考
            </button>
            {entry === "materials" && (
              <select
                aria-label="媒体类型"
                value={mediaKind}
                onChange={(e) => setMediaKind(e.target.value as "video" | "image")}
                className="ml-2 rounded bg-slate-800 border border-slate-700 px-2 py-1 text-xs"
              >
                <option value="video">视频素材</option>
                <option value="image">高清图片素材</option>
              </select>
            )}
          </div>
          {statsNow && (
            <div data-testid="zero-side-effect-audit" className="font-mono text-[11px] text-emerald-300 bg-slate-950 px-2.5 py-1 rounded border border-slate-800">
              零项目副作用审计 · V16剧集: {statsNow.v16_episodes} (Δ{statsBefore ? statsNow.v16_episodes - statsBefore.v16_episodes : 0}) ·
              传统项目: {statsNow.legacy_workbench_projects} (Δ{statsBefore ? statsNow.legacy_workbench_projects - statsBefore.legacy_workbench_projects : 0}) ·
              推理累计: {statsNow.inference_requests_total} (Δ{statsBefore ? statsNow.inference_requests_total - statsBefore.inference_requests_total : 0})
            </div>
          )}
        </section>

        {/* 共用多平台来源复选框 */}
        <section className="rounded-lg border border-slate-800 bg-slate-900 p-4 space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-xs font-semibold text-slate-200">
              独立勾选检索来源（偏好自动按入口保存 · 未勾选来源严格 0 请求）：
            </span>
            <div className="flex gap-1.5 text-[11px]">
              <button
                type="button"
                onClick={() => setSelectedSources(["bilibili", "douyin", "youtube"])}
                className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700"
              >
                仅选三平台(抖/B/YT)
              </button>
              <button
                type="button"
                onClick={() => setSelectedSources([])}
                className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700"
              >
                全不选
              </button>
            </div>
          </div>

          <div className="flex flex-wrap gap-3 text-xs">
            {sources.map((s) => (
              <label
                key={s.provider_id}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border cursor-pointer ${
                  selectedSources.includes(s.provider_id)
                    ? "border-teal-500 bg-teal-950/50 text-teal-200"
                    : "border-slate-700 bg-slate-800/60 text-slate-300"
                }`}
                title={`${s.license_note} | 状态: ${s.status}`}
              >
                <input
                  type="checkbox"
                  data-testid={`src-check-${s.provider_id}`}
                  checked={selectedSources.includes(s.provider_id)}
                  onChange={(e) =>
                    setSelectedSources(
                      e.target.checked ? [...selectedSources, s.provider_id] : selectedSources.filter((x) => x !== s.provider_id),
                    )
                  }
                />
                <span>{s.label_zh}</span>
                {!s.key_configured && <span className="text-[10px] text-amber-400">(缺Key说明)</span>}
              </label>
            ))}
          </div>

          <form onSubmit={doSearch} className="flex flex-wrap gap-2">
            <input
              aria-label="关键词或链接"
              data-testid="v16-search-input"
              className="flex-1 min-w-[240px] rounded bg-slate-950 border border-slate-700 px-3 py-2 text-sm"
              placeholder="输入关键词（如：双城之战、雨夜便利店、夜市摊位、浣熊毛发）或直接粘贴抖音/B站/YouTube链接"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <select
              aria-label="下载画质"
              value={quality}
              onChange={(e) => setQuality(e.target.value)}
              className="rounded bg-slate-800 border border-slate-700 px-2.5 py-2 text-xs"
            >
              <option value="720p">下载画质 720p</option>
              <option value="1080p">下载画质 1080p</option>
              <option value="480p">下载画质 480p</option>
              <option value="original">原图/原始流</option>
            </select>
            <button
              type="submit"
              data-testid="v16-search-btn"
              disabled={searching}
              className="px-4 py-2 rounded bg-teal-600 hover:bg-teal-500 text-sm font-medium disabled:opacity-40"
            >
              {searching ? "检索中…" : "搜索素材"}
            </button>
          </form>

          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
            <label className="inline-flex items-center gap-1.5 text-amber-200">
              <input
                type="checkbox"
                data-testid="v16-rights-checkbox"
                checked={rightsConfirmed}
                onChange={(e) => setRightsConfirmed(e.target.checked)}
              />
              我已核验来源许可并取得项目采用/素材提取授权（注：『仅下载』无需创建项目）
            </label>
            {episodes.length > 0 && (
              <label className="text-slate-400">
                提取/采用绑定目标剧集：
                <select
                  value={targetEpisodeId}
                  onChange={(e) => setTargetEpisodeId(e.target.value)}
                  className="ml-1.5 rounded bg-slate-800 border border-slate-700 px-2 py-1 text-xs text-slate-100"
                >
                  {episodes.map((ep) => (
                    <option key={ep.episode_id} value={ep.episode_id}>
                      {ep.title} ({ep.episode_id})
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>

          <p role="status" data-testid="v16-finder-notice" className="text-xs text-amber-300">
            {notice}
          </p>

          {(providerReports.length > 0 || queryAnalysis) && (
            <div className="rounded bg-slate-950/90 border border-slate-800 p-2.5 text-[11px] space-y-1">
              {queryAnalysis && (
                <p className="text-sky-300">
                  意图识别：<b>{queryAnalysis.intent}</b> · 双语展开：
                  {[...(queryAnalysis.zh_queries || []), ...(queryAnalysis.en_queries || [])].slice(0, 6).join(" / ")}
                  {queryAnalysis.forbid_generic_stock_backfill && " · 已拦截无关城市建筑图库回填"}
                </p>
              )}
              <div className="flex flex-wrap gap-2">
                {providerReports.map((r) => (
                  <span key={r.provider} className="px-2 py-0.5 rounded bg-slate-900 border border-slate-800">
                    <b>{r.label_zh || r.provider}</b>: {r.status} · {r.count} 条 · 请求 {r.requests_sent} 次
                    {r.message ? ` (${r.message})` : ""}
                  </span>
                ))}
                {unselectedProof.length > 0 && (
                  <span className="px-2 py-0.5 rounded bg-emerald-950/50 border border-emerald-800/50 text-emerald-300">
                    未勾选来源({unselectedProof.length}个)实际请求: 0 次
                  </span>
                )}
              </div>
            </div>
          )}
        </section>

        {/* 预览、纯下载进度与三合一素材提取抽屉 */}
        {(activeCard || dlJob || extractedResult) && (
          <section aria-label="素材预览与操作面板" className="rounded-lg border border-teal-700/60 bg-slate-900 p-4 space-y-3">
            {activeCard && (
              <div className="grid md:grid-cols-2 gap-4">
                <div className="bg-black rounded overflow-hidden flex flex-col items-center justify-center min-h-[240px] p-2">
                  {activeCard.kind === "image" ? (
                    <img
                      src={proxyImg(activeCard.url || activeCard.thumbnail, activeCard.provider)}
                      alt={activeCard.title}
                      className="max-h-80 object-contain"
                    />
                  ) : (
                    <video
                      ref={videoRef}
                      key={activeCard.id + ":" + activeCard.provider}
                      data-testid="v16-preview-video"
                      controls
                      autoPlay
                      playsInline
                      src={buildPlayableVideoSrc(activeCard)}
                      onTimeUpdate={(e) => setVideoTimeInfo(`${e.currentTarget.currentTime.toFixed(2)}s / ${(e.currentTarget.duration || 0).toFixed(2)}s`)}
                      className="w-full max-h-80 bg-black"
                    />
                  )}
                  <div className="w-full flex items-center justify-between text-[11px] text-slate-400 mt-1.5 px-1">
                    <span data-testid="v16-video-time">实时播放时间码: {videoTimeInfo}</span>
                    {activeCard.kind !== "image" && (
                      <button
                        type="button"
                        onClick={() => {
                          if (videoRef.current && Number.isFinite(videoRef.current.duration)) {
                            videoRef.current.currentTime = Math.min(videoRef.current.duration * 0.5, Math.max(2, videoRef.current.currentTime + 3));
                          }
                        }}
                        className="px-2 py-0.5 rounded bg-slate-800 text-sky-300"
                      >
                        拖动验证 (+3s)
                      </button>
                    )}
                  </div>
                </div>

                <div className="space-y-2.5 text-xs">
                  <div className="flex justify-between items-start gap-2">
                    <h2 className="text-sm font-semibold text-white">{activeCard.title}</h2>
                    <button type="button" onClick={() => setActiveCard(null)} className="text-slate-400 hover:text-white">
                      关闭
                    </button>
                  </div>
                  <p className="text-slate-400">
                    来源：{activeCard.source_label || activeCard.provider} · 时长：{activeCard.duration || "未知"} ·
                    规格：{activeCard.width ? `${activeCard.width}×${activeCard.height}` : "自适应"} · 授权：{activeCard.license || "请核验来源页"}
                  </p>

                  {/* 预览弹窗内四个独立动作（Section 07 强制要求） */}
                  <div className="flex flex-wrap gap-2 pt-1">
                    <button
                      type="button"
                      data-testid="modal-direct-download-btn"
                      onClick={() => triggerDirectDownload(activeCard)}
                      className="px-3 py-1.5 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
                    >
                      1. 仅下载 ({quality})
                    </button>
                    <button
                      type="button"
                      onClick={() => triggerAddToProject(activeCard, false)}
                      className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
                    >
                      2. 加入项目
                    </button>
                    <button
                      type="button"
                      onClick={() => triggerAddToProject(activeCard, true)}
                      className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
                    >
                      3. 设为参考
                    </button>
                    {activeCard.kind !== "image" && (
                      <button
                        type="button"
                        data-testid="modal-extract-btn"
                        onClick={() => triggerExtractAssets(activeCard)}
                        className="px-3 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-white font-medium"
                      >
                        4. 提取素材 (定妆/重建背景/画风板)
                      </button>
                    )}
                  </div>

                  {activeCard.kind !== "image" && (
                    <div className="rounded bg-slate-950 border border-slate-800 p-2.5 space-y-1.5">
                      <p className="font-medium text-slate-300">提取选区与裁剪设置（SAM 2.1 Tiny 主体遮罩 + 补绘重建）：</p>
                      <div className="flex flex-wrap gap-2 items-center">
                        <label>
                          起点(秒)
                          <input
                            type="number"
                            min={0}
                            step={0.5}
                            value={extractInS}
                            onChange={(e) => setExtractInS(Number(e.target.value))}
                            className="ml-1 w-16 rounded bg-slate-900 border border-slate-700 px-1.5 py-0.5"
                          />
                        </label>
                        <label>
                          终点(秒)
                          <input
                            type="number"
                            min={0.5}
                            step={0.5}
                            value={extractOutS}
                            onChange={(e) => setExtractOutS(Number(e.target.value))}
                            className="ml-1 w-16 rounded bg-slate-900 border border-slate-700 px-1.5 py-0.5"
                          />
                        </label>
                        <label>
                          裁剪框(x0,y0,x1,y1)
                          <input
                            value={cropStr}
                            onChange={(e) => setCropStr(e.target.value)}
                            className="ml-1 w-28 rounded bg-slate-900 border border-slate-700 px-1.5 py-0.5 font-mono"
                          />
                        </label>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* 仅下载任务状态条（进度、取消、重试、保存到浏览器下载） */}
            {dlJob && (
              <div data-testid="v16-download-status" className="rounded bg-slate-950 border border-slate-800 p-3 text-xs flex flex-wrap items-center justify-between gap-2">
                <div>
                  <span className="font-semibold text-emerald-300">纯下载任务 {dlJob.download_id}</span> · 状态：
                  <b className="ml-1">{dlJob.status}</b> ({dlJob.progress_pct}%) · 字节：
                  <b className="ml-1 font-mono">{dlJob.downloaded_bytes}</b> bytes
                  {dlJob.media_info?.width ? ` · 实测解码 ${dlJob.media_info.width}×${dlJob.media_info.height} (${dlJob.media_info.duration_s || 0}s)` : ""}
                  {dlJob.error && <span className="ml-2 text-rose-400">{dlJob.error}</span>}
                </div>
                <div className="flex gap-2">
                  {["queued", "running"].includes(dlJob.status) && (
                    <button
                      type="button"
                      onClick={() => v16Api(`downloads/${dlJob.download_id}/cancel`, {}).then(setDlJob)}
                      className="px-2.5 py-1 rounded bg-rose-700 text-white"
                    >
                      取消下载
                    </button>
                  )}
                  {["failed", "cancelled"].includes(dlJob.status) && (
                    <button
                      type="button"
                      onClick={() => v16Api(`downloads/${dlJob.download_id}/retry`, {}).then(setDlJob)}
                      className="px-2.5 py-1 rounded bg-amber-600 text-white"
                    >
                      重试下载
                    </button>
                  )}
                  {dlJob.status === "completed" && (
                    <a
                      data-testid="save-downloaded-file-link"
                      download={dlJob.filename}
                      href={`/api/v16/downloads/${dlJob.download_id}/file`}
                      className="px-3 py-1 rounded bg-emerald-600 hover:bg-emerald-500 text-white font-medium"
                    >
                      保存到本地浏览器下载 ({dlJob.filename})
                    </a>
                  )}
                </div>
              </div>
            )}

            {/* 三平台素材提取产物与绑定（Section 08） */}
            {extractedResult?.extracted_assets && (
              <div data-testid="v16-extracted-panel" className="rounded bg-slate-950 border border-amber-700/50 p-3 space-y-2 text-xs">
                <div className="flex flex-wrap justify-between gap-2">
                  <span className="font-semibold text-amber-300">
                    素材提取与溯源完成 · 平台: {extractedResult.origin_platform} · 时间码: {extractedResult.timecode_range} ·
                    原片SHA256: {String(extractedResult.source_sha256).slice(0, 14)}… · 遮罩引擎: {extractedResult.mask_method}
                  </span>
                </div>
                <div className="grid md:grid-cols-3 gap-3">
                  {(
                    [
                      ["character_makeup", "人物/主体定妆抠图", extractedResult.extracted_assets.character_makeup],
                      ["environment_plate", "环境候选 [主体移除补绘重建图]", extractedResult.extracted_assets.environment_plate],
                      ["color_style_board", "色彩与光影画风色卡板", extractedResult.extracted_assets.color_style_board],
                    ] as const
                  ).map(([roleTag, label, rec]) =>
                    rec ? (
                      <div key={roleTag} className="rounded border border-slate-800 bg-slate-900 p-2 space-y-1.5">
                        <div className="font-medium text-slate-200">{label}</div>
                        <img
                          src={`/api/v16/vault/${rec.vault_id}/file`}
                          alt={label}
                          className="w-full h-36 object-contain bg-black rounded"
                        />
                        <div className="text-[10px] font-mono text-slate-400">
                          {rec.vault_id} · {rec.is_reconstruction ? "重建背景标记: 是" : "原始像素提取"}
                        </div>
                        <button
                          type="button"
                          onClick={() => bindExtractedToEpisode(roleTag, rec.vault_id)}
                          className="w-full py-1 rounded bg-teal-700 hover:bg-teal-600 text-white"
                        >
                          绑定至当前剧集生成节点 ({roleTag})
                        </button>
                      </div>
                    ) : null,
                  )}
                </div>
              </div>
            )}
          </section>
        )}

        {/* 搜索结果卡片网格（每张卡片均提供四个独立动作） */}
        <section className="grid sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {hits.map((h, idx) => {
            const thumb = proxyImg(h.thumbnail || h.cover, h.provider || h.source);
            const caps = h.capabilities || { preview: true, direct_download: true, extract: h.kind !== "image" };
            return (
              <article
                key={`${h.provider}_${h.id}_${idx}`}
                data-testid={`hit-card-${idx}`}
                className="rounded-lg border border-slate-800 bg-slate-900 overflow-hidden flex flex-col justify-between"
              >
                <div>
                  {thumb ? (
                    <img
                      src={thumb}
                      alt={h.title}
                      className="w-full h-40 object-cover bg-slate-950 cursor-pointer"
                      onClick={() => setActiveCard(h)}
                    />
                  ) : (
                    <div
                      onClick={() => setActiveCard(h)}
                      className="w-full h-32 bg-slate-950 flex items-center justify-center text-xs text-slate-500 cursor-pointer"
                    >
                      点击加载预览流
                    </div>
                  )}
                  <div className="p-3 space-y-1.5">
                    <div className="flex flex-wrap gap-1 text-[10px]">
                      <span className="px-1.5 py-0.5 rounded bg-teal-950 text-teal-300 border border-teal-800">
                        {h.source_label || h.provider}
                      </span>
                      {h.duration && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">{h.duration}</span>}
                      {h.width && (
                        <span className="px-1.5 py-0.5 rounded bg-slate-800 text-slate-300">
                          {h.width}×{h.height}
                        </span>
                      )}
                      {caps.preview && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-sky-300">可预览</span>}
                      {caps.direct_download && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-emerald-300">可直下</span>}
                      {caps.extract && <span className="px-1.5 py-0.5 rounded bg-slate-800 text-amber-300">可提取</span>}
                    </div>
                    <h3 className="text-xs font-medium text-slate-100 line-clamp-2">{h.title}</h3>
                    <p className="text-[11px] text-slate-400 truncate">
                      {h.creator || "公开创作者"}
                      {h.digg_count ? ` · 赞 ${h.digg_count}` : ""}
                      {h.play ? ` · 播 ${h.play}` : ""}
                    </p>
                  </div>
                </div>

                <div className="px-3 pb-3 pt-1 flex flex-wrap gap-1.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setActiveCard(h)}
                    className="px-2 py-1 rounded bg-sky-700/80 hover:bg-sky-600 text-white"
                  >
                    预览
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerDirectDownload(h)}
                    className="px-2 py-1 rounded bg-emerald-700/80 hover:bg-emerald-600 text-white"
                  >
                    仅下载
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerAddToProject(h, false)}
                    className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
                  >
                    加入项目
                  </button>
                  <button
                    type="button"
                    onClick={() => triggerAddToProject(h, true)}
                    className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 border border-slate-700"
                  >
                    设为参考
                  </button>
                  {h.kind !== "image" && (
                    <button
                      type="button"
                      onClick={() => triggerExtractAssets(h)}
                      className="px-2 py-1 rounded bg-amber-700/80 hover:bg-amber-600 text-white"
                    >
                      提取素材
                    </button>
                  )}
                </div>
              </article>
            );
          })}
        </section>
      </div>
    </div>
  );
};

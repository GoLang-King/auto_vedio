import { HistoryBin, useHistoryBin } from "./HistoryBin";
import { useEffect, useRef, useState } from "react";
import { AssetCenterV161 } from "./AssetCenterV161";

type StudioPage = "home" | "create" | "sequel" | "media" | "review" | "storyboard" | "timeline" | "workflow";

async function v16Req(path: string, body?: unknown, method?: string) {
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
    const msg = d?.detail?.message || (typeof d?.detail === "string" ? d.detail : `请求未完成 (${r.status})`);
    throw new Error(msg);
  }
  return d;
}

function parseRoute(pathname: string, search = ""): { page: StudioPage; episodeId: string; parentParam: string } {
  const qs = new URLSearchParams(search || "");
  const parentParam = qs.get("parent") || "";
  if (pathname === "/studio/create" || pathname.startsWith("/studio/create/")) {
    return { page: "create", episodeId: "", parentParam: "" };
  }
  if (pathname === "/studio/sequel" || pathname.startsWith("/studio/sequel/")) {
    return { page: "sequel", episodeId: "", parentParam };
  }
  if (pathname.startsWith("/studio/media") || pathname.startsWith("/studio/references")) {
    return { page: "media", episodeId: "", parentParam: "" };
  }
  const m = pathname.match(/^\/studio\/episodes\/([^/]+)(?:\/([^/]+))?/);
  if (m) {
    const epId = decodeURIComponent(m[1]);
    const sub = (m[2] || "review") as StudioPage;
    const valid: StudioPage[] = ["review", "storyboard", "timeline", "workflow", "media", "home", "create", "sequel"];
    return { page: valid.includes(sub) ? sub : "review", episodeId: epId, parentParam: "" };
  }
  return { page: "home", episodeId: "", parentParam };
}

export function EpisodeStudio() {
  const [loc, setLoc] = useState(() => window.location.pathname + window.location.search);
  useEffect(() => {
    const onSync = () => setLoc(window.location.pathname + window.location.search);
    window.addEventListener("popstate", onSync);
    window.addEventListener("sv:navigate", onSync);
    return () => {
      window.removeEventListener("popstate", onSync);
      window.removeEventListener("sv:navigate", onSync);
    };
  }, []);

  const navigate = (nextPath: string) => {
    const cur = window.location.pathname + window.location.search;
    if (nextPath !== cur) {
      window.history.pushState(null, "", nextPath);
      setLoc(nextPath);
      window.dispatchEvent(new Event("sv:navigate"));
    }
  };

  const [pathname, rawSearch = ""] = loc.split("?");
  const { page, episodeId, parentParam } = parseRoute(pathname, rawSearch ? `?${rawSearch}` : "");
  const [ep, setEp] = useState<any>(null);
  const [agentProposal, setAgentProposal] = useState<any>(null);
  const [allHistory, setHistory] = useState<any[]>([]);
  const bin = useHistoryBin("episodes");
  const history = allHistory.filter(h=>!bin.hidden.includes(h.episode_id));
  const [seriesList, setSeriesList] = useState<any[]>([]);
  const [selectedSeriesId, setSelectedSeriesId] = useState(() => {
    try { return sessionStorage.getItem("sv161_series_id") || "xiaren_2d_series"; } catch { return "xiaren_2d_series"; }
  });
  const [parentEpisodeId, setParentEpisodeId] = useState(() => {
    if (parentParam) return parentParam;
    try { return sessionStorage.getItem("sv161_parent_ep") || ""; } catch { return ""; }
  });
  const [sceneOverride, setSceneOverride] = useState("");
  const [storyInput, setStoryInput] = useState(() => {
    try { return sessionStorage.getItem("sv161_story_draft") || ""; } catch { return ""; }
  });
  const [titleInput, setTitleInput] = useState(() => {
    try { return sessionStorage.getItem("sv161_title_draft") || ""; } catch { return ""; }
  });
  const [systemHealth, setSystemHealth] = useState<any>(null);
  const storyTextareaRef = useRef<HTMLTextAreaElement | null>(null);

  useEffect(() => {
    try {
      sessionStorage.setItem("sv161_series_id", selectedSeriesId);
      sessionStorage.setItem("sv161_parent_ep", parentEpisodeId);
      sessionStorage.setItem("sv161_story_draft", storyInput);
      sessionStorage.setItem("sv161_title_draft", titleInput);
    } catch { /* ignore storage restrictions */ }
  }, [selectedSeriesId, parentEpisodeId, storyInput, titleInput]);

  useEffect(() => {
    if (page === "sequel" && parentParam && parentParam !== parentEpisodeId) {
      setParentEpisodeId(parentParam);
    }
    if (page === "create" || page === "sequel") {
      setTimeout(() => storyTextareaRef.current?.focus(), 60);
    }
  }, [page, parentParam]);

  const [approver, setApprover] = useState("");
  const [isTestApproval, setIsTestApproval] = useState(false);
  const [pilotOnly, setPilotOnly] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [prefReason, setPrefReason] = useState("");
  const [seriesDiff, setSeriesDiff] = useState<any>(null);

  const [dagInfo, setDagInfo] = useState<any>(null);
  const [enhancers, setEnhancers] = useState<any[]>([]);
  const [lipReport, setLipReport] = useState<any>(null);
  const [incrementalProof, setIncrementalProof] = useState<any>(null);
  const [shotEdits, setShotEdits] = useState<Record<string, any>>({});
  const [subtitleColor, setSubtitleColor] = useState("#FFE05C");
  const [detailOpen, setDetailOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState("就绪 · StoryVision V16.1 统一分页面影视工作室");

  const refreshAll = async (targetEpId = episodeId) => {
    const [eps, sers, enh, health] = await Promise.all([
      v16Req("episodes"),
      v16Req("series"),
      v16Req("enhancers"),
      v16Req("system/health").catch(() => null),
    ]);
    setHistory(Array.isArray(eps) ? eps : []);
    setSeriesList(Array.isArray(sers) ? sers : []);
    setEnhancers(Array.isArray(enh?.enhancers) ? enh.enhancers : Array.isArray(enh) ? enh : []);
    if (health) setSystemHealth(health);
    if (!selectedSeriesId && sers?.length) setSelectedSeriesId(sers[0].series_id);
    if (targetEpId) {
      const [epDoc, dagDoc] = await Promise.all([
        v16Req(`episodes/${encodeURIComponent(targetEpId)}`),
        v16Req(`episodes/${encodeURIComponent(targetEpId)}/dag`),
      ]);
      setEp(epDoc);
      setDagInfo(dagDoc);
    } else {
      setEp(null);
      setDagInfo(null);
    }
  };

  useEffect(() => {
    refreshAll(episodeId).catch((e) => setBanner(e.message));
  }, [episodeId, page]);

  // 后台异步任务实时同步
  useEffect(() => {
    if (!episodeId) return;
    let alive = true;
    const timer = setInterval(async () => {
      try {
        const jobs = (await v16Req("jobs")).filter((j: any) => j.episode_id === episodeId);
        if (!alive || !jobs.length) return;
        const latest = await v16Req(`jobs/${jobs[0].job_id}`);
        if (!alive) return;
        if (latest.status === "running") {
          const d = await v16Req(`episodes/${encodeURIComponent(episodeId)}/dag`);
          if (alive) {
            setDagInfo(d);
            setBanner(`后台执行中：${latest.kind} (${d.latest_run?.current_node_id || "排队中"} · ${d.latest_run?.progress_pct || 0}%)`);
          }
        } else {
          if (latest.kind === "lipsync_eval" && latest.result) setLipReport(latest.result);
          if (latest.result?.incremental_proof) setIncrementalProof(latest.result.incremental_proof);
          const [epDoc, d] = await Promise.all([
            v16Req(`episodes/${encodeURIComponent(episodeId)}`),
            v16Req(`episodes/${encodeURIComponent(episodeId)}/dag`),
          ]);
          if (alive) {
            setEp(epDoc);
            setDagInfo(d);
            setBanner(
              latest.status === "failed"
                ? `任务失败：${latest.error}（可点击重试或从检查点恢复）`
                : `任务已完成：${latest.kind}`,
            );
          }
        }
      } catch {
        /* ignore transient poll errors */
      }
    }, 2400);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [episodeId]);

  const act = async (fn: () => Promise<void>) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
    } catch (e: any) {
      setBanner(e.message || String(e));
    } finally {
      setBusy(false);
    }
  };

  const unconfirmedCards = ep
    ? Object.entries(ep.approvals || {})
        .filter(([, c]: any) => c.status !== "approved")
        .map(([, c]: any) => c.title_zh)
    : [];

  const navItems: Array<{ key: StudioPage; label: string; path: string; needEp?: boolean }> = [
    { key: "home", label: "首页总览", path: "/studio" },
    { key: "create", label: "入口 A · 说个故事", path: "/studio/create" },
    { key: "media", label: "入口 B · 统一素材中心", path: "/studio/media" },
    { key: "sequel", label: "入口 C · 续做上集", path: parentEpisodeId ? `/studio/sequel?parent=${encodeURIComponent(parentEpisodeId)}` : "/studio/sequel" },
    { key: "review", label: "3. 故事 / 角色与风格", path: episodeId ? `/studio/episodes/${episodeId}/review` : "/studio/create", needEp: true },
    { key: "storyboard", label: "4. 分镜 / 声音与口型", path: episodeId ? `/studio/episodes/${episodeId}/storyboard` : "/studio/create", needEp: true },
    { key: "timeline", label: "5. 时间线 / 导出与草稿", path: episodeId ? `/studio/episodes/${episodeId}/timeline` : "/studio/create", needEp: true },
    { key: "workflow", label: "6. 高级工作流 / 任务中心", path: episodeId ? `/studio/episodes/${episodeId}/workflow` : "/studio/create", needEp: true },
  ];

  const activeSeries = seriesList.find((s) => s.series_id === (ep?.series_id || selectedSeriesId)) || seriesList[0];

  return (
    <div className="h-screen w-screen flex flex-col bg-slate-950 text-slate-100 overflow-hidden">
      {/* 顶部统一版本号、面包屑与任务状态栏 */}
      <header className="min-h-12 px-3 py-1.5 border-b border-slate-800 bg-slate-900 flex flex-wrap items-center justify-between gap-2 shrink-0">
        <div className="flex items-center gap-2 text-xs">
          <button type="button" onClick={() => navigate("/studio")} className="font-bold text-sm text-white">
            StoryVision
          </button>
          <span data-testid="v16-version-badge" className="font-mono px-1.5 py-0.5 rounded bg-teal-500/20 border border-teal-500/40 text-teal-300">
            V16.1
          </span>
          <span className="text-slate-500">/</span>
          <span className="text-slate-300 font-medium">{navItems.find((n) => n.key === page)?.label}</span>
          {ep && (
            <>
              <span className="text-slate-500">/</span>
              <span className="text-amber-300 truncate max-w-[260px]">
                {ep.title} (v{ep.optimistic_version})
              </span>
            </>
          )}
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span role="status" data-testid="v16-top-status" className="text-emerald-300 truncate max-w-[360px]">
            {busy ? "正在提交操作…" : banner}
          </span>
          <button
            type="button"
            onClick={() => setDetailOpen(!detailOpen)}
            className="px-2 py-1 rounded bg-slate-800 border border-slate-700 hover:bg-slate-700"
          >
            {detailOpen ? "收起详情" : "展开详情"}
          </button>
          <button
            type="button"
            data-testid="switch-to-classic-btn"
            onClick={() => navigate("/materials")}
            className="px-2 py-1 rounded bg-slate-800 border border-slate-700 hover:bg-slate-700"
          >
            切换传统三工作台
          </button>
        </div>
      </header>

      <div className="flex-1 min-h-0 flex overflow-hidden">
        {/* 左侧项目与步骤目录（窄屏可紧凑滚动，不挤压主区） */}
        <aside className="w-56 md:w-64 shrink-0 border-r border-slate-800 bg-slate-900/70 overflow-y-auto p-3 space-y-4 text-xs">
          <nav aria-label="工作室目录" className="space-y-1">
            <div className="text-[11px] font-semibold text-slate-400 uppercase px-2 mb-1">制作目录</div>
            {navItems.map((item) => {
              const disabled = Boolean(item.needEp && !episodeId);
              const active = page === item.key;
              return (
                <button
                  key={item.key}
                  type="button"
                  data-testid={`nav-${item.key}`}
                  disabled={disabled}
                  onClick={() => navigate(item.path)}
                  className={`w-full text-left px-2.5 py-2 rounded transition-colors disabled:opacity-40 ${
                    active ? "bg-teal-600 text-white font-medium" : "hover:bg-slate-800 text-slate-300"
                  }`}
                >
                  {item.label}
                </button>
              );
            })}
          </nav>

          <div className="border-t border-slate-800 pt-3 space-y-1.5">
            <div className="text-[11px] font-semibold text-slate-400 px-1">最近剧集 ({history.length})</div>
            <HistoryBin bin={bin} items={allHistory.map(h=>({id:h.episode_id,title:h.title||h.episode_id}))}
              onRemoved={ids=>{if(ids.includes(parentEpisodeId))setParentEpisodeId("");if(ids.includes(episodeId))navigate("/studio");}}/>
            {history.slice(0, 8).map((h) => (
              <button
                key={h.episode_id}
                type="button"
                onClick={() => navigate(`/studio/episodes/${h.episode_id}/review`)}
                className={`w-full text-left p-2 rounded border ${
                  h.episode_id === episodeId
                    ? "border-teal-500 bg-teal-950/40"
                    : "border-slate-800 bg-slate-900 hover:border-slate-700"
                }`}
              >
                <div className="font-medium truncate text-slate-100">{h.title}</div>
                <div className="text-[10px] text-slate-400">
                  {h.series_id} v{h.pinned_series_version} · 审定 {h.approved_cards} · {h.has_master_video ? "已成片" : "制作中"}
                </div>
              </button>
            ))}
          </div>
        </aside>

        {/* 中间主区：只显示当前步骤 */}
        <main className="flex-1 min-w-0 overflow-y-auto p-4 md:p-6">
          <div className="max-w-5xl mx-auto space-y-5">
            {/* 步骤上下文横幅：上一步产物 / 当前状态 / 下一步按钮 / 被阻塞原因 */}
            {page !== "media" && (
              <section data-testid="step-context-bar" className="rounded-lg border border-slate-800 bg-slate-900/90 p-3 text-xs flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-0.5">
                  <div>
                    <span className="text-slate-400">上一步产物：</span>
                    <span>
                      {!ep
                        ? "系列模板与已授权素材库已就绪"
                        : page === "review"
                          ? `故事解析完成（锁定系列 ${ep.series_id} v${ep.pinned_series_version}）`
                          : page === "storyboard"
                            ? `四卡审定 ${4 - unconfirmedCards.length}/4 已通过`
                            : `分镜 ${ep.shots?.length || 0} 镜 · 统一时钟 ${ep.clock?.total_duration_s || 0}s`}
                    </span>
                  </div>
                  {unconfirmedCards.length > 0 && ep && (
                    <div className="text-amber-300">
                      阻塞原因：尚未确认【{unconfirmedCards.join("、")}】，生产节点自动停在待确认门禁。
                    </div>
                  )}
                </div>
                {ep && (
                  <div className="flex gap-2">
                    {page === "review" && ep.all_approved && (
                      <button
                        type="button"
                        onClick={() => navigate(`/studio/episodes/${ep.episode_id}/storyboard`)}
                        className="px-3 py-1.5 rounded bg-teal-600 text-white font-medium"
                      >
                        下一步：查看分镜与口型 →
                      </button>
                    )}
                    {page === "storyboard" && (
                      <button
                        type="button"
                        onClick={() => navigate(`/studio/episodes/${ep.episode_id}/timeline`)}
                        className="px-3 py-1.5 rounded bg-teal-600 text-white font-medium"
                      >
                        下一步：时间线与导出 →
                      </button>
                    )}
                  </div>
                )}
              </section>
            )}

            {/* PAGE 1: 首页总览（三个真实可点击导航入口 A / B / C） */}
            {page === "home" && (
              <div className="space-y-6">
                <section className="grid md:grid-cols-3 gap-3">
                  <button
                    type="button"
                    data-testid="home-entry-a-card"
                    onClick={() => {
                      setParentEpisodeId("");
                      navigate("/studio/create");
                    }}
                    className="text-left rounded-xl border border-teal-600/60 bg-slate-900 hover:bg-slate-800/90 hover:border-teal-400 transition-colors p-4 space-y-2 cursor-pointer"
                  >
                    <div className="text-xs font-mono text-teal-300">入口 A · Agent 主导拍片</div>
                    <h2 className="text-lg font-semibold text-white flex items-center justify-between">
                      <span>说个故事</span>
                      <span aria-hidden="true" className="text-teal-400">→</span>
                    </h2>
                    <p className="text-xs text-slate-400">进入新剧创作工作区，输入故事或对白，一页审定定妆照、建模比例、场景画风和角色声音后自动拍片。</p>
                  </button>
                  <button
                    type="button"
                    data-testid="home-media-only-card"
                    onClick={() => navigate("/studio/media")}
                    className="text-left rounded-xl border border-sky-600/60 bg-slate-900 hover:bg-slate-800/90 hover:border-sky-400 transition-colors p-4 space-y-2 cursor-pointer"
                  >
                    <div className="text-xs font-mono text-sky-300">入口 B · 7类统一素材中心</div>
                    <h2 className="text-lg font-semibold text-white">只找素材或下载 →</h2>
                    <p className="text-xs text-slate-400">按视频、图片、配乐、小说原文、电影原片、音效、人物定妆分治检索、预览、解析与直下，全程零新建项目。</p>
                  </button>
                  <button
                    type="button"
                    data-testid="home-entry-c-card"
                    onClick={() => {
                      const defParent = parentEpisodeId || history[0]?.episode_id || "";
                      if (defParent) {
                        setParentEpisodeId(defParent);
                        const p = history.find((x) => x.episode_id === defParent);
                        if (p) setSelectedSeriesId(p.series_id);
                        navigate(`/studio/sequel?parent=${encodeURIComponent(defParent)}`);
                      } else {
                        navigate("/studio/sequel");
                      }
                    }}
                    className="text-left rounded-xl border border-amber-600/60 bg-slate-900 hover:bg-slate-800/90 hover:border-amber-400 transition-colors p-4 space-y-2 cursor-pointer"
                  >
                    <div className="text-xs font-mono text-amber-300">入口 C · 系列连续剧</div>
                    <h2 className="text-lg font-semibold text-white flex items-center justify-between">
                      <span>续做上集</span>
                      <span aria-hidden="true" className="text-amber-400">→</span>
                    </h2>
                    <p className="text-xs text-slate-400">进入续集工作区，选择已有剧集作为上集，自动继承锁定角色与声线，仅换新场景与新冲突开拍下一集。</p>
                  </button>
                </section>

                {/* 首页快捷概览：模型永久路由 & 音频默认项 */}
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 text-xs flex flex-wrap items-center justify-between gap-3">
                  <div className="space-y-1">
                    <div className="font-semibold text-slate-200">
                      永久生产路由：Qwen 视觉理解 → DeepSeek 导演 (OpenCode) → 分镜 → 生成模型 → 独立质量审查 → 后期合成
                    </div>
                    <p className="text-slate-400">
                      默认关闭自动添加 BGM、怪声音效与方言配音（仅在用户主动启用时生效） · GPU 显存空闲自动卸载守护已接入
                    </p>
                  </div>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      onClick={() => navigate("/studio/create")}
                      className="px-3 py-1.5 rounded bg-teal-600 hover:bg-teal-500 text-white font-medium"
                    >
                      立即开始新集
                    </button>
                    <button
                      type="button"
                      onClick={() => navigate("/studio/sequel")}
                      className="px-3 py-1.5 rounded bg-amber-600/80 hover:bg-amber-500 text-white font-medium"
                    >
                      选择上集续拍
                    </button>
                  </div>
                </section>

                {/* 系列模板版本管理、对比与回滚（Section 04） */}
                {activeSeries && (
                  <section data-testid="series-template-manager" className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold">
                          系列模板治理：{activeSeries.title_zh} · 当前 v{activeSeries.version}
                        </h3>
                        <p className="text-slate-400">
                          版本历史：[{(activeSeries.available_versions || [1]).join(", ")}] · 历史剧集固定引用创建时的模板版本 ·
                          已记录偏好 {activeSeries.preferences?.length || 0} 条
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {activeSeries.version > 1 && (
                          <>
                            <button
                              type="button"
                              onClick={() =>
                                act(async () => {
                                  setSeriesDiff(
                                    await v16Req(`series/${activeSeries.series_id}/diff?v_from=1&v_to=${activeSeries.version}`),
                                  );
                                })
                              }
                              className="px-2.5 py-1 rounded bg-slate-800 border border-slate-700"
                            >
                              对比 v1 与 v{activeSeries.version}
                            </button>
                            <button
                              type="button"
                              onClick={() =>
                                act(async () => {
                                  await v16Req(`series/${activeSeries.series_id}/rollback`, { target_version: 1 });
                                  await refreshAll();
                                  setBanner(`已将系列 ${activeSeries.series_id} 回滚至 v1 内容（新版本号已递增，历史集不受影响）`);
                                })
                              }
                              className="px-2.5 py-1 rounded bg-amber-700 text-white"
                            >
                              回滚至 v1 配置
                            </button>
                          </>
                        )}
                        {activeSeries.preferences?.length > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              act(async () => {
                                await v16Req(`series/${activeSeries.series_id}/preferences?clear_all=true`, undefined, "DELETE");
                                await refreshAll();
                                setBanner("已清空系列采纳偏好记录");
                              })
                            }
                            className="px-2.5 py-1 rounded bg-rose-900/60 text-rose-200"
                          >
                            清除全部偏好
                          </button>
                        )}
                      </div>
                    </div>
                    {seriesDiff && (
                      <pre className="rounded bg-slate-950 p-2.5 text-[11px] overflow-x-auto text-sky-300">
                        {JSON.stringify(seriesDiff, null, 2)}
                      </pre>
                    )}
                  </section>
                )}
              </div>
            )}

            {/* PAGE 1A / 1C: 独立可路由、可刷新恢复的「入口 A 说个故事」与「入口 C 续做上集」工作区 */}
            {(page === "create" || page === "sequel") && (
              <div data-testid={page === "create" ? "entry-a-workspace" : "entry-c-workspace"} className="space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-lg font-semibold text-white">
                      {page === "create" ? "入口 A · 说个故事（全新单集 / 首集创作）" : "入口 C · 续做上集（自动继承锁定角色与声线）"}
                    </h2>
                    <p className="text-xs text-slate-400">
                      {page === "create"
                        ? "输入故事正文或关键对白，系统将按永久路由 Qwen 视觉 → DeepSeek 导演 生成提案并进入四卡审定。"
                        : "从下方历史剧集中选择要延续的上集，新集自动锁定同一系列与角色声线，仅替换场景与冲突。"}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => navigate("/studio")}
                    className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-xs"
                  >
                    ← 返回工作室首页
                  </button>
                </div>

                {page === "sequel" && (
                  <section data-testid="sequel-picker-panel" className="rounded-xl border border-amber-600/50 bg-slate-900 p-4 space-y-3 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="font-semibold text-amber-300">选择要续做的上集剧集（点击卡片立即继承角色与声线）：</span>
                      {parentEpisodeId && (
                        <span data-testid="selected-parent-badge" className="px-2 py-0.5 rounded bg-amber-500/20 border border-amber-500/40 text-amber-200 font-mono">
                          已锁定上集：{parentEpisodeId}
                        </span>
                      )}
                    </div>
                    {history.length === 0 ? (
                      <div className="rounded border border-slate-800 bg-slate-950 p-4 space-y-2">
                        <p className="text-slate-400">当前尚无已保存的历史剧集可供续拍。</p>
                        <button
                          type="button"
                          onClick={() => navigate("/studio/create")}
                          className="px-3 py-1.5 rounded bg-teal-600 hover:bg-teal-500 text-white"
                        >
                          先去「入口 A · 说个故事」创作首集 →
                        </button>
                      </div>
                    ) : (
                      <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-2.5">
                        {history.map((h) => {
                          const selected = parentEpisodeId === h.episode_id;
                          return (
                            <button
                              key={h.episode_id}
                              type="button"
                              data-testid={`sequel-card-${h.episode_id}`}
                              onClick={() => {
                                setParentEpisodeId(h.episode_id);
                                setSelectedSeriesId(h.series_id);
                                navigate(`/studio/sequel?parent=${encodeURIComponent(h.episode_id)}`);
                                setBanner(`已选定上集「${h.title}」(${h.episode_id})，已自动继承系列 ${h.series_id} 角色与声线`);
                              }}
                              className={`text-left p-3 rounded-lg border transition-colors ${
                                selected
                                  ? "border-amber-400 bg-amber-950/40 text-white"
                                  : "border-slate-800 bg-slate-950 hover:border-slate-600 text-slate-200"
                              }`}
                            >
                              <div className="font-medium truncate">{h.title}</div>
                              <div className="text-[11px] text-slate-400 mt-0.5">
                                {h.series_id} v{h.pinned_series_version} · 审定 {h.approved_cards} · {h.has_master_video ? "已成片" : "制作中"}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </section>
                )}

                {/* 创作表单（入口 A 与入口 C 复用同一验证逻辑与草稿持久状态） */}
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="text-base font-semibold">
                      {page === "sequel" && parentEpisodeId
                        ? `编写续集故事（继承自 ${parentEpisodeId}）`
                        : "编写本集故事与参数"}
                    </h3>
                    <span className="text-[11px] text-slate-400">草稿自动本地暂存，刷新不丢失 · 默认关闭自动 BGM / 怪声音效 / 方言</span>
                  </div>
                  <div className="grid md:grid-cols-3 gap-3 text-xs">
                    <label className="block">
                      选择系列模板
                      <select
                        aria-label="系列模板"
                        data-testid="series-select"
                        value={selectedSeriesId}
                        onChange={(e) => setSelectedSeriesId(e.target.value)}
                        className="mt-1 w-full rounded bg-slate-950 border border-slate-700 px-2.5 py-2"
                      >
                        {seriesList.map((s) => (
                          <option key={s.series_id} value={s.series_id}>
                            {s.title_zh} (v{s.version})
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="block">
                      本集场景（可按集切换，不固定单一公寓）
                      <select
                        aria-label="本集场景"
                        data-testid="scene-select"
                        value={sceneOverride}
                        onChange={(e) => setSceneOverride(e.target.value)}
                        className="mt-1 w-full rounded bg-slate-950 border border-slate-700 px-2.5 py-2"
                      >
                        <option value="">由剧本自动识别或沿用系列默认场景</option>
                        {Object.entries(activeSeries?.scene_presets || {}).map(([k, v]: any) => (
                          <option key={k} value={k}>
                            {v.label_zh || k}
                          </option>
                        ))}
                      </select>
                    </label>
                    <label className="block">
                      本集标题（可选）
                      <input
                        aria-label="本集标题"
                        data-testid="episode-title-input"
                        value={titleInput}
                        onChange={(e) => setTitleInput(e.target.value)}
                        placeholder="留空由导演根据冲突自动拟题"
                        className="mt-1 w-full rounded bg-slate-950 border border-slate-700 px-2.5 py-2"
                      />
                    </label>
                  </div>
                  <label className="block text-xs">
                    本集故事或对白（引号「」内台词将作为不可改原文硬约束保留）
                    <textarea
                      ref={storyTextareaRef}
                      aria-label="本集故事"
                      data-testid="story-textarea"
                      rows={5}
                      value={storyInput}
                      onChange={(e) => setStoryInput(e.target.value)}
                      placeholder="输入完整冲突故事，例如：深夜下着雨的便利店，虾仁攥着一张纸质取餐单冲到收银台…"
                      className="mt-1 w-full rounded bg-slate-950 border border-slate-700 p-3 text-sm"
                    />
                  </label>
                  <div className="flex flex-wrap gap-3 items-center">
                    <button
                      type="button"
                      data-testid="create-episode-btn"
                      disabled={busy || storyInput.trim().length < 8 || (page === "sequel" && history.length > 0 && !parentEpisodeId)}
                      onClick={() =>
                        act(async () => {
                          const d = await v16Req("episodes", {
                            series_id: selectedSeriesId,
                            story_text: storyInput.trim(),
                            title: titleInput.trim(),
                            scene_key: sceneOverride,
                            parent_episode_id: page === "sequel" ? parentEpisodeId : "",
                          });
                          setAgentProposal(d.agent_proposal);
                          navigate(`/studio/episodes/${d.episode.episode_id}/review`);
                        })
                      }
                      className="px-5 py-2.5 rounded-lg bg-teal-600 hover:bg-teal-500 text-sm font-semibold disabled:opacity-40"
                    >
                      生成 Agent 制作提案并进入四卡审定 →
                    </button>
                    <button
                      type="button"
                      onClick={() => navigate("/studio/media")}
                      className="px-3.5 py-2 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs"
                    >
                      从统一素材中心导入小说或参考素材
                    </button>
                  </div>
                </section>
              </div>
            )}

            {/* PAGE 2: 统一素材中心（7 大素材类型独立业务界面） */}
            {page === "media" && (
              <AssetCenterV161
                embeddedEpisodeId={episodeId}
                initialEntry={pathname.startsWith("/studio/references") ? "references" : undefined}
                onNavigate={navigate}
                onBoundAsset={() => refreshAll(episodeId)}
                onUseNovelForStory={(t, txt) => {
                  setTitleInput(t);
                  setStoryInput(txt.slice(0, 6000));
                  navigate("/studio/create");
                  setBanner(`已将小说「${t}」章节正文导入入口 A 故事创作区`);
                }}
              />
            )}

            {/* PAGE 3: 故事 / 角色与风格（四卡审定页 — Section 09） */}
            {page === "review" && ep && (
              <div className="space-y-4">
                {agentProposal && (
                  <section className="rounded-lg border border-teal-700/50 bg-teal-950/20 p-4 text-xs space-y-1.5">
                    <div className="font-semibold text-teal-300">Agent 目标复述与预算预览：</div>
                    <p>{agentProposal.goal_summary}</p>
                    <p className="text-amber-200">不可改原文台词：{agentProposal.immutable_verbatim_lines?.join(" / ")}</p>
                    <p className="text-slate-400">可发挥范围：{agentProposal.creative_latitude}</p>
                  </section>
                )}

                <section className="grid md:grid-cols-2 gap-4">
                  {Object.entries(ep.approvals || {}).map(([ckey, card]: any) => (
                    <article key={ckey} data-testid={`approval-card-${ckey}`} className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-2.5 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <h2 className="text-sm font-semibold text-white">{card.title_zh}</h2>
                        <span
                          className={`px-2 py-0.5 rounded font-mono text-[11px] ${
                            card.status === "approved"
                              ? "bg-emerald-500/20 text-emerald-300"
                              : card.status === "rejected"
                                ? "bg-rose-500/20 text-rose-300"
                                : card.status === "invalidated"
                                  ? "bg-amber-500/20 text-amber-300"
                                  : "bg-slate-800 text-slate-300"
                          }`}
                        >
                          {card.status} · v{card.asset_version}
                        </span>
                      </div>
                      <p className="text-slate-300">{card.summary_zh}</p>
                      {card.preview_urls?.length > 0 && (
                        <div className="flex gap-2 overflow-x-auto bg-slate-950 p-2 rounded">
                          {card.preview_urls.map((u: string) => (
                            <a key={u} href={u} target="_blank" rel="noreferrer">
                              <img src={u} alt={card.title_zh} className="h-40 object-contain rounded" />
                            </a>
                          ))}
                        </div>
                      )}
                      {ckey==="voice" && !card.audio_preview_url && <button type="button" disabled={busy||card.locked}
                        className="px-3 py-2 bg-teal-700 rounded"
                        onClick={()=>act(async()=>{
                          await v16Req(`episodes/${encodeURIComponent(ep.episode_id)}/cards/swap`, {
                            card_key:"voice",option_id:card.selected_option_id.split(",")[0],expected_version:ep.optimistic_version,
                          });
                          await refreshAll(ep.episode_id);
                        })}>重试生成试听</button>}
                      {card.audio_preview_url && (
                        <audio data-testid="card-voice-audio" controls src={card.audio_preview_url} className="w-full h-9" />
                      )}
                      <div className="flex flex-wrap gap-2 items-center pt-1">
                        <select
                          aria-label={`替换${ckey}`}
                          data-testid={`swap-${ckey}`}
                          disabled={busy || card.locked}
                          value=""
                          onChange={(e) => {
                            const val = e.target.value;
                            if (!val) return;
                            act(async () => {
                              await v16Req(`episodes/${encodeURIComponent(ep.episode_id)}/cards/swap`, {
                                card_key: ckey,
                                option_id: val,
                                expected_version: ep.optimistic_version,
                              });
                              await refreshAll(ep.episode_id);
                              setBanner(`已单独替换 ${card.title_zh}（仅该卡重新进入待确认，其余已确认卡不受影响）`);
                            });
                          }}
                          className="flex-1 rounded bg-slate-950 border border-slate-700 px-2 py-1.5"
                        >
                          <option value="">只换此项配置…</option>
                          {(card.options || []).map((o: any) => (
                            <option key={o.id} value={o.id}>
                              {o.label}
                            </option>
                          ))}
                        </select>
                        <button
                          type="button"
                          disabled={busy || !approver.trim() || !rejectReason.trim()}
                          onClick={() =>
                            act(async () => {
                              await v16Req(`episodes/${encodeURIComponent(ep.episode_id)}/approvals`, {
                                decisions: { [ckey]: { decision: "rejected", reason: rejectReason.trim() } },
                                approver_id: approver.trim(),
                                is_test_approval: isTestApproval,
                                expected_version: ep.optimistic_version,
                                auto_continue: false,
                              });
                              await refreshAll(ep.episode_id);
                              setBanner(`已拒绝 ${card.title_zh}：${rejectReason}`);
                            })
                          }
                          className="px-2.5 py-1.5 rounded bg-rose-800/80 hover:bg-rose-700 text-white disabled:opacity-40"
                        >
                          拒绝此卡
                        </button>
                      </div>

                      {/* 系列偏好三动作：本集采用 / 今后沿用 / 拒绝并说明原因 (Section 04) */}
                      <div className="flex flex-wrap gap-1.5 pt-1 border-t border-slate-800 text-[11px]">
                        {(
                          [
                            ["adopt_episode", "本集采用"],
                            ["adopt_series", "今后沿用(写入系列)"],
                            ["reject_with_reason", "拒绝并记录原因"],
                          ] as const
                        ).map(([pAct, pLabel]) => (
                          <button
                            key={pAct}
                            type="button"
                            onClick={() =>
                              act(async () => {
                                const tKind = ckey === "makeup" ? "costume" : ckey === "style" ? "scene" : "voice";
                                await v16Req(`series/${ep.series_id}/preferences`, {
                                  episode_id: ep.episode_id,
                                  action: pAct,
                                  target_kind: tKind,
                                  target_value: card.selected_option_id || ep.scene_key,
                                  reason: prefReason || rejectReason || "不符合本系列定位",
                                });
                                await refreshAll(ep.episode_id);
                                setBanner(`已执行系列偏好动作：${pLabel}`);
                              })
                            }
                            className="px-2 py-0.5 rounded bg-slate-800 hover:bg-slate-700 text-slate-300"
                          >
                            {pLabel}
                          </button>
                        ))}
                      </div>
                    </article>
                  ))}
                </section>

                {/* 审批提交栏 */}
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-3 text-xs">
                  <div className="flex flex-wrap gap-3 items-center">
                    <label>
                      确认人标识 *
                      <input
                        aria-label="确认人"
                        data-testid="approver-input"
                        value={approver}
                        onChange={(e) => setApprover(e.target.value)}
                        placeholder="输入您的名字或测试会话ID"
                        className="ml-1.5 rounded bg-slate-950 border border-slate-700 px-2.5 py-1.5"
                      />
                    </label>
                    <label className="inline-flex items-center gap-1.5">
                      <input
                        type="checkbox"
                        data-testid="test-approval-checkbox"
                        checked={isTestApproval}
                        onChange={(e) => setIsTestApproval(e.target.checked)}
                      />
                      标记为隔离测试批准（严禁冒充真实用户确认）
                    </label>
                    <label className="inline-flex items-center gap-1.5">
                      <input type="checkbox" checked={pilotOnly} onChange={(e) => setPilotOnly(e.target.checked)} />
                      先仅渲染首个可见对白镜头审口型
                    </label>
                    <label className="flex-1 min-w-[200px]">
                      拒绝/偏好说明
                      <input
                        aria-label="拒绝原因"
                        value={rejectReason}
                        onChange={(e) => {
                          setRejectReason(e.target.value);
                          setPrefReason(e.target.value);
                        }}
                        placeholder="拒绝某卡时必填原因"
                        className="ml-1.5 w-48 rounded bg-slate-950 border border-slate-700 px-2 py-1.5"
                      />
                    </label>
                  </div>
                  <div className="flex flex-wrap gap-3 items-center">
                    <button
                      type="button"
                      data-testid="approve-all-four-btn"
                      disabled={busy || !approver.trim()}
                      onClick={() =>
                        act(async () => {
                          const decisions = Object.fromEntries(
                            Object.keys(ep.approvals).map((k) => [k, { decision: "approved" }]),
                          );
                          const res = await v16Req(`episodes/${encodeURIComponent(ep.episode_id)}/approvals`, {
                            decisions,
                            approver_id: approver.trim(),
                            is_test_approval: isTestApproval,
                            expected_version: ep.optimistic_version,
                            auto_continue: true,
                            pilot_only: pilotOnly,
                          });
                          setEp(res.episode);
                          setBanner(
                            res.auto_job
                              ? `四卡已确认（v${res.episode.optimistic_version}），自动启动分镜与音画生产任务 ${res.auto_job.job_id}`
                              : "四卡已保存确认状态",
                          );
                        })
                      }
                      className="px-5 py-2.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-semibold disabled:opacity-40"
                    >
                      一次确认全部四项并自动继续生产 →
                    </button>
                    <span className="text-slate-400">批准仅针对当前资产哈希版本，生成的是草稿与成片，绝不自动公开发布。</span>
                  </div>
                </section>
              </div>
            )}

            {/* PAGE 4: 分镜 / 声音与口型（Sections 01 & 02） */}
            {page === "storyboard" && ep && (
              <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h2 className="text-base font-semibold">因果分镜、声韵母口形轨与单镜增量修订 ({ep.shots?.length || 0} 镜)</h2>
                  <div className="flex flex-wrap gap-2 text-xs">
                    {!ep.shots?.length && (
                      <button
                        type="button"
                        onClick={() => act(async () => { await v16Req(`episodes/${ep.episode_id}/storyboard`); setBanner("已提交导演分镜任务"); })}
                        className="px-3 py-1.5 rounded bg-teal-600 text-white"
                      >
                        生成因果分镜
                      </button>
                    )}
                    {ep.master_video_url && (
                      <button
                        type="button"
                        data-testid="run-lipsync-eval-btn"
                        onClick={() =>
                          act(async () => {
                            const j = await v16Req(`episodes/${ep.episode_id}/lipsync-eval`, {
                              label: `${ep.episode_id}_sync`,
                              calibrate_shift: true,
                            });
                            setBanner(`正在解码最终 MP4 执行独立嘴部 ROI 音画核验 (${j.job_id})…`);
                          })
                        }
                        className="px-3 py-1.5 rounded bg-sky-600 hover:bg-sky-500 text-white font-medium"
                      >
                        运行独立 MP4 音画同步核验 (含±6帧负例校准)
                      </button>
                    )}
                  </div>
                </div>

                {lipReport && (
                  <section data-testid="lipsync-eval-panel" className="rounded-xl border border-sky-700/60 bg-slate-900 p-4 space-y-3 text-xs">
                    <div className="flex flex-wrap justify-between gap-2">
                      <span className="font-semibold text-sky-300">
                        成片口型筛查 · 匹配事件: {lipReport.evaluable_event_count}/{lipReport.total_events_including_unevaluable} · 中位误差: {lipReport.median_abs_error_frames} 帧 ·
                        P95: {lipReport.p95_abs_error_frames} 帧 · 互相关滞后: {lipReport.cross_corr_best_lag_frames} 帧 ·
                        结论: {lipReport.passed ? "筛查达标，仍需逐句审片" : "未达标或证据不足"}
                      </span>
                    </div>
                    {lipReport.negative_shift_calibration && (
                      <p>移位校准：延后 6 帧实际测得 {lipReport.negative_shift_calibration.plus_6_frames_delay_250ms.measured_lag_frames} 帧；
                        提前 6 帧实际测得 {lipReport.negative_shift_calibration.minus_6_frames_advance_250ms.measured_lag_frames} 帧。
                        {lipReport.negative_shift_calibration.direction_and_magnitude_verified ? "方向和幅度已检出" : "方向或幅度未验证"}
                      </p>
                    )}
                    <img
                      src={`/api/v16/episodes/${ep.episode_id}/media/${lipReport.label}_mouth_waveform_sync.png`}
                      alt="嘴部与波形同步核验图"
                      className="w-full rounded border border-slate-800"
                    />
                  </section>
                )}

                {(!ep.shots || ep.shots.length === 0) ? (
                  <div className="rounded-xl border border-slate-800 bg-slate-900 p-8 text-center text-xs text-slate-400">
                    尚未生成分镜。请先在『3. 故事 / 角色与风格』确认四张卡片，确认后将自动生成分镜与口型轨。
                  </div>
                ) : (
                  <div className="space-y-3">
                    {ep.shots.map((sh: any) => {
                      const utt = (ep.clock?.utterances || []).find((u: any) => u.shot_id === sh.shot_id);
                      const editState = shotEdits[sh.shot_id] || {
                        dialogue: sh.dialogue,
                        speaker_id: sh.speaker_id,
                        prop_kind: sh.prop_states?.main_prop?.kind || "phone_payment",
                        balance_amount: sh.prop_states?.main_prop?.balance_amount || "",
                        bill_amount: sh.prop_states?.main_prop?.bill_amount || "",
                      };
                      return (
                        <article key={sh.shot_id} data-testid={`shot-card-${sh.shot_id}`} className="rounded-xl border border-slate-800 bg-slate-900 p-4 space-y-2.5 text-xs">
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <span className="font-semibold text-sm text-amber-300">
                              {sh.shot_id} · {sh.shot_type} · {sh.duration_s}s · 说话人: {sh.speaker_name || sh.speaker_id}
                            </span>
                            <span className="font-mono text-[11px] text-slate-400">轴线: {sh.axis_180}</span>
                          </div>

                          <div className="grid md:grid-cols-3 gap-2 bg-slate-950 p-2.5 rounded border border-slate-800 text-[11px]">
                            <div><b className="text-slate-400">上一动作：</b>{sh.prev_action}</div>
                            <div><b className="text-teal-300">观众此刻必看：</b>{sh.viewer_must_see_now}</div>
                            <div><b className="text-sky-300">下一镜新增信息：</b>{sh.next_new_info}</div>
                          </div>

                          {utt && (
                            <div className="rounded bg-slate-950/80 border border-slate-800 p-2.5 space-y-1.5">
                              <div className="flex flex-wrap justify-between text-[11px] text-emerald-300">
                                <span>
                                  干声对齐：{utt.alignment_method} (±{utt.alignment_precision_ms}ms) ·
                                  采样区间 [{utt.timeline_start_sample}..{utt.timeline_end_sample}] ·
                                  干声SHA: {String(utt.dry_wav_sha256).slice(0, 12)}
                                </span>
                              </div>
                              <div className="flex flex-wrap gap-1">
                                {(utt.visemes || []).slice(0, 18).map((vk: any, vi: number) => (
                                  <span key={vi} className="px-1.5 py-0.5 rounded bg-slate-800 font-mono text-[10px]">
                                    {vk.char}:{vk.viseme}(F{vk.start_frame})
                                  </span>
                                ))}
                              </div>
                            </div>
                          )}

                          {sh.trace?.review_url && (
                            <video controls src={sh.trace.review_url} className="max-h-64 rounded bg-black" />
                          )}

                          {/* 单镜对白 / 说话人 / 道具金额修改 + 500ms 停顿插入 */}
                          <div className="grid md:grid-cols-4 gap-2 pt-1">
                            <input
                              aria-label={`${sh.shot_id}台词`}
                              value={editState.dialogue}
                              onChange={(e) => setShotEdits({ ...shotEdits, [sh.shot_id]: { ...editState, dialogue: e.target.value } })}
                              placeholder="修改本镜台词（留空为无台词反应镜）"
                              className="md:col-span-2 rounded bg-slate-950 border border-slate-700 px-2.5 py-1.5"
                            />
                            <select
                              aria-label={`${sh.shot_id}说话人`}
                              value={editState.speaker_id}
                              onChange={(e) => setShotEdits({ ...shotEdits, [sh.shot_id]: { ...editState, speaker_id: e.target.value } })}
                              className="rounded bg-slate-950 border border-slate-700 px-2 py-1.5"
                            >
                              <option value="NONE">无说话人 (闭嘴反应)</option>
                              {(activeSeries?.characters || []).map((c: any) => (
                                <option key={c.character_id} value={c.character_id}>
                                  说话人：{c.name} ({c.character_id})
                                </option>
                              ))}
                            </select>
                            <div className="flex gap-1.5">
                              <button
                                type="button"
                                onClick={() =>
                                  act(async () => {
                                    await v16Req(`episodes/${ep.episode_id}/edit`, {
                                      shot_id: sh.shot_id,
                                      new_dialogue: editState.dialogue,
                                      new_speaker_id: editState.speaker_id,
                                      new_prop_states: {
                                        main_prop: {
                                          ...(sh.prop_states?.main_prop || {}),
                                          kind: editState.prop_kind,
                                          balance_amount: editState.balance_amount,
                                          bill_amount: editState.bill_amount,
                                        },
                                      },
                                      expected_version: ep.optimistic_version,
                                    });
                                    setBanner(`已提交 ${sh.shot_id} 增量重算（无关镜头自动复用缓存）`);
                                  })
                                }
                                className="flex-1 px-2.5 py-1.5 rounded bg-teal-600 hover:bg-teal-500 text-white font-medium"
                              >
                                增量重算本镜
                              </button>
                              {sh.dialogue && (
                                <button
                                  type="button"
                                  data-testid={`insert-500ms-${sh.shot_id}`}
                                  onClick={() =>
                                    act(async () => {
                                      await v16Req(`episodes/${ep.episode_id}/insert-pause`, {
                                        shot_id: sh.shot_id,
                                        after_char_index: Math.max(2, Math.floor(sh.dialogue.length / 2)),
                                        pause_ms: 500,
                                        expected_version: ep.optimistic_version,
                                      });
                                      setBanner(`已在 ${sh.shot_id} 句中插入 500ms 停顿并触发重算（停顿处闭嘴、后半句顺移）`);
                                    })
                                  }
                                  className="px-2 py-1.5 rounded bg-amber-600 hover:bg-amber-500 text-white"
                                >
                                  +500ms停顿
                                </button>
                              )}
                            </div>
                          </div>

                          <details className="text-[11px] text-slate-400">
                            <summary className="cursor-pointer">展开本镜道具参数与 7 级真实请求溯源 JSON</summary>
                            <div className="flex flex-wrap gap-2 my-2">
                              <select
                                value={editState.prop_kind}
                                onChange={(e) => setShotEdits({ ...shotEdits, [sh.shot_id]: { ...editState, prop_kind: e.target.value } })}
                                className="rounded bg-slate-950 border border-slate-700 px-2 py-1"
                              >
                                <option value="phone_payment">手机扫码余额界面</option>
                                <option value="paper_pickup_slip">纸质取餐单 (无手机)</option>
                              </select>
                              <input
                                placeholder="账单金额 (如 68.00)"
                                value={editState.bill_amount}
                                onChange={(e) => setShotEdits({ ...shotEdits, [sh.shot_id]: { ...editState, bill_amount: e.target.value } })}
                                className="rounded bg-slate-950 border border-slate-700 px-2 py-1 w-36"
                              />
                              <input
                                placeholder="可用余额 (如 87.60)"
                                value={editState.balance_amount}
                                onChange={(e) => setShotEdits({ ...shotEdits, [sh.shot_id]: { ...editState, balance_amount: e.target.value } })}
                                className="rounded bg-slate-950 border border-slate-700 px-2 py-1 w-36"
                              />
                            </div>
                            <pre className="max-h-48 overflow-auto rounded bg-slate-950 p-2 text-[10px]">
                              {JSON.stringify(sh.trace || {}, null, 2)}
                            </pre>
                          </details>
                        </article>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {/* PAGE 5: 时间线 / 导出与草稿 */}
            {page === "timeline" && ep && (
              <div className="space-y-4">
                <section className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-base font-semibold">成片预览、增量合成与下载 ({ep.title})</h2>
                    {ep.master_video_url && (
                      <a
                        data-testid="download-master-mp4"
                        download
                        href={`${ep.master_video_url}?download=1`}
                        className="px-4 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-xs font-semibold text-white"
                      >
                        下载 9:16 完整成片 MP4
                      </a>
                    )}
                  </div>

                  {ep.master_video_url ? (
                    <video
                      data-testid="episode-master-video"
                      controls
                      src={`${ep.master_video_url}?v=${ep.optimistic_version}`}
                      className="max-h-[520px] mx-auto rounded-lg border border-slate-800 bg-slate-950"
                    />
                  ) : (
                    <div className="rounded-xl border border-dashed border-slate-700 bg-slate-950/60 p-10 text-center space-y-3">
                      <p className="text-sm text-slate-300">当前剧集尚未完成总装导出</p>
                      <button
                        type="button"
                        disabled={busy || !ep.all_approved}
                        onClick={() =>
                          act(async () => {
                            await v16Req(`episodes/${ep.episode_id}/run`, {});
                            setBanner("已启动全图增量生成与总装导出…");
                          })
                        }
                        className="px-4 py-2 rounded bg-teal-600 text-xs font-medium disabled:opacity-40"
                      >
                        {ep.all_approved ? "立即合成并导出本集" : "请先回第 3 页完成四卡审定"}
                      </button>
                    </div>
                  )}

                  {/* 换字幕颜色仅重做合成（Section 06 增量重算验证入口） */}
                  <div className="flex flex-wrap items-center gap-3 pt-2 border-t border-slate-800 text-xs">
                    <label>
                      字幕主色调
                      <select
                        aria-label="字幕颜色"
                        data-testid="subtitle-color-select"
                        value={subtitleColor}
                        onChange={(e) => setSubtitleColor(e.target.value)}
                        className="ml-2 rounded bg-slate-950 border border-slate-700 px-2.5 py-1.5"
                      >
                        <option value="#FFE05C">经典黄金黄 (#FFE05C)</option>
                        <option value="#38BDF8">冰川青蓝 (#38BDF8)</option>
                        <option value="#4ADE80">荧光翠绿 (#4ADE80)</option>
                        <option value="#FFFFFF">纯净亮白 (#FFFFFF)</option>
                      </select>
                    </label>
                    <button
                      type="button"
                      data-testid="recolor-subtitle-btn"
                      disabled={busy || !ep.shots?.length}
                      onClick={() =>
                        act(async () => {
                          await v16Req(`episodes/${ep.episode_id}/edit`, {
                            shot_id: "",
                            new_subtitle_color: subtitleColor,
                            expected_version: ep.optimistic_version,
                          });
                          setBanner(`正在仅重做字幕合成节点 (${subtitleColor})，干声与镜头渲染 100% 命中缓存…`);
                        })
                      }
                      className="px-3 py-1.5 rounded bg-sky-700 hover:bg-sky-600 text-white"
                    >
                      仅更新字幕色并重做合成 (0 语音/镜头重算)
                    </button>
                  </div>

                  {incrementalProof && (
                    <pre data-testid="incremental-proof-box" className="rounded bg-slate-950 border border-emerald-800/50 p-3 text-[11px] text-emerald-300 overflow-x-auto">
                      {JSON.stringify(incrementalProof, null, 2)}
                    </pre>
                  )}
                </section>
              </div>
            )}

            {/* PAGE 6: 高级工作流 / 任务中心 & 本地补强开关（Sections 05, 06, 10） */}
            {page === "workflow" && (
              <div className="space-y-5">
                {ep && dagInfo && (
                  <section data-testid="dag-workflow-panel" className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-4 text-xs">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h2 className="text-base font-semibold">可运行有向节点图 (与 SQLite 任务队列实时双向同步)</h2>
                        <p className="text-slate-400">
                          最近运行：{dagInfo.latest_run?.run_id || "尚未运行"} · 状态：
                          <b className="ml-1 text-teal-300">{dagInfo.latest_run?.status || "idle"}</b> ·
                          累计缓存命中：{ep.telemetry?.cache_hits || 0} 节点
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => act(async () => { await v16Req(`episodes/${ep.episode_id}/run`, {}); setBanner("已启动全图增量执行"); })}
                          className="px-3 py-1.5 rounded bg-teal-600 text-white font-medium"
                        >
                          运行全图
                        </button>
                        {dagInfo.latest_run && ["running", "queued"].includes(dagInfo.latest_run.status) && (
                          <>
                            <button
                              type="button"
                              onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run.run_id}/pause`, {}); await refreshAll(ep.episode_id); })}
                              className="px-3 py-1.5 rounded bg-amber-600 text-white"
                            >
                              暂停于检查点
                            </button>
                            <button
                              type="button"
                              onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run.run_id}/cancel`, {}); await refreshAll(ep.episode_id); })}
                              className="px-3 py-1.5 rounded bg-rose-700 text-white"
                            >
                              取消运行
                            </button>
                          </>
                        )}
                        {dagInfo.latest_run && ["paused", "failed", "cancelled"].includes(dagInfo.latest_run.status) && (
                          <button
                            type="button"
                            data-testid="dag-resume-btn"
                            onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run.run_id}/resume`, {}); setBanner("已从断点检查点恢复运行（已完成节点自动跳过）"); })}
                            className="px-3 py-1.5 rounded bg-emerald-600 text-white font-medium"
                          >
                            从断点检查点恢复
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="grid md:grid-cols-2 gap-2.5">
                      {(dagInfo.nodes || []).map((n: any) => {
                        const st = dagInfo.latest_run?.node_states?.[n.node_id]?.status || "pending";
                        const sha = dagInfo.latest_run?.node_states?.[n.node_id]?.artifact_sha256 || "";
                        return (
                          <div key={n.node_id} data-testid={`dag-node-${n.node_id}`} className="rounded border border-slate-800 bg-slate-950 p-3 flex items-center justify-between gap-2">
                            <div className="min-w-0">
                              <div className="font-medium text-slate-100 truncate">{n.label_zh}</div>
                              <div className="font-mono text-[10px] text-slate-400 truncate">
                                ID: {n.node_id} · 依赖: [{(n.depends_on || []).join(", ") || "根"}]
                                {sha ? ` · SHA:${sha.slice(0, 8)}` : ""}
                              </div>
                            </div>
                            <div className="flex items-center gap-1.5 shrink-0">
                              <span
                                className={`px-2 py-0.5 rounded font-mono text-[10px] ${
                                  st === "cached"
                                    ? "bg-sky-500/20 text-sky-300"
                                    : st === "succeeded"
                                      ? "bg-emerald-500/20 text-emerald-300"
                                      : st === "failed"
                                        ? "bg-rose-500/20 text-rose-300"
                                        : "bg-slate-800 text-slate-400"
                                }`}
                              >
                                {st}
                              </span>
                              <button
                                type="button"
                                onClick={() =>
                                  act(async () => {
                                    await v16Req(`episodes/${ep.episode_id}/run`, { target_node_id: n.node_id });
                                    setBanner(`正在局部执行到目标节点 ${n.node_id}…`);
                                  })
                                }
                                className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[11px]"
                              >
                                执行到此
                              </button>
                            </div>
                          </div>
                        );
                      })}
                    </div>

                    {dagInfo.latest_run?.logs?.length > 0 && (
                      <details open className="rounded bg-slate-950 border border-slate-800 p-2.5">
                        <summary className="cursor-pointer font-medium text-slate-300">真实节点执行日志与成本台账（已自动脱敏）</summary>
                        <pre className="mt-2 max-h-48 overflow-auto text-[10px] font-mono text-slate-300">
                          {JSON.stringify({ telemetry: ep.telemetry, logs: dagInfo.latest_run.logs }, null, 2)}
                        </pre>
                      </details>
                    )}
                  </section>
                )}

                {/* Section 05 本地补强模型开关、健康检查、回退与卸载说明 */}
                <section data-testid="local-enhancers-panel" className="rounded-xl border border-slate-800 bg-slate-900 p-5 space-y-3 text-xs">
                  <h2 className="text-base font-semibold">本机补强模型矩阵（同机实测胜出项 · 支持开关、健康检查与自动回退）</h2>
                  <div className="grid md:grid-cols-2 gap-3">
                    {enhancers.map((en) => (
                      <div key={en.enhancer_id} className="rounded border border-slate-800 bg-slate-950 p-3 space-y-1.5">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-semibold text-slate-100">{en.label_zh}</span>
                          <label className="inline-flex items-center gap-1 cursor-pointer">
                            <input
                              type="checkbox"
                              checked={en.enabled}
                              onChange={(e) =>
                                act(async () => {
                                  await v16Req(`enhancers/${en.enhancer_id}`, { enabled: e.target.checked }, "PUT");
                                  await refreshAll(episodeId);
                                })
                              }
                            />
                            <span>{en.enabled ? "已启用" : "已回退"}</span>
                          </label>
                        </div>
                        <div className="text-[11px] text-slate-400">
                          模型：{en.model_id} · 许可：{en.license_spdx} · 范围：
                          <b className={en.publish_scope === "commercial_publishable" ? "text-emerald-300 ml-1" : "text-amber-300 ml-1"}>
                            {en.publish_scope === "commercial_publishable" ? "可商用发布" : "仅研究试听"}
                          </b>
                        </div>
                        <div className="font-mono text-[10px] text-sky-300">
                          运行状态：{en.effective_mode} · 卸载方式：{en.uninstall_hint}
                        </div>
                      </div>
                    ))}
                  </div>
                </section>
              </div>
            )}
          </div>
        </main>

        {/* 右侧按需展开详情栏（模型路由健康、GPU 空闲显存控制与剧集属性） */}
        {detailOpen && (
          <aside className="w-76 shrink-0 border-l border-slate-800 bg-slate-900 p-3 overflow-y-auto text-xs space-y-3">
            <div className="font-semibold text-slate-200">系统健康与 GPU 显存守护</div>
            {systemHealth ? (
              <div className="rounded bg-slate-950 border border-slate-800 p-2.5 space-y-1.5 text-[11px]">
                <div>Qwen 视觉：{systemHealth.services?.qwen_vision_relay?.health?.ok ? "在线" : "未就绪"}</div>
                <div>DeepSeek 导演：{systemHealth.services?.deepseek_director_gateway?.status}</div>
                <div>Tela 引擎：{systemHealth.services?.tela_video_engine?.health?.ok ? "在线" : "未就绪"}</div>
                <div>
                  GPU 显存：{systemHealth.gpu?.gpu?.vram_used_mib ?? "?"} / {systemHealth.gpu?.gpu?.vram_total_mib ?? "?"} MiB
                  （锁：{systemHealth.gpu?.gpu?.lock_held ? "占用中" : "空闲"}）
                </div>
                <button
                  type="button"
                  data-testid="manual-gpu-unload-btn"
                  onClick={() =>
                    act(async () => {
                      const r = await v16Req("gpu/unload", {});
                      const h = await v16Req("system/health").catch(() => null);
                      if (h) setSystemHealth(h);
                      setBanner(`GPU 显存释放完成：${r.vram_before_mib} -> ${r.vram_after_mib} MiB`);
                    })
                  }
                  className="w-full mt-1 px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-teal-300"
                >
                  手动释放空闲显存
                </button>
              </div>
            ) : (
              <p className="text-slate-400">正在读取本机服务状态…</p>
            )}
            <div className="font-semibold text-slate-200 pt-2 border-t border-slate-800">项目与资源实时统计</div>
            {ep ? (
              <pre className="rounded bg-slate-950 p-2 text-[10px] overflow-x-auto text-slate-300">
                {JSON.stringify(
                  {
                    episode_id: ep.episode_id,
                    version: ep.optimistic_version,
                    series: `${ep.series_id}@v${ep.pinned_series_version}`,
                    scene: ep.scene_key,
                    bound_assets: ep.bound_extracted_assets,
                    telemetry: ep.telemetry,
                  },
                  null,
                  2,
                )}
              </pre>
            ) : (
              <p className="text-slate-400">选择或新建一集后，此处展示资产绑定哈希、推理次数与缓存命中明细。</p>
            )}
          </aside>
        )}
      </div>
    </div>
  );
}

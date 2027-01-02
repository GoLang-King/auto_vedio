import { v16Req } from "../api/client";

type Run = {
  run_id: string; status: string;
  node_states?: Record<string, { status?: string; artifact_sha256?: string }>;
  logs?: Array<{ at?: string; node_id?: string; event?: string }>;
};
type Dag = {
  latest_run?: Run;
  nodes?: Array<{ node_id: string; label_zh: string; depends_on?: string[] }>;
};

export function EpisodeWorkflowPanel({ episodeId, cacheHits, dagInfo, busy, act, refresh, setBanner }: {
  episodeId: string; cacheHits: number; dagInfo: Dag; busy: boolean;
  act: (fn: () => Promise<void>) => Promise<unknown>;
  refresh: () => Promise<void>; setBanner: (message: string) => void;
}) {
  const running = ["running", "queued"].includes(dagInfo.latest_run?.status ?? "");
  return (
    <section data-testid="dag-workflow-panel" className="rounded-xl border border-studio-border bg-studio-panel p-5 space-y-4 text-xs">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-base font-semibold">可运行有向节点图 (与 SQLite 任务队列实时双向同步)</h2>
          <p className="text-studio-muted">
            最近运行：{dagInfo.latest_run?.run_id || "尚未运行"} · 状态：
            <b className="ml-1 text-teal-300">{dagInfo.latest_run?.status || "idle"}</b> ·
            累计缓存命中：{cacheHits || 0} 节点
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            disabled={busy || running}
            onClick={() => act(async () => { await v16Req(`episodes/${encodeURIComponent(episodeId)}/run`, {}); setBanner("已启动全图增量执行"); })}
            className="px-3 py-1.5 rounded bg-teal-600 text-white font-medium"
          >
            运行全图
          </button>
          {dagInfo.latest_run && ["running", "queued"].includes(dagInfo.latest_run.status) && (
            <>
              <button
                type="button"
                onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run?.run_id}/pause`, {}); await refresh(); })}
                className="px-3 py-1.5 rounded bg-amber-600 text-white"
              >
                暂停于检查点
              </button>
              <button
                type="button"
                onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run?.run_id}/cancel`, {}); await refresh(); })}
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
              onClick={() => act(async () => { await v16Req(`runs/${dagInfo.latest_run?.run_id}/resume`, {}); setBanner("已从断点检查点恢复运行（已完成节点自动跳过）"); })}
              className="px-3 py-1.5 rounded bg-emerald-600 text-white font-medium"
            >
              从断点检查点恢复
            </button>
          )}
        </div>
      </div>

      <div className="grid md:grid-cols-2 gap-2.5">
        {(dagInfo.nodes || []).map(n => {
          const st = dagInfo.latest_run?.node_states?.[n.node_id]?.status || "pending";
          const sha = dagInfo.latest_run?.node_states?.[n.node_id]?.artifact_sha256 || "";
          return (
            <div key={n.node_id} data-testid={`dag-node-${n.node_id}`} className="rounded border border-studio-border bg-studio-bg p-3 flex items-center justify-between gap-2">
              <div className="min-w-0">
                <div className="font-medium text-studio-text truncate">{n.label_zh}</div>
                <div className="font-mono text-[10px] text-studio-muted truncate">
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
                          : "bg-studio-elevated text-studio-muted"
                  }`}
                >
                  {st}
                </span>
                <button
                  type="button"
                  disabled={busy || running}
                  onClick={() =>
                    act(async () => {
                      await v16Req(`episodes/${encodeURIComponent(episodeId)}/run`, { target_node_id: n.node_id });
                      setBanner(`正在局部执行到目标节点 ${n.node_id}…`);
                    })
                  }
                  className="px-2 py-1 rounded bg-studio-elevated hover:bg-studio-hover text-[11px]"
                >
                  执行到此
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {Boolean(dagInfo.latest_run?.logs?.length) && (
        <details className="rounded bg-studio-panel border border-studio-border p-2.5">
          <summary className="cursor-pointer font-medium">节点执行记录（最近 30 条）</summary>
          <ul className="mt-2 max-h-48 overflow-auto text-xs">
            {dagInfo.latest_run?.logs?.slice(-30).map((entry, index) => (
              <li key={`${entry.at}-${entry.node_id}-${index}`} className="border-b border-studio-border p-1">
                {entry.node_id || "任务"} · {entry.event === "cache_hit" ? "命中缓存" : entry.event || "状态更新"}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}

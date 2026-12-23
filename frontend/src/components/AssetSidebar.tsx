import React, { useState } from "react";
import { AlertTriangle, FolderArchive, Image, Music, Search, Video } from "lucide-react";
import { api } from "../api/client";
import type { ResilienceSearchResult } from "../types/studio";

interface AssetSidebarProps {
  tasks: Array<Record<string, unknown>>;
  onSelectHistoryTask: (taskId: string) => void;
}

export const AssetSidebar: React.FC<AssetSidebarProps> = ({ tasks, onSelectHistoryTask }) => {
  const [kind, setKind] = useState<"image" | "video" | "music">("image");
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [result, setResult] = useState<ResilienceSearchResult | null>(null);
  const [err, setErr] = useState("");

  const handleSearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!query.trim()) return;
    setSearching(true);
    setErr("");
    try {
      const res = await api.resilienceSearch(kind, query.trim(), 6);
      setResult(res);
    } catch (ex) {
      setErr(ex instanceof Error ? ex.message : "检索失败");
    } finally {
      setSearching(false);
    }
  };

  return (
    <aside className="w-72 border-r border-studio-border bg-studio-panel flex flex-col shrink-0 overflow-hidden">
      <div className="p-3 border-b border-studio-border">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-studio-text uppercase tracking-wider">
            开放素材与配乐检索
          </span>
          <span className="text-[10px] font-mono text-studio-muted">多源容错</span>
        </div>

        <div className="grid grid-cols-3 gap-1 mb-2">
          {(
            [
              ["image", "图片", Image],
              ["video", "视频", Video],
              ["music", "配乐", Music],
            ] as const
          ).map(([k, label, Icon]) => (
            <button
              key={k}
              type="button"
              onClick={() => setKind(k)}
              className={`py-1 rounded text-[11px] flex items-center justify-center gap-1 border ${
                kind === k
                  ? "bg-studio-accent/20 border-studio-accent text-studio-text"
                  : "bg-studio-bg border-studio-border text-studio-muted hover:text-studio-text"
              }`}
            >
              <Icon className="w-3 h-3" />
              {label}
            </button>
          ))}
        </div>

        <form onSubmit={handleSearch} className="flex gap-1.5">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="检索开放素材/配乐..."
            className="flex-1 min-w-0 h-8 rounded bg-studio-bg border border-studio-border px-2 text-xs text-studio-text focus:outline-none focus:border-studio-accent"
          />
          <button
            type="submit"
            disabled={searching}
            className="h-8 px-2.5 rounded bg-studio-elevated hover:bg-studio-accent border border-studio-border text-xs text-studio-text flex items-center gap-1"
          >
            <Search className="w-3.5 h-3.5" />
          </button>
        </form>

        {err && <p className="mt-1.5 text-[11px] text-studio-danger">{err}</p>}
        {result && (
          <div className="mt-2 space-y-1.5">
            <div className="flex items-center justify-between text-[10px] font-mono text-studio-muted">
              <span>源: {result.provider_used || "无可用"}</span>
              <span>{result.cache_hit ? "缓存命中" : result.proxy_used || "direct"}</span>
            </div>
            {result.degraded && (
              <div className="p-1.5 rounded bg-studio-amber/10 border border-studio-amber/30 text-[10px] text-studio-amber flex items-start gap-1">
                <AlertTriangle className="w-3 h-3 shrink-0 mt-0.5" />
                <span>{result.degradation_reason}</span>
              </div>
            )}
            <div className="max-h-36 overflow-y-auto space-y-1">
              {result.items.map((item, idx) => (
                <div
                  key={`${item.url}-${idx}`}
                  className="p-1.5 rounded bg-studio-bg border border-studio-border text-[11px] truncate"
                  title={item.title}
                >
                  <div className="text-studio-text truncate">{item.title}</div>
                  <div className="text-[10px] text-studio-muted font-mono truncate">
                    {item.license || "Open"} · {item.provider}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      <div className="flex-1 overflow-y-auto p-3">
        <div className="flex items-center justify-between mb-2">
          <span className="text-xs font-semibold text-studio-text flex items-center gap-1.5">
            <FolderArchive className="w-3.5 h-3.5 text-studio-muted" />
            历史项目（重启安全保留）
          </span>
          <span className="text-[10px] font-mono text-studio-muted">{tasks.length}</span>
        </div>

        <div className="space-y-1.5">
          {tasks.length === 0 ? (
            <p className="text-xs text-studio-muted py-4 text-center">暂无历史任务</p>
          ) : (
            tasks.slice(0, 25).map((t, idx) => {
              const id = String(t.task_id || t.id || `item-${idx}`);
              const title = String(t.title || t.topic || id);
              const st = String(t.status || "saved");
              return (
                <button
                  key={id}
                  type="button"
                  onClick={() => onSelectHistoryTask(id)}
                  className="w-full text-left p-2 rounded bg-studio-bg hover:bg-studio-elevated border border-studio-border transition-colors"
                >
                  <div className="text-xs text-studio-text font-medium truncate">{title}</div>
                  <div className="flex items-center justify-between mt-0.5 text-[10px] font-mono text-studio-muted">
                    <span className="truncate max-w-[140px]">{id}</span>
                    <span className="text-studio-emerald">{st}</span>
                  </div>
                </button>
              );
            })
          )}
        </div>
      </div>
    </aside>
  );
};

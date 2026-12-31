import React from "react";
import {
  Clapperboard,
  Film,
  Layers,
  PanelLeft,
  PanelRight,
  RotateCcw,
  Scissors,
  Sparkles,
} from "lucide-react";
import type { QualityTier, WorkbenchId } from "../types/studio";
import { useWorkbenchStore } from "../store/useWorkbenchStore";

interface TopBarProps {
  onRestart: () => void;
  restarting: boolean;
  engineLabel: string;
  sseConnected: boolean;
}

const TABS: Array<{ id: WorkbenchId; label: string; icon: React.ReactNode }> = [
  { id: "novel", label: "小说生成视频", icon: <Film className="w-4 h-4" /> },
  { id: "materials", label: "AI 自动剪辑", icon: <Scissors className="w-4 h-4" /> },
  { id: "production", label: "素材生成视频", icon: <Layers className="w-4 h-4" /> },
];

const QUALITY_OPTIONS: Array<{ value: QualityTier; label: string }> = [
  { value: "preview", label: "快速预览档" },
  { value: "1080p", label: "1080p 高清生产档" },
  { value: "1440p", label: "1440p 超高清档" },
  { value: "2160p_enhanced", label: "2160p 4K 增强档" },
];

export const TopBar: React.FC<TopBarProps> = ({
  onRestart,
  restarting,
  engineLabel,
  sseConnected,
}) => {
  const {
    activeWorkbench,
    setActiveWorkbench,
    qualityTier,
    setQualityTier,
    toggleLeft,
    toggleRight,
    sessions,
  } = useWorkbenchStore();

  const currentSession = sessions[activeWorkbench];

  return (
    <header className="min-h-12 border-b border-studio-border bg-studio-panel px-2.5 py-1.5 flex items-center justify-between gap-2 shrink-0 overflow-x-auto">
      <div className="flex items-center gap-2 min-w-0 shrink-0">
        <div className="flex items-center gap-1.5 font-semibold tracking-tight text-sm text-studio-text shrink-0 whitespace-nowrap">
          <Clapperboard className="w-4 h-4 text-studio-accent shrink-0" />
          <span>StoryVision</span>
          <span className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-studio-elevated border border-studio-border text-studio-amber">
            V16.1
          </span>
          <button
            type="button"
            data-testid="switch-to-studio-btn"
            onClick={() => {
              window.history.pushState(null, "", "/studio");
              window.dispatchEvent(new Event("sv:navigate"));
            }}
            className="text-[11px] px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/40 text-emerald-300 hover:bg-emerald-500/25"
          >
            切换分页工作室
          </button>
        </div>

        <nav
          aria-label="一级创作工作台"
          className="flex items-center bg-studio-bg p-0.5 rounded-md border border-studio-border shrink-0"
        >
          {TABS.map((tab) => {
            const active = activeWorkbench === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                data-testid={`tab-${tab.id}`}
                onClick={() => {
                  setActiveWorkbench(tab.id);
                  const path =
                    tab.id === "novel"
                      ? "/novel"
                      : tab.id === "materials"
                        ? "/materials"
                        : "/production";
                  window.history.replaceState(null, "", path);
                }}
                className={`flex items-center gap-1 px-2.5 py-1 rounded text-xs font-medium whitespace-nowrap shrink-0 transition-colors ${
                  active
                    ? "bg-studio-accent text-white shadow-sm"
                    : "text-studio-muted hover:text-studio-text"
                }`}
              >
                {tab.icon}
                <span>{tab.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      <div className="flex items-center gap-1.5 shrink-0">
        <select
          aria-label="影视输出质量档位"
          data-testid="quality-tier-select"
          value={qualityTier}
          onChange={(e) => setQualityTier(e.target.value as QualityTier)}
          className="h-8 rounded bg-studio-bg border border-studio-border px-2 text-xs text-studio-text whitespace-nowrap shrink-0 focus:outline-none focus:border-studio-accent"
        >
          {QUALITY_OPTIONS.map((q) => (
            <option key={q.value} value={q.value}>
              {q.label}
            </option>
          ))}
        </select>

        <div
          className="hidden 2xl:flex items-center gap-2 px-2.5 h-8 rounded bg-studio-bg border border-studio-border text-[11px] font-mono text-studio-muted whitespace-nowrap shrink-0"
          title="实时视频引擎与会话状态"
        >
          <Sparkles className="w-3.5 h-3.5 text-studio-emerald shrink-0" />
          <span className="truncate max-w-[180px]">{engineLabel}</span>
          <span
            className={`inline-block w-2 h-2 rounded-full ${
              sseConnected ? "bg-studio-emerald" : "bg-studio-amber"
            }`}
            title={sseConnected ? "SSE 实时通道已连接" : "轮询兜底模式"}
          />
          {currentSession && (
            <span data-testid="session-id-badge" className="text-studio-text/80">
              {currentSession.session_id.slice(-8)} · E{currentSession.epoch}
            </span>
          )}
        </div>

        <button
          type="button"
          data-testid="restart-workbench-btn"
          onClick={onRestart}
          disabled={restarting}
          className="h-8 px-2.5 rounded bg-studio-danger/15 hover:bg-studio-danger/25 border border-studio-danger/40 text-studio-danger text-xs font-medium flex items-center gap-1 whitespace-nowrap shrink-0 transition-colors disabled:opacity-50"
          title="清空当前创作草稿、上下文、分镜与时间轴，创建全新 session_id，绝不删除历史项目"
        >
          <RotateCcw className={`w-3.5 h-3.5 ${restarting ? "animate-spin" : ""}`} />
          <span>重新开始</span>
        </button>

        <div className="flex items-center gap-1 border-l border-studio-border pl-2">
          <button
            type="button"
            onClick={toggleLeft}
            aria-label="折叠左侧资源栏"
            className="p-1.5 rounded hover:bg-studio-elevated text-studio-muted hover:text-studio-text"
            title="折叠/展开左侧资源栏 ([)"
          >
            <PanelLeft className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={toggleRight}
            aria-label="折叠右侧属性栏"
            className="p-1.5 rounded hover:bg-studio-elevated text-studio-muted hover:text-studio-text"
            title="折叠/展开右侧属性栏 (])"
          >
            <PanelRight className="w-4 h-4" />
          </button>
        </div>
      </div>
    </header>
  );
};

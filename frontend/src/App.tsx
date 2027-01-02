import React, { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api } from "./api/client";
import { AssetSidebar } from "./components/AssetSidebar";
import { PromptInspector } from "./components/PromptInspector";
import { TimelineDock } from "./components/TimelineDock";
import { TopBar } from "./components/TopBar";
import { Workbenches } from "./components/Workbenches";
import { useWorkbenchStore } from "./store/useWorkbenchStore";
import { useStudioLocation, workbenchAt, workbenchPath } from "./studioRoutes";

export const App: React.FC = () => {
  const {
    activeWorkbench,
    setActiveWorkbench,
    leftCollapsed,
    rightCollapsed,
    toggleLeft,
    toggleRight,
    sessions,
    setSession,
    resetLocalWorkspace,
    statusBanner,
    setField,
  } = useWorkbenchStore();

  const pathname = useStudioLocation().split("?")[0];
  const [restarting, setRestarting] = useState(false);
  const [resetGeneration, setResetGeneration] = useState(0);
  const routeWorkbench = workbenchAt(pathname);
  const [sseConnected, setSseConnected] = useState(false);

  useEffect(() => { setActiveWorkbench(routeWorkbench); }, [routeWorkbench, setActiveWorkbench]);

  useEffect(() => {
    const syncPanelsForViewport = () => {
      if (typeof window === "undefined") return;
      const st = useWorkbenchStore.getState();
      if (window.innerWidth < 1160 && !st.rightCollapsed) st.toggleRight();

    };
    syncPanelsForViewport();
    window.addEventListener("resize", syncPanelsForViewport);
    return () => window.removeEventListener("resize", syncPanelsForViewport);
  }, []);

  const { data: skillsData } = useQuery({
    queryKey: ["skills"],
    queryFn: api.listSkills,
    retry: 1,
  });

  const { data: engineData } = useQuery({
    queryKey: ["engine"],
    queryFn: api.getEngineStatus,
    retry: 1,
  });

  const { data: tasksData } = useQuery({
    queryKey: ["tasks"],
    queryFn: api.listTasks,
    retry: 1,
  });

  // 加载当前工作台活跃会话
  useEffect(() => {
    if (activeWorkbench !== routeWorkbench) return;
    let cancelled = false;
    api
      .getSession(activeWorkbench)
      .then((res) => {
        if (!cancelled) setSession(activeWorkbench, res.session);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [activeWorkbench, routeWorkbench, setSession]);

  // 绑定当前活跃 session_id 的 SSE 事件流，重新开始后自动断开旧流
  const activeSessionId = sessions[activeWorkbench]?.session_id;
  useEffect(() => {
    if (!activeSessionId || typeof EventSource === "undefined") {
      setSseConnected(false);
      return;
    }
    const es = new EventSource(`/api/sessions/${encodeURIComponent(activeSessionId)}/events`);
    es.addEventListener("connected", () => setSseConnected(true));
    es.onerror = () => setSseConnected(false);
    return () => {
      es.close();
      setSseConnected(false);
    };
  }, [activeSessionId]);

  // 键盘快捷键：[ 折叠左侧, ] 折叠右侧
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.target instanceof HTMLInputElement || e.target instanceof HTMLTextAreaElement) return;
      if (e.key === "[") toggleLeft();
      if (e.key === "]") toggleRight();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleLeft, toggleRight]);

  const handleRestart = async () => {
    setRestarting(true);
    try {
      const res = await api.resetSession(activeWorkbench);
      // 移除 URL 中旧项目查询参数
      window.history.replaceState(null, "", workbenchPath(activeWorkbench));
      resetLocalWorkspace(activeWorkbench, res.session);
      setResetGeneration(v => v + 1);
    } catch (ex) {
      setField("statusBanner", `重新开始失败: ${ex instanceof Error ? ex.message : "未知错误"}`);
    } finally {
      setRestarting(false);
    }
  };

  const engineLabel = String(engineData?.active_checkpoint || "Tela / Ref2VA");

  if (activeWorkbench !== routeWorkbench) return <main role="status">正在切换工作台…</main>;

  return (
    <div className="h-[100dvh] w-full flex flex-col bg-studio-bg text-studio-text overflow-hidden">
      <TopBar
        onRestart={handleRestart}
        restarting={restarting}
        engineLabel={engineLabel}
        sseConnected={sseConnected}
      />

      <div className="flex-1 min-h-0 flex overflow-hidden">
        <div data-testid="workbench-scroll-area" className="flex-1 min-h-0 min-w-0 overflow-y-auto">
          <button onClick={toggleLeft} aria-expanded={!leftCollapsed} className="text-left px-4 py-2 text-sm font-medium bg-studio-panel text-teal-300 hover:bg-studio-elevated">
            {leftCollapsed ? "展开素材中心" : "收起素材中心"} · 搜索视频 / 上传 / 提取人物镜头 / 历史
          </button>
          <div hidden={leftCollapsed} className="max-h-[36dvh] overflow-auto shrink-0 border-b border-studio-border">
            <AssetSidebar key={"assets-" + activeWorkbench + resetGeneration}
              tasks={Array.isArray(tasksData) ? tasksData : []}
              onSelectHistoryTask={(id) =>
                setField("statusBanner", `已定位历史项目 ${id}（只读保留，不覆盖当前新建草稿）`)
              }
            />
          </div>

          <Workbenches key={"workbench-" + activeWorkbench + resetGeneration} />
          <TimelineDock key={"timeline-" + activeWorkbench + resetGeneration} />
        </div>

        {!rightCollapsed && <PromptInspector key={"inspector-" + activeWorkbench + resetGeneration} skills={skillsData?.skills || []} />}
      </div>

      <footer className="h-6 px-3 border-t border-studio-border bg-studio-panel flex items-center justify-between text-[11px] font-mono text-studio-muted shrink-0">
        <span role="status" aria-live="polite" data-testid="status-banner" className="truncate">
          {statusBanner}
        </span>
        <span className="shrink-0">快捷键: [ 素材中心 · ] 右侧栏</span>
      </footer>
    </div>
  );
};

export default App;

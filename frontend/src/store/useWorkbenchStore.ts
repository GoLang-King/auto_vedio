import { create } from "zustand";
import { releaseLabel } from "../version";
import { createJSONStorage, persist } from "zustand/middleware";
import type {
  PromptTimelineData,
  QualityTier,
  SessionSnapshot,
  WorkbenchId,
} from "../types/studio";

type WorkspaceData = Pick<WorkbenchState, "projectTitle" | "novelText" | "directorBrief" | "styleRoute" | "materialTopic" | "productionIdea" | "activeProjectId" | "previewUrl" | "selectedFrame" | "selectedShotId" | "promptTimeline" | "qualityTier">;
const defaults = {projectTitle: "", novelText: "", directorBrief: "", styleRoute: "realistic_cinema", materialTopic: "", productionIdea: "", activeProjectId: "", previewUrl: "", selectedFrame: 0, selectedShotId: "S01", promptTimeline: null, qualityTier: "1080p" as QualityTier};
function snapshot(s: WorkbenchState): WorkspaceData { return Object.fromEntries(Object.keys(defaults).map(k => [k, s[k as keyof WorkspaceData]])) as WorkspaceData; }

interface WorkbenchState {
  workspaces: Partial<Record<WorkbenchId, WorkspaceData>>;
  activeWorkbench: WorkbenchId;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
  qualityTier: QualityTier;
  sessions: Partial<Record<WorkbenchId, SessionSnapshot>>;
  // Active form & timeline state (cleared atomically on Restart)
  projectTitle: string;
  novelText: string;
  directorBrief: string;
  styleRoute: string;
  materialTopic: string;
  productionIdea: string;
  activeProjectId: string;
  previewUrl: string;
  selectedFrame: number;
  selectedShotId: string;
  promptTimeline: PromptTimelineData | null;
  statusBanner: string;

  setActiveWorkbench: (wb: WorkbenchId) => void;
  toggleLeft: () => void;
  toggleRight: () => void;
  setQualityTier: (tier: QualityTier) => void;
  setSession: (wb: WorkbenchId, snap: SessionSnapshot) => void;
  setField: (
    key: "projectTitle" | "novelText" | "directorBrief" | "styleRoute" | "materialTopic" | "productionIdea" | "previewUrl" | "statusBanner",
    val: string,
  ) => void;
  setActiveProjectId: (id: string) => void;
  setSelectedFrame: (frame: number) => void;
  setSelectedShotId: (shotId: string) => void;
  setPromptTimeline: (tl: PromptTimelineData | null) => void;
  resetLocalWorkspace: (wb: WorkbenchId, freshSession: SessionSnapshot) => void;
}

export const useWorkbenchStore = create<WorkbenchState>()(persist((set) => ({
  activeWorkbench: "novel",
  workspaces: {},
  leftCollapsed: false,
  rightCollapsed: false,
  qualityTier: "1080p",
  sessions: {},
  projectTitle: "",
  novelText: "",
  directorBrief: "",
  styleRoute: "realistic_cinema",
  materialTopic: "",
  productionIdea: "",
  activeProjectId: "",
  previewUrl: "",
  selectedFrame: 0,
  selectedShotId: "S01",
  promptTimeline: null,
  statusBanner: `就绪 · StoryVision ${releaseLabel} AI 导演与分页面影视制作工作台`,

  setActiveWorkbench: (wb) => set(s => s.activeWorkbench === wb ? {} : ({workspaces: {...s.workspaces, [s.activeWorkbench]: snapshot(s)}, ...defaults, ...(s.workspaces[wb] || {}), activeWorkbench: wb})),
  toggleLeft: () => set((s) => ({ leftCollapsed: !s.leftCollapsed })),
  toggleRight: () => set((s) => ({ rightCollapsed: !s.rightCollapsed })),
  setQualityTier: (tier) => set({ qualityTier: tier }),
  setSession: (wb, snap) =>
    set((s) => ({ sessions: { ...s.sessions, [wb]: snap } })),
  setField: (key, val) => set({ [key]: val } as Partial<WorkbenchState>),
  setActiveProjectId: (id) => set({ activeProjectId: id }),
  setSelectedFrame: (frame) => set({ selectedFrame: Math.max(0, frame) }),
  setSelectedShotId: (shotId) => set({ selectedShotId: shotId }),
  setPromptTimeline: (tl) => set({ promptTimeline: tl }),
  resetLocalWorkspace: (wb, freshSession) =>
    set((s) => ({
      sessions: { ...s.sessions, [wb]: freshSession },
      workspaces: {...s.workspaces, [wb]: {...defaults}},
      ...defaults,
      projectTitle: "",
      novelText: "",
      directorBrief: "",
      materialTopic: "",
      productionIdea: "",
      activeProjectId: "",
      previewUrl: "",
      selectedFrame: 0,
      selectedShotId: "S01",
      promptTimeline: null,
      statusBanner: `已重新开始（新会话 ${freshSession.session_id} · Epoch ${freshSession.epoch}），历史项目安全保留`,
    })),
}), {
  name: "storyvision-workspaces-v114",
  storage: createJSONStorage(() => window.localStorage),
  partialize: (s) => ({...snapshot(s), activeWorkbench: s.activeWorkbench, workspaces: s.workspaces}),
}));

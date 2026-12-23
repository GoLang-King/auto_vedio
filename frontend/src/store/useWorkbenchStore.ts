import { create } from "zustand";
import type {
  PromptTimelineData,
  QualityTier,
  SessionSnapshot,
  WorkbenchId,
} from "../types/studio";

interface WorkbenchState {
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

export const useWorkbenchStore = create<WorkbenchState>((set) => ({
  activeWorkbench: "novel",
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
  statusBanner: "就绪 · StoryVision V11.4 专业影视工作站",

  setActiveWorkbench: (wb) => set({ activeWorkbench: wb }),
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
}));

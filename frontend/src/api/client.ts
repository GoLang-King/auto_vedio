import type {
  FilmSkill,
  FrameInspection,
  PromptTimelineData,
  ResilienceSearchResult,
  SessionSnapshot,
  WorkbenchId,
} from "../types/studio";

export class HttpError extends Error {
  constructor(public readonly status: number, message: string) {
    super(message);
  }
}

export async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    let friendly = text || `请求失败（HTTP ${res.status}）`;
    if (text.trim().startsWith("{")) {
      try {
        const parsed = JSON.parse(text) as Record<string, unknown>;
        const detail = parsed.detail ?? parsed.message ?? parsed.error;
        if (typeof detail === "string" && detail.trim()) {
          friendly = detail.trim();
        } else if (Array.isArray(detail) && detail.length > 0) {
          friendly = detail
            .map((item) =>
              typeof item === "object" && item && "msg" in item
                ? String((item as Record<string, unknown>).msg)
                : String(item),
            )
            .join("；");
        }
      } catch {
        // 保留原始文本
      }
    }
    throw new HttpError(res.status, friendly);
  }
  return (await res.json()) as T;
}

export const api = {
  getEngineStatus: () => req<Record<string, unknown>>("/api/v114/engine"),
  getArchitecture: () => req<Record<string, unknown>>("/api/v114/architecture"),

  // Sessions & Restart Isolation
  getSession: (wb: WorkbenchId) =>
    req<{ session: SessionSnapshot; events: Array<Record<string, unknown>> }>(`/api/sessions/${wb}`),
  resetSession: (wb: WorkbenchId) =>
    req<{
      workbench: WorkbenchId;
      session: SessionSnapshot;
      invalidated_session_ids: string[];
      preserved_projects: string[];
      history_deleted: boolean;
    }>(`/api/sessions/${wb}/reset`, { method: "POST" }),
  updateSession: (sessionId: string, body: Partial<SessionSnapshot>) =>
    req<{ session: SessionSnapshot }>(`/api/sessions/id/${sessionId}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  // Skills Registry
  listSkills: () =>
    req<{ count: number; skills: FilmSkill[]; recent_invocations: Array<Record<string, unknown>> }>(
      "/api/skills",
    ),
  invokeSkill: (skill_id: string, inputs: Record<string, unknown>, stage = "director", use_llm = false) =>
    req<{ invocation: Record<string, unknown> }>("/api/skills/invoke", {
      method: "POST",
      body: JSON.stringify({ skill_id, inputs, stage, use_llm }),
    }),

  // Prompt Engine & Timeline
  buildPromptTimeline: (body: {
    project_id: string;
    user_intent: string;
    style: string;
    shots?: Array<Record<string, unknown>>;
    reference_assets?: string[];
    engine?: string;
    fps?: number;
  }) =>
    req<PromptTimelineData>("/api/prompts/build", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  getPromptTimeline: (projectId: string) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}`),
  inspectFrame: (projectId: string, frameIndex: number) =>
    req<FrameInspection>(`/api/prompts/${encodeURIComponent(projectId)}/frame/${frameIndex}`),
  editFrame: (projectId: string, frame_index: number, description: string) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}/frame`, {
      method: "POST",
      body: JSON.stringify({ frame_index, description, is_keyframe: true }),
    }),
  editInterval: (projectId: string, shot_id: string, start_s: number, end_s: number, prompt: string) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}/interval`, {
      method: "POST",
      body: JSON.stringify({ shot_id, start_s, end_s, prompt }),
    }),
  editShot: (
    projectId: string,
    shot_id: string,
    payload: { shot_prompt?: string; negative_prompt?: string; model_params?: Record<string, unknown> },
  ) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}/shot`, {
      method: "POST",
      body: JSON.stringify({ shot_id, ...payload }),
    }),
  undoPrompt: (projectId: string) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}/undo`, { method: "POST" }),
  redoPrompt: (projectId: string) =>
    req<PromptTimelineData>(`/api/prompts/${encodeURIComponent(projectId)}/redo`, { method: "POST" }),
  diffPrompt: (projectId: string, vFrom: number, vTo: number) =>
    req<{
      project_id: string;
      v_from: number;
      v_to: number;
      changed_shots: number;
      diffs: Array<{ shot_id: string; before: string; after: string; unified_diff: string[] }>;
    }>(`/api/prompts/${encodeURIComponent(projectId)}/diff?v_from=${vFrom}&v_to=${vTo}`),
  regenerateShot: (projectId: string, shot_id: string, duration_s = 3.0) =>
    req<{
      ok: boolean;
      shot_id: string;
      prompt_version: number;
      compiled_prompt: string;
      video_url: string;
    }>(`/api/prompts/${encodeURIComponent(projectId)}/regenerate-shot`, {
      method: "POST",
      body: JSON.stringify({ shot_id, duration_s }),
    }),
  exportMaster: (projectId: string) =>
    req<{
      ok: boolean;
      project_id: string;
      file_size_bytes: number;
      preview_url: string;
      download_url: string;
    }>(`/api/prompts/${encodeURIComponent(projectId)}/export`, { method: "POST" }),

  // Resilience Search & Proxy Pool
  resilienceStatus: () => req<Record<string, unknown>>("/api/resilience/status"),
  resilienceSearch: (kind: "image" | "video" | "music", query: string, limit = 6) =>
    req<ResilienceSearchResult>("/api/resilience/search", {
      method: "POST",
      body: JSON.stringify({ kind, query, limit, use_cache: true }),
    }),

  // Existing Core Workbenches APIs
  listTasks: () => req<Array<Record<string, unknown>>>("/api/tasks"),
  createNovelTask: (body: Record<string, unknown>) =>
    req<{ task_id: string }>("/api/tasks", { method: "POST", body: JSON.stringify(body) }),
  createMaterialTask: (body: Record<string, unknown>) =>
    req<{ task_id: string }>("/api/materials", { method: "POST", body: JSON.stringify(body) }),
  listProductionProjects: () => req<Record<string, unknown>>("/api/production/projects"),
  createProductionProject: (body: Record<string, unknown>) =>
    req<Record<string, unknown>>("/api/production/projects", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

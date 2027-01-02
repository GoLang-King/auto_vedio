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

function friendlyDetail(data: unknown): string | undefined {
  if (!data || typeof data !== "object") return;
  const body = data as Record<string, unknown>;
  const detail = body.detail ?? body.message ?? body.error;
  function safeText(value: unknown): string | undefined {
    if (typeof value !== "string") return;
    const clean = value.trim();
    return clean && !clean.startsWith("<") ? clean.slice(0, 320) : undefined;
  }
  if (Array.isArray(detail)) {
    return detail.map(item => safeText(item?.msg)).filter(Boolean).slice(0, 4).join("；") || undefined;
  }
  if (detail && typeof detail === "object") {
    return safeText((detail as Record<string, unknown>).message);
  }
  return safeText(detail);
}

export async function req<T>(url: string, init?: RequestInit): Promise<T> {
  let res: Response;
  const headers = new Headers(init?.headers);
  if (typeof init?.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  try {
    res = await fetch(url, { ...init, headers });
  } catch (error) {
    if (init?.signal?.aborted || (error instanceof Error && error.name === "AbortError")) throw error;
    throw new HttpError(0, "无法连接 StoryVision 服务，请确认后端已启动后重试。");
  }
  let data: unknown;
  try {
    data = await res.json();
  } catch (error) {
    if (init?.signal?.aborted || (error instanceof Error && error.name === "AbortError")) throw error;
    if (res.ok) {
      throw new HttpError(res.status, "服务返回的格式不正确，请检查后端地址并重试。");
    }
    throw new HttpError(res.status, `请求未完成（HTTP ${res.status}），请重试。`);
  }
  if (!res.ok) throw new HttpError(res.status, friendlyDetail(data) || `请求未完成（HTTP ${res.status}），请重试。`);
  return data as T;
}

export function v16Req<T = any>(path: string, body?: unknown, method?: string): Promise<T> {
  return req<T>(`/api/v16/${path}`, {
    method: method ?? (body === undefined ? "GET" : "POST"),
    body: body === undefined ? undefined : JSON.stringify(body),
  });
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

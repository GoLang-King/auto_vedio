import { apiRequest, apiUploadBinary } from './http'

export type WorkbenchId = 'novel' | 'production' | 'materials'

export interface SessionSnapshot {
  session_id: string
  workbench: WorkbenchId
  epoch: number
  active_project_id?: string
  updated_at?: number
  [k: string]: unknown
}

export interface WorkbenchProjectSummary {
  project_id: string
  workbench: WorkbenchId
  title: string
  updated_at?: number
  master_url?: string
  v152_route?: string
  [k: string]: unknown
}

export interface AssetBinding {
  purpose: string
  target: string
}

export interface WorkbenchAsset {
  id: string
  name: string
  kind: 'video' | 'image' | 'music' | string
  file: string
  url: string
  license: string
  source: string
  duration: number
  bindings: AssetBinding[]
  [k: string]: unknown
}

export interface WorkbenchTake {
  take_id: string
  shot_id: string
  kind: 'keyframe' | 'video' | string
  url: string
  prompt_version?: number | null
  quality?: Record<string, unknown>
}

export interface WorkbenchJob {
  job_id: string
  project_id: string
  status: 'queued' | 'waiting_resources' | 'running' | 'completed' | 'failed' | 'cancelled' | string
  error?: string
  result?: Record<string, unknown>
}

export interface ReferenceEntry {
  id: string
  dimensions: string[]
  [k: string]: unknown
}

export interface EnvironmentSceneRecord {
  environment: { scene_type: string }
  continuity_anchor: string
  plate: { id: string }
  portraits: Record<string, { id: string }>
  props: Record<string, { id: string }>
}

export interface SourceSegment {
  id: string
  asset_id: string
  name: string
  start: number
  end: number
  preview_text?: string
  text?: string
  url?: string
  face_similarity?: number | null
  person_match?: boolean
}

export interface PromptShot {
  shot_id: string
  duration_s: number
  start_frame: number
  end_frame: number
  frame_count: number
  director_note?: string
  shot_prompt?: string
  image_prompt?: string
  intervals: Array<{ start_s: number; end_s: number; prompt: string }>
  model_params: Record<string, unknown>
}

export interface PromptTimelineData {
  project_id: string
  cursor_version: number
  fps: number
  state: {
    shots: PromptShot[]
    layers: Record<string, unknown>
  }
}

export interface EditClip {
  shot_id: string
  take_id: string
  in_s: number
  out_s?: number
}

export interface WorkbenchEditState {
  clips: EditClip[]
  profile?: string
  sound_mix_id?: string
  music_id?: string
  music_gain?: number
  original_gain?: number
  music_in_s?: number
  music_out_s?: number | null
  music_start_s?: number
  fade_in_s?: number
  fade_out_s?: number
  subtitles?: string
  aspect?: string
  enhancement?: string
  transition?: string
}

export interface MusicLibraryItem {
  music_id: string
  name: string
  artist?: string
  duration?: string | number
  [k: string]: unknown
}

export interface V12TemplateEntry {
  summary?: {
    label?: string
    shot_count?: number
    avg_shot_s?: number
  }
  [k: string]: unknown
}

export const wbBase = (pid: string) => `/api/workbench/${encodeURIComponent(pid)}`

export const workbenchApi = {
  // Sessions
  getSession: (wb: WorkbenchId, signal?: AbortSignal) =>
    apiRequest<{ session: SessionSnapshot; events: Array<Record<string, unknown>> }>(`/api/sessions/${wb}`, { signal }),

  resetSession: (wb: WorkbenchId) =>
    apiRequest<{
      workbench: WorkbenchId
      session: SessionSnapshot
      invalidated_session_ids: string[]
      preserved_projects: string[]
      history_deleted: boolean
    }>(`/api/sessions/${wb}/reset`, { method: 'POST' }),

  updateSession: (sessionId: string, body: Partial<SessionSnapshot>) =>
    apiRequest<{ session: SessionSnapshot }>(`/api/sessions/id/${encodeURIComponent(sessionId)}`, {
      method: 'PUT',
      body,
    }),

  // Projects
  listProjects: (wb?: WorkbenchId, signal?: AbortSignal) =>
    apiRequest<WorkbenchProjectSummary[]>(
      wb ? `/api/workbench/projects?workbench=${encodeURIComponent(wb)}` : '/api/workbench/projects',
      { signal },
    ),

  putProject: (pid: string, body: { workbench: WorkbenchId; title: string }) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/project`, { method: 'PUT', body }),

  // Assets & upload
  listAssets: (pid: string, signal?: AbortSignal) =>
    apiRequest<WorkbenchAsset[]>(`${wbBase(pid)}/assets`, { signal }),

  uploadAsset: (pid: string, file: File | Blob, name: string, kind: 'image' | 'video' | 'music', signal?: AbortSignal) =>
    apiUploadBinary<WorkbenchAsset>(
      `${wbBase(pid)}/upload?kind=${encodeURIComponent(kind)}&name=${encodeURIComponent(name)}`,
      file,
      { signal },
    ),

  adoptAsset: (pid: string, body: Record<string, unknown>) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/adopt`, { method: 'POST', body }),

  adoptMusic: (pid: string, body: { music_id: string; rights_confirmed: boolean }) =>
    apiRequest<WorkbenchAsset>(`${wbBase(pid)}/adopt-music`, { method: 'POST', body }),

  bindAsset: (pid: string, aid: string, purpose: string, target: string) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/assets/${encodeURIComponent(aid)}/bind`, {
      method: 'POST',
      body: { purpose, target },
    }),

  unbindAsset: (pid: string, aid: string) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/assets/${encodeURIComponent(aid)}/bind`, {
      method: 'DELETE',
    }),

  analyzeAsset: (pid: string, aid: string, vision = true) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/assets/${encodeURIComponent(aid)}/analyze`, {
      method: 'POST',
      body: { vision },
    }),

  // Visual References & Environment Scenes
  getReferences: (pid: string, signal?: AbortSignal) =>
    apiRequest<{ references: ReferenceEntry[] }>(`${wbBase(pid)}/references`, { signal }),

  putReferences: (pid: string, references: ReferenceEntry[]) =>
    apiRequest<{ references: ReferenceEntry[] }>(`${wbBase(pid)}/references`, {
      method: 'PUT',
      body: { references },
    }),

  putReferenceReport: (pid: string, rid: string, notes: string) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/reference-report/${encodeURIComponent(rid)}`, {
      method: 'PUT',
      body: { notes },
    }),

  createReferenceFromUrl: (body: {
    url: string
    source?: string
    title?: string
    stream_url?: string
    stream_urls?: string[]
    vision?: boolean
  }) => apiRequest<{ reference_id: string }>('/api/references/from-url', { method: 'POST', body }),

  getReferenceDetail: (refId: string, signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>(`/api/references/${encodeURIComponent(refId)}`, { signal }),

  getEnvironmentScenes: (pid: string, signal?: AbortSignal) =>
    apiRequest<Record<string, EnvironmentSceneRecord>>(`${wbBase(pid)}/environment-scenes`, { signal }),

  putEnvironmentScene: (
    pid: string,
    sceneId: string,
    body: {
      scene_type: string
      plate_id: string
      continuity_anchor: string
      portrait_ids: Record<string, string>
      prop_ids: Record<string, string>
    },
  ) =>
    apiRequest<Record<string, unknown>>(
      `${wbBase(pid)}/environment-scenes/${encodeURIComponent(sceneId)}`,
      { method: 'PUT', body },
    ),

  // Editing, Takes, Director, Jobs, Export
  sourceAnalysis: (pid: string, body: { asset_ids: string[]; topic: string; subtitle_text?: string; portrait?: string }) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/source-analysis`, { method: 'POST', body }),

  editSources: (
    pid: string,
    body: {
      topic: string
      asset_ids: string[]
      explicit_selection: boolean
      segments: Array<{ asset_id: string; start_s: number; end_s: number }>
    },
  ) => apiRequest<PromptTimelineData>(`${wbBase(pid)}/edit-sources`, { method: 'POST', body }),

  getEdit: (pid: string, signal?: AbortSignal) =>
    apiRequest<WorkbenchEditState>(`${wbBase(pid)}/edit`, { signal }),

  putEdit: (pid: string, body: WorkbenchEditState) =>
    apiRequest<WorkbenchEditState>(`${wbBase(pid)}/edit`, { method: 'PUT', body }),

  getTakes: (pid: string, signal?: AbortSignal) =>
    apiRequest<{
      takes: WorkbenchTake[]
      selection: Record<string, string>
      impacted: Record<string, unknown>
      latest_export?: { preview_url: string; download_url: string } | null
    }>(`${wbBase(pid)}/takes`, { signal }),

  putSelection: (pid: string, takeId: string) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/selection`, {
      method: 'PUT',
      body: { take_id: takeId },
    }),

  runDirector: (pid: string, body: Record<string, unknown>) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/director`, { method: 'POST', body }),

  exportProject: (pid: string, body: WorkbenchEditState) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/export`, { method: 'POST', body }),

  getJob: (pid: string, jid: string, signal?: AbortSignal) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/jobs/${encodeURIComponent(jid)}`, { signal }),

  cancelJob: (pid: string, jid: string) =>
    apiRequest<WorkbenchJob>(`${wbBase(pid)}/jobs/${encodeURIComponent(jid)}/cancel`, { method: 'POST' }),

  getSound: (pid: string, signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>(`${wbBase(pid)}/sound`, { signal }),

  // Prompts & Undo/Redo
  getPromptTimeline: (pid: string, signal?: AbortSignal) =>
    apiRequest<PromptTimelineData>(`/api/prompts/${encodeURIComponent(pid)}`, { signal }),

  editShotPrompt: (
    pid: string,
    body: { shot_id: string; shot_prompt?: string; negative_prompt?: string; model_params?: Record<string, unknown> },
  ) => apiRequest<PromptTimelineData>(`/api/prompts/${encodeURIComponent(pid)}/shot`, { method: 'POST', body }),

  undoPrompt: (pid: string) =>
    apiRequest<PromptTimelineData>(`/api/prompts/${encodeURIComponent(pid)}/undo`, { method: 'POST' }),

  redoPrompt: (pid: string) =>
    apiRequest<PromptTimelineData>(`/api/prompts/${encodeURIComponent(pid)}/redo`, { method: 'POST' }),

  // V12 / V15 (legacy Workbenches.tsx explicitly invokes these)
  getV12ReferenceTemplates: (signal?: AbortSignal) =>
    apiRequest<{ templates?: Record<string, V12TemplateEntry> }>('/api/v12/reference-templates', { signal }),

  runV12DirectorPlan: (body: {
    project_id: string
    title: string
    story_or_concept: string
    style: string
    target_duration_s: number
    reference_template_id?: string | null
    use_llm?: boolean
  }) =>
    apiRequest<{ director_plan: Record<string, unknown>; prompt_timeline: PromptTimelineData }>(
      '/api/v12/director/plan',
      { method: 'POST', body, timeoutMs: 90000 },
    ),

  getV15DirectorModel: (signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>('/api/v15/director/model', { signal }),

  getV15Series: (signal?: AbortSignal) =>
    apiRequest<{ series?: Record<string, unknown> }>('/api/v15/series', { signal }),

  getV15Drafts: (signal?: AbortSignal) =>
    apiRequest<{ aitoearn?: Record<string, unknown>; drafts?: Array<Record<string, unknown>> }>('/api/v15/drafts', { signal }),

  // Music library & resilience search
  listMusicLibrary: (signal?: AbortSignal) =>
    apiRequest<{ results?: MusicLibraryItem[] }>('/api/crawler/music/library', { signal }),

  searchMusic: (q: string, sources: string[], signal?: AbortSignal) => {
    const qs = new URLSearchParams({ q })
    for (const s of sources) qs.append('sources', s)
    return apiRequest<{ results?: Array<Record<string, unknown>>; warnings?: string[] }>(
      `/api/crawler/music/search?${qs.toString()}`,
      { signal },
    )
  },

  downloadMusic: (card: Record<string, unknown>) =>
    apiRequest<{ music_id: string; [k: string]: unknown }>('/api/crawler/music/download', {
      method: 'POST',
      body: card,
    }),

  resilienceSearch: (body: { kind: string; query: string; limit?: number; allowed_providers?: string[] }, signal?: AbortSignal) =>
    apiRequest<{ items?: Array<Record<string, unknown>>; warnings?: string[]; providers?: unknown[] }>(
      '/api/resilience/search',
      { method: 'POST', body, signal },
    ),
}

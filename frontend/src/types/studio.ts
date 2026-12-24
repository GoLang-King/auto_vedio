export type WorkbenchId = "novel" | "materials" | "production";

export type QualityTier = "preview" | "1080p" | "1440p" | "2160p_enhanced";

export interface SessionSnapshot {
  session_id: string;
  workbench: WorkbenchId;
  epoch: number;
  status: string;
  project_id: string;
  title: string;
  draft: Record<string, unknown>;
  llm_context: Array<Record<string, unknown>>;
  asset_refs: Array<Record<string, unknown>>;
  storyboard: Array<Record<string, unknown>>;
  prompt_state: Record<string, unknown>;
  timeline: Array<Record<string, unknown>>;
  preview_url: string;
  active_task_id: string;
  created_at: string;
  updated_at: string;
}

export interface PromptInterval {
  interval_id: string;
  start_s: number;
  end_s: number;
  prompt: string;
}

export interface FramePlan {
  frame_index: number;
  timecode: string;
  description: string;
  is_keyframe: boolean;
}

export interface CompiledRequest {
  shot_id: string;
  engine: string;
  control_mode: string;
  positive_prompt: string;
  negative_prompt: string;
  reference_assets: string[];
  time_intervals: PromptInterval[];
  keyframe_anchors: FramePlan[];
  model_params: Record<string, unknown>;
  compiled_at: string;
}

export interface PromptShot {
  shot_id: string;
  start_frame: number;
  end_frame: number;
  frame_count: number;
  duration_s: number;
  shot_size: string;
  camera: string;
  director_note: string;
  image_prompt?: string;
  shot_prompt: string;
  negative_prompt: string;
  reference_assets: string[];
  model_params: Record<string, unknown>;
  intervals: PromptInterval[];
  frame_plans: Record<string, FramePlan>;
  compiled_request: CompiledRequest;
}

export interface PromptTimelineData {
  project_id: string;
  fps: number;
  current_version: number;
  cursor_version: number;
  viewing_version: number;
  can_undo: boolean;
  can_redo: boolean;
  versions: Array<{ version: number; note: string; created_at: string }>;
  state: {
    project_id: string;
    fps: number;
    layers: Record<string, unknown>;
    shots: PromptShot[];
    skill_trace: Array<Record<string, unknown>>;
  };
}

export interface FrameInspection {
  project_id: string;
  frame_index: number;
  timecode: string;
  shot_id: string;
  shot_relative_s: number;
  expected_frame_description: string;
  has_explicit_frame_override: boolean;
  active_interval: PromptInterval | null;
  image_prompt?: string;
  shot_prompt: string;
  compiled_request: CompiledRequest;
  reference_assets: string[];
  model_params: Record<string, unknown>;
}

export interface FilmSkill {
  skill_id: string;
  title_zh: string;
  category: string;
  version: string;
  stages: string[];
  model_targets: string[];
  upstream_reference: string;
  security_reviewed: boolean;
}

export interface ResilienceSearchResult {
  ok: boolean;
  kind: string;
  query: string;
  items: Array<{
    title: string;
    url: string;
    thumbnail?: string;
    page_url?: string;
    license?: string;
    provider?: string;
  }>;
  provider_used: string | null;
  primary_provider?: string;
  proxy_used?: string;
  degraded: boolean;
  degradation_reason: string;
  cache_hit: boolean;
}

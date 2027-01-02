export interface EpisodeActor {
  id: string
  name: string
}

export interface EpisodeTelemetry {
  manual_clicks?: number
  tts_requests?: number
  align_requests?: number
  shot_render_requests?: number
  mix_requests?: number
  composite_requests?: number
  cache_hits?: number
  rework_count?: number
  elapsed_total_s?: number
}

export interface EpisodeSummary {
  episode_id: string
  series_id: string
  actors?: EpisodeActor[]
  pinned_series_version: number
  episode_number: number
  parent_episode_id: string
  optimistic_version: number
  title: string
  scene_key: string
  style_route: string
  shot_count: number
  approved_cards: string
  has_master_video: boolean
  master_video_url: string
  telemetry: EpisodeTelemetry
  updated_at: number
  in_trash: boolean
}

export interface CardOption {
  id: string
  label: string
}

export interface ApprovalCard {
  card_key: 'makeup' | 'modeling' | 'style' | 'voice' | string
  title_zh: string
  status: 'pending' | 'approved' | 'rejected' | string
  asset_version?: number
  asset_sha256?: string
  preview_urls?: string[]
  audio_preview_url?: string
  summary_zh?: string
  options?: CardOption[]
  selected_option_id?: string
  locked?: boolean
  approver_id?: string
  approved_at?: number | null
  rejection_reason?: string
  actual_engine?: string
  actual_license?: string
}

export interface ShotSpec {
  shot_id: string
  scene_key?: string
  speaker_id?: string
  dialogue: string
  visible_characters?: string[]
  viewer_must_see?: string
  prop_states?: Record<string, Record<string, unknown>>
  duration_s?: number
  start_s?: number
  end_s?: number
  preview_url?: string
  video_url?: string
}

export interface EpisodeDetail {
  episode_id: string
  series_id: string
  pinned_series_version: number
  episode_number: number
  parent_episode_id: string
  optimistic_version: number
  workbench?: string
  title: string
  story_text: string
  immutable_source_lines?: string[]
  creative_latitude_notes?: string
  scene_key: string
  style_route: string
  aspect: string
  target_duration_s: number
  character_costume_overrides?: Record<string, string>
  character_voice_overrides?: Record<string, string>
  subtitle_style_overrides?: Record<string, unknown>
  approvals: Record<string, ApprovalCard>
  shots: ShotSpec[]
  clock?: Record<string, unknown> | null
  bound_extracted_assets?: Record<string, string>
  master_video_path?: string
  master_video_sha256?: string
  master_video_url?: string
  all_approved: boolean
  telemetry: EpisodeTelemetry
  created_at?: number
  updated_at?: number
}

export interface SeriesItem {
  series_id: string
  version: number
  title_zh: string
  route_kind: string
  render_backend: string
  description_zh?: string
  characters?: Array<{ character_id: string; name_zh?: string; [k: string]: unknown }>
  preferences?: Array<Record<string, unknown>>
  scenes?: Record<string, unknown>
  [k: string]: unknown
}

export interface SeriesDiff {
  series_id?: string
  v_from?: number
  v_to?: number
  changed_fields?: Record<string, unknown>
  [k: string]: unknown
}

export interface DagNode {
  node_id: string
  node_type: string
  label_zh: string
  depends_on: string[]
  model_params?: Record<string, unknown>
  estimated_cost_s?: number
}

export interface DagRun {
  run_id: string
  episode_id: string
  status: string
  target_node_id?: string
  error_text?: string
  pause_requested?: number
  cancel_requested?: number
  node_states?: Record<string, unknown>
  created_at?: number
  updated_at?: number
  [k: string]: unknown
}

export interface EpisodeDagResponse {
  nodes: DagNode[]
  latest_run: DagRun | null
  runs: DagRun[]
}

export interface V16Job {
  job_id: string
  kind: string
  episode_id: string
  status: 'running' | 'succeeded' | 'failed' | string
  error: string
  result?: Record<string, unknown> | null
  created_at: number
  finished_at?: number
}

export interface EnhancerItem {
  enhancer_id: string
  category: string
  label_zh: string
  model_id?: string
  enabled: boolean
  binary_ready?: boolean
  effective_mode?: string
  license?: string
  note_zh?: string
  [k: string]: unknown
}

export interface EnhancersResponse {
  checked_at: number
  enhancers: EnhancerItem[]
}

export interface MediaSource {
  provider_id: string
  label_zh: string
  kinds: string[]
  supports_keyword_search: boolean
  supports_url_import: boolean
  supports_direct_download: boolean
  supports_asset_extraction: boolean
  license_note_zh?: string
}

export interface SearchHit {
  hit_id?: string
  provider: string
  title: string
  url: string
  author?: string
  duration_s?: number
  thumbnail_url?: string
  stream_url?: string
  stream_urls?: string[]
  kind?: string
  license_note?: string
  [k: string]: unknown
}

export interface SearchResponse {
  query?: string
  results?: SearchHit[]
  hits?: SearchHit[]
  errors?: Array<{ provider: string; error: string }> | Record<string, string>
  [k: string]: unknown
}

export interface DownloadJob {
  dl_id: string
  provider: string
  source_url: string
  title?: string
  status: 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | string
  progress?: number
  filename?: string
  file_path?: string
  error?: string
  quality?: string
  created_at?: number
  [k: string]: unknown
}

export interface VaultItem {
  vault_id: string
  title?: string
  role_tag?: string
  origin_platform?: string
  origin_url?: string
  license_scope?: string
  file_path?: string
  thumb_path?: string
  created_at?: number
  [k: string]: unknown
}

export interface StudioStats {
  v16_episodes: number
  legacy_workbench_projects: number
  inference_requests_total: number
  direct_download_jobs: number
  dag_runs: number
}

export interface ClassicTask {
  id?: string
  task_id?: string
  title?: string
  status?: string
  stage?: string
  error?: string
  created_at?: number
  [k: string]: unknown
}

export interface HealthResponse {
  ok: boolean
  config_path?: string
  tela?: Record<string, unknown>
  [k: string]: unknown
}

// Runtime lightweight guards to avoid silent crashes on missing backend fields
export function isEpisodeSummaryList(data: unknown): data is EpisodeSummary[] {
  return Array.isArray(data) && data.every((x) => x && typeof x === 'object' && typeof (x as Record<string, unknown>).episode_id === 'string')
}

export function isEpisodeDetail(data: unknown): data is EpisodeDetail {
  if (!data || typeof data !== 'object') return false
  const obj = data as Record<string, unknown>
  return typeof obj.episode_id === 'string' && typeof obj.title === 'string' && typeof obj.approvals === 'object' && obj.approvals !== null
}

export function extractSearchHits(data: SearchResponse): SearchHit[] {
  if (Array.isArray(data.hits)) return data.hits
  if (Array.isArray(data.results)) return data.results
  return []
}

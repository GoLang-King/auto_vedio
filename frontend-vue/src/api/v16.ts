import { apiRequest } from './http'
import type {
  ApprovalCard,
  DownloadJob,
  EnhancersResponse,
  EpisodeDagResponse,
  EpisodeDetail,
  EpisodeSummary,
  MediaSource,
  SearchResponse,
  SeriesDiff,
  SeriesItem,
  StudioStats,
  V16Job,
  VaultItem,
} from './schemas'
import { isEpisodeDetail, isEpisodeSummaryList } from './schemas'

export const v16Api = {
  version: (signal?: AbortSignal) =>
    apiRequest<{ version: string; version_display: string }>('/api/v16/version', { signal }),

  capabilities: (signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>('/api/v16/capabilities', { signal }),

  stats: (signal?: AbortSignal) =>
    apiRequest<StudioStats>('/api/v16/stats', { signal }),

  enhancers: (signal?: AbortSignal) =>
    apiRequest<EnhancersResponse>('/api/v16/enhancers', { signal }),

  toggleEnhancer: (enhancerId: string, enabled: boolean) =>
    apiRequest<Record<string, unknown>>(`/api/v16/enhancers/${encodeURIComponent(enhancerId)}`, {
      method: 'PUT',
      body: { enabled },
    }),

  // Series
  listSeries: (signal?: AbortSignal) =>
    apiRequest<SeriesItem[]>('/api/v16/series', { signal }),

  updateSeries: (seriesId: string, patch: Record<string, unknown>) =>
    apiRequest<SeriesItem>(`/api/v16/series/${encodeURIComponent(seriesId)}`, {
      method: 'POST',
      body: { patch },
    }),

  diffSeries: (seriesId: string, vFrom: number, vTo: number, signal?: AbortSignal) =>
    apiRequest<SeriesDiff>(
      `/api/v16/series/${encodeURIComponent(seriesId)}/diff?v_from=${vFrom}&v_to=${vTo}`,
      { signal },
    ),

  rollbackSeries: (seriesId: string, targetVersion: number) =>
    apiRequest<SeriesItem>(`/api/v16/series/${encodeURIComponent(seriesId)}/rollback`, {
      method: 'POST',
      body: { target_version: targetVersion },
    }),

  addPreference: (
    seriesId: string,
    payload: {
      episode_id: string
      action: 'adopt_episode' | 'adopt_series' | 'reject_with_reason'
      target_kind: string
      target_value: string
      reason?: string
    },
  ) =>
    apiRequest<Record<string, unknown>>(`/api/v16/series/${encodeURIComponent(seriesId)}/preferences`, {
      method: 'POST',
      body: payload,
    }),

  clearPreferences: (seriesId: string, opts: { feedbackId?: string; clearAll?: boolean }) => {
    const qs = new URLSearchParams()
    if (opts.feedbackId) qs.set('feedback_id', opts.feedbackId)
    if (opts.clearAll) qs.set('clear_all', 'true')
    return apiRequest<SeriesItem>(
      `/api/v16/series/${encodeURIComponent(seriesId)}/preferences?${qs.toString()}`,
      { method: 'DELETE' },
    )
  },

  // Episodes
  listEpisodes: async (signal?: AbortSignal): Promise<EpisodeSummary[]> => {
    const data = await apiRequest<unknown>('/api/v16/episodes', { signal })
    if (!isEpisodeSummaryList(data)) {
      throw new Error('剧集列表响应结构异常，请检查后端版本')
    }
    return data
  },

  getEpisode: async (episodeId: string, signal?: AbortSignal): Promise<EpisodeDetail> => {
    const data = await apiRequest<unknown>(`/api/v16/episodes/${encodeURIComponent(episodeId)}`, { signal })
    if (!isEpisodeDetail(data)) {
      throw new Error('剧集详情响应结构异常，请检查后端版本')
    }
    return data
  },

  proposeEpisode: (payload: {
    story_text: string
    series_id?: string
    title?: string
    scene_key?: string
    parent_episode_id?: string
    costume_overrides?: Record<string, string>
    voice_overrides?: Record<string, string>
    target_duration_s?: number
  }) =>
    apiRequest<{ episode?: EpisodeDetail; episode_id?: string; [k: string]: unknown }>('/api/v16/episodes', {
      method: 'POST',
      body: payload,
      timeoutMs: 90000,
    }),

  swapCard: (
    episodeId: string,
    payload: { card_key: string; option_id: string; expected_version?: number },
  ) =>
    apiRequest<ApprovalCard | EpisodeDetail>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/cards/swap`,
      { method: 'POST', body: payload },
    ),

  decideApprovals: (
    episodeId: string,
    payload: {
      decisions: Record<string, Record<string, unknown>>
      approver_id: string
      is_test_approval?: boolean
      expected_version?: number
      auto_continue?: boolean
      pilot_only?: boolean
    },
  ) =>
    apiRequest<{ all_approved: boolean; auto_job?: V16Job | null; [k: string]: unknown }>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/approvals`,
      { method: 'POST', body: payload, timeoutMs: 90000 },
    ),

  triggerStoryboard: (episodeId: string, force = false) =>
    apiRequest<V16Job>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/storyboard?force=${force ? 'true' : 'false'}`,
      { method: 'POST' },
    ),

  runPipeline: (
    episodeId: string,
    payload: { target_node_id?: string; idempotency_key?: string; existing_run_id?: string } = {},
  ) =>
    apiRequest<V16Job & { idempotent_reused?: boolean }>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/run`,
      { method: 'POST', body: payload },
    ),

  editEpisode: (
    episodeId: string,
    payload: {
      shot_id?: string
      new_dialogue?: string
      new_speaker_id?: string
      new_prop_states?: Record<string, Record<string, unknown>>
      new_viewer_must_see?: string
      new_subtitle_color?: string
      expected_version?: number
    },
  ) =>
    apiRequest<V16Job>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/edit`,
      { method: 'POST', body: payload },
    ),

  insertPause: (
    episodeId: string,
    payload: {
      shot_id: string
      after_char_index: number
      pause_ms: number
      target_node_id?: string
      expected_version?: number
    },
  ) =>
    apiRequest<V16Job>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/insert-pause`,
      { method: 'POST', body: payload },
    ),

  lipsyncEval: (episodeId: string, payload: { label?: string; calibrate_shift?: boolean } = {}) =>
    apiRequest<V16Job>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/lipsync-eval`,
      { method: 'POST', body: payload },
    ),

  getDag: (episodeId: string, signal?: AbortSignal) =>
    apiRequest<EpisodeDagResponse>(`/api/v16/episodes/${encodeURIComponent(episodeId)}/dag`, { signal }),

  getRun: (runId: string, signal?: AbortSignal) =>
    apiRequest<Record<string, unknown>>(`/api/v16/runs/${encodeURIComponent(runId)}`, { signal }),

  controlRun: (runId: string, action: 'pause' | 'cancel' | 'resume') =>
    apiRequest<Record<string, unknown>>(`/api/v16/runs/${encodeURIComponent(runId)}/${action}`, {
      method: 'POST',
    }),

  listJobs: (signal?: AbortSignal) =>
    apiRequest<V16Job[]>('/api/v16/jobs', { signal }),

  getJob: (jobId: string, signal?: AbortSignal) =>
    apiRequest<V16Job>(`/api/v16/jobs/${encodeURIComponent(jobId)}`, { signal }),

  bindAsset: (
    episodeId: string,
    payload: {
      character_id?: string
      role_tag: 'character_makeup' | 'environment_plate' | 'color_style_board'
      vault_id: string
      expected_version?: number
    },
  ) =>
    apiRequest<Record<string, unknown>>(
      `/api/v16/episodes/${encodeURIComponent(episodeId)}/bind-asset`,
      { method: 'POST', body: payload },
    ),

  // History bin
  getHistoryBin: (scope: 'episodes' | 'novel' | 'materials' | 'production', signal?: AbortSignal) =>
    apiRequest<{ ids: string[] }>(`/api/v16/history-bin/${scope}`, { signal }),

  changeHistoryBin: (
    scope: 'episodes' | 'novel' | 'materials' | 'production',
    ids: string[],
    restore = false,
  ) =>
    apiRequest<{ ids: string[] }>(`/api/v16/history-bin/${scope}`, {
      method: 'POST',
      body: { ids, restore },
    }),

  // Media sourcing / downloads / vault
  listSources: (kind = '', signal?: AbortSignal) =>
    apiRequest<MediaSource[]>(`/api/v16/sources${kind ? `?kind=${encodeURIComponent(kind)}` : ''}`, { signal }),

  searchMedia: (
    payload: { query: string; kind: 'image' | 'video' | 'reference'; selected_sources: string[]; limit_per_source?: number },
    signal?: AbortSignal,
  ) =>
    apiRequest<SearchResponse>('/api/v16/search', {
      method: 'POST',
      body: payload,
      signal,
      timeoutMs: 60000,
    }),

  startDownload: (payload: {
    url: string
    provider: string
    title?: string
    kind?: string
    quality?: '480p' | '720p' | '1080p' | 'original'
    stream_url?: string
    stream_urls?: string[]
  }) =>
    apiRequest<DownloadJob>('/api/v16/downloads', { method: 'POST', body: payload }),

  getDownload: (dlId: string, signal?: AbortSignal) =>
    apiRequest<DownloadJob>(`/api/v16/downloads/${encodeURIComponent(dlId)}`, { signal }),

  controlDownload: (dlId: string, action: 'cancel' | 'retry') =>
    apiRequest<DownloadJob>(`/api/v16/downloads/${encodeURIComponent(dlId)}/${action}`, {
      method: 'POST',
    }),

  extractAssets: (payload: {
    download_id?: string
    video_path?: string
    origin_platform: string
    origin_url?: string
    license_scope: string
    in_s?: number
    out_s?: number
    title_prefix?: string
  }) =>
    apiRequest<V16Job>('/api/v16/extract', { method: 'POST', body: payload }),

  listVault: (signal?: AbortSignal) =>
    apiRequest<VaultItem[]>('/api/v16/vault', { signal }),
}

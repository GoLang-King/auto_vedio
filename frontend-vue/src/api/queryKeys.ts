// Strictly scoped query keys so episode_id, project_id(pid), task_id, session_id, job_id, run_id, dl_id never collide
export const qk = {
  // V16 Studio
  episodes: () => ['v16', 'episodes'] as const,
  episode: (episodeId: string) => ['v16', 'episode', episodeId] as const,
  episodeDag: (episodeId: string) => ['v16', 'episode', episodeId, 'dag'] as const,
  series: () => ['v16', 'series'] as const,
  seriesDiff: (seriesId: string, vFrom: number, vTo: number) =>
    ['v16', 'series', seriesId, 'diff', vFrom, vTo] as const,
  historyBin: (scope: string) => ['v16', 'history-bin', scope] as const,
  sources: (kind = '') => ['v16', 'sources', kind] as const,
  vault: () => ['v16', 'vault'] as const,
  jobs: () => ['v16', 'jobs'] as const,
  job: (jobId: string) => ['v16', 'job', jobId] as const,
  run: (runId: string) => ['v16', 'run', runId] as const,
  download: (dlId: string) => ['v16', 'download', dlId] as const,
  stats: () => ['v16', 'stats'] as const,
  enhancers: () => ['v16', 'enhancers'] as const,
  capabilities: () => ['v16', 'capabilities'] as const,
  version: () => ['v16', 'version'] as const,

  // Workbench / Sessions
  wbProjects: (wb: string) => ['wb', 'projects', wb] as const,
  wbAssets: (pid: string) => ['wb', 'project', pid, 'assets'] as const,
  wbReferences: (pid: string) => ['wb', 'project', pid, 'references'] as const,
  wbEnvScenes: (pid: string) => ['wb', 'project', pid, 'env-scenes'] as const,
  wbTakes: (pid: string) => ['wb', 'project', pid, 'takes'] as const,
  wbEdit: (pid: string) => ['wb', 'project', pid, 'edit'] as const,
  wbSound: (pid: string) => ['wb', 'project', pid, 'sound'] as const,
  wbJob: (pid: string, jid: string) => ['wb', 'project', pid, 'job', jid] as const,
  wbPrompt: (pid: string) => ['wb', 'project', pid, 'prompt'] as const,
  wbFrame: (pid: string, frameIndex: number) => ['wb', 'project', pid, 'frame', frameIndex] as const,
  session: (wb: string) => ['session', wb] as const,

  // V12 / V15 / Music
  v12Templates: () => ['v12', 'reference-templates'] as const,
  v15Series: () => ['v15', 'series'] as const,
  v15DirectorModel: () => ['v15', 'director-model'] as const,
  v15Drafts: () => ['v15', 'drafts'] as const,
  musicLibrary: () => ['crawler', 'music-library'] as const,

  // System / Classic
  health: () => ['system', 'health'] as const,
  resources: () => ['system', 'resources'] as const,
  inferenceStatus: () => ['system', 'inference'] as const,
  classicTasks: () => ['legacy', 'tasks'] as const,
}

import { inject, type InjectionKey, type Ref } from 'vue'
import type { EpisodeDetail, EpisodeSummary } from '@/api/schemas'

export interface EpisodeContext {
  episodeId: Readonly<Ref<string>>
  episode: Readonly<Ref<EpisodeDetail | null>>
  loading: Readonly<Ref<boolean>>
  error: Readonly<Ref<string>>
  allEpisodes: Readonly<Ref<EpisodeSummary[]>>
  refreshEpisode: () => Promise<void>
  openMediaPicker: () => void
  rememberActiveJob: (jobId: string, label: string) => void
  activeJobId: Readonly<Ref<string>>
  activeJobLabel: Readonly<Ref<string>>
  lastShotId: Ref<string>
  lastPlaybackTime: Ref<number>
}

export const episodeContextKey: InjectionKey<EpisodeContext> = Symbol('episode-context')

export function useEpisodeContext(): EpisodeContext {
  const ctx = inject(episodeContextKey)
  if (!ctx) throw new Error('useEpisodeContext must be used inside EpisodeLayout')
  return ctx
}

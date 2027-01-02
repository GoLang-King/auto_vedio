import { defineStore } from 'pinia'
import { computed, reactive, ref, shallowRef } from 'vue'

export type ComposerMode = 'drama' | 'production' | 'materials'

export interface AttachedAsset {
  id: string
  name: string
  source: 'local' | 'vault' | 'download'
  vaultId?: string
  dlId?: string
  roleTag?: 'character_makeup' | 'environment_plate' | 'color_style_board'
  mime?: string
}

export interface TrackedDownload {
  dlId: string
  title: string
  provider: string
  url: string
  createdAt: number
}

const DL_KEY = 'sv_vue_tracked_downloads'

function loadTrackedDownloads(): TrackedDownload[] {
  if (typeof window === 'undefined') return []
  try {
    const raw = window.localStorage.getItem(DL_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed.slice(0, 50) : []
  } catch {
    return []
  }
}

export const useDraftsStore = defineStore('drafts', () => {
  const activeMode = shallowRef<ComposerMode>('drama')
  const texts = reactive<Record<ComposerMode, string>>({
    drama: '',
    production: '',
    materials: '',
  })
  const attachments = ref<AttachedAsset[]>([])
  const parentEpisodeId = shallowRef('')
  const parentEpisodeTitle = shallowRef('')
  const aspect = shallowRef<'9:16' | '16:9'>('9:16')
  const seriesId = shallowRef('xiaren_2d_series')
  const sceneKey = shallowRef('')
  const targetDurationS = shallowRef(26)
  const title = shallowRef('')
  const trackedDownloads = ref<TrackedDownload[]>(loadTrackedDownloads())

  const currentText = computed({
    get: () => texts[activeMode.value],
    set: (val: string) => {
      texts[activeMode.value] = val
    },
  })

  const hasUnsavedDramaDraft = computed(
    () => texts.drama.trim().length > 0 || Boolean(parentEpisodeId.value) || attachments.value.length > 0,
  )

  function setMode(next: ComposerMode) {
    activeMode.value = next
  }

  function setParentEpisode(episodeId: string, episodeTitle: string, nextSeriesId?: string) {
    parentEpisodeId.value = episodeId
    parentEpisodeTitle.value = episodeTitle
    if (nextSeriesId) seriesId.value = nextSeriesId
    activeMode.value = 'drama'
  }

  function clearParentEpisode() {
    parentEpisodeId.value = ''
    parentEpisodeTitle.value = ''
  }

  function addAttachment(asset: AttachedAsset) {
    if (attachments.value.some((a) => a.id === asset.id)) return
    attachments.value.push(asset)
  }

  function removeAttachment(id: string) {
    attachments.value = attachments.value.filter((a) => a.id !== id)
  }

  function clearAttachments() {
    attachments.value = []
  }

  function clearDramaAfterCreate() {
    texts.drama = ''
    title.value = ''
    clearParentEpisode()
  }

  function recordDownload(item: TrackedDownload) {
    trackedDownloads.value = [item, ...trackedDownloads.value.filter((x) => x.dlId !== item.dlId)].slice(0, 50)
    if (typeof window !== 'undefined') {
      try {
        window.localStorage.setItem(DL_KEY, JSON.stringify(trackedDownloads.value))
      } catch {
        // ignore quota errors
      }
    }
  }

  return {
    activeMode,
    texts,
    currentText,
    attachments,
    parentEpisodeId,
    parentEpisodeTitle,
    aspect,
    seriesId,
    sceneKey,
    targetDurationS,
    title,
    trackedDownloads,
    hasUnsavedDramaDraft,
    setMode,
    setParentEpisode,
    clearParentEpisode,
    addAttachment,
    removeAttachment,
    clearAttachments,
    clearDramaAfterCreate,
    recordDownload,
  }
})

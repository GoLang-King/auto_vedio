<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Download, ExternalLink, Play, Plus, RefreshCw, Search, XCircle } from 'lucide-vue-next'
import { computed, onUnmounted, ref, shallowRef, watch } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import { workbenchApi } from '@/api/workbench'
import { extractSearchHits, type DownloadJob, type SearchHit } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDialog from '@/components/ui/UiDialog.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { formatDuration } from '@/lib/utils'
import { useDraftsStore } from '@/stores/drafts'

const {
  kind = 'video',
  allowAdoptToProject = false,
  compact = false,
  adoptPurpose = 'source',
} = defineProps<{
  kind?: 'video' | 'reference'
  allowAdoptToProject?: boolean
  compact?: boolean
  adoptPurpose?: string
}>()

const emit = defineEmits<{
  completedDownload: [dl: DownloadJob]
  adopted: []
}>()

const queryClient = useQueryClient()
const drafts = useDraftsStore()
const session = useWorkbenchSession()

const queryText = shallowRef('')
const quality = shallowRef<'480p' | '720p' | '1080p' | 'original'>('720p')
const selectedSources = ref<string[]>([])
const initialized = shallowRef(false)
const searching = shallowRef(false)
const busy = shallowRef(false)
const rightsConfirmed = shallowRef(false)
const searchError = shallowRef('')
const opError = shallowRef('')
const opInfo = shallowRef('')
const hits = ref<SearchHit[]>([])
const downloads = ref<Record<string, DownloadJob>>({})

const previewOpen = shallowRef(false)
const previewTitle = shallowRef('')
const previewUrl = shallowRef('')

let searchCtrl: AbortController | null = null
let pollTimer: number | undefined

const sourcesQuery = useQuery({
  queryKey: qk.sources('video'),
  queryFn: ({ signal }) => v16Api.listSources('video', signal),
})

const sources = computed(() => sourcesQuery.data.value ?? [])
const downloadList = computed(() => Object.values(downloads.value))

watch(
  sources,
  (list) => {
    if (!initialized.value && list.length) {
      selectedSources.value = list.map((s) => s.provider_id)
      initialized.value = true
    }
  },
  { immediate: true },
)

function toggleSource(id: string) {
  selectedSources.value = selectedSources.value.includes(id)
    ? selectedSources.value.filter((x) => x !== id)
    : [...selectedSources.value, id]
}

async function doSearch() {
  searchError.value = ''
  opInfo.value = ''
  if (!selectedSources.value.length) {
    searchError.value = '请至少勾选一个平台后再检索（全不选不会发送任何搜索请求）。'
    return
  }
  const q = queryText.value.trim()
  if (!q) {
    searchError.value = '请输入关键词或视频直链。'
    return
  }
  if (searchCtrl) searchCtrl.abort()
  const ctrl = new AbortController()
  searchCtrl = ctrl
  searching.value = true
  try {
    const res = await v16Api.searchMedia(
      { query: q, kind, selected_sources: [...selectedSources.value], limit_per_source: 8 },
      ctrl.signal,
    )
    hits.value = extractSearchHits(res)
    if (!hits.value.length) {
      opInfo.value = '未找到匹配结果，请更换关键词或检查网络/登录状态。'
    }
  } catch (err) {
    if (err instanceof ApiError && err.code === 'aborted') return
    searchError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '检索失败'
  } finally {
    searching.value = false
  }
}

function openPreview(url: string, title: string) {
  previewTitle.value = title
  previewUrl.value = url
  previewOpen.value = true
}

function previewHit(hit: SearchHit) {
  const qs = new URLSearchParams({ url: hit.url, provider: hit.provider, stream_url: hit.stream_url || '' })
  openPreview(`/api/v16/preview-stream?${qs.toString()}`, hit.title || '在线预览')
}

async function startPureDownload(hit: SearchHit) {
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.startDownload({
      url: hit.url,
      provider: hit.provider,
      title: hit.title,
      kind,
      quality: quality.value,
      stream_url: hit.stream_url || '',
      stream_urls: hit.stream_urls || [],
    })
    downloads.value = { ...downloads.value, [job.dl_id]: job }
    drafts.recordDownload({ dlId: job.dl_id, title: hit.title || job.dl_id, provider: hit.provider, url: hit.url, createdAt: Date.now() })
    opInfo.value = `已开始仅下载「${hit.title || job.dl_id}」（零建项目、零推理）。`
    schedulePoll()
    await queryClient.invalidateQueries({ queryKey: qk.stats() })
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '启动下载失败'
  }
}

async function controlDl(dlId: string, action: 'cancel' | 'retry') {
  try {
    const next = await v16Api.controlDownload(dlId, action)
    downloads.value = { ...downloads.value, [dlId]: next }
    if (action === 'retry') schedulePoll()
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '下载操作失败'
  }
}

function schedulePoll() {
  if (pollTimer !== undefined) return
  const tick = async () => {
    pollTimer = undefined
    const pending = Object.values(downloads.value).filter((d) => d.status === 'queued' || d.status === 'running')
    for (const item of pending) {
      try {
        const j = await v16Api.getDownload(item.dl_id)
        downloads.value = { ...downloads.value, [item.dl_id]: j }
      } catch {
        // stop missing item
      }
    }
    if (Object.values(downloads.value).some((d) => d.status === 'queued' || d.status === 'running')) {
      pollTimer = window.setTimeout(() => void tick(), 1800)
    }
  }
  pollTimer = window.setTimeout(() => void tick(), 1200)
}

async function adoptHitToProject(hit: SearchHit, asReference = false) {
  opError.value = ''
  opInfo.value = ''
  if (!rightsConfirmed.value) {
    opError.value = '加入项目或设为视觉参考前，请先勾选使用权确认。'
    return
  }
  busy.value = true
  try {
    const pid = await session.ensureProject()
    if (asReference) {
      const created = await workbenchApi.createReferenceFromUrl({
        url: hit.url,
        source: hit.provider,
        title: hit.title,
        stream_url: hit.stream_url || '',
        stream_urls: hit.stream_urls || [],
        vision: true,
      })
      opInfo.value = `已提交参考视频分析（${created.reference_id}），完成后会在视觉参考面板显示。`
    } else {
      let dl = await v16Api.startDownload({
        url: hit.url,
        provider: hit.provider,
        title: hit.title,
        kind: 'video',
        quality: quality.value,
        stream_url: hit.stream_url || '',
        stream_urls: hit.stream_urls || [],
      })
      for (let i = 0; i < 60 && (dl.status === 'queued' || dl.status === 'running'); i++) {
        await new Promise((r) => window.setTimeout(r, 1200))
        dl = await v16Api.getDownload(dl.dl_id)
      }
      if (dl.status !== 'completed') throw new Error(dl.error || '下载未完成')
      const blob = await fetch(`/api/v16/downloads/${encodeURIComponent(dl.dl_id)}/file`).then((r) => r.blob())
      const asset = await workbenchApi.uploadAsset(pid, blob, dl.filename || 'clip.mp4', 'video')
      await workbenchApi.bindAsset(pid, asset.id, adoptPurpose, 'project')
      opInfo.value = `已将「${hit.title || asset.name}」加入当前项目并绑定为 ${adoptPurpose}。`
    }
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(pid) })
    emit('adopted')
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '采用失败'
  } finally {
    busy.value = false
  }
}

onUnmounted(() => {
  if (searchCtrl) searchCtrl.abort()
  if (pollTimer !== undefined) window.clearTimeout(pollTimer)
})
</script>

<template>
  <div class="space-y-4">
    <UiAlertBanner v-if="searchError" tone="danger" :message="searchError" />
    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

    <section class="sv-composer space-y-3 p-3.5">
      <div class="flex flex-wrap items-center gap-2">
        <div class="relative min-w-[160px] flex-1">
          <Search class="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-mut" />
          <input
            v-model="queryText"
            type="search"
            placeholder="关键词，或粘贴抖音/B站/YouTube链接"
            aria-label="素材检索关键词或直链"
            class="w-full rounded-control border border-line bg-bg py-2 pl-9 pr-3 text-sm text-ink outline-none placeholder:text-mut focus:border-acc"
            @keydown.enter.prevent="doSearch"
          />
        </div>
        <select v-model="quality" aria-label="下载清晰度" class="h-9 rounded-control border border-line bg-bg px-2.5 text-xs text-ink">
          <option value="480p">480p</option>
          <option value="720p">720p</option>
          <option value="1080p">1080p</option>
          <option value="original">原画</option>
        </select>
        <UiButton variant="go" size="sm" :disabled="searching" @click="doSearch">
          {{ searching ? '检索中…' : '检索' }}
        </UiButton>
      </div>

      <div class="flex flex-wrap items-center gap-2 text-xs">
        <span class="text-mut">平台：</span>
        <label
          v-for="src in sources"
          :key="src.provider_id"
          :class="[
            'inline-flex cursor-pointer items-center gap-1.5 rounded-control border px-2 py-1 transition-colors',
            selectedSources.includes(src.provider_id) ? 'border-acc bg-wash text-acc' : 'border-line bg-bg text-mut',
          ]"
        >
          <input type="checkbox" :checked="selectedSources.includes(src.provider_id)" class="accent-[var(--acc)]" @change="toggleSource(src.provider_id)" />
          <span>{{ src.label_zh }}</span>
        </label>
        <span v-if="!selectedSources.length" class="text-[var(--warn)]">未勾选平台，不发请求</span>
      </div>

      <label
        v-if="allowAdoptToProject"
        class="flex items-center gap-2 rounded-control border px-2.5 py-1.5 text-xs"
        :class="rightsConfirmed ? 'border-[var(--ok)]/40 bg-[var(--ok-wash)]' : 'border-[var(--warn)]/40 bg-[var(--warn-wash)]'"
      >
        <input v-model="rightsConfirmed" type="checkbox" class="accent-[var(--acc)]" />
        <span>我已核对来源授权（仅下载无需勾选）</span>
      </label>
    </section>

    <!-- Download Queue -->
    <section v-if="downloadList.length" class="space-y-2 rounded-card border border-line bg-panel p-3">
      <h3 class="text-xs font-semibold">下载队列 ({{ downloadList.length }})</h3>
      <div
        v-for="dl in downloadList"
        :key="dl.dl_id"
        class="flex flex-wrap items-center justify-between gap-2 rounded-control border border-line bg-bg px-2.5 py-2 text-xs"
      >
        <div class="min-w-0 flex-1">
          <div class="flex items-center gap-2">
            <span class="truncate font-medium">{{ dl.title || dl.dl_id }}</span>
            <UiBadge :tone="dl.status === 'completed' ? 'ok' : dl.status === 'failed' ? 'danger' : 'warn'">{{ dl.status }}</UiBadge>
          </div>
          <p v-if="dl.error" class="mt-0.5 text-[var(--danger)]">{{ dl.error }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-1">
          <UiButton v-if="dl.status === 'completed'" variant="outline" size="sm" @click="openPreview(`/api/v16/downloads/${encodeURIComponent(dl.dl_id)}/preview`, dl.title || dl.dl_id)">
            <Play class="h-3 w-3" />预览
          </UiButton>
          <a v-if="dl.status === 'completed'" :href="`/api/v16/downloads/${encodeURIComponent(dl.dl_id)}/file`" class="inline-flex h-8 items-center gap-1 rounded-control border border-line px-2 text-xs hover:bg-wash">
            <Download class="h-3 w-3" />保存
          </a>
          <UiButton v-if="dl.status === 'completed' && !allowAdoptToProject" variant="subtle" size="sm" @click="emit('completedDownload', dl)">
            提取资产
          </UiButton>
          <UiButton v-if="dl.status === 'running' || dl.status === 'queued'" variant="danger" size="sm" @click="controlDl(dl.dl_id, 'cancel')">
            <XCircle class="h-3 w-3" />取消
          </UiButton>
          <UiButton v-if="dl.status === 'failed' || dl.status === 'cancelled'" variant="outline" size="sm" @click="controlDl(dl.dl_id, 'retry')">
            <RefreshCw class="h-3 w-3" />重试
          </UiButton>
        </div>
      </div>
    </section>

    <UiEmptyState
      v-if="!hits.length && !searching"
      title="输入关键词或直链开始检索"
      description="勾选抖音 / B站 / YouTube 后可预览或仅下载到本地。"
      :icon="Search"
    />

    <div v-else :class="compact ? 'grid gap-3 grid-cols-1' : 'grid gap-4 min-[651px]:grid-cols-2 min-[901px]:grid-cols-3'">
      <article v-for="(hit, idx) in hits" :key="hit.hit_id || hit.url || String(idx)" class="flex flex-col justify-between rounded-[14px] border border-line bg-panel p-2.5">
        <div>
          <div class="relative aspect-[1.78] overflow-hidden rounded-lg bg-[#14131a]">
            <img v-if="hit.thumbnail_url" :src="`/api/media/proxy?url=${encodeURIComponent(hit.thumbnail_url)}`" :alt="hit.title" class="h-full w-full object-cover" loading="lazy" />
            <div v-else class="flex h-full items-center justify-center text-xs text-mut">无缩略图</div>
            <span class="absolute left-2 top-2 rounded bg-[#111c] px-1.5 py-0.5 text-[10px] text-white">{{ hit.provider }}</span>
            <span v-if="hit.duration_s" class="absolute bottom-2 right-2 rounded bg-[#111c] px-1.5 py-0.5 text-[10px] text-white">{{ formatDuration(hit.duration_s) }}</span>
          </div>
          <h3 class="mt-2 line-clamp-2 text-xs font-medium">{{ hit.title || hit.url }}</h3>
          <p class="mt-0.5 truncate text-[11px] text-mut">{{ hit.author || hit.license_note || '请核对来源授权' }}</p>
        </div>

        <div class="mt-2.5 flex flex-wrap items-center gap-1 border-t border-line pt-2">
          <UiButton variant="outline" size="sm" @click="previewHit(hit)"><Play class="h-3 w-3" />预览</UiButton>
          <UiButton variant="subtle" size="sm" @click="startPureDownload(hit)"><Download class="h-3 w-3" />仅下载</UiButton>
          <UiButton v-if="allowAdoptToProject" variant="outline" size="sm" :disabled="busy" @click="adoptHitToProject(hit, false)"><Plus class="h-3 w-3" />加入项目</UiButton>
          <UiButton v-if="allowAdoptToProject" variant="ghost" size="sm" :disabled="busy" @click="adoptHitToProject(hit, true)">设为参考</UiButton>
          <a :href="hit.url" target="_blank" rel="noopener noreferrer" class="ml-auto inline-flex h-7 w-7 items-center justify-center rounded text-mut hover:bg-wash hover:text-acc" aria-label="来源页">
            <ExternalLink class="h-3 w-3" />
          </a>
        </div>
      </article>
    </div>

    <UiDialog v-model:open="previewOpen" :title="previewTitle" class="w-[min(92vw,840px)]">
      <div class="rounded-card bg-[#0d0c12] p-2">
        <video :src="previewUrl" controls autoplay class="max-h-[65vh] w-full" />
      </div>
    </UiDialog>
  </div>
</template>

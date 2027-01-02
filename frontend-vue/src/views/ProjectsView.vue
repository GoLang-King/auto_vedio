<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArchiveRestore,
  ExternalLink,
  FolderOpen,
  GitCompare,
  Pencil,
  Plus,
  RotateCcw,
  Search,
  Trash2,
} from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { EpisodeSummary, SeriesDiff, SeriesItem } from '@/api/schemas'
import EpisodeCover from '@/components/EpisodeCover.vue'
import SeriesEditDialog from '@/features/projects/SeriesEditDialog.vue'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDialog from '@/components/ui/UiDialog.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { legacyPageUrl } from '@/config/env'
import { countApproved, formatTime } from '@/lib/utils'
import { useDraftsStore } from '@/stores/drafts'

const router = useRouter()
const queryClient = useQueryClient()
const drafts = useDraftsStore()

const activeTab = shallowRef<'episodes' | 'series' | 'trash' | 'legacy'>('episodes')
const keyword = shallowRef('')
const opError = shallowRef('')
const opInfo = shallowRef('')

const diffDialogOpen = shallowRef(false)
const diffLoading = shallowRef(false)
const diffTarget = shallowRef<SeriesItem | null>(null)
const diffResult = shallowRef<SeriesDiff | null>(null)
const diffFrom = shallowRef(1)
const diffTo = shallowRef(1)
const editDialogOpen = shallowRef(false)
const editTarget = shallowRef<SeriesItem | null>(null)

function openEdit(s: SeriesItem) {
  editTarget.value = s
  editDialogOpen.value = true
}

function onSeriesSaved(updated: SeriesItem) {
  opInfo.value = `系列「${updated.title_zh || updated.series_id}」已保存为 v${updated.version}。`
}

const episodesQuery = useQuery({
  queryKey: qk.episodes(),
  queryFn: ({ signal }) => v16Api.listEpisodes(signal),
})

const seriesQuery = useQuery({
  queryKey: qk.series(),
  queryFn: ({ signal }) => v16Api.listSeries(signal),
})

const statsQuery = useQuery({
  queryKey: qk.stats(),
  queryFn: ({ signal }) => v16Api.stats(signal),
})

const filteredActive = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return (episodesQuery.data.value ?? [])
    .filter((e) => !e.in_trash)
    .filter((e) => !q || e.title.toLowerCase().includes(q) || e.episode_id.toLowerCase().includes(q))
})

const trashedEpisodes = computed(() => {
  const q = keyword.value.trim().toLowerCase()
  return (episodesQuery.data.value ?? [])
    .filter((e) => e.in_trash)
    .filter((e) => !q || e.title.toLowerCase().includes(q) || e.episode_id.toLowerCase().includes(q))
})

const seriesList = computed(() => seriesQuery.data.value ?? [])

function openEpisode(ep: EpisodeSummary) {
  const targetStage = ep.has_master_video ? 'timeline' : ep.shot_count > 0 ? 'storyboard' : 'review'
  void router.push(`/studio/episodes/${ep.episode_id}/${targetStage}`)
}

function continueEpisode(ep: EpisodeSummary) {
  drafts.setParentEpisode(ep.episode_id, ep.title, ep.series_id)
  void router.push('/')
}

async function moveToTrash(ep: EpisodeSummary) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.changeHistoryBin('episodes', [ep.episode_id], false)
    opInfo.value = `已将「${ep.title}」移入回收站（可随时恢复）。`
    await queryClient.invalidateQueries({ queryKey: qk.episodes() })
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '操作失败'
  }
}

async function restoreEpisode(ep: EpisodeSummary) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.changeHistoryBin('episodes', [ep.episode_id], true)
    opInfo.value = `已恢复「${ep.title}」。`
    await queryClient.invalidateQueries({ queryKey: qk.episodes() })
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '恢复失败'
  }
}

function openDiff(s: SeriesItem) {
  diffTarget.value = s
  diffTo.value = s.version
  diffFrom.value = Math.max(1, s.version - 1)
  diffResult.value = null
  diffDialogOpen.value = true
  if (s.version > 1) {
    void loadDiff()
  }
}

async function loadDiff() {
  if (!diffTarget.value) return
  diffLoading.value = true
  opError.value = ''
  try {
    diffResult.value = await v16Api.diffSeries(diffTarget.value.series_id, diffFrom.value, diffTo.value)
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '对比版本失败'
  } finally {
    diffLoading.value = false
  }
}

async function rollback(s: SeriesItem, targetVersion: number) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.rollbackSeries(s.series_id, targetVersion)
    opInfo.value = `系列 ${s.title_zh} 已回滚至 v${targetVersion}。`
    diffDialogOpen.value = false
    await queryClient.invalidateQueries({ queryKey: qk.series() })
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '回滚失败'
  }
}

async function clearSeriesPreferences(s: SeriesItem) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.clearPreferences(s.series_id, { clearAll: true })
    opInfo.value = `已清空系列「${s.title_zh}」的全部偏好记录。`
    await queryClient.invalidateQueries({ queryKey: qk.series() })
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '清空偏好失败'
  }
}

function openLegacy(path: string) {
  window.open(legacyPageUrl(path), '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="space-y-6 pb-8">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h1 class="text-2xl font-bold">项目</h1>
      <UiButton variant="go" @click="router.push('/')">
        <Plus class="h-4 w-4" />
        新建创作
      </UiButton>
    </div>

    <!-- Tabs -->
    <div class="flex flex-wrap items-center gap-2 border-b border-line pb-3">
      <UiButton :variant="activeTab === 'episodes' ? 'subtle' : 'ghost'" size="sm" @click="activeTab = 'episodes'">
        剧集 ({{ filteredActive.length }})
      </UiButton>
      <UiButton :variant="activeTab === 'series' ? 'subtle' : 'ghost'" size="sm" @click="activeTab = 'series'">
        系列模板 ({{ seriesList.length }})
      </UiButton>
      <UiButton :variant="activeTab === 'trash' ? 'subtle' : 'ghost'" size="sm" @click="activeTab = 'trash'">
        回收站 ({{ trashedEpisodes.length }})
      </UiButton>
      <UiButton :variant="activeTab === 'legacy' ? 'subtle' : 'ghost'" size="sm" @click="activeTab = 'legacy'">
        旧版工作台入口
      </UiButton>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

    <!-- Search for episodes / trash -->
    <div v-if="activeTab === 'episodes' || activeTab === 'trash'" class="relative">
      <Search class="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-mut" />
      <input
        v-model="keyword"
        type="search"
        placeholder="按名称或剧集 ID 搜索项目"
        aria-label="搜索项目"
        class="w-full rounded-control border border-line bg-panel py-2.5 pl-10 pr-4 text-sm text-ink outline-none placeholder:text-mut focus:border-acc"
      />
    </div>

    <!-- Episodes Tab -->
    <template v-if="activeTab === 'episodes'">
      <div v-if="episodesQuery.isLoading.value" class="py-10 text-center text-sm text-mut">正在加载剧集…</div>
      <UiEmptyState
        v-else-if="!filteredActive.length"
        title="没有匹配的项目"
        description="换个关键词，或返回首页创建新剧集。"
        :icon="FolderOpen"
      />
      <div v-else class="grid gap-5 min-[651px]:grid-cols-2 min-[901px]:grid-cols-3">
        <div
          v-for="ep in filteredActive"
          :key="ep.episode_id"
          class="sv-card flex flex-col rounded-[16px] border border-line bg-panel p-3"
        >
          <button type="button" class="text-left focus-visible:outline-none" @click="openEpisode(ep)">
            <EpisodeCover
              :episode-id="ep.episode_id"
              :master-video-url="ep.master_video_url"
              :badge-text="countApproved(ep.approved_cards) >= 4 ? '已审定' : '待确认'"
            />
            <b class="mt-3 block truncate text-[16px] font-semibold hover:text-acc">{{ ep.title || ep.episode_id }}</b>
          </button>
          <p class="mt-1 truncate text-xs text-mut">
            {{ ep.series_id }} · 已确认 {{ ep.approved_cards || '0/4' }} · 更新于 {{ formatTime(ep.updated_at) }}
          </p>
          <div class="mt-3 flex items-center gap-2 border-t border-line pt-2.5">
            <UiButton variant="subtle" size="sm" @click="continueEpisode(ep)">续做上集</UiButton>
            <div class="flex-1" />
            <UiButton variant="ghost" size="icon" aria-label="移入回收站" @click="moveToTrash(ep)">
              <Trash2 class="h-4 w-4 text-mut hover:text-[var(--danger)]" />
            </UiButton>
          </div>
        </div>
      </div>
    </template>

    <!-- Series Governance Tab -->
    <template v-else-if="activeTab === 'series'">
      <div v-if="seriesQuery.isLoading.value" class="py-10 text-center text-sm text-mut">正在加载系列模板…</div>
      <div v-else class="grid gap-4 md:grid-cols-2">
        <article
          v-for="s in seriesList"
          :key="s.series_id"
          class="flex flex-col justify-between gap-4 rounded-[18px] border border-line bg-panel p-5"
        >
          <div class="space-y-2">
            <div class="flex flex-wrap items-center gap-2">
              <h2 class="text-base font-semibold">{{ s.title_zh || s.series_id }}</h2>
              <UiBadge tone="accent">v{{ s.version }}</UiBadge>
              <UiBadge tone="neutral">{{ s.route_kind }}</UiBadge>
            </div>
            <p class="text-sm text-mut">{{ s.description_zh || '暂无描述' }}</p>
            <p class="text-xs text-mut">ID：<code>{{ s.series_id }}</code> · 渲染后端：<code>{{ s.render_backend }}</code></p>
          </div>
          <div class="flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <UiButton variant="subtle" size="sm" @click="openEdit(s)">
              <Pencil class="h-3.5 w-3.5" />
              编辑
            </UiButton>
            <UiButton variant="outline" size="sm" @click="openDiff(s)">
              <GitCompare class="h-3.5 w-3.5" />
              版本对比 / 回滚
            </UiButton>
            <UiButton variant="ghost" size="sm" @click="clearSeriesPreferences(s)">
              <RotateCcw class="h-3.5 w-3.5" />
              清空偏好
            </UiButton>
          </div>
        </article>
      </div>
    </template>

    <!-- Trash Tab -->
    <template v-else-if="activeTab === 'trash'">
      <UiEmptyState
        v-if="!trashedEpisodes.length"
        title="回收站为空"
        description="从剧集列表移入的项目会保留在这里，可随时恢复，不会删除底层文件。"
      />
      <div v-else class="space-y-3">
        <div
          v-for="ep in trashedEpisodes"
          :key="ep.episode_id"
          class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-panel px-4 py-3"
        >
          <div class="min-w-0">
            <p class="truncate font-medium">{{ ep.title || ep.episode_id }}</p>
            <p class="text-xs text-mut">{{ ep.episode_id }} · 更新于 {{ formatTime(ep.updated_at) }}</p>
          </div>
          <UiButton variant="subtle" size="sm" @click="restoreEpisode(ep)">
            <ArchiveRestore class="h-3.5 w-3.5" />
            恢复
          </UiButton>
        </div>
      </div>
    </template>

    <!-- Legacy Workbenches Tab -->
    <template v-else>
      <UiAlertBanner
        tone="info"
        title="真实来源说明"
        :message="`旧版三工作台项目（当前磁盘统计：${statsQuery.data.value?.legacy_workbench_projects ?? '—'} 个）未提供跨类型统一列表，以下入口将在新标签打开原 8767 工作台查看历史。`"
      />
      <div class="grid gap-4 md:grid-cols-3">
        <div class="flex flex-col gap-3 rounded-[18px] border border-line bg-panel p-5">
          <h2 class="font-semibold">长篇小说历史</h2>
          <p class="text-sm text-mut">包含章节分镜、提示词 Diff、Skills 与草稿箱。</p>
          <UiButton variant="outline" size="sm" @click="openLegacy('/novel')">
            打开 /novel <ExternalLink class="h-3.5 w-3.5" />
          </UiButton>
        </div>
        <div class="flex flex-col gap-3 rounded-[18px] border border-line bg-panel p-5">
          <h2 class="font-semibold">素材创作历史</h2>
          <p class="text-sm text-mut">包含参考图、环境母板、多参考重拍与导出。</p>
          <UiButton variant="outline" size="sm" @click="openLegacy('/production')">
            打开 /production <ExternalLink class="h-3.5 w-3.5" />
          </UiButton>
        </div>
        <div class="flex flex-col gap-3 rounded-[18px] border border-line bg-panel p-5">
          <h2 class="font-semibold">智能剪辑历史</h2>
          <p class="text-sm text-mut">包含本地上传片段、硬切/人脸找镜与配乐导出。</p>
          <UiButton variant="outline" size="sm" @click="openLegacy('/materials')">
            打开 /materials <ExternalLink class="h-3.5 w-3.5" />
          </UiButton>
        </div>
      </div>
    </template>

    <!-- Series Diff Dialog -->
    <UiDialog
      v-model:open="diffDialogOpen"
      :title="`系列版本对比 · ${diffTarget?.title_zh || ''}`"
      description="仅对比服务端实际保存的版本快照，回滚会生成受控版本变更。"
    >
      <div v-if="diffTarget" class="space-y-4">
        <div class="flex flex-wrap items-center gap-3 text-sm">
          <label class="flex items-center gap-1.5">
            <span class="text-mut">起始</span>
            <input v-model.number="diffFrom" type="number" min="1" :max="diffTarget.version" class="w-16 rounded border border-line bg-bg px-2 py-1" />
          </label>
          <label class="flex items-center gap-1.5">
            <span class="text-mut">目标</span>
            <input v-model.number="diffTo" type="number" min="1" :max="diffTarget.version" class="w-16 rounded border border-line bg-bg px-2 py-1" />
          </label>
          <UiButton variant="outline" size="sm" :disabled="diffLoading" @click="loadDiff">对比</UiButton>
          <div class="flex-1" />
          <UiButton
            v-if="diffTarget.version > 1"
            variant="danger"
            size="sm"
            @click="rollback(diffTarget, diffFrom)"
          >
            回滚到 v{{ diffFrom }}
          </UiButton>
        </div>
        <div v-if="diffTarget.version <= 1" class="rounded-card border border-line bg-bg p-3 text-sm text-mut">
          当前系列仅有一个版本（v1），暂无历史版本可对比或回滚。
        </div>
        <pre v-else-if="diffResult" class="max-h-72 overflow-auto rounded-card border border-line bg-bg p-3 text-xs text-ink/90">{{ JSON.stringify(diffResult, null, 2) }}</pre>
      </div>
    </UiDialog>

    <SeriesEditDialog
      v-model:open="editDialogOpen"
      :series="editTarget"
      @saved="onSeriesSaved"
    />
  </div>
</template>

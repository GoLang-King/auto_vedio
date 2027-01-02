<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowLeft,
  ArrowRight,
  ChevronDown,
  GitBranch,
  Loader2,
  Plus,
} from 'lucide-vue-next'
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuTrigger,
} from 'reka-ui'
import { computed, onUnmounted, provide, shallowRef, watch } from 'vue'
import { RouterView, useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { EpisodeDetail } from '@/api/schemas'
import MediaPickerDrawer from '@/components/MediaPickerDrawer.vue'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import type { AttachedAsset } from '@/stores/drafts'
import { episodeContextKey } from './episodeContext'

const route = useRoute()
const router = useRouter()
const queryClient = useQueryClient()

const episodeId = computed(() => String(route.params.id ?? ''))
const episode = shallowRef<EpisodeDetail | null>(null)
const loading = shallowRef(false)
const error = shallowRef('')
const pickerOpen = shallowRef(false)
const bindError = shallowRef('')
const activeJobId = shallowRef('')
const activeJobLabel = shallowRef('')
const lastShotId = shallowRef('')
const lastPlaybackTime = shallowRef(0)

let currentController: AbortController | null = null
let requestSeq = 0
let jobPollTimer: number | undefined

const episodesQuery = useQuery({
  queryKey: qk.episodes(),
  queryFn: ({ signal }) => v16Api.listEpisodes(signal),
})

const allEpisodes = computed(() => (episodesQuery.data.value ?? []).filter((e) => !e.in_trash))

const stages = [
  { key: 'review', label: '1. 四卡审定' },
  { key: 'storyboard', label: '2. 分镜与声音' },
  { key: 'timeline', label: '3. 时间线与导出' },
] as const

const currentStage = computed(() => String(route.meta.stage ?? 'review'))
const currentIndex = computed(() => stages.findIndex((s) => s.key === currentStage.value))

const prevStage = computed(() => (currentIndex.value > 0 ? stages[currentIndex.value - 1] : null))
const nextStage = computed(() =>
  currentIndex.value >= 0 && currentIndex.value < stages.length - 1 ? stages[currentIndex.value + 1] : null,
)

async function fetchEpisode(id: string) {
  if (!id) return
  if (currentController) {
    currentController.abort()
  }
  const controller = new AbortController()
  currentController = controller
  const seq = ++requestSeq
  loading.value = true
  error.value = ''

  try {
    const data = await v16Api.getEpisode(id, controller.signal)
    // Guard against stale A -> B -> A responses overwriting the current episode
    if (seq !== requestSeq || id !== episodeId.value) return
    episode.value = data
  } catch (err) {
    if (seq !== requestSeq || id !== episodeId.value) return
    if (err instanceof ApiError && err.code === 'aborted') return
    episode.value = null
    error.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '读取剧集失败'
  } finally {
    if (seq === requestSeq) {
      loading.value = false
    }
  }
}

watch(
  episodeId,
  (id) => {
    activeJobId.value = ''
    activeJobLabel.value = ''
    lastShotId.value = ''
    lastPlaybackTime.value = 0
    void fetchEpisode(id)
  },
  { immediate: true },
)

async function refreshEpisode() {
  await fetchEpisode(episodeId.value)
  await queryClient.invalidateQueries({ queryKey: qk.episodes() })
}

function stopJobPoll() {
  if (jobPollTimer !== undefined) {
    window.clearTimeout(jobPollTimer)
    jobPollTimer = undefined
  }
}

function rememberActiveJob(jobId: string, label: string) {
  stopJobPoll()
  activeJobId.value = jobId
  activeJobLabel.value = label
  if (!jobId) return

  const targetEpId = episodeId.value
  const poll = async () => {
    if (episodeId.value !== targetEpId || activeJobId.value !== jobId) return
    try {
      const j = await v16Api.getJob(jobId)
      if (j.status === 'running') {
        jobPollTimer = window.setTimeout(() => void poll(), 1800)
      } else {
        activeJobId.value = ''
        if (j.status === 'failed') {
          error.value = `${label}失败：${j.error || '未知错误'}`
        } else {
          activeJobLabel.value = `${label}已完成`
        }
        await refreshEpisode()
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 404) {
        activeJobId.value = ''
        error.value = `任务 ${jobId} 返回 404（可能服务已重启），已重新核查剧集状态，不会自动重跑。`
        await refreshEpisode()
      } else {
        jobPollTimer = window.setTimeout(() => void poll(), 2500)
      }
    }
  }
  jobPollTimer = window.setTimeout(() => void poll(), 1000)
}

async function handleBindAssets(payload: {
  assets: AttachedAsset[]
  roleTag: 'character_makeup' | 'environment_plate' | 'color_style_board'
}) {
  if (!episode.value) return
  bindError.value = ''
  const vaultAssets = payload.assets.filter((a) => a.vaultId)
  if (!vaultAssets.length) {
    bindError.value = '剧集绑定仅支持已提取的资产库素材（请先在素材库下载并提取）。'
    return
  }
  try {
    for (const a of vaultAssets) {
      await v16Api.bindAsset(episode.value.episode_id, {
        role_tag: payload.roleTag,
        vault_id: a.vaultId!,
        expected_version: episode.value.optimistic_version,
      })
    }
    pickerOpen.value = false
    await refreshEpisode()
  } catch (err) {
    bindError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '绑定素材失败'
  }
}

function goStage(stageKey: string) {
  void router.push(`/studio/episodes/${episodeId.value}/${stageKey}`)
}

function switchEpisode(id: string) {
  if (id === episodeId.value) return
  const stage = currentStage.value === 'workflow' ? 'review' : currentStage.value
  void router.push(`/studio/episodes/${id}/${stage}`)
}

onUnmounted(() => {
  if (currentController) currentController.abort()
  stopJobPoll()
})

provide(episodeContextKey, {
  episodeId,
  episode,
  loading,
  error,
  allEpisodes,
  refreshEpisode,
  openMediaPicker: () => {
    bindError.value = ''
    pickerOpen.value = true
  },
  rememberActiveJob,
  activeJobId,
  activeJobLabel,
  lastShotId,
  lastPlaybackTime,
})
</script>

<template>
  <div class="min-w-0 space-y-5 pb-10">
    <!-- Episode Second-Row Navigation Bar matching 01-切换与交互.md -->
    <div class="flex min-w-0 flex-wrap items-center gap-2 rounded-[16px] border border-line bg-panel px-3 py-2.5 sm:px-4">
      <!-- Project Switcher -->
      <DropdownMenuRoot>
        <DropdownMenuTrigger as-child>
          <button
            type="button"
            class="flex max-w-[260px] items-center gap-1.5 rounded-control px-2.5 py-1.5 text-left text-sm font-semibold text-ink transition-colors hover:bg-wash hover:text-acc"
          >
            <span class="truncate">{{ episode?.title || episodeId }}</span>
            <ChevronDown class="h-4 w-4 shrink-0 opacity-75" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuPortal>
          <DropdownMenuContent
            align="start"
            :side-offset="6"
            class="z-50 max-h-80 w-72 overflow-y-auto rounded-[14px] border border-line bg-panel p-1.5 text-ink shadow-2xl"
          >
            <DropdownMenuItem
              v-for="item in allEpisodes"
              :key="item.episode_id"
              class="flex cursor-pointer items-center justify-between gap-2 rounded-control px-3 py-2 text-sm outline-none data-[highlighted]:bg-wash data-[highlighted]:text-acc"
              @select="switchEpisode(item.episode_id)"
            >
              <span class="truncate">{{ item.title || item.episode_id }}</span>
              <span class="shrink-0 text-xs text-mut">{{ item.approved_cards }}</span>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenuPortal>
      </DropdownMenuRoot>

      <UiBadge v-if="episode" tone="neutral" class="hidden sm:inline-flex">
        剧集版本 v{{ episode.optimistic_version }}
      </UiBadge>

      <div class="flex-1" />

      <!-- Stage stepper -->
      <div class="flex max-w-full flex-wrap items-center gap-1">
        <UiButton
          v-if="prevStage"
          variant="ghost"
          size="sm"
          @click="goStage(prevStage.key)"
        >
          <ArrowLeft class="h-3.5 w-3.5" />
          上一步
        </UiButton>

        <div class="flex max-w-full items-center gap-1 overflow-x-auto rounded-control bg-bg p-1">
          <button
            v-for="s in stages"
            :key="s.key"
            type="button"
            :class="[
              'whitespace-nowrap rounded-lg px-2.5 py-1 text-xs font-medium transition-colors',
              currentStage === s.key ? 'bg-wash text-acc' : 'text-mut hover:text-ink',
            ]"
            @click="goStage(s.key)"
          >
            {{ s.label }}
          </button>
        </div>

        <UiButton
          v-if="nextStage"
          variant="outline"
          size="sm"
          @click="goStage(nextStage.key)"
        >
          下一步
          <ArrowRight class="h-3.5 w-3.5" />
        </UiButton>
      </div>

      <div class="flex items-center gap-1.5">
        <UiButton variant="outline" size="sm" @click="pickerOpen = true">
          <Plus class="h-3.5 w-3.5" />
          素材
        </UiButton>
        <UiButton
          :variant="currentStage === 'workflow' ? 'subtle' : 'ghost'"
          size="sm"
          title="高级工作流与 DAG"
          @click="goStage(currentStage === 'workflow' ? (lastShotId ? 'storyboard' : 'review') : 'workflow')"
        >
          <GitBranch class="h-3.5 w-3.5" />
          <span class="hidden sm:inline">工作流</span>
        </UiButton>
      </div>
    </div>

    <!-- Active Background Job Banner -->
    <div
      v-if="activeJobId"
      role="status"
      class="flex items-center gap-2.5 rounded-card border border-acc/35 bg-wash px-4 py-2.5 text-sm text-acc"
    >
      <Loader2 class="h-4 w-4 animate-spin shrink-0" />
      <span>正在执行：{{ activeJobLabel }}（任务 {{ activeJobId }}）。离开页面不会取消后台任务。</span>
      <div class="flex-1" />
      <UiButton variant="ghost" size="sm" @click="router.push('/tasks')">任务中心</UiButton>
    </div>

    <UiAlertBanner v-if="error" tone="danger" title="读取或任务异常" :message="error">
      <template #actions>
        <UiButton variant="outline" size="sm" @click="refreshEpisode">重试加载</UiButton>
        <UiButton variant="ghost" size="sm" @click="router.push('/projects')">返回项目列表</UiButton>
      </template>
    </UiAlertBanner>

    <div v-if="loading && !episode" class="py-16 text-center text-sm text-mut">
      正在读取剧集状态…
    </div>

    <RouterView v-else-if="episode" />

    <MediaPickerDrawer
      v-model:open="pickerOpen"
      :episode-id="episodeId"
      :submit-error="bindError"
      @confirm="handleBindAssets"
    />
  </div>
</template>

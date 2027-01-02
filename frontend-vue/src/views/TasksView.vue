<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { Download, ListChecks, RefreshCw, XCircle } from 'lucide-vue-next'
import { computed, ref, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { systemApi } from '@/api/system'
import { v16Api } from '@/api/v16'
import type { DownloadJob } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { formatTime } from '@/lib/utils'
import { useDraftsStore } from '@/stores/drafts'

const router = useRouter()
const drafts = useDraftsStore()
const tab = shallowRef<'jobs' | 'downloads' | 'classic'>('jobs')
const dlDetails = ref<Record<string, DownloadJob | null>>({})
const dlErrors = ref<Record<string, string>>({})

const jobsQuery = useQuery({
  queryKey: qk.jobs(),
  queryFn: ({ signal }) => v16Api.listJobs(signal),
  refetchInterval: 5000,
})

const statsQuery = useQuery({
  queryKey: qk.stats(),
  queryFn: ({ signal }) => v16Api.stats(signal),
})

const classicQuery = useQuery({
  queryKey: qk.classicTasks(),
  queryFn: ({ signal }) => systemApi.listClassicTasks(signal),
})

const jobs = computed(() => jobsQuery.data.value ?? [])
const classicTasks = computed(() => classicQuery.data.value ?? [])

async function refreshTrackedDownloads() {
  for (const item of drafts.trackedDownloads) {
    try {
      const detail = await v16Api.getDownload(item.dlId)
      dlDetails.value = { ...dlDetails.value, [item.dlId]: detail }
      dlErrors.value = { ...dlErrors.value, [item.dlId]: '' }
    } catch (err) {
      dlDetails.value = { ...dlDetails.value, [item.dlId]: null }
      dlErrors.value = {
        ...dlErrors.value,
        [item.dlId]: err instanceof ApiError && err.status === 404
          ? '状态不可恢复（后端未找到该下载记录，不会自动重跑）'
          : err instanceof Error ? err.message : '读取失败',
      }
    }
  }
}

async function controlDl(dlId: string, action: 'cancel' | 'retry') {
  try {
    const res = await v16Api.controlDownload(dlId, action)
    dlDetails.value = { ...dlDetails.value, [dlId]: res }
  } catch (err) {
    dlErrors.value = { ...dlErrors.value, [dlId]: err instanceof Error ? err.message : '操作失败' }
  }
}

function goEpisode(episodeId: string) {
  if (!episodeId) return
  void router.push(`/studio/episodes/${episodeId}/workflow`)
}
</script>

<template>
  <div class="space-y-6 pb-8">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-2xl font-bold">任务</h1>
        <p class="mt-0.5 text-sm text-mut">离开页面不会取消后台任务；服务重启后内存任务若 404 会如实提示。</p>
      </div>
      <UiButton variant="outline" size="sm" @click="jobsQuery.refetch(); statsQuery.refetch(); classicQuery.refetch(); refreshTrackedDownloads()">
        <RefreshCw class="h-3.5 w-3.5" />
        刷新全部
      </UiButton>
    </div>

    <div v-if="statsQuery.data.value" class="grid gap-3 sm:grid-cols-4">
      <div class="rounded-card border border-line bg-panel p-4">
        <p class="text-xs text-mut">V16 剧集</p>
        <p class="mt-1 text-2xl font-semibold">{{ statsQuery.data.value.v16_episodes }}</p>
      </div>
      <div class="rounded-card border border-line bg-panel p-4">
        <p class="text-xs text-mut">DAG 运行</p>
        <p class="mt-1 text-2xl font-semibold">{{ statsQuery.data.value.dag_runs }}</p>
      </div>
      <div class="rounded-card border border-line bg-panel p-4">
        <p class="text-xs text-mut">下载任务</p>
        <p class="mt-1 text-2xl font-semibold">{{ statsQuery.data.value.direct_download_jobs }}</p>
      </div>
      <div class="rounded-card border border-line bg-panel p-4">
        <p class="text-xs text-mut">累计推理请求</p>
        <p class="mt-1 text-2xl font-semibold">{{ statsQuery.data.value.inference_requests_total }}</p>
      </div>
    </div>

    <div class="flex flex-wrap gap-2 border-b border-line pb-3">
      <UiButton :variant="tab === 'jobs' ? 'subtle' : 'ghost'" size="sm" @click="tab = 'jobs'">
        剧集生成任务 ({{ jobs.length }})
      </UiButton>
      <UiButton
        :variant="tab === 'downloads' ? 'subtle' : 'ghost'"
        size="sm"
        @click="tab = 'downloads'; refreshTrackedDownloads()"
      >
        下载队列 ({{ drafts.trackedDownloads.length }})
      </UiButton>
      <UiButton :variant="tab === 'classic' ? 'subtle' : 'ghost'" size="sm" @click="tab = 'classic'">
        旧工作台任务 ({{ classicTasks.length }})
      </UiButton>
    </div>

    <!-- V16 Jobs -->
    <template v-if="tab === 'jobs'">
      <UiAlertBanner v-if="jobsQuery.isError.value" tone="danger" :message="jobsQuery.error.value?.message || '读取任务失败'" />
      <UiEmptyState
        v-else-if="!jobs.length"
        title="暂无运行中的剧集任务"
        description="提交分镜规划、渲染或口型核验后，可在这里跟踪进度与失败原因。"
        :icon="ListChecks"
      >
        <template #actions>
          <UiButton variant="outline" size="sm" @click="router.push('/')">返回首页</UiButton>
        </template>
      </UiEmptyState>
      <div v-else class="space-y-3">
        <div
          v-for="j in jobs"
          :key="j.job_id"
          class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-panel px-4 py-3 text-sm"
        >
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium">{{ j.kind }}</span>
              <code class="text-xs text-mut">{{ j.job_id }}</code>
              <UiBadge :tone="j.status === 'succeeded' ? 'ok' : j.status === 'failed' ? 'danger' : 'warn'">
                {{ j.status }}
              </UiBadge>
            </div>
            <p class="text-xs text-mut">
              创建：{{ formatTime(j.created_at) }}
              <template v-if="j.episode_id"> · 剧集：{{ j.episode_id }}</template>
            </p>
            <p v-if="j.error" class="break-words text-xs text-[var(--danger)]">{{ j.error }}</p>
          </div>
          <UiButton v-if="j.episode_id" variant="outline" size="sm" @click="goEpisode(j.episode_id)">
            查看来源剧集
          </UiButton>
        </div>
      </div>
    </template>

    <!-- Tracked Downloads -->
    <template v-else-if="tab === 'downloads'">
      <UiEmptyState
        v-if="!drafts.trackedDownloads.length"
        title="暂无本地记录的下载任务"
        description="在素材库点击「仅下载」后，任务会出现在这里。"
        :icon="Download"
      />
      <div v-else class="space-y-3">
        <div
          v-for="item in drafts.trackedDownloads"
          :key="item.dlId"
          class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-panel px-4 py-3 text-sm"
        >
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="truncate font-medium">{{ item.title }}</span>
              <UiBadge tone="neutral">{{ item.provider }}</UiBadge>
              <UiBadge v-if="dlDetails[item.dlId]" :tone="dlDetails[item.dlId]?.status === 'completed' ? 'ok' : 'warn'">
                {{ dlDetails[item.dlId]?.status }}
              </UiBadge>
            </div>
            <p class="mt-1 text-xs text-mut">{{ item.dlId }} · {{ formatTime(item.createdAt) }}</p>
            <p v-if="dlErrors[item.dlId]" class="mt-1 text-xs text-[var(--danger)]">{{ dlErrors[item.dlId] }}</p>
          </div>
          <div class="flex items-center gap-1.5">
            <UiButton
              v-if="dlDetails[item.dlId]?.status === 'running' || dlDetails[item.dlId]?.status === 'queued'"
              variant="danger"
              size="sm"
              @click="controlDl(item.dlId, 'cancel')"
            >
              <XCircle class="h-3.5 w-3.5" />
              取消
            </UiButton>
            <UiButton
              v-if="dlDetails[item.dlId]?.status === 'failed' || dlDetails[item.dlId]?.status === 'cancelled'"
              variant="outline"
              size="sm"
              @click="controlDl(item.dlId, 'retry')"
            >
              重试
            </UiButton>
          </div>
        </div>
      </div>
    </template>

    <!-- Classic Tasks -->
    <template v-else>
      <UiEmptyState
        v-if="!classicTasks.length"
        title="暂无经典 /api/tasks 记录"
        description="旧版任务中心当前没有任务记录。"
      />
      <div v-else class="space-y-3">
        <div
          v-for="t in classicTasks"
          :key="t.task_id || t.id"
          class="rounded-card border border-line bg-panel px-4 py-3 text-sm"
        >
          <div class="flex items-center gap-2">
            <span class="font-medium">{{ t.title || t.task_id || t.id }}</span>
            <UiBadge tone="neutral">{{ t.status || 'unknown' }}</UiBadge>
          </div>
          <p v-if="t.error" class="mt-1 text-xs text-[var(--danger)]">{{ t.error }}</p>
        </div>
      </div>
    </template>
  </div>
</template>

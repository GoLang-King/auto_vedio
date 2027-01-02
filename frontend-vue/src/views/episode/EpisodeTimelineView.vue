<script setup lang="ts">
import { Download, Film, Play, Save } from 'lucide-vue-next'
import { computed, shallowRef, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, mediaUrl } from '@/api/http'
import { v16Api } from '@/api/v16'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { useEpisodeContext } from './episodeContext'

const ctx = useEpisodeContext()

const router = useRouter()
const episode = ctx.episode
const videoRef = useTemplateRef<HTMLVideoElement>('player')

const subtitleColor = shallowRef(
  String((episode.value?.subtitle_style_overrides as Record<string, unknown> | undefined)?.color ?? '#FFFFFF'),
)
const busy = shallowRef(false)
const opError = shallowRef('')
const opInfo = shallowRef('')

const masterUrl = computed(() => (episode.value?.master_video_url ? mediaUrl(episode.value.master_video_url) : ''))
const downloadUrl = computed(() => (masterUrl.value ? `${masterUrl.value}?download=1` : ''))
const shots = computed(() => episode.value?.shots ?? [])

function seekToShot(idx: number) {
  const s = shots.value[idx]
  if (!videoRef.value || !s) return
  const start = typeof s.start_s === 'number' ? s.start_s : idx * 3.5
  videoRef.value.currentTime = start
  ctx.lastPlaybackTime.value = start
  ctx.lastShotId.value = s.shot_id
}

function onTimeUpdate() {
  if (videoRef.value) {
    ctx.lastPlaybackTime.value = videoRef.value.currentTime
  }
}

async function runRender() {
  if (!episode.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const res = await v16Api.runPipeline(episode.value.episode_id, {
      idempotency_key: `ui01:${episode.value.episode_id}:v${episode.value.optimistic_version}`,
    })
    if (res.idempotent_reused) {
      opInfo.value = '已复用现有运行记录（幂等命中），无需重复渲染。'
      await ctx.refreshEpisode()
    } else if (res.job_id) {
      ctx.rememberActiveJob(res.job_id, '渲染并导出成片')
    }
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '发起渲染失败'
  } finally {
    busy.value = false
  }
}

async function applySubtitleColor() {
  if (!episode.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.editEpisode(episode.value.episode_id, {
      new_subtitle_color: subtitleColor.value,
      expected_version: episode.value.optimistic_version,
    })
    ctx.rememberActiveJob(job.job_id, '更新字幕颜色并增量合成')
    opInfo.value = '已提交字幕颜色更新，仅应重跑字幕合成与封装阶段（以任务结果为准）。'
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '更新字幕失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="episode" class="space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold">时间线与导出</h1>
        <p class="text-xs text-mut">
          预览、渲染、下载与草稿彼此独立；导出不会自动发布到外部平台。
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <UiButton variant="outline" size="sm" :disabled="busy" @click="runRender">
          <Play class="h-4 w-4" />
          {{ masterUrl ? '重新合成渲染' : '开始渲染成片' }}
        </UiButton>
        <a
          v-if="downloadUrl"
          :href="downloadUrl"
          class="inline-flex h-9 items-center gap-1.5 rounded-control px-4 text-sm sv-btn-go"
        >
          <Download class="h-4 w-4" />
          下载成片 MP4
        </a>
      </div>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="info" :message="opInfo" />

    <div class="grid gap-5 lg:grid-cols-[1fr_300px]">
      <!-- Main Video Preview -->
      <section class="flex flex-col gap-4 rounded-[18px] border border-line bg-panel p-4">
        <div v-if="masterUrl" class="flex items-center justify-center overflow-hidden rounded-card bg-[#0d0c12]">
          <video
            ref="player"
            :src="masterUrl"
            controls
            preload="metadata"
            class="max-h-[540px] w-auto max-w-full"
            @timeupdate="onTimeUpdate"
          />
        </div>
        <UiEmptyState
          v-else
          title="尚未导出成片"
          :description="
            !episode.all_approved
              ? '前置步骤缺失：请先完成「四卡审定」。'
              : !shots.length
                ? '前置步骤缺失：请先在「分镜与声音」生成分镜。'
                : '分镜已就绪，点击右上角「开始渲染成片」。'
          "
          :icon="Film"
        >
          <template #actions>
            <UiButton
              v-if="!episode.all_approved"
              variant="subtle"
              size="sm"
              @click="router.push(`/studio/episodes/${episode.episode_id}/review`)"
            >
              前往四卡审定
            </UiButton>
            <UiButton
              v-else-if="!shots.length"
              variant="subtle"
              size="sm"
              @click="router.push(`/studio/episodes/${episode.episode_id}/storyboard`)"
            >
              前往分镜与声音
            </UiButton>
            <UiButton v-else variant="go" size="sm" @click="runRender">开始渲染</UiButton>
          </template>
        </UiEmptyState>

        <!-- Timeline Strip (only shown when shots exist inside editor stage) -->
        <div v-if="shots.length" class="space-y-2 border-t border-line pt-3">
          <div class="flex items-center justify-between text-xs text-mut">
            <span>镜头时间线（点击跳转预览）</span>
            <span>{{ shots.length }} 镜</span>
          </div>
          <div class="flex gap-2 overflow-x-auto pb-1">
            <button
              v-for="(s, idx) in shots"
              :key="s.shot_id"
              type="button"
              class="min-w-[132px] shrink-0 rounded-control border border-line bg-bg px-3 py-2 text-left text-xs transition-colors hover:border-acc hover:bg-wash/40"
              @click="seekToShot(idx)"
            >
              <div class="flex items-center justify-between gap-1">
                <b class="text-ink">{{ s.shot_id }}</b>
                <span class="text-mut">{{ s.duration_s ? `${s.duration_s.toFixed(1)}s` : '' }}</span>
              </div>
              <p class="mt-1 truncate text-mut">{{ s.dialogue || '空镜' }}</p>
            </button>
          </div>
        </div>
      </section>

      <!-- Subtitle & Export Panel -->
      <section class="space-y-4 rounded-[18px] border border-line bg-panel p-4">
        <h2 class="font-semibold">字幕与导出选项</h2>

        <label class="block space-y-1.5 text-sm">
          <span class="text-xs text-mut">字幕颜色</span>
          <div class="flex items-center gap-2">
            <input v-model="subtitleColor" type="color" aria-label="字幕颜色选择" class="h-9 w-12 cursor-pointer rounded border border-line bg-bg" />
            <input v-model="subtitleColor" type="text" class="min-w-0 flex-1 rounded-control border border-line bg-bg px-3 py-1.5 text-sm" />
          </div>
        </label>

        <UiButton variant="outline" size="sm" class="w-full" :disabled="busy" @click="applySubtitleColor">
          <Save class="h-3.5 w-3.5" />
          应用字幕颜色并合成
        </UiButton>

        <div class="space-y-2 border-t border-line pt-3 text-xs text-mut">
          <div class="flex items-center justify-between gap-2">
            <span>成片状态</span>
            <UiBadge :tone="masterUrl ? 'ok' : 'warn'">{{ masterUrl ? '已导出' : '未导出' }}</UiBadge>
          </div>
          <div v-if="episode.master_video_sha256" class="space-y-1">
            <span>SHA-256（前 16 位）</span>
            <code class="block truncate rounded bg-bg px-2 py-1 text-ink/80">{{ episode.master_video_sha256.slice(0, 16) }}</code>
          </div>
          <p class="pt-1">草稿包与平台发布请在旧版工作台审片面板手动执行，本页绝不自动发布。</p>
        </div>
      </section>
    </div>
  </div>
</template>

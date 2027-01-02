<script setup lang="ts">
import { AudioLines, Clapperboard, Pause, Save, Sparkles } from 'lucide-vue-next'
import { computed, ref, shallowRef, watch } from 'vue'
import { ApiError, mediaUrl } from '@/api/http'
import { v16Api } from '@/api/v16'
import type { ShotSpec } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { useEpisodeContext } from './episodeContext'

const ctx = useEpisodeContext()

const episode = ctx.episode
const shots = computed<ShotSpec[]>(() => episode.value?.shots ?? [])

const selectedId = shallowRef('')
const editDialogue = shallowRef('')
const editSpeaker = shallowRef('')
const editMustSee = shallowRef('')
const pauseAfterIdx = shallowRef(5)
const pauseMs = shallowRef(500)
const opError = shallowRef('')
const opInfo = shallowRef('')
const lipResult = ref<Record<string, unknown> | null>(null)
const busy = shallowRef(false)

const activeShot = computed<ShotSpec | null>(
  () => shots.value.find((s) => s.shot_id === selectedId.value) ?? shots.value[0] ?? null,
)

watch(
  shots,
  (list) => {
    if (!list.length) return
    if (!selectedId.value || !list.some((s) => s.shot_id === selectedId.value)) {
      selectedId.value = ctx.lastShotId.value && list.some((s) => s.shot_id === ctx.lastShotId.value)
        ? ctx.lastShotId.value
        : list[0].shot_id
    }
  },
  { immediate: true },
)

watch(
  activeShot,
  (s) => {
    if (!s) return
    ctx.lastShotId.value = s.shot_id
    editDialogue.value = s.dialogue || ''
    editSpeaker.value = s.speaker_id || ''
    editMustSee.value = s.viewer_must_see || ''
  },
  { immediate: true },
)

async function generateStoryboard(force = false) {
  if (!episode.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.triggerStoryboard(episode.value.episode_id, force)
    ctx.rememberActiveJob(job.job_id, '生成因果分镜')
    opInfo.value = '已提交分镜规划任务；如后端导演密钥未配置，稍后会在上方提示真实阻塞原因。'
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '触发分镜失败'
  } finally {
    busy.value = false
  }
}

async function saveShotEdit() {
  if (!episode.value || !activeShot.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.editEpisode(episode.value.episode_id, {
      shot_id: activeShot.value.shot_id,
      new_dialogue: editDialogue.value,
      new_speaker_id: editSpeaker.value,
      new_viewer_must_see: editMustSee.value,
      expected_version: episode.value.optimistic_version,
    })
    ctx.rememberActiveJob(job.job_id, `保存并重算镜头 ${activeShot.value.shot_id}`)
    opInfo.value = '提示：当前后端 DAG 对全局时钟存在依赖，修改台词可能触发多个镜头重算，请以任务结果为准。'
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '保存镜头失败'
  } finally {
    busy.value = false
  }
}

async function insertPause() {
  if (!episode.value || !activeShot.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.insertPause(episode.value.episode_id, {
      shot_id: activeShot.value.shot_id,
      after_char_index: pauseAfterIdx.value,
      pause_ms: pauseMs.value,
      expected_version: episode.value.optimistic_version,
    })
    ctx.rememberActiveJob(job.job_id, `在 ${activeShot.value.shot_id} 插入 ${pauseMs.value}ms 停顿`)
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '插入停顿失败'
  } finally {
    busy.value = false
  }
}

async function runLipsyncEval() {
  if (!episode.value || busy.value) return
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const job = await v16Api.lipsyncEval(episode.value.episode_id, { label: 'ui01_lipsync' })
    ctx.rememberActiveJob(job.job_id, '独立解码口型核验')
    opInfo.value = '已提交口型核验任务（完成后在任务中心查看详细报告）。'
    lipResult.value = { job_id: job.job_id, status: job.status }
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '发起口型核验失败'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div v-if="episode" class="space-y-5">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold">分镜与声音</h1>
        <p class="text-xs text-mut">
          当前镜头数：{{ shots.length }} · 风格路线：{{ episode.style_route }} · 不会在进入页面时隐式触发推理。
        </p>
      </div>
      <div class="flex flex-wrap gap-2">
        <UiButton variant="outline" size="sm" :disabled="busy" @click="runLipsyncEval">
          <AudioLines class="h-4 w-4" />
          口型核验
        </UiButton>
        <UiButton variant="go" size="sm" :disabled="busy" @click="generateStoryboard(shots.length > 0)">
          <Sparkles class="h-4 w-4" />
          {{ shots.length ? '重新规划分镜' : '触发 AI 导演分镜' }}
        </UiButton>
      </div>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="info" :message="opInfo" />

    <UiEmptyState
      v-if="!shots.length"
      title="当前剧集还没有分镜"
      :description="episode.all_approved ? '四卡已审定，点击上方「触发 AI 导演分镜」开始规划。' : '建议先在「四卡审定」确认角色、比例、画风与声线，再触发分镜规划。'"
      :icon="Clapperboard"
    />

    <div v-else class="grid gap-4 lg:grid-cols-[240px_1fr_320px]">
      <!-- Shot List -->
      <aside class="space-y-2 rounded-[16px] border border-line bg-panel p-3 lg:max-h-[68vh] lg:overflow-y-auto">
        <button
          v-for="s in shots"
          :key="s.shot_id"
          type="button"
          :class="[
            'w-full rounded-control border px-3 py-2.5 text-left text-sm transition-colors',
            activeShot?.shot_id === s.shot_id
              ? 'border-acc bg-wash/70 text-acc'
              : 'border-line bg-bg hover:border-acc/40',
          ]"
          @click="selectedId = s.shot_id"
        >
          <div class="flex items-center justify-between gap-2">
            <span class="font-semibold">{{ s.shot_id }}</span>
            <UiBadge v-if="s.duration_s" tone="neutral">{{ s.duration_s.toFixed(1) }}s</UiBadge>
          </div>
          <p class="mt-1 truncate text-xs text-mut">{{ s.dialogue || s.viewer_must_see || '无对白镜头' }}</p>
        </button>
      </aside>

      <!-- Center Preview -->
      <section class="flex flex-col gap-3 rounded-[16px] border border-line bg-panel p-4">
        <div class="flex items-center justify-between">
          <h2 class="font-semibold">{{ activeShot?.shot_id }} 预览</h2>
          <UiBadge v-if="activeShot?.speaker_id" tone="accent">说话人：{{ activeShot.speaker_id }}</UiBadge>
        </div>

        <div class="flex min-h-[260px] items-center justify-center overflow-hidden rounded-card border border-line bg-[#111016]">
          <video
            v-if="activeShot?.video_url"
            :src="mediaUrl(activeShot.video_url)"
            controls
            class="max-h-[420px] w-full object-contain"
          />
          <img
            v-else-if="activeShot?.preview_url"
            :src="mediaUrl(activeShot.preview_url)"
            :alt="activeShot.shot_id"
            class="max-h-[420px] w-auto object-contain"
          />
          <p v-else class="px-6 text-center text-sm text-mut">
            该镜头尚未生成独立预览文件；完成渲染后可在此或「时间线与导出」查看。
          </p>
        </div>

        <p v-if="activeShot?.prop_states && Object.keys(activeShot.prop_states).length" class="rounded-control border border-line bg-bg p-3 text-xs text-mut">
          道具账本：{{ JSON.stringify(activeShot.prop_states) }}
        </p>
      </section>

      <!-- Right Inspector -->
      <section class="space-y-4 rounded-[16px] border border-line bg-panel p-4">
        <h2 class="font-semibold">编辑与停顿</h2>

        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">台词</span>
          <textarea
            v-model="editDialogue"
            rows="3"
            class="w-full rounded-control border border-line bg-bg p-2.5 text-sm outline-none focus:border-acc"
          />
        </label>

        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">说话人 ID</span>
          <input
            v-model="editSpeaker"
            type="text"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-acc"
          />
        </label>

        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">画面必见要素</span>
          <input
            v-model="editMustSee"
            type="text"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-acc"
          />
        </label>

        <p class="rounded-control border border-[var(--warn)]/35 bg-[var(--warn-wash)] p-2.5 text-xs text-ink/90">
          重算范围提示：当前后端尚未完全解耦全局时钟，修改台词或时长时可能会重算多个下游镜头，请以任务结果为准。
        </p>

        <UiButton variant="go" class="w-full" :disabled="busy" @click="saveShotEdit">
          <Save class="h-4 w-4" />
          保存并重算
        </UiButton>

        <div class="space-y-2 border-t border-line pt-3">
          <h3 class="text-sm font-medium">句中静音停顿</h3>
          <div class="grid grid-cols-2 gap-2 text-xs">
            <label class="space-y-1">
              <span class="text-mut">第几字后</span>
              <input v-model.number="pauseAfterIdx" type="number" min="1" max="60" class="w-full rounded-control border border-line bg-bg px-2.5 py-1.5" />
            </label>
            <label class="space-y-1">
              <span class="text-mut">时长 (ms)</span>
              <input v-model.number="pauseMs" type="number" min="100" max="3000" step="100" class="w-full rounded-control border border-line bg-bg px-2.5 py-1.5" />
            </label>
          </div>
          <UiButton variant="outline" size="sm" class="w-full" :disabled="busy" @click="insertPause">
            <Pause class="h-3.5 w-3.5" />
            插入 {{ pauseMs }}ms 停顿并重算
          </UiButton>
        </div>

        <pre v-if="lipResult" class="max-h-32 overflow-auto rounded-control border border-line bg-bg p-2 text-xs text-mut">{{ JSON.stringify(lipResult, null, 2) }}</pre>
      </section>
    </div>
  </div>
</template>

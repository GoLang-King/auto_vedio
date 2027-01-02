<script setup lang="ts">
import { CheckCircle2, Expand, Lock, RefreshCw, Sparkles, XCircle } from 'lucide-vue-next'
import { computed, ref, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError, mediaUrl } from '@/api/http'
import { v16Api } from '@/api/v16'
import type { ApprovalCard } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDialog from '@/components/ui/UiDialog.vue'
import { useEpisodeContext } from './episodeContext'

const ctx = useEpisodeContext()

const router = useRouter()
const episode = ctx.episode

const cardOrder = ['makeup', 'modeling', 'style', 'voice']
const cards = computed<ApprovalCard[]>(() => {
  const map = episode.value?.approvals ?? {}
  const ordered: ApprovalCard[] = []
  for (const k of cardOrder) {
    if (map[k]) ordered.push(map[k])
  }
  for (const [k, v] of Object.entries(map)) {
    if (!cardOrder.includes(k)) ordered.push(v)
  }
  return ordered
})

const approverId = shallowRef('ui01_reviewer')
const swapSelection = ref<Record<string, string>>({})
const rejectReason = ref<Record<string, string>>({})
const busyKey = shallowRef('')
const opError = shallowRef('')
const opSuccess = shallowRef('')
const autoContinue = shallowRef(false)

const lightboxOpen = shallowRef(false)
const lightboxSrc = shallowRef('')
const lightboxTitle = shallowRef('')

function openLightbox(src: string, title: string) {
  lightboxSrc.value = mediaUrl(src)
  lightboxTitle.value = title
  lightboxOpen.value = true
}

function statusBadgeTone(status: string): 'ok' | 'warn' | 'danger' | 'neutral' {
  if (status === 'approved') return 'ok'
  if (status === 'rejected') return 'danger'
  if (status === 'pending') return 'warn'
  return 'neutral'
}

function hasOption(card: ApprovalCard, optId?: string): boolean {
  if (!optId) return false
  return Boolean(card.options?.some((o) => o.id === optId))
}

function statusLabel(status: string): string {
  if (status === 'approved') return '已确认'
  if (status === 'rejected') return '已驳回'
  if (status === 'pending') return '待确认'
  return status
}

async function swapCard(card: ApprovalCard) {
  if (!episode.value) return
  const optId = swapSelection.value[card.card_key] || card.selected_option_id
  if (!optId) return
  busyKey.value = `swap:${card.card_key}`
  opError.value = ''
  opSuccess.value = ''
  try {
    await v16Api.swapCard(episode.value.episode_id, {
      card_key: card.card_key,
      option_id: optId,
      expected_version: episode.value.optimistic_version,
    })
    await ctx.refreshEpisode()
    opSuccess.value = `已切换「${card.title_zh}」并重新读取最新状态。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '换卡失败'
  } finally {
    busyKey.value = ''
  }
}

async function decideSingle(card: ApprovalCard, decision: 'approved' | 'rejected') {
  if (!episode.value) return
  busyKey.value = `decide:${card.card_key}`
  opError.value = ''
  opSuccess.value = ''
  try {
    const res = await v16Api.decideApprovals(episode.value.episode_id, {
      decisions: {
        [card.card_key]: {
          decision,
          reason: decision === 'rejected' ? (rejectReason.value[card.card_key] || '需调整设定') : '',
          asset_sha256: card.asset_sha256 || '',
        },
      },
      approver_id: approverId.value.trim() || 'ui01_reviewer',
      expected_version: episode.value.optimistic_version,
      auto_continue: autoContinue.value,
    })
    if (res.auto_job?.job_id) {
      ctx.rememberActiveJob(res.auto_job.job_id, '四卡审定后自动分镜与生产')
    }
    await ctx.refreshEpisode()
    opSuccess.value = `已${decision === 'approved' ? '确认' : '驳回'}「${card.title_zh}」。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '审定失败'
  } finally {
    busyKey.value = ''
  }
}

async function approveAll() {
  if (!episode.value) return
  busyKey.value = 'approve_all'
  opError.value = ''
  opSuccess.value = ''
  try {
    const decisions: Record<string, Record<string, unknown>> = {}
    for (const c of cards.value) {
      decisions[c.card_key] = { decision: 'approved', reason: '', asset_sha256: c.asset_sha256 || '' }
    }
    const res = await v16Api.decideApprovals(episode.value.episode_id, {
      decisions,
      approver_id: approverId.value.trim() || 'ui01_reviewer',
      expected_version: episode.value.optimistic_version,
      auto_continue: autoContinue.value,
    })
    if (res.auto_job?.job_id) {
      ctx.rememberActiveJob(res.auto_job.job_id, '分镜与生产流水线')
    }
    await ctx.refreshEpisode()
    opSuccess.value = autoContinue.value
      ? '四卡已全部确认，已触发后台分镜与生产流水线。'
      : '四卡已全部确认（未自动触发后台推理，可前往分镜页手动开始）。'
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '批量确认失败'
  } finally {
    busyKey.value = ''
  }
}

async function recordPreference(card: ApprovalCard, action: 'adopt_episode' | 'adopt_series' | 'reject_with_reason') {
  if (!episode.value) return
  busyKey.value = `pref:${card.card_key}:${action}`
  opError.value = ''
  opSuccess.value = ''
  try {
    await v16Api.addPreference(episode.value.series_id, {
      episode_id: episode.value.episode_id,
      action,
      target_kind: card.card_key,
      target_value: card.selected_option_id || card.summary_zh || card.card_key,
      reason: action === 'reject_with_reason' ? (rejectReason.value[card.card_key] || '用户标记不喜欢') : '',
    })
    opSuccess.value = `已记录偏好（${action}）到系列 ${episode.value.series_id}。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '记录偏好失败'
  } finally {
    busyKey.value = ''
  }
}
</script>

<template>
  <div v-if="episode" class="space-y-6">
    <!-- Proposal Summary Card -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <div class="flex flex-wrap items-start justify-between gap-3">
        <div class="space-y-1 min-w-0">
          <div class="flex flex-wrap items-center gap-2">
            <h1 class="text-xl font-bold">{{ episode.title || episode.episode_id }}</h1>
            <UiBadge :tone="episode.all_approved ? 'ok' : 'warn'">
              {{ episode.all_approved ? '四卡已全部审定' : '等待审定' }}
            </UiBadge>
            <UiBadge tone="neutral">{{ episode.style_route }}</UiBadge>
            <UiBadge tone="neutral">{{ episode.aspect }}</UiBadge>
          </div>
          <p class="text-xs text-mut">
            系列：{{ episode.series_id }} (v{{ episode.pinned_series_version }}) · 场景：{{ episode.scene_key || '自动' }} · 目标时长：{{ episode.target_duration_s }}s
            <template v-if="episode.parent_episode_id"> · 继承自：{{ episode.parent_episode_id }}</template>
          </p>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <label class="flex items-center gap-1.5 text-xs text-mut">
            <input v-model="autoContinue" type="checkbox" class="accent-[var(--acc)]" />
            确认后自动触发分镜与生产
          </label>
          <UiButton variant="go" size="sm" :disabled="Boolean(busyKey)" @click="approveAll">
            <CheckCircle2 class="h-4 w-4" />
            全部确认
          </UiButton>
        </div>
      </div>

      <p class="whitespace-pre-wrap break-words rounded-card border border-line bg-bg px-4 py-3 text-sm text-ink/90">
        {{ episode.story_text }}
      </p>
      <p v-if="episode.creative_latitude_notes" class="text-xs text-mut">
        导演备注：{{ episode.creative_latitude_notes }}
      </p>
    </section>

    <UiAlertBanner v-if="opError" tone="danger" title="操作未完成" :message="opError" />
    <UiAlertBanner v-if="opSuccess" tone="ok" :message="opSuccess" />

    <!-- Four Approval Cards Grid (Responsive, clear vertical image preview with lightbox) -->
    <div class="grid gap-5 md:grid-cols-2">
      <article
        v-for="card in cards"
        :key="card.card_key"
        class="flex min-w-0 flex-col justify-between gap-4 overflow-hidden rounded-[18px] border border-line bg-panel p-4 sm:p-5"
      >
        <div class="min-w-0 space-y-3">
          <div class="flex items-start justify-between gap-2">
            <div class="min-w-0 flex-1">
              <h2 class="text-base font-semibold">{{ card.title_zh || card.card_key }}</h2>
              <p v-if="card.summary_zh" class="mt-0.5 break-words text-xs text-mut">{{ card.summary_zh }}</p>
            </div>
            <div class="flex shrink-0 items-center gap-1.5">
              <Lock v-if="card.locked" class="h-3.5 w-3.5 text-mut" aria-label="已锁定" />
              <UiBadge :tone="statusBadgeTone(card.status)">{{ statusLabel(card.status) }}</UiBadge>
            </div>
          </div>

          <!-- Honest engine badge for voice card if backend reports it -->
          <div v-if="card.actual_engine" class="flex flex-wrap items-center gap-1.5 text-xs">
            <UiBadge :tone="card.actual_engine.includes('fallback') ? 'warn' : 'neutral'">
              实际引擎：{{ card.actual_engine }}
            </UiBadge>
            <UiBadge v-if="card.actual_license" tone="neutral">{{ card.actual_license }}</UiBadge>
          </div>

          <!-- Preview images (aspect-ratio friendly, never squashed to 90x160) -->
          <div
            v-if="card.preview_urls?.length"
            class="grid min-w-0 gap-2.5"
            :class="card.preview_urls.length > 1 ? 'grid-cols-1 sm:grid-cols-2' : 'grid-cols-1'"
          >
            <button
              v-for="src in card.preview_urls"
              :key="src"
              type="button"
              class="group relative min-w-0 overflow-hidden rounded-card border border-line bg-[#14131a] focus-visible:outline-none"
              @click="openLightbox(src, card.title_zh)"
            >
              <img
                :src="mediaUrl(src)"
                :alt="card.title_zh"
                class="h-60 w-full object-contain transition-transform duration-200 group-hover:scale-[1.03]"
              />
              <span class="absolute bottom-2 right-2 inline-flex items-center gap-1 rounded-md bg-[#111b] px-2 py-0.5 text-[11px] text-white opacity-90">
                <Expand class="h-3 w-3" />
                放大
              </span>
            </button>
          </div>

          <!-- Audio preview -->
          <audio
            v-if="card.audio_preview_url"
            :src="mediaUrl(card.audio_preview_url)"
            controls
            preload="metadata"
            class="w-full max-w-full"
          />

          <!-- Option Swap -->
          <div v-if="card.options?.length" class="flex min-w-0 flex-wrap items-center gap-2 pt-1">
            <select
              :value="swapSelection[card.card_key] ?? card.selected_option_id ?? ''"
              :aria-label="`切换 ${card.title_zh}`"
              class="w-full min-w-0 flex-1 truncate rounded-control border border-line bg-bg pl-3 pr-7 py-2 text-xs text-ink outline-none focus:border-acc"
              @change="(e) => { swapSelection[card.card_key] = (e.target as HTMLSelectElement).value }"
            >
              <option
                v-if="card.selected_option_id && !hasOption(card, card.selected_option_id)"
                :value="card.selected_option_id"
              >
                当前：{{ card.selected_option_id }}
              </option>
              <option v-for="opt in card.options" :key="opt.id" :value="opt.id">
                {{ opt.label }}
              </option>
            </select>
            <UiButton
              variant="outline"
              size="sm"
              class="shrink-0"
              :disabled="busyKey === `swap:${card.card_key}` || (swapSelection[card.card_key] ?? card.selected_option_id) === card.selected_option_id"
              @click="swapCard(card)"
            >
              <RefreshCw class="h-3.5 w-3.5" />
              替换
            </UiButton>
          </div>

          <input
            v-model="rejectReason[card.card_key]"
            type="text"
            placeholder="驳回或偏好备注（可选）"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-xs text-ink placeholder:text-mut focus:border-acc focus:outline-none"
          />
        </div>

        <div class="space-y-2 border-t border-line pt-3">
          <div class="flex flex-wrap items-center gap-2">
            <UiButton
              variant="subtle"
              size="sm"
              :disabled="Boolean(busyKey)"
              @click="decideSingle(card, 'approved')"
            >
              <CheckCircle2 class="h-3.5 w-3.5" />
              确认此卡
            </UiButton>
            <UiButton
              variant="danger"
              size="sm"
              :disabled="Boolean(busyKey)"
              @click="decideSingle(card, 'rejected')"
            >
              <XCircle class="h-3.5 w-3.5" />
              驳回
            </UiButton>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 text-xs">
            <UiButton variant="ghost" size="sm" @click="recordPreference(card, 'adopt_episode')">仅本集采用</UiButton>
            <UiButton variant="ghost" size="sm" @click="recordPreference(card, 'adopt_series')">设为系列偏好</UiButton>
            <UiButton variant="ghost" size="sm" @click="recordPreference(card, 'reject_with_reason')">记为不喜欢</UiButton>
          </div>
        </div>
      </article>
    </div>

    <div class="flex flex-wrap items-center justify-between gap-3 rounded-[16px] border border-line bg-panel px-5 py-3.5">
      <div class="text-sm text-mut">
        <span class="font-medium text-ink">下一步：</span>
        前往分镜与声音页查看或触发 AI 导演分镜。
      </div>
      <UiButton variant="go" size="sm" @click="router.push(`/studio/episodes/${episode.episode_id}/storyboard`)">
        <Sparkles class="h-4 w-4" />
        前往分镜与声音
      </UiButton>
    </div>

    <!-- Uncropped Lightbox -->
    <UiDialog v-model:open="lightboxOpen" :title="lightboxTitle" class="w-[min(92vw,760px)]">
      <div class="flex items-center justify-center rounded-card bg-[#111016] p-2">
        <img :src="lightboxSrc" :alt="lightboxTitle" class="max-h-[72vh] w-auto max-w-full object-contain" />
      </div>
    </UiDialog>
  </div>
</template>

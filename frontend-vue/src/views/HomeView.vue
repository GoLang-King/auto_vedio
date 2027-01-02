<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  ArrowRight,
  ChevronDown,
  ChevronRight,
  Clapperboard,
  FolderOpen,
  Plus,
  Scissors,
  SlidersHorizontal,
  Sparkles,
  X,
} from 'lucide-vue-next'
import { computed, shallowRef, useTemplateRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { EpisodeSummary } from '@/api/schemas'
import EpisodeCover from '@/components/EpisodeCover.vue'
import MediaPickerDrawer from '@/components/MediaPickerDrawer.vue'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import { countApproved } from '@/lib/utils'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'
import { useDraftsStore, type AttachedAsset, type ComposerMode } from '@/stores/drafts'

const router = useRouter()
const queryClient = useQueryClient()
const drafts = useDraftsStore()
const wbStore = useWorkbenchStore()

const textareaRef = useTemplateRef<HTMLTextAreaElement>('composerInput')
const pickerOpen = shallowRef(false)
const optionsOpen = shallowRef(false)
const submitting = shallowRef(false)
const submitError = shallowRef('')
const validationHint = shallowRef('')

const episodesQuery = useQuery({
  queryKey: qk.episodes(),
  queryFn: ({ signal }) => v16Api.listEpisodes(signal),
})

const seriesQuery = useQuery({
  queryKey: qk.series(),
  queryFn: ({ signal }) => v16Api.listSeries(signal),
})

const activeEpisodes = computed(() =>
  (episodesQuery.data.value ?? []).filter((e) => !e.in_trash).slice(0, 6),
)

const seriesList = computed(() => seriesQuery.data.value ?? [])

const placeholder = computed(() => {
  switch (drafts.activeMode) {
    case 'production':
      return '添加参考画面或场景母板，描述你希望生成的镜头构想（提交时将引导至素材创作工作台）…'
    case 'materials':
      return '添加授权本地视频，描述想要的节奏、转场和剪辑方式（提交时将引导至智能剪辑工作台）…'
    default:
      return '写下你的故事，或粘贴一段剧本（至少 8 个字）…'
  }
})

const modes: Array<{ key: ComposerMode; label: string; icon: typeof Clapperboard }> = [
  { key: 'drama', label: '剧本成片', icon: Clapperboard },
  { key: 'production', label: '素材创作', icon: Sparkles },
  { key: 'materials', label: '智能剪辑', icon: Scissors },
]

function selectMode(mode: ComposerMode) {
  validationHint.value = ''
  submitError.value = ''
  drafts.setMode(mode)
}

function goNovelMode() {
  if (drafts.texts.drama.trim()) {
    wbStore.setActiveWorkbench('novel')
    wbStore.patchCurrent({ novelText: drafts.texts.drama.trim() }, true)
  }
  void router.push('/novel')
}

function onAssetsConfirm(payload: { assets: AttachedAsset[] }) {
  for (const a of payload.assets) {
    for (const old of [...drafts.attachments]) {
      if (old.roleTag === a.roleTag || old.id === a.id) drafts.removeAttachment(old.id)
    }
    drafts.addAttachment(a)
  }
  pickerOpen.value = false
}

const pendingEpisode = shallowRef('')
async function finishEpisode(epId: string) {
  pendingEpisode.value = epId
  for (const asset of [...drafts.attachments]) {
    if (!asset.vaultId || !asset.roleTag) throw new Error('请移除无效素材')
    const ep = await v16Api.getEpisode(epId)
    await v16Api.bindAsset(epId, {
      role_tag: asset.roleTag, vault_id: asset.vaultId, expected_version: ep.optimistic_version,
    })
    drafts.removeAttachment(asset.id)
  }
  drafts.clearDramaAfterCreate()
  pendingEpisode.value = ''
  await queryClient.invalidateQueries({ queryKey: qk.episodes() })
  await router.push('/studio/episodes/' + epId + '/review')
}

async function handleStart() {
  validationHint.value = ''
  submitError.value = ''

  if (drafts.activeMode === 'production') {
    if (drafts.texts.production.trim()) {
      wbStore.setActiveWorkbench('production')
      wbStore.patchCurrent({ productionIdea: drafts.texts.production.trim() }, true)
    }
    void router.push('/production')
    return
  }
  if (drafts.activeMode === 'materials') {
    if (drafts.texts.materials.trim()) {
      wbStore.setActiveWorkbench('materials')
      wbStore.patchCurrent({ materialTopic: drafts.texts.materials.trim() }, true)
    }
    void router.push('/materials')
    return
  }

  const text = drafts.texts.drama.trim()
  if (text.length < 8) {
    validationHint.value = '请先写一段至少 8 个字的故事，或点击下方最近项目续做上集。'
    textareaRef.value?.focus()
    return
  }

  if (submitting.value) return
  submitting.value = true
  try {
    if (pendingEpisode.value) return await finishEpisode(pendingEpisode.value)
    const res = await v16Api.proposeEpisode({
      story_text: text,
      series_id: drafts.seriesId || 'xiaren_2d_series',
      title: drafts.title.trim(),
      scene_key: drafts.sceneKey.trim(),
      parent_episode_id: drafts.parentEpisodeId || '',
      target_duration_s: Number(drafts.targetDurationS) || 26,
    })
    const epId = String((res.episode as { episode_id?: string } | undefined)?.episode_id ?? res.episode_id ?? '')
    if (!epId) {
      throw new Error('后端未返回有效的剧集 ID，已保留草稿，请重试。')
    }
    await finishEpisode(epId)
  } catch (err) {
    const msg = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '创建剧集失败'
    submitError.value = pendingEpisode.value ? '剧集已创建，请重试绑定或移除失败素材。' + msg : msg
  } finally {
    submitting.value = false
  }
}

function openEpisode(ep: EpisodeSummary) {
  // Always enter existing episode without creating anything
  const targetStage = ep.has_master_video ? 'timeline' : ep.shot_count > 0 ? 'storyboard' : 'review'
  void router.push(`/studio/episodes/${ep.episode_id}/${targetStage}`)
}

function continueEpisode(ep: EpisodeSummary) {
  drafts.setParentEpisode(ep.episode_id, ep.title, ep.series_id)
  validationHint.value = ''
  submitError.value = ''
  window.scrollTo({ top: 0, behavior: 'smooth' })
  textareaRef.value?.focus()
}

function episodeBadge(ep: EpisodeSummary): string {
  const n = countApproved(ep.approved_cards)
  return n >= 4 ? '已审定' : '待确认'
}
</script>

<template>
  <div class="space-y-8 pb-8">
    <!-- Hero Heading matching StoryVision.html -->
    <h1 class="mt-[3vh] mb-6 text-center text-[clamp(26px,3vw,40px)] font-bold tracking-[0.8px]">
      今天想创作什么？
    </h1>

    <!-- Centered 840px Composer Card -->
    <section class="sv-composer mx-auto w-full max-w-[840px] p-3.5 sm:p-[18px]">
      <!-- Context Tags (Continuation & Attachments cleared independently) -->
      <div
        v-if="drafts.activeMode === 'drama' && (drafts.parentEpisodeId || drafts.attachments.length)"
        class="mb-2.5 flex flex-wrap items-center gap-2 px-1"
      >
        <UiBadge v-if="drafts.parentEpisodeId" tone="accent" class="py-1">
          <span>续做上集 · {{ drafts.parentEpisodeTitle || drafts.parentEpisodeId }}</span>
          <button
            type="button"
            class="ml-1 inline-flex items-center hover:opacity-75"
            aria-label="清除续集关联"
            @click="drafts.clearParentEpisode()"
          >
            <X class="h-3.5 w-3.5" />
          </button>
        </UiBadge>

        <UiBadge v-for="att in drafts.attachments" :key="att.id" tone="neutral" class="py-1">
          <span class="max-w-[180px] truncate">{{ att.name }}</span>
          <button
            type="button"
            class="ml-1 inline-flex items-center hover:text-acc"
            :aria-label="`移除素材 ${att.name}`"
            @click="drafts.removeAttachment(att.id)"
          >
            <X class="h-3.5 w-3.5" />
          </button>
        </UiBadge>

        <button
          v-if="drafts.attachments.length > 1"
          type="button"
          class="text-xs text-mut underline-offset-2 hover:text-acc hover:underline"
          @click="drafts.clearAttachments()"
        >
          清空附件
        </button>
      </div>

      <p v-if="validationHint" role="alert" class="mb-2 px-1 text-sm text-acc">
        {{ validationHint }}
      </p>

      <textarea
        ref="composerInput"
        v-model="drafts.currentText"
        aria-label="创作描述"
        :placeholder="placeholder"
        class="h-[104px] w-full resize-none bg-transparent p-1.5 text-[16px] leading-relaxed text-ink outline-none placeholder:text-mut sm:text-[17px]"
      />

      <!-- Toolbar directly under textarea -->
      <div class="mt-2 flex flex-wrap items-center gap-2 text-sm">
        <UiButton v-if="drafts.activeMode === 'drama'" variant="outline" size="sm" @click="pickerOpen = true" >
          <Plus class="h-4 w-4" />
          素材
        </UiButton>

        <select
          v-if="drafts.activeMode === 'drama'"
          v-model="drafts.aspect"
          aria-label="画幅"
          class="h-8 rounded-control border border-line bg-panel px-2.5 text-xs text-ink outline-none hover:border-acc/50"
        >
          <option value="9:16">9:16</option>
          <option value="16:9">16:9</option>
        </select>

        <select
          v-if="drafts.activeMode === 'drama' && seriesList.length"
          v-model="drafts.seriesId"
          aria-label="系列模板"
          class="h-8 max-w-[200px] truncate rounded-control border border-line bg-panel pl-2.5 pr-7 text-xs text-ink outline-none hover:border-acc/50"
        >
          <option v-for="s in seriesList" :key="s.series_id" :value="s.series_id">
            {{ s.title_zh || s.series_id }}
          </option>
        </select>

        <UiButton
          v-if="drafts.activeMode === 'drama'"
          variant="outline"
          size="sm"
          @click="optionsOpen = !optionsOpen"
        >
          <SlidersHorizontal class="h-3.5 w-3.5" />
          选项
          <ChevronDown :class="['h-3.5 w-3.5 transition-transform', optionsOpen ? 'rotate-180' : '']" />
        </UiButton>

        <div class="hidden flex-1 sm:block" />

        <UiButton
          variant="go"
          class="w-full sm:w-auto"
          :disabled="submitting"
          @click="handleStart"
        >
          {{ submitting ? '处理中…' : pendingEpisode && drafts.activeMode === 'drama' ? '继续绑定' : drafts.activeMode === 'drama' ? '开始创作' : '前往对应工作台' }}
          <ArrowRight class="h-4 w-4" />
        </UiButton>
      </div>

      <!-- Collapsible Advanced Drama Options (only backend-supported params) -->
      <div
        v-if="drafts.activeMode === 'drama' && optionsOpen"
        class="mt-3 grid gap-3 border-t border-line pt-3 text-sm sm:grid-cols-3"
      >
        <label class="space-y-1">
          <span class="text-xs text-mut">剧集标题（可选）</span>
          <input
            v-model="drafts.title"
            type="text"
            placeholder="留空由系统提取"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-acc"
          />
        </label>
        <label class="space-y-1">
          <span class="text-xs text-mut">场景键（可选）</span>
          <input
            v-model="drafts.sceneKey"
            type="text"
            placeholder="例如：bbq_night / 留空自动"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-acc"
          />
        </label>
        <label class="space-y-1">
          <span class="text-xs text-mut">目标时长（8–90 秒）</span>
          <input
            v-model.number="drafts.targetDurationS"
            type="number"
            min="8"
            max="90"
            class="w-full rounded-control border border-line bg-bg px-3 py-1.5 text-sm outline-none focus:border-acc"
          />
        </label>
      </div>

      <!-- Real Error Banner (keeps draft intact) -->
      <UiAlertBanner
        v-if="submitError"
        tone="danger"
        title="创作请求未完成（已保留你的草稿）"
        :message="submitError"
        class="mt-3"
      >
        <template #actions>
          <UiButton variant="outline" size="sm" @click="handleStart">重试提交</UiButton>
          <UiButton variant="ghost" size="sm" @click="router.push('/settings')">查看服务诊断</UiButton>
        </template>
      </UiAlertBanner>
    </section>

    <!-- 3 Mode Buttons Directly Below Composer (matching StoryVision.html) -->
    <div class="space-y-2.5">
      <div class="flex flex-wrap items-center justify-center gap-2 text-mut">
        <button
          v-for="m in modes"
          :key="m.key"
          type="button"
          :class="[
            'inline-flex items-center gap-2 whitespace-nowrap rounded-control px-3.5 py-2 text-sm transition-colors',
            drafts.activeMode === m.key ? 'bg-wash text-acc font-medium' : 'hover:bg-wash hover:text-acc',
          ]"
          @click="selectMode(m.key)"
        >
          <component :is="m.icon" class="hidden h-4 w-4 sm:inline-block" />
          <span>{{ m.label }}</span>
        </button>
      </div>

      <!-- Drama sub-switch: 短剧 (default) / 长篇小说 -->
      <div v-if="drafts.activeMode === 'drama'" class="flex items-center justify-center gap-2 text-xs">
        <span class="rounded-full bg-wash px-3 py-1 font-medium text-acc">短剧（默认）</span>
        <button
          type="button"
          class="rounded-full border border-line px-3 py-1 text-mut transition-colors hover:border-acc/50 hover:text-acc"
          @click="goNovelMode"
        >
          长篇小说 ↗
        </button>
      </div>
      <p v-else class="text-center text-xs text-mut">
        {{
          drafts.activeMode === 'production'
            ? '当前由旧版 /production 工作台承接；点击“前往对应工作台”查看跨端口说明与能力状态。'
            : '当前由旧版 /materials 工作台承接；点击“前往对应工作台”查看跨端口说明与能力状态。'
        }}
      </p>
    </div>

    <!-- Recent Projects Grid -->
    <section class="space-y-4 pt-2">
      <div class="flex items-center gap-3">
        <h2 class="text-[21px] font-semibold">最近项目</h2>
        <div class="flex-1" />
        <button
          type="button"
          class="inline-flex items-center gap-1 whitespace-nowrap rounded-control px-2.5 py-1 text-sm text-mut transition-colors hover:bg-wash hover:text-acc"
          @click="router.push('/projects')"
        >
          查看全部
          <ChevronRight class="h-4 w-4" />
        </button>
      </div>

      <div v-if="episodesQuery.isLoading.value" class="grid gap-5 min-[651px]:grid-cols-2 min-[901px]:grid-cols-3">
        <div v-for="i in 3" :key="i" class="space-y-3">
          <div class="aspect-[1.89] animate-pulse rounded-card bg-panel" />
          <div class="h-4 w-2/3 animate-pulse rounded bg-panel" />
        </div>
      </div>

      <UiAlertBanner
        v-else-if="episodesQuery.isError.value"
        tone="danger"
        title="无法读取最近项目"
        :message="episodesQuery.error.value?.message || '后端服务暂不可达'"
      >
        <template #actions>
          <UiButton variant="outline" size="sm" @click="episodesQuery.refetch()">重新加载</UiButton>
        </template>
      </UiAlertBanner>

      <UiEmptyState
        v-else-if="!activeEpisodes.length"
        title="还没有剧集项目"
        description="在上方写下第一段故事并点击「开始创作」，即可进入四卡审定。"
        :icon="FolderOpen"
      />

      <div v-else class="grid gap-5 min-[651px]:grid-cols-2 min-[901px]:grid-cols-3">
        <div
          v-for="ep in activeEpisodes"
          :key="ep.episode_id"
          class="sv-card group flex flex-col text-left"
        >
          <button
            type="button"
            class="w-full text-left focus-visible:outline-none"
            @click="openEpisode(ep)"
          >
            <EpisodeCover
              :episode-id="ep.episode_id"
              :master-video-url="ep.master_video_url"
              :badge-text="episodeBadge(ep)"
            />
            <b class="mt-3 block truncate text-[17px] font-semibold group-hover:text-acc">
              {{ ep.title || ep.episode_id }}
            </b>
          </button>
          <div class="mt-1 flex items-center justify-between gap-2 text-[13px] text-mut">
            <span class="truncate">
              {{ ep.style_route === 'xiaren_2d' ? '二维动画' : ep.style_route }} · 已确认 {{ ep.approved_cards || '0/4' }}
            </span>
            <button
              type="button"
              class="shrink-0 whitespace-nowrap rounded-md px-2 py-0.5 text-xs text-acc transition-colors hover:bg-wash"
              @click="continueEpisode(ep)"
            >
              续做上集
            </button>
          </div>
        </div>
      </div>
    </section>

    <MediaPickerDrawer
      v-model:open="pickerOpen"
      mode-label="首页创作草稿"
      @confirm="onAssetsConfirm"
    />
  </div>
</template>

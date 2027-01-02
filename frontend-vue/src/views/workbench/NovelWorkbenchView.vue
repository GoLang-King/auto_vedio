<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Save, Sparkles, Users } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import EditorLayout from '@/features/editor/EditorLayout.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

const store = useWorkbenchStore()
const session = useWorkbenchSession()
const queryClient = useQueryClient()

const busy = shallowRef(false)
const opError = shallowRef('')
const opInfo = shallowRef('')

store.setActiveWorkbench('novel')

const directorModelQuery = useQuery({
  queryKey: qk.v15DirectorModel(),
  queryFn: ({ signal }) => workbenchApi.getV15DirectorModel(signal),
})

const v12Plan = shallowRef<Record<string, unknown> | null>(null)

const bible = computed(() => {
  const layers = (store.current.promptTimeline?.state?.layers ?? {}) as Record<string, Record<string, Array<Record<string, unknown>>>>
  return layers['4_character_scene_bible'] ?? {}
})

const modelConfigured = computed(() => Boolean(directorModelQuery.data.value?.opencode_key_configured))

async function saveDraftProject() {
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const pid = await session.ensureProject(store.current.projectTitle || '未命名小说项目')
    store.patchCurrent({ saveLabel: '标题已同步，正文仅保存在本机' })
    opInfo.value = `仅同步项目标题，正文请在本机保留备份。项目 ${pid}（未触发模型推理）。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '保存失败'
  } finally {
    busy.value = false
  }
}

async function runDirector() {
  const story = store.current.novelText.trim()
  if (!story) {
    opError.value = '请先输入小说正文再触发导演规划。'
    return
  }
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const pid = await session.ensureProject(store.current.projectTitle || '原创小说短片')
    const refs = await workbenchApi.getReferences(pid)
    const styleMap: Record<string, string> = {
      realistic_cinema: 'drama',
      anime_2d: 'animation',
      landscape_cinema: 'documentary',
      art_house_film: 'noir',
    }
    const job = await workbenchApi.runDirector(pid, {
      story,
      title: store.current.projectTitle,
      brief: store.current.directorBrief,
      style: styleMap[store.current.styleRoute] || store.current.styleRoute,
      target_duration_s: store.current.durationS,
      aspect: store.current.aspect,
      references: refs.references || [],
    })
    const res = await session.waitJob(job, 'AI 导演分镜规划')
    const tl = res?.timeline as typeof store.current.promptTimeline
    if (tl) {
      store.patchCurrent({ promptTimeline: tl, selectedShotId: tl.state.shots[0]?.shot_id || '' })
      store.bottomExpanded = true
      await queryClient.invalidateQueries({ queryKey: qk.wbPrompt(pid) })
      opInfo.value = `已完成导演规划：${tl.state.shots.length} 个镜头。`
    }
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '导演规划失败（草稿已保留）'
  } finally {
    busy.value = false
  }
}

async function runV12Director() {
  const story = store.current.novelText.trim()
  if (!story) {
    opError.value = '请先输入小说正文。'
    return
  }
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const pid = await session.ensureProject(store.current.projectTitle || '原创影视短片')
    const res = await workbenchApi.runV12DirectorPlan({
      project_id: pid,
      title: store.current.projectTitle || '原创影视短片',
      story_or_concept: story,
      style: store.current.styleRoute,
      target_duration_s: Math.max(12, store.current.durationS),
      reference_template_id: store.current.refTemplateId || null,
      use_llm: true,
    })
    v12Plan.value = res.director_plan
    store.patchCurrent({
      promptTimeline: res.prompt_timeline,
      selectedShotId: res.prompt_timeline.state.shots[0]?.shot_id || '',
    })
    store.bottomExpanded = true
    opInfo.value = `V12 11角色导演完成：${res.prompt_timeline.state.shots.length} 个镜头。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : 'V12 导演规划失败（草稿已保留）'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <EditorLayout>
    <div class="mx-auto max-w-4xl space-y-5">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h1 class="text-xl font-bold">长篇小说工作台</h1>
          <p class="text-xs text-mut">正文与片名优先 · 导演分析、角色场景、11 角色 V12 规划均保留真实接口。</p>
        </div>
        <UiBadge :tone="modelConfigured ? 'ok' : 'warn'">
          {{ modelConfigured ? '导演密钥已配置' : '导演密钥未配置（可先保存草稿）' }}
        </UiBadge>
      </div>

      <UiAlertBanner v-if="opError" tone="danger" title="操作未完成（草稿已保留）" :message="opError" />
      <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

      <section class="sv-composer space-y-3 p-4">
        <label class="block space-y-1 text-xs">
          <span class="text-mut">片名</span>
          <input
            :value="store.current.projectTitle"
            type="text"
            aria-label="小说片名"
            placeholder="输入片名"
            class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink outline-none focus:border-acc"
            @input="store.patchCurrent({ projectTitle: ($event.target as HTMLInputElement).value }, true)"
          />
        </label>

        <label class="block space-y-1 text-xs">
          <span class="text-mut">小说正文 / 故事大纲</span>
          <textarea
            :value="store.current.novelText"
            rows="7"
            aria-label="小说正文"
            placeholder="粘贴或编写小说全文，触发导演分析后将提取人物、场景与因果分镜…"
            class="w-full resize-y rounded-control border border-line bg-bg p-3 text-sm leading-relaxed text-ink outline-none focus:border-acc"
            @input="store.patchCurrent({ novelText: ($event.target as HTMLTextAreaElement).value }, true)"
          />
        </label>

        <label class="block space-y-1 text-xs">
          <span class="text-mut">导演要求（可选）</span>
          <input
            :value="store.current.directorBrief"
            type="text"
            aria-label="导演要求"
            placeholder="镜头数量、景别、情绪节奏、连续性要求"
            class="w-full rounded-control border border-line bg-bg px-3 py-2 text-xs text-ink outline-none focus:border-acc"
            @input="store.patchCurrent({ directorBrief: ($event.target as HTMLInputElement).value }, true)"
          />
        </label>

        <div class="flex flex-wrap items-center gap-2 pt-1">
          <UiButton variant="outline" size="sm" :disabled="busy" @click="saveDraftProject">
            <Save class="h-3.5 w-3.5" />
            保存项目
          </UiButton>
          <UiButton variant="go" size="sm" :disabled="busy" @click="runDirector">
            <Sparkles class="h-3.5 w-3.5" />
            开始 AI 导演分镜规划
          </UiButton>
          <UiButton variant="subtle" size="sm" :disabled="busy" @click="runV12Director">
            11 角色导演全流程 (V12)
          </UiButton>
        </div>
      </section>

      <!-- Monitor -->
      <section v-if="store.current.previewUrl" class="rounded-[16px] border border-line bg-[#0d0c12] p-3">
        <video :src="store.current.previewUrl" controls class="max-h-96 w-full object-contain" />
      </section>

      <!-- Cast / Scene Bible -->
      <section class="grid gap-3 md:grid-cols-3">
        <div
          v-for="[pool, label] in ([['characters', '角色'], ['scenes', '场景'], ['props', '道具']] as const)"
          :key="pool"
          class="space-y-2 rounded-[16px] border border-line bg-panel p-4 text-xs"
        >
          <div class="flex items-center gap-1.5 font-semibold text-ink">
            <Users class="h-3.5 w-3.5 text-acc" />
            <span>{{ label }} ({{ bible[pool]?.length ?? 0 }})</span>
          </div>
          <p v-if="!(bible[pool]?.length)" class="text-mut">暂无规划结果，完成导演分析后显示。</p>
          <div v-for="item in bible[pool] || []" :key="String(item.id)" class="rounded-control border border-line bg-bg p-2">
            <p class="font-medium">{{ item.id }} · {{ item.name }}</p>
            <p v-if="item.description || item.appearance" class="mt-0.5 line-clamp-2 text-[11px] text-mut">
              {{ item.description || item.appearance }}
            </p>
          </div>
        </div>
      </section>

      <pre v-if="v12Plan" class="max-h-48 overflow-auto rounded-card border border-line bg-panel p-3 text-xs text-mut">{{ JSON.stringify(v12Plan, null, 2) }}</pre>
    </div>
  </EditorLayout>
</template>

<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Save, Sparkles } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import EditorLayout from '@/features/editor/EditorLayout.vue'
import EnvironmentScenePanel from '@/features/references/EnvironmentScenePanel.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

const store = useWorkbenchStore()
const session = useWorkbenchSession()
const queryClient = useQueryClient()

const busy = shallowRef(false)
const opError = shallowRef('')
const opInfo = shallowRef('')

store.setActiveWorkbench('production')

const pid = computed(() => store.current.activeProjectId)

const assetsQuery = useQuery({
  queryKey: computed(() => qk.wbAssets(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.listAssets(pid.value, signal),
  enabled: computed(() => Boolean(pid.value)),
})

const refsQuery = useQuery({
  queryKey: computed(() => qk.wbReferences(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.getReferences(pid.value, signal),
  enabled: computed(() => Boolean(pid.value)),
})

const assets = computed<WorkbenchAsset[]>(() => assetsQuery.data.value ?? [])
const refs = computed(() => refsQuery.data.value?.references ?? [])

const bibleScenes = computed(() => {
  const layers = (store.current.promptTimeline?.state?.layers ?? {}) as Record<string, Record<string, Array<Record<string, unknown>>>>
  return layers['4_character_scene_bible']?.scenes ?? []
})

async function saveIdea() {
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const id = await session.ensureProject(store.current.projectTitle || '未命名素材创作')
    store.patchCurrent({ saveLabel: '标题已同步，正文仅保存在本机' })
    opInfo.value = `仅同步项目标题，正文请在本机保留备份。项目 ${id}。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '保存失败'
  } finally {
    busy.value = false
  }
}

async function runDirector() {
  const idea = store.current.productionIdea.trim()
  if (!idea) {
    opError.value = '请先输入创作构想。'
    return
  }
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    const id = await session.ensureProject(store.current.projectTitle || '素材创作项目')
    const job = await workbenchApi.runDirector(id, {
      story: idea,
      title: store.current.projectTitle,
      brief: store.current.directorBrief,
      style: store.current.styleRoute,
      target_duration_s: store.current.durationS,
      aspect: store.current.aspect,
      references: refs.value,
    })
    const res = await session.waitJob(job, '素材创作导演分镜')
    const tl = res?.timeline as typeof store.current.promptTimeline
    if (tl) {
      store.patchCurrent({ promptTimeline: tl, selectedShotId: tl.state.shots[0]?.shot_id || '' })
      store.bottomExpanded = true
      await queryClient.invalidateQueries({ queryKey: qk.wbPrompt(id) })
      opInfo.value = `已完成 ${tl.state.shots.length} 镜规划。`
    }
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '导演规划失败（草稿已保留）'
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
          <h1 class="text-xl font-bold">素材创作工作台</h1>
          <p class="text-xs text-mut">区分生产素材与视觉参考；请在左侧上传参考图/场景母板并勾选继承维度。</p>
        </div>
        <div class="flex gap-1.5">
          <UiBadge tone="neutral">已选素材 {{ assets.length }}</UiBadge>
          <UiBadge tone="accent">视觉参考 {{ refs.length }}</UiBadge>
        </div>
      </div>

      <UiAlertBanner v-if="opError" tone="danger" title="操作未完成（草稿已保留）" :message="opError" />
      <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

      <section class="sv-composer space-y-3 p-4">
        <label class="block space-y-1 text-xs">
          <span class="text-mut">项目标题</span>
          <input
            :value="store.current.projectTitle"
            type="text"
            aria-label="素材创作标题"
            placeholder="输入项目标题"
            class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink outline-none focus:border-acc"
            @input="store.patchCurrent({ projectTitle: ($event.target as HTMLInputElement).value }, true)"
          />
        </label>

        <label class="block space-y-1 text-xs">
          <span class="text-mut">创作构想</span>
          <textarea
            :value="store.current.productionIdea"
            rows="6"
            aria-label="素材创作构想"
            placeholder="结合已选参考图与环境母板，描述镜头动作、运镜、情绪与光线…"
            class="w-full resize-y rounded-control border border-line bg-bg p-3 text-sm leading-relaxed text-ink outline-none focus:border-acc"
            @input="store.patchCurrent({ productionIdea: ($event.target as HTMLTextAreaElement).value }, true)"
          />
        </label>

        <div class="flex flex-wrap items-center gap-2 pt-1">
          <UiButton variant="outline" size="sm" @click="store.leftTab = 'assets'; store.leftCollapsed = false">
            打开素材面板
          </UiButton>
          <UiButton variant="outline" size="sm" @click="store.leftTab = 'references'; store.leftCollapsed = false">
            继承维度设置
          </UiButton>
          <UiButton variant="outline" size="sm" :disabled="busy" @click="saveIdea">
            <Save class="h-3.5 w-3.5" />
            保存构想
          </UiButton>
          <UiButton variant="go" size="sm" :disabled="busy" @click="runDirector">
            <Sparkles class="h-3.5 w-3.5" />
            开始 AI 导演分镜
          </UiButton>
        </div>
      </section>

      <section v-if="store.current.previewUrl" class="rounded-[16px] border border-line bg-[#0d0c12] p-3">
        <video :src="store.current.previewUrl" controls class="max-h-96 w-full object-contain" />
      </section>

      <!-- Environment Scene Motherboards -->
      <section v-if="pid" class="space-y-3">
        <EnvironmentScenePanel
          v-if="!bibleScenes.length"
          :project-id="pid"
          scene-id="S01"
          scene-name="默认场景母板 (S01)"
          :assets="assets"
        />
        <EnvironmentScenePanel
          v-for="sc in bibleScenes"
          :key="String(sc.id)"
          :project-id="pid"
          :scene-id="String(sc.id)"
          :scene-name="String(sc.name || sc.id)"
          :assets="assets"
        />
      </section>
    </div>
  </EditorLayout>
</template>

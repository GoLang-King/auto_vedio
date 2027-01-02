<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Save, Trash2 } from 'lucide-vue-next'
import { computed, ref, shallowRef } from 'vue'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type ReferenceEntry } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'

const { projectId } = defineProps<{
  projectId: string
}>()

const queryClient = useQueryClient()
const dimensions = ref<string[]>(['color', 'rhythm'])
const activeReportId = shallowRef('')
const reportNotes = shallowRef('')
const opError = shallowRef('')
const opInfo = shallowRef('')

const allDims = [
  ['camera', '摄影语言'],
  ['composition', '构图'],
  ['style', '画风'],
  ['lighting', '光线'],
  ['color', '色彩'],
  ['rhythm', '节奏'],
  ['motion', '运镜'],
  ['character', '人物造型'],
] as const

const refsQuery = useQuery({
  queryKey: computed(() => qk.wbReferences(projectId)),
  queryFn: ({ signal }) => workbenchApi.getReferences(projectId, signal),
  enabled: computed(() => Boolean(projectId)),
})

const refs = computed<ReferenceEntry[]>(() => refsQuery.data.value?.references ?? [])

function toggleDim(d: string) {
  dimensions.value = dimensions.value.includes(d)
    ? dimensions.value.filter((x) => x !== d)
    : [...dimensions.value, d]
}

async function removeRef(id: string) {
  if (!projectId) return
  opError.value = ''
  try {
    await workbenchApi.putReferences(projectId, refs.value.filter((r) => r.id !== id))
    await queryClient.invalidateQueries({ queryKey: qk.wbReferences(projectId) })
    opInfo.value = `已移除参考 ${id}`
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '移除失败'
  }
}

async function viewReport(id: string) {
  opError.value = ''
  try {
    const detail = await workbenchApi.getReferenceDetail(id)
    activeReportId.value = id
    reportNotes.value = String((detail.analysis as Record<string, unknown> | undefined)?.notes ?? '')
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '读取参考报告失败'
  }
}

async function saveNotes() {
  if (!projectId || !activeReportId.value) return
  opError.value = ''
  try {
    await workbenchApi.putReferenceReport(projectId, activeReportId.value, reportNotes.value)
    opInfo.value = `已保存参考 ${activeReportId.value} 修订说明。`
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '保存失败'
  }
}
</script>

<template>
  <div class="space-y-3 text-xs">
    <div class="space-y-1.5 rounded-card border border-line bg-bg p-3">
      <p class="font-medium text-ink">继承维度（仅继承勾选项，不自动加入剪辑）</p>
      <div class="flex flex-wrap gap-2">
        <label v-for="[v, l] in allDims" :key="v" class="inline-flex cursor-pointer items-center gap-1">
          <input type="checkbox" :checked="dimensions.includes(v)" class="accent-[var(--acc)]" @change="toggleDim(v)" />
          <span>{{ l }}</span>
        </label>
      </div>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <p v-if="opInfo" class="text-[11px] text-[var(--ok)]">{{ opInfo }}</p>

    <p v-if="!projectId" class="rounded-card border border-dashed border-line p-4 text-center text-mut">
      请先保存或打开项目后再管理视觉参考。
    </p>
    <p v-else-if="!refs.length" class="rounded-card border border-dashed border-line p-4 text-center text-mut">
      当前项目暂无绑定的视觉参考。
    </p>
    <div v-else class="space-y-2.5">
      <div v-for="r in refs" :key="r.id" class="space-y-2 rounded-card border border-line bg-bg p-2.5">
        <div class="flex items-center justify-between gap-2">
          <span class="truncate font-medium">{{ r.id }} · {{ (r.dimensions || []).join('/') }}</span>
          <UiButton variant="ghost" size="icon" aria-label="移除参考" @click="removeRef(r.id)">
            <Trash2 class="h-3.5 w-3.5" />
          </UiButton>
        </div>
        <video :src="`/api/references/${encodeURIComponent(r.id)}/video`" controls preload="metadata" class="max-h-36 w-full rounded bg-black" />
        <UiButton variant="outline" size="sm" @click="viewReport(r.id)">查看 / 修订报告</UiButton>
      </div>
    </div>

    <div v-if="activeReportId" class="space-y-2 rounded-card border border-line bg-panel p-3">
      <p class="font-medium">参考分析修订：{{ activeReportId }}</p>
      <textarea
        v-model="reportNotes"
        rows="3"
        aria-label="参考分析补充"
        placeholder="补充分析说明"
        class="w-full rounded-control border border-line bg-bg p-2 text-xs text-ink"
      />
      <UiButton variant="subtle" size="sm" @click="saveNotes">
        <Save class="h-3 w-3" />
        保存分析修订
      </UiButton>
    </div>
  </div>
</template>

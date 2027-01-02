<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { Film, Play, Scissors, Sparkles } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type SourceSegment, type WorkbenchAsset } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import EditorLayout from '@/features/editor/EditorLayout.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

const store = useWorkbenchStore()
const session = useWorkbenchSession()


const busy = shallowRef(false)
const opError = shallowRef('')
const opInfo = shallowRef('')
const sampleSeg = shallowRef<SourceSegment | null>(null)

store.setActiveWorkbench('materials')

const pid = computed(() => store.current.activeProjectId)

const assetsQuery = useQuery({
  queryKey: computed(() => qk.wbAssets(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.listAssets(pid.value, signal),
  enabled: computed(() => Boolean(pid.value)),
})

const sourceAssets = computed<WorkbenchAsset[]>(() =>
  (assetsQuery.data.value ?? []).filter(
    (a) => (a.kind === 'video' || a.kind === 'image') && a.bindings.some((b) => b.purpose === 'source'),
  ),
)

const sourceVideoIds = computed(() =>
  sourceAssets.value.filter((a) => a.kind === 'video').map((a) => a.id),
)

const monitorUrl = computed(() => {
  if (sampleSeg.value?.url) {
    return `${sampleSeg.value.url}#t=${sampleSeg.value.start},${sampleSeg.value.end}`
  }
  return store.current.previewUrl || sourceAssets.value[0]?.url || ''
})

async function runAnalyze() {
  opError.value = ''
  opInfo.value = ''
  if (!sourceVideoIds.value.length) {
    opError.value = '请先上传或采用至少一段视频（用途设为「直接剪辑素材」），参考图不能作为剪辑源。'
    return
  }
  busy.value = true
  try {
    const id = await session.ensureProject(store.current.materialTopic || '智能剪辑项目')
    const job = await workbenchApi.sourceAnalysis(id, {
      asset_ids: sourceVideoIds.value,
      topic: store.current.materialTopic || '剪辑片段',
      subtitle_text: store.current.subtitleText,
    })
    const res = await session.waitJob(job, '分析镜头切点与候选片段')
    const segs = (res?.segments as SourceSegment[] | undefined) ?? []
    store.patchCurrent({
      segments: segs,
      pickedSegmentIds: segs.map((s) => s.id),
    })
    sampleSeg.value = null
    opInfo.value = `已分析出 ${segs.length} 个候选片段，勾选后可编排至时间轴。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '片段分析失败'
  } finally {
    busy.value = false
  }
}

function toggleSeg(id: string) {
  const cur = store.current.pickedSegmentIds
  store.patchCurrent({
    pickedSegmentIds: cur.includes(id) ? cur.filter((x) => x !== id) : [...cur, id],
  })
}

async function applyToTimeline() {
  opError.value = ''
  opInfo.value = ''
  if (!sourceAssets.value.length) {
    opError.value = '请先上传并采用至少一段直接剪辑素材。'
    return
  }
  const hasAnalysis = store.current.segments.length > 0
  if (hasAnalysis && !store.current.pickedSegmentIds.length) {
    opError.value = '请至少勾选 1 个候选片段后再编排时间轴。'
    return
  }
  busy.value = true
  try {
    const id = await session.ensureProject(store.current.materialTopic || '智能剪辑项目')
    const picked = store.current.segments.filter((s) => store.current.pickedSegmentIds.includes(s.id))
    const owner = store.current
    const tl = await workbenchApi.editSources(id, {
      topic: store.current.materialTopic || '授权视频剪辑',
      asset_ids: sourceAssets.value.map((a) => a.id),
      explicit_selection: hasAnalysis,
      segments: picked.map((x) => ({ asset_id: x.asset_id, start_s: x.start, end_s: x.end })),
    })
    if (store.current !== owner) return
    const editState = await workbenchApi.getEdit(id)
    if (store.current !== owner) return
    store.patchCurrent({ editState, promptTimeline: tl, selectedShotId: tl.state.shots[0]?.shot_id || '' })
    store.bottomExpanded = true
    store.markSaved('已编排至时间轴')
    opInfo.value = `已将 ${tl.state.shots.length} 个真实片段加入底部时间轴。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '编排时间轴失败'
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
          <h1 class="text-xl font-bold">智能剪辑工作台</h1>
          <p class="text-xs text-mut">先选本地视频或已采用剪辑素材，再分析切点并编排至时间轴。不可把参考图当作剪辑源。</p>
        </div>
        <UiBadge tone="accent">已采用剪辑源 {{ sourceAssets.length }}</UiBadge>
      </div>

      <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
      <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

      <div class="grid gap-4 md:grid-cols-2">
        <section class="sv-composer space-y-3 p-4">
          <label class="block space-y-1 text-xs">
            <span class="text-mut">剪辑主题</span>
            <input
              :value="store.current.materialTopic"
              type="text"
              aria-label="剪辑主题"
              placeholder="例如：校园混剪 / 测试片段拼接"
              class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink outline-none focus:border-acc"
              @input="store.patchCurrent({ materialTopic: ($event.target as HTMLInputElement).value }, true)"
            />
          </label>
          <label class="block space-y-1 text-xs">
            <span class="text-mut">源字幕（可选 SRT / VTT）</span>
            <textarea
              :value="store.current.subtitleText"
              rows="2"
              aria-label="源字幕"
              placeholder="粘贴字幕辅助切点分析"
              class="w-full rounded-control border border-line bg-bg p-2 text-xs text-ink outline-none focus:border-acc"
              @input="store.patchCurrent({ subtitleText: ($event.target as HTMLTextAreaElement).value }, true)"
            />
          </label>
        </section>

        <!-- Monitor -->
        <section class="flex flex-col justify-between gap-3 rounded-[18px] border border-line bg-[#0d0c12] p-3">
          <div class="flex items-center justify-between text-xs text-mut">
            <span class="flex items-center gap-1.5"><Film class="h-3.5 w-3.5 text-acc" />监视器预览</span>
            <span v-if="sampleSeg">{{ sampleSeg.start }}s – {{ sampleSeg.end }}s</span>
          </div>
          <video
            v-if="monitorUrl"
            :key="monitorUrl"
            :src="monitorUrl"
            controls
            preload="metadata"
            class="max-h-72 w-full rounded bg-black object-contain"
          />
          <p v-else class="py-16 text-center text-xs text-mut">上传或采用视频后在此实时预览</p>
        </section>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        <UiButton variant="outline" :disabled="busy || !sourceVideoIds.length" @click="runAnalyze">
          <Sparkles class="h-4 w-4" />
          分析镜头切点与候选片段
        </UiButton>
        <UiButton variant="go" :disabled="busy || !sourceAssets.length" @click="applyToTimeline">
          <Scissors class="h-4 w-4" />
          将已采用素材编排至时间轴
        </UiButton>
      </div>

      <!-- Candidate Segments -->
      <section v-if="store.current.segments.length" class="space-y-2.5 rounded-[16px] border border-line bg-panel p-4 text-xs">
        <div class="flex items-center justify-between">
          <h2 class="font-semibold">候选片段 ({{ store.current.pickedSegmentIds.length }} / {{ store.current.segments.length }})</h2>
        </div>
        <div class="max-h-60 space-y-1.5 overflow-y-auto">
          <div
            v-for="seg in store.current.segments"
            :key="seg.id"
            class="flex items-center justify-between gap-2 rounded-control border border-line bg-bg px-3 py-2"
          >
            <label class="flex min-w-0 flex-1 cursor-pointer items-center gap-2">
              <input
                type="checkbox"
                :checked="store.current.pickedSegmentIds.includes(seg.id)"
                class="accent-[var(--acc)]"
                @change="toggleSeg(seg.id)"
              />
              <span class="truncate">{{ seg.name }} · {{ seg.start }}–{{ seg.end }}s · {{ seg.preview_text || seg.text || '切点片段' }}</span>
            </label>
            <UiButton v-if="seg.url" variant="outline" size="sm" @click="sampleSeg = seg">
              <Play class="h-3 w-3" />预览该段
            </UiButton>
          </div>
        </div>
      </section>
    </div>
  </EditorLayout>
</template>

<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { ArrowLeft, ArrowRight, ChevronDown, ChevronUp, Save } from 'lucide-vue-next'
import { computed, ref, shallowRef, watch } from 'vue'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchEditState } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

const store = useWorkbenchStore()
const queryClient = useQueryClient()

const pid = computed(() => store.current.activeProjectId)
const shots = computed(() => store.current.promptTimeline?.state?.shots ?? [])
const hasData = computed(() => shots.value.length > 0 || (store.current.editState?.clips?.length ?? 0) > 0)

const order = ref<string[]>([])
const trims = ref<Record<string, { in_s: number; out_s: number }>>({})
const saving = shallowRef(false)
const errText = shallowRef('')
const infoText = shallowRef('')

const takesQuery = useQuery({
  queryKey: computed(() => qk.wbTakes(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.getTakes(pid.value, signal),
  enabled: computed(() => Boolean(pid.value) && hasData.value),
})

const clips = ref<Record<string, { shot_id: string; take_id: string }>>({})
watch([pid, shots, () => store.current.editState], () => {
  const saved = store.current.editState?.clips
  const list = saved?.length ? saved : shots.value.map(s => ({
    shot_id: s.shot_id, take_id: '', in_s: 0, out_s: s.duration_s,
  }))
  trims.value = {}
  clips.value = {}
  order.value = list.map((clip, index) => {
    const id = String(index)
    clips.value[id] = clip
    trims.value[id] = { in_s: clip.in_s, out_s: clip.out_s ??
      shots.value.find(s => s.shot_id === clip.shot_id)?.duration_s ?? 0 }
    return id
  })
  store.bottomExpanded = Boolean(list.length)
  errText.value = infoText.value = ''
}, { immediate: true })

function move(idx: number, delta: number) {
  const next = [...order.value]
  const j = idx + delta
  if (j < 0 || j >= next.length) return
  ;[next[idx], next[j]] = [next[j], next[idx]]
  order.value = next
}

async function saveEdit() {
  if (!pid.value || !order.value.length) return
  saving.value = true
  errText.value = ''
  infoText.value = ''
  try {
    const sel = takesQuery.data.value?.selection ?? {}
    const owner = store.current
    const payload: WorkbenchEditState = {
      ...owner.editState,
      clips: order.value.map(id => {
        const clip = clips.value[id]
        const take_id = clip.take_id || sel[clip.shot_id + ':video']
        const { in_s, out_s } = trims.value[id]
        if (!take_id) throw new Error('请先选定视频版本')
        if (!Number.isFinite(in_s) || !Number.isFinite(out_s) || in_s < 0 || out_s <= in_s)
          throw new Error('请检查片段入点与出点')
        return { ...clip, take_id, in_s, out_s }
      }),
      aspect: store.current.aspect,
    }
    const saved = await workbenchApi.putEdit(pid.value, payload)
    if (store.current !== owner) return
    store.patchCurrent({ editState: saved })
    store.markSaved('时间线已保存')
    await queryClient.invalidateQueries({ queryKey: qk.wbEdit(pid.value) })
    infoText.value = '镜头顺序与入出点已保存。'
  } catch (err) {
    errText.value = err instanceof Error ? err.message : '保存时间线失败'
  } finally {
    saving.value = false
  }
}

function selectShot(id: string) {
  store.selectEntity({ kind: 'shot', id })
  const sel = takesQuery.data.value?.selection ?? {}
  const videoTakeId = sel[`${id}:video`]
  if (videoTakeId) {
    const take = (takesQuery.data.value?.takes ?? []).find((t) => t.take_id === videoTakeId)
    if (take?.url) store.patchCurrent({ previewUrl: take.url })
  }
}
</script>

<template>
  <!-- Collapsed slim bar when no real timeline data exists (never shows fake tracks) -->
  <section aria-label="底部时间线区域" class="shrink-0 border-t border-line bg-panel">
    <div class="flex items-center justify-between gap-2 px-3.5 py-2 text-xs">
      <div class="flex items-center gap-2">
        <b class="text-ink">时间线</b>
        <span class="text-mut">
          {{ hasData ? `${order.length} 个真实镜头/片段` : '暂无真实剪辑数据（已自动收起）' }}
        </span>
      </div>
      <div class="flex items-center gap-2">
        <UiButton v-if="hasData && store.bottomExpanded" variant="outline" size="sm" :disabled="saving" @click="saveEdit">
          <Save class="h-3 w-3" />
          保存时间线
        </UiButton>
        <button
          v-if="hasData"
          type="button"
          class="inline-flex items-center gap-1 rounded px-2 py-1 text-mut hover:bg-wash hover:text-acc"
          @click="store.bottomExpanded = !store.bottomExpanded"
        >
          <span>{{ store.bottomExpanded ? '收起' : '展开' }}</span>
          <ChevronDown v-if="store.bottomExpanded" class="h-3.5 w-3.5" />
          <ChevronUp v-else class="h-3.5 w-3.5" />
        </button>
      </div>
    </div>

    <div v-if="hasData && store.bottomExpanded" class="space-y-2 border-t border-line px-3.5 py-2.5">
      <UiAlertBanner v-if="errText" tone="danger" :message="errText" />
      <p v-if="infoText" class="text-[11px] text-[var(--ok)]">{{ infoText }}</p>

      <div class="flex gap-2 overflow-x-auto pb-1">
        <article
          v-for="(id, idx) in order"
          :key="id"
          :class="[
            'min-w-[196px] max-w-[220px] shrink-0 cursor-pointer space-y-1.5 rounded-card border bg-bg p-2.5 text-xs transition-colors',
            store.selectedEntity.kind === 'shot' && store.selectedEntity.id === clips[id].shot_id
              ? 'border-acc'
              : 'border-line hover:border-acc/40',
          ]"
          @click="selectShot(clips[id].shot_id)"
        >
          <div class="flex items-center justify-between gap-1">
            <b>{{ idx + 1 }}. {{ clips[id].shot_id }}</b>
            <div class="flex items-center gap-0.5" @click.stop>
              <button type="button" class="rounded p-0.5 text-mut hover:bg-wash hover:text-acc" aria-label="前移" @click="move(idx, -1)">
                <ArrowLeft class="h-3 w-3" />
              </button>
              <button type="button" class="rounded p-0.5 text-mut hover:bg-wash hover:text-acc" aria-label="后移" @click="move(idx, 1)">
                <ArrowRight class="h-3 w-3" />
              </button>
            </div>
          </div>
          <p class="truncate text-[11px] text-mut">
            {{ shots.find((s) => s.shot_id === clips[id].shot_id)?.director_note || '真实片段' }}
          </p>
          <div class="grid grid-cols-2 gap-1 text-[10px]" @click.stop>
            <label class="flex items-center gap-1 text-mut">
              入
              <input
                v-model.number="trims[id].in_s"
                type="number"
                min="0"
                step="0.1"
                class="w-full rounded border border-line bg-panel px-1 py-0.5 text-ink"
              />
            </label>
            <label class="flex items-center gap-1 text-mut">
              出
              <input
                v-model.number="trims[id].out_s"
                type="number"
                min="0"
                step="0.1"
                class="w-full rounded border border-line bg-panel px-1 py-0.5 text-ink"
              />
            </label>
          </div>
        </article>
      </div>
    </div>
  </section>
</template>

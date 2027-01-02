<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Save, Unlink } from 'lucide-vue-next'
import { computed, shallowRef, watch } from 'vue'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'
import { formatDuration } from '@/lib/utils'

const store = useWorkbenchStore()
const queryClient = useQueryClient()

const pid = computed(() => store.current.activeProjectId)
const sel = computed(() => store.selectedEntity)

const assetsQuery = useQuery({
  queryKey: computed(() => qk.wbAssets(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.listAssets(pid.value, signal),
  enabled: computed(() => Boolean(pid.value)),
})

const templatesQuery = useQuery({
  queryKey: qk.v12Templates(),
  queryFn: ({ signal }) => workbenchApi.getV12ReferenceTemplates(signal),
})

const soundQuery = useQuery({
  queryKey: computed(() => qk.wbSound(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.getSound(pid.value, signal),
  enabled: computed(() => Boolean(pid.value) && sel.value.kind === 'audio'),
})

const selectedAsset = computed<WorkbenchAsset | null>(() => {
  if (sel.value.kind !== 'asset' && sel.value.kind !== 'audio') return null
  return (assetsQuery.data.value ?? []).find((a) => a.id === sel.value.id) ?? null
})

const selectedShot = computed(() => {
  if (sel.value.kind !== 'shot') return null
  return store.current.promptTimeline?.state?.shots?.find((s) => s.shot_id === sel.value.id) ?? null
})

const templates = computed(() => Object.entries(templatesQuery.data.value?.templates ?? {}))

const shotPrompt = shallowRef('')
const bindPurpose = shallowRef('source')
const bindTarget = shallowRef('project')
const opError = shallowRef('')
const opInfo = shallowRef('')

watch(
  selectedShot,
  (s) => {
    shotPrompt.value = s?.shot_prompt || ''
    opError.value = ''
    opInfo.value = ''
  },
  { immediate: true },
)

async function saveShotPrompt() {
  if (!pid.value || !selectedShot.value || !shotPrompt.value.trim()) return
  opError.value = ''
  try {
    const tl = await workbenchApi.editShotPrompt(pid.value, {
      shot_id: selectedShot.value.shot_id,
      shot_prompt: shotPrompt.value.trim(),
      model_params: selectedShot.value.model_params,
    })
    store.patchCurrent({ promptTimeline: tl, saveLabel: `镜头已保存 v${tl.cursor_version}` })
    opInfo.value = `已保存 ${selectedShot.value.shot_id} 提示词。`
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '保存提示词失败'
  }
}

async function addBinding() {
  if (!pid.value || !selectedAsset.value) return
  opError.value = ''
  try {
    await workbenchApi.bindAsset(pid.value, selectedAsset.value.id, bindPurpose.value, bindTarget.value.trim() || 'project')
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(pid.value) })
    opInfo.value = '已更新素材用途绑定。'
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '绑定失败'
  }
}

async function unbind() {
  if (!pid.value || !selectedAsset.value) return
  opError.value = ''
  try {
    await workbenchApi.unbindAsset(pid.value, selectedAsset.value.id)
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(pid.value) })
    opInfo.value = '已取消采用该素材。'
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '取消失败'
  }
}
</script>

<template>
  <aside
    aria-label="右侧属性面板"
    class="flex min-h-0 flex-col border-t border-line bg-panel lg:h-full lg:w-[290px] lg:shrink-0 lg:border-l lg:border-t-0"
  >
    <div class="flex items-center justify-between border-b border-line px-3.5 py-2.5">
      <h2 class="text-xs font-semibold text-ink">
        {{
          sel.kind === 'shot'
            ? `镜头属性 · ${sel.id}`
            : sel.kind === 'asset'
              ? '素材详情'
              : sel.kind === 'audio'
                ? '音频属性'
                : '项目设置'
        }}
      </h2>
      <button
        v-if="sel.kind !== 'project'"
        type="button"
        class="text-[11px] text-acc hover:underline"
        @click="store.selectEntity({ kind: 'project', id: pid })"
      >
        项目设置
      </button>
    </div>

    <div class="min-h-0 flex-1 space-y-4 overflow-y-auto p-3.5 text-xs">
      <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
      <p v-if="opInfo" class="text-[var(--ok)]">{{ opInfo }}</p>

      <!-- Project Settings -->
      <template v-if="sel.kind === 'project' || (!selectedAsset && !selectedShot)">
        <label class="block space-y-1">
          <span class="text-mut">画风路线</span>
          <select
            :value="store.current.styleRoute"
            aria-label="画风路线"
            class="w-full rounded-control border border-line bg-bg px-2.5 py-2 text-ink"
            @change="store.patchCurrent({ styleRoute: ($event.target as HTMLSelectElement).value }, true)"
          >
            <option value="realistic_cinema">真人电影</option>
            <option value="xiaren_2d">虾仁沙雕二维短剧</option>
            <option value="cgi_comedy">写实CGI反差喜剧</option>
            <option value="art_house_film">悬疑文艺</option>
            <option value="anime_2d">经典二维动画</option>
            <option value="landscape_cinema">自然纪实</option>
          </select>
        </label>

        <div class="grid grid-cols-2 gap-2">
          <label class="block space-y-1">
            <span class="text-mut">画幅比例</span>
            <select
              :value="store.current.aspect"
              aria-label="画幅比例"
              class="w-full rounded-control border border-line bg-bg px-2.5 py-2 text-ink"
              @change="store.patchCurrent({ aspect: ($event.target as HTMLSelectElement).value as '9:16' | '16:9' | '1:1' }, true)"
            >
              <option value="9:16">9:16</option>
              <option value="16:9">16:9</option>
              <option value="1:1">1:1</option>
            </select>
          </label>
          <label class="block space-y-1">
            <span class="text-mut">目标时长 (s)</span>
            <input
              :value="store.current.durationS"
              type="number"
              min="3"
              max="1200"
              aria-label="目标时长"
              class="w-full rounded-control border border-line bg-bg px-2.5 py-2 text-ink"
              @input="store.patchCurrent({ durationS: Number(($event.target as HTMLInputElement).value) || 6 }, true)"
            />
          </label>
        </div>

        <label class="block space-y-1">
          <span class="text-mut">原创参考模板（V12）</span>
          <select
            :value="store.current.refTemplateId"
            aria-label="原创参考模板"
            class="w-full rounded-control border border-line bg-bg px-2.5 py-2 text-ink"
            @change="store.patchCurrent({ refTemplateId: ($event.target as HTMLSelectElement).value }, true)"
          >
            <option value="">不使用参考模板</option>
            <option v-for="[k, v] in templates" :key="k" :value="k">
              {{ v.summary?.label || k }} ({{ v.summary?.shot_count || 0 }}镜)
            </option>
          </select>
        </label>

        <div class="space-y-1 rounded-card border border-line bg-bg p-3 text-[11px] text-mut">
          <p>项目 ID：<code class="text-ink">{{ pid || '尚未创建' }}</code></p>
          <p>活跃会话：<code class="text-ink">{{ store.sessions[store.activeWorkbench]?.session_id || '—' }}</code></p>
        </div>
      </template>

      <!-- Selected Asset / Audio -->
      <template v-else-if="selectedAsset">
        <div class="overflow-hidden rounded-card bg-[#111016]">
          <img v-if="selectedAsset.kind === 'image'" :src="selectedAsset.url" :alt="selectedAsset.name" class="max-h-44 w-full object-contain" />
          <audio v-else-if="selectedAsset.kind === 'music'" :src="selectedAsset.url" controls class="w-full" />
          <video v-else :src="selectedAsset.url" controls class="max-h-44 w-full object-contain" />
        </div>

        <div class="space-y-1">
          <p class="break-words font-medium text-ink">{{ selectedAsset.name }}</p>
          <div class="flex flex-wrap gap-1">
            <UiBadge tone="neutral">{{ selectedAsset.kind }}</UiBadge>
            <UiBadge v-if="selectedAsset.duration" tone="neutral">{{ formatDuration(selectedAsset.duration) }}</UiBadge>
          </div>
          <p class="text-[11px] text-mut">来源：{{ selectedAsset.source || '本地上传' }}</p>
          <p class="text-[11px] text-mut">授权：{{ selectedAsset.license || '用户已确认' }}</p>
        </div>

        <div class="space-y-2 border-t border-line pt-3">
          <p class="font-medium text-ink">用途绑定</p>
          <div class="flex gap-1.5">
            <select v-model="bindPurpose" class="flex-1 rounded-control border border-line bg-bg px-2 py-1.5 text-ink">
              <option value="source">直接剪辑素材</option>
              <option value="style">画风</option>
              <option value="character">人物外观</option>
              <option value="scene">场景</option>
              <option value="prop">道具</option>
              <option value="music">配乐</option>
            </select>
            <input v-model="bindTarget" type="text" class="w-20 rounded-control border border-line bg-bg px-2 py-1.5 text-ink" />
          </div>
          <div class="flex gap-1.5">
            <UiButton variant="subtle" size="sm" @click="addBinding">添加绑定</UiButton>
            <UiButton v-if="selectedAsset.bindings.length" variant="ghost" size="sm" @click="unbind">
              <Unlink class="h-3 w-3" />取消采用
            </UiButton>
          </div>
        </div>

        <div v-if="sel.kind === 'audio' && soundQuery.data.value" class="space-y-1 border-t border-line pt-3 text-[11px] text-mut">
          <p class="font-medium text-ink">后端声音工程状态</p>
          <p>可选音色：{{ (soundQuery.data.value.voice_choices as string[] | undefined)?.length ?? 0 }} 种</p>
        </div>
      </template>

      <!-- Selected Shot -->
      <template v-else-if="selectedShot">
        <div class="space-y-1">
          <p class="font-semibold text-ink">{{ selectedShot.shot_id }} · {{ selectedShot.duration_s }}s</p>
          <p class="text-[11px] text-mut">帧范围：F{{ selectedShot.start_frame }} – F{{ selectedShot.end_frame }}</p>
        </div>
        <label class="block space-y-1">
          <span class="text-mut">镜头提示词</span>
          <textarea
            v-model="shotPrompt"
            rows="6"
            class="w-full rounded-control border border-line bg-bg p-2 text-xs text-ink outline-none focus:border-acc"
          />
        </label>
        <UiButton variant="go" size="sm" class="w-full" @click="saveShotPrompt">
          <Save class="h-3.5 w-3.5" />
          保存镜头提示词
        </UiButton>
      </template>
    </div>
  </aside>
</template>

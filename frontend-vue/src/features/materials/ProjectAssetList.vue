<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { Eye, Sparkles, Unlink } from 'lucide-vue-next'
import { shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'
import { formatDuration } from '@/lib/utils'

const { projectId, assets, filterKind = 'all' } = defineProps<{
  projectId: string
  assets: WorkbenchAsset[]
  filterKind?: 'all' | 'media' | 'music' | 'reference'
}>()

const store = useWorkbenchStore()
const session = useWorkbenchSession()
const queryClient = useQueryClient()
const busyId = shallowRef('')
const errText = shallowRef('')
const infoText = shallowRef('')

function visibleAssets(): WorkbenchAsset[] {
  return assets.filter((a) => {
    if (filterKind === 'music') return a.kind === 'music'
    if (filterKind === 'reference') return a.bindings.some((b) => b.purpose === 'visual_reference')
    if (filterKind === 'media') return a.kind !== 'music'
    return true
  })
}

async function unbind(asset: WorkbenchAsset) {
  if (!projectId) return
  busyId.value = asset.id
  errText.value = ''
  infoText.value = ''
  try {
    await workbenchApi.unbindAsset(projectId, asset.id)
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(projectId) })
    infoText.value = `已取消采用「${asset.name}」。`
  } catch (err) {
    errText.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '取消采用失败'
  } finally {
    busyId.value = ''
  }
}

async function analyze(asset: WorkbenchAsset) {
  if (!projectId) return
  busyId.value = asset.id
  errText.value = ''
  infoText.value = ''
  try {
    const job = await workbenchApi.analyzeAsset(projectId, asset.id, true)
    const res = await session.waitJob(job, `分析素材 ${asset.name}`)
    const rid = String(res?.reference_id ?? '')
    if (rid) {
      infoText.value = `已完成视觉分析，参考 ID：${rid}`
    }
    await queryClient.invalidateQueries({ queryKey: qk.wbReferences(projectId) })
  } catch (err) {
    errText.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '分析失败'
  } finally {
    busyId.value = ''
  }
}

function selectAsset(asset: WorkbenchAsset) {
  store.selectEntity({ kind: asset.kind === 'music' ? 'audio' : 'asset', id: asset.id })
  if (asset.kind === 'video') {
    store.patchCurrent({ previewUrl: asset.url })
  }
}
</script>

<template>
  <div class="space-y-2.5">
    <UiAlertBanner v-if="errText" tone="danger" :message="errText" />
    <p v-if="infoText" class="text-[11px] text-[var(--ok)]">{{ infoText }}</p>

    <p v-if="!visibleAssets().length" class="rounded-card border border-dashed border-line px-3 py-5 text-center text-xs text-mut">
      当前项目暂无此类素材
    </p>

    <article
      v-for="asset in visibleAssets()"
      :key="asset.id"
      :class="[
        'cursor-pointer space-y-2 rounded-card border p-2.5 text-xs transition-colors',
        store.selectedEntity.id === asset.id
          ? 'border-acc bg-wash/40'
          : 'border-line bg-bg hover:border-acc/40',
      ]"
      @click="selectAsset(asset)"
    >
      <div class="overflow-hidden rounded-lg bg-[#121118]">
        <img
          v-if="asset.kind === 'image'"
          :src="asset.url"
          :alt="asset.name"
          class="max-h-28 w-full object-contain"
          loading="lazy"
        />
        <audio
          v-else-if="asset.kind === 'music'"
          :src="asset.url"
          controls
          preload="metadata"
          class="w-full"
          @click.stop
        />
        <video
          v-else
          :src="asset.url"
          controls
          preload="metadata"
          class="max-h-28 w-full object-contain"
          @click.stop
        />
      </div>

      <div class="min-w-0 space-y-1">
        <div class="flex items-center justify-between gap-2">
          <p class="truncate font-medium text-ink" :title="asset.name">{{ asset.name }}</p>
          <UiBadge tone="neutral">{{ asset.kind }}</UiBadge>
        </div>
        <p class="text-[11px] text-mut">
          <template v-if="asset.duration">{{ formatDuration(asset.duration) }} · </template>
          {{ asset.bindings.length ? asset.bindings.map((b) => `${b.purpose}→${b.target}`).join(' / ') : '未绑定用途' }}
        </p>
      </div>

      <div class="flex flex-wrap gap-1" @click.stop>
        <UiButton variant="outline" size="sm" @click="selectAsset(asset)">
          <Eye class="h-3 w-3" />
          详情
        </UiButton>
        <UiButton
          v-if="asset.kind === 'video' || asset.kind === 'image'"
          variant="ghost"
          size="sm"
          :disabled="busyId === asset.id"
          @click="analyze(asset)"
        >
          <Sparkles class="h-3 w-3" />
          分析
        </UiButton>
        <UiButton
          v-if="asset.bindings.length"
          variant="ghost"
          size="sm"
          :disabled="busyId === asset.id"
          @click="unbind(asset)"
        >
          <Unlink class="h-3 w-3" />
          取消采用
        </UiButton>
      </div>
    </article>
  </div>
</template>

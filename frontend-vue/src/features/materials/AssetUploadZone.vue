<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { Loader2, Upload } from 'lucide-vue-next'
import { computed, shallowRef, watch } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset, type WorkbenchId } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'

const { workbench, defaultPurpose, compact = false } = defineProps<{
  workbench: WorkbenchId
  defaultPurpose?: string
  compact?: boolean
}>()

const emit = defineEmits<{
  uploaded: [asset: WorkbenchAsset]
}>()

const queryClient = useQueryClient()
const session = useWorkbenchSession()

const dragging = shallowRef(false)
const uploading = shallowRef(false)
const uploadStatus = shallowRef('')
const uploadError = shallowRef('')
const rightsConfirmed = shallowRef(false)
const purpose = shallowRef(defaultPurpose || (workbench === 'materials' ? 'source' : 'style'))
const target = shallowRef('project')

watch(
  () => [workbench, defaultPurpose] as const,
  ([wb, dp]) => {
    purpose.value = dp || (wb === 'materials' ? 'source' : 'style')
  },
)

const purposes = [
  ['source', '直接剪辑素材'],
  ['style', '画风'],
  ['character', '人物外观'],
  ['scene', '场景'],
  ['prop', '道具'],
  ['lighting', '光照'],
  ['keyframe', '关键帧'],
  ['visual_reference', '视觉参考'],
] as const

const accept = computed(() =>
  workbench === 'materials' ? 'video/*,image/*,audio/*' : 'video/*,image/*,audio/*',
)

function detectKind(file: File): 'video' | 'image' | 'music' {
  if (file.type.startsWith('audio/')) return 'music'
  if (file.type.startsWith('video/') || /\.(mp4|mov|webm|mkv|avi)$/i.test(file.name)) return 'video'
  return 'image'
}

async function processFiles(files: File[]) {
  if (!files.length) return
  uploadError.value = ''
  if (!rightsConfirmed.value) {
    uploadError.value = '请先勾选「我已核对来源，具备项目使用权」再上传采用。'
    return
  }

  uploading.value = true
  try {
    const pid = await session.ensureProject()
    for (const file of files) {
      const kind = detectKind(file)
      uploadStatus.value = `正在上传 ${file.name}…`
      const asset = await workbenchApi.uploadAsset(pid, file, file.name, kind)
      const bindPurpose = kind === 'music' ? 'music' : purpose.value
      const bindTarget = bindPurpose === 'music' ? 'project' : target.value.trim() || 'project'
      await workbenchApi.bindAsset(pid, asset.id, bindPurpose, bindTarget)
      emit('uploaded', asset)
    }
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(pid) })
    uploadStatus.value = `已完成 ${files.length} 个素材上传并绑定。`
  } catch (err) {
    uploadError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '上传失败'
    uploadStatus.value = ''
  } finally {
    uploading.value = false
  }
}

function onInput(ev: Event) {
  const input = ev.target as HTMLInputElement
  const list = input.files ? Array.from(input.files) : []
  void processFiles(list)
  input.value = ''
}

function onDrop(ev: DragEvent) {
  dragging.value = false
  const list = ev.dataTransfer?.files ? Array.from(ev.dataTransfer.files) : []
  void processFiles(list)
}
</script>

<template>
  <div class="space-y-2.5 text-xs">
    <div class="flex flex-wrap items-center gap-2">
      <select
        v-model="purpose"
        aria-label="上传素材用途"
        class="min-w-0 flex-1 rounded-control border border-line bg-bg px-2 py-1.5 text-xs text-ink"
      >
        <option v-for="[v, l] in purposes" :key="v" :value="v">{{ l }}</option>
      </select>
      <input
        v-model="target"
        type="text"
        aria-label="绑定对象"
        placeholder="project / C1 / S01"
        class="w-28 rounded-control border border-line bg-bg px-2 py-1.5 text-xs text-ink"
      />
    </div>

    <label
      class="flex items-start gap-2 rounded-control border px-2.5 py-2 transition-colors"
      :class="rightsConfirmed ? 'border-[var(--ok)]/40 bg-[var(--ok-wash)]' : 'border-[var(--warn)]/40 bg-[var(--warn-wash)]'"
    >
      <input v-model="rightsConfirmed" type="checkbox" class="mt-0.5 accent-[var(--acc)]" />
      <span>我已核对来源，具备项目使用权</span>
    </label>

    <label
      :class="[
        'flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-card border border-dashed text-center transition-colors',
        compact ? 'px-3 py-4' : 'px-4 py-6',
        dragging ? 'border-acc bg-wash/60' : 'border-line bg-bg/60 hover:border-acc/60 hover:bg-wash/30',
        uploading ? 'pointer-events-none opacity-65' : '',
      ]"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
    >
      <Loader2 v-if="uploading" class="h-5 w-5 animate-spin text-acc" />
      <Upload v-else class="h-5 w-5 text-acc" />
      <span class="font-medium text-ink">
        {{ uploading ? uploadStatus : '拖拽或点击上传本地素材（支持多选）' }}
      </span>
      <span class="text-[11px] text-mut">自动关联当前项目（无项目时自动创建隔离项目）</span>
      <input
        type="file"
        multiple
        :accept="accept"
        class="sr-only"
        :disabled="uploading"
        @change="onInput"
      />
    </label>

    <p v-if="!uploading && uploadStatus" class="text-[11px] text-[var(--ok)]">{{ uploadStatus }}</p>
    <UiAlertBanner v-if="uploadError" tone="danger" :message="uploadError" />
  </div>
</template>

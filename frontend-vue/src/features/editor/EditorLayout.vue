<script setup lang="ts">
import { onMounted, shallowRef, watch } from 'vue'
import { workbenchApi } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'
import EditorInspector from './EditorInspector.vue'
import EditorLeftPanel from './EditorLeftPanel.vue'
import EditorTimelineDock from './EditorTimelineDock.vue'
import EditorTopBar from './EditorTopBar.vue'

const store = useWorkbenchStore()
const session = useWorkbenchSession()
const exportErr = shallowRef('')
const exportInfo = shallowRef('')

onMounted(() => {
  void session.loadSession(store.activeWorkbench)
})

const download = shallowRef('')
const exporting = shallowRef(false)
watch(() => store.current.activeProjectId, () => {
  download.value = exportErr.value = exportInfo.value = ''
})

function onPreview() {
  if (store.current.previewUrl) {
    window.open(store.current.previewUrl, '_blank', 'noopener')
    return
  }
  const player = document.querySelector('main video')
  if (player instanceof HTMLVideoElement) {
    player.scrollIntoView({block:'center'})
    void player.play().catch(() => player.focus())
    return
  }
  if (!store.current.previewUrl) {
    store.statusMessage = '当前尚无已采用视频可预览，请先上传素材或完成生成。'
  }
}

async function onExport(profile: string) {
  const pid = store.current.activeProjectId
  if (!pid || exporting.value) return
  const owner = store.current
  if (!owner.editState?.clips?.length) {
    exportErr.value = '请先保存时间线，再导出已保存版本。'
    return
  }
  exporting.value = true
  download.value = ''
  exportErr.value = ''
  exportInfo.value = ''
  try {
    const edit = { ...owner.editState, profile: profile === 'ai' ? '1080p' : profile, enhancement: profile === 'ai' ? 'ai' : 'lanczos' }
    const job = await workbenchApi.exportProject(pid, edit)
    if (owner !== store.current) return
    const res = await session.waitJob(job, '导出成片')
    const url = String(res?.preview_url ?? '')
    if (store.current !== owner) return
    const file = String(res?.download_url || url)
    if (!file.startsWith('/api/workbench/' + pid + '/media/')) throw new Error('任务未返回可用的成片地址')
    download.value = file
    store.patchCurrent({ previewUrl: file })
    exportInfo.value = '成片导出任务已完成。'
  } catch (err) {
    if (owner !== store.current) return
    exportErr.value = err instanceof Error ? err.message : '导出未完成'
  } finally { exporting.value = false }
}
</script>

<template>
  <div class="flex min-h-screen flex-col bg-bg text-ink lg:h-screen lg:overflow-hidden">
    <EditorTopBar @preview="onPreview" @export="onExport" />

    <div class="px-4 text-sm" v-if="exporting || download">
      <span v-if="exporting">正在导出已保存的时间线…</span>
      <a v-else :href="download" download class="text-acc underline">下载成片</a>
    </div>
    <div v-if="exportErr || exportInfo" class="px-3 pt-2">
      <UiAlertBanner v-if="exportErr" tone="danger" :message="exportErr" />
      <UiAlertBanner v-if="exportInfo" tone="ok" :message="exportInfo" />
    </div>

    <!-- Main 3-column workbench area -->
    <div class="flex min-h-0 flex-1 flex-col lg:flex-row lg:overflow-hidden">
      <EditorLeftPanel v-if="!store.leftCollapsed" />

      <main class="min-h-0 min-w-0 flex-1 overflow-y-auto p-4 lg:p-5">
        <slot />
      </main>

      <EditorInspector v-if="!store.rightCollapsed" />
    </div>

    <EditorTimelineDock />

    <footer class="flex h-6 shrink-0 items-center justify-between border-t border-line bg-panel px-3 text-[11px] text-mut">
      <span class="truncate">{{ store.statusMessage || 'StoryVision 统一创作编辑器 · 真实接口驱动' }}</span>
      <span class="hidden shrink-0 sm:inline">{{ store.activeWorkbench }} · {{ store.current.activeProjectId || '草稿' }}</span>
    </footer>
  </div>
</template>

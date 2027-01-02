<script setup lang="ts">
import { ref as exportRef } from 'vue'
import {
  ArrowLeft,
  Download,
  ExternalLink,
  Loader2,
  MoreHorizontal,
  PanelLeft,
  PanelRight,
  Play,
  Redo2,
  RotateCcw,
  Undo2,
  XCircle,
} from 'lucide-vue-next'
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from 'reka-ui'
import { useRouter } from 'vue-router'
import { workbenchApi, type WorkbenchId } from '@/api/workbench'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { legacyPageUrl } from '@/config/env'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

const emit = defineEmits<{
  export: [profile: string]
  preview: []
}>()

const router = useRouter()
const store = useWorkbenchStore()
const session = useWorkbenchSession()
const exportProfile = exportRef('1080p')

const modeOptions: Array<{ key: WorkbenchId; label: string; route: string }> = [
  { key: 'novel', label: '长篇小说', route: '/novel' },
  { key: 'production', label: '素材创作', route: '/production' },
  { key: 'materials', label: '智能剪辑', route: '/materials' },
]

function switchMode(wb: WorkbenchId, routePath: string) {
  store.setActiveWorkbench(wb)
  void router.push(routePath)
}

function goHome() {
  if (store.current.dirty) {
    const ok = window.confirm('当前有未保存修改（已保留本地草稿），确定返回首页吗？')
    if (!ok) return
  }
  void router.push('/')
}

async function handleUndo() {
  const pid = store.current.activeProjectId
  if (!pid) return
  try {
    const tl = await workbenchApi.undoPrompt(pid)
    if (store.current.activeProjectId !== pid) return
    store.patchCurrent({ promptTimeline: tl, saveLabel: `已撤销至 v${tl.cursor_version}` })
  } catch (err) {
    store.statusMessage = err instanceof Error ? err.message : '撤销失败'
  }
}

async function handleRedo() {
  const pid = store.current.activeProjectId
  if (!pid) return
  try {
    const tl = await workbenchApi.redoPrompt(pid)
    if (store.current.activeProjectId !== pid) return
    store.patchCurrent({ promptTimeline: tl, saveLabel: `已重做至 v${tl.cursor_version}` })
  } catch (err) {
    store.statusMessage = err instanceof Error ? err.message : '重做失败'
  }
}

async function handleResetSession() {
  const ok = window.confirm('将新建隔离会话并清空当前工作台草稿，历史项目不会删除。确认继续？')
  if (!ok) return
  try {
    await session.resetCurrentSession(store.activeWorkbench)
  } catch (err) {
    store.statusMessage = err instanceof Error ? err.message : '新建会话失败'
  }
}

function openLegacy() {
  const path = `/${store.activeWorkbench}`
  window.open(legacyPageUrl(path), '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <header class="flex min-h-[54px] flex-wrap items-center gap-2 border-b border-line bg-panel px-3 py-1.5">
    <UiButton variant="ghost" size="sm" @click="goHome">
      <ArrowLeft class="h-4 w-4" />
      <span class="hidden sm:inline">返回首页</span>
    </UiButton>

    <input
      :value="store.current.projectTitle"
      type="text"
      aria-label="项目名称"
      placeholder="未命名项目"
      class="w-36 rounded-control border border-transparent bg-transparent px-2 py-1 text-sm font-semibold text-ink outline-none transition-colors hover:border-line focus:border-acc focus:bg-bg sm:w-48"
      @input="store.patchCurrent({ projectTitle: ($event.target as HTMLInputElement).value }, true)"
    />

    <!-- Mode Switcher -->
    <div class="flex items-center gap-0.5 rounded-control bg-bg p-0.5 text-xs">
      <button
        v-for="m in modeOptions"
        :key="m.key"
        type="button"
        :class="[
          'whitespace-nowrap rounded-lg px-2.5 py-1 font-medium transition-colors',
          store.activeWorkbench === m.key ? 'bg-wash text-acc' : 'text-mut hover:text-ink',
        ]"
        @click="switchMode(m.key, m.route)"
      >
        {{ m.label }}
      </button>
    </div>

    <UiBadge :tone="store.current.dirty ? 'warn' : 'neutral'" class="hidden md:inline-flex">
      {{ store.current.saveLabel }}
    </UiBadge>

    <div class="flex-1" />

    <!-- Active job status -->
    <div v-if="store.activeJob" class="flex items-center gap-1.5 rounded-control bg-wash px-2.5 py-1 text-xs text-acc">
      <Loader2 class="h-3.5 w-3.5 animate-spin" />
      <span class="max-w-[140px] truncate">{{ store.activeJob.label }}</span>
      <button type="button" class="hover:text-[var(--danger)]" aria-label="取消任务" @click="session.cancelActiveJob()">
        <XCircle class="h-3.5 w-3.5" />
      </button>
    </div>

    <div class="flex items-center gap-1">
      <UiButton variant="ghost" size="icon" title="折叠/展开左侧资源" @click="store.leftCollapsed = !store.leftCollapsed">
        <PanelLeft class="h-4 w-4" />
      </UiButton>
      <UiButton variant="ghost" size="icon" title="撤销提示词 (Undo)" :disabled="!store.current.promptTimeline" @click="handleUndo">
        <Undo2 class="h-4 w-4" />
      </UiButton>
      <UiButton variant="ghost" size="icon" title="重做提示词 (Redo)" :disabled="!store.current.promptTimeline" @click="handleRedo">
        <Redo2 class="h-4 w-4" />
      </UiButton>
      <UiButton variant="outline" size="sm" @click="emit('preview')">
        <Play class="h-3.5 w-3.5" />
        <span class="hidden sm:inline">预览</span>
      </UiButton>
      <select v-model="exportProfile" aria-label="导出设置" class="bg-panel text-xs"><option value="preview">预览版</option><option value="1080p">1080p 标准</option><option value="ai">1080p AI 增强</option></select>
      <UiButton variant="go" size="sm" :disabled="!store.current.activeProjectId" @click="emit('export', exportProfile)">
        <Download class="h-3.5 w-3.5" />
        <span class="hidden sm:inline">导出已保存版</span>
      </UiButton>
      <UiButton variant="ghost" size="icon" title="折叠/展开右侧属性" @click="store.rightCollapsed = !store.rightCollapsed">
        <PanelRight class="h-4 w-4" />
      </UiButton>

      <DropdownMenuRoot>
        <DropdownMenuTrigger as-child>
          <UiButton variant="ghost" size="icon" aria-label="更多操作">
            <MoreHorizontal class="h-4 w-4" />
          </UiButton>
        </DropdownMenuTrigger>
        <DropdownMenuPortal>
          <DropdownMenuContent align="end" :side-offset="6" class="z-50 w-52 rounded-[12px] border border-line bg-panel p-1.5 text-sm text-ink shadow-2xl">
            <DropdownMenuItem class="flex cursor-pointer items-center gap-2 rounded-control px-3 py-2 outline-none data-[highlighted]:bg-wash data-[highlighted]:text-acc" @select="handleResetSession">
              <RotateCcw class="h-3.5 w-3.5" />
              <span>新建隔离会话</span>
            </DropdownMenuItem>
            <DropdownMenuSeparator class="my-1 h-px bg-line" />
            <DropdownMenuItem class="flex cursor-pointer items-center gap-2 rounded-control px-3 py-2 outline-none data-[highlighted]:bg-wash data-[highlighted]:text-acc" @select="openLegacy">
              <ExternalLink class="h-3.5 w-3.5" />
              <span>兼容打开旧版 8767</span>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenuPortal>
      </DropdownMenuRoot>
    </div>
  </header>
</template>

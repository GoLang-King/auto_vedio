<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { ArrowLeft, BookOpen, Check, Copy, ExternalLink, Info, Scissors, Sparkles } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { qk } from '@/api/queryKeys'
import { systemApi } from '@/api/system'
import { v16Api } from '@/api/v16'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { legacyPageUrl, LEGACY_ORIGIN } from '@/config/env'
import { useDraftsStore } from '@/stores/drafts'

const { workbench } = defineProps<{
  workbench: 'novel' | 'production' | 'materials'
}>()

const router = useRouter()
const drafts = useDraftsStore()
const copied = shallowRef(false)

const healthQuery = useQuery({
  queryKey: qk.health(),
  queryFn: ({ signal }) => systemApi.health(signal),
})

const statsQuery = useQuery({
  queryKey: qk.stats(),
  queryFn: ({ signal }) => v16Api.stats(signal),
})

const meta = computed(() => {
  switch (workbench) {
    case 'novel':
      return {
        icon: BookOpen,
        title: '长篇小说工作台',
        path: '/novel',
        subtitle: '完整保留片名、正文、人物场景、定妆、关键帧、Skills、提示词 Diff、撤销重做、审片与草稿箱。',
        focusTip: '打开后请先填写片名与正文；右侧提示词与帧规划会在选中镜头后出现。',
        draftText: drafts.texts.drama,
        features: [
          '多章节/长篇小说分镜规划与人物场景管理',
          '提示词版本 Diff、Undo / Redo 与 23 项 Skills 挂载',
          '关键帧/视频渲染、审片面板与草稿箱打包（不自动发布）',
        ],
        bridgeNote: 'Vue 端口 (5173) 与原服务 (8767) 不同源，localStorage 不会自动共享；剧本草稿可通过下方按钮复制后粘贴到原工作台。',
        capabilityHint: '如需高质量写实视频生成，请确认 Tela 服务状态。',
      }
    case 'production':
      return {
        icon: Sparkles,
        title: '素材创作工作台',
        path: '/production',
        subtitle: '保留参考图/参考视频、场景母板、继承维度、创作构想、多参考重拍与导出。',
        focusTip: '请区分生产素材与视觉参考；Ref2VA 能力状态以实时诊断为准。',
        draftText: drafts.texts.production,
        features: [
          '参考图与场景母板绑定，支持总体/光影/机位/色调继承维度',
          '多参考视频生成、单镜重拍（retake）与暂停/恢复/取消',
          '草稿媒体上传与导出成片',
        ],
        bridgeNote: '不同源不自动带入已选本地文件，请在旧工作台重新选择或上传参考素材；创作构想文案可一键复制。',
        capabilityHint: '实际渲染依赖后端 Tela Ref2VA 能力，未部署权重时仅可进行规划与配置。',
      }
    default:
      return {
        icon: Scissors,
        title: '智能剪辑工作台',
        path: '/materials',
        subtitle: '保留本地视频/片段选择、硬切分析、人脸找镜、固定分段、配乐、字幕与导出。',
        focusTip: '请先选择本地视频或现有片段，再查看预览、字幕与时间线；不要把参考图当作剪辑源。',
        draftText: drafts.texts.materials,
        features: [
          '授权视频上传、平台检索导入与硬切/字幕/人脸找镜',
          '入出点排序、固定分段、配乐库搜索下载与混音',
          '成片预览与导出（保留原 /materials 全部功能）',
        ],
        bridgeNote: '跨端口不会自动带入本地文件对象；请在旧版工作台重新拖选视频，或使用“复制说明文案”。',
        capabilityHint: '本地素材剪辑与 FFmpeg 混音无需等待 Tela 大模型。',
      }
  }
})

const targetUrl = computed(() => legacyPageUrl(meta.value.path))
const telaReady = computed(() => Boolean((healthQuery.data.value?.tela as Record<string, unknown> | undefined)?.ready))

async function copyDraft() {
  if (!meta.value.draftText.trim()) return
  try {
    await navigator.clipboard.writeText(meta.value.draftText)
    copied.value = true
    window.setTimeout(() => (copied.value = false), 2200)
  } catch {
    copied.value = false
  }
}

function openLegacy() {
  window.open(targetUrl.value, '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="flex items-center gap-3">
        <UiButton variant="ghost" size="icon" aria-label="返回首页" @click="router.push('/')">
          <ArrowLeft class="h-4 w-4" />
        </UiButton>
        <div>
          <div class="flex flex-wrap items-center gap-2">
            <component :is="meta.icon" class="h-5 w-5 text-acc" />
            <h1 class="text-2xl font-bold">{{ meta.title }}</h1>
            <UiBadge tone="accent">旧版工作台承接</UiBadge>
          </div>
          <p class="mt-1 text-sm text-mut">{{ meta.subtitle }}</p>
        </div>
      </div>

      <UiButton variant="go" @click="openLegacy">
        在新标签打开原工作台
        <ExternalLink class="h-4 w-4" />
      </UiButton>
    </div>

    <UiAlertBanner
      tone="info"
      title="跨端口兼容说明（当前为旧版承接，不计入 Vue 原生完成率）"
      :message="meta.bridgeNote"
    />

    <div class="grid gap-5 md:grid-cols-2">
      <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
        <h2 class="text-base font-semibold">完整保留能力</h2>
        <ul class="space-y-2 text-sm text-ink/90">
          <li v-for="feat in meta.features" :key="feat" class="flex items-start gap-2">
            <span class="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-acc" />
            <span>{{ feat }}</span>
          </li>
        </ul>
        <p class="pt-1 text-xs text-mut">{{ meta.focusTip }}</p>
      </section>

      <section class="rounded-[18px] border border-line bg-panel p-5 space-y-4">
        <h2 class="text-base font-semibold">实时能力与服务状态</h2>
        <div class="space-y-2 text-sm">
          <div class="flex items-center justify-between gap-2">
            <span class="text-mut">原服务地址</span>
            <code class="rounded bg-bg px-2 py-0.5 text-xs text-acc">{{ LEGACY_ORIGIN }}{{ meta.path }}</code>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-mut">后端健康</span>
            <UiBadge :tone="healthQuery.data.value?.ok ? 'ok' : 'danger'">
              {{ healthQuery.isLoading.value ? '检查中' : healthQuery.data.value?.ok ? '正常' : '不可达' }}
            </UiBadge>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-mut">Tela 视频引擎</span>
            <UiBadge :tone="telaReady ? 'ok' : 'warn'">
              {{ telaReady ? '已就绪' : '未就绪 / 未安装' }}
            </UiBadge>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-mut">旧工作台历史项目数</span>
            <span class="text-ink">{{ statsQuery.data.value?.legacy_workbench_projects ?? '—' }}</span>
          </div>
        </div>
        <p class="flex items-start gap-1.5 text-xs text-mut">
          <Info class="mt-0.5 h-3.5 w-3.5 shrink-0 text-acc" />
          <span>{{ meta.capabilityHint }}</span>
        </p>
      </section>
    </div>

    <section v-if="meta.draftText.trim()" class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h2 class="text-base font-semibold">当前输入草稿（未自动传往旧版）</h2>
        <UiButton variant="outline" size="sm" @click="copyDraft">
          <Check v-if="copied" class="h-3.5 w-3.5 text-[var(--ok)]" />
          <Copy v-else class="h-3.5 w-3.5" />
          {{ copied ? '已复制' : '复制文案' }}
        </UiButton>
      </div>
      <p class="whitespace-pre-wrap break-words rounded-card border border-line bg-bg p-3 text-sm text-ink/90">{{ meta.draftText }}</p>
    </section>

    <div class="flex flex-wrap items-center gap-3">
      <UiButton variant="outline" @click="router.push('/')">返回首页</UiButton>
      <UiButton variant="outline" @click="router.push('/projects')">查看全部项目</UiButton>
      <UiButton variant="outline" @click="router.push('/settings')">打开诊断与设置</UiButton>
    </div>
  </div>
</template>

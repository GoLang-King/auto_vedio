<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { ChevronDown, ExternalLink, Moon, RefreshCw, Sun } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { qk } from '@/api/queryKeys'
import { systemApi } from '@/api/system'
import { v16Api } from '@/api/v16'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { legacyPageUrl, LEGACY_ORIGIN } from '@/config/env'
import { useThemeStore } from '@/stores/theme'

const theme = useThemeStore()
const queryClient = useQueryClient()
const advancedOpen = shallowRef(false)
const opInfo = shallowRef('')
const opError = shallowRef('')

const healthQuery = useQuery({
  queryKey: qk.health(),
  queryFn: ({ signal }) => systemApi.health(signal),
})

const versionQuery = useQuery({
  queryKey: qk.version(),
  queryFn: ({ signal }) => v16Api.version(signal),
})

const enhancersQuery = useQuery({
  queryKey: qk.enhancers(),
  queryFn: ({ signal }) => v16Api.enhancers(signal),
})

const resourcesQuery = useQuery({
  queryKey: qk.resources(),
  queryFn: ({ signal }) => systemApi.resources(signal),
})

const telaInfo = computed(() => (healthQuery.data.value?.tela ?? {}) as Record<string, unknown>)
const hostInfo = computed(() => ((resourcesQuery.data.value?.host ?? {}) as Record<string, unknown>))
const enhancers = computed(() => enhancersQuery.data.value?.enhancers ?? [])

const ramSummary = computed(() => {
  const avail = Number(hostInfo.value.ram_available_mib)
  const total = Number(hostInfo.value.ram_total_mib)
  if (!Number.isFinite(avail) || !Number.isFinite(total)) return '—'
  return `${(avail / 1024).toFixed(1)} / ${(total / 1024).toFixed(1)} GiB 可用`
})

async function toggleEnhancer(id: string, next: boolean) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.toggleEnhancer(id, next)
    opInfo.value = `增强器 ${id} 已${next ? '启用' : '关闭'}。`
    await queryClient.invalidateQueries({ queryKey: qk.enhancers() })
  } catch (err) {
    opError.value = err instanceof Error ? err.message : '切换失败'
  }
}

const compatLinks = [
  { path: '/novel', label: '长篇小说工作台' },
  { path: '/production', label: '素材创作工作台' },
  { path: '/materials', label: '智能剪辑工作台' },
  { path: '/classic', label: '初代经典任务页 (/classic)' },
  { path: '/app', label: '历史 V11.4 工作台 (/app)' },
]

function openLegacy(path: string) {
  window.open(legacyPageUrl(path), '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="space-y-6 pb-8">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <h1 class="text-2xl font-bold">设置</h1>
      <UiButton
        variant="outline"
        size="sm"
        @click="healthQuery.refetch(); enhancersQuery.refetch(); resourcesQuery.refetch()"
      >
        <RefreshCw class="h-3.5 w-3.5" />
        刷新诊断
      </UiButton>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

    <!-- Appearance -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <h2 class="text-base font-semibold">外观</h2>
      <div class="flex flex-wrap items-center justify-between gap-3">
        <p class="text-sm text-mut">默认采用炭黑深色创作主题，支持切换浅色模式。</p>
        <UiButton variant="outline" @click="theme.toggle()">
          <Sun v-if="theme.mode === 'dark'" class="h-4 w-4" />
          <Moon v-else class="h-4 w-4" />
          {{ theme.mode === 'dark' ? '切换为浅色模式' : '切换为深色模式' }}
        </UiButton>
      </div>
    </section>

    <!-- Diagnostics (Zero secrets shown) -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-4">
      <h2 class="text-base font-semibold">能力与服务诊断（不展示任何密钥）</h2>
      <div class="grid gap-3 sm:grid-cols-2 text-sm">
        <div class="rounded-card border border-line bg-bg p-3.5 space-y-1">
          <p class="text-xs text-mut">后端服务</p>
          <div class="flex items-center gap-2">
            <UiBadge :tone="healthQuery.data.value?.ok ? 'ok' : 'danger'">
              {{ healthQuery.isLoading.value ? '检查中' : healthQuery.data.value?.ok ? '在线' : '离线' }}
            </UiBadge>
            <code class="text-xs text-mut">{{ LEGACY_ORIGIN }}</code>
          </div>
        </div>
        <div class="rounded-card border border-line bg-bg p-3.5 space-y-1">
          <p class="text-xs text-mut">后端版本</p>
          <p class="font-medium">{{ versionQuery.data.value?.version_display || versionQuery.data.value?.version || '—' }}</p>
        </div>
        <div class="rounded-card border border-line bg-bg p-3.5 space-y-1">
          <p class="text-xs text-mut">Tela 视频引擎</p>
          <div class="flex items-center gap-2">
            <UiBadge :tone="telaInfo.ready ? 'ok' : 'warn'">
              {{ telaInfo.ready ? '就绪' : '未就绪 / 未安装' }}
            </UiBadge>
            <span class="text-xs text-mut">{{ String(telaInfo.api_url || '') }}</span>
          </div>
        </div>
        <div class="rounded-card border border-line bg-bg p-3.5 space-y-1">
          <p class="text-xs text-mut">主机内存</p>
          <p class="font-medium">{{ ramSummary }}</p>
        </div>
      </div>
    </section>

    <!-- Collapsible Advanced Section -->
    <section class="rounded-[18px] border border-line bg-panel overflow-hidden">
      <button
        type="button"
        class="flex w-full items-center justify-between px-5 py-4 text-left font-semibold transition-colors hover:bg-wash/40"
        @click="advancedOpen = !advancedOpen"
      >
        <span>高级选项（增强器开关与旧版兼容入口）</span>
        <ChevronDown :class="['h-4 w-4 transition-transform', advancedOpen ? 'rotate-180' : '']" />
      </button>

      <div v-if="advancedOpen" class="space-y-5 border-t border-line p-5">
        <div class="space-y-3">
          <h3 class="text-sm font-semibold">增强器状态（注意：后端若仅探测 venv 存在可能高估未安装项）</h3>
          <div class="grid gap-3 md:grid-cols-2">
            <div
              v-for="e in enhancers"
              :key="e.enhancer_id"
              class="flex items-start justify-between gap-3 rounded-card border border-line bg-bg p-3 text-xs"
            >
              <div class="min-w-0 space-y-1">
                <p class="font-medium text-ink">{{ e.label_zh }}</p>
                <p class="text-mut">模式：{{ e.effective_mode || '—' }} · {{ e.license || '' }}</p>
              </div>
              <UiButton :variant="e.enabled ? 'subtle' : 'outline'" size="sm" @click="toggleEnhancer(e.enhancer_id, !e.enabled)">
                {{ e.enabled ? '已开' : '启用' }}
              </UiButton>
            </div>
          </div>
        </div>

        <div class="space-y-2 border-t border-line pt-4">
          <h3 class="text-sm font-semibold">旧版兼容入口（新标签打开 {{ LEGACY_ORIGIN }}）</h3>
          <div class="flex flex-wrap gap-2">
            <UiButton
              v-for="item in compatLinks"
              :key="item.path"
              variant="outline"
              size="sm"
              @click="openLegacy(item.path)"
            >
              {{ item.label }}
              <ExternalLink class="h-3.5 w-3.5" />
            </UiButton>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { ArrowLeft, Pause, Play, RefreshCw, Square } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { formatTime } from '@/lib/utils'
import { useEpisodeContext } from './episodeContext'

const ctx = useEpisodeContext()

const router = useRouter()
const queryClient = useQueryClient()
const opError = shallowRef('')
const opInfo = shallowRef('')
const busy = shallowRef(false)

const dagQuery = useQuery({
  queryKey: computed(() => qk.episodeDag(ctx.episodeId.value)),
  queryFn: ({ signal }) => v16Api.getDag(ctx.episodeId.value, signal),
})

const enhancersQuery = useQuery({
  queryKey: qk.enhancers(),
  queryFn: ({ signal }) => v16Api.enhancers(signal),
})

const nodes = computed(() => dagQuery.data.value?.nodes ?? [])
const runs = computed(() => dagQuery.data.value?.runs ?? [])
const enhancers = computed(() => enhancersQuery.data.value?.enhancers ?? [])

async function controlRun(runId: string, action: 'pause' | 'cancel' | 'resume') {
  busy.value = true
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.controlRun(runId, action)
    opInfo.value = `已对运行 ${runId} 发送 ${action} 指令（协同式停止会在当前安全边界生效）。`
    await dagQuery.refetch()
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '控制失败'
  } finally {
    busy.value = false
  }
}

async function toggleEnhancer(id: string, next: boolean) {
  opError.value = ''
  opInfo.value = ''
  try {
    await v16Api.toggleEnhancer(id, next)
    opInfo.value = `增强器 ${id} 已${next ? '启用' : '关闭'}。`
    await queryClient.invalidateQueries({ queryKey: qk.enhancers() })
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '切换失败'
  }
}

function closeWorkflow() {
  const stage = ctx.lastShotId.value ? 'storyboard' : 'review'
  void router.push(`/studio/episodes/${ctx.episodeId.value}/${stage}`)
}
</script>

<template>
  <div class="space-y-6">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-xl font-bold">高级工作流与 DAG</h1>
        <p class="text-xs text-mut">非必经视图；关闭后返回同一镜头与播放位置。</p>
      </div>
      <div class="flex gap-2">
        <UiButton variant="outline" size="sm" @click="dagQuery.refetch()">
          <RefreshCw class="h-3.5 w-3.5" />
          刷新
        </UiButton>
        <UiButton variant="subtle" size="sm" @click="closeWorkflow">
          <ArrowLeft class="h-3.5 w-3.5" />
          返回编辑
        </UiButton>
      </div>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="info" :message="opInfo" />

    <!-- DAG Runs -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <h2 class="text-base font-semibold">最近运行记录 ({{ runs.length }})</h2>
      <p v-if="!runs.length" class="text-sm text-mut">当前剧集尚无 DAG 运行记录。</p>
      <div v-else class="space-y-2.5">
        <div
          v-for="r in runs"
          :key="r.run_id"
          class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-line bg-bg px-4 py-3 text-sm"
        >
          <div class="min-w-0">
            <div class="flex flex-wrap items-center gap-2">
              <code class="text-xs text-acc">{{ r.run_id }}</code>
              <UiBadge :tone="r.status === 'succeeded' ? 'ok' : r.status === 'failed' ? 'danger' : 'warn'">
                {{ r.status }}
              </UiBadge>
            </div>
            <p class="mt-1 text-xs text-mut">
              更新：{{ formatTime(r.updated_at || r.created_at) }}
              <template v-if="r.error_text"> · 错误：{{ r.error_text }}</template>
            </p>
          </div>
          <div class="flex items-center gap-1.5">
            <UiButton v-if="r.status === 'running'" variant="outline" size="sm" :disabled="busy" @click="controlRun(r.run_id, 'pause')">
              <Pause class="h-3.5 w-3.5" />
              暂停
            </UiButton>
            <UiButton v-if="r.status === 'running'" variant="danger" size="sm" :disabled="busy" @click="controlRun(r.run_id, 'cancel')">
              <Square class="h-3.5 w-3.5" />
              取消
            </UiButton>
            <UiButton
              v-if="r.status === 'paused' || r.status === 'failed' || r.status === 'cancelled'"
              variant="subtle"
              size="sm"
              :disabled="busy"
              @click="controlRun(r.run_id, 'resume')"
            >
              <Play class="h-3.5 w-3.5" />
              恢复
            </UiButton>
          </div>
        </div>
      </div>
    </section>

    <!-- DAG Nodes -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <h2 class="text-base font-semibold">DAG 节点清单 ({{ nodes.length }})</h2>
      <p v-if="!nodes.length" class="text-sm text-mut">尚未生成 DAG 节点（完成分镜规划后自动构建）。</p>
      <div v-else class="overflow-x-auto">
        <table class="w-full text-left text-xs">
          <thead>
            <tr class="border-b border-line text-mut">
              <th class="py-2 pr-3 font-medium">节点</th>
              <th class="py-2 pr-3 font-medium">类型</th>
              <th class="py-2 pr-3 font-medium">说明</th>
              <th class="py-2 pr-3 font-medium">依赖</th>
              <th class="py-2 font-medium">预估耗时</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="n in nodes" :key="n.node_id" class="border-b border-line/60">
              <td class="py-2 pr-3 font-mono text-acc">{{ n.node_id }}</td>
              <td class="py-2 pr-3">{{ n.node_type }}</td>
              <td class="py-2 pr-3">{{ n.label_zh }}</td>
              <td class="py-2 pr-3 text-mut">{{ n.depends_on.length ? n.depends_on.join(', ') : '—' }}</td>
              <td class="py-2 text-mut">{{ n.estimated_cost_s != null ? `${n.estimated_cost_s}s` : '—' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Enhancers -->
    <section class="rounded-[18px] border border-line bg-panel p-5 space-y-3">
      <h2 class="text-base font-semibold">增强器开关（按后端实况报告）</h2>
      <div class="grid gap-3 md:grid-cols-2">
        <div
          v-for="e in enhancers"
          :key="e.enhancer_id"
          class="flex items-start justify-between gap-3 rounded-card border border-line bg-bg p-3.5 text-sm"
        >
          <div class="min-w-0 space-y-1">
            <p class="font-medium">{{ e.label_zh }}</p>
            <p class="text-xs text-mut">模式：{{ e.effective_mode || '未知' }} · 二进制：{{ e.binary_ready ? '检测到' : '未就绪' }}</p>
            <p v-if="e.note_zh" class="text-xs text-mut">{{ e.note_zh }}</p>
          </div>
          <UiButton
            :variant="e.enabled ? 'subtle' : 'outline'"
            size="sm"
            @click="toggleEnhancer(e.enhancer_id, !e.enabled)"
          >
            {{ e.enabled ? '已启用' : '启用' }}
          </UiButton>
        </div>
      </div>
    </section>
  </div>
</template>

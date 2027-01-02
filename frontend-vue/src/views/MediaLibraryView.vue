<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { FolderOpen, ShieldCheck } from 'lucide-vue-next'
import { computed, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError, mediaUrl } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { DownloadJob } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDialog from '@/components/ui/UiDialog.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import OnlineMediaSearch from '@/features/materials/OnlineMediaSearch.vue'

const { defaultTab = 'production' } = defineProps<{
  defaultTab?: 'production' | 'reference'
}>()

const route = useRoute()
const router = useRouter()
const tab = shallowRef<'production' | 'reference' | 'vault'>(defaultTab)

const extractOpen = shallowRef(false)
const extractTarget = shallowRef<DownloadJob | null>(null)
const licenseScope = shallowRef('')
const licenseConfirmed = shallowRef(false)
const extractBusy = shallowRef(false)

const bindOpen = shallowRef(false)
const bindVaultId = shallowRef('')
const bindEpisodeId = shallowRef('')
const bindRoleTag = shallowRef<'environment_plate' | 'color_style_board' | 'character_makeup'>('environment_plate')
const opError = shallowRef('')
const opInfo = shallowRef('')

const vaultQuery = useQuery({
  queryKey: qk.vault(),
  queryFn: ({ signal }) => v16Api.listVault(signal),
})

const episodesQuery = useQuery({
  queryKey: qk.episodes(),
  queryFn: ({ signal }) => v16Api.listEpisodes(signal),
})

const statsQuery = useQuery({
  queryKey: qk.stats(),
  queryFn: ({ signal }) => v16Api.stats(signal),
})

const vaultItems = computed(() => vaultQuery.data.value ?? [])
const episodes = computed(() => (episodesQuery.data.value ?? []).filter((e) => !e.in_trash))

watch(
  () => route.path,
  (p) => {
    if (p.includes('/references')) tab.value = 'reference'
    else if (tab.value === 'reference') tab.value = 'production'
  },
)

function switchTab(next: 'production' | 'reference' | 'vault') {
  tab.value = next
  if (next === 'reference' && route.path !== '/studio/references') void router.replace('/studio/references')
  if (next === 'production' && route.path !== '/studio/media') void router.replace('/studio/media')
}

function openExtract(dl: DownloadJob) {
  extractTarget.value = dl
  licenseScope.value = ''
  licenseConfirmed.value = false
  extractOpen.value = true
}

async function confirmExtract() {
  if (!extractTarget.value || !licenseConfirmed.value || licenseScope.value.trim().length < 2) return
  extractBusy.value = true
  opError.value = ''
  try {
    const job = await v16Api.extractAssets({
      download_id: extractTarget.value.dl_id,
      origin_platform: extractTarget.value.provider,
      origin_url: extractTarget.value.source_url,
      license_scope: licenseScope.value.trim(),
      title_prefix: extractTarget.value.title || '',
    })
    extractOpen.value = false
    opInfo.value = `已提交三合一提取任务 ${job.job_id}，完成后会出现在「已提取资产库」。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '提取失败'
  } finally {
    extractBusy.value = false
  }
}

function openBind(vaultId: string) {
  bindVaultId.value = vaultId
  bindEpisodeId.value = episodes.value[0]?.episode_id || ''
  bindOpen.value = true
}

async function confirmBind() {
  if (!bindEpisodeId.value || !bindVaultId.value) return
  opError.value = ''
  try {
    await v16Api.bindAsset(bindEpisodeId.value, { vault_id: bindVaultId.value, role_tag: bindRoleTag.value })
    bindOpen.value = false
    opInfo.value = `已将素材 ${bindVaultId.value} 绑定至剧集 ${bindEpisodeId.value}。`
  } catch (err) {
    opError.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '绑定失败'
  }
}
</script>

<template>
  <div class="space-y-6 pb-8">
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 class="text-2xl font-bold">素材库</h1>
        <p class="mt-0.5 text-sm text-mut">独立素材库支持纯下载（零建项目、零推理）；提取与绑定前必须确认授权。</p>
      </div>
      <div v-if="statsQuery.data.value" class="flex flex-wrap gap-2 text-xs">
        <UiBadge tone="neutral">剧集 {{ statsQuery.data.value.v16_episodes }}</UiBadge>
        <UiBadge tone="neutral">推理 {{ statsQuery.data.value.inference_requests_total }}</UiBadge>
        <UiBadge tone="neutral">直下 {{ statsQuery.data.value.direct_download_jobs }}</UiBadge>
      </div>
    </div>

    <div class="flex flex-wrap items-center gap-2 border-b border-line pb-3">
      <UiButton :variant="tab === 'production' ? 'subtle' : 'ghost'" size="sm" @click="switchTab('production')">
        生产素材 (/studio/media)
      </UiButton>
      <UiButton :variant="tab === 'reference' ? 'subtle' : 'ghost'" size="sm" @click="switchTab('reference')">
        视觉参考 (/studio/references)
      </UiButton>
      <UiButton :variant="tab === 'vault' ? 'subtle' : 'ghost'" size="sm" @click="switchTab('vault')">
        已提取资产库 ({{ vaultItems.length }})
      </UiButton>
    </div>

    <UiAlertBanner v-if="opError" tone="danger" :message="opError" />
    <UiAlertBanner v-if="opInfo" tone="ok" :message="opInfo" />

    <OnlineMediaSearch
      v-if="tab !== 'vault'"
      :kind="tab === 'reference' ? 'reference' : 'video'"
      @completed-download="openExtract"
    />

    <template v-else>
      <div v-if="vaultQuery.isLoading.value" class="py-10 text-center text-sm text-mut">正在加载资产库…</div>
      <UiEmptyState
        v-else-if="!vaultItems.length"
        title="已提取资产库为空"
        description="先在「生产素材」或「视觉参考」下载授权视频，点击「提取资产」并确认授权后会保存在此处。"
        :icon="FolderOpen"
      />
      <div v-else class="grid gap-4 min-[651px]:grid-cols-2 min-[901px]:grid-cols-3">
        <article
          v-for="item in vaultItems"
          :key="item.vault_id"
          class="flex flex-col gap-3 rounded-[16px] border border-line bg-panel p-3"
        >
          <img
            :src="mediaUrl(`/api/v16/vault/${item.vault_id}/thumb`)"
            :alt="item.title || item.vault_id"
            class="aspect-[1.6] w-full rounded-card bg-[#14131a] object-contain"
          />
          <div class="space-y-1">
            <h3 class="truncate text-sm font-medium">{{ item.title || item.vault_id }}</h3>
            <p class="truncate text-xs text-mut">{{ item.origin_platform || '本地' }} · {{ item.license_scope || '未标注' }}</p>
          </div>
          <UiButton variant="subtle" size="sm" :disabled="!episodes.length" @click="openBind(item.vault_id)">
            绑定到剧集
          </UiButton>
        </article>
      </div>
    </template>

    <UiDialog v-model:open="extractOpen" title="提取前授权确认" description="提取生产参考资产前，请明确登记素材来源与授权范围。">
      <div class="space-y-4">
        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">授权范围说明（必填，至少 2 字）</span>
          <input v-model="licenseScope" type="text" placeholder="例如：原创自拍 / CC-BY / 课堂演示授权" class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm" />
        </label>
        <label class="flex items-start gap-2 text-sm">
          <input v-model="licenseConfirmed" type="checkbox" class="mt-1 accent-[var(--acc)]" />
          <span>我确认拥有该视频的使用授权，同意仅在本地提取生产参考资产。</span>
        </label>
        <div class="flex justify-end gap-2">
          <UiButton variant="outline" @click="extractOpen = false">取消</UiButton>
          <UiButton variant="go" :disabled="!licenseConfirmed || licenseScope.trim().length < 2 || extractBusy" @click="confirmExtract">
            <ShieldCheck class="h-4 w-4" />确认并提取
          </UiButton>
        </div>
      </div>
    </UiDialog>

    <UiDialog v-model:open="bindOpen" title="绑定资产到剧集">
      <div class="space-y-4">
        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">目标剧集</span>
          <select v-model="bindEpisodeId" class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm">
            <option v-for="ep in episodes" :key="ep.episode_id" :value="ep.episode_id">{{ ep.title }} ({{ ep.episode_id }})</option>
          </select>
        </label>
        <label class="block space-y-1 text-sm">
          <span class="text-xs text-mut">资产用途</span>
          <select v-model="bindRoleTag" class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm">
            <option value="environment_plate">环境母板</option>
            <option value="color_style_board">画风色板</option>
            <option value="character_makeup">角色定妆（仅非二维木偶系列）</option>
          </select>
        </label>
        <div class="flex justify-end gap-2">
          <UiButton variant="outline" @click="bindOpen = false">取消</UiButton>
          <UiButton variant="go" @click="confirmBind">确认绑定</UiButton>
        </div>
      </div>
    </UiDialog>
  </div>
</template>

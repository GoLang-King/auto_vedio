<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { Check, FolderOpen, Upload } from 'lucide-vue-next'
import { computed, ref, shallowRef } from 'vue'
import { useRouter } from 'vue-router'
import { mediaUrl } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { VaultItem } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiBadge from '@/components/ui/UiBadge.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDrawer from '@/components/ui/UiDrawer.vue'
import UiEmptyState from '@/components/ui/UiEmptyState.vue'
import type { AttachedAsset } from '@/stores/drafts'

const open = defineModel<boolean>('open', { required: true })

const { episodeId = '', modeLabel = '当前创作', submitError = '' } = defineProps<{
  episodeId?: string
  modeLabel?: string
  submitError?: string
}>()

const emit = defineEmits<{
  confirm: [payload: { assets: AttachedAsset[]; roleTag: 'character_makeup' | 'environment_plate' | 'color_style_board' }]
}>()

const router = useRouter()
const activeTab = shallowRef<'vault' | 'local'>('vault')
const selectedVaultIds = ref<string[]>([])
const localFiles = ref<AttachedAsset[]>([])
const roleTag = shallowRef<'character_makeup' | 'environment_plate' | 'color_style_board'>('environment_plate')

const vaultQuery = useQuery({
  queryKey: qk.vault(),
  queryFn: ({ signal }) => v16Api.listVault(signal),
  enabled: computed(() => open.value),
})

const vaultItems = computed<VaultItem[]>(() => vaultQuery.data.value ?? [])

function toggleVault(id: string) {
  if (selectedVaultIds.value.includes(id)) {
    selectedVaultIds.value = selectedVaultIds.value.filter((x) => x !== id)
  } else {
    selectedVaultIds.value = [...selectedVaultIds.value, id]
  }
}

function handleLocalFiles(ev: Event) {
  const input = ev.target as HTMLInputElement
  const list = input.files ? Array.from(input.files) : []
  for (const file of list) {
    const id = `local:${file.name}:${file.size}:${file.lastModified}`
    if (!localFiles.value.some((x) => x.id === id)) {
      localFiles.value.push({
        id,
        name: file.name,
        source: 'local',
        mime: file.type,
      })
    }
  }
  input.value = ''
}

function removeLocal(id: string) {
  localFiles.value = localFiles.value.filter((x) => x.id !== id)
}

const totalSelected = computed(() => selectedVaultIds.value.length + localFiles.value.length)

function onCancel() {
  selectedVaultIds.value = []
  localFiles.value = []
  open.value = false
}

function onConfirm() {
  const picked: AttachedAsset[] = [
    ...localFiles.value,
    ...selectedVaultIds.value.map((vid) => {
      const rec = vaultItems.value.find((v) => v.vault_id === vid)
      return {
        id: `vault:${vid}`,
        name: rec?.title || vid,
        source: 'vault' as const,
        vaultId: vid,
        roleTag: roleTag.value,
      }
    }),
  ]
  if (!picked.length) {
    open.value = false
    return
  }
  emit('confirm', { assets: picked, roleTag: roleTag.value })
}

function goMediaLibrary() {
  open.value = false
  void router.push('/studio/media')
}
</script>

<template>
  <UiDrawer
    v-model:open="open"
    title="添加素材"
    :description="`绑定目标：${episodeId ? `剧集 ${episodeId}` : modeLabel}。取消或按 Esc 不会写入任何数据。`"
  >
    <div class="space-y-4">
      <UiAlertBanner v-if="submitError" tone="danger" title="绑定失败，已保留选择" :message="submitError" />

      <div class="flex flex-wrap items-center gap-2 border-b border-line pb-3">
        <UiButton
          :variant="activeTab === 'vault' ? 'subtle' : 'ghost'"
          size="sm"
          @click="activeTab = 'vault'"
        >
          已提取资产库 ({{ vaultItems.length }})
        </UiButton>
        <UiButton
          v-if="!episodeId && modeLabel !== '首页创作草稿'"
          :variant="activeTab === 'local' ? 'subtle' : 'ghost'"
          size="sm"
          @click="activeTab = 'local'"
        >
          本地文件 ({{ localFiles.length }})
        </UiButton>
        <div class="flex-1" />
        <UiButton variant="outline" size="sm" @click="goMediaLibrary">
          打开完整素材库 →
        </UiButton>
      </div>

      <div v-if="episodeId || modeLabel === '首页创作草稿'" class="flex flex-wrap items-center gap-2 rounded-card border border-line bg-panel p-3 text-sm">
        <span class="text-mut">绑定用途：</span>
        <select
          v-model="roleTag"
          aria-label="绑定用途"
          class="rounded-control border border-line bg-bg px-3 py-1.5 text-sm text-ink"
        >
          <option value="environment_plate">环境母板 (environment_plate)</option>
          <option value="color_style_board">画风色板 (color_style_board)</option>
          <option v-if="episodeId" value="character_makeup">角色定妆 (仅非二维木偶系列)</option>
        </select>
      </div>

      <template v-if="activeTab === 'vault'">
        <div v-if="vaultQuery.isLoading.value" class="py-10 text-center text-sm text-mut">
          正在读取资产库…
        </div>
        <UiEmptyState
          v-else-if="vaultQuery.isError.value"
          title="资产库读取失败"
          :description="vaultQuery.error.value?.message || '请稍后重试'"
        >
          <template #actions>
            <UiButton variant="outline" size="sm" @click="vaultQuery.refetch()">重试</UiButton>
          </template>
        </UiEmptyState>
        <UiEmptyState
          v-else-if="!vaultItems.length"
          title="暂无已提取素材"
          description="前往素材库检索并下载授权视频，完成三合一提取后即可在此一键绑定。"
          :icon="FolderOpen"
        >
          <template #actions>
            <UiButton variant="subtle" size="sm" @click="goMediaLibrary">去素材库提取</UiButton>
          </template>
        </UiEmptyState>
        <div v-else class="grid gap-3 sm:grid-cols-2">
          <button
            v-for="item in vaultItems"
            :key="item.vault_id"
            type="button"
            :class="[
              'flex items-center gap-3 rounded-card border p-2.5 text-left transition-colors',
              selectedVaultIds.includes(item.vault_id)
                ? 'border-acc bg-wash/60'
                : 'border-line bg-panel hover:border-acc/40',
            ]"
            @click="toggleVault(item.vault_id)"
          >
            <img
              :src="mediaUrl(`/api/v16/vault/${item.vault_id}/thumb`)"
              :alt="item.title || item.vault_id"
              class="h-14 w-14 shrink-0 rounded-lg bg-bg object-cover"
            />
            <div class="min-w-0 flex-1">
              <p class="truncate text-sm font-medium">{{ item.title || item.vault_id }}</p>
              <p class="truncate text-xs text-mut">{{ item.origin_platform || '本地' }} · {{ item.license_scope || '授权未标注' }}</p>
              <UiBadge v-if="item.role_tag" tone="neutral" class="mt-1">{{ item.role_tag }}</UiBadge>
            </div>
            <span
              v-if="selectedVaultIds.includes(item.vault_id)"
              class="inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-acc text-[var(--acc-ink)]"
            >
              <Check class="h-3.5 w-3.5" />
            </span>
          </button>
        </div>
      </template>

      <template v-else>
        <label class="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-[16px] border border-dashed border-line bg-panel p-8 text-center transition-colors hover:border-acc/60 hover:bg-wash/30">
          <Upload class="h-7 w-7 text-acc" />
          <span class="text-sm font-medium">选择本地视频、图片或音频（支持多选）</span>
          <span class="text-xs text-mut">首页暂仅记录文件名与草稿关联；实际上传请进入对应工作台完成。</span>
          <input
            type="file"
            multiple
            accept="video/*,image/*,audio/*"
            class="sr-only"
            @change="handleLocalFiles"
          />
        </label>
        <ul v-if="localFiles.length" class="space-y-2">
          <li
            v-for="f in localFiles"
            :key="f.id"
            class="flex items-center justify-between gap-2 rounded-control border border-line bg-panel px-3 py-2 text-sm"
          >
            <span class="truncate">{{ f.name }}</span>
            <UiButton variant="ghost" size="sm" @click="removeLocal(f.id)">移除</UiButton>
          </li>
        </ul>
      </template>
    </div>

    <template #footer>
      <UiButton variant="outline" @click="onCancel">取消</UiButton>
      <UiButton variant="go" :disabled="!totalSelected" @click="onConfirm">
        确认添加{{ totalSelected ? ` (${totalSelected})` : '' }}
      </UiButton>
    </template>
  </UiDrawer>
</template>

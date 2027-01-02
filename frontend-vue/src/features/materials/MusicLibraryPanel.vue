<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Music, Plus, RefreshCw } from 'lucide-vue-next'
import { computed, shallowRef } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type MusicLibraryItem } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'

const queryClient = useQueryClient()
const session = useWorkbenchSession()
const rightsConfirmed = shallowRef(false)
const busyId = shallowRef('')
const errText = shallowRef('')
const infoText = shallowRef('')

const libQuery = useQuery({
  queryKey: qk.musicLibrary(),
  queryFn: ({ signal }) => workbenchApi.listMusicLibrary(signal),
})

const items = computed<MusicLibraryItem[]>(() => libQuery.data.value?.results ?? [])

async function adoptTrack(track: MusicLibraryItem) {
  errText.value = ''
  infoText.value = ''
  if (!rightsConfirmed.value) {
    errText.value = '请先勾选使用权确认，再将配乐采用到项目。'
    return
  }
  busyId.value = track.music_id
  try {
    const pid = await session.ensureProject()
    const asset = await workbenchApi.adoptMusic(pid, {
      music_id: track.music_id,
      rights_confirmed: true,
    })
    await workbenchApi.bindAsset(pid, asset.id, 'music', 'project')
    await queryClient.invalidateQueries({ queryKey: qk.wbAssets(pid) })
    infoText.value = `已采用配乐「${track.name}」。`
  } catch (err) {
    errText.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '采用配乐失败'
  } finally {
    busyId.value = ''
  }
}
</script>

<template>
  <div class="space-y-3 text-xs">
    <div class="flex items-center justify-between gap-2">
      <span class="flex items-center gap-1.5 font-medium text-ink">
        <Music class="h-3.5 w-3.5 text-acc" />
        本地音乐库 ({{ items.length }})
      </span>
      <UiButton variant="ghost" size="sm" @click="libQuery.refetch()">
        <RefreshCw class="h-3 w-3" />
        刷新
      </UiButton>
    </div>

    <label
      class="flex items-start gap-2 rounded-control border px-2.5 py-2"
      :class="rightsConfirmed ? 'border-[var(--ok)]/40 bg-[var(--ok-wash)]' : 'border-[var(--warn)]/40 bg-[var(--warn-wash)]'"
    >
      <input v-model="rightsConfirmed" type="checkbox" class="mt-0.5 accent-[var(--acc)]" />
      <span>确认该音乐具备本项目使用权</span>
    </label>

    <UiAlertBanner v-if="errText" tone="danger" :message="errText" />
    <p v-if="infoText" class="text-[11px] text-[var(--ok)]">{{ infoText }}</p>

    <div v-if="libQuery.isLoading.value" class="py-4 text-center text-mut">正在加载音乐库…</div>
    <p v-else-if="!items.length" class="rounded-card border border-dashed border-line p-4 text-center text-mut">
      本地音乐库暂无缓存曲目
    </p>
    <div v-else class="space-y-2">
      <div
        v-for="m in items"
        :key="m.music_id"
        class="space-y-1.5 rounded-card border border-line bg-bg p-2.5"
      >
        <p class="truncate font-medium">{{ m.name }} · <span class="text-mut">{{ m.artist || '未知作者' }}</span></p>
        <audio :src="`/api/crawler/music/file/${encodeURIComponent(m.music_id)}`" controls preload="metadata" class="w-full" />
        <UiButton variant="subtle" size="sm" :disabled="busyId === m.music_id" @click="adoptTrack(m)">
          <Plus class="h-3 w-3" />
          采用配乐
        </UiButton>
      </div>
    </div>
  </div>
</template>

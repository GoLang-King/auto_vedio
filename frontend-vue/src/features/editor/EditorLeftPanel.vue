<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import {
  Clock,
  Eye,
  FolderOpen,
  Music,
  Search,
  Users,
} from 'lucide-vue-next'
import { computed } from 'vue'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset, type WorkbenchProjectSummary } from '@/api/workbench'
import AssetUploadZone from '@/features/materials/AssetUploadZone.vue'
import MusicLibraryPanel from '@/features/materials/MusicLibraryPanel.vue'
import OnlineMediaSearch from '@/features/materials/OnlineMediaSearch.vue'
import ProjectAssetList from '@/features/materials/ProjectAssetList.vue'
import ReferencePanel from '@/features/references/ReferencePanel.vue'
import { useWorkbenchSession } from '@/features/sessions/useWorkbenchSession'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'
import { formatTime } from '@/lib/utils'

const store = useWorkbenchStore()
const session = useWorkbenchSession()

const pid = computed(() => store.current.activeProjectId)
const wb = computed(() => store.activeWorkbench)

const assetsQuery = useQuery({
  queryKey: computed(() => qk.wbAssets(pid.value || 'none')),
  queryFn: ({ signal }) => workbenchApi.listAssets(pid.value, signal),
  enabled: computed(() => Boolean(pid.value)),
})

const projectsQuery = useQuery({
  queryKey: computed(() => qk.wbProjects(wb.value)),
  queryFn: ({ signal }) => workbenchApi.listProjects(wb.value, signal),
})

const assets = computed<WorkbenchAsset[]>(() => assetsQuery.data.value ?? [])
const projects = computed<WorkbenchProjectSummary[]>(() => projectsQuery.data.value ?? [])

const bible = computed(() => {
  const layers = (store.current.promptTimeline?.state?.layers ?? {}) as Record<string, Record<string, Array<Record<string, unknown>>>>
  return layers['4_character_scene_bible'] ?? {}
})

const tabs = [
  { key: 'assets', label: '素材', icon: FolderOpen },
  { key: 'search', label: '检索', icon: Search },
  { key: 'references', label: '参考', icon: Eye },
  { key: 'cast', label: '角色', icon: Users },
  { key: 'music', label: '音乐', icon: Music },
  { key: 'history', label: '历史', icon: Clock },
] as const
</script>

<template>
  <aside
    aria-label="左侧资源面板"
    class="flex min-h-0 flex-col border-b border-line bg-panel lg:h-full lg:w-[310px] lg:shrink-0 lg:border-b-0 lg:border-r"
  >
    <!-- Compact Icon+Label Tab Strip -->
    <nav class="grid grid-cols-6 gap-0.5 border-b border-line p-1.5">
      <button
        v-for="t in tabs"
        :key="t.key"
        type="button"
        :class="[
          'flex flex-col items-center gap-0.5 rounded-lg px-1 py-1.5 text-[11px] transition-colors',
          store.leftTab === t.key ? 'bg-wash text-acc font-medium' : 'text-mut hover:bg-wash/50 hover:text-ink',
        ]"
        @click="store.leftTab = t.key"
      >
        <component :is="t.icon" class="h-3.5 w-3.5" />
        <span>{{ t.label }}</span>
      </button>
    </nav>

    <!-- Scrollable Resource Body -->
    <div class="min-h-0 flex-1 space-y-4 overflow-y-auto p-3">
      <template v-if="store.leftTab === 'assets'">
        <AssetUploadZone :workbench="wb" compact />
        <div class="space-y-2 border-t border-line pt-3">
          <p class="text-xs font-semibold text-ink">项目素材 ({{ assets.filter((a) => a.kind !== 'music').length }})</p>
          <ProjectAssetList :project-id="pid" :assets="assets" filter-kind="media" />
        </div>
      </template>

      <template v-else-if="store.leftTab === 'search'">
        <OnlineMediaSearch
          kind="video"
          allow-adopt-to-project
          compact
          :adopt-purpose="wb === 'materials' ? 'source' : 'style'"
        />
      </template>

      <template v-else-if="store.leftTab === 'references'">
        <ReferencePanel :project-id="pid" />
      </template>

      <template v-else-if="store.leftTab === 'cast'">
        <div class="space-y-3 text-xs">
          <div v-for="[pool, label] in ([['characters', '角色'], ['scenes', '场景'], ['props', '道具']] as const)" :key="pool" class="space-y-1.5">
            <p class="font-semibold text-ink">{{ label }} ({{ bible[pool]?.length ?? 0 }})</p>
            <p v-if="!(bible[pool]?.length)" class="rounded border border-dashed border-line px-2.5 py-2 text-mut">暂无规划{{ label }}</p>
            <div v-for="item in bible[pool] || []" :key="String(item.id)" class="rounded-control border border-line bg-bg px-2.5 py-2">
              <p class="font-medium text-ink">{{ item.id }} · {{ item.name }}</p>
              <p v-if="item.description || item.appearance" class="mt-0.5 line-clamp-2 text-[11px] text-mut">
                {{ item.description || item.appearance }}
              </p>
            </div>
          </div>
        </div>
      </template>

      <template v-else-if="store.leftTab === 'music'">
        <MusicLibraryPanel />
        <div v-if="pid" class="space-y-2 border-t border-line pt-3">
          <p class="text-xs font-semibold text-ink">已采用音频</p>
          <ProjectAssetList :project-id="pid" :assets="assets" filter-kind="music" />
        </div>
      </template>

      <template v-else>
        <div class="space-y-2 text-xs">
          <p class="font-semibold text-ink">{{ wb === 'novel' ? '小说' : wb === 'production' ? '素材创作' : '智能剪辑' }}历史项目 ({{ projects.length }})</p>
          <div v-if="projectsQuery.isLoading.value" class="py-4 text-center text-mut">加载中…</div>
          <p v-else-if="!projects.length" class="rounded-card border border-dashed border-line p-4 text-center text-mut">
            当前工作台暂无历史项目
          </p>
          <button
            v-for="p in projects"
            :key="p.project_id"
            type="button"
            :class="[
              'w-full rounded-control border px-3 py-2 text-left transition-colors',
              pid === p.project_id ? 'border-acc bg-wash/50 text-acc' : 'border-line bg-bg hover:border-acc/40',
            ]"
            @click="session.openProject(p)"
          >
            <p class="truncate font-medium">{{ p.title || p.project_id }}</p>
            <p class="mt-0.5 truncate text-[11px] text-mut">{{ p.project_id }} · {{ formatTime(p.updated_at) }}</p>
          </button>
        </div>
      </template>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { Save } from 'lucide-vue-next'
import { computed, shallowRef, watch } from 'vue'
import { qk } from '@/api/queryKeys'
import { workbenchApi, type WorkbenchAsset } from '@/api/workbench'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'

const { projectId, sceneId, sceneName, assets = [] } = defineProps<{
  projectId: string
  sceneId: string
  sceneName: string
  assets?: WorkbenchAsset[]
}>()

const queryClient = useQueryClient()
const sceneTypes = [
  ['chinese_commercial_street', '白天商业街'],
  ['old_residential_compound', '老旧居民区'],
  ['ordinary_home_interior', '生活化室内'],
  ['night_public_road', '夜晚街道'],
  ['after_rain_city_street', '雨后街道'],
  ['natural_landscape', '自然风景'],
] as const

const sceneType = shallowRef('')
const plateId = shallowRef('')
const anchor = shallowRef('')
const saving = shallowRef(false)
const errText = shallowRef('')
const infoText = shallowRef('')

const scenesQuery = useQuery({
  queryKey: computed(() => qk.wbEnvScenes(projectId)),
  queryFn: ({ signal }) => workbenchApi.getEnvironmentScenes(projectId, signal),
  enabled: computed(() => Boolean(projectId)),
})

const imageAssets = computed(() => assets.filter((a) => a.kind === 'image'))

watch(
  () => scenesQuery.data.value?.[sceneId],
  (saved) => {
    if (!saved) return
    sceneType.value = saved.environment.scene_type
    plateId.value = saved.plate.id
    anchor.value = saved.continuity_anchor
  },
  { immediate: true },
)

async function save() {
  if (!projectId || !sceneType.value || !plateId.value || anchor.value.trim().length < 12) {
    errText.value = '请选择场景类型、空场景母板，并填写至少 12 字连续性锚点说明。'
    return
  }
  saving.value = true
  errText.value = ''
  infoText.value = ''
  try {
    await workbenchApi.putEnvironmentScene(projectId, sceneId, {
      scene_type: sceneType.value,
      plate_id: plateId.value,
      continuity_anchor: anchor.value.trim(),
      portrait_ids: {},
      prop_ids: {},
    })
    await queryClient.invalidateQueries({ queryKey: qk.wbEnvScenes(projectId) })
    infoText.value = `「${sceneName}」环境母板已保存。`
  } catch (err) {
    errText.value = err instanceof Error ? err.message : '保存场景母板失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="space-y-2.5 rounded-card border border-line bg-bg p-3 text-xs">
    <p class="font-medium text-ink">环境母板与连续性 · {{ sceneName }}</p>
    <UiAlertBanner v-if="errText" tone="danger" :message="errText" />
    <p v-if="infoText" class="text-[var(--ok)]">{{ infoText }}</p>

    <div class="grid gap-2 sm:grid-cols-2">
      <select v-model="sceneType" aria-label="资产场景类型" class="rounded-control border border-line bg-panel px-2 py-1.5 text-ink">
        <option value="">选择场景类型</option>
        <option v-for="[k, l] in sceneTypes" :key="k" :value="k">{{ l }}</option>
      </select>
      <select v-model="plateId" aria-label="空场景母板" class="rounded-control border border-line bg-panel px-2 py-1.5 text-ink">
        <option value="">选择空场景母板图</option>
        <option v-for="img in imageAssets" :key="img.id" :value="img.id">{{ img.name }}</option>
      </select>
    </div>

    <input
      v-model="anchor"
      type="text"
      aria-label="场景连续性锚点"
      placeholder="说明门窗、道路、光源和固定物体的相对位置（至少 12 字）"
      class="w-full rounded-control border border-line bg-panel px-2.5 py-1.5 text-ink"
    />

    <UiButton variant="subtle" size="sm" :disabled="saving" @click="save">
      <Save class="h-3 w-3" />
      确认母板与锚点
    </UiButton>
  </div>
</template>

<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import { Save } from 'lucide-vue-next'
import { shallowRef, watch } from 'vue'
import { ApiError } from '@/api/http'
import { qk } from '@/api/queryKeys'
import { v16Api } from '@/api/v16'
import type { SeriesItem } from '@/api/schemas'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'
import UiDialog from '@/components/ui/UiDialog.vue'

const open = defineModel<boolean>('open', { required: true })

const { series } = defineProps<{
  series: SeriesItem | null
}>()

const emit = defineEmits<{
  saved: [updated: SeriesItem]
}>()

const queryClient = useQueryClient()
const titleZh = shallowRef('')
const descriptionZh = shallowRef('')
const extraJson = shallowRef('')
const saving = shallowRef(false)
const errText = shallowRef('')

watch(
  () => [open.value, series?.series_id] as const,
  ([isOpen]) => {
    if (!isOpen || !series) return
    titleZh.value = series.title_zh || ''
    descriptionZh.value = series.description_zh || ''
    extraJson.value = ''
    errText.value = ''
  },
  { immediate: true },
)

async function submit() {
  if (!series || saving.value) return
  errText.value = ''
  const patch: Record<string, unknown> = {}
  if (titleZh.value.trim()) patch.title_zh = titleZh.value.trim()
  if (descriptionZh.value.trim() !== (series.description_zh || '')) {
    patch.description_zh = descriptionZh.value.trim()
  }
  if (extraJson.value.trim()) {
    try {
      const parsed = JSON.parse(extraJson.value) as unknown
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        errText.value = '高级 JSON patch 必须是对象格式（例如 {"default_aspect": "9:16"}）'
        return
      }
      Object.assign(patch, parsed)
    } catch {
      errText.value = '高级 JSON 格式不正确，请检查引号和逗号。'
      return
    }
  }
  if (!Object.keys(patch).length) {
    errText.value = '没有需要保存的变更。'
    return
  }

  saving.value = true
  try {
    const updated = await v16Api.updateSeries(series.series_id, patch)
    await queryClient.invalidateQueries({ queryKey: qk.series() })
    emit('saved', updated)
    open.value = false
  } catch (err) {
    errText.value = err instanceof ApiError ? err.message : err instanceof Error ? err.message : '保存系列失败'
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <UiDialog
    v-model:open="open"
    :title="`编辑系列模板 · ${series?.series_id || ''}`"
    description="保存后会通过 POST /api/v16/series/{series_id} 生成新版本快照，可随时在版本对比中回滚。"
  >
    <div v-if="series" class="space-y-4">
      <UiAlertBanner v-if="errText" tone="danger" :message="errText" />

      <label class="block space-y-1 text-sm">
        <span class="text-xs text-mut">系列名称（title_zh）</span>
        <input
          v-model="titleZh"
          type="text"
          class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink outline-none focus:border-acc"
        />
      </label>

      <label class="block space-y-1 text-sm">
        <span class="text-xs text-mut">系列说明（description_zh）</span>
        <textarea
          v-model="descriptionZh"
          rows="3"
          class="w-full rounded-control border border-line bg-bg px-3 py-2 text-sm text-ink outline-none focus:border-acc"
        />
      </label>

      <label class="block space-y-1 text-sm">
        <span class="text-xs text-mut">高级字段 JSON Patch（可选）</span>
        <textarea
          v-model="extraJson"
          rows="3"
          placeholder='例如：{"style_notes": "偏暖色调校园质感"}'
          class="w-full rounded-control border border-line bg-bg px-3 py-2 font-mono text-xs text-ink outline-none focus:border-acc"
        />
      </label>

      <div class="flex justify-end gap-2 pt-2">
        <UiButton variant="outline" @click="open = false">取消</UiButton>
        <UiButton variant="go" :disabled="saving" @click="submit">
          <Save class="h-4 w-4" />
          {{ saving ? '保存中…' : '保存为新版本' }}
        </UiButton>
      </div>
    </div>
  </UiDialog>
</template>

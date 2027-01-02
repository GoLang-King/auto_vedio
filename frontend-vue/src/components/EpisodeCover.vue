<script setup lang="ts">
import { computed, shallowRef } from 'vue'
import { mediaUrl } from '@/api/http'
import PlaceholderArt from '@/components/ui/PlaceholderArt.vue'

const {
  episodeId,
  masterVideoUrl,
  previewUrl,
  badgeText,
} = defineProps<{
  episodeId: string
  masterVideoUrl?: string
  previewUrl?: string
  badgeText?: string
}>()

const imgFailed = shallowRef(false)
const resolvedPreview = computed(() => (previewUrl && !imgFailed.value ? mediaUrl(previewUrl) : ''))
</script>

<template>
  <div class="sv-art-box">
    <img
      v-if="resolvedPreview"
      :src="resolvedPreview"
      :alt="badgeText || '作品封面'"
      class="h-full w-full object-contain bg-[#14131a]"
      loading="lazy"
      @error="imgFailed = true"
    />
    <PlaceholderArt v-else :seed-key="episodeId" />
    <span
      v-if="masterVideoUrl"
      class="absolute left-2.5 top-2.5 rounded-md bg-[#111b] px-2 py-0.5 text-[11px] font-medium text-white backdrop-blur-sm"
    >
      已有成片
    </span>
    <span
      v-if="badgeText"
      class="absolute bottom-2.5 right-3 rounded-md bg-[#111b] px-2.5 py-0.5 text-xs text-white backdrop-blur-sm"
    >
      {{ badgeText }}
    </span>
  </div>
</template>

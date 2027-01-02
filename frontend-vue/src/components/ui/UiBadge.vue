<script setup lang="ts">
import { computed } from 'vue'
import { cn } from '@/lib/utils'

const { tone = 'neutral', class: className } = defineProps<{
  tone?: 'neutral' | 'accent' | 'ok' | 'warn' | 'danger'
  class?: string
}>()

const toneClass = computed(() => {
  switch (tone) {
    case 'accent':
      return 'bg-wash text-acc border-acc/30'
    case 'ok':
      return 'bg-[var(--ok-wash)] text-[var(--ok)] border-[var(--ok)]/30'
    case 'warn':
      return 'bg-[var(--warn-wash)] text-[var(--warn)] border-[var(--warn)]/30'
    case 'danger':
      return 'bg-[var(--danger-wash)] text-[var(--danger)] border-[var(--danger)]/30'
    default:
      return 'bg-panel text-mut border-line'
  }
})
</script>

<template>
  <span :class="cn('inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium whitespace-nowrap', toneClass, className)">
    <slot />
  </span>
</template>

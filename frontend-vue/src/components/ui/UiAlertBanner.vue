<script setup lang="ts">
import { AlertTriangle, CheckCircle2, Info, XCircle } from 'lucide-vue-next'
import { computed } from 'vue'
import { cn } from '@/lib/utils'

const { tone = 'info', title, message, class: className } = defineProps<{
  tone?: 'info' | 'warn' | 'danger' | 'ok'
  title?: string
  message: string
  class?: string
}>()

const meta = computed(() => {
  switch (tone) {
    case 'danger':
      return {
        cls: 'border-[var(--danger)]/40 bg-[var(--danger-wash)] text-[var(--danger)]',
        icon: XCircle,
      }
    case 'warn':
      return {
        cls: 'border-[var(--warn)]/40 bg-[var(--warn-wash)] text-[var(--warn)]',
        icon: AlertTriangle,
      }
    case 'ok':
      return {
        cls: 'border-[var(--ok)]/40 bg-[var(--ok-wash)] text-[var(--ok)]',
        icon: CheckCircle2,
      }
    default:
      return {
        cls: 'border-acc/35 bg-wash text-acc',
        icon: Info,
      }
  }
})
</script>

<template>
  <div role="status" :class="cn('flex items-start gap-3 rounded-card border px-4 py-3 text-sm', meta.cls, className)">
    <component :is="meta.icon" class="mt-0.5 h-4 w-4 shrink-0" />
    <div class="min-w-0 flex-1">
      <p v-if="title" class="font-semibold">{{ title }}</p>
      <p class="break-words text-ink/90">{{ message }}</p>
      <div v-if="$slots.actions" class="mt-2 flex flex-wrap gap-2">
        <slot name="actions" />
      </div>
    </div>
  </div>
</template>

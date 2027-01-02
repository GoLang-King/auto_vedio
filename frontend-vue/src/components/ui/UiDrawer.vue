<script setup lang="ts">
import {
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogOverlay,
  DialogPortal,
  DialogRoot,
  DialogTitle,
} from 'reka-ui'
import { X } from 'lucide-vue-next'
import { cn } from '@/lib/utils'

const open = defineModel<boolean>('open', { required: true })

const { title, description, class: className } = defineProps<{
  title: string
  description?: string
  class?: string
}>()
</script>

<template>
  <DialogRoot v-model:open="open">
    <DialogPortal>
      <DialogOverlay class="fixed inset-0 z-50 bg-[#05050ab8] backdrop-blur-[2px]" />
      <DialogContent
        :class="
          cn(
            'fixed bottom-0 right-0 top-0 z-50 flex w-[min(680px,96vw)] flex-col border-l border-line bg-bg text-ink shadow-2xl focus:outline-none',
            className,
          )
        "
      >
        <div class="flex shrink-0 items-start justify-between gap-4 border-b border-line px-6 py-4">
          <div class="min-w-0">
            <DialogTitle class="text-lg font-semibold text-ink">
              {{ title }}
            </DialogTitle>
            <DialogDescription v-if="description" class="mt-0.5 text-sm text-mut">
              {{ description }}
            </DialogDescription>
          </div>
          <DialogClose
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control text-mut transition-colors hover:bg-wash hover:text-acc"
            aria-label="关闭抽屉"
          >
            <X class="h-4 w-4" />
          </DialogClose>
        </div>
        <div class="min-h-0 flex-1 overflow-y-auto px-6 py-4">
          <slot />
        </div>
        <div v-if="$slots.footer" class="flex shrink-0 items-center justify-end gap-3 border-t border-line bg-panel px-6 py-3">
          <slot name="footer" />
        </div>
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

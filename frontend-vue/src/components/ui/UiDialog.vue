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
            'fixed left-1/2 top-1/2 z-50 w-[min(600px,94vw)] max-h-[88vh] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-[18px] border border-line bg-panel p-6 text-ink shadow-2xl focus:outline-none',
            className,
          )
        "
      >
        <div class="mb-4 flex items-start justify-between gap-4">
          <div class="min-w-0">
            <DialogTitle class="text-lg font-semibold text-ink">
              {{ title }}
            </DialogTitle>
            <DialogDescription v-if="description" class="mt-1 text-sm text-mut">
              {{ description }}
            </DialogDescription>
          </div>
          <DialogClose
            class="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control text-mut transition-colors hover:bg-wash hover:text-acc"
            aria-label="关闭"
          >
            <X class="h-4 w-4" />
          </DialogClose>
        </div>
        <slot />
      </DialogContent>
    </DialogPortal>
  </DialogRoot>
</template>

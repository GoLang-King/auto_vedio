<script setup lang="ts">
import { cva, type VariantProps } from 'class-variance-authority'
import { computed } from 'vue'
import { cn } from '@/lib/utils'

const buttonVariants = cva(
  'inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-control text-sm font-medium transition-colors focus-visible:outline-none disabled:pointer-events-none disabled:opacity-50',
  {
    variants: {
      variant: {
        default: 'bg-transparent text-ink hover:bg-wash hover:text-acc',
        go: 'sv-btn-go',
        outline: 'border border-line bg-transparent text-ink hover:bg-wash hover:text-acc hover:border-acc/40',
        panel: 'border border-line bg-panel text-ink hover:bg-wash hover:text-acc',
        subtle: 'bg-wash text-acc hover:brightness-110',
        danger: 'border border-[var(--danger)]/40 bg-[var(--danger-wash)] text-[var(--danger)] hover:brightness-110',
        ghost: 'text-mut hover:bg-wash hover:text-ink',
      },
      size: {
        sm: 'h-8 px-3 text-xs',
        default: 'h-10 px-4',
        lg: 'h-11 px-5 text-[15px]',
        icon: 'h-9 w-9 p-0',
      },
    },
    defaultVariants: {
      variant: 'default',
      size: 'default',
    },
  },
)

type ButtonVariants = VariantProps<typeof buttonVariants>

const { variant, size, type = 'button', class: className } = defineProps<{
  variant?: ButtonVariants['variant']
  size?: ButtonVariants['size']
  type?: 'button' | 'submit' | 'reset'
  disabled?: boolean
  class?: string
}>()

const classes = computed(() => cn(buttonVariants({ variant, size }), className))
</script>

<template>
  <button :type="type" :disabled="disabled" :class="classes">
    <slot />
  </button>
</template>

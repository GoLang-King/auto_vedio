<script setup lang="ts">
import { computed } from 'vue'

const { seedKey = 'default' } = defineProps<{
  seedKey?: string
}>()

const variant = computed(() => {
  let h = 0
  for (let i = 0; i < seedKey.length; i += 1) {
    h = (h * 31 + seedKey.charCodeAt(i)) >>> 0
  }
  return h % 3
})

const gradId = computed(() => `sv-ph-g-${variant.value}`)

const palette = computed(() => {
  const pals = [
    ['#584c98', '#fb8585', '#ffda89', '#292344'],
    ['#071735', '#135076', '#63cac9', '#071329'],
    ['#368aa2', '#bce1cd', '#ffdf92', '#114344'],
  ]
  return pals[variant.value]
})
</script>

<template>
  <svg viewBox="0 0 600 318" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
    <defs>
      <linearGradient :id="gradId" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0" :stop-color="palette[0]" />
        <stop offset="0.55" :stop-color="palette[1]" />
        <stop offset="1" :stop-color="palette[2]" />
      </linearGradient>
    </defs>
    <rect width="600" height="320" :fill="`url(#${gradId})`" />
    <circle :cx="variant === 0 ? 403 : variant === 1 ? 123 : 210" cy="126" r="44" fill="#fff6c3" opacity="0.92" />
    <path
      :fill="palette[3]"
      opacity="0.32"
      d="M0 320 L0 190 Q140 130 280 205 T600 175 L600 320 Z"
    />
    <path
      :fill="palette[3]"
      opacity="0.62"
      d="M0 320 L0 235 Q180 185 330 245 T600 220 L600 320 Z"
    />
    <path
      :fill="palette[3]"
      opacity="0.88"
      d="M0 320 L0 268 Q220 242 410 278 T600 260 L600 320 Z"
    />
  </svg>
</template>

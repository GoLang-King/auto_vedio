<script setup lang="ts">
import type { Component } from 'vue'

defineProps<{
  title: string
  description?: string
  icon?: Component
}>()
</script>

<template>
  <div class="flex flex-col items-center justify-center rounded-[18px] border border-dashed border-line bg-panel/60 px-6 py-12 text-center">
    <component :is="icon" v-if="icon" class="mb-3 h-8 w-8 text-mut" />
    <p class="text-base font-medium text-ink">{{ title }}</p>
    <p v-if="description" class="mt-1 max-w-md text-sm text-mut">{{ description }}</p>
    <div v-if="$slots.actions" class="mt-4 flex flex-wrap justify-center gap-2">
      <slot name="actions" />
    </div>
  </div>
</template>

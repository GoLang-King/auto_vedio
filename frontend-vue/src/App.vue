<script setup lang="ts">
import { computed } from 'vue'
import { RouterView, useRoute } from 'vue-router'
import AppShell from '@/layout/AppShell.vue'

const route = useRoute()
const isEditor = computed(() => Boolean(route.meta.editor))
</script>

<template>
  <RouterView v-if="isEditor" />
  <AppShell v-else>
    <RouterView />
  </AppShell>
</template>

<script setup lang="ts">
import { ArrowLeft, ExternalLink } from 'lucide-vue-next'
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import UiAlertBanner from '@/components/ui/UiAlertBanner.vue'
import UiButton from '@/components/ui/UiButton.vue'
import { legacyPageUrl } from '@/config/env'

const { targetPath, label } = defineProps<{
  targetPath: string
  label: string
}>()

const router = useRouter()
const url = computed(() => legacyPageUrl(targetPath))

function openLegacy() {
  window.open(url.value, '_blank', 'noopener,noreferrer')
}
</script>

<template>
  <div class="mx-auto max-w-2xl space-y-5 py-8">
    <h1 class="text-2xl font-bold">{{ label }}</h1>
    <UiAlertBanner
      tone="info"
      title="旧版路由已原样保留"
      :message="`为保证兼容性与现有测试契约，原服务 ${url} 保持可用，点击下方按钮可在新标签打开。`"
    />
    <div class="flex flex-wrap gap-3">
      <UiButton variant="go" @click="openLegacy">
        打开旧版页面
        <ExternalLink class="h-4 w-4" />
      </UiButton>
      <UiButton variant="outline" @click="router.push('/')">
        <ArrowLeft class="h-4 w-4" />
        返回新版首页
      </UiButton>
    </div>
  </div>
</template>

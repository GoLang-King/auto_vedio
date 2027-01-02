<script setup lang="ts">
import {
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuPortal,
  DropdownMenuRoot,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from 'reka-ui'
import {
  BookOpen,
  ChevronDown,
  Clapperboard,
  FolderKanban,
  Home,
  Images,
  ListChecks,
  Moon,
  Scissors,
  Settings,
  Sparkles,
  Sun,
} from 'lucide-vue-next'
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useThemeStore } from '@/stores/theme'

const route = useRoute()
const router = useRouter()
const theme = useThemeStore()

const navItems = [
  { to: '/', label: '首页', icon: Home, match: (p: string) => p === '/' || p === '/studio' || p.startsWith('/studio/episodes') },
  { to: '/projects', label: '项目', icon: FolderKanban, match: (p: string) => p.startsWith('/projects') },
  { to: '/studio/media', label: '素材库', icon: Images, match: (p: string) => p.startsWith('/studio/media') || p.startsWith('/studio/references') },
  { to: '/tasks', label: '任务', icon: ListChecks, match: (p: string) => p.startsWith('/tasks') },
  { to: '/settings', label: '设置', icon: Settings, match: (p: string) => p.startsWith('/settings'), bottom: true },
]

const workbenchMenu = [
  {
    group: '创作',
    items: [
      { to: '/', label: '剧集创作', desc: '短剧与因果分镜', icon: Clapperboard },
      { to: '/novel', label: '长篇小说', desc: '旧版工作台 · 新标签桥接', icon: BookOpen },
      { to: '/production', label: '素材创作', desc: '多参考图生视频桥接', icon: Sparkles },
      { to: '/materials', label: '智能剪辑', desc: '本地视频片段剪辑桥接', icon: Scissors },
    ],
  },
  {
    group: '工具',
    items: [
      { to: '/studio/media', label: '素材库', desc: '检索、纯直下与视觉参考', icon: Images },
      { to: '/tasks', label: '任务', desc: '生成、下载与历史任务', icon: ListChecks },
    ],
  },
]

const currentPath = computed(() => route.path)
const topNavItems = computed(() => navItems.filter((n) => !n.bottom))
const bottomNavItems = computed(() => navItems.filter((n) => n.bottom))

function go(to: string) {
  if (route.path !== to) {
    void router.push(to)
  }
}
</script>

<template>
  <div class="min-h-screen bg-bg text-ink">
    <!-- Top Header (68px matching StoryVision.html) -->
    <header class="sticky top-0 z-40 flex h-[68px] items-center gap-2 border-b border-line bg-bg/95 px-4 backdrop-blur md:px-[3%]">
      <button
        type="button"
        class="flex shrink-0 items-center gap-2.5 rounded-control px-2 py-1.5 text-left transition-colors hover:bg-wash"
        @click="go('/')"
      >
        <svg width="32" height="32" viewBox="0 0 34 34" aria-hidden="true" class="shrink-0">
          <path fill="#baa0ff" d="M1 6Q1 1 6 1H32L24 12H12L3 24Z M33 10V28Q33 33 28 33H2L10 22H22Z" />
          <path fill="currentColor" d="M14 12L22 17L14 22Z" />
        </svg>
        <b class="text-[20px] font-bold tracking-[-0.7px]">StoryVision</b>
      </button>

      <div class="flex-1" />

      <button
        type="button"
        class="inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-control px-2.5 text-sm text-mut transition-colors hover:bg-wash hover:text-acc sm:px-3.5"
        :aria-label="theme.mode === 'dark' ? '切换浅色模式' : '切换深色模式'"
        @click="theme.toggle()"
      >
        <Sun v-if="theme.mode === 'dark'" class="h-4 w-4 shrink-0" />
        <Moon v-else class="h-4 w-4 shrink-0" />
        <span class="hidden sm:inline">{{ theme.mode === 'dark' ? '浅色模式' : '深色模式' }}</span>
      </button>

      <DropdownMenuRoot>
        <DropdownMenuTrigger as-child>
          <button
            type="button"
            class="inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-control border border-line bg-panel px-3 text-sm font-medium text-ink transition-colors hover:border-acc/50 hover:bg-wash hover:text-acc"
          >
            <span>工作台</span>
            <ChevronDown class="h-4 w-4 shrink-0 opacity-75" />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuPortal>
          <DropdownMenuContent
            align="end"
            :side-offset="8"
            class="z-50 w-64 rounded-[14px] border border-line bg-panel p-2 text-ink shadow-2xl"
          >
            <template v-for="(section, sIdx) in workbenchMenu" :key="section.group">
              <DropdownMenuSeparator v-if="sIdx > 0" class="my-1.5 h-px bg-line" />
              <DropdownMenuLabel class="px-2.5 py-1 text-xs font-medium text-mut">
                {{ section.group }}
              </DropdownMenuLabel>
              <DropdownMenuItem
                v-for="item in section.items"
                :key="item.to"
                class="flex cursor-pointer items-center gap-3 rounded-control px-2.5 py-2 text-sm outline-none transition-colors data-[highlighted]:bg-wash data-[highlighted]:text-acc"
                @select="go(item.to)"
              >
                <component :is="item.icon" class="h-4 w-4 shrink-0 text-acc" />
                <div class="min-w-0 flex-1">
                  <div class="font-medium">{{ item.label }}</div>
                  <div class="truncate text-xs text-mut">{{ item.desc }}</div>
                </div>
              </DropdownMenuItem>
            </template>
          </DropdownMenuContent>
        </DropdownMenuPortal>
      </DropdownMenuRoot>
    </header>

    <!-- Desktop / Tablet Fixed Left Sidebar (196px / 132px) + Mobile Top Compact Bar -->
    <aside
      aria-label="主导航"
      class="flex w-full flex-row items-center gap-1 overflow-x-auto border-b border-line bg-bg px-2 py-1.5 min-[651px]:fixed min-[651px]:bottom-0 min-[651px]:left-0 min-[651px]:top-[68px] min-[651px]:w-[132px] min-[651px]:flex-col min-[651px]:items-stretch min-[651px]:border-b-0 min-[651px]:border-r min-[651px]:px-1.5 min-[651px]:pb-5 min-[651px]:pt-5 min-[901px]:w-[196px] min-[901px]:px-[18px] min-[901px]:pt-8"
    >
      <button
        v-for="item in topNavItems"
        :key="item.to"
        type="button"
        :class="[
          'flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-control px-3 py-2 text-[13px] transition-colors min-[651px]:w-full min-[651px]:justify-start min-[651px]:px-3 min-[651px]:py-3 min-[651px]:text-[15px] min-[901px]:px-[18px]',
          item.match(currentPath) ? 'bg-wash text-acc font-medium' : 'text-ink/90 hover:bg-wash hover:text-acc',
        ]"
        @click="go(item.to)"
      >
        <component :is="item.icon" class="hidden h-[19px] w-[19px] shrink-0 min-[651px]:inline-block" />
        <span>{{ item.label }}</span>
      </button>

      <div class="hidden flex-1 min-[651px]:block" />

      <button
        v-for="item in bottomNavItems"
        :key="item.to"
        type="button"
        :class="[
          'flex shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-control px-3 py-2 text-[13px] transition-colors min-[651px]:w-full min-[651px]:justify-start min-[651px]:px-3 min-[651px]:py-3 min-[651px]:text-[15px] min-[901px]:px-[18px]',
          item.match(currentPath) ? 'bg-wash text-acc font-medium' : 'text-ink/90 hover:bg-wash hover:text-acc',
        ]"
        @click="go(item.to)"
      >
        <component :is="item.icon" class="hidden h-[19px] w-[19px] shrink-0 min-[651px]:inline-block" />
        <span>{{ item.label }}</span>
      </button>
    </aside>

    <!-- Main Viewport -->
    <main class="min-w-0 overflow-x-hidden px-4 py-6 min-[651px]:ml-[132px] min-[651px]:px-[4%] min-[901px]:ml-[196px] min-[901px]:px-[5%] min-[901px]:py-[3.5vh]">
      <div class="mx-auto w-full min-w-0 max-w-[1080px]">
        <slot />
      </div>
    </main>
  </div>
</template>

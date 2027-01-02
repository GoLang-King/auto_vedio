import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'home',
      component: () => import('@/views/HomeView.vue'),
      meta: { title: '首页' },
    },
    {
      path: '/studio',
      name: 'studio-home',
      component: () => import('@/views/HomeView.vue'),
      meta: { title: '剧集创作' },
    },
    {
      path: '/projects',
      name: 'projects',
      component: () => import('@/views/ProjectsView.vue'),
      meta: { title: '项目' },
    },
    {
      path: '/studio/media',
      name: 'studio-media',
      component: () => import('@/views/MediaLibraryView.vue'),
      props: { defaultTab: 'production' },
      meta: { title: '素材库' },
    },
    {
      path: '/studio/references',
      name: 'studio-references',
      component: () => import('@/views/MediaLibraryView.vue'),
      props: { defaultTab: 'reference' },
      meta: { title: '视觉参考' },
    },
    {
      path: '/studio/episodes/:id',
      component: () => import('@/views/episode/EpisodeLayout.vue'),
      redirect: (to) => ({ path: `/studio/episodes/${String(to.params.id)}/review` }),
      children: [
        {
          path: 'review',
          name: 'episode-review',
          component: () => import('@/views/episode/EpisodeReviewView.vue'),
          meta: { title: '四卡审定', stage: 'review' },
        },
        {
          path: 'storyboard',
          name: 'episode-storyboard',
          component: () => import('@/views/episode/EpisodeStoryboardView.vue'),
          meta: { title: '分镜与声音', stage: 'storyboard' },
        },
        {
          path: 'timeline',
          name: 'episode-timeline',
          component: () => import('@/views/episode/EpisodeTimelineView.vue'),
          meta: { title: '时间线与导出', stage: 'timeline' },
        },
        {
          path: 'workflow',
          name: 'episode-workflow',
          component: () => import('@/views/episode/EpisodeWorkflowView.vue'),
          meta: { title: '工作流与任务', stage: 'workflow' },
        },
      ],
    },
    {
      path: '/tasks',
      name: 'tasks',
      component: () => import('@/views/TasksView.vue'),
      meta: { title: '任务' },
    },
    {
      path: '/settings',
      name: 'settings',
      component: () => import('@/views/SettingsView.vue'),
      meta: { title: '设置' },
    },
    {
      path: '/novel',
      name: 'workbench-novel',
      component: () => import('@/views/workbench/NovelWorkbenchView.vue'),
      meta: { title: '长篇小说工作台', editor: true },
    },
    {
      path: '/production',
      name: 'workbench-production',
      component: () => import('@/views/workbench/ProductionWorkbenchView.vue'),
      meta: { title: '素材创作工作台', editor: true },
    },
    {
      path: '/materials',
      name: 'workbench-materials',
      component: () => import('@/views/workbench/MaterialsWorkbenchView.vue'),
      meta: { title: '智能剪辑工作台', editor: true },
    },
    {
      path: '/classic',
      name: 'legacy-classic',
      component: () => import('@/views/LegacyCompatView.vue'),
      props: { targetPath: '/classic', label: '初代经典任务页 (/classic)' },
      meta: { title: '经典入口' },
    },
    {
      path: '/app/:pathMatch(.*)*',
      name: 'legacy-app',
      component: () => import('@/views/LegacyCompatView.vue'),
      props: (route) => ({ targetPath: route.fullPath, label: '历史 V11.4 工作台 (/app)' }),
      meta: { title: '历史工作台' },
    },
    {
      path: '/legacy/:pathMatch(.*)*',
      name: 'legacy-redirect',
      component: () => import('@/views/LegacyCompatView.vue'),
      props: (route) => ({ targetPath: route.fullPath, label: '遗留兼容入口 (/legacy)' }),
      meta: { title: '遗留兼容入口' },
    },
    {
      path: '/:pathMatch(.*)*',
      redirect: '/',
    },
  ],
})

router.afterEach((to) => {
  const pageTitle = typeof to.meta.title === 'string' ? to.meta.title : ''
  document.title = pageTitle ? `${pageTitle} · StoryVision` : 'StoryVision · 创作空间'
})

export default router

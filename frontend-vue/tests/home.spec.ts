import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import HomeView from '@/views/HomeView.vue'

function makeRouter() {
  return createRouter({
    history: createMemoryHistory(),
    routes: [
      { path: '/', component: HomeView },
      { path: '/projects', component: { template: '<div>projects</div>' } },
      { path: '/novel', component: { template: '<div>novel</div>' } },
      { path: '/production', component: { template: '<div>production</div>' } },
      { path: '/materials', component: { template: '<div>materials</div>' } },
      { path: '/settings', component: { template: '<div>settings</div>' } },
      { path: '/studio/episodes/:id/:stage', component: { template: '<div>episode</div>' } },
    ],
  })
}

const mockEpisodes = [
  {
    episode_id: 'ep16_xiaren_2d_0cd035379c',
    series_id: 'xiaren_2d_series',
    pinned_series_version: 1,
    episode_number: 1,
    parent_episode_id: '',
    optimistic_version: 2,
    title: '宿舍断电前抢热水',
    scene_key: 'bbq_night',
    style_route: 'xiaren_2d',
    shot_count: 0,
    approved_cards: '4/4',
    has_master_video: false,
    master_video_url: '',
    telemetry: {},
    updated_at: 1798716120,
    in_trash: false,
  },
]

describe('HomeView', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('keeps draft on API error and never fakes success', async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      if (url === '/api/v16/episodes' && (!init?.method || init.method === 'GET')) {
        return new Response(JSON.stringify(mockEpisodes), { status: 200, headers: { 'content-type': 'application/json' } })
      }
      if (url === '/api/v16/series') {
        return new Response(JSON.stringify([{ series_id: 'xiaren_2d_series', version: 1, title_zh: '虾仁二维短剧', route_kind: 'xiaren_2d', render_backend: 'xiaren_2d_v16' }]), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      if (url === '/api/v16/episodes' && init?.method === 'POST') {
        return new Response(JSON.stringify({ detail: 'opencode: key_not_configured' }), {
          status: 500,
          headers: { 'content-type': 'application/json' },
        })
      }
      return new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const router = makeRouter()
    await router.push('/')
    await router.isReady()

    const wrapper = mount(HomeView, {
      global: {
        plugins: [createPinia(), router, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    expect(wrapper.text()).toContain('宿舍断电前抢热水')
    const textarea = wrapper.find('textarea')
    await textarea.setValue('雨夜便利店里两个陌生人意外拿错了对方的伞。')
    const startBtn = wrapper.findAll('button').find((b) => b.text().includes('开始创作'))
    expect(startBtn).toBeTruthy()
    await startBtn!.trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('opencode: key_not_configured')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('雨夜便利店里两个陌生人意外拿错了对方的伞。')
    expect(router.currentRoute.value.path).toBe('/')
  })
})

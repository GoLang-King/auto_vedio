import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory, createRouter } from 'vue-router'
import MediaLibraryView from '@/views/MediaLibraryView.vue'

describe('MediaLibraryView', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('refuses to send search request when zero platforms are checked', async () => {
    const fetchMock = vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url.startsWith('/api/v16/sources')) {
        return new Response(
          JSON.stringify([
            { provider_id: 'bilibili', label_zh: 'B站', kinds: ['video'], supports_keyword_search: true, supports_url_import: true, supports_direct_download: true, supports_asset_extraction: true },
            { provider_id: 'douyin', label_zh: '抖音', kinds: ['video'], supports_keyword_search: true, supports_url_import: true, supports_direct_download: true, supports_asset_extraction: true },
          ]),
          { status: 200, headers: { 'content-type': 'application/json' } },
        )
      }
      if (url === '/api/v16/stats') {
        return new Response(JSON.stringify({ v16_episodes: 2, legacy_workbench_projects: 0, inference_requests_total: 0, direct_download_jobs: 0, dag_runs: 0 }), {
          status: 200,
          headers: { 'content-type': 'application/json' },
        })
      }
      return new Response('[]', { status: 200, headers: { 'content-type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: '/studio/media', component: MediaLibraryView },
        { path: '/studio/references', component: MediaLibraryView },
      ],
    })
    await router.push('/studio/media')
    await router.isReady()

    const wrapper = mount(MediaLibraryView, {
      global: {
        plugins: [createPinia(), router, [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    // Uncheck all platforms
    for (const cb of wrapper.findAll('input[type="checkbox"]')) {
      if ((cb.element as HTMLInputElement).checked) {
        await cb.trigger('change')
      }
    }
    await wrapper.find('input[type="search"]').setValue('校园夜景')
    const searchBtn = wrapper.findAll('button').find((b) => b.text().trim() === '检索')
    await searchBtn!.trigger('click')
    await flushPromises()

    const searchCalls = fetchMock.mock.calls.filter(([u]) => String(u) === '/api/v16/search')
    expect(searchCalls).toHaveLength(0)
    expect(wrapper.text()).toContain('请至少勾选一个平台')
  })
})

import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import { DOMWrapper, flushPromises, mount } from '@vue/test-utils'
import { createPinia } from 'pinia'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AssetUploadZone from '@/features/materials/AssetUploadZone.vue'
import SeriesEditDialog from '@/features/projects/SeriesEditDialog.vue'

describe('UI-02AB components', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('AssetUploadZone defaults purpose to source in materials workbench and blocks upload without rights check', async () => {
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)

    const wrapper = mount(AssetUploadZone, {
      props: { workbench: 'materials' },
      global: { plugins: [createPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]] },
    })

    const sel = wrapper.find('select[aria-label="上传素材用途"]')
    expect((sel.element as HTMLSelectElement).value).toBe('source')

    const input = wrapper.find('input[type="file"]')
    const file = new File([new Uint8Array([0, 1, 2])], 'demo.mp4', { type: 'video/mp4' })
    Object.defineProperty(input.element, 'files', { value: [file] })
    await input.trigger('change')
    await flushPromises()

    expect(fetchMock).not.toHaveBeenCalled()
    expect(wrapper.text()).toContain('请先勾选')
  })

  it('SeriesEditDialog validates JSON patch before submitting', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ series_id: 's1', version: 2, title_zh: '新名称', route_kind: 'xiaren_2d', render_backend: 'xiaren_2d_v16' }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      }),
    )
    vi.stubGlobal('fetch', fetchMock)

    mount(SeriesEditDialog, {
      attachTo: document.body,
      props: {
        open: true,
        series: { series_id: 's1', version: 1, title_zh: '旧名称', route_kind: 'xiaren_2d', render_backend: 'xiaren_2d_v16', description_zh: '旧描述' },
      },
      global: {
        plugins: [createPinia(), [VueQueryPlugin, { queryClient: new QueryClient() }]],
      },
    })
    await flushPromises()

    const body = new DOMWrapper(document.body)
    const titleInput = body.find('input[type="text"]')
    await titleInput.setValue('新名称')
    const saveBtn = body.findAll('button').find((b) => b.text().includes('保存为新版本'))
    expect(saveBtn).toBeTruthy()
    await saveBtn!.trigger('click')
    await flushPromises()

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/v16/series/s1',
      expect.objectContaining({ method: 'POST' }),
    )
  })
})

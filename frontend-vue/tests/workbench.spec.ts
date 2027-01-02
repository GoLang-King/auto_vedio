import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useWorkbenchStore } from '@/features/workbench/useWorkbenchStore'

describe('useWorkbenchStore', () => {
  beforeEach(() => {
    window.localStorage.clear()
    setActivePinia(createPinia())
  })

  it('isolates drafts and project IDs across novel, production, and materials', () => {
    const store = useWorkbenchStore()
    store.setActiveWorkbench('novel')
    store.patchCurrent({ activeProjectId: 'novel_1', novelText: '小说正文A' }, true)

    store.setActiveWorkbench('production')
    store.patchCurrent({ activeProjectId: 'prod_1', productionIdea: '参考构想B' }, true)

    store.setActiveWorkbench('materials')
    store.patchCurrent({ activeProjectId: 'mat_1', materialTopic: '校园混剪C' }, true)

    expect(store.workspaces.novel.activeProjectId).toBe('novel_1')
    expect(store.workspaces.novel.novelText).toBe('小说正文A')
    expect(store.workspaces.production.activeProjectId).toBe('prod_1')
    expect(store.workspaces.production.productionIdea).toBe('参考构想B')
    expect(store.workspaces.materials.activeProjectId).toBe('mat_1')
    expect(store.workspaces.materials.materialTopic).toBe('校园混剪C')
  })

  it('reports hasTimelineData as false when no real shots or clips exist', () => {
    const store = useWorkbenchStore()
    expect(store.hasTimelineData('materials')).toBe(false)
    store.setActiveWorkbench('materials')
    store.patchCurrent({
      editState: { clips: [{ shot_id: 'S01', take_id: 't1', in_s: 0, out_s: 3 }] },
    })
    expect(store.hasTimelineData('materials')).toBe(true)
    expect(store.hasTimelineData('novel')).toBe(false)
  })
})

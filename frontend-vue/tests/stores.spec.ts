import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it } from 'vitest'
import { useDraftsStore } from '@/stores/drafts'
import { useThemeStore } from '@/stores/theme'

describe('Pinia stores', () => {
  beforeEach(() => {
    window.localStorage.clear()
    document.documentElement.classList.remove('light')
    setActivePinia(createPinia())
  })

  it('persists dark/light theme toggle', async () => {
    const theme = useThemeStore()
    expect(theme.mode).toBe('dark')
    theme.toggle()
    expect(theme.mode).toBe('light')
    expect(window.localStorage.getItem('sv_vue_theme')).toBe('light')
  })

  it('isolates per-mode drafts and clears parent/attachments independently', () => {
    const drafts = useDraftsStore()
    drafts.setMode('drama')
    drafts.currentText = '宿舍断电前的故事'
    drafts.setMode('production')
    drafts.currentText = '参考图构想'
    drafts.setMode('materials')
    drafts.currentText = '快节奏卡点剪辑'

    expect(drafts.texts.drama).toBe('宿舍断电前的故事')
    expect(drafts.texts.production).toBe('参考图构想')
    expect(drafts.texts.materials).toBe('快节奏卡点剪辑')

    drafts.setParentEpisode('ep_01', '第一集', 'xiaren_2d_series')
    drafts.addAttachment({ id: 'a1', name: 'sample.mp4', source: 'local' })
    drafts.clearParentEpisode()
    expect(drafts.parentEpisodeId).toBe('')
    expect(drafts.attachments).toHaveLength(1)

    drafts.clearAttachments()
    expect(drafts.attachments).toHaveLength(0)
    expect(drafts.texts.drama).toBe('宿舍断电前的故事')
  })
})

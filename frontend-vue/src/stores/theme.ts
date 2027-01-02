import { defineStore } from 'pinia'
import { shallowRef, watch } from 'vue'

export type ThemeMode = 'dark' | 'light'

const STORAGE_KEY = 'sv_vue_theme'

export const useThemeStore = defineStore('theme', () => {
  const initial = (typeof window !== 'undefined' && window.localStorage.getItem(STORAGE_KEY) === 'light')
    ? 'light'
    : 'dark'
  const mode = shallowRef<ThemeMode>(initial)

  function apply(next: ThemeMode) {
    if (typeof document !== 'undefined') {
      document.documentElement.classList.toggle('light', next === 'light')
      document.body.classList.toggle('light', next === 'light')
    }
    if (typeof window !== 'undefined') {
      window.localStorage.setItem(STORAGE_KEY, next)
    }
  }

  function toggle() {
    mode.value = mode.value === 'dark' ? 'light' : 'dark'
  }

  function setMode(next: ThemeMode) {
    mode.value = next
  }

  watch(mode, apply, { immediate: true, flush: 'sync' })

  return { mode, toggle, setMode }
})

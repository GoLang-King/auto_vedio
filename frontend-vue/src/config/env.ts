export const LEGACY_ORIGIN: string =
  (import.meta.env.VITE_LEGACY_ORIGIN as string | undefined)?.replace(/\/+$/, '') ||
  'http://127.0.0.1:8767'

export function legacyPageUrl(path: string, params?: Record<string, string>): string {
  const normalized = path.startsWith('/') ? path : `/${path}`
  const url = new URL(`${LEGACY_ORIGIN}${normalized}`)
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      if (v) url.searchParams.set(k, v)
    }
  }
  return url.toString()
}

import { type ClassValue, clsx } from 'clsx'
import { twMerge } from 'tailwind-merge'

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function formatTime(ts?: number | null): string {
  if (!ts || !Number.isFinite(ts)) return '—'
  const d = new Date(ts > 1e12 ? ts : ts * 1000)
  return d.toLocaleString('zh-CN', {
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatDuration(seconds?: number | null): string {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  const s = Math.max(0, Math.round(seconds))
  const m = Math.floor(s / 60)
  const r = s % 60
  return m > 0 ? `${m}:${String(r).padStart(2, '0')}` : `${r}s`
}

export function safeUrlHost(raw: string): string {
  try {
    return new URL(raw).hostname
  } catch {
    return ''
  }
}

export function countApproved(approvedCards?: string): number {
  if (!approvedCards) return 0
  const m = /^(\d+)/.exec(approvedCards)
  return m ? Number(m[1]) : 0
}

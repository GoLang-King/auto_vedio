import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, apiRequest, mediaUrl } from '@/api/http'

describe('api/http', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('normalizes FastAPI string detail', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: '任务不存在' }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }),
    ))
    await expect(apiRequest('/api/v16/jobs/missing')).rejects.toMatchObject({
      name: 'ApiError',
      status: 404,
      message: '任务不存在',
    })
  })

  it('normalizes FastAPI object detail with code', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: { code: 'version_conflict', message: '版本冲突' } }), {
        status: 409,
        headers: { 'content-type': 'application/json' },
      }),
    ))
    await expect(apiRequest('/api/v16/episodes/x/approvals', { method: 'POST', body: {} })).rejects.toMatchObject({
      status: 409,
      code: 'version_conflict',
      message: '版本冲突',
    })
  })

  it('normalizes FastAPI validation array detail', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      new Response(JSON.stringify({ detail: [{ loc: ['body', 'story_text'], msg: 'String should have at least 8 characters' }] }), {
        status: 422,
        headers: { 'content-type': 'application/json' },
      }),
    ))
    await expect(apiRequest('/api/v16/episodes', { method: 'POST', body: {} })).rejects.toMatchObject({
      status: 422,
      code: 'validation_error',
    })
  })

  it('rejects immediately when external AbortSignal is already aborted', async () => {
    const controller = new AbortController()
    controller.abort()
    await expect(apiRequest('/api/v16/episodes', { signal: controller.signal })).rejects.toBeInstanceOf(ApiError)
  })

  it('resolves relative media URLs cleanly', () => {
    expect(mediaUrl('/api/v16/episodes/e1/media/out.mp4')).toBe('/api/v16/episodes/e1/media/out.mp4')
    expect(mediaUrl('episodes/e1/media/out.mp4')).toBe('/api/v16/episodes/e1/media/out.mp4')
    expect(mediaUrl('')).toBe('')
  })
})

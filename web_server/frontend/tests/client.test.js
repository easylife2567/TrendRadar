import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  api,
  clearStoredApiKey,
  dismissToast,
  getStoredApiKey,
  setStoredApiKey,
  toast,
  toasts,
} from '../src/api/client'

describe('API client administrator key', () => {
  beforeEach(() => {
    global.fetch = vi.fn()
    toasts.splice(0)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('persists, sends, and explicitly clears the key', async () => {
    setStoredApiKey('  admin-key  ')
    expect(getStoredApiKey()).toBe('admin-key')
    fetch.mockResolvedValue(
      new Response(JSON.stringify({ success: true, data: { task_id: '1' } }), {
        status: 202,
        headers: { 'content-type': 'application/json' },
      }),
    )
    await api.post('/api/pipeline/run', {})
    expect(fetch.mock.calls[0][1].headers['X-API-Key']).toBe('admin-key')
    clearStoredApiKey()
    expect(getStoredApiKey()).toBe('')
    setStoredApiKey('')
    expect(localStorage.getItem('trendradar_api_key')).toBeNull()
  })

  it('fetches report blobs with the key header', async () => {
    setStoredApiKey('admin-key')
    fetch.mockResolvedValue(new Response('<h1>report</h1>', { status: 200 }))
    const blob = await api.blob('/api/reports/latest/html')
    expect(blob).toBeInstanceOf(Blob)
    expect(fetch.mock.calls[0][1].headers['X-API-Key']).toBe('admin-key')
  })

  it('exposes rate-limit metadata and supports silent polling', async () => {
    fetch.mockResolvedValue(new Response('', {
      status: 429,
      headers: { 'retry-after': '12' },
    }))

    await expect(api.get('/api/system/status', { silent: true })).rejects.toMatchObject({
      code: 'RATE_LIMITED',
      status: 429,
      retryAfter: '12',
    })
    expect(toasts).toHaveLength(0)
  })

  it('rejects non-JSON and API error envelopes', async () => {
    fetch
      .mockResolvedValueOnce(new Response('gateway error', {
        status: 502,
        headers: { 'content-type': 'text/plain' },
      }))
      .mockResolvedValueOnce(new Response(JSON.stringify({
        success: false,
        error: { code: 'UNAUTHORIZED', message: 'API key required' },
      }), {
        status: 401,
        headers: { 'content-type': 'application/json' },
      }))

    await expect(api.get('/api/bad', { silent: true })).rejects.toMatchObject({
      code: 'BAD_RESPONSE',
      status: 502,
    })
    await expect(api.post('/api/admin', {}, { silent: true })).rejects.toMatchObject({
      code: 'UNAUTHORIZED',
      status: 401,
    })
  })

  it('normalizes aborts to timeout errors', async () => {
    const aborted = new Error('aborted')
    aborted.name = 'AbortError'
    fetch.mockRejectedValue(aborted)

    await expect(api.get('/api/slow', { silent: true })).rejects.toEqual(
      expect.objectContaining({ code: 'TIMEOUT', status: 0 }),
    )
  })

  it('reports JSON and non-JSON blob failures', async () => {
    fetch
      .mockResolvedValueOnce(new Response(JSON.stringify({
        error: { code: 'REPORT_MISSING', message: 'No report' },
      }), {
        status: 404,
        headers: { 'content-type': 'application/json' },
      }))
      .mockResolvedValueOnce(new Response('upstream unavailable', { status: 503 }))

    await expect(api.blob('/api/reports/missing', { silent: true })).rejects.toMatchObject({
      code: 'REPORT_MISSING',
      message: 'No report',
    })
    await expect(api.blob('/api/reports/broken', { silent: true })).rejects.toMatchObject({
      code: 'HTTP_ERROR',
      status: 503,
    })
  })

  it('creates, dismisses, and automatically expires transient toasts', () => {
    vi.useFakeTimers()
    const stickyId = toast('keep me', { sticky: true })
    const transientId = toast('saved', { type: 'success' })
    expect(toasts.map(({ id }) => id)).toEqual([stickyId, transientId])

    dismissToast(stickyId)
    dismissToast(-1)
    expect(toasts.map(({ id }) => id)).toEqual([transientId])
    vi.advanceTimersByTime(3000)
    expect(toasts).toHaveLength(0)
  })

  it('keeps ApiError fields for callers', () => {
    const error = new ApiError('FAILED', 'failed safely', 500, '60')
    expect(error).toBeInstanceOf(Error)
    expect(error).toMatchObject({ code: 'FAILED', status: 500, retryAfter: '60' })
  })
})

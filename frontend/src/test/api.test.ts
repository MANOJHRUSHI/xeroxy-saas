import { beforeEach, describe, expect, it, vi } from 'vitest'

import {
  ApiError,
  apiFetch,
  getAccessToken,
  getRefreshToken,
  setTokens,
  setUnauthorizedHandler,
} from '../lib/api'

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

describe('API client and token refresh', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('refreshes tokens once on 401, retries with the new access token, and keeps access token out of storage', async () => {
    setTokens('expired-access', 'valid-refresh')

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ detail: 'Token expired.' }, 401))
      .mockResolvedValueOnce(
        jsonResponse({
          access_token: 'fresh-access',
          refresh_token: 'fresh-refresh',
          token_type: 'bearer',
        }),
      )
      .mockResolvedValueOnce(
        jsonResponse({
          id: 'u-1',
          email: 'customer@example.com',
          mobile: null,
          full_name: 'Aarav',
          role: 'CUSTOMER',
          is_active: true,
          email_verified: true,
          shop_id: null,
          shop_code: null,
          created_at: '2026-12-01T00:00:00Z',
        }),
      )

    vi.stubGlobal('fetch', fetchMock)

    const me = await apiFetch<{ email: string }>('/auth/me')
    expect(me.email).toBe('customer@example.com')

    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[1]?.[0]).toBe('http://localhost:8000/auth/refresh')

    const retryInit = fetchMock.mock.calls[2]?.[1]
    const retryHeaders = retryInit?.headers as Record<string, string>
    expect(retryHeaders.Authorization).toBe('Bearer fresh-access')

    expect(getAccessToken()).toBe('fresh-access')
    expect(getRefreshToken()).toBe('fresh-refresh')
    expect(window.sessionStorage.getItem('xeroxy_refresh_token')).toBe('fresh-refresh')
    expect(Object.keys(window.sessionStorage)).toEqual(['xeroxy_refresh_token'])
    if (window.localStorage) {
      expect(window.localStorage.length).toBe(0)
    }
  })

  it('logs out and clears tokens if refresh fails after a 401', async () => {
    setTokens('expired-access', 'bad-refresh')
    const onUnauthorized = vi.fn()
    setUnauthorizedHandler(onUnauthorized)

    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(jsonResponse({ detail: 'Expired' }, 401))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Refresh invalid' }, 401))

    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetch('/auth/me')).rejects.toMatchObject({
      status: 401,
      message: 'Your session has expired. Please log in again.',
    })

    expect(onUnauthorized).toHaveBeenCalledTimes(1)
    expect(getAccessToken()).toBeNull()
    expect(getRefreshToken()).toBeNull()
  })

  it('coalesces concurrent 401 calls into a single refresh request', async () => {
    setTokens('expired-access', 'shared-refresh')

    const fetchMock = vi.fn<typeof fetch>(async (input, init) => {
      const url = String(input)
      const authHeader = (init?.headers as Record<string, string> | undefined)?.Authorization
      if (url.endsWith('/auth/refresh')) {
        return jsonResponse({
          access_token: 'new-access',
          refresh_token: 'new-refresh',
          token_type: 'bearer',
        })
      }
      if (authHeader === 'Bearer expired-access') {
        return jsonResponse({ detail: 'Expired' }, 401)
      }
      return jsonResponse({ ok: url })
    })

    vi.stubGlobal('fetch', fetchMock)

    const [a, b] = await Promise.all([
      apiFetch<{ ok: string }>('/owner/shop'),
      apiFetch<{ ok: string }>('/owner/subscription'),
    ])

    expect(a.ok).toContain('/owner/shop')
    expect(b.ok).toContain('/owner/subscription')

    const refreshCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/auth/refresh'))
    expect(refreshCalls).toHaveLength(1)
  })

  it('converts FastAPI 422 validation error arrays into plain text messages', async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        jsonResponse(
          {
            detail: [
              {
                loc: ['body', 'new_password'],
                msg: 'Value error, Password must be at most 72 bytes in UTF-8 encoding.',
              },
            ],
          },
          422,
        ),
      )

    vi.stubGlobal('fetch', fetchMock)

    await expect(apiFetch('/auth/reset-password', { method: 'POST', auth: false })).rejects.toEqual(
      new ApiError('New password: Password must be at most 72 bytes in UTF-8 encoding.', 422),
    )
  })
})

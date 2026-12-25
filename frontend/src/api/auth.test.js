import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchJson } from './config'
import { changePassword, fetchCurrentUser, login, isAuthTokenUsable, refreshAccessToken, REFRESH_KEY, signup, storeAuthSession, TOKEN_KEY, userFromAuthToken, userFromLoginResponse, userFromMeResponse } from './auth'

function tokenWithExpiry(exp) {
  const payload = globalThis.btoa(JSON.stringify({ sub: 'admin@example.com', exp }))
  return `header.${payload}.signature`
}

describe('auth api', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('exports stable token storage key', () => {
    expect(TOKEN_KEY).toBe('agro_os_token')
  })

  it('accepts only unexpired backend token shapes', () => {
    expect(isAuthTokenUsable(tokenWithExpiry(Date.now() / 1000 + 60))).toBe(true)
    expect(isAuthTokenUsable(tokenWithExpiry(Date.now() / 1000 - 60))).toBe(false)
    expect(isAuthTokenUsable('not-a-token')).toBe(false)
  })

  it('sends the subscription plan and onboarding role in the signup request', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({ access_token: 'token', cooperative_name: 'Test Cooperative' }),
    })

    await signup({
      email: 'admin@example.com',
      password: 'secret123',
      cooperativeName: 'Test Cooperative',
      location: 'Accra',
      memberCount: 25,
      subscriptionPlan: 'growth',
      onboardingRole: 'Finance or operations lead',
    })

    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toMatchObject({
      subscription_plan: 'growth',
      onboarding_role: 'Finance or operations lead',
    })
  })

  it('hydrates the session user from JWT claims without inventing display strings (#251)', () => {
    const payload = globalThis.btoa(JSON.stringify({
      sub: 'ama@union.org', user_id: 7, role: 'finance_officer', cooperative_id: 3, organization_id: 9,
      organization_type: 'cooperative', exp: Date.now() / 1000 + 60,
    }))
    const user = userFromAuthToken(`h.${payload}.s`)
    expect(user).toEqual({
      id: 7,
      email: 'ama@union.org',
      role: 'finance_officer',
      cooperative_id: 3,
      organization_id: 9,
      cooperative: null,
      organization_type: 'cooperative',
    })
    expect(JSON.stringify(user)).not.toMatch(/Kuapa|Demo|Cooperative Admin/)
    expect(userFromAuthToken(null)).toBeNull()
    expect(userFromAuthToken('garbage')).toBeNull()
  })

  it('prefers API user fields over claims and uses the real cooperative name on login', () => {
    const payload = globalThis.btoa(JSON.stringify({ sub: 'ama@union.org', role: 'admin', cooperative_id: 3 }))
    const user = userFromLoginResponse({
      access_token: `h.${payload}.s`,
      user: { id: 7, email: 'ama@union.org', role: 'finance_officer', cooperative_id: 3, organization_id: null },
      cooperative_name: 'Ashanti Growers',
      organization_type: 'cooperative',
    })
    expect(user.role).toBe('finance_officer')
    expect(user.cooperative).toBe('Ashanti Growers')
    expect(user.id).toBe(7)

    const bare = userFromLoginResponse({ access_token: `h.${payload}.s` }, 'ama@union.org')
    expect(bare.cooperative).toBeNull()
    expect(bare.role).toBe('admin')
  })

  it('maps /auth/me into the session user shape', async () => {
    localStorage.setItem(TOKEN_KEY, 'tok')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        id: 7, email: 'ama@union.org', role: 'admin', is_active: true, onboarding_role: null,
        cooperative_id: 3, organization_id: null, cooperative_name: 'Ashanti Growers',
        organization_type: 'cooperative', password_change_required: false,
      }),
    })
    const me = await fetchCurrentUser()
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/auth\/me$/)
    expect(fetchMock.mock.calls[0][1].headers.Authorization).toBe('Bearer tok')
    expect(userFromMeResponse(me)).toMatchObject({ id: 7, cooperative: 'Ashanti Growers', role: 'admin', cooperative_id: 3 })
    expect(userFromMeResponse(null)).toBeNull()
    localStorage.removeItem(TOKEN_KEY)
  })

  it('stores and rotates the refresh token on silent refresh (#248)', async () => {
    storeAuthSession({ access_token: 'old', refresh_token: 'refresh-1' })
    expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-1')
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      json: async () => ({ access_token: 'new', refresh_token: 'refresh-2', token_type: 'bearer', expires_in: 3600 }),
    })
    await expect(refreshAccessToken()).resolves.toBe('new')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ refresh_token: 'refresh-1' })
    expect(localStorage.getItem(TOKEN_KEY)).toBe('new')
    expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-2')
    localStorage.removeItem(TOKEN_KEY)
    localStorage.removeItem(REFRESH_KEY)
  })

  describe('when a refresh does not succeed', () => {
    const response = (status, body = {}) => new globalThis.Response(JSON.stringify(body), { status })

    afterEach(() => {
      localStorage.clear()
      vi.unstubAllGlobals()
    })

    it.each([
      ['a server error', () => Promise.resolve(response(503))],
      ['a rate limit', () => Promise.resolve(response(429))],
      ['no connection', () => Promise.reject(new TypeError('offline'))],
    ])('keeps the session after %s and reports a retryable error', async (_name, refresh) => {
      storeAuthSession({ access_token: 'old', refresh_token: 'refresh-1' })
      vi.spyOn(globalThis, 'fetch').mockImplementation(url =>
        url.endsWith('/auth/refresh') ? refresh() : Promise.resolve(response(401)))

      await expect(fetchJson('https://api.test/loans/')).rejects.toMatchObject({ status: 503 })

      expect(localStorage.getItem(TOKEN_KEY)).toBe('old')
      expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-1')
    })

    it('ends the session when the refresh token is refused', async () => {
      window.history.replaceState(null, '', '/login')
      storeAuthSession({ access_token: 'old', refresh_token: 'refresh-1' })
      vi.spyOn(globalThis, 'fetch').mockImplementation(async () => response(401))

      await expect(fetchJson('https://api.test/loans/')).rejects.toMatchObject({ status: 401 })

      expect(localStorage.getItem(TOKEN_KEY)).toBeNull()
      expect(localStorage.getItem(REFRESH_KEY)).toBeNull()
    })

    it('uses the tokens of another tab that refreshed while this one waited', async () => {
      storeAuthSession({ access_token: 'old', refresh_token: 'refresh-1' })
      const request = vi.fn(async (_name, run) => {
        storeAuthSession({ access_token: 'other-tab', refresh_token: 'refresh-2' })
        return run()
      })
      vi.stubGlobal('navigator', { locks: { request } })
      const fetchMock = vi.spyOn(globalThis, 'fetch')

      await expect(refreshAccessToken()).resolves.toBe('other-tab')

      expect(request).toHaveBeenCalledTimes(1)
      expect(fetchMock).not.toHaveBeenCalled()
    })

    it('uses the tokens of another tab that won the race without locks', async () => {
      storeAuthSession({ access_token: 'old', refresh_token: 'refresh-1' })
      vi.spyOn(globalThis, 'fetch').mockImplementation(async () => {
        storeAuthSession({ access_token: 'other-tab', refresh_token: 'refresh-2' })
        return response(401)
      })

      await expect(refreshAccessToken()).resolves.toBe('other-tab')
      expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-2')
    })
  })

  it('shows validation errors as text', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new globalThis.Response(JSON.stringify({
      detail: [
        { loc: ['body', 'email'], msg: 'value is not a valid email address', type: 'value_error' },
        { loc: ['body', 'password'], msg: 'Value error, Password must be at least 8 characters long.', type: 'value_error' },
      ],
    }), { status: 422 }))

    await expect(login('nope', 'x')).rejects.toThrow(
      'Email: value is not a valid email address; Password must be at least 8 characters long.',
    )
  })

  it('sends the current password when changing it and returns the new tokens', async () => {
    const tokens = { access_token: 'new', refresh_token: 'refresh-2' }
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(new globalThis.Response(JSON.stringify(tokens)))
    await expect(changePassword('tok', 'new-password', 'old-password')).resolves.toEqual(tokens)
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      new_password: 'new-password',
      current_password: 'old-password',
    })
  })

  it('does not retry a signup after a transport failure', async () => {
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockRejectedValue(
      new TypeError('connection lost'),
    )

    await expect(signup({
      email: 'admin@example.com',
      password: 'secret123',
      cooperativeName: 'Test Cooperative',
    })).rejects.toThrow('Could not reach the AgroOS API')

    expect(fetchMock).toHaveBeenCalledTimes(1)
  })
})

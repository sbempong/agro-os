import React from 'react'
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { REFRESH_KEY, storeAuthSession, storeAuthUser } from './api/auth'
import App from './App'

vi.mock('./pages/DashboardPage', () => ({ default: ({ user }) => <p>Dashboard for {user.email}</p> }))
vi.mock('./pages/AuthPage', () => ({ default: () => <p>Login page</p> }))

describe('opening the dashboard with an expired access token', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/dashboard')
    window.scrollTo = vi.fn()
    storeAuthSession({ access_token: 'expired', refresh_token: 'refresh-1' })
    storeAuthUser({ email: 'ama@example.com' })
  })

  afterEach(() => {
    cleanup()
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('stays signed in while the API is unavailable', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('offline'))
    render(<App />)
    await screen.findByText('Dashboard for ama@example.com')
    expect(localStorage.getItem(REFRESH_KEY)).toBe('refresh-1')
  })

  it('goes to login when the refresh token is refused', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new globalThis.Response('{}', { status: 401 }))
    render(<App />)
    await screen.findByText('Login page')
    expect(localStorage.getItem(REFRESH_KEY)).toBeNull()
  })
})

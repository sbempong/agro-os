import React from 'react'
import { cleanup, configure, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { REFRESH_KEY, storeAuthSession, storeAuthUser } from './api/auth'
import App from './App'

vi.mock('./pages/DashboardPage', () => ({ default: ({ user }) => <p>Dashboard for {user.email}</p> }))
vi.mock('./pages/AuthPage', () => ({ default: () => <p>Login page</p> }))

// Pages are separate modules that vitest transforms on first use.
configure({ asyncUtilTimeout: 10000 })
vi.setConfig({ testTimeout: 20000 })

beforeEach(() => {
  localStorage.clear()
  window.scrollTo = vi.fn()
})

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('App routes', () => {
  beforeEach(() => {
    vi.stubGlobal('IntersectionObserver', class {
      observe() { return undefined }
      unobserve() { return undefined }
      disconnect() { return undefined }
    })
  })

  it('shows a loading state, then the page', async () => {
    window.history.replaceState(null, '', '/pricing')
    render(<App />)
    expect(screen.getByRole('status', { name: 'Loading page' })).toBeTruthy()
    expect(await screen.findByRole('heading', { level: 1 })).toBeTruthy()
    expect(screen.queryByRole('status', { name: 'Loading page' })).toBeNull()
  })

  it('sends signed-out visitors from the dashboard to login', async () => {
    window.history.replaceState(null, '', '/dashboard/loans')
    render(<App />)
    await screen.findByText('Login page')
    expect(window.location.search).toBe('?next=%2Fdashboard%2Floans')
  })
})

describe('opening the dashboard with an expired access token', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/dashboard')
    storeAuthSession({ access_token: 'expired', refresh_token: 'refresh-1' })
    storeAuthUser({ email: 'ama@example.com' })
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

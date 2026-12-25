import React from 'react'
import { cleanup, configure, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import App from './App'

// Pages are separate modules that vitest transforms on first use.
configure({ asyncUtilTimeout: 10000 })

describe('App routes', () => {
  beforeEach(() => {
    window.localStorage.clear()
    window.scrollTo = () => undefined
    window.Element.prototype.scrollIntoView = () => undefined
    globalThis.IntersectionObserver = class {
      observe() { return undefined }
      unobserve() { return undefined }
      disconnect() { return undefined }
    }
  })
  afterEach(cleanup)

  it('shows a loading state, then the page', async () => {
    window.history.replaceState(null, '', '/pricing')
    render(<App />)
    expect(screen.getByRole('status', { name: 'Loading page' })).toBeTruthy()
    expect(await screen.findByRole('heading', { level: 1 })).toBeTruthy()
    expect(screen.queryByRole('status', { name: 'Loading page' })).toBeNull()
  }, 20000)

  it('sends signed-out visitors from the dashboard to login', async () => {
    window.history.replaceState(null, '', '/dashboard/loans')
    render(<App />)
    expect(await screen.findByLabelText(/email/i)).toBeTruthy()
    expect(window.location.search).toBe('?next=%2Fdashboard%2Floans')
  }, 20000)
})

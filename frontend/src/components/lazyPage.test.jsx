import React, { Suspense } from 'react'
import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ErrorBoundary } from '../ErrorBoundary'
import { lazyPage, PageLoadBoundary } from './lazyPage'

const missingFile = () => new TypeError('Failed to fetch dynamically imported module')

function show(Page) {
  render(
    <ErrorBoundary>
      <PageLoadBoundary>
        <Suspense fallback={<p>Loading</p>}><Page /></Suspense>
      </PageLoadBoundary>
    </ErrorBoundary>,
  )
}

describe('lazyPage', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.spyOn(console, 'error').mockImplementation(() => {})
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('recovers from one dropped request', async () => {
    const load = vi.fn()
      .mockRejectedValueOnce(missingFile())
      .mockResolvedValue({ default: () => <p>Members page</p> })
    show(lazyPage(load))
    expect(screen.getByText('Loading')).toBeTruthy()
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(screen.getByText('Members page')).toBeTruthy()
  })

  it('offers a reload when the file is gone after a deploy', async () => {
    const load = vi.fn().mockRejectedValue(missingFile())
    show(lazyPage(load))
    await act(() => vi.advanceTimersByTimeAsync(1000))
    expect(load).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('alert').textContent).toContain('This page could not be loaded')
    expect(screen.getByRole('button', { name: 'Reload page' })).toBeTruthy()
  })

  it('leaves other errors to the app error boundary', async () => {
    const Broken = () => { throw new Error('render bug') }
    show(lazyPage(async () => ({ default: Broken })))
    await act(() => vi.advanceTimersByTimeAsync(0))
    expect(screen.getByText(/render bug/)).toBeTruthy()
  })
})

import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  fetchDashboardSummary,
  fetchLoans,
  fetchMembers,
  fetchProductions,
  fetchTransactions,
} from './dashboard'
import { fetchSMSLogs } from './communications'
import { fetchFarmerTrustScore, recalculateTrustScore } from './farmers'
import { cancelLoan } from './loans'

describe('dashboard resource failures', () => {
  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllGlobals()
  })

  it.each([
    ['summary', fetchDashboardSummary],
    ['members', fetchMembers],
    ['transactions', fetchTransactions],
    ['loans', fetchLoans],
    ['production', fetchProductions],
    ['broadcast history', fetchSMSLogs],
    ['trust score', fetchFarmerTrustScore],
  ])('does not turn a %s transport failure into an empty dataset', async (_name, fetchResource) => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')))

    await expect(fetchResource(1)).rejects.toThrow()
  })

  it.each([
    ['broadcast history', fetchSMSLogs],
    ['trust score', fetchFarmerTrustScore],
    ['recalculated score', recalculateTrustScore],
  ])('reports a server error for %s', async (_name, request) => {
    vi.stubGlobal('fetch', vi.fn(async () => new globalThis.Response('{"detail":"Database is unavailable"}', { status: 503 })))
    await expect(request(1)).rejects.toThrow('Database is unavailable')
  })

  it('treats a member without a trust score as having none', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new globalThis.Response('{"detail":"No score yet"}', { status: 404 })))
    expect(await fetchFarmerTrustScore(1)).toBeNull()
  })

  it('times out loan cancellation with a friendly transport error', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', vi.fn((_url, options) => new Promise((_resolve, reject) => {
      options.signal.addEventListener('abort', () => reject(new window.DOMException('Aborted', 'AbortError')))
    })))

    const cancellation = expect(cancelLoan(12, 'Duplicate request')).rejects.toThrow(
      'The server is still starting up or the connection timed out',
    )
    await vi.advanceTimersByTimeAsync(120000)

    await cancellation
  })
})

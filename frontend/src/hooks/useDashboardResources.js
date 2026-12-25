import { useCallback, useRef, useState } from 'react'
import { fetchAggregation, fetchBuyers, fetchIntake, fetchSales, fetchSettlements } from '../api/commerce'
import { fetchCooperative } from '../api/cooperatives'
import {
  fetchDashboardSummary,
  fetchLoans,
  fetchMembers,
  fetchProductions,
  fetchTransactions,
} from '../api/dashboard'

async function loadCooperative(cooperativeId) {
  const cooperative = await fetchCooperative(cooperativeId)
  if (cooperativeId && !cooperative) throw new Error('Your cooperative profile could not be loaded.')
  return cooperative
}

const LOADERS = {
  summary: fetchDashboardSummary,
  farmers: fetchMembers,
  transactions: fetchTransactions,
  loans: fetchLoans,
  productions: fetchProductions,
  cooperative: loadCooperative,
  intake: fetchIntake,
  aggregation: fetchAggregation,
  buyers: fetchBuyers,
  sales: fetchSales,
  settlements: fetchSettlements,
}

/** Small or shared between colleagues, so fetched again each time a section opens. */
const REFETCH_ON_OPEN = new Set(['summary', 'intake', 'aggregation', 'buyers', 'sales', 'settlements'])

/**
 * Data shared between dashboard sections, loaded only when a section asks.
 *
 * Each entry in `resources` is `{ data, error, pending, loadedAt }`. A failed
 * refresh keeps the last good `data` beside the `error`. If the same resource
 * is requested twice, only the later response is used.
 *
 * Mount one instance per cooperative (see the `key` in DashboardPage), so a
 * response for the previous workspace has nowhere to land.
 */
export function useDashboardResources(cooperativeId) {
  const [resources, setResources] = useState({})
  const tracked = useRef({})

  const load = useCallback(async (names) => {
    setResources((current) => ({
      ...current,
      ...Object.fromEntries(names.map((name) => [name, { ...current[name], pending: true }])),
    }))
    await Promise.all(names.map(async (name) => {
      const entry = { state: 'pending' }
      tracked.current[name] = entry
      let result
      try {
        result = { data: await LOADERS[name](cooperativeId), error: null, loadedAt: new Date() }
      } catch (error) {
        result = { error }
      }
      if (tracked.current[name] !== entry) return
      // Invalidated while in flight: show the answer, but fetch again next time.
      if (entry.state === 'pending') entry.state = result.error ? 'failed' : 'ready'
      setResources((current) => ({
        ...current,
        [name]: { ...current[name], ...result, pending: false },
      }))
    }))
  }, [cooperativeId])

  /** Load what is missing, stale or failed. */
  const ensure = useCallback((names) => {
    const due = names.filter((name) => {
      const state = tracked.current[name]?.state
      return state !== 'pending' && (state !== 'ready' || REFETCH_ON_OPEN.has(name))
    })
    if (due.length > 0) load(due)
  }, [load])

  /** Fetch these again the next time a section needs them. */
  const invalidate = useCallback((names = Object.keys(tracked.current)) => {
    names.forEach((name) => {
      if (tracked.current[name]) tracked.current[name].state = 'stale'
    })
  }, [])

  return { resources, load, ensure, invalidate }
}

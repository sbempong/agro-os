import { API_URL, authHeaders, fetchJson } from './config'
import { fetchPagedRows } from './pages'

/** Everyone in the cooperative, so member pickers are never missing a name. */
const MAX_MEMBERS = 5000
/** Payment, loan and production history grows without end; load the latest. */
const MAX_HISTORY_ROWS = 1000

function scope(cooperativeId) {
  return { cooperative_id: cooperativeId }
}

/** Whole-cooperative figures for the overview. */
export function fetchDashboardSummary(cooperativeId = null) {
  const query = cooperativeId ? `?cooperative_id=${cooperativeId}` : ''
  return fetchJson(`${API_URL}/dashboard/summary${query}`, { headers: authHeaders() })
}

export function fetchMembers(cooperativeId = null) {
  return fetchPagedRows('/dashboard/members', scope(cooperativeId), { maxRows: MAX_MEMBERS })
}

export function fetchTransactions(cooperativeId = null) {
  return fetchPagedRows('/dashboard/transactions', scope(cooperativeId), { maxRows: MAX_HISTORY_ROWS })
}

export function fetchLoans(cooperativeId = null) {
  return fetchPagedRows('/dashboard/loans', scope(cooperativeId), { maxRows: MAX_HISTORY_ROWS })
}

export function fetchProductions(cooperativeId = null) {
  return fetchPagedRows('/dashboard/productions', scope(cooperativeId), { maxRows: MAX_HISTORY_ROWS })
}

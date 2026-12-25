import { API_URL, authHeaders, fetchJson } from './config'

export async function fetchPayrollSummary(cooperativeId, periodStart, periodEnd) {
  if (!cooperativeId) return null
  return fetchJson(
    `${API_URL}/payroll/summary?cooperative_id=${cooperativeId}&period_start=${periodStart}&period_end=${periodEnd}`,
    { headers: authHeaders() },
    'Failed to load payroll summary',
  )
}

export async function approvePayroll(cooperativeId, periodStart, periodEnd) {
  return fetchJson(`${API_URL}/payroll/approve?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  }, 'Failed to approve payroll')
}

export async function disbursePayroll(cooperativeId, periodStart, periodEnd) {
  return fetchJson(`${API_URL}/payroll/disburse?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  }, 'Failed to disburse payroll')
}

// Re-checks payouts stuck in "processing" with the provider. Never sends money.
export async function reconcilePayroll(cooperativeId, periodStart, periodEnd) {
  return fetchJson(`${API_URL}/payroll/reconcile?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  }, 'Failed to check payroll status')
}

// Sends failed payouts again, each under a new reference.
export async function retryPayroll(cooperativeId, periodStart, periodEnd) {
  return fetchJson(`${API_URL}/payroll/retry?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  }, 'Failed to retry payouts')
}

// Settles a payout the provider never confirmed. outcome is "paid" or "failed".
export async function resolvePayout(cooperativeId, payoutId, outcome, reason) {
  return fetchJson(`${API_URL}/payroll/payouts/${payoutId}/resolve?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ outcome, reason }),
  }, 'Failed to update payout')
}

export async function fetchPayrollHistory(cooperativeId) {
  if (!cooperativeId) return []
  return fetchJson(`${API_URL}/payroll/history?cooperative_id=${cooperativeId}`, { headers: authHeaders() }, 'Failed to load payroll history')
}

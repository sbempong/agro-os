import { API_URL, apiErrorFromBody, apiFetch, authHeaders } from './config'

export async function fetchPayrollSummary(cooperativeId, periodStart, periodEnd) {
  if (!cooperativeId) return null
  const res = await apiFetch(
    `${API_URL}/payroll/summary?cooperative_id=${cooperativeId}&period_start=${periodStart}&period_end=${periodEnd}`,
    { headers: authHeaders() },
  )
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to load payroll summary')
  }
  return res.json()
}

export async function approvePayroll(cooperativeId, periodStart, periodEnd) {
  const res = await apiFetch(`${API_URL}/payroll/approve?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to approve payroll')
  }
  return res.json()
}

export async function disbursePayroll(cooperativeId, periodStart, periodEnd) {
  const res = await apiFetch(`${API_URL}/payroll/disburse?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to disburse payroll')
  }
  return res.json()
}

// Re-checks payouts stuck in "processing" with the provider. Never sends money.
export async function reconcilePayroll(cooperativeId, periodStart, periodEnd) {
  const res = await apiFetch(`${API_URL}/payroll/reconcile?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to check payroll status')
  }
  return res.json()
}

// Sends failed payouts again, each under a new reference.
export async function retryPayroll(cooperativeId, periodStart, periodEnd) {
  const res = await apiFetch(`${API_URL}/payroll/retry?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ period_start: periodStart, period_end: periodEnd }),
  })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to retry payouts')
  }
  return res.json()
}

// Settles a payout the provider never confirmed. outcome is "paid" or "failed".
export async function resolvePayout(cooperativeId, payoutId, outcome, reason) {
  const res = await apiFetch(`${API_URL}/payroll/payouts/${payoutId}/resolve?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ outcome, reason }),
  })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to update payout')
  }
  return res.json()
}

export async function fetchPayrollHistory(cooperativeId) {
  if (!cooperativeId) return []
  const res = await apiFetch(`${API_URL}/payroll/history?cooperative_id=${cooperativeId}`, { headers: authHeaders() })
  if (!res.ok) {
    const e = await res.json().catch(() => ({}))
    throw apiErrorFromBody(e, res.status, 'Failed to load payroll history')
  }
  return res.json()
}

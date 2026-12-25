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

export async function fetchPayrollHistory(cooperativeId) {
  if (!cooperativeId) return []
  return fetchJson(`${API_URL}/payroll/history?cooperative_id=${cooperativeId}`, { headers: authHeaders() }, 'Failed to load payroll history')
}

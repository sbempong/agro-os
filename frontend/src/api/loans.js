import { API_URL, authHeaders, createFetchSignal, fetchJson, formatTransportError, isTransportFailure, MUTATION_TIMEOUT_MS } from './config'

export async function fetchLoans(cooperativeId = null) {
  const qs = cooperativeId ? `?cooperative_id=${cooperativeId}` : ''
  return fetchJson(`${API_URL}/loans/${qs}`, {
    headers: authHeaders(),
  })
}

export async function approveLoan(loanId, expectedRepaymentDate) {
  return fetchJson(`${API_URL}/loans/${loanId}/approve`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify({ expected_repayment_date: expectedRepaymentDate }),
  }, 'Failed to approve loan')
}

export async function rejectLoan(loanId, reason) {
  return fetchJson(`${API_URL}/loans/${loanId}/reject`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify({ reason }),
  }, 'Failed to reject loan')
}

/** Payout and SMS calls wait on a provider, so they get a longer timeout. */
async function postSlow(path, options, fallback) {
  const { signal, clear } = createFetchSignal(MUTATION_TIMEOUT_MS)
  try {
    return await fetchJson(`${API_URL}${path}`, { method: 'POST', ...options, signal }, fallback)
  } catch (err) {
    throw isTransportFailure(err) ? new Error(formatTransportError(err)) : err
  } finally {
    clear()
  }
}

export async function disburseLoan(loanId) {
  return postSlow(`/loans/${loanId}/disburse`, { headers: authHeaders() }, 'Failed to disburse loan')
}

export async function cancelLoan(loanId, reason) {
  return postSlow(`/loans/${loanId}/cancel`, {
    headers: authHeaders(true),
    body: JSON.stringify({ reason: reason.trim() }),
  }, 'Failed to cancel loan')
}

export async function fetchDisbursementStatus(loanId) {
  return fetchJson(`${API_URL}/loans/${loanId}/disbursement-status`, {
    headers: authHeaders(),
  }, 'Failed to reconcile payout status')
}

export async function sendLoanReminder(loanId) {
  return postSlow(`/loans/${loanId}/reminders`, { headers: authHeaders() }, 'Failed to send reminder')
}

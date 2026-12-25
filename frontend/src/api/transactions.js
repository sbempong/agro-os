import { API_URL, authHeaders, fetchJson } from './config'

export async function reconcileTransaction(transactionId) {
  return fetchJson(`${API_URL}/transactions/${transactionId}/reconcile`, {
    method: 'POST',
    headers: authHeaders(),
  }, 'Failed to reconcile payment')
}

export async function fetchTransactionReceipt(transactionId) {
  return fetchJson(`${API_URL}/transactions/${transactionId}/receipt`, {
    headers: authHeaders(),
  }, 'Failed to generate receipt')
}

import { API_URL, authHeaders, fetchJson } from './config'

/**
 * Fetch sent SMS logs, optionally scoped to a cooperative.
 */
export async function fetchSMSLogs(cooperativeId = null) {
  const qs = cooperativeId ? `?cooperative_id=${cooperativeId}&limit=50` : '?limit=50'
  return fetchJson(`${API_URL}/communications/logs${qs}`, {
    headers: authHeaders(),
  }, 'Failed to load broadcast history')
}

/**
 * Send a bulk SMS broadcast to all active members of a cooperative.
 * @param {number} cooperativeId
 * @param {string} message  - max 160 chars
 */
export async function sendBroadcast(cooperativeId, message) {
  const data = await fetchJson(`${API_URL}/communications/sms/broadcast`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify({ cooperative_id: cooperativeId, message }),
  }, 'Failed to send broadcast')
  if (data.status !== 'success') {
    throw new Error(data.message || 'Failed to send broadcast')
  }
  return data
}

export async function sendDuesReminder(cooperativeId, amount, dueDate) {
  const data = await fetchJson(`${API_URL}/communications/sms/dues-reminder`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify({
      cooperative_id: cooperativeId,
      amount: Number(amount),
      due_date: dueDate,
    }),
  }, 'Failed to send dues reminder')
  if (data.status !== 'success') {
    throw new Error(data.message || 'Failed to send dues reminder')
  }
  return data
}

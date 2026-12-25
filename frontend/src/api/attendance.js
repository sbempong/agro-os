import { API_URL, authHeaders, fetchJson } from './config'

export async function fetchAttendance(cooperativeId, filters = {}) {
  if (!cooperativeId) return []
  let url = `${API_URL}/attendance/?cooperative_id=${cooperativeId}`
  if (filters.worker_id) url += `&worker_id=${filters.worker_id}`
  if (filters.date_from) url += `&date_from=${filters.date_from}`
  if (filters.date_to) url += `&date_to=${filters.date_to}`
  return fetchJson(url, { headers: authHeaders() }, 'Failed to load attendance')
}

export async function logAttendance(cooperativeId, data) {
  return fetchJson(`${API_URL}/attendance/?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify(data),
  }, 'Failed to log attendance')
}

export async function deleteAttendance(cooperativeId, attendanceId) {
  return fetchJson(`${API_URL}/attendance/${attendanceId}?cooperative_id=${cooperativeId}`, {
    method: 'DELETE', headers: authHeaders(),
  }, 'Failed to remove attendance')
}

export async function fetchAttendanceSummary(cooperativeId, periodStart, periodEnd) {
  return fetchJson(
    `${API_URL}/attendance/summary?cooperative_id=${cooperativeId}&period_start=${periodStart}&period_end=${periodEnd}`,
    { headers: authHeaders() },
    'Failed to load summary',
  )
}

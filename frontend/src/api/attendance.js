import { API_URL, authHeaders, fetchJson } from './config'
import { fetchEveryRow } from './pages'

export async function fetchAttendance(cooperativeId, filters = {}) {
  if (!cooperativeId) return []
  return fetchEveryRow('/attendance/', {
    cooperative_id: cooperativeId,
    worker_id: filters.worker_id,
    date_from: filters.date_from,
    date_to: filters.date_to,
  }, { fallback: 'Failed to load attendance' })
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

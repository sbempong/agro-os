import { API_URL, apiFetch, authHeaders, fetchJson, parseResponseError } from './config'

/**
 * Create a farmer identity or attach an existing identity to a cooperative.
 * The returned `id` is the cooperative membership ID; `farmer_id` is global.
 * @param {object} data - Member identity plus crop/animal production profile.
 */
export async function createFarmer(data) {
  return fetchJson(`${API_URL}/farmers/`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(data),
  }, 'Failed to create farmer')
}

export async function updateFarmer(farmerId, updates) {
  return fetchJson(`${API_URL}/farmers/${farmerId}`, {
    method: 'PUT',
    headers: authHeaders(true),
    body: JSON.stringify(updates),
  }, 'Failed to update member')
}

export async function deactivateFarmer(farmerId) {
  await fetchJson(`${API_URL}/farmers/${farmerId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  }, 'Failed to deactivate member')
}

/**
 * Fetch the most recent trust score breakdown for a farmer.
 * Returns null if no score has been calculated yet.
 */
export async function fetchFarmerTrustScore(farmerId) {
  const res = await apiFetch(`${API_URL}/farmers/${farmerId}/trust-score`, {
    headers: authHeaders(),
  })
  if (res.status === 404) return null
  if (!res.ok) throw await parseResponseError(res, 'Failed to load trust score')
  return res.json()
}

/**
 * Trigger a server-side trust score recalculation for a farmer.
 */
export async function recalculateTrustScore(farmerId) {
  return fetchJson(`${API_URL}/farmers/${farmerId}/recalculate-trust-score`, {
    method: 'POST',
    headers: authHeaders(),
  }, 'Failed to recalculate trust score')
}

/** One page of meeting attendance across all members, newest first: `{ items, total }`. */
export async function fetchCooperativeAttendance(cooperativeId, { page = 0, pageSize = 20 } = {}) {
  const params = new URLSearchParams({ skip: String(page * pageSize), limit: String(pageSize) })
  if (cooperativeId != null) params.set('cooperative_id', String(cooperativeId))
  return fetchJson(`${API_URL}/meetings/attendance?${params}`, { headers: authHeaders() })
}

/**
 * Record a whole meeting in one request: one attendance row per member in
 * `attendanceMap` (`{ [farmerId]: attended }`), all saved or none. Sending the
 * same meeting again updates it, so retrying after a timeout is safe. Feeds
 * the Trust Score attendance factor. Returns `{ recorded, present }` counts.
 */
export async function recordMeetingAttendance(cooperativeId, attendanceMap, { eventName, eventDate }) {
  return fetchJson(`${API_URL}/meetings/attendance`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify({
      cooperative_id: cooperativeId,
      event_name: eventName,
      event_date: eventDate,
      records: Object.entries(attendanceMap || {}).map(([farmerId, attended]) => ({
        farmer_id: Number(farmerId),
        attended: Boolean(attended),
      })),
    }),
  })
}

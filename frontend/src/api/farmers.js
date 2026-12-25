import { API_URL, apiErrorFromBody, apiFetch, authHeaders, fetchJson } from './config'

/**
 * Create a farmer identity or attach an existing identity to a cooperative.
 * The returned `id` is the cooperative membership ID; `farmer_id` is global.
 * @param {object} data - Member identity plus crop/animal production profile.
 */
export async function createFarmer(data) {
  const res = await apiFetch(`${API_URL}/farmers/`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(data),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw apiErrorFromBody(err, res.status, 'Failed to create farmer')
  }
  return res.json()
}

export async function updateFarmer(farmerId, updates) {
  const res = await apiFetch(`${API_URL}/farmers/${farmerId}`, {
    method: 'PUT',
    headers: authHeaders(true),
    body: JSON.stringify(updates),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Failed to update member')
  }
  return res.json()
}

export async function deactivateFarmer(farmerId) {
  const res = await apiFetch(`${API_URL}/farmers/${farmerId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({}))
    throw new Error(err.detail || 'Failed to deactivate member')
  }
}

/**
 * Fetch the most recent trust score breakdown for a farmer.
 * Returns null if no score has been calculated yet.
 */
export async function fetchFarmerTrustScore(farmerId) {
  const res = await apiFetch(`${API_URL}/farmers/${farmerId}/trust-score`, {
    headers: authHeaders(),
  })
  if (!res.ok) return null
  return res.json()
}

/**
 * Trigger a server-side trust score recalculation for a farmer.
 */
export async function recalculateTrustScore(farmerId) {
  const res = await apiFetch(`${API_URL}/farmers/${farmerId}/recalculate-trust-score`, {
    method: 'POST',
    headers: authHeaders(),
  })
  if (!res.ok) return null
  return res.json()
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

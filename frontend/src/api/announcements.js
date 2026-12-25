import { API_URL, authHeaders, fetchJson } from './config'
import { fetchEveryRow } from './pages'

export async function fetchAnnouncements(cooperativeId) {
  return fetchEveryRow('/announcements/', { cooperative_id: cooperativeId }, {
    maxRows: 500, pageSize: 100, fallback: 'Failed to load announcements',
  })
}

export async function createAnnouncement(cooperativeId, payload) {
  return fetchJson(`${API_URL}/announcements/?cooperative_id=${cooperativeId}`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(payload),
  }, 'Failed to create announcement')
}

export async function deleteAnnouncement(cooperativeId, id) {
  await fetchJson(`${API_URL}/announcements/${id}?cooperative_id=${cooperativeId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  }, 'Failed to delete announcement')
}

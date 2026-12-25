import { API_URL, authHeaders, fetchJson } from './config'

export async function fetchAnnouncements(cooperativeId) {
  return fetchJson(`${API_URL}/announcements/?cooperative_id=${cooperativeId}`, {
    headers: authHeaders(),
  }, 'Failed to load announcements')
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

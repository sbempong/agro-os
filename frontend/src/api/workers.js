import { API_URL, authHeaders, fetchJson } from './config'
import { fetchEveryRow } from './pages'

export async function fetchWorkers(cooperativeId) {
  if (!cooperativeId) return []
  return fetchEveryRow('/workers/', { cooperative_id: cooperativeId }, { fallback: 'Failed to load workers' })
}

export async function createWorker(cooperativeId, data) {
  return fetchJson(`${API_URL}/workers/?cooperative_id=${cooperativeId}`, {
    method: 'POST',
    headers: authHeaders(true),
    body: JSON.stringify(data),
  }, 'Failed to create worker')
}

export async function updateWorker(cooperativeId, workerId, data) {
  return fetchJson(`${API_URL}/workers/${workerId}?cooperative_id=${cooperativeId}`, {
    method: 'PATCH',
    headers: authHeaders(true),
    body: JSON.stringify(data),
  }, 'Failed to update worker')
}

export async function deleteWorker(cooperativeId, workerId) {
  await fetchJson(`${API_URL}/workers/${workerId}?cooperative_id=${cooperativeId}`, {
    method: 'DELETE',
    headers: authHeaders(),
  }, 'Failed to deactivate worker')
  return true
}

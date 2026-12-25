import { API_URL, apiFetch, authHeaders } from './config'
import { fetchEveryRow } from './pages'

export async function fetchFarmProductions(cooperativeId) {
  if (!cooperativeId) return []
  return fetchEveryRow('/production/farm/', { cooperative_id: cooperativeId })
}

export async function createFarmProduction(cooperativeId, data) {
  const res = await apiFetch(`${API_URL}/production/farm/?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify(data),
  })
  if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Failed to create farm production') }
  return res.json()
}

export async function updateFarmProduction(cooperativeId, id, data) {
  const res = await apiFetch(`${API_URL}/production/farm/${id}?cooperative_id=${cooperativeId}`, {
    method: 'PATCH', headers: authHeaders(true), body: JSON.stringify(data),
  })
  if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Failed to update farm production') }
  return res.json()
}

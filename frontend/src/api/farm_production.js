import { API_URL, authHeaders, fetchJson } from './config'
import { fetchEveryRow } from './pages'

export async function fetchFarmProductions(cooperativeId) {
  if (!cooperativeId) return []
  return fetchEveryRow('/production/farm/', { cooperative_id: cooperativeId }, { fallback: 'Failed to load farm productions' })
}

export async function createFarmProduction(cooperativeId, data) {
  return fetchJson(`${API_URL}/production/farm/?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify(data),
  }, 'Failed to create farm production')
}

export async function updateFarmProduction(cooperativeId, id, data) {
  return fetchJson(`${API_URL}/production/farm/${id}?cooperative_id=${cooperativeId}`, {
    method: 'PATCH', headers: authHeaders(true), body: JSON.stringify(data),
  }, 'Failed to update farm production')
}

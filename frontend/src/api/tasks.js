import { API_URL, authHeaders, fetchJson } from './config'

export async function fetchTasks(cooperativeId, status) {
  if (!cooperativeId) return []
  let url = `${API_URL}/tasks/?cooperative_id=${cooperativeId}`
  if (status) url += `&status=${status}`
  return fetchJson(url, { headers: authHeaders() }, 'Failed to load tasks')
}

export async function createTask(cooperativeId, data) {
  return fetchJson(`${API_URL}/tasks/?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify(data),
  }, 'Failed to create task')
}

export async function updateTask(cooperativeId, taskId, data) {
  return fetchJson(`${API_URL}/tasks/${taskId}?cooperative_id=${cooperativeId}`, {
    method: 'PATCH', headers: authHeaders(true), body: JSON.stringify(data),
  }, 'Failed to update task')
}

export async function assignWorkers(cooperativeId, taskId, workerIds) {
  return fetchJson(`${API_URL}/tasks/${taskId}/assign?cooperative_id=${cooperativeId}`, {
    method: 'POST', headers: authHeaders(true), body: JSON.stringify({ worker_ids: workerIds }),
  }, 'Failed to assign workers')
}

import { API_URL, authHeaders, fetchJson } from './config'

/** Largest page the list endpoints accept. */
const PAGE_SIZE = 500
/** Pages requested at once; enough to help without flooding a slow connection. */
const PARALLEL_PAGES = 3

function pageUrl(path, params, skip, limit) {
  const query = new URLSearchParams({ skip: String(skip), limit: String(limit) })
  Object.entries(params).forEach(([key, value]) => {
    if (value != null && value !== '') query.set(key, value)
  })
  return `${API_URL}${path}?${query}`
}

/** A record added while pages load can repeat the last row of the page before. */
function uniqueById(rows) {
  return [...new Map(rows.map((row) => [row.id, row])).values()]
}

/**
 * Load a `{ items, total, stats }` endpoint page by page, up to `maxRows`.
 * `truncated` is true when the server holds more rows than were loaded.
 * `stats` is computed by the server over every row, loaded or not.
 */
export async function fetchPagedRows(path, params = {}, { maxRows, pageSize = PAGE_SIZE } = {}) {
  const load = (skip) => fetchJson(
    pageUrl(path, params, skip, Math.min(pageSize, maxRows - skip)),
    { headers: authHeaders() },
  )
  const first = await load(0)
  const wanted = Math.min(first.total, maxRows)
  const offsets = []
  for (let skip = pageSize; skip < wanted; skip += pageSize) offsets.push(skip)

  const rows = [...first.items]
  for (let i = 0; i < offsets.length; i += PARALLEL_PAGES) {
    const pages = await Promise.all(offsets.slice(i, i + PARALLEL_PAGES).map(load))
    pages.forEach((page) => rows.push(...page.items))
  }
  return {
    rows: uniqueById(rows),
    total: first.total,
    truncated: first.total > maxRows,
    stats: first.stats ?? null,
  }
}

const truncatedLists = new WeakSet()

/** Whether `fetchEveryRow` stopped before the end of this list. */
export function isTruncated(list) {
  return truncatedLists.has(list)
}

/**
 * Load a plain-array list endpoint until a short page, up to `maxRows`.
 * These endpoints do not report a total, so check `isTruncated(rows)`.
 */
export async function fetchEveryRow(path, params = {}, { maxRows = 2000, pageSize = PAGE_SIZE, fallback = '' } = {}) {
  const rows = []
  let page
  do {
    page = await fetchJson(pageUrl(path, params, rows.length, pageSize), { headers: authHeaders() }, fallback)
    rows.push(...page)
  } while (page.length === pageSize && rows.length < maxRows)

  const unique = uniqueById(rows)
  if (page.length === pageSize) truncatedLists.add(unique)
  return unique
}

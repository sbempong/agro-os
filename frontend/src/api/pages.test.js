import { afterEach, describe, expect, it, vi } from 'vitest'
import { fetchSales } from './commerce'
import { fetchMembers, fetchTransactions } from './dashboard'
import { recordMeetingAttendance } from './farmers'
import { isTruncated } from './pages'
import { fetchWorkers } from './workers'

function serve(handler) {
  const fetchMock = vi.fn(async (url, options) => ({
    ok: true,
    status: 200,
    json: async () => handler(new window.URL(url), options),
  }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const rows = (count) => Array.from({ length: count }, (_, index) => ({ id: index + 1 }))

function pageOf(all, url) {
  const skip = Number(url.searchParams.get('skip'))
  return all.slice(skip, skip + Number(url.searchParams.get('limit')))
}

describe('paged lists', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads every member past the first page', async () => {
    const all = rows(1234)
    const fetchMock = serve((url) => ({ items: pageOf(all, url), total: all.length }))

    const result = await fetchMembers(7)

    expect(result.rows).toHaveLength(1234)
    expect(result.truncated).toBe(false)
    expect(fetchMock).toHaveBeenCalledTimes(3)
    expect(fetchMock.mock.calls[0][0]).toContain('cooperative_id=7')
  })

  it('stops at the limit and says the list is partial', async () => {
    const all = rows(3214)
    const stats = { collected_amount: 99 }
    serve((url) => ({
      items: pageOf(all, url),
      total: all.length,
      stats: url.searchParams.get('skip') === '0' ? stats : null,
    }))

    expect(await fetchTransactions(7)).toMatchObject({ total: 3214, truncated: true, stats })
    expect((await fetchTransactions(7)).rows).toHaveLength(1000)
  })

  it('drops a row repeated because a record was added between pages', async () => {
    serve((url) => {
      const skip = Number(url.searchParams.get('skip'))
      const shifted = skip === 0 ? rows(600) : [{ id: 0 }, ...rows(600)]
      return { items: pageOf(shifted, url), total: 600 }
    })

    const { rows: loaded } = await fetchMembers(7)
    expect(new Set(loaded.map((row) => row.id)).size).toBe(loaded.length)
  })

  it('fails the whole list when one page fails', async () => {
    const all = rows(900)
    vi.stubGlobal('fetch', vi.fn(async (url) => {
      const parsed = new window.URL(url)
      if (parsed.searchParams.get('skip') === '500') throw new TypeError('offline')
      return { ok: true, status: 200, json: async () => ({ items: pageOf(all, parsed), total: 900 }) }
    }))
    await expect(fetchMembers(7)).rejects.toThrow()
  })

  it('reads plain lists until a short page', async () => {
    const all = rows(620)
    serve((url) => pageOf(all, url))
    const workers = await fetchWorkers(3)
    expect(workers).toHaveLength(620)
    expect(isTruncated(workers)).toBe(false)
  })

  it('marks a plain list that was cut short', async () => {
    serve((url) => pageOf(rows(9000), url))
    const workers = await fetchWorkers(3)
    expect(workers).toHaveLength(2000)
    expect(isTruncated(workers)).toBe(true)
  })
})

describe('batched requests', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('loads receipts for every sale with one request', async () => {
    const fetchMock = serve((url) => (url.pathname === '/sales/receipts'
      ? [{ id: 5, sale_id: 2 }, { id: 6, sale_id: 2 }, { id: 7, sale_id: 3 }]
      : rows(40)))

    const sales = await fetchSales(7)

    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(sales).toHaveLength(40)
    expect(sales[0].receipts).toEqual([])
    expect(sales[1].receipts.map((receipt) => receipt.id)).toEqual([5, 6])
  })

  it('records a meeting with one request', async () => {
    const fetchMock = serve(() => ({ recorded: 2, present: 1 }))

    await recordMeetingAttendance(7, { 1: true, 2: false }, { eventName: 'AGM', eventDate: '2026-09-20' })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      cooperative_id: 7,
      event_name: 'AGM',
      event_date: '2026-09-20',
      records: [{ farmer_id: 1, attended: true }, { farmer_id: 2, attended: false }],
    })
  })
})

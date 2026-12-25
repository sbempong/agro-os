// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Payroll from './Payroll'
import { approvePayroll, fetchPayrollHistory, fetchPayrollSummary, reconcilePayroll, resolvePayout, retryPayroll } from '../../api/payroll'

vi.mock('../../api/payroll', () => ({
  fetchPayrollSummary: vi.fn(async () => ({ items: [], total_gross: 0 })),
  approvePayroll: vi.fn(),
  disbursePayroll: vi.fn(),
  reconcilePayroll: vi.fn(async () => [{ status: 'paid' }, { status: 'processing' }]),
  retryPayroll: vi.fn(async () => [{ status: 'paid' }]),
  resolvePayout: vi.fn(async () => ({ status: 'paid' })),
  fetchPayrollHistory: vi.fn(async () => [{
    period_start: '2026-09-01', period_end: '2026-09-30', status: 'processing',
    total_workers: 2, total_gross: 800, paid_at: null, payouts: [],
  }]),
}))

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('offers a status check, not another disbursement, while payouts are processing', async () => {
  const alert = vi.fn()
  vi.stubGlobal('alert', alert)
  render(<Payroll cooperativeId={7} />)
  fireEvent.click(screen.getByRole('button', { name: 'History' }))
  const check = await screen.findByRole('button', { name: 'Check status' })
  expect(screen.queryByRole('button', { name: 'Disburse' })).toBeNull()

  const loads = fetchPayrollHistory.mock.calls.length
  fireEvent.click(check)
  await waitFor(() => expect(alert).toHaveBeenCalledWith(
    'Status checked: 1 paid, 0 failed, 1 awaiting confirmation',
  ))
  expect(reconcilePayroll).toHaveBeenCalledWith(7, '2026-09-01', '2026-09-30')
  await waitFor(() => expect(fetchPayrollHistory.mock.calls.length).toBeGreaterThan(loads))
})

function historyRow(status, payouts = []) {
  return {
    period_start: '2026-09-01', period_end: '2026-09-30', status,
    total_workers: 1, total_gross: 400, paid_at: null, payouts,
  }
}

async function openHistory() {
  render(<Payroll cooperativeId={7} />)
  fireEvent.click(screen.getByRole('button', { name: 'History' }))
}

it('retries failed payouts only after confirmation', async () => {
  fetchPayrollHistory.mockResolvedValue([historyRow('failed'), historyRow('paid')])
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  vi.stubGlobal('alert', vi.fn())
  const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})
  await openHistory()
  const retry = await screen.findByRole('button', { name: 'Retry failed' })
  fireEvent.click(retry)
  expect(retryPayroll).not.toHaveBeenCalled()
  confirm.mockReturnValue(true)
  fireEvent.click(retry)
  await waitFor(() => expect(retryPayroll).toHaveBeenCalledWith(7, '2026-09-01', '2026-09-30'))
  // Every history row needs a React key.
  expect(consoleError.mock.calls.filter(([message]) => String(message).includes('key'))).toEqual([])
  consoleError.mockRestore()
})

it('resolves a stuck payout by hand with a reason', async () => {
  fetchPayrollHistory.mockResolvedValue([historyRow('processing', [{
    id: 5, worker_id: 3, gross_amount: 400, status: 'processing',
  }])])
  const prompt = vi.fn(() => null)
  vi.stubGlobal('prompt', prompt)
  await openHistory()
  fireEvent.click(await screen.findByRole('button', { name: 'Details' }))
  fireEvent.click(screen.getByRole('button', { name: 'Mark paid' }))
  expect(resolvePayout).not.toHaveBeenCalled()
  prompt.mockReturnValue('Worker showed the alert')
  fireEvent.click(screen.getByRole('button', { name: 'Mark failed' }))
  await waitFor(() => expect(resolvePayout).toHaveBeenCalledWith(7, 5, 'failed', 'Worker showed the alert'))
})

it('shows the pay unit and warns about blank hours before approval', async () => {
  fetchPayrollSummary.mockResolvedValue({
    total_gross: 0,
    items: [{
      worker_id: 3, worker_name: 'Ama', phone: '024', pay_type: 'hourly', wage_rate: 5,
      total_hours: 0, total_shifts: 1, days_worked: 1, gross_amount: 0,
      warnings: ['No hours recorded on 2026-09-02, so that work is not paid.'],
    }],
  })
  const confirm = vi.fn(() => false)
  vi.stubGlobal('confirm', confirm)
  render(<Payroll cooperativeId={7} />)
  expect(await screen.findByText('GHS 5.00 per hour')).toBeTruthy()
  expect(screen.getByText(/No hours recorded on 2026-09-02/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Approve Payroll' }))
  expect(confirm.mock.calls[0][0]).toContain('attendance warnings')
  expect(approvePayroll).not.toHaveBeenCalled()
})

it('shows why the history could not be loaded, with a retry', async () => {
  fetchPayrollHistory.mockRejectedValue(new Error('Payroll service down'))
  await openHistory()
  expect((await screen.findByRole('alert')).textContent).toContain('Payroll service down')
  expect(screen.queryByText('No payroll history yet')).toBeNull()

  fetchPayrollHistory.mockResolvedValue([historyRow('paid')])
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  await screen.findByText('paid')
  expect(screen.queryByRole('alert')).toBeNull()
})

it('keeps the history on screen but warns when a refresh fails', async () => {
  fetchPayrollHistory.mockResolvedValue([historyRow('processing')])
  vi.stubGlobal('alert', vi.fn())
  await openHistory()
  const check = await screen.findByRole('button', { name: 'Check status' })
  fetchPayrollHistory.mockRejectedValue(new Error('offline'))
  fireEvent.click(check)
  expect((await screen.findByRole('alert')).textContent).toContain('may be out of date')
  expect(screen.getByRole('button', { name: 'Check status' })).toBeTruthy()
})

// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import Payroll from './Payroll'
import { fetchPayrollHistory, reconcilePayroll } from '../../api/payroll'

vi.mock('../../api/payroll', () => ({
  fetchPayrollSummary: vi.fn(async () => ({ items: [], total_gross: 0 })),
  approvePayroll: vi.fn(),
  disbursePayroll: vi.fn(),
  reconcilePayroll: vi.fn(async () => [{ status: 'paid' }, { status: 'processing' }]),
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

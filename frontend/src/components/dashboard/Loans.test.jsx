import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Loans from './Loans'
import * as loansApi from '../../api/loans'

vi.mock('../../api/loans', () => ({
  approveLoan: vi.fn(),
  rejectLoan: vi.fn(),
  disburseLoan: vi.fn(),
  cancelLoan: vi.fn(),
  fetchDisbursementStatus: vi.fn(),
  sendLoanReminder: vi.fn(),
}))

vi.mock('../Motion', () => ({
  ModalPresence: ({ show, children }) => show ? children : null,
}))

const farmers = [{ id: 4, name: 'Ama Mensah', membership_status: 'active', phone: '0200000000' }]

function loan(overrides = {}) {
  return {
    id: 12,
    farmer_id: 4,
    amount: 1500,
    purpose: 'Seeds',
    repayment_date: '2026-09-01',
    created_at: '2026-07-01T10:00:00Z',
    status: 'requested',
    ...overrides,
  }
}

describe('Loans operations', () => {
  afterEach(cleanup)

  beforeEach(() => {
    vi.clearAllMocks()
    loansApi.fetchDisbursementStatus.mockResolvedValue({
      loan_id: 12,
      loan_status: 'requested',
      payout_status: 'none',
      transfer_reference: null,
      can_cancel: true,
      can_retry: false,
    })
  })

  it('requires confirmation before approving a requested loan', async () => {
    loansApi.approveLoan.mockResolvedValue({})
    render(<Loans farmers={farmers} loans={[loan()]} loading={false} />)

    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(loansApi.approveLoan).not.toHaveBeenCalled()

    const dialog = screen.getByRole('dialog', { name: 'Approve loan' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    const repaymentInput = screen.getByLabelText('Repayment due date')
    expect(repaymentInput.getAttribute('min')).toMatch(/^\d{4}-\d{2}-\d{2}$/)

    fireEvent.change(repaymentInput, { target: { value: '2020-01-01' } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve loan' }))
    expect(screen.getByRole('alert').textContent).toContain('future repayment due date')
    expect(loansApi.approveLoan).not.toHaveBeenCalled()

    const futureDate = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString().slice(0, 10)
    fireEvent.change(repaymentInput, { target: { value: futureDate } })
    fireEvent.click(screen.getByRole('button', { name: 'Approve loan' }))

    await waitFor(() => expect(loansApi.approveLoan).toHaveBeenCalledWith(12, futureDate))
  })

  it('checks payouts only for the loans on screen', async () => {
    const loans = Array.from({ length: 60 }, (_, index) => loan({ id: index + 1 }))
    render(<Loans loans={loans} loading={false} />)
    await screen.findAllByText('Payout: not started')
    const visible = screen.getAllByText('Payout: not started').length
    expect(visible).toBeLessThan(60)
    expect(loansApi.fetchDisbursementStatus).toHaveBeenCalledTimes(visible)
  })

  it('does not call a payout "not started" or offer to pay when its status is unknown', async () => {
    loansApi.fetchDisbursementStatus.mockRejectedValue(new Error('offline'))
    render(<Loans loans={[loan({ status: 'approved' })]} loading={false} />)
    expect(await screen.findByText('Payout: status unavailable')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Disburse' })).toBeNull()
  })

  it('requires a rejection reason and reports SMS delivery', async () => {
    loansApi.rejectLoan.mockResolvedValue({ notification_status: 'sent' })
    render(<Loans farmers={farmers} loans={[loan()]} loading={false} />)

    fireEvent.click(screen.getByRole('button', { name: 'Reject' }))
    fireEvent.click(screen.getByRole('button', { name: 'Reject and notify' }))
    expect(screen.getByRole('alert').textContent).toContain('Enter a rejection reason')
    expect(loansApi.rejectLoan).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText('Reason sent to farmer'), {
      target: { value: 'Insufficient repayment history' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Reject and notify' }))

    await waitFor(() => {
      expect(loansApi.rejectLoan).toHaveBeenCalledWith(12, 'Insufficient repayment history')
    })
    expect(await screen.findByText(/farmer was notified by SMS/i)).toBeTruthy()
  })

  it('keeps loan origination and payment initiation off the dashboard', async () => {
    loansApi.sendLoanReminder.mockResolvedValue({ status: 'sent' })
    render(<Loans farmers={farmers} loans={[loan({ status: 'disbursed' })]} loading={false} />)

    expect(screen.queryByRole('button', { name: /log loan request/i })).toBeNull()
    expect(screen.queryByRole('button', { name: /collect repayment/i })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Send reminder' }))
    fireEvent.click(
      screen.getByRole('dialog', { name: 'Send repayment reminder' })
        .querySelector('button[type="submit"]'),
    )

    await waitFor(() => expect(loansApi.sendLoanReminder).toHaveBeenCalledWith(12))
    expect(screen.queryByLabelText(/one-time password/i)).toBeNull()
    expect(await screen.findByText(/repayment reminder sent/i)).toBeTruthy()
  })

  it('shows explicit failed-payout recovery and eligible cancellation actions', async () => {
    loansApi.fetchDisbursementStatus.mockResolvedValue({
      loan_id: 12,
      loan_status: 'approved',
      payout_status: 'failed',
      transfer_reference: 'TRF-123',
      can_cancel: true,
      can_retry: true,
    })
    render(<Loans farmers={farmers} loans={[loan({ status: 'approved' })]} loading={false} />)

    expect(await screen.findByText('Payout: failed')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Retry payout' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Reconcile payout' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Disburse' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('dialog', { name: 'Cancel loan' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel loan' }))
    expect(screen.getByRole('alert').textContent).toContain('Enter a cancellation reason')
    expect(loansApi.cancelLoan).not.toHaveBeenCalled()
  })

  it('fetches payout status once per unknown loan while allowing explicit reconciliation', async () => {
    const approvedLoan = loan({ status: 'approved' })
    const { rerender } = render(<Loans farmers={farmers} loans={[approvedLoan]} loading={false} />)

    await waitFor(() => expect(loansApi.fetchDisbursementStatus).toHaveBeenCalledTimes(1))
    rerender(<Loans farmers={farmers} loans={[approvedLoan]} loading={false} dataStale />)
    expect(loansApi.fetchDisbursementStatus).toHaveBeenCalledTimes(1)

    fireEvent.click(await screen.findByRole('button', { name: 'Reconcile payout' }))

    await waitFor(() => expect(loansApi.fetchDisbursementStatus).toHaveBeenCalledTimes(2))
  })
})

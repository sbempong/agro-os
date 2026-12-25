import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Settings from './Settings'
import * as adminApi from '../../api/admin'
import * as cooperativesApi from '../../api/cooperatives'

vi.mock('../../api/admin', () => ({
  previewDemoReset: vi.fn(),
  confirmDemoReset: vi.fn(),
}))

vi.mock('../../api/cooperatives', () => ({
  updateCooperative: vi.fn(),
  provisionWallet: vi.fn(),
}))

// Billing has its own tests (BillingPanel.test.jsx); keep Settings tests focused.
vi.mock('./BillingPanel', () => ({
  default: () => <div data-testid="billing-panel" />,
}))

vi.mock('./OrganizationPanel', () => ({
  default: () => <div data-testid="organization-panel" />,
}))

const cooperative = {
  id: 1,
  name: 'AgroOS Demo Cooperative',
  location: 'Accra',
  currency: 'GHS',
  wallet_account_id: '1089700',
}

const preview = {
  dry_run: true,
  memberships: 3,
  transactions: 7,
  loans: 2,
  productions: 1,
  confirmation_phrase: 'RESET DEMO',
  confirmation_token: 'short-lived-token',
  expires_in_seconds: 300,
}

afterEach(cleanup)

describe('Settings demo reset', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('does not request a preview until opened and shows retention guidance when unavailable', async () => {
    const unavailable = new Error('Not found')
    unavailable.status = 404
    adminApi.previewDemoReset.mockRejectedValue(unavailable)

    render(<Settings cooperative={cooperative} loading={false} />)
    expect(adminApi.previewDemoReset).not.toHaveBeenCalled()

    fireEvent.click(screen.getByRole('button', { name: 'Review demo reset' }))

    expect(await screen.findByText(/approved archive or retention process/i)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Review demo reset' })).toBeNull()
  })

  it('requires the exact phrase, resets, and refreshes dashboard data', async () => {
    const onRefresh = vi.fn().mockResolvedValue()
    adminApi.previewDemoReset.mockResolvedValue(preview)
    adminApi.confirmDemoReset.mockResolvedValue({ reset: true })

    render(<Settings cooperative={cooperative} loading={false} onRefresh={onRefresh} />)
    fireEvent.click(screen.getByRole('button', { name: 'Review demo reset' }))

    const dialog = await screen.findByRole('dialog', { name: 'Confirm demo data reset' })
    expect(dialog.getAttribute('aria-modal')).toBe('true')
    expect(screen.getByText('7')).toBeTruthy()

    const confirmButton = screen.getByRole('button', { name: 'Reset demo data' })
    expect(confirmButton.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText(/Type RESET DEMO to confirm/), { target: { value: 'RESET DEMO' } })
    expect(confirmButton.disabled).toBe(false)
    fireEvent.click(confirmButton)

    await waitFor(() => {
      expect(adminApi.confirmDemoReset).toHaveBeenCalledWith('short-lived-token', 'RESET DEMO')
      expect(onRefresh).toHaveBeenCalled()
    })
    expect(await screen.findByText('Demo data was reset successfully.')).toBeTruthy()
  })
})

describe('Settings billing section', () => {
  it('renders the catalogue-driven billing panel', () => {
    const { container } = render(<Settings cooperative={cooperative} cooperativeId={1} loading={false} />)
    expect(container.querySelector('[data-testid="billing-panel"]')).toBeTruthy()
  })
})

describe('Settings wallet', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('shows the account number read-only and never submits it', async () => {
    cooperativesApi.updateCooperative.mockResolvedValue({})
    render(<Settings cooperative={cooperative} loading={false} />)

    const account = screen.getByLabelText('Moolre Account Number')
    expect(account.value).toBe('1089700')
    expect(account.disabled).toBe(true)
    expect(screen.queryByRole('button', { name: 'Create wallet' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Save Settings' }))
    await waitFor(() => expect(cooperativesApi.updateCooperative).toHaveBeenCalled())
    expect(cooperativesApi.updateCooperative.mock.calls[0][1]).not.toHaveProperty('wallet_account_id')
  })

  it('creates a wallet when the cooperative has none', async () => {
    const onRefresh = vi.fn()
    cooperativesApi.provisionWallet.mockResolvedValue({})
    render(<Settings cooperative={{ ...cooperative, wallet_account_id: null }} loading={false} onRefresh={onRefresh} />)

    fireEvent.click(screen.getByRole('button', { name: 'Create wallet' }))
    await waitFor(() => expect(cooperativesApi.provisionWallet).toHaveBeenCalledWith(1))
    expect(await screen.findByText('Wallet created successfully.')).toBeTruthy()
    expect(onRefresh).toHaveBeenCalled()
  })
})

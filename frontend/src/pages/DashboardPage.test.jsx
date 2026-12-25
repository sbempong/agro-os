import React from 'react'
import { act, cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import DashboardPage from './DashboardPage'
import * as commerce from '../api/commerce'
import { fetchCooperative } from '../api/cooperatives'
import * as dashboard from '../api/dashboard'
import { getUserRole } from '../utils/auth'

vi.mock('../api/dashboard')
vi.mock('../api/cooperatives')
vi.mock('../api/commerce')
vi.mock('../api/loans')
vi.mock('../components/dashboard/OrganizationSwitcher', () => ({ default: () => null }))
vi.mock('../components/dashboard/DashboardUserMenu', () => ({ default: () => null }))
vi.mock('../utils/auth', () => ({
  getOrganizationType: () => 'cooperative',
  getUserRole: vi.fn(() => 'admin'),
  resolveCooperativeId: (user) => user.cooperative_id,
}))

// Sections are downloaded on demand. Load them up front, so a slow machine
// compiling one on first use does not count against a test's time limit.
beforeAll(() => Promise.all([
  import('../components/dashboard/Overview'),
  import('../components/dashboard/Members'),
  import('../components/dashboard/Payments'),
  import('../components/dashboard/Production'),
]), 60000)
configure({ asyncUtilTimeout: 5000 })
vi.setConfig({ testTimeout: 20000 })

const summary = (total, extra = {}) => ({
  members: {
    total, active: total, joined_recently: 0, credit_eligible: 0, needs_review: 0,
    average_trust_score: 50, sms_reachable: 0,
  },
  dues: { collected_amount: 0, completed_count: 0 },
  top_members: [],
  review_members: [],
  recent_transactions: [],
  ...extra,
})

const list = (rows, extra = {}) => ({ rows, total: rows.length, truncated: false, stats: null, ...extra })

const member = (id, name = `Member ${id}`) => ({
  id, name, phone: `02400${id}`, membership_status: 'active', trust_score: 70, production_focus: 'crop',
})

function deferred() {
  let resolve
  const promise = new Promise((done) => { resolve = done })
  return { promise, resolve }
}

function page(user) {
  const dashboardPage = <DashboardPage user={user} onLogout={() => {}} />
  return (
    <Routes>
      <Route path="/dashboard" element={dashboardPage} />
      <Route path="/dashboard/:section" element={dashboardPage} />
    </Routes>
  )
}

function open(section, user = { cooperative_id: 1 }) {
  const entries = [`/dashboard/${section}`]
  const view = render(<MemoryRouter initialEntries={entries}>{page(user)}</MemoryRouter>)
  return {
    ...view,
    switchTo: (next) => view.rerender(<MemoryRouter initialEntries={entries}>{page(next)}</MemoryRouter>),
  }
}

const nav = (name) => screen.getByRole('button', { name })

describe('DashboardPage', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    getUserRole.mockReturnValue('admin')
    fetchCooperative.mockImplementation(async (id) => ({ id, name: `Coop ${id}`, organization_type: 'cooperative' }))
    dashboard.fetchDashboardSummary.mockResolvedValue(summary(1234))
    dashboard.fetchMembers.mockResolvedValue(list([member(1)]))
    dashboard.fetchTransactions.mockResolvedValue(list([]))
    dashboard.fetchLoans.mockResolvedValue(list([]))
    dashboard.fetchProductions.mockResolvedValue(list([]))
    commerce.fetchBuyers.mockResolvedValue([])
  })
  afterEach(cleanup)

  it('takes overview figures from the server and loads nothing else', async () => {
    dashboard.fetchDashboardSummary.mockResolvedValue(summary(1234, {
      dues: { collected_amount: 98765, completed_count: 2400 },
    }))
    open('overview')

    expect(await screen.findByText('1,234')).toBeTruthy()
    expect(screen.getByText('GHS 98,765')).toBeTruthy()
    expect(screen.getByText('2400 payments completed')).toBeTruthy()
    for (const loader of ['fetchMembers', 'fetchTransactions', 'fetchLoans', 'fetchProductions']) {
      expect(dashboard[loader]).not.toHaveBeenCalled()
    }
    expect(commerce.fetchSales).not.toHaveBeenCalled()
  })

  it('loads a section when it is opened and keeps large lists after that', async () => {
    open('members')
    expect(await screen.findByText('Member 1')).toBeTruthy()

    fireEvent.click(nav('Payments'))
    expect(await screen.findByText('Payment history')).toBeTruthy()
    fireEvent.click(nav('Members'))
    expect(await screen.findByText('Member 1')).toBeTruthy()
    expect(dashboard.fetchMembers).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Refresh all dashboard data' }))
    await waitFor(() => expect(dashboard.fetchMembers).toHaveBeenCalledTimes(2))
    // Refresh covers sections that are not open: they reload when next opened.
    fireEvent.click(nav('Payments'))
    await waitFor(() => expect(dashboard.fetchTransactions).toHaveBeenCalledTimes(2))
  })

  it('shows the real error with a retry instead of an empty list', async () => {
    dashboard.fetchMembers.mockRejectedValueOnce(new Error('Database is unavailable'))
    open('members')

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('Members could not be loaded.')
    expect(alert.textContent).toContain('Database is unavailable')
    expect(screen.queryByText('No members yet')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Member 1')).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('keeps the last records when a refresh fails', async () => {
    open('members')
    await screen.findByText('Member 1')
    dashboard.fetchMembers.mockRejectedValueOnce(new Error('Timed out'))
    fireEvent.click(screen.getByRole('button', { name: 'Refresh all dashboard data' }))

    expect((await screen.findByRole('alert')).textContent).toContain('Timed out')
    expect(screen.getByText('Member 1')).toBeTruthy()
  })

  it('opens a section when only supporting data fails', async () => {
    dashboard.fetchMembers.mockRejectedValue(new Error('Members offline'))
    open('production')
    expect(await screen.findByText('Production logs')).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toContain('Members offline')
  })

  it('ignores a response that arrives after the workspace changed', async () => {
    const slow = deferred()
    dashboard.fetchMembers.mockImplementation((id) => (
      id === 1 ? slow.promise : Promise.resolve(list([member(2, 'New Workspace Member')]))
    ))
    const view = open('members')
    await waitFor(() => expect(dashboard.fetchMembers).toHaveBeenCalledWith(1))

    view.switchTo({ cooperative_id: 2 })
    expect(await screen.findByText('New Workspace Member')).toBeTruthy()

    await act(async () => { slow.resolve(list([member(9, 'Old Workspace Member')])) })
    expect(screen.queryByText('Old Workspace Member')).toBeNull()
    expect(screen.getByText('New Workspace Member')).toBeTruthy()
  })

  it('does not reload when the same user is hydrated with more detail', async () => {
    const view = open('members')
    await screen.findByText('Member 1')
    view.switchTo({ cooperative_id: 1, name: 'Hydrated' })
    expect(dashboard.fetchMembers).toHaveBeenCalledTimes(1)
  })

  it('shows whole-cooperative totals and says when the list is partial', async () => {
    dashboard.fetchTransactions.mockResolvedValue(list(
      [{ id: 1, farmer_id: 400, member_name: 'Yaw Late', amount: 10, status: 'completed', created_at: '2026-01-01' }],
      {
        total: 3214,
        truncated: true,
        stats: { collected_amount: 45000, completed_count: 3100, ussd_amount: 45000, other_channel_amount: 0 },
      },
    ))
    open('payments')

    expect(await screen.findByText('Yaw Late')).toBeTruthy()
    expect(screen.getByText(/latest 1 of 3,214 payments/)).toBeTruthy()
    expect(screen.getByText('3100 completed payments')).toBeTruthy()
    expect(screen.getByText('3,214 records')).toBeTruthy()
  })

  it('offers members past the first hundred when logging production', async () => {
    dashboard.fetchMembers.mockResolvedValue(list(Array.from({ length: 150 }, (_, index) => member(index + 1))))
    open('production')
    await waitFor(() => expect(screen.getAllByText('Production logs')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: 'Log production' }))
    expect(screen.getByRole('option', { name: 'Member 150 (02400150)' })).toBeTruthy()
  })

  it('does not request finance data for a role that cannot open the section', async () => {
    getUserRole.mockReturnValue('sales_officer')
    open('payments')
    expect(await screen.findByText('1,234')).toBeTruthy()
    expect(dashboard.fetchTransactions).not.toHaveBeenCalled()
  })
})

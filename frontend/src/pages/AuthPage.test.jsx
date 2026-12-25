import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import AuthPage from './AuthPage'

const authMocks = vi.hoisted(() => ({
  signup: vi.fn(),
  acceptInvite: vi.fn(),
  confirmPasswordReset: vi.fn(),
  changePassword: vi.fn(),
  login: vi.fn(),
  warmAuthBackend: vi.fn(() => Promise.resolve()),
}))

vi.mock('../api/auth', () => ({
  acceptInvite: authMocks.acceptInvite,
  changePassword: authMocks.changePassword,
  confirmPasswordReset: authMocks.confirmPasswordReset,
  login: authMocks.login,
  requestPasswordReset: vi.fn(),
  signup: authMocks.signup,
  storeAuthToken: vi.fn(),
  storeAuthSession: vi.fn(),
  userFromLoginResponse: vi.fn((data) => ({ ...(data?.user || {}), cooperative: data?.cooperative_name ?? null })),
  userFromSignupResponse: vi.fn(() => ({})),
  warmAuthBackend: authMocks.warmAuthBackend,
}))

describe('AuthPage subscription signup', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    authMocks.signup.mockReset()
    window.sessionStorage.setItem('agroos-subscription-intent', JSON.stringify({
      plan: 'growth',
      organisation: 'Test Cooperative',
      location: 'Accra',
      memberCount: '125',
      role: 'Finance or operations lead',
    }))
  })

  afterEach(cleanup)

  function renderSignup() {
    render(
      <MemoryRouter initialEntries={['/login?mode=signup&plan=growth&onboarding=subscription']}>
        <AuthPage onAuth={vi.fn()} />
      </MemoryRouter>,
    )
  }

  function submitSignup() {
    fireEvent.click(screen.getByRole('button', { name: /Continue/i }))
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'admin@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret123' } })
    fireEvent.click(screen.getByRole('button', { name: /Create Growth account/i }))
  }

  it('keeps the intent when signup fails', async () => {
    authMocks.signup.mockRejectedValue(new Error('Signup failed'))
    renderSignup()
    submitSignup()

    await screen.findByText('Signup failed')
    expect(window.sessionStorage.getItem('agroos-subscription-intent')).not.toBeNull()
  })

  it('submits plan and role together and removes the intent after success', async () => {
    authMocks.signup.mockResolvedValue({ access_token: 'token' })
    renderSignup()
    submitSignup()

    await waitFor(() => expect(authMocks.signup).toHaveBeenCalledWith(expect.objectContaining({
      subscriptionPlan: 'growth',
      onboardingRole: 'Finance or operations lead',
    })))
    await waitFor(() => {
      expect(window.sessionStorage.getItem('agroos-subscription-intent')).toBeNull()
    })
  })

  it('sends checkout_ref and band for a paid subscription signup', async () => {
    window.sessionStorage.setItem('agroos-subscription-intent', JSON.stringify({
      plan: 'growth',
      band: 'plus_50',
      organisation: 'Test Cooperative',
      location: 'Accra',
      memberCount: '125',
      role: 'Finance or operations lead',
      checkout_ref: 'sub_pre_abc123',
    }))
    authMocks.signup.mockResolvedValue({ access_token: 'token' })

    render(
      <MemoryRouter initialEntries={['/login?mode=signup&plan=growth&onboarding=subscription&checkout=sub_pre_abc123']}>
        <AuthPage onAuth={vi.fn()} />
      </MemoryRouter>,
    )
    submitSignup()

    await waitFor(() => expect(authMocks.signup).toHaveBeenCalledWith(expect.objectContaining({
      subscriptionPlan: 'growth',
      subscriptionBand: 'plus_50',
      checkoutRef: 'sub_pre_abc123',
    })))
  })

  it('restores Solo Farm organization type from the paid intent', async () => {
    window.sessionStorage.setItem('agroos-subscription-intent', JSON.stringify({
      plan: 'solo',
      band: 'w20',
      organisation: 'Test Farm',
      memberCount: '25',
      org_type: 'solo_farm',
      checkout_ref: 'sub_pre_solo123',
    }))
    authMocks.signup.mockResolvedValue({ access_token: 'token' })

    render(
      <MemoryRouter initialEntries={['/login?mode=signup&plan=solo&onboarding=subscription&checkout=sub_pre_solo123']}>
        <AuthPage onAuth={vi.fn()} />
      </MemoryRouter>,
    )
    expect(screen.getByLabelText('Organization type').value).toBe('solo_farm')
    fireEvent.click(screen.getByRole('button', { name: /Continue/i }))
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'solo@example.com' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'secret123' } })
    fireEvent.click(screen.getByRole('button', { name: /Create Solo Farm account/i }))

    await waitFor(() => expect(authMocks.signup).toHaveBeenCalledWith(expect.objectContaining({
      subscriptionPlan: 'solo',
      organizationType: 'solo_farm',
      checkoutRef: 'sub_pre_solo123',
    })))
  })
})

describe('AuthPage password rule', () => {
  afterEach(() => {
    cleanup()
    vi.clearAllMocks()
  })

  function renderAt(path) {
    render(
      <MemoryRouter initialEntries={[path]}>
        <AuthPage onAuth={vi.fn()} />
      </MemoryRouter>,
    )
  }

  const type = (label, value) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

  it.each([
    ['/login?reset=tok', 'New password', /Reset password →/, authMocks.confirmPasswordReset],
    ['/login?invite=tok', 'Password', /Activate account/, authMocks.acceptInvite],
  ])('is shown and enforced at %s', async (path, label, button, submit) => {
    renderAt(path)
    screen.getByText('At least 8 characters.')

    type(label, 'seven77')
    fireEvent.click(screen.getByRole('button', { name: button }))
    await screen.findByText('Password must be at least 8 characters long.')
    expect(submit).not.toHaveBeenCalled()

    type(label, 'é'.repeat(37))
    fireEvent.click(screen.getByRole('button', { name: button }))
    await screen.findByText(/at most 72 bytes/)
    expect(submit).not.toHaveBeenCalled()

    type(label, 'long-enough')
    fireEvent.click(screen.getByRole('button', { name: button }))
    await waitFor(() => expect(submit).toHaveBeenCalledWith('tok', 'long-enough'))
  })

  it('applies to a forced change but not to signing in', async () => {
    authMocks.login.mockResolvedValue({ access_token: 'tok', password_change_required: true })
    authMocks.changePassword.mockResolvedValue({ access_token: 'new' })
    renderAt('/login')
    type('Email address', 'staff@example.com')
    type('Password', 'temp')
    fireEvent.click(screen.getByRole('button', { name: /Sign in/ }))

    await screen.findByText('Set your new password')
    expect(authMocks.login).toHaveBeenCalledWith('staff@example.com', 'temp')
    type('New password', 'short')
    fireEvent.click(screen.getByRole('button', { name: /Set password/ }))
    await screen.findByText('Password must be at least 8 characters long.')

    type('New password', 'long-enough')
    fireEvent.click(screen.getByRole('button', { name: /Set password/ }))
    await waitFor(() => expect(authMocks.changePassword).toHaveBeenCalledWith('tok', 'long-enough', 'temp'))
  })
})

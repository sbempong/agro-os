import React from 'react'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import SMS from './SMS'
import { fetchSMSLogs } from '../../api/communications'

vi.mock('../../api/communications', () => ({
  fetchSMSLogs: vi.fn(),
  sendBroadcast: vi.fn(),
  sendDuesReminder: vi.fn(),
}))

describe('SMS broadcasts', () => {
  afterEach(cleanup)

  it('counts only members a broadcast can reach', async () => {
    fetchSMSLogs.mockResolvedValue([])
    render(<SMS cooperativeId={1} members={{ total: 400, active: 380, sms_reachable: 250 }} />)
    expect(await screen.findByText('250 of 380 agreed to SMS')).toBeTruthy()
  })

  it('shows a history error with a retry', async () => {
    fetchSMSLogs.mockRejectedValueOnce(new Error('Logs unavailable'))
    render(<SMS cooperativeId={1} />)
    expect((await screen.findByRole('alert')).textContent).toContain('Logs unavailable')
    fetchSMSLogs.mockResolvedValue([])
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await vi.waitFor(() => expect(screen.queryByRole('alert')).toBeNull())
  })
})

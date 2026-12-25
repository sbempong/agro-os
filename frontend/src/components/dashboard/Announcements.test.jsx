import React from 'react'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Announcements from './Announcements'
import { createAnnouncement, fetchAnnouncements } from '../../api/announcements'

vi.mock('../../api/announcements', () => ({
  fetchAnnouncements: vi.fn(),
  createAnnouncement: vi.fn(),
  deleteAnnouncement: vi.fn(),
}))

describe('Announcements', () => {
  beforeEach(() => {
    fetchAnnouncements.mockResolvedValue([
      {
        id: 9,
        title: 'Monthly meeting',
        body: 'Meet at the cooperative office.',
        send_sms: false,
        created_at: '2026-08-17T10:00:00',
      },
    ])
  })

  afterEach(() => {
    cleanup()
    vi.unstubAllGlobals()
    vi.clearAllMocks()
  })

  it('keeps announcements read-only for operational roles', async () => {
    render(<Announcements cooperativeId={4} userRole="farm_manager" />)

    expect(await screen.findByText('Monthly meeting')).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Post announcement' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Delete announcement/ })).toBeNull()
  })

  it('says when an announcement was posted but not texted', async () => {
    const alert = vi.fn()
    vi.stubGlobal('alert', alert)
    createAnnouncement.mockResolvedValue({ id: 10, sms_sent: 0, sms_message: 'SMS quota of 100 exceeded for this month.' })
    render(<Announcements cooperativeId={4} userRole="admin" />)

    fireEvent.change(await screen.findByLabelText('Title'), { target: { value: 'Dues' } })
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'Please pay.' } })
    fireEvent.click(screen.getByLabelText(/Broadcast via SMS/))
    fireEvent.click(screen.getByRole('button', { name: 'Post announcement' }))
    await waitFor(() => expect(alert).toHaveBeenCalledWith(
      'Announcement posted. SMS quota of 100 exceeded for this month.',
    ))
  })

  it('exposes labelled delete controls only to administrators', async () => {
    render(<Announcements cooperativeId={4} userRole="admin" />)

    expect(await screen.findByRole('button', {
      name: 'Delete announcement: Monthly meeting',
    })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Post announcement' })).toBeTruthy()
  })
})

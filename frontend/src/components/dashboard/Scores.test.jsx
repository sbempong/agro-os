import React from 'react'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import Scores from './Scores'
import { fetchFarmerTrustScore, recalculateTrustScore } from '../../api/farmers'

vi.mock('../../api/farmers', () => ({
  fetchFarmerTrustScore: vi.fn(),
  recalculateTrustScore: vi.fn(),
}))

const farmers = [
  { id: 1, name: 'Ama Mensah', phone: '1', trust_score: 90 },
  { id: 2, name: 'Kofi Boateng', phone: '2', trust_score: 67.6 },
]

const breakdown = (value) => ({
  payment_compliance: value,
  production_history: value,
  loan_repayment: value,
  attendance: value,
  calculated_at: '2026-09-01T10:00:00Z',
})

describe('Scores', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    fetchFarmerTrustScore.mockResolvedValue(breakdown(0.5))
  })
  afterEach(cleanup)

  it('ignores a breakdown that arrives after another member is selected', async () => {
    let finishFirst
    fetchFarmerTrustScore.mockImplementation((id) => (id === 1
      ? new Promise((resolve) => { finishFirst = resolve })
      : Promise.resolve(breakdown(0.22))))
    render(<Scores farmers={farmers} loading={false} />)
    fireEvent.click(screen.getByText('Kofi Boateng'))
    expect((await screen.findAllByText('22%')).length).toBeGreaterThan(0)

    await act(async () => { finishFirst(breakdown(0.99)) })
    expect(screen.queryAllByText('99%')).toHaveLength(0)
  })

  it('says why a breakdown or recalculation failed', async () => {
    fetchFarmerTrustScore.mockRejectedValue(new Error('Score service down'))
    render(<Scores farmers={farmers} loading={false} />)
    expect(await screen.findByText(/breakdown could not be loaded. Score service down/)).toBeTruthy()

    recalculateTrustScore.mockRejectedValue(new Error('Not allowed'))
    fireEvent.click(screen.getByRole('button', { name: /recalculate/i }))
    expect(await screen.findByText(/could not be recalculated. Not allowed/)).toBeTruthy()
  })

  it('does not round a score up into eligibility', async () => {
    render(<Scores farmers={[farmers[1]]} loading={false} />)
    expect(await screen.findByText(/\(67.6\/100\) is below the 68-point/)).toBeTruthy()
  })
})

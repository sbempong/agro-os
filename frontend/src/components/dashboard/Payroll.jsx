import { Fragment, useCallback, useEffect, useState } from 'react'
import { CheckCircle, XCircle, Clock, AlertTriangle } from 'lucide-react'
import { fetchPayrollSummary, approvePayroll, disbursePayroll, reconcilePayroll, resolvePayout, retryPayroll, fetchPayrollHistory } from '../../api/payroll'
import { formatWageRate } from '../../utils/pay'
import UpgradePrompt from './UpgradePrompt'
import { LoadError } from './DashboardNotices'
import DashboardTableToolbar from './DashboardTableToolbar'
import DashboardPagination from './DashboardPagination'

const PAGE_SIZE = 20

function getTodayString() {
  return new Date().toISOString().slice(0, 10)
}

function getMonthStart() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-01`
}

const STATUS_BADGE = {
  pending:  { className: 'badge badge-pending', icon: Clock },
  approved: { className: 'badge badge-approved', icon: AlertTriangle },
  processing: { className: 'badge badge-pending', icon: Clock },
  paid:     { className: 'badge badge-paid', icon: CheckCircle },
  failed:   { className: 'badge badge-failed', icon: XCircle },
}

function payoutCounts(results) {
  const count = status => results.filter(r => r.status === status).length
  const waiting = count('processing')
  return `${count('paid')} paid, ${count('failed')} failed`
    + (waiting ? `, ${waiting} awaiting confirmation` : '')
}

export default function Payroll({ cooperativeId }) {
  const [tab, setTab] = useState('summary')
  const [periodStart, setPeriodStart] = useState(getMonthStart)
  const [periodEnd, setPeriodEnd] = useState(getTodayString)

  const [summary, setSummary] = useState(null)
  const [history, setHistory] = useState(null)
  const [historyError, setHistoryError] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [approving, setApproving] = useState(false)
  const [disbursing, setDisbursing] = useState(false)
  const [checking, setChecking] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [resolving, setResolving] = useState(false)

  const [expandedPeriod, setExpandedPeriod] = useState(null)
  const [page, setPage] = useState(0)

  const loadSummary = useCallback(() => {
    if (!cooperativeId || !periodStart || !periodEnd) return
    setLoading(true)
    setError(null)
    fetchPayrollSummary(cooperativeId, periodStart, periodEnd)
      .then(setSummary)
      .catch(setError)
      .finally(() => setLoading(false))
  }, [cooperativeId, periodStart, periodEnd])

  const loadHistory = useCallback(() => {
    if (!cooperativeId) return
    setHistoryError(null)
    fetchPayrollHistory(cooperativeId)
      .then(setHistory)
      .catch(setHistoryError)
  }, [cooperativeId])

  useEffect(() => { loadSummary() }, [loadSummary])
  useEffect(() => { if (tab === 'history') loadHistory() }, [loadHistory, tab])

  const pageCount = summary ? Math.ceil(summary.items.length / PAGE_SIZE) : 0
  const paged = summary ? summary.items.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE) : []

  async function handleApprove() {
    const warned = summary.items.filter(item => item.warnings?.length).length
    const note = warned ? `\n\n${warned} worker(s) have attendance warnings. Approved periods cannot be recalculated.` : ''
    if (!confirm(`Approve payroll for this period?${note}`)) return
    setApproving(true)
    try {
      await approvePayroll(cooperativeId, periodStart, periodEnd)
      alert('Payroll approved successfully')
      loadSummary()
    } catch (e) { alert(e.message) }
    finally { setApproving(false) }
  }

  async function handleDisburse(ps, pe) {
    if (!confirm('Disburse payments for this period?')) return
    setDisbursing(true)
    try {
      const results = await disbursePayroll(cooperativeId, ps, pe)
      alert(`Disbursement complete: ${payoutCounts(results)}`)
    } catch (e) { alert(e.message) }
    finally {
      setDisbursing(false)
      loadHistory()
    }
  }

  async function handleCheckStatus(ps, pe) {
    setChecking(true)
    try {
      alert(`Status checked: ${payoutCounts(await reconcilePayroll(cooperativeId, ps, pe))}`)
    } catch (e) { alert(e.message) }
    finally {
      setChecking(false)
      loadHistory()
    }
  }

  async function handleRetry(ps, pe) {
    if (!confirm('Send the failed payouts for this period again?')) return
    setRetrying(true)
    try {
      alert(`Retry complete: ${payoutCounts(await retryPayroll(cooperativeId, ps, pe))}`)
    } catch (e) { alert(e.message) }
    finally {
      setRetrying(false)
      loadHistory()
    }
  }

  async function handleResolve(payout, outcome) {
    const amount = `GHS ${payout.gross_amount.toFixed(2)} for worker #${payout.worker_id}`
    const reason = window.prompt(outcome === 'paid'
      ? `Mark ${amount} as paid?\nNo money is sent. Say how you know it arrived:`
      : `Mark ${amount} as failed?\nIt can then be sent again. Say how you know the worker was not paid:`)
    if (reason === null) return
    setResolving(true)
    try {
      await resolvePayout(cooperativeId, payout.id, outcome, reason)
    } catch (e) { alert(e.message) }
    finally {
      setResolving(false)
      loadHistory()
    }
  }

  return (
    <div className="section-card">
      <div className="section-header">
        <h2>Payroll</h2>
        <div className="tab-bar">
          <button className={`tab ${tab === 'summary' ? 'active' : ''}`} onClick={() => setTab('summary')}>Summary</button>
          <button className={`tab ${tab === 'history' ? 'active' : ''}`} onClick={() => { setTab('history'); loadHistory() }}>History</button>
        </div>
      </div>

      {tab === 'summary' && (
        <>
          <DashboardTableToolbar>
            <label>
              Period start
              <input type="date" value={periodStart}
                onChange={e => { setPage(0); setPeriodStart(e.target.value) }} />
            </label>
            <label>
              Period end
              <input type="date" value={periodEnd}
                onChange={e => { setPage(0); setPeriodEnd(e.target.value) }} />
            </label>
          </DashboardTableToolbar>

          {loading && <div className="skeleton-box" style={{ height: 300 }} />}
          <UpgradePrompt error={error} className="error-banner" />
          {!loading && !error && summary && (
            <>
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Worker Name</th>
                    <th>Phone</th>
                    <th>Wage Rate</th>
                    <th>Total Hours</th>
                    <th>Days</th>
                    <th>Shifts</th>
                    <th>Gross Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {paged.map((item) => (
                    <tr key={item.worker_id}>
                      <td>
                        {item.worker_name}
                        {item.warnings?.map(warning => (
                          <div key={warning} className="text-danger" role="note">
                            <AlertTriangle size={14} /> {warning}
                          </div>
                        ))}
                      </td>
                      <td>{item.phone}</td>
                      <td>{formatWageRate(item.wage_rate, item.pay_type)}</td>
                      <td>{item.total_hours}</td>
                      <td>{item.days_worked}</td>
                      <td>{item.total_shifts}</td>
                      <td><strong>GHS {item.gross_amount.toFixed(2)}</strong></td>
                    </tr>
                  ))}
                  {summary.items.length > 0 && (
                    <tr className="total-row">
                      <td colSpan={5} /><td><strong>Total</strong></td>
                      <td><strong>GHS {summary.total_gross.toFixed(2)}</strong></td>
                    </tr>
                  )}
                  {paged.length === 0 && (
                    <tr><td colSpan={7} className="empty-state">No attendance data for this period</td></tr>
                  )}
                </tbody>
              </table>

              <DashboardPagination page={page} pageCount={pageCount} onPage={setPage}
                total={summary.items.length}
                rangeStart={page * PAGE_SIZE + 1}
                rangeEnd={Math.min((page + 1) * PAGE_SIZE, summary.items.length)} />

              <div style={{ marginTop: 16, display: 'flex', gap: 8 }}>
                <button className="btn btn-primary" onClick={handleApprove} disabled={approving || summary.items.length === 0}>
                  {approving ? 'Approving…' : 'Approve Payroll'}
                </button>
              </div>
            </>
          )}
        </>
      )}

      {tab === 'history' && (
        <>
          {historyError && (
            <LoadError
              title={history ? 'Payroll history could not be refreshed. These statuses may be out of date.' : 'Payroll history could not be loaded.'}
              errors={[historyError]}
              onRetry={loadHistory}
            />
          )}
          {!history && !historyError && <div className="skeleton-box" style={{ height: 300 }} />}
          {history && <table className="data-table">
            <thead>
              <tr>
                <th>Period</th>
                <th>Status</th>
                <th>Workers</th>
                <th>Total Gross</th>
                <th>Paid At</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {history.map((period) => {
                const key = `${period.period_start}_${period.period_end}_${period.status}`
                const BadgeConfig = STATUS_BADGE[period.status] || STATUS_BADGE.pending
                const BadgeIcon = BadgeConfig.icon
                const isExpanded = expandedPeriod === key
                return (
                  <Fragment key={key}>
                    <tr className={isExpanded ? 'row-expanded' : ''}>
                      <td>{period.period_start} &mdash; {period.period_end}</td>
                      <td>
                        <span className={BadgeConfig.className}>
                          <BadgeIcon size={14} /> {period.status}
                        </span>
                      </td>
                      <td>{period.total_workers}</td>
                      <td>GHS {period.total_gross.toFixed(2)}</td>
                      <td>{period.paid_at ? new Date(period.paid_at).toLocaleDateString() : '—'}</td>
                      <td>
                        <button className="btn btn-sm" onClick={() => setExpandedPeriod(isExpanded ? null : key)}>
                          {isExpanded ? 'Collapse' : 'Details'}
                        </button>
                        {period.status === 'approved' && (
                          <button className="btn btn-primary btn-sm" style={{ marginLeft: 4 }}
                            onClick={() => handleDisburse(period.period_start, period.period_end)}
                            disabled={disbursing}>
                            {disbursing ? '…' : 'Disburse'}
                          </button>
                        )}
                        {period.status === 'processing' && (
                          <button className="btn btn-sm" style={{ marginLeft: 4 }}
                            onClick={() => handleCheckStatus(period.period_start, period.period_end)}
                            disabled={checking}>
                            {checking ? '…' : 'Check status'}
                          </button>
                        )}
                        {period.status === 'failed' && (
                          <button className="btn btn-sm" style={{ marginLeft: 4 }}
                            onClick={() => handleRetry(period.period_start, period.period_end)}
                            disabled={retrying}>
                            {retrying ? '…' : 'Retry failed'}
                          </button>
                        )}
                      </td>
                    </tr>
                    {isExpanded && period.payouts.map(p => (
                      <tr key={p.id} className="detail-row">
                        <td colSpan={2} style={{ paddingLeft: 32 }}>
                          Worker #{p.worker_id} &mdash; GHS {p.gross_amount.toFixed(2)}
                        </td>
                        <td colSpan={2}>
                          {p.provider_payment_ref ? `Ref: ${p.provider_payment_ref}` : ''}
                        </td>
                        <td colSpan={2}>
                          {p.failure_reason && <span className="text-danger">{p.failure_reason}</span>}
                          {p.status === 'processing' && (
                            <div style={{ display: 'flex', gap: 4, marginTop: 4 }}>
                              <button className="btn btn-sm" disabled={resolving}
                                onClick={() => handleResolve(p, 'paid')}>Mark paid</button>
                              <button className="btn btn-sm" disabled={resolving}
                                onClick={() => handleResolve(p, 'failed')}>Mark failed</button>
                            </div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </Fragment>
                )
              })}
              {history.length === 0 && (
                <tr><td colSpan={6} className="empty-state">No payroll history yet</td></tr>
              )}
            </tbody>
          </table>}
        </>
      )}
    </div>
  )
}

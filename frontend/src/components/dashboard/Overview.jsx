// src/components/dashboard/Overview.jsx
import { OverviewSkeleton } from './DashboardSkeleton'
import { memberProductionDescription, productionFocusLabel, productionFocus } from '../../utils/production'

const scoreTier = (score) => {
  if (score >= 82) return 'sh'
  if (score >= 60) return 'sm'
  return 'sl'
}

function fmtGHS(amount) {
  return `GHS ${Number(amount).toLocaleString('en-GH', { minimumFractionDigits: 0, maximumFractionDigits: 0 })}`
}

export default function Overview({ summary, loading, onNavigate }) {
  if (loading || !summary) return <OverviewSkeleton />

  // Counted by the server over the whole cooperative, not over loaded rows.
  const { members, dues, top_members: topScores, review_members: reviewQueue } = summary
  const totalMembers = members.total

  // ── Recent transactions ──────────────────────────────────────────────────
  const recentTxns = summary.recent_transactions
    .map(tx => {
      const name   = tx.member_name || `Farmer #${tx.farmer_id}`
      const date   = new Date(tx.created_at).toLocaleDateString('en-US', { month: 'short', day: '2-digit' })

      let method = 'Manual'
      if (['13', '6', '7'].includes(tx.channel)) method = 'USSD'
      else if (tx.channel) method = tx.channel

      let cls = 'bdg-amber'; let label = 'Pending'
      if (tx.status === 'completed') { cls = 'bdg-green'; label = 'Paid' }
      if (tx.status === 'failed')    { cls = 'bdg-red';   label = 'Failed' }

      return { name, id: `#${tx.id}`, amt: fmtGHS(tx.amount), method, date, label, cls, key: tx.id }
    })

  return (
    <>
      {/* ── Stat cards ── */}
      <div className="stat-row">
        {[
          ['Total members',  totalMembers.toLocaleString(),
            members.joined_recently > 0 ? `+${members.joined_recently} this month` : `${members.active} active`],
          ['Dues collected',  dues.collected_amount > 0 ? fmtGHS(dues.collected_amount) : '—',
            `${dues.completed_count} payment${dues.completed_count !== 1 ? 's' : ''} completed`],
          ['Credit eligible', members.credit_eligible, `of ${totalMembers} member${totalMembers !== 1 ? 's' : ''} assessed`],
          ['Avg trust score', members.average_trust_score ?? '—', 'AgroCredit engine'],
        ].map(([lbl, val, sub]) => (
          <div key={lbl} className="stat-card">
            <div className="stat-lbl">{lbl}</div>
            <div className="stat-val serif">{val}</div>
            <div className="stat-sub">{sub}</div>
          </div>
        ))}
      </div>

      <div className="admin-grid">
        {/* ── Recent payments ── */}
        <div className="admin-card">
          <div className="admin-card-head">
            <span className="admin-card-title serif">Recent payments</span>
            <button type="button" className="admin-card-action dashboard-link-button" onClick={() => onNavigate?.('payments')}>
              View payments
            </button>
          </div>
          {recentTxns.length === 0 ? (
            <div style={{ padding: '28px 20px', color: 'var(--muted)', fontSize: 14 }}>
              No transactions yet. Start collecting dues to see payment history here.
            </div>
          ) : (
            <div className="table-scroll">
              <div className="pt-head">
                {['Member', 'Amount', 'Method', 'Date', 'Status'].map(h => (
                  <span key={h} className="pt-lbl">{h}</span>
                ))}
              </div>
              {recentTxns.map(({ name, id, amt, method, date, label, cls, key }) => (
                <div key={key} className="pt-row">
                  <div>
                    <div className="pt-name">{name}</div>
                    <div className="pt-id">{id}</div>
                  </div>
                  <span className="pt-v">{amt}</span>
                  <span className="pt-m">{method}</span>
                  <span className="pt-m">{date}</span>
                  <span className={`bdg ${cls}`}>{label}</span>
                </div>
              ))}
            </div>
          )}
        </div>

        {/* ── Top trust scores ── */}
        <div className="admin-card">
          <div className="admin-card-head">
            <span className="admin-card-title serif">Top credit scores</span>
            <button type="button" className="admin-card-action dashboard-link-button" onClick={() => onNavigate?.('scores')}>
              View scores
            </button>
          </div>
          {topScores.length === 0 ? (
            <div style={{ padding: '28px 20px', color: 'var(--muted)', fontSize: 14 }}>
              {totalMembers === 0
                ? 'Add members to start building trust scores.'
                : 'No members have reached the credit threshold yet. Record payments and production data.'}
            </div>
          ) : (
            topScores.map(farmer => (
              <div key={farmer.id} className="score-item">
                <div>
                  <div className="score-item-name">{farmer.name}</div>
                  <div className="score-item-region">
                    {farmer.location || '—'} · {productionFocusLabel(productionFocus(farmer))}: {memberProductionDescription(farmer)}
                  </div>
                </div>
                <span className={`score-bdg ${scoreTier(farmer.trust_score)}`}>
                  {Math.round(farmer.trust_score)}
                </span>
              </div>
            ))
          )}
        </div>
      </div>

      {/* ── Credit review queue ── */}
      <div className="admin-card" style={{ marginTop: 20 }}>
        <div className="admin-card-head">
          <span className="admin-card-title serif">Credit review queue</span>
          <button type="button" className="admin-card-action dashboard-link-button" onClick={() => onNavigate?.('scores')}>
            {members.needs_review > 0 ? `${members.needs_review} need attention` : 'All clear'}
          </button>
        </div>
        {reviewQueue.length === 0 ? (
          <div style={{ padding: '28px 20px', color: 'var(--muted)', fontSize: 14 }}>
            {totalMembers === 0
              ? 'No members yet.'
              : 'No members flagged for review — all assessed members meet the credit threshold.'}
          </div>
        ) : (
          <div className="review-grid">
            {reviewQueue.map(farmer => (
              <div key={farmer.id} className="review-card">
                <div className="review-top">
                  <div>
                    <div className="pt-name">{farmer.name}</div>
                    <div className="pt-id">#{farmer.id} · {productionFocusLabel(productionFocus(farmer))}: {memberProductionDescription(farmer)}</div>
                  </div>
                  <span className={`score-bdg ${scoreTier(farmer.trust_score)}`}>
                    {farmer.trust_score > 0 ? Math.round(farmer.trust_score) : '—'}
                  </span>
                </div>
                <div className="review-rec">
                  {farmer.trust_score < 40
                    ? 'Defer credit and require dues recovery'
                    : 'Review manually before approval'}
                </div>
                <div className="review-reason">
                  {farmer.membership_status === 'suspended'
                    ? 'Account suspended'
                    : farmer.trust_score === 0
                    ? 'No payment or production data recorded yet'
                    : 'Trust score below credit threshold'}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </>
  )
}

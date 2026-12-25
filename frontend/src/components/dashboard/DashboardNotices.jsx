import React from 'react'
import { formatTransportError, isEntitlementError } from '../../api/config'
import UpgradePrompt from './UpgradePrompt'

const errorBannerStyle = {
  background: '#FEF2F2',
  borderColor: '#FECACA',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'space-between',
  gap: 16,
}

/** A failed load, with the reason and a way to try again. */
export function LoadError({ title, errors, onRetry }) {
  const upgrade = errors.find(isEntitlementError)
  if (upgrade) return <UpgradePrompt error={upgrade} />
  const reasons = [...new Set(errors.map(formatTransportError))].join(' · ')
  return (
    <div className="info-banner info-banner-row" role="alert" style={errorBannerStyle}>
      <span><strong>{title}</strong> {reasons}</span>
      <button
        type="button"
        className="btn-lg"
        style={{ padding: '8px 16px', fontSize: 13, flexShrink: 0 }}
        onClick={onRetry}
      >
        Retry
      </button>
    </div>
  )
}

/** Says when a list holds only part of the records, so nobody reads it as all of them. */
export function PartialListNotice({ children }) {
  return <div className="info-banner" role="status" style={{ marginBottom: 16 }}>{children}</div>
}

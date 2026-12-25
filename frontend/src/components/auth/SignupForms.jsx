import React from 'react'
import { ArrowLeft, ArrowRight, Building2, Mail, MapPin } from 'lucide-react'
import { PASSWORD_HINT } from '../../utils/password'
import { AuthError, Field, PasswordField } from './AuthFields'

const SIZE_OPTIONS = [
  { label: '1–10', value: 5 },
  { label: '11–50', value: 25 },
  { label: '51–200', value: 100 },
  { label: '201–500', value: 350 },
  { label: '500+', value: 750 },
]

function subscriptionPlanName(plan) {
  if (plan === 'growth') return 'Growth'
  if (plan === 'solo') return 'Solo Farm'
  return 'Starter'
}

function StepDots({ total, current }) {
  return (
    <div style={{ display: 'flex', gap: 8, justifyContent: 'center', marginBottom: 32 }}>
      {Array.from({ length: total }).map((_, i) => (
        <div
          key={i}
          style={{
            width: i === current ? 24 : 8,
            height: 8,
            borderRadius: 99,
            background: i === current ? 'var(--g)' : i < current ? 'var(--gl)' : 'var(--border)',
            transition: 'all 0.3s ease',
          }}
        />
      ))}
    </div>
  )
}

function SizePills({ value, onChange }) {
  return (
    <fieldset style={{ margin: 0, marginBottom: 16, padding: 0, border: 0 }}>
      <legend style={{ display: 'block', marginBottom: 8, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
        Cooperative size (members)
      </legend>
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
        {SIZE_OPTIONS.map(opt => (
          <button
            key={opt.value}
            type="button"
            onClick={() => onChange(opt.value)}
            aria-pressed={value === opt.value}
            style={{
              padding: '10px 0',
              borderRadius: 8,
              fontSize: 13,
              fontWeight: 600,
              fontFamily: "'DM Sans', sans-serif",
              cursor: 'pointer',
              transition: 'all 0.18s',
              border: value === opt.value ? '2px solid var(--g)' : '1.5px solid var(--border)',
              background: value === opt.value ? 'rgba(26,71,49,0.07)' : '#fff',
              color: value === opt.value ? 'var(--g)' : 'var(--muted)',
            }}
          >
            {opt.label}
          </button>
        ))}
      </div>
    </fieldset>
  )
}

/** Step 1 of 2: the cooperative or farm. */
export function OrganizationStep({
  subscriptionIntent,
  cooperativeName,
  onCooperativeNameChange,
  organizationType,
  onOrganizationTypeChange,
  location,
  onLocationChange,
  memberCount,
  onMemberCountChange,
  error,
  backendWarming,
  onSubmit,
}) {
  return (
    <>
      <StepDots total={2} current={0} />
      {subscriptionIntent && (
        <div className="subscription-auth-context">
          <span>{subscriptionIntent.plan} plan</span>
          <strong>Subscription onboarding in progress</strong>
          <p>Your organisation details have carried over from the plan review.</p>
        </div>
      )}
      <h2 className="serif" style={{ fontSize: 26, marginBottom: 6 }}>
        {subscriptionIntent ? 'Confirm your organisation' : 'About your cooperative'}
      </h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 28 }}>
        {subscriptionIntent
          ? `Complete the organisation profile for the ${subscriptionPlanName(subscriptionIntent.plan)} workspace.`
          : 'Tell us about your farm or cooperative to get started.'}
      </p>

      {backendWarming && !error && (
        <div className="info-banner" style={{ marginBottom: 20, fontSize: 13 }}>
          Connecting to AgroOS servers… first sign-up after idle may take up to a minute.
        </div>
      )}

      <AuthError error={error} />

      <form onSubmit={onSubmit}>
        <Field
          label="Cooperative / farm name *"
          icon={Building2}
          value={cooperativeName}
          onChange={e => onCooperativeNameChange(e.target.value)}
          placeholder="e.g. Tamale Farmers Union"
          required
        />
        <div className="form-group">
          <label htmlFor="org-type">Organization type</label>
          <div style={{ position: 'relative' }}>
            <Building2 size={16} style={{ position: 'absolute', left: 12, top: '50%', transform: 'translateY(-50%)', color: 'var(--muted)' }} />
            <select
              id="org-type"
              className="auth-input"
              value={organizationType}
              onChange={e => onOrganizationTypeChange(e.target.value)}
              style={{
                width: '100%',
                padding: '11px 12px 11px 38px',
                border: '1.5px solid var(--border)',
                borderRadius: 8,
                fontSize: 14,
                fontFamily: "'DM Sans', sans-serif",
                background: '#fff',
                color: 'var(--text)',
                outline: 'none',
                appearance: 'auto',
              }}
            >
              <option value="cooperative">Cooperative</option>
              <option value="solo_farm">Solo Farm</option>
            </select>
          </div>
        </div>
        <Field
          label="Location (optional)"
          icon={MapPin}
          value={location}
          onChange={e => onLocationChange(e.target.value)}
          placeholder="e.g. Northern Region, Ghana"
        />
        <SizePills value={memberCount} onChange={onMemberCountChange} />

        <button
          type="submit"
          className="btn-lg"
          style={{ width: '100%', marginTop: 8, display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 8 }}
        >
          Continue <ArrowRight size={16} />
        </button>
      </form>
    </>
  )
}

/** Step 2 of 2: the administrator's login. */
export function AccountStep({
  subscriptionIntent,
  cooperativeName,
  location,
  memberCount,
  email,
  onEmailChange,
  password,
  onPasswordChange,
  showPassword,
  onTogglePassword,
  error,
  loading,
  onSubmit,
  onBack,
}) {
  return (
    <>
      <StepDots total={2} current={1} />

      <button
        onClick={onBack}
        style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--muted)', fontSize: 13, marginBottom: 20, display: 'flex', alignItems: 'center', gap: 6, padding: 0 }}
      >
        <ArrowLeft size={14} /> Back
      </button>

      <h2 className="serif" style={{ fontSize: 26, marginBottom: 4 }}>Create your account</h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 4 }}>
        Admin account for <strong style={{ color: 'var(--g)' }}>{cooperativeName}</strong>
      </p>
      <p style={{ color: 'var(--muted)', fontSize: 13, marginBottom: 28 }}>
        You'll manage everything from here.
      </p>

      <AuthError error={error} />

      <form onSubmit={onSubmit}>
        <Field
          label="Email address"
          icon={Mail}
          type="email"
          value={email}
          onChange={e => onEmailChange(e.target.value)}
          placeholder="you@cooperative.com"
          required
        />
        <PasswordField
          label="Password"
          value={password}
          hint={PASSWORD_HINT}
          onChange={e => onPasswordChange(e.target.value)}
          placeholder="Create a strong password"
          visible={showPassword}
          onToggle={onTogglePassword}
        />

        <div style={{
          background: 'rgba(26,71,49,0.06)', borderRadius: 8, padding: '10px 14px',
          fontSize: 12, color: 'var(--muted)', marginBottom: 16,
        }}>
          Your account will have full administrator access to <strong>{cooperativeName}</strong>
          {memberCount ? ` (≈${memberCount} members)` : ''}
          {location ? ` in ${location}` : ''}.
        </div>

        <button
          type="submit"
          className="btn-lg"
          disabled={loading}
          style={{ width: '100%', display: 'flex', justifyContent: 'center', alignItems: 'center', gap: 8 }}
        >
          {loading
            ? 'Creating account…'
            : subscriptionIntent
            ? `Create ${subscriptionPlanName(subscriptionIntent.plan)} account →`
            : 'Get started free →'}
        </button>
      </form>
    </>
  )
}

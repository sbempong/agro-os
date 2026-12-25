import React from 'react'
import { PASSWORD_HINT } from '../../utils/password'
import { AuthError, PasswordField } from './AuthFields'

/** Used to reset a password, accept an invite and replace a temporary password. */
export default function NewPasswordForm({
  title,
  description,
  label,
  placeholder,
  submitLabel,
  loadingLabel,
  password,
  onPasswordChange,
  showPassword,
  onTogglePassword,
  error,
  loading,
  onSubmit,
  onReturnToLogin,
}) {
  return (
    <>
      <h2 className="serif" style={{ fontSize: 28, marginBottom: 6 }}>{title}</h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 32 }}>
        {description}
      </p>

      <AuthError error={error} />

      <form onSubmit={onSubmit}>
        <PasswordField
          label={label}
          value={password}
          hint={PASSWORD_HINT}
          onChange={e => onPasswordChange(e.target.value)}
          placeholder={placeholder}
          visible={showPassword}
          onToggle={onTogglePassword}
        />
        <button
          type="submit"
          className="btn-lg"
          disabled={loading}
          style={{ width: '100%', marginTop: 8, justifyContent: 'center', display: 'flex' }}
        >
          {loading ? loadingLabel : submitLabel}
        </button>
        {onReturnToLogin && (
          <button
            type="button"
            onClick={onReturnToLogin}
            style={{ background: 'none', border: 'none', color: 'var(--muted)', fontSize: 13, cursor: 'pointer', marginTop: 16, display: 'block', width: '100%', textAlign: 'center' }}
          >
            ← Back to login
          </button>
        )}
      </form>
    </>
  )
}

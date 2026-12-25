import React from 'react'
import { Mail } from 'lucide-react'
import { AuthError, Field, PasswordField } from './AuthFields'

export default function LoginForm({
  email,
  onEmailChange,
  password,
  onPasswordChange,
  showPassword,
  onTogglePassword,
  error,
  loading,
  backendWarming,
  onSubmit,
  onForgotPassword,
}) {
  return (
    <>
      <h2 className="serif" style={{ fontSize: 28, marginBottom: 6 }}>Sign in</h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 32 }}>
        Access your cooperative dashboard
      </p>

      {backendWarming && !error && (
        <div className="info-banner" style={{ marginBottom: 20, fontSize: 13 }}>
          Connecting to AgroOS servers… first sign-in after idle may take up to a minute.
        </div>
      )}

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
          onChange={e => onPasswordChange(e.target.value)}
          placeholder="••••••••"
          visible={showPassword}
          onToggle={onTogglePassword}
        />

        <button
          type="submit"
          className="btn-lg"
          disabled={loading}
          style={{ width: '100%', marginTop: 8, justifyContent: 'center', display: 'flex' }}
        >
          {loading ? 'Signing in…' : 'Sign in →'}
        </button>
      </form>

      <div style={{ marginTop: 16, textAlign: 'center' }}>
        <button
          type="button"
          onClick={onForgotPassword}
          style={{ background: 'none', border: 'none', color: 'var(--muted)', fontSize: 13, cursor: 'pointer', textDecoration: 'underline' }}
        >
          Forgot password?
        </button>
      </div>
    </>
  )
}

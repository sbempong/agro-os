import React from 'react'
import { ArrowRight, Mail } from 'lucide-react'
import { AuthError, Field, SuccessIcon } from './AuthFields'

export default function ForgotPasswordForm({ email, onEmailChange, sent, error, loading, onSubmit, onReturnToLogin }) {
  return (
    <>
      <h2 className="serif" style={{ fontSize: 28, marginBottom: 6 }}>Forgot password</h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 32 }}>
        Enter your email and we'll generate a reset link.
      </p>

      <AuthError error={error} />

      {sent ? (
        <div style={{ textAlign: 'center' }}>
          <SuccessIcon />
          <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 20 }}>
            If an account with that email exists, reset instructions have been generated.
          </p>
          <button className="btn-lg" onClick={onReturnToLogin} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
            Back to login <ArrowRight size={16} />
          </button>
        </div>
      ) : (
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
          <button
            type="submit"
            className="btn-lg"
            disabled={loading}
            style={{ width: '100%', marginTop: 8, justifyContent: 'center', display: 'flex' }}
          >
            {loading ? 'Sending…' : 'Send reset link →'}
          </button>
          <button
            type="button"
            onClick={onReturnToLogin}
            style={{ background: 'none', border: 'none', color: 'var(--muted)', fontSize: 13, cursor: 'pointer', marginTop: 16, display: 'block', width: '100%', textAlign: 'center' }}
          >
            ← Back to login
          </button>
        </form>
      )}
    </>
  )
}

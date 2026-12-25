import React from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import AuthBrandPanel from '../components/auth/AuthBrandPanel'
import { SuccessIcon } from '../components/auth/AuthFields'
import ForgotPasswordForm from '../components/auth/ForgotPasswordForm'
import LoginForm from '../components/auth/LoginForm'
import NewPasswordForm from '../components/auth/NewPasswordForm'
import { AccountStep, OrganizationStep } from '../components/auth/SignupForms'
import { useAuthFlow } from '../hooks/useAuthFlow'

function PasswordSaved({ title, onReturnToLogin, children }) {
  return (
    <div style={{ textAlign: 'center' }}>
      <SuccessIcon />
      <h2 className="serif" style={{ fontSize: 26, marginBottom: 8 }}>{title}</h2>
      <p style={{ color: 'var(--muted)', fontSize: 14, marginBottom: 16 }}>{children}</p>
      <button className="btn-lg" onClick={onReturnToLogin} style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
        Go to login <ArrowRight size={16} />
      </button>
    </div>
  )
}

export default function AuthPage({ onAuth }) {
  const navigate = useNavigate()
  const auth = useAuthFlow(onAuth)
  const formState = { error: auth.error, loading: auth.loading }
  const passwordVisibility = {
    showPassword: auth.showPw,
    onTogglePassword: () => auth.setShowPw(!auth.showPw),
  }

  return (
    <div
      style={{
        display: 'flex',
        minHeight: '100vh',
        background: 'var(--cream)',
        alignItems: 'stretch',
      }}
    >
      <AuthBrandPanel isLogin={auth.isLogin} />

      {/* ── Right panel (form) ── */}
      <div
        style={{
          flex: 1,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          padding: '40px 24px',
        }}
      >
        <div style={{ width: '100%', maxWidth: 420 }}>

          {auth.success && auth.specialMode === 'reset' && (
            <PasswordSaved title="Password reset" onReturnToLogin={auth.returnToLogin}>
              Your password has been reset. Please log in.
            </PasswordSaved>
          )}

          {auth.success && auth.specialMode === 'accept-invite' && (
            <PasswordSaved title="Account activated" onReturnToLogin={auth.returnToLogin}>
              Your account has been activated. Please log in.
            </PasswordSaved>
          )}

          {auth.success && !auth.specialMode && (
            <div style={{ textAlign: 'center' }}>
              <SuccessIcon />
              <h2 className="serif" style={{ fontSize: 26, marginBottom: 8 }}>All set! 🎉</h2>
              <p style={{ color: 'var(--muted)', fontSize: 14 }}>Redirecting you to your dashboard…</p>
            </div>
          )}

          {!auth.success && auth.specialMode === 'forgot' && (
            <ForgotPasswordForm
              {...formState}
              email={auth.forgotEmail}
              onEmailChange={auth.setForgotEmail}
              sent={auth.forgotSent}
              onSubmit={auth.handleForgotPassword}
              onReturnToLogin={auth.returnToLogin}
            />
          )}

          {!auth.success && auth.specialMode === 'reset' && (
            <NewPasswordForm
              key="reset"
              {...formState}
              {...passwordVisibility}
              title="Reset password"
              description="Enter your new password."
              label="New password"
              placeholder="Enter your new password"
              submitLabel="Reset password →"
              loadingLabel="Resetting…"
              password={auth.resetPassword}
              onPasswordChange={auth.setResetPassword}
              onSubmit={auth.handleResetPassword}
              onReturnToLogin={auth.returnToLogin}
            />
          )}

          {!auth.success && auth.specialMode === 'accept-invite' && (
            <NewPasswordForm
              key="accept-invite"
              {...formState}
              {...passwordVisibility}
              title="Create your password"
              description="Set a password to activate your account."
              label="Password"
              placeholder="Create a strong password"
              submitLabel="Activate account →"
              loadingLabel="Activating…"
              password={auth.invitePassword}
              onPasswordChange={auth.setInvitePassword}
              onSubmit={auth.handleAcceptInvite}
            />
          )}

          {/* A temporary password must be replaced before continuing */}
          {!auth.success && auth.specialMode === 'set-password' && (
            <NewPasswordForm
              key="set-password"
              {...formState}
              {...passwordVisibility}
              title="Set your new password"
              description="You must set a new password before continuing."
              label="New password"
              placeholder="Enter your new password"
              submitLabel="Set password →"
              loadingLabel="Setting password…"
              password={auth.resetPassword}
              onPasswordChange={auth.setResetPassword}
              onSubmit={auth.handleSetPassword}
            />
          )}

          {!auth.success && !auth.specialMode && auth.isLogin && (
            <LoginForm
              {...formState}
              {...passwordVisibility}
              email={auth.email}
              onEmailChange={auth.setEmail}
              password={auth.password}
              onPasswordChange={auth.setPassword}
              backendWarming={auth.backendWarming}
              onSubmit={auth.handleLogin}
              onForgotPassword={auth.openForgotPassword}
            />
          )}

          {!auth.success && !auth.specialMode && !auth.isLogin && auth.step === 0 && (
            <OrganizationStep
              subscriptionIntent={auth.subscriptionIntent}
              cooperativeName={auth.cooperativeName}
              onCooperativeNameChange={auth.setCooperativeName}
              organizationType={auth.organizationType}
              onOrganizationTypeChange={auth.setOrganizationType}
              location={auth.location}
              onLocationChange={auth.setLocation}
              memberCount={auth.memberCount}
              onMemberCountChange={auth.setMemberCount}
              error={auth.error}
              backendWarming={auth.backendWarming}
              onSubmit={auth.handleNextStep}
            />
          )}

          {!auth.success && !auth.specialMode && !auth.isLogin && auth.step === 1 && (
            <AccountStep
              {...formState}
              subscriptionIntent={auth.subscriptionIntent}
              cooperativeName={auth.cooperativeName}
              location={auth.location}
              memberCount={auth.memberCount}
              email={auth.signupEmail}
              onEmailChange={auth.setSignupEmail}
              password={auth.signupPassword}
              onPasswordChange={auth.setSignupPassword}
              showPassword={auth.showSignupPw}
              onTogglePassword={() => auth.setShowSignupPw(!auth.showSignupPw)}
              onSubmit={auth.handleSignup}
              onBack={auth.returnToFirstStep}
            />
          )}

          {/* ── Toggle login/signup ── */}
          {!auth.success && !auth.specialMode && (
            <div style={{ marginTop: 28, textAlign: 'center', fontSize: 14, color: 'var(--muted)' }}>
              {auth.isLogin ? "Don't have an account? " : 'Already have an account? '}
              <button
                onClick={auth.switchMode}
                style={{ background: 'none', border: 'none', color: 'var(--g)', fontWeight: 700, cursor: 'pointer', fontSize: 14 }}
              >
                {auth.isLogin ? 'Sign up free' : 'Log in'}
              </button>
            </div>
          )}

          {!auth.success && (
            <div style={{ marginTop: 12, textAlign: 'center' }}>
              <button
                onClick={() => navigate('/')}
                style={{ background: 'none', border: 'none', color: 'var(--muted)', fontSize: 12, cursor: 'pointer', textDecoration: 'underline' }}
              >
                ← Return to website
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Hide left panel on mobile */}
      <style>{`
        @media (max-width: 768px) { .auth-brand-panel { display: none !important; } }
      `}</style>
    </div>
  )
}

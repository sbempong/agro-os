import React, { useId } from 'react'
import { CheckCircle2, Eye, EyeOff, Lock } from 'lucide-react'

export function Field({ id, label, icon: Icon, type = 'text', value, onChange, placeholder, required, rightEl, hint }) {
  const generatedId = useId()
  const fieldId = id || `auth-field-${generatedId.replace(/:/g, '')}`

  return (
    <div style={{ marginBottom: 16 }}>
      <label htmlFor={fieldId} style={{ display: 'block', marginBottom: 6, fontSize: 13, fontWeight: 600, color: 'var(--text)' }}>
        {label}
      </label>
      <div style={{ position: 'relative' }}>
        {Icon && (
          <Icon
            size={16}
            style={{ position: 'absolute', left: 12, top: '50%', transform: 'translateY(-50%)', color: 'var(--muted)' }}
          />
        )}
        <input
          id={fieldId}
          type={type}
          className="auth-input"
          value={value}
          onChange={onChange}
          required={required}
          placeholder={placeholder}
          aria-describedby={hint ? `${fieldId}-hint` : undefined}
          style={{
            width: '100%',
            padding: Icon ? '11px 12px 11px 38px' : '11px 12px',
            paddingRight: rightEl ? 44 : 12,
            border: '1.5px solid var(--border)',
            borderRadius: 8,
            fontSize: 14,
            fontFamily: "'DM Sans', sans-serif",
            background: '#fff',
            color: 'var(--text)',
            outline: 'none',
            transition: 'border-color 0.2s',
          }}
          onFocus={e => (e.target.style.borderColor = 'var(--g)')}
          onBlur={e => (e.target.style.borderColor = 'var(--border)')}
        />
        {rightEl && (
          <div style={{ position: 'absolute', right: 12, top: '50%', transform: 'translateY(-50%)' }}>
            {rightEl}
          </div>
        )}
      </div>
      {hint && (
        <p id={`${fieldId}-hint`} style={{ margin: '6px 0 0', fontSize: 12, color: 'var(--muted)' }}>{hint}</p>
      )}
    </div>
  )
}

/** Password input with a show/hide button. */
export function PasswordField({ visible, onToggle, ...field }) {
  return (
    <Field
      {...field}
      icon={Lock}
      type={visible ? 'text' : 'password'}
      required
      rightEl={
        <button
          type="button"
          onClick={onToggle}
          aria-label={visible ? 'Hide password' : 'Show password'}
          style={{ background: 'none', border: 'none', cursor: 'pointer', color: 'var(--muted)', padding: 0 }}
        >
          {visible ? <EyeOff size={16} /> : <Eye size={16} />}
        </button>
      }
    />
  )
}

export function AuthError({ error }) {
  if (!error) return null
  return (
    <div style={{
      padding: '10px 14px', backgroundColor: '#FEF2F2', color: '#991B1B',
      borderRadius: 8, marginBottom: 20, fontSize: 13, borderLeft: '3px solid #F87171',
    }}>
      {error}
    </div>
  )
}

export function SuccessIcon() {
  return (
    <div style={{
      width: 72, height: 72, borderRadius: '50%',
      background: 'rgba(82,183,136,0.15)',
      display: 'flex', alignItems: 'center', justifyContent: 'center',
      margin: '0 auto 20px',
    }}>
      <CheckCircle2 size={36} color="var(--gl)" />
    </div>
  )
}

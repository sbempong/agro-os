import React from 'react'
import { Building2, Sprout, Users } from 'lucide-react'

const panelItems = [
  { icon: Building2, text: 'Create your cooperative profile' },
  { icon: Users, text: 'Manage members & dues' },
  { icon: Sprout, text: 'Track harvests & trust scores' },
]

/** Decorative left panel, hidden on small screens. */
export default function AuthBrandPanel({ isLogin }) {
  return (
    <div
      style={{
        flex: '0 0 42%',
        background: 'linear-gradient(160deg, var(--g) 0%, var(--gm) 60%, #3A7D5C 100%)',
        display: 'flex',
        flexDirection: 'column',
        justifyContent: 'center',
        padding: '60px 48px',
        position: 'relative',
        overflow: 'hidden',
      }}
      className="auth-brand-panel"
    >
      {/* decorative blobs */}
      <div style={{
        position: 'absolute', top: -80, right: -80,
        width: 280, height: 280,
        borderRadius: '50%',
        background: 'rgba(255,255,255,0.06)',
      }} />
      <div style={{
        position: 'absolute', bottom: -60, left: -60,
        width: 220, height: 220,
        borderRadius: '50%',
        background: 'rgba(255,255,255,0.05)',
      }} />

      {/* Logo */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 56 }}>
        <div style={{
          width: 40, height: 40, borderRadius: 10,
          background: 'rgba(255,255,255,0.15)',
          display: 'flex', alignItems: 'center', justifyContent: 'center',
        }}>
          <Sprout size={22} color="#fff" />
        </div>
        <span style={{ color: '#fff', fontWeight: 700, fontSize: 20, letterSpacing: '-0.3px' }}>AgroOS</span>
      </div>

      <h2
        className="serif"
        style={{ color: '#fff', fontSize: 32, lineHeight: 1.25, marginBottom: 12, fontWeight: 600 }}
      >
        {isLogin ? 'Welcome back to your cooperative' : 'Digital infrastructure for African farmers'}
      </h2>
      <p style={{ color: 'rgba(255,255,255,0.7)', fontSize: 15, lineHeight: 1.65, marginBottom: 48 }}>
        {isLogin
          ? 'Log in to manage members, track payments, and broadcast updates across your cooperative.'
          : 'Join hundreds of cooperatives already replacing paper ledgers with AgroOS.'}
      </p>

      <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
        {panelItems.map(({ icon: Icon, text }) => (
          <div key={text} style={{ display: 'flex', alignItems: 'center', gap: 14 }}>
            <div style={{
              width: 36, height: 36, borderRadius: 8,
              background: 'rgba(255,255,255,0.12)',
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              flexShrink: 0,
            }}>
              <Icon size={17} color="rgba(255,255,255,0.9)" />
            </div>
            <span style={{ color: 'rgba(255,255,255,0.85)', fontSize: 14, fontWeight: 500 }}>{text}</span>
          </div>
        ))}
      </div>
    </div>
  )
}

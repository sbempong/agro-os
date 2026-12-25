import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { acceptInvite, changePassword, confirmPasswordReset, login, requestPasswordReset, signup, storeAuthSession, userFromLoginResponse, userFromSignupResponse, warmAuthBackend } from '../api/auth'
import { passwordProblem } from '../utils/password'

/** Form state and requests behind the login, signup and password screens. */
export function useAuthFlow(onAuth) {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const initialLogin = searchParams.get('mode') !== 'signup'
  const [isLogin, setIsLogin] = useState(initialLogin)
  const [step, setStep] = useState(0) // 0 = coop info, 1 = account creds

  // Login fields
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPw, setShowPw] = useState(false)

  // Signup-specific fields
  const [cooperativeName, setCooperativeName] = useState('')
  const [location, setLocation] = useState('')
  const [memberCount, setMemberCount] = useState(null)
  const [signupEmail, setSignupEmail] = useState('')
  const [signupPassword, setSignupPassword] = useState('')
  const [showSignupPw, setShowSignupPw] = useState(false)
  const [subscriptionIntent, setSubscriptionIntent] = useState(null)
  const [organizationType, setOrganizationType] = useState('cooperative')

  const [specialMode, setSpecialMode] = useState(null)
  const [forgotEmail, setForgotEmail] = useState('')
  const [forgotSent, setForgotSent] = useState(false)
  const [resetPassword, setResetPassword] = useState('')
  const [invitePassword, setInvitePassword] = useState('')
  const [pendingLoginData, setPendingLoginData] = useState(null)
  const [pendingLoginToken, setPendingLoginToken] = useState(null)

  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(false)
  const [success, setSuccess] = useState(false)
  const [backendWarming, setBackendWarming] = useState(false)

  useEffect(() => {
    let mounted = true
    setBackendWarming(true)
    warmAuthBackend().finally(() => {
      if (mounted) setBackendWarming(false)
    })
    return () => { mounted = false }
  }, [])

  useEffect(() => {
    setIsLogin(searchParams.get('mode') !== 'signup')
    setError(null)
    setStep(0)
    setSuccess(false)
    setOrganizationType('cooperative')
    setForgotSent(false)

    const token = searchParams.get('token') || searchParams.get('reset')
    const invite = searchParams.get('invite')
    if (token) {
      setSpecialMode('reset')
    } else if (invite) {
      setSpecialMode('accept-invite')
    } else {
      setSpecialMode(null)
    }

    if (searchParams.get('onboarding') === 'subscription') {
      try {
        const intent = JSON.parse(window.sessionStorage.getItem('agroos-subscription-intent') || 'null')
        if (intent?.plan === searchParams.get('plan')) {
          setSubscriptionIntent(intent)
          setCooperativeName(intent.organisation || '')
          setLocation(intent.location || '')
          setMemberCount(intent.memberCount ? Number(intent.memberCount) : null)
          setOrganizationType(intent.org_type || 'cooperative')
        }
      } catch {
        setSubscriptionIntent(null)
      }
    } else {
      setSubscriptionIntent(null)
    }
  }, [searchParams])

  function completeAuth(tokenPayload, extras = {}) {
    onAuth({
      ...userFromLoginResponse(tokenPayload, email),
      ...extras,
    })
  }

  // ── LOGIN ──────────────────────────────────────────────────────────────────
  const handleLogin = async (e) => {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      const data = await login(email, password)
      if (data.password_change_required) {
        setPendingLoginData(data)
        setPendingLoginToken(data.access_token)
        setSpecialMode('set-password')
        setLoading(false)
        return
      }
      storeAuthSession(data)
      completeAuth(data)
      return
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  // ── SIGNUP step 0 → 1 ─────────────────────────────────────────────────────
  const handleNextStep = (e) => {
    e.preventDefault()
    if (!cooperativeName.trim()) {
      setError('Please enter your cooperative or farm name.')
      return
    }
    setError(null)
    setStep(1)
  }

  // Same rule the API enforces, checked before sending.
  const rejectPassword = (candidate) => {
    const problem = passwordProblem(candidate)
    setError(problem)
    return Boolean(problem)
  }

  // ── SIGNUP final submit ────────────────────────────────────────────────────
  const handleSignup = async (e) => {
    e.preventDefault()
    if (rejectPassword(signupPassword)) return
    setLoading(true)
    try {
      const plan = subscriptionIntent?.plan || 'starter'
      const checkoutRef = subscriptionIntent?.checkout_ref || searchParams.get('checkout')
      const data = await signup({
        email: signupEmail,
        password: signupPassword,
        cooperativeName,
        location: location || undefined,
        memberCount: memberCount || undefined,
        subscriptionPlan: plan,
        subscriptionBand: subscriptionIntent?.band,
        checkoutRef,
        onboardingRole: subscriptionIntent?.role || 'Cooperative administrator',
        organizationType,
      })
      storeAuthSession(data)
      if (subscriptionIntent) window.sessionStorage.removeItem('agroos-subscription-intent')
      setSuccess(true)
      setTimeout(() => {
        completeAuth(data, userFromSignupResponse(data, signupEmail.trim()))
      }, 1200)
    } catch (err) {
      setError(err.message)
      setLoading(false)
    }
  }

  const handleForgotPassword = async (e) => {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      await requestPasswordReset(forgotEmail)
      setForgotSent(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const handleResetPassword = async (e) => {
    e.preventDefault()
    if (rejectPassword(resetPassword)) return
    setLoading(true)
    try {
      const token = searchParams.get('token') || searchParams.get('reset')
      await confirmPasswordReset(token, resetPassword)
      setError(null)
      setSuccess(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const handleAcceptInvite = async (e) => {
    e.preventDefault()
    if (rejectPassword(invitePassword)) return
    setLoading(true)
    try {
      const token = searchParams.get('invite')
      await acceptInvite(token, invitePassword)
      setError(null)
      setSuccess(true)
    } catch (err) {
      setError(err.message)
    } finally {
      setLoading(false)
    }
  }

  const handleSetPassword = async (e) => {
    e.preventDefault()
    if (rejectPassword(resetPassword)) return
    setLoading(true)
    try {
      const changed = await changePassword(pendingLoginToken, resetPassword, password)
      storeAuthSession({ ...pendingLoginData, ...changed, access_token: changed?.access_token || pendingLoginToken })
      setError(null)
      completeAuth({ ...pendingLoginData, ...changed, access_token: changed?.access_token || pendingLoginToken })
    } catch (err) {
      setError(err.message)
      setLoading(false)
    }
  }

  const returnToLogin = () => {
    setSpecialMode(null)
    setForgotSent(false)
    setError(null)
    setSuccess(false)
    navigate('/login', { replace: true })
  }

  // ── Switch mode helper ─────────────────────────────────────────────────────
  const switchMode = () => {
    const nextLogin = !isLogin
    setIsLogin(nextLogin)
    setError(null)
    setStep(0)
    setSuccess(false)
    const params = new URLSearchParams()
    if (!nextLogin) params.set('mode', 'signup')
    const next = searchParams.get('next')
    if (next) params.set('next', next)
    const plan = searchParams.get('plan')
    const onboarding = searchParams.get('onboarding')
    const checkout = searchParams.get('checkout')
    if (plan) params.set('plan', plan)
    if (onboarding) params.set('onboarding', onboarding)
    if (checkout) params.set('checkout', checkout)
    const search = params.toString() ? `?${params.toString()}` : ''
    navigate(`/login${search}`, { replace: true })
  }

  const openForgotPassword = () => { setError(null); setSpecialMode('forgot') }
  const returnToFirstStep = () => { setStep(0); setError(null) }

  return {
    isLogin,
    specialMode,
    step,
    success,
    error,
    loading,
    backendWarming,
    subscriptionIntent,
    email,
    setEmail,
    password,
    setPassword,
    showPw,
    setShowPw,
    cooperativeName,
    setCooperativeName,
    location,
    setLocation,
    memberCount,
    setMemberCount,
    organizationType,
    setOrganizationType,
    signupEmail,
    setSignupEmail,
    signupPassword,
    setSignupPassword,
    showSignupPw,
    setShowSignupPw,
    forgotEmail,
    setForgotEmail,
    forgotSent,
    resetPassword,
    setResetPassword,
    invitePassword,
    setInvitePassword,
    handleLogin,
    handleNextStep,
    handleSignup,
    handleForgotPassword,
    handleResetPassword,
    handleAcceptInvite,
    handleSetPassword,
    returnToLogin,
    switchMode,
    openForgotPassword,
    returnToFirstStep,
  }
}

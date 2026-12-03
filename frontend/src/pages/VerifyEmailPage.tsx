import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { Spinner } from '../components/ui/Spinner'
import { getRoleHomePath, useAuth } from '../context/AuthContext'
import { ApiError, authApi } from '../lib/api'
import { validateEmail } from '../lib/validation'

export function VerifyEmailPage() {
  const [searchParams] = useSearchParams()
  const [token] = useState(() => (searchParams.get('token') || '').trim())
  const { user, isAuthenticated, refreshUser } = useAuth()
  const attemptedTokenRef = useRef<string | null>(null)

  useEffect(() => {
    if (token && (window.location.search || searchParams.has('token'))) {
      window.history.replaceState(null, '', window.location.pathname)
    }
  }, [token, searchParams])

  const [verifyStatus, setVerifyStatus] = useState<'idle' | 'loading' | 'success' | 'error'>(
    token ? 'loading' : 'error',
  )
  const [verifyMessage, setVerifyMessage] = useState<string>(
    token
      ? ''
      : 'Verification token is missing from this link. You can request a new verification email below.',
  )

  const [resendEmail, setResendEmail] = useState('')
  const [resendEmailError, setResendEmailError] = useState<string | null>(null)
  const [resendNotice, setResendNotice] = useState<string | null>(null)

  useEffect(() => {
    if (!token || attemptedTokenRef.current === token) {
      return
    }
    attemptedTokenRef.current = token
    let active = true

    async function verify() {
      setVerifyStatus('loading')
      try {
        const res = await authApi.verifyEmail({ token })
        if (!active) return
        setVerifyStatus('success')
        setVerifyMessage(res.message || 'Email verified successfully.')
        if (isAuthenticated) {
          await refreshUser()
        }
      } catch (err) {
        if (!active) return
        setVerifyStatus('error')
        setVerifyMessage(
          err instanceof ApiError
            ? err.message
            : 'Unable to verify your email right now. Please try again.',
        )
      }
    }

    verify()
    return () => {
      active = false
    }
  }, [token, isAuthenticated, refreshUser])

  const resendMutation = useMutation({
    mutationFn: authApi.resendVerification,
    onSuccess: (data) => {
      setResendNotice(data.message)
      setResendEmailError(null)
    },
    onError: (err) => {
      setResendEmailError(
        err instanceof ApiError
          ? err.message
          : 'Unable to resend verification email right now.',
      )
    },
  })

  function handleResend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setResendNotice(null)
    const err = validateEmail(resendEmail)
    if (err) {
      setResendEmailError(err)
      return
    }
    setResendEmailError(null)
    resendMutation.mutate({ email: resendEmail.trim() })
  }

  return (
    <PageLayout>
      <Card
        title="Email verification"
        subtitle="Confirming your Xeroxy account email address."
      >
        {verifyStatus === 'loading' ? (
          <div className="flex flex-col items-center gap-3 py-6 text-center">
            <Spinner size="lg" label="Verifying your email" className="text-primary" />
            <p className="text-sm text-ink-muted">Verifying your email address...</p>
          </div>
        ) : verifyStatus === 'success' ? (
          <div className="space-y-4">
            <Alert variant="success" title="Email verified">
              {verifyMessage}
            </Alert>
            <Link
              to={isAuthenticated && user ? getRoleHomePath(user.role) : '/login'}
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
            >
              {isAuthenticated ? 'Continue to your dashboard' : 'Continue to sign in'}
            </Link>
          </div>
        ) : (
          <div className="space-y-5">
            <Alert variant="error" title="Verification failed">
              {verifyMessage}
            </Alert>

            <form onSubmit={handleResend} noValidate className="space-y-3 border-t border-surface-border pt-4">
              <p className="text-sm font-medium text-ink">Need a fresh verification link?</p>
              {resendNotice ? <Alert variant="success">{resendNotice}</Alert> : null}
              <Input
                label="Account email"
                name="resendEmail"
                type="email"
                placeholder="you@example.com"
                value={resendEmail}
                onChange={(e) => setResendEmail(e.target.value)}
                error={resendEmailError}
                required
              />
              <Button type="submit" variant="secondary" fullWidth loading={resendMutation.isPending}>
                Resend verification email
              </Button>
            </form>

            <p className="text-center text-sm text-ink-muted">
              <Link to="/login" className="font-semibold text-primary hover:underline">
                Back to sign in
              </Link>
            </p>
          </div>
        )}
      </Card>
    </PageLayout>
  )
}

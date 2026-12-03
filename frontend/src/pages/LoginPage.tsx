import { useState, type FormEvent } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { useToast } from '../components/ui/Toast'
import { getRoleHomePath, useAuth } from '../context/AuthContext'
import { ApiError, authApi } from '../lib/api'
import { validateEmail, validateLoginPassword } from '../lib/validation'

interface FieldErrors {
  email?: string | null
  password?: string | null
}

export function LoginPage() {
  const { user, isAuthenticated, sessionExpiredMessage, clearSessionExpiredMessage, applyAuthSession } = useAuth()
  const { showToast } = useToast()
  const navigate = useNavigate()
  const location = useLocation()
  const locationState = location.state as { from?: string | { pathname?: string } } | null
  const requestedReturnPath =
    typeof locationState?.from === 'string'
      ? locationState.from
      : locationState?.from?.pathname

  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)

  const loginMutation = useMutation({
    mutationFn: authApi.login,
    onSuccess: (data) => {
      const signedInUser = applyAuthSession(data)
      showToast('Signed in successfully.', 'success')
      const returnToShop =
        signedInUser.role === 'CUSTOMER' &&
        requestedReturnPath &&
        requestedReturnPath.startsWith('/shop/')
          ? requestedReturnPath
          : null
      navigate(returnToShop || getRoleHomePath(signedInUser.role), { replace: true })
    },
    onError: (err) => {
      const message =
        err instanceof ApiError
          ? err.message
          : 'Unable to sign in right now. Please try again.'
      setServerError(message)
    },
  })

  if (isAuthenticated && user) {
    const returnToShop =
      user.role === 'CUSTOMER' &&
      requestedReturnPath &&
      requestedReturnPath.startsWith('/shop/')
        ? requestedReturnPath
        : null
    return <Navigate to={returnToShop || getRoleHomePath(user.role)} replace />
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)
    clearSessionExpiredMessage()

    const emailError = validateEmail(email)
    const passwordError = validateLoginPassword(password)
    if (emailError || passwordError) {
      setFieldErrors({ email: emailError, password: passwordError })
      return
    }

    setFieldErrors({})
    loginMutation.mutate({ email: email.trim(), password })
  }

  return (
    <PageLayout>
      <Card
        title="Welcome back"
        subtitle="Sign in to your Xeroxy account to manage or submit print jobs."
        footer={
          <div className="space-y-2 text-center text-sm text-ink-muted">
            <p>
              New customer?{' '}
              <Link
                to="/register"
                state={locationState}
                className="font-semibold text-primary hover:underline"
              >
                Create a customer account
              </Link>
            </p>
            <p>
              Own a print shop?{' '}
              <Link to="/register-shop" className="font-semibold text-primary hover:underline">
                Register your shop
              </Link>
            </p>
          </div>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {sessionExpiredMessage && !serverError ? (
            <Alert variant="warning">{sessionExpiredMessage}</Alert>
          ) : null}
          {serverError ? <Alert variant="error">{serverError}</Alert> : null}

          <Input
            label="Email address"
            name="email"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            error={fieldErrors.email}
            required
          />

          <div className="space-y-1.5">
            <Input
              label="Password"
              name="password"
              type="password"
              autoComplete="current-password"
              placeholder="Enter your password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              error={fieldErrors.password}
              required
            />
            <div className="flex justify-end">
              <Link to="/forgot-password" className="text-xs font-medium text-primary hover:underline">
                Forgot password?
              </Link>
            </div>
          </div>

          <Button type="submit" fullWidth loading={loginMutation.isPending}>
            Sign in
          </Button>
        </form>
      </Card>
    </PageLayout>
  )
}

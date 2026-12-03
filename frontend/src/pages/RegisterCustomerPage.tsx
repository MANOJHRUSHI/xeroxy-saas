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
import {
  validateEmail,
  validateLengthRange,
  validateNewPassword,
  validateOptionalMobile,
} from '../lib/validation'

interface FieldErrors {
  fullName?: string | null
  email?: string | null
  mobile?: string | null
  password?: string | null
}

export function RegisterCustomerPage() {
  const { user, isAuthenticated, applyAuthSession } = useAuth()
  const { showToast } = useToast()
  const navigate = useNavigate()
  const location = useLocation()
  const locationState = location.state as { from?: string | { pathname?: string } } | null
  const requestedReturnPath =
    typeof locationState?.from === 'string'
      ? locationState.from
      : locationState?.from?.pathname

  const [fullName, setFullName] = useState('')
  const [email, setEmail] = useState('')
  const [mobile, setMobile] = useState('')
  const [password, setPassword] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)

  const registerMutation = useMutation({
    mutationFn: authApi.registerCustomer,
    onSuccess: (data) => {
      const registeredUser = applyAuthSession(data)
      showToast('Account created. Check your email to verify your address.', 'success')
      const returnToShop =
        registeredUser.role === 'CUSTOMER' &&
        requestedReturnPath &&
        requestedReturnPath.startsWith('/shop/')
          ? requestedReturnPath
          : null
      navigate(returnToShop || getRoleHomePath(registeredUser.role), { replace: true })
    },
    onError: (err) => {
      setServerError(
        err instanceof ApiError
          ? err.message
          : 'Could not create your account. Please try again.',
      )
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

    const errors: FieldErrors = {
      fullName: validateLengthRange(fullName, 'Full name', 2, 120),
      email: validateEmail(email),
      mobile: validateOptionalMobile(mobile),
      password: validateNewPassword(password),
    }

    if (errors.fullName || errors.email || errors.mobile || errors.password) {
      setFieldErrors(errors)
      return
    }

    setFieldErrors({})
    const trimmedMobile = mobile.trim()
    registerMutation.mutate({
      full_name: fullName.trim(),
      email: email.trim(),
      ...(trimmedMobile ? { mobile: trimmedMobile } : {}),
      password,
    })
  }

  return (
    <PageLayout>
      <Card
        title="Create customer account"
        subtitle="Upload documents, pay securely, and track your print orders."
        footer={
          <div className="space-y-2 text-center text-sm text-ink-muted">
            <p>
              Already have an account?{' '}
              <Link
                to="/login"
                state={locationState}
                className="font-semibold text-primary hover:underline"
              >
                Sign in
              </Link>
            </p>
            <p>
              Registering a print shop instead?{' '}
              <Link to="/register-shop" className="font-semibold text-primary hover:underline">
                Shop owner registration
              </Link>
            </p>
          </div>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {serverError ? <Alert variant="error">{serverError}</Alert> : null}

          <Input
            label="Full name"
            name="fullName"
            type="text"
            autoComplete="name"
            placeholder="Aarav Sharma"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            error={fieldErrors.fullName}
            required
          />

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

          <Input
            label="Mobile number (optional)"
            name="mobile"
            type="tel"
            autoComplete="tel"
            placeholder="9876543210"
            value={mobile}
            onChange={(e) => setMobile(e.target.value)}
            error={fieldErrors.mobile}
          />

          <Input
            label="Password"
            name="password"
            type="password"
            autoComplete="new-password"
            placeholder="At least 8 characters"
            hint="Use at least 8 characters (maximum 72 UTF-8 bytes)."
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            error={fieldErrors.password}
            required
          />

          <Button type="submit" fullWidth loading={registerMutation.isPending}>
            Create account
          </Button>
        </form>
      </Card>
    </PageLayout>
  )
}

import { useEffect, useState, type FormEvent } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { useToast } from '../components/ui/Toast'
import { ApiError, authApi } from '../lib/api'
import { validateNewPassword } from '../lib/validation'

interface FieldErrors {
  newPassword?: string | null
  confirmPassword?: string | null
}

export function ResetPasswordPage() {
  const [searchParams] = useSearchParams()
  const [token] = useState(() => (searchParams.get('token') || '').trim())
  const { showToast } = useToast()

  useEffect(() => {
    if (token && (window.location.search || searchParams.has('token'))) {
      window.history.replaceState(null, '', window.location.pathname)
    }
  }, [token, searchParams])

  const [newPassword, setNewPassword] = useState('')
  const [confirmPassword, setConfirmPassword] = useState('')
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const resetMutation = useMutation({
    mutationFn: authApi.resetPassword,
    onSuccess: (data) => {
      setSuccessMessage(data.message)
      setServerError(null)
      showToast('Password updated. You can now sign in.', 'success')
    },
    onError: (err) => {
      setServerError(
        err instanceof ApiError
          ? err.message
          : 'Unable to reset password right now. Please try again.',
      )
    },
  })

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)

    if (!token) {
      setServerError('Reset token is missing. Please use the link from your email.')
      return
    }

    const passwordError = validateNewPassword(newPassword)
    const confirmError =
      confirmPassword !== newPassword ? 'Passwords do not match.' : null

    if (passwordError || confirmError) {
      setFieldErrors({ newPassword: passwordError, confirmPassword: confirmError })
      return
    }

    setFieldErrors({})
    resetMutation.mutate({ token, new_password: newPassword })
  }

  return (
    <PageLayout>
      <Card
        title="Reset your password"
        subtitle="Choose a new password for your Xeroxy account."
        footer={
          <p className="text-center text-sm text-ink-muted">
            <Link to="/login" className="font-semibold text-primary hover:underline">
              Back to sign in
            </Link>
          </p>
        }
      >
        {!token ? (
          <div className="space-y-4">
            <Alert variant="error" title="Missing reset link token">
              This password reset link is incomplete or invalid. Request a new link below.
            </Alert>
            <Link
              to="/forgot-password"
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
            >
              Request new reset link
            </Link>
          </div>
        ) : successMessage ? (
          <div className="space-y-4">
            <Alert variant="success" title="Password reset complete">
              {successMessage}
            </Alert>
            <Link
              to="/login"
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
            >
              Continue to sign in
            </Link>
          </div>
        ) : (
          <form onSubmit={handleSubmit} noValidate className="space-y-4">
            {serverError ? <Alert variant="error">{serverError}</Alert> : null}

            <Input
              label="New password"
              name="newPassword"
              type="password"
              autoComplete="new-password"
              placeholder="At least 8 characters"
              hint="Use at least 8 characters (maximum 72 UTF-8 bytes)."
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              error={fieldErrors.newPassword}
              required
            />

            <Input
              label="Confirm new password"
              name="confirmPassword"
              type="password"
              autoComplete="new-password"
              placeholder="Re-enter your new password"
              value={confirmPassword}
              onChange={(e) => setConfirmPassword(e.target.value)}
              error={fieldErrors.confirmPassword}
              required
            />

            <Button type="submit" fullWidth loading={resetMutation.isPending}>
              Reset password
            </Button>
          </form>
        )}
      </Card>
    </PageLayout>
  )
}

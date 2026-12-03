import { useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useMutation } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { Input } from '../components/ui/Input'
import { ApiError, authApi } from '../lib/api'
import { validateEmail } from '../lib/validation'

export function ForgotPasswordPage() {
  const [email, setEmail] = useState('')
  const [emailError, setEmailError] = useState<string | null>(null)
  const [serverError, setServerError] = useState<string | null>(null)
  const [successMessage, setSuccessMessage] = useState<string | null>(null)

  const forgotMutation = useMutation({
    mutationFn: authApi.forgotPassword,
    onSuccess: (data) => {
      setSuccessMessage(data.message)
      setServerError(null)
    },
    onError: (err) => {
      setServerError(
        err instanceof ApiError
          ? err.message
          : 'Unable to process your request right now. Please try again.',
      )
    },
  })

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)
    setSuccessMessage(null)

    const validationError = validateEmail(email)
    if (validationError) {
      setEmailError(validationError)
      return
    }

    setEmailError(null)
    forgotMutation.mutate({ email: email.trim() })
  }

  return (
    <PageLayout>
      <Card
        title="Forgot password"
        subtitle="Enter your account email and we will send you a link to reset your password."
        footer={
          <p className="text-center text-sm text-ink-muted">
            Remembered your password?{' '}
            <Link to="/login" className="font-semibold text-primary hover:underline">
              Back to sign in
            </Link>
          </p>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {serverError ? <Alert variant="error">{serverError}</Alert> : null}
          {successMessage ? <Alert variant="success">{successMessage}</Alert> : null}

          <Input
            label="Email address"
            name="email"
            type="email"
            autoComplete="email"
            placeholder="you@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            error={emailError}
            required
          />

          <Button type="submit" fullWidth loading={forgotMutation.isPending}>
            Send reset link
          </Button>
        </form>
      </Card>
    </PageLayout>
  )
}

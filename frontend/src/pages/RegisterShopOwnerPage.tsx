import { useState, type FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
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
  validateRequiredMobile,
} from '../lib/validation'

interface FieldErrors {
  shopName?: string | null
  ownerName?: string | null
  mobile?: string | null
  email?: string | null
  address?: string | null
  password?: string | null
}

export function RegisterShopOwnerPage() {
  const { user, isAuthenticated, applyAuthSession } = useAuth()
  const { showToast } = useToast()
  const navigate = useNavigate()

  const [shopName, setShopName] = useState('')
  const [ownerName, setOwnerName] = useState('')
  const [mobile, setMobile] = useState('')
  const [email, setEmail] = useState('')
  const [address, setAddress] = useState('')
  const [password, setPassword] = useState('')
  const [supportsA3, setSupportsA3] = useState(false)
  const [supportsColor, setSupportsColor] = useState(true)
  const [supportsDuplex, setSupportsDuplex] = useState(true)
  const [fieldErrors, setFieldErrors] = useState<FieldErrors>({})
  const [serverError, setServerError] = useState<string | null>(null)

  const registerShopMutation = useMutation({
    mutationFn: authApi.registerShopOwner,
    onSuccess: (data) => {
      const signedInUser = applyAuthSession(data)
      showToast(`Shop ${data.shop_code} registered! Starting your free trial.`, 'success')
      navigate(getRoleHomePath(signedInUser.role), { replace: true })
    },
    onError: (err) => {
      setServerError(
        err instanceof ApiError
          ? err.message
          : 'Could not register your shop. Please try again.',
      )
    },
  })

  if (isAuthenticated && user) {
    return <Navigate to={getRoleHomePath(user.role)} replace />
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setServerError(null)

    const errors: FieldErrors = {
      shopName: validateLengthRange(shopName, 'Shop name', 2, 160),
      ownerName: validateLengthRange(ownerName, 'Owner name', 2, 120),
      mobile: validateRequiredMobile(mobile),
      email: validateEmail(email),
      address: validateLengthRange(address, 'Shop address', 5, 500),
      password: validateNewPassword(password),
    }

    if (
      errors.shopName ||
      errors.ownerName ||
      errors.mobile ||
      errors.email ||
      errors.address ||
      errors.password
    ) {
      setFieldErrors(errors)
      return
    }

    setFieldErrors({})
    registerShopMutation.mutate({
      shop_name: shopName.trim(),
      owner_name: ownerName.trim(),
      mobile: mobile.trim(),
      email: email.trim(),
      address: address.trim(),
      password,
      supports_a3: supportsA3,
      supports_color: supportsColor,
      supports_duplex: supportsDuplex,
    })
  }

  return (
    <PageLayout maxWidthClass="max-w-lg">
      <Card
        title="Register your print shop"
        subtitle="Set up your shop QR code, pricing, and automated desktop printing in minutes."
        footer={
          <p className="text-center text-sm text-ink-muted">
            Already registered?{' '}
            <Link to="/login" className="font-semibold text-primary hover:underline">
              Sign in
            </Link>
          </p>
        }
      >
        <form onSubmit={handleSubmit} noValidate className="space-y-4">
          {serverError ? <Alert variant="error">{serverError}</Alert> : null}

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input
              label="Shop name"
              name="shopName"
              type="text"
              placeholder="Campus Copy Center"
              value={shopName}
              onChange={(e) => setShopName(e.target.value)}
              error={fieldErrors.shopName}
              required
            />
            <Input
              label="Owner name"
              name="ownerName"
              type="text"
              autoComplete="name"
              placeholder="Ravi Kumar"
              value={ownerName}
              onChange={(e) => setOwnerName(e.target.value)}
              error={fieldErrors.ownerName}
              required
            />
          </div>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Input
              label="Shop mobile"
              name="mobile"
              type="tel"
              autoComplete="tel"
              placeholder="9876543210"
              value={mobile}
              onChange={(e) => setMobile(e.target.value)}
              error={fieldErrors.mobile}
              required
            />
            <Input
              label="Business email"
              name="email"
              type="email"
              autoComplete="email"
              placeholder="owner@shop.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              error={fieldErrors.email}
              required
            />
          </div>

          <div className="space-y-1.5">
            <label htmlFor="shop-address" className="block text-sm font-medium text-ink">
              Shop address
              <span aria-hidden="true" className="ml-0.5 text-error">
                *
              </span>
            </label>
            <textarea
              id="shop-address"
              name="address"
              rows={2}
              placeholder="12 Main Road, Near Engineering Gate"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              aria-invalid={Boolean(fieldErrors.address) || undefined}
              className={[
                'block w-full rounded-control border bg-card px-3.5 py-2.5 text-sm text-ink shadow-soft transition-colors',
                'placeholder:text-ink-subtle focus-visible:outline-none focus-visible:ring-2',
                fieldErrors.address
                  ? 'border-error focus-visible:border-error focus-visible:ring-error/30'
                  : 'border-surface-border focus-visible:border-primary focus-visible:ring-primary/30',
              ].join(' ')}
              required
            />
            {fieldErrors.address ? (
              <p role="alert" className="text-xs font-medium text-error">
                {fieldErrors.address}
              </p>
            ) : null}
          </div>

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

          <fieldset className="rounded-control border border-surface-border bg-background p-3.5">
            <legend className="px-1 text-xs font-semibold uppercase tracking-wide text-ink-muted">
              Supported print options
            </legend>
            <div className="mt-1 grid grid-cols-1 gap-2.5 sm:grid-cols-3">
              <label className="flex min-h-[36px] cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={supportsColor}
                  onChange={(e) => setSupportsColor(e.target.checked)}
                  className="h-4 w-4 rounded border-surface-border accent-primary"
                />
                <span>Color prints</span>
              </label>
              <label className="flex min-h-[36px] cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={supportsDuplex}
                  onChange={(e) => setSupportsDuplex(e.target.checked)}
                  className="h-4 w-4 rounded border-surface-border accent-primary"
                />
                <span>Double-sided</span>
              </label>
              <label className="flex min-h-[36px] cursor-pointer items-center gap-2 text-sm text-ink">
                <input
                  type="checkbox"
                  checked={supportsA3}
                  onChange={(e) => setSupportsA3(e.target.checked)}
                  className="h-4 w-4 rounded border-surface-border accent-primary"
                />
                <span>A3 size</span>
              </label>
            </div>
          </fieldset>

          <Button type="submit" fullWidth loading={registerShopMutation.isPending}>
            Register shop
          </Button>
        </form>
      </Card>
    </PageLayout>
  )
}

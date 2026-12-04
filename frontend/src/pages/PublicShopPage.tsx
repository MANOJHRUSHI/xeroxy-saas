import { Link, useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'

import { PageLayout } from '../components/layout/PageLayout'
import { Alert } from '../components/ui/Alert'
import { Button } from '../components/ui/Button'
import { Card } from '../components/ui/Card'
import { useAuth } from '../context/AuthContext'
import { ApiError, shopApi } from '../lib/api'
import { formatCurrency } from '../lib/jobValidation'

function ShopLoadingSkeleton() {
  return (
    <Card>
      <div className="animate-pulse space-y-4">
        <div className="h-7 w-2/3 rounded-control bg-surface-muted" />
        <div className="h-4 w-1/3 rounded-control bg-surface-muted" />
        <div className="space-y-2 pt-2">
          <div className="h-10 w-full rounded-control bg-surface-muted" />
          <div className="h-10 w-full rounded-control bg-surface-muted" />
          <div className="h-10 w-full rounded-control bg-surface-muted" />
        </div>
        <div className="h-11 w-full rounded-control bg-surface-muted" />
      </div>
    </Card>
  )
}

export function PublicShopPage() {
  const { shopCode = '' } = useParams<{ shopCode: string }>()
  const normalizedCode = shopCode.trim().toUpperCase()
  const { user, isAuthenticated } = useAuth()
  const navigate = useNavigate()

  const { data: shop, isLoading, isError, error } = useQuery({
    queryKey: ['public-shop', normalizedCode],
    queryFn: () => shopApi.getPublicShop(normalizedCode),
    enabled: Boolean(normalizedCode),
    retry: false,
  })

  if (isLoading) {
    return (
      <PageLayout maxWidthClass="max-w-lg">
        <ShopLoadingSkeleton />
      </PageLayout>
    )
  }

  if (isError || !shop || !shop.is_active) {
    const errorMessage =
      error instanceof ApiError && error.status !== 404
        ? error.message
        : `We could not find an active print shop for code "${normalizedCode || 'UNKNOWN'}". It may be inactive, expired, or mistyped.`

    return (
      <PageLayout maxWidthClass="max-w-lg">
        <Card
          title="Shop unavailable"
          subtitle="This shop cannot accept new print orders right now."
        >
          <div className="space-y-4">
            <Alert variant="warning">{errorMessage}</Alert>
            <div className="flex flex-col gap-2.5 sm:flex-row">
              <Link
                to={isAuthenticated && user?.role === 'CUSTOMER' ? '/customer' : '/login'}
                className="inline-flex min-h-[44px] flex-1 items-center justify-center rounded-control bg-primary px-4 py-2.5 text-sm font-semibold text-card shadow-soft hover:bg-primary-hover"
              >
                {isAuthenticated && user?.role === 'CUSTOMER' ? 'Go to My jobs' : 'Go to sign in'}
              </Link>
            </div>
          </div>
        </Card>
      </PageLayout>
    )
  }

  const resolvedShop = shop
  const returnPath = `/shop/${resolvedShop.shop_code}`

  function handlePrintHere() {
    if (!isAuthenticated || !user) {
      navigate('/login', { state: { from: returnPath } })
      return
    }
    if (user.role === 'CUSTOMER') {
      navigate(`/shop/${resolvedShop.shop_code}/print`)
    }
  }

  const priceRows: Array<{ label: string; value: string }> = [
    {
      label: 'Black & white (per page)',
      value: formatCurrency(shop.pricing.bw_per_page, shop.pricing.currency),
    },
    ...(shop.supports_color
      ? [
          {
            label: 'Color (per page)',
            value: formatCurrency(shop.pricing.color_per_page, shop.pricing.currency),
          },
        ]
      : []),
    {
      label: 'Single-sided fee',
      value: formatCurrency(shop.pricing.single_sided_fee, shop.pricing.currency),
    },
    ...(shop.supports_duplex
      ? [
          {
            label: 'Double-sided fee',
            value: formatCurrency(shop.pricing.double_sided_fee, shop.pricing.currency),
          },
        ]
      : []),
    {
      label: 'A4 paper surcharge (per page)',
      value: formatCurrency(shop.pricing.a4_surcharge_per_page, shop.pricing.currency),
    },
    ...(shop.supports_a3
      ? [
          {
            label: 'A3 paper surcharge (per page)',
            value: formatCurrency(shop.pricing.a3_surcharge_per_page, shop.pricing.currency),
          },
        ]
      : []),
    {
      label: 'Copy handling fee (per copy)',
      value: formatCurrency(shop.pricing.copy_handling_fee, shop.pricing.currency),
    },
    {
      label: 'Minimum order amount',
      value: formatCurrency(shop.pricing.minimum_order_amount, shop.pricing.currency),
    },
  ]

  const isNonCustomerSignedIn = isAuthenticated && user && user.role !== 'CUSTOMER'

  return (
    <PageLayout maxWidthClass="max-w-lg">
      <Card>
        <div className="space-y-5">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wide text-primary">
                Xeroxy Print Shop
              </p>
              <h1 className="text-2xl font-bold tracking-tight text-ink">{shop.name}</h1>
            </div>
            <span className="rounded-full border border-primary-border bg-primary-soft px-3 py-1 text-xs font-semibold text-primary">
              {shop.shop_code}
            </span>
          </div>

          <div className="flex flex-wrap gap-2">
            <span className="rounded-full border border-surface-border bg-background px-2.5 py-1 text-xs font-medium text-ink">
              B/W &amp; A4
            </span>
            {shop.supports_color ? (
              <span className="rounded-full border border-primary-border bg-primary-soft px-2.5 py-1 text-xs font-medium text-primary">
                Color supported
              </span>
            ) : null}
            {shop.supports_duplex ? (
              <span className="rounded-full border border-primary-border bg-primary-soft px-2.5 py-1 text-xs font-medium text-primary">
                Double-sided
              </span>
            ) : null}
            {shop.supports_a3 ? (
              <span className="rounded-full border border-primary-border bg-primary-soft px-2.5 py-1 text-xs font-medium text-primary">
                A3 supported
              </span>
            ) : null}
          </div>

          <section aria-label="Price list" className="space-y-2">
            <h2 className="text-sm font-semibold text-ink">Price list</h2>
            <dl className="divide-y divide-surface-border rounded-control border border-surface-border bg-background">
              {priceRows.map((row) => (
                <div
                  key={row.label}
                  className="flex items-center justify-between gap-3 px-3.5 py-2.5 text-sm"
                >
                  <dt className="text-ink-muted">{row.label}</dt>
                  <dd className="font-semibold text-ink">{row.value}</dd>
                </div>
              ))}
            </dl>
          </section>

          {isNonCustomerSignedIn ? (
            <Alert variant="info">
              You are signed in as {user?.role}. Sign in with a customer account to submit a print
              job at this shop.
            </Alert>
          ) : null}

          <div className="space-y-2.5">
            <Button
              fullWidth
              onClick={handlePrintHere}
              disabled={Boolean(isNonCustomerSignedIn)}
            >
              Print here
            </Button>

            <Link
              to={`/s/${resolvedShop.shop_code}`}
              className="inline-flex min-h-[44px] w-full items-center justify-center rounded-control border border-surface-border bg-card px-4 py-2.5 text-sm font-semibold text-ink hover:bg-surface-muted"
            >
              Quick upload without login
            </Link>

            {!isAuthenticated ? (
              <p className="text-center text-xs text-ink-muted">
                No account yet?{' '}
                <Link
                  to="/register"
                  state={{ from: returnPath }}
                  className="font-semibold text-primary hover:underline"
                >
                  Create a customer account
                </Link>{' '}
                to upload and pay.
              </p>
            ) : null}
          </div>
        </div>
      </Card>
    </PageLayout>
  )
}

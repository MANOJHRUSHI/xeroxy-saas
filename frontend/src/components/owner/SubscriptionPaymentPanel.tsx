import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'

import { ApiError, ownerApi } from '../../lib/api'
import { formatCurrency } from '../../lib/jobValidation'
import type { SubscriptionCheckoutResponse, SubscriptionConfirmResponse } from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { useToast } from '../ui/Toast'

export interface SubscriptionPaymentPanelProps {
  checkout: SubscriptionCheckoutResponse
  onConfirmed: (response: SubscriptionConfirmResponse) => void
  onCancelCheckout: () => void
}

/**
 * Isolated subscription payment UI so checkout can switch between the Demo
 * provider and Razorpay Checkout later without modifying Subscription tab logic.
 */
export function SubscriptionPaymentPanel({
  checkout,
  onConfirmed,
  onCancelCheckout,
}: SubscriptionPaymentPanelProps) {
  const { showToast } = useToast()
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const confirmDemoMutation = useMutation({
    mutationFn: () =>
      ownerApi.demoConfirmSubscription({
        payment_id: checkout.payment_id,
        provider_order_id: checkout.provider_order_id,
      }),
    onSuccess: (data) => {
      setErrorMsg(null)
      showToast(`Subscription updated to ${data.plan_code}.`, 'success')
      onConfirmed(data)
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Unable to confirm subscription payment right now.'
      setErrorMsg(msg)
      showToast(msg, 'error')
    },
  })

  const amountRupees = (checkout.amount_paise / 100).toFixed(2)

  return (
    <div className="space-y-3 rounded-card border border-primary-border bg-primary-soft p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-sm font-bold text-ink">
            Checkout: {checkout.plan_name} ({checkout.plan_code})
          </p>
          <p className="text-xs text-ink-muted">
            Amount: {formatCurrency(amountRupees, checkout.currency)} •{' '}
            {checkout.billing_period_days} days
          </p>
        </div>
        {checkout.provider === 'demo' ? (
          <span className="rounded-full border border-accent-border bg-accent-soft px-3 py-1 text-xs font-semibold text-accent-ink">
            Demo payment — No real money used
          </span>
        ) : null}
      </div>

      {errorMsg ? <Alert variant="error">{errorMsg}</Alert> : null}

      {checkout.provider === 'demo' ? (
        <div className="flex flex-col gap-2 sm:flex-row">
          <Button
            variant="primary"
            loading={confirmDemoMutation.isPending}
            onClick={() => confirmDemoMutation.mutate()}
          >
            Confirm demo payment
          </Button>
          <Button
            variant="secondary"
            disabled={confirmDemoMutation.isPending}
            onClick={onCancelCheckout}
          >
            Cancel
          </Button>
        </div>
      ) : (
        <div className="space-y-2">
          <Alert variant="info">
            Order {checkout.provider_order_id || checkout.payment_id} is ready for live payment
            verification.
          </Alert>
          <Button variant="secondary" onClick={onCancelCheckout}>
            Close
          </Button>
        </div>
      )}
    </div>
  )
}

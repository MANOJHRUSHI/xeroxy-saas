import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'

import { ApiError, customerApi } from '../../lib/api'
import { formatCurrency } from '../../lib/jobValidation'
import type { PayJobResponse, PrintJobResponse } from '../../types/customer'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { useToast } from '../ui/Toast'

export interface JobPaymentPanelProps {
  job: PrintJobResponse
  onPaymentSettled: (response: PayJobResponse) => void
}

/**
 * Isolated payment component so checkout UI can switch seamlessly between the
 * built-in Demo provider and Razorpay Checkout later without touching job pages.
 */
export function JobPaymentPanel({ job, onPaymentSettled }: JobPaymentPanelProps) {
  const { showToast } = useToast()
  const [paymentSession, setPaymentSession] = useState<PayJobResponse | null>(null)
  const [paymentError, setPaymentError] = useState<string | null>(null)

  const unknownPagePrice =
    Number(job.total_amount) <= 0 ||
    (job.page_count_estimated && job.items.some((item) => item.total_pages === null))

  const initiateMutation = useMutation({
    mutationFn: () => customerApi.payJob(job.id),
    onSuccess: (data) => {
      setPaymentError(null)
      setPaymentSession(data)
      if (data.payment_status === 'SUCCESS') {
        onPaymentSettled(data)
      }
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Unable to start payment right now. Please try again.'
      setPaymentError(msg)
      showToast(msg, 'error')
    },
  })

  const confirmDemoMutation = useMutation({
    mutationFn: (session: PayJobResponse) =>
      customerApi.demoConfirmPayment({
        payment_id: session.payment_id,
        provider_order_id: session.provider_order_id,
        job_id: session.job_id,
      }),
    onSuccess: (data) => {
      setPaymentError(null)
      setPaymentSession(data)
      showToast('Demo payment confirmed. Your job is now paid.', 'success')
      onPaymentSettled(data)
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not confirm demo payment. Please try again.'
      setPaymentError(msg)
      showToast(msg, 'error')
    },
  })

  const failDemoMutation = useMutation({
    mutationFn: (session: PayJobResponse) =>
      customerApi.demoFailPayment({
        payment_id: session.payment_id,
        provider_order_id: session.provider_order_id,
        job_id: session.job_id,
        reason: 'Simulated payment failure',
      }),
    onSuccess: (data) => {
      setPaymentSession(data)
      setPaymentError('Demo payment marked as failed. You can retry payment whenever ready.')
      showToast('Demo payment failed as simulated.', 'warning')
      onPaymentSettled(data)
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError
          ? err.message
          : 'Could not simulate payment failure. Please try again.'
      setPaymentError(msg)
      showToast(msg, 'error')
    },
  })

  if (job.status !== 'PENDING') {
    return null
  }

  if (unknownPagePrice && Number(job.total_amount) <= 0) {
    return (
      <Alert variant="warning" title="Waiting for shop page check">
        The shop owner needs to confirm the page count or price for this document before you can pay.
      </Alert>
    )
  }

  const isBusy =
    initiateMutation.isPending || confirmDemoMutation.isPending || failDemoMutation.isPending

  return (
    <div className="space-y-4 rounded-card border border-surface-border bg-background p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-ink-muted">Total payable</p>
          <p className="text-xl font-bold text-ink">
            {formatCurrency(paymentSession ? paymentSession.amount : job.total_amount, job.currency)}
          </p>
        </div>
        {paymentSession?.provider === 'demo' ? (
          <span className="rounded-full border border-accent-border bg-accent-soft px-3 py-1 text-xs font-semibold text-accent-ink">
            Demo payment — No real money used
          </span>
        ) : null}
      </div>

      {paymentError ? <Alert variant="error">{paymentError}</Alert> : null}

      {!paymentSession ? (
        <Button
          fullWidth
          onClick={() => initiateMutation.mutate()}
          loading={initiateMutation.isPending}
        >
          Pay {formatCurrency(job.total_amount, job.currency)}
        </Button>
      ) : paymentSession.provider === 'demo' ? (
        <div className="space-y-3 border-t border-surface-border pt-3">
          <div className="space-y-1 text-xs text-ink-muted">
            <p className="font-semibold text-ink">Demo payment ready</p>
            <p>Order code: {paymentSession.order_code}</p>
            <p>No real money is charged in demo mode.</p>
          </div>
          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
            <Button
              variant="primary"
              disabled={isBusy}
              loading={confirmDemoMutation.isPending}
              onClick={() => confirmDemoMutation.mutate(paymentSession)}
            >
              Confirm payment
            </Button>
            <Button
              variant="secondary"
              disabled={isBusy}
              loading={failDemoMutation.isPending}
              onClick={() => failDemoMutation.mutate(paymentSession)}
            >
              Fail payment
            </Button>
          </div>
        </div>
      ) : (
        <div className="space-y-3 border-t border-surface-border pt-3">
          <Alert variant="info" title="Razorpay checkout">
            Order {paymentSession.provider_order_id || paymentSession.order_code} is ready for{' '}
            {formatCurrency(paymentSession.amount, paymentSession.currency)}. Connect Razorpay SDK
            handler here when live payments are enabled.
          </Alert>
        </div>
      )}
    </div>
  )
}

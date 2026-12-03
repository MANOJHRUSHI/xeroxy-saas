import { useEffect } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, ownerApi } from '../../lib/api'
import { formatCurrency } from '../../lib/jobValidation'
import type { PaymentStatus, RefundStatus } from '../../types/customer'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { useToast } from '../ui/Toast'

const PAYMENT_BADGE_CLASSES: Record<PaymentStatus, string> = {
  PENDING: 'border-accent-border bg-accent-soft text-accent-ink',
  SUCCESS: 'border-success-border bg-success-soft text-success-ink',
  FAILED: 'border-error-border bg-error-soft text-error-ink',
  CANCELLED: 'border-surface-border bg-surface-muted text-ink-muted',
  REFUND_PENDING: 'border-accent-border bg-accent-soft text-accent-ink',
}

const REFUND_BADGE_CLASSES: Record<RefundStatus, string> = {
  REQUESTED: 'border-accent-border bg-accent-soft text-accent-ink',
  CASH_REFUND_DUE: 'border-accent-border bg-accent-soft text-accent-ink',
  CASH_RETURNED: 'border-success-border bg-success-soft text-success-ink',
  DEMO_REFUNDED: 'border-success-border bg-success-soft text-success-ink',
  REFUNDED: 'border-success-border bg-success-soft text-success-ink',
  FAILED: 'border-error-border bg-error-soft text-error-ink',
}

export interface OwnerPaymentsTabProps {
  isOwner: boolean
  onForbiddenBlocked?: () => void
}

export function OwnerPaymentsTab({ isOwner, onForbiddenBlocked }: OwnerPaymentsTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()

  const { data: payments, isLoading, isError, error, refetch } = useQuery({
    queryKey: ['owner', 'payments'],
    queryFn: ownerApi.listPayments,
  })

  useEffect(() => {
    if (error instanceof ApiError && error.status === 403) {
      onForbiddenBlocked?.()
    }
  }, [error, onForbiddenBlocked])

  const markReturnedMutation = useMutation({
    mutationFn: (refundId: string) => ownerApi.markCashRefundReturned(refundId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['owner', 'payments'] })
      showToast('Cash refund marked as returned.', 'success')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to mark cash refund returned.'
      showToast(msg, 'error')
    },
  })

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-lg font-bold text-ink">Payments &amp; Refunds</h2>
          <p className="text-xs text-ink-muted">Track customer payments and cash or online refunds.</p>
        </div>
        <Button
          variant="secondary"
          onClick={() => refetch()}
          className="min-h-[40px] px-3 py-1.5"
        >
          Refresh
        </Button>
      </div>

      {isLoading ? (
        <div className="space-y-3">
          {[1, 2].map((n) => (
            <div
              key={n}
              className="animate-pulse space-y-2 rounded-card border border-surface-border bg-card p-4 shadow-soft"
            >
              <div className="h-5 w-28 rounded-control bg-surface-muted" />
              <div className="h-4 w-48 rounded-control bg-surface-muted" />
            </div>
          ))}
        </div>
      ) : isError ? (
        <Card>
          <div className="space-y-3">
            <Alert variant="error">
              {error instanceof ApiError ? error.message : 'Could not load shop payments.'}
            </Alert>
            <Button variant="secondary" onClick={() => refetch()}>
              Retry
            </Button>
          </div>
        </Card>
      ) : !payments || payments.length === 0 ? (
        <Card
          title="No payments recorded yet"
          subtitle="Online and cash customer payments will appear here."
        >
          <p className="text-sm text-ink-muted">No transactions found.</p>
        </Card>
      ) : (
        <div className="space-y-3">
          {payments.map((payment) => (
            <article
              key={payment.payment_id}
              className="space-y-3 rounded-card border border-surface-border bg-card p-4 shadow-soft"
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div>
                  <p className="text-base font-bold text-ink">
                    {formatCurrency(payment.amount, payment.currency)}
                  </p>
                  <p className="text-xs text-ink-muted">
                    {payment.payment_method} ({payment.provider})
                  </p>
                </div>
                <span
                  className={`inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-semibold ${PAYMENT_BADGE_CLASSES[payment.payment_status]}`}
                >
                  {payment.payment_status}
                </span>
              </div>

              {payment.refund_id && payment.refund_status ? (
                <div className="flex flex-wrap items-center justify-between gap-2 rounded-control border border-surface-border bg-background p-3 text-xs">
                  <div className="space-y-1">
                    <div className="flex items-center gap-2">
                      <span className="font-semibold text-ink">Refund status:</span>
                      <span
                        className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${REFUND_BADGE_CLASSES[payment.refund_status]}`}
                      >
                        {payment.refund_status}
                      </span>
                    </div>
                    {payment.refund_error_message ? (
                      <p className="text-error">{payment.refund_error_message}</p>
                    ) : null}
                  </div>

                  {isOwner && payment.refund_status === 'CASH_REFUND_DUE' ? (
                    <Button
                      variant="primary"
                      loading={markReturnedMutation.isPending}
                      onClick={() => markReturnedMutation.mutate(payment.refund_id!)}
                      className="min-h-[38px] px-3 py-1 text-xs"
                    >
                      Mark cash returned
                    </Button>
                  ) : null}
                </div>
              ) : null}
            </article>
          ))}
        </div>
      )}
    </div>
  )
}

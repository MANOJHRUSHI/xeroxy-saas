import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { ApiError, ownerApi, plansApi } from '../../lib/api'
import { formatCurrency } from '../../lib/jobValidation'
import { formatPlanName } from '../../lib/planNames'
import type {
  PublicPlanResponse,
  SubscriptionCheckoutResponse,
  SubscriptionDetailResponse,
} from '../../types/owner'
import { Alert } from '../ui/Alert'
import { Button } from '../ui/Button'
import { Card } from '../ui/Card'
import { ConfirmDialog } from '../ui/ConfirmDialog'
import { useToast } from '../ui/Toast'
import { SubscriptionPaymentPanel } from './SubscriptionPaymentPanel'

export interface OwnerSubscriptionTabProps {
  isOwner: boolean
  subscription: SubscriptionDetailResponse | undefined
  isLoading: boolean
  isError: boolean
  error: unknown
}

export function OwnerSubscriptionTab({
  isOwner,
  subscription,
  isLoading,
  isError,
  error,
}: OwnerSubscriptionTabProps) {
  const { showToast } = useToast()
  const queryClient = useQueryClient()

  const [checkoutOrder, setCheckoutOrder] = useState<SubscriptionCheckoutResponse | null>(null)
  const [confirmCancelOpen, setConfirmCancelOpen] = useState(false)

  const {
    data: plans,
    isLoading: plansLoading,
    isError: plansError,
  } = useQuery({
    queryKey: ['public-plans'],
    queryFn: plansApi.listPlans,
  })

  const checkoutMutation = useMutation({
    mutationFn: (planCode: string) => ownerApi.checkoutSubscription(planCode),
    onSuccess: (data) => {
      setCheckoutOrder(data)
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to start subscription checkout.'
      showToast(msg, 'error')
    },
  })

  const cancelSubMutation = useMutation({
    mutationFn: ownerApi.cancelSubscription,
    onSuccess: (updated) => {
      setConfirmCancelOpen(false)
      queryClient.setQueryData(['owner', 'subscription'], updated)
      showToast('Subscription will cancel at period end.', 'info')
    },
    onError: (err) => {
      const msg = err instanceof ApiError ? err.message : 'Unable to cancel subscription.'
      showToast(msg, 'error')
    },
  })

  const cancelDowngradeMutation = useMutation({
    mutationFn: ownerApi.cancelDowngrade,
    onSuccess: (updated) => {
      queryClient.setQueryData(['owner', 'subscription'], updated)
      showToast('Scheduled downgrade cancelled.', 'success')
    },
    onError: (err) => {
      const msg =
        err instanceof ApiError ? err.message : 'Unable to cancel scheduled downgrade.'
      showToast(msg, 'error')
    },
  })

  if (isLoading) {
    return (
      <Card>
        <div className="animate-pulse space-y-3">
          <div className="h-6 w-40 rounded-control bg-surface-muted" />
          <div className="h-20 w-full rounded-control bg-surface-muted" />
        </div>
      </Card>
    )
  }

  if (isError || !subscription) {
    return (
      <Card title="Subscription details unavailable">
        <Alert variant="error">
          {error instanceof ApiError ? error.message : 'Unable to load subscription details.'}
        </Alert>
      </Card>
    )
  }

  const isSuspended = subscription.status === 'SUSPENDED'
  const canCancelAtPeriodEnd =
    isOwner &&
    !subscription.cancel_at_period_end &&
    subscription.status !== 'EXPIRED' &&
    subscription.status !== 'CANCELLED' &&
    subscription.status !== 'SUSPENDED'

  return (
    <div className="space-y-4">
      <Card
        title="Subscription & Usage"
        subtitle="Manage your shop plan, device slots, and monthly print quota."
      >
        <div className="space-y-4">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-control border border-surface-border bg-background p-3">
              <p className="text-xs text-ink-muted">Current plan</p>
              <p className="text-sm font-bold text-ink">
                {formatPlanName(subscription.plan_code, subscription.plan?.name)}
              </p>
            </div>
            <div className="rounded-control border border-surface-border bg-background p-3">
              <p className="text-xs text-ink-muted">Status</p>
              <p className="text-sm font-bold text-ink">{subscription.status}</p>
            </div>
            <div className="rounded-control border border-surface-border bg-background p-3">
              <p className="text-xs text-ink-muted">Time remaining</p>
              <p className="text-sm font-bold text-ink">
                {subscription.in_grace
                  ? `${subscription.grace_days_left} grace day(s)`
                  : `${subscription.days_left} day(s)`}
              </p>
            </div>
            <div className="rounded-control border border-surface-border bg-background p-3">
              <p className="text-xs text-ink-muted">Monthly jobs</p>
              <p className="text-sm font-bold text-ink">
                {subscription.jobs_used_this_month} /{' '}
                {subscription.max_jobs_per_month ?? 'Unlimited'}
              </p>
            </div>
          </div>

          <div className="rounded-control border border-surface-border bg-background p-3 text-xs text-ink-muted">
            Devices used: <span className="font-semibold text-ink">{subscription.devices_used}</span>{' '}
            / <span className="font-semibold text-ink">{subscription.max_devices}</span>
          </div>

          {subscription.warning ? <Alert variant="warning">{subscription.warning}</Alert> : null}

          {subscription.next_plan_code ? (
            <Alert variant="info" title="Scheduled plan change">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>
                  Your plan will switch to{' '}
                  <strong>{formatPlanName(subscription.next_plan_code)}</strong> when the current
                  period ends.
                </span>
                {isOwner ? (
                  <Button
                    variant="secondary"
                    loading={cancelDowngradeMutation.isPending}
                    onClick={() => cancelDowngradeMutation.mutate()}
                    className="min-h-[36px] px-3 py-1 text-xs"
                  >
                    Cancel downgrade
                  </Button>
                ) : null}
              </div>
            </Alert>
          ) : null}

          {isSuspended ? (
            <Alert variant="error">
              Your shop is suspended, contact support. Plan purchases are disabled while suspended.
            </Alert>
          ) : null}

          {canCancelAtPeriodEnd ? (
            <div>
              <Button variant="danger" onClick={() => setConfirmCancelOpen(true)}>
                Cancel at period end
              </Button>
            </div>
          ) : null}
        </div>
      </Card>

      {checkoutOrder ? (
        <SubscriptionPaymentPanel
          checkout={checkoutOrder}
          onConfirmed={() => {
            setCheckoutOrder(null)
            void queryClient.invalidateQueries({ queryKey: ['owner', 'subscription'] })
            void queryClient.invalidateQueries({ queryKey: ['owner', 'shop'] })
          }}
          onCancelCheckout={() => setCheckoutOrder(null)}
        />
      ) : null}

      <section aria-label="Available plans" className="space-y-3">
        <h3 className="text-base font-bold text-ink">Available plans</h3>

        {plansLoading ? (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {[1, 2, 3].map((n) => (
              <div
                key={n}
                className="h-40 animate-pulse rounded-card border border-surface-border bg-card p-4 shadow-soft"
              />
            ))}
          </div>
        ) : plansError || !plans ? (
          <Alert variant="error">Unable to load available subscription plans.</Alert>
        ) : (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {plans.map((plan: PublicPlanResponse) => {
              const isCurrent = subscription.plan_code === plan.code
              return (
                <Card key={plan.id}>
                  <div className="flex h-full flex-col justify-between space-y-4">
                    <div className="space-y-1.5">
                      <div className="flex items-center justify-between gap-2">
                        <h4 className="text-base font-bold text-ink">
                          {formatPlanName(plan.code, plan.name)}
                        </h4>
                        <span className="rounded-full border border-primary-border bg-primary-soft px-2 py-0.5 text-[11px] font-semibold text-primary">
                          {plan.code}
                        </span>
                      </div>
                      <p className="text-xl font-bold text-ink">
                        {formatCurrency(plan.price_inr, 'INR')}{' '}
                        <span className="text-xs font-normal text-ink-muted">
                          / {plan.billing_period_days} days
                        </span>
                      </p>
                      <ul className="space-y-1 pt-2 text-xs text-ink-muted">
                        <li>Up to {plan.max_devices} shop device(s)</li>
                        <li>
                          {plan.max_jobs_per_month
                            ? `${plan.max_jobs_per_month} jobs / month`
                            : 'Unlimited jobs / month'}
                        </li>
                      </ul>
                    </div>

                    {isOwner ? (
                      <Button
                        fullWidth
                        variant={isCurrent ? 'secondary' : 'primary'}
                        disabled={isSuspended || checkoutMutation.isPending}
                        loading={
                          checkoutMutation.isPending && checkoutMutation.variables === plan.code
                        }
                        onClick={() => checkoutMutation.mutate(plan.code)}
                      >
                        {isCurrent ? 'Renew plan' : `Choose ${plan.name}`}
                      </Button>
                    ) : null}
                  </div>
                </Card>
              )
            })}
          </div>
        )}
      </section>

      <ConfirmDialog
        open={confirmCancelOpen}
        title="Cancel subscription at period end?"
        description="Your shop will stay active until the current period ends, then expire without grace days."
        confirmLabel="Cancel subscription"
        loading={cancelSubMutation.isPending}
        onCancel={() => setConfirmCancelOpen(false)}
        onConfirm={() => cancelSubMutation.mutate()}
      />
    </div>
  )
}
